/* MatSynth - library_midi.js
 * Brani: Libreria > Brani (esplora risorse) e le azioni condivise MS.songs (Ctrl+S in Studio, "Nuovo progetto").
 *
 * Un brano e' il progetto nativo (.matsynth.json): tracce e clip, tempo e loop, SoundFont, volumi generali, le 16
 * parti (ingresso, uscita, suono, controlli) e il suono di Mug-73. Route /api/projects/* (contracts.md 5).
 * I file MIDI (.mid) restano per lo scambio con altri programmi: contengono solo le note e sono nella cartella
 * "File MIDI" (route /api/daw/midi/*).
 * L'audio si esporta in WAV registrando il brano in tempo reale sul Pi (route /api/audio_export, evento socket
 * `audio_export`); i file stanno nella cartella "File audio" (route /api/audio_files), da dove si scaricano, si
 * eliminano e (i WAV) si convertono in MP3 sul Pi.
 *
 * Regole come per le scene: ogni azione attende l'esito, nessuna finestra nativa, dipendenze iniettate nel servizio
 * (provato con `node --test tests/js`). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        mod.init(root.MatSynth);
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';


    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n).t;    // testi: cartella static/lang
    var MIDI_FOLDER = '\u0001midi';       // cartella di sola lettura dei .mid (carattere non digitabile: nessun conflitto)
    var AUDIO_FOLDER = '\u0001audio';     // cartella dei .wav e .mp3 esportati
    var MAX_STEPS = 6;

    /* ══════════════════ Parte pura ══════════════════ */

    // Nome del brano da un nome file ("Ballata_2.mid" -> "Ballata_2").
    function songName(filename) { return String(filename || '').replace(/\.midi?$/i, ''); }

    // Elenco dal server (array di {filename, name, size, modified}); voci non valide scartate, piu' recenti prima.
    function normalizeList(body) {
        var list = Array.isArray(body) ? body : (body && Array.isArray(body.data) ? body.data : []);
        return list.filter(function (f) { return f && typeof f.filename === 'string' && f.filename; })
            .map(function (f) {
                return { filename: f.filename, name: f.name || songName(f.filename), size: Number(f.size) || 0, modified: f.modified || '' };
            })
            .sort(function (a, b) { return a.modified < b.modified ? 1 : a.modified > b.modified ? -1 : a.name.localeCompare(b.name); });
    }

    function sizeText(bytes) {
        if (bytes >= 1048576) return (bytes / 1048576).toFixed(1) + ' MB';
        return bytes >= 1024 ? (bytes / 1024).toFixed(1) + ' KB' : bytes + ' B';
    }
    function timeText(seconds) {
        var s = Math.max(0, Math.round(Number(seconds) || 0));
        return Math.floor(s / 60) + ':' + (s % 60 < 10 ? '0' : '') + (s % 60);
    }
    function audioWarningText(w) {
        var d = w.details || {};
        if (w.code === 'AUDIO_EXTERNAL_TRACKS') return tx('library_midi.audio_tracce_esterne', { list: (d.tracks || []).map(function (t) { return t + 1; }).join(', ') });
        if (w.code === 'AUDIO_DROPPED') return tx('library_midi.audio_con_buchi');
        if (w.code === 'AUDIO_CLIPPED') return tx('library_midi.audio_distorto');
        if (w.code === 'AUDIO_SILENT') return tx('library_midi.audio_muto');
        return w.message || '';
    }
    function isMidiName(name) { return /\.midi?$/i.test(String(name || '')); }
    function isWavName(name) { return /\.wav$/i.test(String(name || '')); }
    function audioBusy(s) { return !!s && (s.state === 'recording' || s.state === 'converting'); }
    function warningText(r) { return (r && r.warnings || []).map(function (w) { return w.message; }).join(' '); }

    /* ══════════════════ Servizio (dipendenze iniettate) ══════════════════
     * env = {api, state, ui:{choice, prompt, notify, saveSong?}, errorText, loadSoundfont(file), stopTransport(), refreshDaw(), download(url, filename)} */
    function createSongService(env) {
        var api = env.api, state = env.state, ui = env.ui;
        var projects = [], folders = [], midi = [], audio = [];
        var job = null, myJob = null;        // esportazione audio: stato dal server e numero di quella avviata da questa pagina
        var loaded = false, loadError = null, busy = false;
        var listeners = [];

        function emit() { listeners.slice().forEach(function (fn) { try { fn(); } catch (e) { /* una vista non blocca le altre */ } }); }
        function subscribe(fn) { listeners.push(fn); return function () { var i = listeners.indexOf(fn); if (i >= 0) listeners.splice(i, 1); }; }
        function errText(r) { return env.errorText ? env.errorText(r) : (r && r.error && r.error.message) || tx('library_midi.errore'); }
        function enc(v) { return encodeURIComponent(v); }
        function current() { return state.get('project') || {}; }
        function setProject(r) { if (r && r.body && r.body.project_state) state.set('project', r.body.project_state); }
        function lock(v) { busy = v; emit(); }

        function problem(title, text) {
            return ui.choice({ title: title, body: [text], actions: [{ id: 'close', label: tx('library_midi.chiudi'), kind: 'primary' }], dismissId: 'close' });
        }
        function confirmBox(title, text, okLabel, danger) {
            return ui.choice({ title: title, body: [text], dismissId: 'no',
                actions: [{ id: 'ok', label: okLabel, kind: danger ? 'danger' : 'primary' }, { id: 'no', label: tx('library_midi.annulla') }] })
                .then(function (id) { return id === 'ok'; });
        }

        function refresh() {
            return Promise.all([api.request('GET', '/api/projects'), api.request('GET', '/api/daw/midi/list'),
                api.request('GET', '/api/audio_files'), api.request('GET', '/api/audio_export')]).then(function (rs) {
                var r = rs[0];
                if (r.ok && r.body && Array.isArray(r.body.projects)) {
                    projects = r.body.projects;
                    folders = Array.isArray(r.body.folders) ? r.body.folders : [];
                    loaded = true;
                    loadError = null;
                    if (r.body.current) state.set('project', r.body.current);
                } else {
                    loadError = tx('library_midi.elenco_non_letto', { error: errText(r) });
                }
                if (rs[1].ok) midi = normalizeList(rs[1].body);
                if (rs[2] && rs[2].ok) audio = normalizeList(rs[2].body && rs[2].body.files);
                if (rs[3] && rs[3].ok && rs[3].body) audioStatus(rs[3].body.export);
                emit();
            });
        }

        /* ── Salva ── */
        function saved(r, name) {
            setProject(r);
            var warns = warningText(r);
            ui.notify(tx('library_midi.brano_salvato_nome', { name: name }) + (warns ? ' ' + warns : ''), warns ? 'warn' : 'ok');
            return refresh().then(function () { return { ok: true }; });
        }
        function saveFailed(r) {
            return problem(tx('library_midi.brano_non_salvato'), errText(r)).then(function () { return { ok: false, error: r.error }; });
        }

        function save(overwrite) {
            var cur = current();
            if (!cur.id) return saveAs(cur.name && cur.name !== 'Senza titolo' ? cur.name : '');     // nome del .mid aperto
            if (busy) return Promise.resolve({ ok: false, reason: 'busy' });
            lock(true);
            return api.request('POST', '/api/projects/save', overwrite ? { overwrite: true } : {}).then(function (r) {
                lock(false);
                if (r.ok) return saved(r, current().name || cur.name);
                var code = r.error && r.error.code;
                if (code === 'NO_CURRENT_FILE') return saveAs(cur.name || '');
                if (code === 'FILE_CHANGED') {
                    return ui.choice({ title: tx('library_midi.il_file_e_cambiato'), body: [tx('library_midi.il_file_e_cambiato_testo', { name: cur.name })], dismissId: 'no',
                        actions: [{ id: 'ow', label: tx('library_midi.sovrascrivi'), kind: 'danger' }, { id: 'as', label: tx('library_midi.salva_come'), kind: 'primary' }, { id: 'no', label: tx('library_midi.annulla') }] })
                        .then(function (id) { return id === 'ow' ? save(true) : id === 'as' ? saveAs(cur.name || '') : { ok: false, cancelled: true }; });
                }
                return saveFailed(r);
            });
        }

        // Con la pagina: l'esplora risorse (nome e cartella). Senza (test): la sola richiesta del nome.
        function saveAs(initialName, initialFolder) {
            var ask = ui.saveSong ? ui.saveSong(initialName || '', initialFolder)
                : ui.prompt({ title: tx('library_midi.salva_brano_come'), label: tx('library_midi.nome_del_brano'), value: initialName || '', maxLength: 64, confirmLabel: tx('library_midi.salva') })
                    .then(function (name) { return name === null ? null : { name: name }; });
            return ask.then(function (a) {
                if (!a) return { ok: false, cancelled: true };
                return postSaveAs(String(a.name).trim(), null, a.folder);
            });
        }
        function postSaveAs(name, overwriteId, folder) {
            var body = { name: name };
            if (overwriteId) body.overwrite_id = overwriteId;
            if (typeof folder === 'string') body.folder = folder;
            lock(true);
            return api.request('POST', '/api/projects/save_as', body).then(function (r) {
                lock(false);
                if (r.ok) return saved(r, name);
                var det = (r.error && r.error.details) || {};
                if (r.error && r.error.code === 'NAME_EXISTS' && det.existing_id) {
                    return ui.choice({ title: tx('library_midi.esiste_gia_un_brano'), body: [tx('library_midi.esiste_gia_un_brano_testo', { name: name })], dismissId: 'no',
                        actions: [{ id: 'ow', label: tx('library_midi.sovrascrivi'), kind: 'danger' }, { id: 'ren', label: tx('library_midi.cambia_nome'), kind: 'primary' }, { id: 'no', label: tx('library_midi.annulla') }] })
                        .then(function (id) { return id === 'ow' ? postSaveAs(name, det.existing_id, folder) : id === 'ren' ? saveAs(name, folder) : { ok: false, cancelled: true }; });
                }
                return saveFailed(r);
            });
        }

        /* ── Apri ── */
        function open(id, name) {
            if (busy) return Promise.resolve({ ok: false, reason: 'busy' });
            var opts = { discard_changes: false, allow_partial: false, soundfont: 'require_match' };
            var steps = 0;
            lock(true);
            function done(res) { lock(false); return res; }
            function no(reason) { return { ok: false, reason: reason }; }

            function step() {
                steps += 1;
                if (steps > MAX_STEPS) return Promise.resolve(no('loop'));
                return api.request('POST', '/api/projects/open', { id: id, discard_changes: opts.discard_changes, allow_partial: opts.allow_partial, soundfont: opts.soundfont }).then(handle);
            }
            function failed(r) { return problem(tx('library_midi.brano_non_aperto'), errText(r)).then(function () { return no('error'); }); }

            function handle(r) {
                if (r.ok) {
                    setProject(r);
                    var warns = warningText(r);
                    ui.notify(tx('library_midi.brano_aperto_nome', { name: name }) + (warns ? ' ' + warns : ''), warns ? 'warn' : 'ok');
                    if (env.refreshDaw) env.refreshDaw();
                    return { ok: true };
                }
                var det = (r.error && r.error.details) || {};
                switch (r.error && r.error.code) {
                    case 'TRANSPORT_ACTIVE':
                        return confirmBox(tx('library_midi.play_o_record_attivi'), tx('library_midi.ferma_per_aprire'), tx('library_midi.stop_e_apri')).then(function (yes) {
                            if (!yes) return no('transport');
                            return Promise.resolve(env.stopTransport()).then(step);
                        });
                    case 'UNSAVED_CHANGES':
                        return ui.choice({ title: tx('library_midi.modifiche_non_salvate'), body: [tx('library_midi.modifiche_non_salvate_testo', { name: name })], dismissId: 'no',
                            actions: [{ id: 'save', label: tx('library_midi.salva_e_apri'), kind: 'primary' }, { id: 'discard', label: tx('library_midi.scarta_e_apri'), kind: 'danger' }, { id: 'no', label: tx('library_midi.annulla') }] })
                            .then(function (c) {
                                if (c === 'discard') { opts.discard_changes = true; return step(); }
                                if (c !== 'save') return no('cancelled');
                                busy = false;                      // il salvataggio e' un'operazione a se'
                                return save().then(function (res) { busy = true; return res && res.ok ? step() : no('save-failed'); });
                            });
                    case 'SOUNDFONT_CHANGE_REQUIRED':
                        return ui.choice({ title: tx('library_midi.serve_un_altro_soundfont'), body: [tx('library_midi.serve_un_altro_soundfont_testo', { name: name, file: det.required })], dismissId: 'no',
                            actions: [{ id: 'load', label: tx('library_midi.carica_soundfont_e_apri'), kind: 'primary' }, { id: 'keep', label: tx('library_midi.apri_col_soundfont_attuale') }, { id: 'no', label: tx('library_midi.annulla') }] })
                            .then(function (c) {
                                if (c === 'keep') { opts.soundfont = 'keep_current'; return step(); }
                                if (c !== 'load') return no('cancelled');
                                return env.loadSoundfont(det.required).then(function (res) {
                                    if (!res.ok) return problem(tx('library_midi.brano_non_aperto'), res.message || tx('library_midi.errore')).then(function () { return no('soundfont'); });
                                    opts.discard_changes = true;   // il caricamento segna il progetto: la scelta e' gia' stata fatta
                                    return step();
                                });
                            });
                    case 'SOUNDFONT_MISSING':
                        return confirmBox(tx('library_midi.soundfont_mancante'), tx('library_midi.soundfont_mancante_testo', { name: name, file: det.required }), tx('library_midi.apri_col_soundfont_attuale')).then(function (yes) {
                            if (!yes) return no('missing');
                            opts.soundfont = 'keep_current';
                            return step();
                        });
                    case 'PORTS_UNAVAILABLE':
                        return confirmBox(tx('library_midi.strumenti_non_collegati'), tx('library_midi.strumenti_non_collegati_testo', {
                            list: (det.parts || []).map(function (p) { return (p.part_id + 1) + (p.alias ? ' (' + p.alias + ')' : ''); }).join(', ') }), tx('library_midi.apri_comunque')).then(function (yes) {
                            if (!yes) return no('cancelled');
                            opts.allow_partial = true;
                            return step();
                        });
                    case 'PARTIAL_APPLY':
                        if (env.refreshDaw) env.refreshDaw();
                        return problem(tx('library_midi.brano_aperto_solo_in_parte'), errText(r)).then(function () { return no('partial-apply'); });
                    default:
                        return failed(r);
                }
            }
            return step().then(done, function (e) { lock(false); throw e; });
        }

        /* ── Rinomina, elimina ── */
        function rename(p) {
            return ui.prompt({ title: tx('library_midi.rinomina_brano'), label: tx('library_midi.nome_del_brano'), value: p.name, maxLength: 64, confirmLabel: tx('library_midi.salva') }).then(function (name) {
                if (name === null || name === p.name) return { ok: false, cancelled: true };
                return api.request('PATCH', '/api/projects/' + enc(p.id), { name: name }).then(function (r) {
                    if (!r.ok) return problem(tx('library_midi.non_rinominato'), errText(r)).then(function () { return { ok: false }; });
                    return refresh().then(function () { return { ok: true }; });
                });
            });
        }
        function removeAt(url, name, doneKey) {
            return confirmBox(tx('library_midi.eliminare_nome', { name: name }), tx('library_midi.il_file_viene_cancellato_dal'), tx('library_midi.elimina'), true).then(function (yes) {
                if (!yes) return { ok: false, cancelled: true };
                return api.request('DELETE', url).then(function (r) {
                    if (!r.ok) { ui.notify(tx('library_midi.non_eliminato', { error: errText(r) }), 'error'); return { ok: false }; }
                    setProject(r);
                    ui.notify(tx(doneKey || 'library_midi.brano_eliminato', { name: name }), 'ok');
                    return refresh().then(function () { return { ok: true }; });
                });
            });
        }
        function remove(p) { return removeAt('/api/projects/' + enc(p.id), p.name); }
        function removeMidi(f) { return removeAt('/api/daw/midi/delete/' + enc(f.filename), f.filename); }

        /* ── MIDI ── */
        // Aprire o importare un .mid sostituisce le tracce: con modifiche non salvate il server lo chiede.
        function midiImport(name, send) {
            function attempt(discard) {
                lock(true);
                return send(discard).then(function (r) {
                    lock(false);
                    if (!r.ok && r.error && r.error.code === 'UNSAVED_CHANGES' && !discard) {
                        return confirmBox(tx('library_midi.modifiche_non_salvate'), tx('library_midi.modifiche_non_salvate_testo', { name: name }), tx('library_midi.scarta_e_apri'), true)
                            .then(function (yes) { return yes ? attempt(true) : { ok: false, cancelled: true }; });
                    }
                    if (!r.ok) return problem(tx('library_midi.brano_non_aperto'), errText(r)).then(function () { return { ok: false }; });
                    var warns = warningText(r);
                    ui.notify(tx('library_midi.brano_aperto_nome', { name: name }) + (warns ? ' ' + warns : ''), warns ? 'warn' : 'ok');
                    if (env.refreshDaw) env.refreshDaw();
                    return refresh().then(function () { return { ok: true }; });
                });
            }
            return busy ? Promise.resolve({ ok: false, reason: 'busy' }) : attempt(false);
        }
        function openMidi(f) {
            return midiImport(f.name, function (discard) {
                return api.request('GET', '/api/daw/midi/load/' + enc(f.filename) + '?discard_changes=' + (discard ? 'true' : 'false'), null, { timeout: 30000 });
            });
        }
        function exportMidi() {
            return ui.prompt({ title: tx('library_midi.esporta_midi'), label: tx('library_midi.nome_del_file_midi'), value: current().name || '', maxLength: 60, confirmLabel: tx('library_midi.salva') }).then(function (name) {
                if (name === null) return { ok: false, cancelled: true };
                return api.request('POST', '/api/daw/midi/save', { name: name }).then(function (r) {
                    if (!r.ok) return saveFailed(r);
                    ui.notify(tx('library_midi.esportato', { name: (r.body && r.body.filename) || name }), 'ok');
                    return refresh().then(function () { return { ok: true }; });
                });
            });
        }

        /* ── Audio (WAV): registrazione in tempo reale sul Pi ── */
        function exportAudio() {
            return ui.prompt({ title: tx('library_midi.esporta_audio'), label: tx('library_midi.nome_del_file_audio'), value: current().name || '', maxLength: 60, confirmLabel: tx('library_midi.registra') }).then(function (name) {
                if (name === null) return { ok: false, cancelled: true };
                return ui.choice({ title: tx('library_midi.click_nel_file'), body: [tx('library_midi.click_nel_file_testo')], dismissId: 'cancel', actions: [
                    { id: 'none', label: tx('library_midi.click_no'), kind: 'primary' },
                    { id: 'mix', label: tx('library_midi.click_mix') },
                    { id: 'left', label: tx('library_midi.click_sinistra') },
                    { id: 'right', label: tx('library_midi.click_destra') }
                ] }).then(function (click) {
                    if (click === 'cancel') return { ok: false, cancelled: true };
                    return startAudio(click === 'none' ? { name: name } : { name: name, click: click });
                });
            });
        }
        function startAudio(body) {
            return api.request('POST', '/api/audio_export', body, { timeout: 30000 }).then(function (r) {
                if (!r.ok) return problem(tx('library_midi.audio_non_esportato'), errText(r)).then(function () { return { ok: false, error: r.error }; });
                myJob = r.body.export.job;
                ui.notify(tx('library_midi.audio_avviato'), 'ok');
                audioStatus(r.body.export);
                return { ok: true };
            });
        }
        function cancelAudio() {
            return api.request('POST', '/api/audio_export/cancel').then(function (r) {
                if (!r.ok) ui.notify(errText(r), 'error');
                return { ok: r.ok };
            });
        }
        function convertAudio(f) {
            return api.request('POST', '/api/audio_files/' + enc(f.filename) + '/mp3').then(function (r) {
                if (!r.ok) return problem(tx('library_midi.mp3_non_creato'), errText(r)).then(function () { return { ok: false, error: r.error }; });
                myJob = r.body.export.job;
                ui.notify(tx('library_midi.mp3_avviato'), 'ok');
                audioStatus(r.body.export);
                return { ok: true };
            });
        }
        // Stato dal server (risposta o evento). L'esito si annuncia, e il file si scarica, solo nella pagina che l'ha chiesta.
        function audioStatus(s) {
            if (!s || !s.state) return;
            var was = job;
            if (was && was.job === s.job && audioBusy(s) && !audioBusy(was)) return;     // risposta arrivata dopo l'esito
            job = s;
            emit();
            // Appena finita: l'elenco dei file si rilegge in ogni pagina che la stava seguendo (una volta sola).
            if (s.state === 'done' && audioBusy(was) && was.job === s.job) refresh();
            if (myJob === null || s.job !== myJob || audioBusy(s)) return;
            myJob = null;
            if (s.state === 'done') {
                var warns = (s.warnings || []).map(audioWarningText).filter(Boolean).join(' ');
                // WAV e MP3: nessun download sul dispositivo, il file resta sul Pi nella cartella "File audio".
                problem(tx('library_midi.audio_salvato'), [tx('library_midi.audio_nella_cartella', { name: s.filename, folder: tx('library_midi.file_audio') }), warns].filter(Boolean).join(' '));
            } else if (s.state === 'error') {
                ui.notify(tx(s.kind === 'convert' ? 'library_midi.mp3_non_creato' : 'library_midi.audio_non_esportato') + ': ' + ((s.error && s.error.message) || tx('library_midi.errore')), 'error');
            } else if (s.state === 'cancelled') {
                ui.notify(tx('library_midi.audio_annullato'), 'warn');
            }
        }
        function removeAudio(f) { return removeAt('/api/audio_files/' + enc(f.filename), f.filename, 'library_midi.file_eliminato'); }

        /* ── Importa dal PC: .mid (solo note) oppure un brano .matsynth.json (tutto) ── */
        function importFile(file, folder, makeForm) {
            if (!file) return Promise.resolve({ ok: false, cancelled: true });
            if (isMidiName(file.name)) {
                return midiImport(songName(file.name), function (discard) {
                    return api.request('POST', '/api/daw/midi/upload', makeForm({ file: file, discard_changes: discard ? 'true' : 'false' }), { timeout: 60000 });
                });
            }
            function upload(name) {
                var fields = { file: file };
                if (name) fields.name = name;
                if (folder) fields.folder = folder;
                return api.request('POST', '/api/projects/upload', makeForm(fields), { timeout: 60000 }).then(function (r) {
                    if (r.ok) { ui.notify(tx('library_midi.brano_importato', { name: r.body.project_meta.name }), 'ok'); return refresh().then(function () { return { ok: true }; }); }
                    if (r.error && r.error.code === 'NAME_EXISTS') {
                        return ui.prompt({ title: tx('library_midi.esiste_gia_un_brano'), label: tx('library_midi.nome_del_brano'), value: name || String(file.name).replace(/(\.matsynth)?\.json$/i, ''), maxLength: 64, confirmLabel: tx('library_midi.salva') })
                            .then(function (next) { return next === null ? { ok: false, cancelled: true } : upload(next); });
                    }
                    return problem(tx('library_midi.importazione_non_riuscita'), errText(r)).then(function () { return { ok: false }; });
                });
            }
            return upload(null);
        }

        return {
            subscribe: subscribe, refresh: refresh, current: current, save: function () { return save(); }, saveAs: saveAs, open: open,
            rename: rename, remove: remove, removeMidi: removeMidi, openMidi: openMidi, exportMidi: exportMidi, importFile: importFile,
            exportAudio: exportAudio, cancelAudio: cancelAudio, audioStatus: audioStatus, removeAudio: removeAudio, convertAudio: convertAudio,
            audio: function () { return audio; }, audioJob: function () { return job; },
            projects: function () { return projects; }, folders: function () { return folders; }, midi: function () { return midi; },
            isLoaded: function () { return loaded; }, loadError: function () { return loadError; }, isBusy: function () { return busy; }
        };
    }

    /* ══════════════════ DOM ══════════════════ */
    function init(MS) {
        var doc = root.document;
        var api = MS.api, state = MS.state, library = MS.library, explorer = MS.explorer;
        if (!doc || !api || !state || !explorer || !MS.dialogs) return;
        var dialogs = MS.dialogs;                 // dialoghi in pagina di library_scenes.js (caricato prima)

        function toast(m, kind) { if (MS.shell && MS.shell.toast) MS.shell.toast(m, kind); }
        function errText(r) { return MS.partPanel ? MS.partPanel.errorText(r) : (r && r.error && r.error.message) || tx('library_midi.errore'); }
        function refreshDaw() {
            return api.request('GET', '/api/daw/state').then(function (r) { if (r.ok && r.body && r.body.data) state.ingestDawState(r.body.data); });
        }
        function h(tag, attrs, kids) {
            var n = doc.createElement(tag);
            if (attrs) Object.keys(attrs).forEach(function (k) {
                var v = attrs[k];
                if (v === null || v === undefined || v === false) return;
                if (k === 'class') n.className = v; else if (k === 'text') n.textContent = v; else n.setAttribute(k, v === true ? '' : String(v));
            });
            (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === 'string' ? doc.createTextNode(c) : c); });
            return n;
        }
        function icon(name) { return h('i', { class: 'fas fa-' + name, 'aria-hidden': 'true' }); }

        var ui = { choice: dialogs.choice, prompt: dialogs.prompt, notify: toast };
        var service = createSongService({
            api: api, state: state, ui: ui, errorText: errText, refreshDaw: refreshDaw, download: download,
            loadSoundfont: function (file) { return MS.scenes.loadSoundfont(file); },
            stopTransport: function () { return MS.scenes.stopTransport(); }
        });
        var ops = explorer.folderOps(api, 'songs', errText, service.refresh);
        if (api.on) api.on('audio_export', service.audioStatus);

        function data() {
            var cur = service.current();
            var items = service.projects().map(function (p) {
                return { id: p.id, kind: 'project', name: p.name, folder: p.folder || '', current: cur.id === p.id, invalid: p.valid === false,
                    badges: cur.id === p.id ? [{ text: tx('library_midi.aperto') }] : [],
                    meta: p.valid === false ? tx('library_midi.file_non_valido') : [p.modified, sizeText(p.size_bytes || 0)].filter(Boolean).join(' · ') };
            }).concat(service.midi().map(function (f) {
                return { id: 'midi:' + f.filename, kind: 'midi', name: f.name, filename: f.filename, folder: MIDI_FOLDER, icon: 'file-audio',
                    meta: [f.modified, sizeText(f.size)].filter(Boolean).join(' · ') };
            })).concat(service.audio().map(function (f) {
                return { id: 'audio:' + f.filename, kind: 'audio', name: f.name, filename: f.filename, folder: AUDIO_FOLDER, icon: 'file-audio',
                    meta: [f.modified, sizeText(f.size)].filter(Boolean).join(' · ') };
            }));
            return { items: items, folders: service.folders(), loading: !service.isLoaded() && !service.loadError(), error: service.loadError() };
        }

        ui.saveSong = function (name, folder) {
            service.refresh();
            var cur = service.projects().filter(function (p) { return p.id === service.current().id; })[0];
            return explorer.saveDialog(dialogs, {
                title: tx('library_midi.salva_brano_come'), label: tx('library_midi.nome_del_brano'), confirmLabel: tx('library_midi.salva'),
                value: name || (cur ? cur.name : ''), folder: typeof folder === 'string' ? folder : (cur ? cur.folder || '' : ''),
                rootLabel: tx('library_midi.brani_midi'), icon: 'music', ops: ops, subscribe: service.subscribe,
                data: function () { var d = data(); d.items = d.items.filter(function (i) { return i.kind === 'project'; }); return d; } });
        };

        function download(url, filename) {
            var a = h('a', { href: url, download: filename });
            doc.body.appendChild(a); a.click(); doc.body.removeChild(a);
        }
        function makeForm(fields) {
            var fd = new root.FormData();
            Object.keys(fields).forEach(function (k) { fd.append(k, fields[k]); });
            return fd;
        }
        var picker = null, pickFolder = '';
        function pickAndImport(folder) {
            if (!picker) {
                picker = h('input', { type: 'file', accept: '.mid,.midi,.json,audio/midi,application/json', hidden: true });
                picker.addEventListener('change', function () { var f = picker.files && picker.files[0]; picker.value = ''; service.importFile(f, pickFolder, makeForm); });
                doc.body.appendChild(picker);
            }
            pickFolder = typeof folder === 'string' ? folder : '';
            picker.click();
        }

        // Nuovo progetto: azzera tracce, clip, tempo, loop e (se scelto) i suoni delle parti FluidSynth. I collegamenti
        // delle parti (Mug-73, tastiera) restano. Modifiche non salvate: lo dice e le scarta.
        function newProject() {
            var dirty = state.get('project') && state.get('project').dirty;
            var body = tx('library_midi.si_svuotano_tracce_e_clip') +
                (dirty ? tx('library_midi.le_modifiche_non_salvate_andranno') : '') +
                tx('library_midi.azzera_tutto_riporta_anche_i');
            return dialogs.choice({ title: tx('library_midi.nuovo_progetto'), body: body, dismissId: 'no', actions: [
                    { id: 'all', label: tx('library_midi.azzera_tutto'), kind: 'danger' }, { id: 'tracks', label: tx('library_midi.solo_tracce_e_tempo') }, { id: 'no', label: tx('library_midi.annulla') }] })
                .then(function (id) {
                    if (id !== 'all' && id !== 'tracks') return null;
                    return api.request('POST', '/api/projects/new', { discard_changes: true, reset_parts: id === 'all' }).then(function (r) {
                        if (!r.ok) { toast(tx('library_midi.nuovo_progetto_non_creato') + errText(r), 'error'); return r; }
                        if (r.body && r.body.project_state) state.set('project', r.body.project_state);
                        if (MS.studio && MS.studio.showEmptyHint) MS.studio.showEmptyHint();
                        toast(id === 'all' ? tx('library_midi.nuovo_progetto_tutto_azzerato') : tx('library_midi.nuovo_progetto_tracce_e_tempo'), 'ok');
                        refreshDaw();
                        service.refresh();
                        return r;
                    });
                });
        }

        /* ── Sezione Libreria "Brani": esplora risorse ── */
        var view = null;         // {box, draw} della sezione aperta
        function redraw() {
            if (!view) return;
            if (!view.box.isConnected) { view = null; return; }
            view.draw();
        }
        service.subscribe(redraw);
        state.subscribe('project', redraw);

        function render(host) {
            host.textContent = '';
            // Contenitore proprio per ogni apertura: i listener si perdono con lui.
            var box = h('div', { class: 'lb-root' });
            host.appendChild(box);
            var cur = h('p', { class: 'lb-hero-name' });
            function btn(act, iconName, label, cls) {
                return h('button', { type: 'button', class: 'lv-btn' + (cls ? ' ' + cls : ''), 'data-song': act, title: label.trim() },
                    [icon(iconName), h('span', { class: 'lb-btn-label', text: label.trim() })]);
            }
            // Comandi del brano raggruppati: salvataggio | crea/importa | esporta.
            var buttons = h('div', { class: 'lb-toolbar', role: 'toolbar', 'aria-label': tx('library_midi.brani_midi') }, [
                h('div', { class: 'lb-group', role: 'group' }, [
                    btn('save', 'save', tx('library_midi.salva_2'), 'lv-btn-primary'),
                    btn('saveas', 'copy', tx('library_midi.salva_come_2'))]),
                h('div', { class: 'lb-group', role: 'group' }, [
                    btn('new', 'file', tx('library_midi.nuovo_brano_3')),
                    btn('import', 'upload', tx('library_midi.importa_dal_pc'))]),
                h('div', { class: 'lb-group', role: 'group' }, [
                    btn('export', 'file-export', tx('library_midi.esporta_midi_2')),
                    btn('audio', 'wave-square', tx('library_midi.esporta_audio_2'))])]);
            box.appendChild(h('div', { class: 'lb-hero' }, [
                h('div', { class: 'lb-hero-id' }, [
                    h('span', { class: 'lb-hero-ico' }, [icon('music')]),
                    h('div', { class: 'lb-hero-text' }, [h('span', { class: 'lb-kicker', text: tx('library_midi.brano_aperto_2').trim() }), cur])]),
                buttons]));
            var recText = h('span', { role: 'status' });
            var rec = h('div', { class: 'lb-status', hidden: true }, [h('span', { class: 'lb-status-dot', 'aria-hidden': 'true' }), recText,
                h('button', { type: 'button', class: 'lv-btn', 'data-song': 'audio-cancel' }, [icon('times'), tx('library_midi.annulla')])]);
            box.appendChild(rec);

            function open(it) {
                if (it.kind === 'audio') { download('/api/audio_files/' + encodeURIComponent(it.filename), it.filename); return; }
                (it.kind === 'midi' ? service.openMidi(it) : service.open(it.id, it.name)).then(function (r) { if (r && r.ok && MS.shell) MS.shell.closePanel(); });
            }
            var ex = explorer.create(box, {
                rootLabel: tx('library_midi.brani_midi'), icon: 'music', data: data, ops: ops,
                virtual: [{ path: MIDI_FOLDER, name: tx('library_midi.file_midi') }, { path: AUDIO_FOLDER, name: tx('library_midi.file_audio') }],
                emptyText: tx('library_midi.nessun_brano_salvato_sul_pi'),
                actions: function (it) {
                    var wait = service.isBusy();
                    if (it.kind === 'audio') {
                        var list = [{ id: 'download', label: tx('library_midi.scarica'), icon: 'download', kind: 'primary' }];
                        if (isWavName(it.filename)) list.push({ id: 'mp3', label: tx('library_midi.converti_mp3'), icon: 'file-audio', disabled: wait || audioBusy(service.audioJob()) });
                        list.push({ id: 'delete', label: tx('library_midi.elimina_2'), icon: 'trash', kind: 'danger', disabled: wait });
                        return list;
                    }
                    var out = [{ id: 'open', label: tx('library_midi.apri_2'), icon: 'folder-open', kind: 'primary', disabled: wait || it.invalid }];
                    if (it.kind === 'project') {
                        out.push({ id: 'rename', label: tx('library_midi.rinomina'), icon: 'pen', disabled: wait || it.invalid });
                        out.push({ id: 'move', label: tx('explorer.sposta_in'), icon: 'folder-open' });
                    }
                    out.push({ id: 'download', label: tx('library_midi.scarica'), icon: 'download' });
                    out.push({ id: 'delete', label: tx('library_midi.elimina_2'), icon: 'trash', kind: 'danger', disabled: wait });
                    return out;
                },
                onAction: function (act, it) {
                    var isMidi = it.kind === 'midi';
                    if (it.kind === 'audio') {
                        if (act === 'delete') service.removeAudio(it); else if (act === 'mp3') service.convertAudio(it); else open(it);
                        return;
                    }
                    if (act === 'open') open(it);
                    else if (act === 'rename') service.rename(it);
                    else if (act === 'delete') { if (isMidi) service.removeMidi(it); else service.remove(it); }
                    else if (act === 'download') {
                        if (isMidi) download('/api/daw/midi/download/' + encodeURIComponent(it.filename), it.filename);
                        else download('/api/projects/' + encodeURIComponent(it.id) + '/download', it.name + '.matsynth.json');
                    }
                },
                onActivate: function (it) { if (!it.invalid && !service.isBusy()) open(it); }
            });

            function draw() {
                var p = service.current();
                cur.textContent = '';
                cur.appendChild(h('strong', { class: p.id ? '' : 'lb-dim', text: p.id ? p.name : tx('library_midi.senza_nome_non_ancora_salvato') }));
                if (p.dirty) cur.appendChild(h('span', { class: 'lv-pill lv-pill-warn' }, [icon('pen'), tx('library_midi.modificato')]));
                var job = service.audioJob(), working = audioBusy(job), recording = working && job.state === 'recording';
                rec.hidden = !working;
                recText.textContent = !working ? ''
                    : recording ? tx('library_midi.audio_in_corso', { name: job.filename || '', time: timeText(job.elapsed), total: timeText(job.duration) })
                        : tx('library_midi.mp3_in_corso', { name: job.filename || '' });
                // Mentre registra il trasporto e' occupato (resta solo Salva); mentre converte si blocca solo un'altra esportazione.
                Array.prototype.forEach.call(buttons.querySelectorAll('button'), function (b) {
                    var what = b.getAttribute('data-song');
                    b.disabled = service.isBusy() || (recording && what !== 'save') || (working && what === 'audio');
                });
                ex.draw();
            }
            box.addEventListener('click', function (e) {
                var b = e.target.closest ? e.target.closest('[data-song]') : null;
                if (!b) return;
                var act = b.getAttribute('data-song');
                if (act === 'save') service.save();
                else if (act === 'saveas') service.saveAs('', ex.folder());
                else if (act === 'new') newProject();
                else if (act === 'import') pickAndImport(ex.folder());
                else if (act === 'export') service.exportMidi();
                else if (act === 'audio') service.exportAudio();
                else if (act === 'audio-cancel') service.cancelAudio();
            });
            view = { box: box, draw: draw };
            draw();
            service.refresh();            // dati freschi a ogni apertura
        }

        if (library && library.registerSection) library.registerSection('progetti', { title: tx('library_midi.brani_midi'), icon: 'music', render: render });

        MS.songs = {
            save: service.save, saveAs: service.saveAs, newProject: newProject, importFromPc: pickAndImport, reload: service.refresh,
            current: function () { return service.current().name || null; }, subscribe: service.subscribe
        };
    }

    return { init: init, createSongService: createSongService, songName: songName, normalizeList: normalizeList, sizeText: sizeText,
        isMidiName: isMidiName, timeText: timeText, audioWarningText: audioWarningText, MIDI_FOLDER: MIDI_FOLDER, AUDIO_FOLDER: AUDIO_FOLDER };
});
