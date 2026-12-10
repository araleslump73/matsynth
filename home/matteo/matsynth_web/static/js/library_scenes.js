/* MatSynth - library_scenes.js (fase ui-live)
 * Servizio Scene (elenco, salva, salva come, richiama, preferiti, rinomina, elimina), caricamento SoundFont con
 * stato osservabile, e le sezioni "Scene" e "SoundFont" della Libreria (sostituiscono i segnaposto della shell).
 *
 * Regole (contracts.md 2, 4, 8.2; piano sez. 5):
 *  - Ogni azione attende l'esito HTTP e lo mostra; timeout/rete = "esito non confermato", mai successo.
 *  - Richiamo scena = POST /api/scenes/<id>/recall, nessun reload e nessun riavvio. Si chiama direttamente e si
 *    decide in base a `error.code` (un 409 non ha effetti collaterali). Flusso:
 *      TRANSPORT_ACTIVE -> spiegazione + Stop esplicito (mai fermato in automatico)
 *      UNSAVED_CHANGES  -> Salva / Scarta / Annulla
 *      SOUNDFONT_CHANGE_REQUIRED -> conferma, carica il SoundFont (stato osservabile), poi richiama con
 *                          discard_changes:true (il caricamento rende di nuovo "modificata" la scena, 4.7: la
 *                          scelta Salva/Scarta e' gia' stata fatta prima del passo SoundFont)
 *      PORTS_UNAVAILABLE -> richiamo parziale SOLO dopo consenso (allow_partial)
 *      PARTIAL_APPLY     -> errore, mai successo.
 *  - Nessuna finestra nativa (confirm/prompt): dialoghi nella pagina con focus gestito (anche perche' bloccano il
 *    thread e i test automatici).
 *  - Durante un caricamento SoundFont si rilegge periodicamente lo stato, anche se l'evento socket si perde.
 *  - Le funzioni pure e il servizio (con dipendenze iniettate) sono provati con `node --test tests/js`. */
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
    var SF_WAIT_MS = 5000;
    var MAX_STEPS = 6;           // difesa da cicli di riprova

    /* ══════════════════ Parte pura ══════════════════ */

    function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }
    function norm(s) {
        var t = String(s === undefined || s === null ? '' : s).toLowerCase();
        return typeof t.normalize === 'function' ? t.normalize('NFD').replace(/[̀-ͯ]/g, '') : t;
    }

    // Ricerca per parole (tutte presenti) su nome e SoundFont, senza maiuscole/accenti.
    function filterScenes(list, query) {
        var words = norm(query).split(/\s+/).filter(Boolean);
        if (!words.length) return list.slice();
        return list.filter(function (s) {
            var hay = norm(s.name) + ' ' + norm(s.soundfont && s.soundfont.file ? s.soundfont.file : (typeof s.soundfont === 'string' ? s.soundfont : ''));
            return words.every(function (w) { return hay.indexOf(w) >= 0; });
        });
    }

    function favoriteScenes(list) { return list.filter(function (s) { return s.valid !== false && s.favorite; }); }

    // Scena precedente/successiva rispetto alla corrente, nell'ordine della Libreria; salta le scene non valide.
    // Senza scena corrente: successiva = prima, precedente = ultima. Ai bordi si ferma (nessun giro).
    function neighborScene(list, currentId, dir) {
        var valid = list.filter(function (s) { return s.valid !== false; });
        if (!valid.length) return null;
        var idx = -1;
        for (var i = 0; i < valid.length; i++) if (valid[i].id === currentId) { idx = i; break; }
        if (idx < 0) return dir > 0 ? valid[0] : valid[valid.length - 1];
        var n = idx + (dir > 0 ? 1 : -1);
        return n >= 0 && n < valid.length ? valid[n] : null;
    }

    function soundfontFile(sf) { return sf && sf.file ? sf.file : null; }

    // Testo e tono dello stato SoundFont (4.6). `tone` + prefisso testuale: non solo colore.
    function soundfontView(sf) {
        if (!sf) return { tone: 'dim', text: tx('library_scenes.stato_soundfont_non_ancora_letto') };
        var f = sf.file ? ' «' + sf.file + '»' : '';
        switch (sf.state) {
            case 'loaded': return { tone: 'ok', text: tx('library_scenes.caricato') + f + '.' };
            case 'loading': return { tone: 'busy', text: tx('library_scenes.caricamento_in_corso') + f + '…' };
            case 'failed': return { tone: 'error', text: tx('library_scenes.caricamento_non_riuscito') + f + (sf.error ? ': ' + sf.error : '.') };
            case 'unknown': return { tone: 'warn', text: tx('library_scenes.stato_sconosciuto_console_fluidsyn') };
            default: return { tone: 'dim', text: tx('library_scenes.nessuna_verifica_ancora') + (sf.file ? tx('library_scenes.ultimo') + sf.file + ')' : '') + '.' };
        }
    }

    function transportBusy(tr) { return !!(tr && (tr.is_playing || tr.is_recording)); }
    function transportWhat(tr) { return tr && tr.is_recording ? 'Record' : 'Play'; }

    function partList(details) {
        var arr = details && Array.isArray(details.parts) ? details.parts : [];
        return arr.map(function (p) {
            var alias = p.alias ? ' (' + p.alias + ')' : '';
            var st = { missing: tx('library_scenes.assente'), ambiguous: tx('library_scenes.ambigua'), unbound: tx('library_scenes.non_associata'), offline: tx('library_scenes.errore'), unavailable: tx('library_scenes.non_disponibile') }[p.status] || p.status || tx('library_scenes.non_disponibile');
            return tx('library_scenes.parte') + ((p.part_id | 0) + 1) + alias + ': ' + st;
        });
    }

    var SCENE_ERRORS = {
        NAME_EXISTS: tx('library_scenes.esiste_gia_una_scena_con'),
        NOT_FOUND: tx('library_scenes.la_scena_non_esiste_piu'),
        VALIDATION_FAILED: tx('library_scenes.la_scena_non_e_valida'),
        UNSUPPORTED_VERSION: tx('library_scenes.la_scena_e_stata_salvata'),
        SOUNDFONT_LOADING: tx('library_scenes.un_soundfont_e_in_caricamento'),
        SOUNDFONT_MISSING: tx('library_scenes.il_soundfont_richiesto_non_e'),
        DISK_FULL: tx('library_scenes.disco_pieno_nulla_e_stato'),
        DISK_ERROR: tx('library_scenes.errore_di_scrittura_il_file')
    };

    /* ══════════════════ Servizio (dipendenze iniettate) ══════════════════
     * env = {api, state, ui, errorText, setTimeout, clearTimeout, afterRecall?}
     * ui  = {choice(opts)->Promise<id>, prompt(opts)->Promise<string|null>, progress(opts)->{update,close}, notify(msg, kind)} */
    function createSceneService(env) {
        var api = env.api, state = env.state, ui = env.ui;
        var setT = env.setTimeout || function (fn, ms) { return setTimeout(fn, ms); };
        var clearT = env.clearTimeout || function (t) { clearTimeout(t); };
        var errText = env.errorText || function (r) { return r && r.error ? r.error.message : tx('library_scenes.errore_2'); };

        var scenes = [];
        var folders = [];
        var loaded = false;
        var loadError = null;
        var busy = false;
        var pendingRefresh = null;
        var listeners = [];

        function emit() { listeners.slice().forEach(function (fn) { try { fn(); } catch (e) { if (typeof console !== 'undefined') console.error('[scenes]', e); } }); }
        function subscribe(fn) {
            listeners.push(fn);
            return function () { var i = listeners.indexOf(fn); if (i >= 0) listeners.splice(i, 1); };
        }
        function msg(r) { return errText(r, SCENE_ERRORS); }
        function enc(id) { return encodeURIComponent(id); }
        function byId(id) { for (var i = 0; i < scenes.length; i++) if (scenes[i].id === id) return scenes[i]; return null; }

        function sameScene(a, b) { return !!a && !!b && a.scene_id === b.scene_id && a.name === b.name && !!a.dirty === !!b.dirty; }

        // Elenco: si legge a ogni apertura della Libreria e dopo ogni modifica, mai a ogni cambio vista.
        function refresh() {
            if (pendingRefresh) return pendingRefresh;
            pendingRefresh = api.request('GET', '/api/scenes').then(function (r) {
                pendingRefresh = null;
                if (r.ok && r.body && Array.isArray(r.body.scenes)) {
                    scenes = r.body.scenes;
                    folders = Array.isArray(r.body.folders) ? r.body.folders : [];
                    loaded = true;
                    loadError = null;
                    if (isObj(r.body.current) && !sameScene(r.body.current, state.get('scene'))) state.set('scene', r.body.current);
                } else {
                    loadError = tx('library_scenes.elenco_scene_non_letto') + msg(r);
                }
                emit();
                return { ok: r.ok };
            });
            return pendingRefresh;
        }

        function resyncState() {
            // Dopo un esito sconosciuto (2.6): si rilegge lo stato autoritativo, senza ripetere l'azione.
            return Promise.all([
                api.request('GET', '/api/scenes/current').then(function (r) {
                    if (r.ok && r.body && isObj(r.body.scene_state)) state.set('scene', r.body.scene_state);
                }),
                api.request('GET', '/api/parts').then(function (r) {
                    if (r.ok && r.body && Array.isArray(r.body.parts)) {
                        state.set('parts', { source: 'api', items: r.body.parts, runtime: r.body.runtime || [], conflicts: r.body.conflicts || [] });
                    }
                })
            ]);
        }

        function problem(title, lines, extra) {
            return ui.choice({ title: title, body: lines, actions: [{ id: 'ok', label: tx('library_scenes.chiudi'), kind: 'primary' }].concat(extra || []), dismissId: 'ok' });
        }

        /* ── Trasporto ── */
        function stopTransport() {
            return api.command('transport_cmd', { cmd: 'stop_all' }, { method: 'POST', url: '/api/daw/stop_all' }).then(function (r) {
                if (r.ok) ui.notify('Riproduzione/registrazione fermata.', 'ok');
                else ui.notify(tx('library_scenes.stop_non_riuscito') + msg(r), 'error');
                return r;
            });
        }

        function transportDialog(what) {
            return ui.choice({
                title: what + tx('library_scenes.in_corso'),
                body: [tx('library_scenes.il_richiamo_di_una_scena'),
                       tx('library_scenes.matsynth_non_ferma_nulla_da')],
                actions: [{ id: 'stop', label: tx('library_scenes.stop'), kind: 'primary' }, { id: 'close', label: tx('library_scenes.chiudi') }],
                dismissId: 'close'
            }).then(function (id) { return id === 'stop' ? stopTransport() : null; });
        }

        /* ── SoundFont ── */
        function waitSoundfont(file, prog) {
            return new Promise(function (resolve) {
                var done = false, unsub = null, timer = null;
                function finish(res) {
                    if (done) return;
                    done = true;
                    if (unsub) unsub();
                    clearT(timer);
                    prog.close();
                    resolve(res);
                }
                function check(sf) {
                    if (done || !sf) return;
                    if (sf.state === 'loaded' && sf.file === file) finish({ ok: true });
                    else if (sf.file === file && (sf.state === 'failed' || sf.state === 'unknown')) finish({ ok: false, unknown: sf.state === 'unknown', message: soundfontView(sf).text });
                    else prog.update(tx('library_scenes.caricamento_di') + file + tx('library_scenes.in_corso_2'));
                }
                function poll() {
                    var before = state.get('soundfont');
                    api.request('GET', '/api/soundfont/status').then(function (r) {
                        if (done) return;
                        if (!r.ok || !r.body || !r.body.soundfont) {
                            finish({ ok: false, unknown: true, message: tx('library_scenes.esito_non_confermato_il_soundfont') });
                            return;
                        }
                        if (state.get('soundfont') === before) state.set('soundfont', r.body.soundfont);
                        if (!done) timer = setT(poll, SF_WAIT_MS);
                    });
                }
                unsub = state.subscribe('soundfont', check);
                check(state.get('soundfont'));
                if (!done) timer = setT(poll, SF_WAIT_MS);
            });
        }

        // Avvia il caricamento e attende lo stato `loaded` reale (4.6): 202 non significa "caricato".
        function loadSoundfont(file) {
            var prog = ui.progress({ title: tx('library_scenes.caricamento_soundfont'), text: tx('library_scenes.invio_del_comando_per') + file + '»…' });
            var before = state.get('soundfont');
            return api.request('POST', '/api/soundfont/load', { file: file }).then(function (r) {
                if (!r.ok) {
                    prog.close();
                    return { ok: false, message: msg(r), error: r.error, unknown: !!r.unknown_outcome };
                }
                if (state.get('soundfont') === before && r.body && isObj(r.body.job)) state.set('soundfont', r.body.job);
                return waitSoundfont(file, prog);
            });
        }

        /* ── File SoundFont: upload e cancellazione ── */
        function uploadSoundfont(file, folder) {
            if (!/\.sf[23]$/i.test(file.name)) {
                return problem(tx('library_scenes.sf_upload_non_riuscito'), [tx('library_scenes.sf_serve_sf2')]).then(function () { return { ok: false }; });
            }
            var job = null;
            var prog = ui.progress({ title: tx('library_scenes.sf_upload'), text: tx('library_scenes.sf_invio', { file: file.name, pct: 0 }),
                hint: tx('library_scenes.sf_non_chiudere'), onCancel: function () { if (job) job.abort(); } });
            job = api.upload('/api/soundfonts/' + enc(file.name) + (folder ? '?folder=' + enc(folder) : ''), file, function (sent, total) {
                prog.update(tx('library_scenes.sf_invio', { file: file.name, pct: Math.floor(sent * 100 / total) }));
            });
            return job.promise.then(function (r) {
                prog.close();
                if (r.ok) {
                    var saved = (r.body && r.body.file) || file.name;
                    ui.notify(tx('library_scenes.sf_aggiunto', { file: saved }), 'ok');
                    return { ok: true, file: saved };
                }
                var why = r.error && r.error.code === 'NAME_EXISTS' ? tx('library_scenes.sf_esiste') : msg(r);   // msg() parlerebbe di scene
                return problem(tx('library_scenes.sf_upload_non_riuscito'), [why]).then(function () { return { ok: false, error: r.error }; });
            });
        }

        function deleteSoundfont(file) {
            return ui.choice({
                title: tx('library_scenes.sf_eliminare', { file: file }),
                body: [tx('library_scenes.sf_eliminare_testo')],
                actions: [{ id: 'go', label: tx('library_scenes.elimina'), kind: 'danger' }, { id: 'cancel', label: tx('library_scenes.annulla') }],
                dismissId: 'cancel'
            }).then(function (id) {
                if (id !== 'go') return { ok: false, cancelled: true };
                return api.request('DELETE', '/api/soundfonts/' + String(file).split('/').map(enc).join('/')).then(function (r) {
                    if (r.ok) ui.notify(tx('library_scenes.sf_eliminato', { file: file }), 'ok');
                    else ui.notify(tx('library_scenes.sf_non_eliminato') + msg(r), 'error');
                    return { ok: r.ok };
                });
            });
        }

        /* ── Salva / Salva come ── */
        function reportSaved(r, what) {
            var warns = r.warnings || [];
            if (warns.length) ui.notify(what + tx('library_scenes.con_avvisi') + warns.map(function (w) { return w.message; }).join(' '), 'warn');
            else ui.notify(what + '.', 'ok');
        }

        // Con la pagina: l'esplora risorse (nome e cartella). Senza (test): la sola richiesta del nome.
        function saveAs(initialName, initialFolder) {
            var ask = ui.saveScene ? ui.saveScene(initialName || '', initialFolder)
                : ui.prompt({ title: tx('library_scenes.salva_scena_come'), label: tx('library_scenes.nome_della_scena_max_64'), value: initialName || '', maxLength: 64, confirmLabel: tx('library_scenes.salva') })
                    .then(function (name) { return name === null ? null : { name: name }; });
            return ask.then(function (a) {
                if (!a) return { ok: false, cancelled: true };
                return postScene(a.name, null, a.folder);
            });
        }

        function postScene(name, overwriteId, folder) {
            var body = { name: name };
            if (overwriteId) body.overwrite_id = overwriteId;
            if (typeof folder === 'string') body.folder = folder;
            return api.request('POST', '/api/scenes', body).then(function (r) {
                if (r.ok) {
                    reportSaved(r, overwriteId ? tx('library_scenes.scena') + name + tx('library_scenes.sovrascritta') : tx('library_scenes.scena') + name + tx('library_scenes.salvata'));
                    return refresh().then(function () { return { ok: true, scene: r.body && r.body.scene }; });
                }
                var code = r.error && r.error.code;
                if (code === 'NAME_EXISTS' && r.error.details && r.error.details.existing_id) {
                    var existing = r.error.details.existing_id;
                    return ui.choice({
                        title: tx('library_scenes.esiste_gia_una_scena_con_2'),
                        body: [tx('library_scenes.una_scena') + name + tx('library_scenes.esiste_gia_sovrascriverla_la_sosti')],
                        actions: [{ id: 'overwrite', label: tx('library_scenes.sovrascrivi'), kind: 'danger' }, { id: 'rename', label: tx('library_scenes.cambia_nome'), kind: 'primary' }, { id: 'cancel', label: tx('library_scenes.annulla') }],
                        dismissId: 'cancel'
                    }).then(function (id) {
                        if (id === 'overwrite') return postScene(name, existing, folder);
                        if (id === 'rename') return saveAs(name, folder);
                        return { ok: false, cancelled: true };
                    });
                }
                if (r.unknown_outcome) resyncState();
                return problem(tx('library_scenes.salvataggio_non_riuscito'), [msg(r)]).then(function () { return { ok: false, error: r.error }; });
            });
        }

        function saveCurrent(o) {
            var cur = state.get('scene');
            if (!cur || !cur.scene_id) return saveAs('');
            function put() {
                return api.request('PUT', '/api/scenes/' + enc(cur.scene_id), {}).then(function (r) {
                    if (r.ok) {
                        reportSaved(r, tx('library_scenes.scena') + cur.name + tx('library_scenes.salvata'));
                        return refresh().then(function () { return { ok: true }; });
                    }
                    if (r.unknown_outcome) resyncState();
                    return problem(tx('library_scenes.salvataggio_non_riuscito'), [msg(r)]).then(function () { return { ok: false, error: r.error }; });
                });
            }
            if (o && o.confirmed) return put();
            return ui.choice({
                title: tx('library_scenes.salva_scena'),
                body: [tx('library_scenes.sovrascrivere_la_scena') + (cur.name || cur.scene_id) + tx('library_scenes.con_lo_stato_attuale_dei')],
                actions: [{ id: 'save', label: tx('library_scenes.sovrascrivi'), kind: 'primary' }, { id: 'cancel', label: tx('library_scenes.annulla') }],
                dismissId: 'cancel'
            }).then(function (id) { return id === 'save' ? put() : { ok: false, cancelled: true }; });
        }

        /* ── Richiamo ── */
        function recall(id) {
            if (busy) return Promise.resolve({ ok: false, reason: 'busy' });
            var sc = byId(id);
            var name = sc ? sc.name : id;
            var opts = { discard_changes: false, allow_partial: false };
            var steps = 0;
            busy = true;
            emit();

            function done(res) { busy = false; emit(); return res; }

            function step() {
                steps += 1;
                if (steps > MAX_STEPS) return Promise.resolve({ ok: false, reason: 'loop' });
                var tr = state.get('transport');
                // Controllo anticipato: nessuna richiesta inutile se Play/Record e' gia' noto. Il server resta l'autorita'.
                if (transportBusy(tr)) return transportDialog(transportWhat(tr)).then(function () { return { ok: false, reason: 'transport' }; });
                return api.request('POST', '/api/scenes/' + enc(id) + '/recall', { discard_changes: opts.discard_changes, allow_partial: opts.allow_partial }).then(handle);
            }

            function handle(r) {
                if (r.ok) return success(r);
                var code = r.error && r.error.code;
                var det = (r.error && r.error.details) || {};
                if (r.unknown_outcome) {
                    resyncState();
                    return problem(tx('library_scenes.esito_non_confermato'), [tx('library_scenes.il_richiamo_di') + name + tx('library_scenes.potrebbe_essere_stato_eseguito_opp'), msg(r)])
                        .then(function () { return { ok: false, reason: 'unknown' }; });
                }
                switch (code) {
                    case 'TRANSPORT_ACTIVE':
                        return transportDialog(det.is_recording ? 'Record' : 'Play').then(function () { return { ok: false, reason: 'transport' }; });
                    case 'OPERATION_IN_PROGRESS':
                        // Un altro dispositivo sta salvando/aprendo: avviso breve, nessuna riprova automatica.
                        ui.notify(msg(r), 'warn');
                        return { ok: false, reason: 'busy' };
                    case 'UNSAVED_CHANGES':
                        return ui.choice({
                            title: tx('library_scenes.modifiche_non_salvate'),
                            body: [tx('library_scenes.la_scena_attuale_e_stata') + name + tx('library_scenes.le_modifiche_andrebbero_perse')],
                            actions: [{ id: 'save', label: tx('library_scenes.salva_e_richiama'), kind: 'primary' }, { id: 'discard', label: tx('library_scenes.scarta_e_richiama'), kind: 'danger' }, { id: 'cancel', label: tx('library_scenes.annulla') }],
                            dismissId: 'cancel'
                        }).then(function (choice) {
                            if (choice === 'discard') { opts.discard_changes = true; return step(); }
                            if (choice === 'save') {
                                return saveCurrent({ confirmed: true }).then(function (res) {
                                    return res.ok ? step() : { ok: false, reason: res.cancelled ? 'cancelled' : 'save-failed' };
                                });
                            }
                            return { ok: false, reason: 'cancelled' };
                        });
                    case 'SOUNDFONT_CHANGE_REQUIRED':
                        return ui.choice({
                            title: tx('library_scenes.serve_un_altro_soundfont'),
                            body: ['«' + name + tx('library_scenes.usa_il_soundfont') + det.required + '»' + (det.loaded ? tx('library_scenes.ora_e_caricato') + det.loaded + '»' : '') + '.',
                                   tx('library_scenes.caricarlo_interrompe_il_suono_per')],
                            actions: [{ id: 'go', label: tx('library_scenes.carica_soundfont_e_richiama'), kind: 'primary' }, { id: 'cancel', label: tx('library_scenes.annulla') }],
                            dismissId: 'cancel'
                        }).then(function (choice) {
                            if (choice !== 'go') return { ok: false, reason: 'cancelled' };
                            return loadSoundfont(det.required).then(function (res) {
                                if (!res.ok) {
                                    return problem(res.unknown ? tx('library_scenes.esito_non_confermato_il_soundfont') : tx('library_scenes.soundfont_non_caricato'), [res.message || tx('library_scenes.caricamento_non_riuscito_2'), tx('library_scenes.la_scena_non_e_stata')]).then(function () { return { ok: false, reason: 'soundfont' }; });
                                }
                                // 4.7: il caricamento ha reso di nuovo "modificata" la scena; la decisione e' gia' stata presa.
                                opts.discard_changes = true;
                                return step();
                            });
                        });
                    case 'SOUNDFONT_MISSING':
                        return problem(tx('library_scenes.soundfont_mancante'), ['«' + name + tx('library_scenes.richiede') + det.required + tx('library_scenes.che_non_e_presente_sul')]).then(function () { return { ok: false, reason: 'missing' }; });
                    case 'PORTS_UNAVAILABLE':
                        return ui.choice({
                            title: tx('library_scenes.alcune_destinazioni_non_sono_dispo'),
                            body: ['Questi strumenti non sono raggiungibili:'].concat(partList(det), ['Puoi richiamare la scena solo in parte: le parti non disponibili vengono saltate (mantengono la configurazione salvata, nulla viene inviato e nessun altro strumento le sostituisce).']),
                            actions: [{ id: 'partial', label: tx('library_scenes.richiama_solo_in_parte'), kind: 'primary' }, { id: 'cancel', label: tx('library_scenes.annulla') }],
                            dismissId: 'cancel'
                        }).then(function (choice) {
                            if (choice !== 'partial') return { ok: false, reason: 'cancelled' };
                            opts.allow_partial = true;
                            return step();
                        });
                    case 'PARTIAL_APPLY':
                        resyncState();
                        return problem(tx('library_scenes.scena_applicata_solo_in_parte'), [
                            tx('library_scenes.il_richiamo_di') + name + tx('library_scenes.si_e_interrotto_a_meta'),
                            det.failed_parts && det.failed_parts.length ? tx('library_scenes.parti_non_riuscite') + det.failed_parts.map(function (p) { return p + 1; }).join(', ') + '.' : '',
                            tx('library_scenes.la_configurazione_desiderata_e_sta')].filter(Boolean))
                            .then(function () { return { ok: false, reason: 'partial-apply' }; });
                    default:
                        if (code === 'NOT_FOUND') refresh();
                        return problem(tx('library_scenes.richiamo_non_riuscito'), [msg(r)]).then(function () { return { ok: false, reason: 'error', error: r.error }; });
                }
            }

            function success(r) {
                var warns = r.warnings || [];
                if (warns.length) ui.notify(tx('library_scenes.scena') + name + tx('library_scenes.richiamata_con_avvisi') + warns.map(function (w) { return w.message; }).join(' '), 'warn');
                else ui.notify(tx('library_scenes.scena') + name + tx('library_scenes.richiamata'), 'ok');
                // Lo stato arriva anche da eventi; la rilettura copre il caso di socket assente.
                return resyncState().then(refresh).then(function () { return { ok: true, warnings: warns }; });
            }

            return step().then(done, function (e) { busy = false; emit(); throw e; });
        }

        /* ── Preferiti, rinomina, elimina ── */
        function toggleFavorite(id) {
            var sc = byId(id);
            if (!sc) return Promise.resolve({ ok: false });
            var want = !sc.favorite;
            return api.request('PATCH', '/api/scenes/' + enc(id), { favorite: want }).then(function (r) {
                if (!r.ok) { ui.notify(tx('library_scenes.preferito_non_aggiornato') + msg(r), 'error'); if (r.unknown_outcome) refresh(); return { ok: false }; }
                sc.favorite = want;
                emit();
                return { ok: true, favorite: want };
            });
        }

        function rename(id) {
            var sc = byId(id);
            if (!sc) return Promise.resolve({ ok: false });
            return ui.prompt({ title: tx('library_scenes.rinomina_scena'), label: tx('library_scenes.nuovo_nome_max_64_caratteri'), value: sc.name, maxLength: 64, confirmLabel: tx('library_scenes.rinomina') }).then(function (name) {
                if (name === null || name === sc.name) return { ok: false, cancelled: true };
                return api.request('PATCH', '/api/scenes/' + enc(id), { name: name }).then(function (r) {
                    if (!r.ok) {
                        if (r.unknown_outcome) refresh();
                        return problem(tx('library_scenes.rinomina_non_riuscita'), [msg(r)]).then(function () { return { ok: false }; });
                    }
                    ui.notify(tx('library_scenes.scena_rinominata_in') + name + '».', 'ok');
                    return refresh().then(function () { return { ok: true }; });
                });
            });
        }

        function remove(id) {
            var sc = byId(id);
            var name = sc ? sc.name : id;
            return ui.choice({
                title: tx('library_scenes.eliminare_la_scena'),
                body: ['«' + name + tx('library_scenes.verra_eliminata_dal_dispositivo_e')],
                actions: [{ id: 'del', label: tx('library_scenes.elimina'), kind: 'danger' }, { id: 'cancel', label: tx('library_scenes.annulla'), kind: 'primary' }],
                dismissId: 'cancel'
            }).then(function (choice) {
                if (choice !== 'del') return { ok: false, cancelled: true };
                return api.request('DELETE', '/api/scenes/' + enc(id)).then(function (r) {
                    if (!r.ok) {
                        if (r.unknown_outcome) refresh();
                        return problem(tx('library_scenes.eliminazione_non_riuscita'), [msg(r)]).then(function () { return { ok: false }; });
                    }
                    ui.notify(tx('library_scenes.scena') + name + tx('library_scenes.eliminata'), 'ok');
                    return refresh().then(function () { return { ok: true }; });
                });
            });
        }

        return {
            subscribe: subscribe, refresh: refresh, list: function () { return scenes; }, byId: byId,
            folders: function () { return folders; },
            isLoaded: function () { return loaded; }, loadError: function () { return loadError; }, isBusy: function () { return busy; },
            recall: recall, saveCurrent: saveCurrent, saveAs: saveAs, toggleFavorite: toggleFavorite, rename: rename, remove: remove,
            loadSoundfont: loadSoundfont, uploadSoundfont: uploadSoundfont, deleteSoundfont: deleteSoundfont, stopTransport: stopTransport, resyncState: resyncState
        };
    }

    /* ══════════════════ DOM: dialoghi in pagina ══════════════════ */
    function createDialogUi(doc, win, toast) {
        var uid = 0;
        var chain = Promise.resolve();
        var current = null;          // {overlay, dialog, dismiss, restore}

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

        function focusables(dlg) {
            var list = dlg.querySelectorAll('button, input, select, textarea, [tabindex]:not([tabindex="-1"])');
            var out = [];
            for (var i = 0; i < list.length; i++) if (!list[i].disabled && list[i].offsetParent !== null) out.push(list[i]);
            return out;
        }

        // Registrato UNA volta in fase di cattura su window: precede il listener di document della shell, cosi' Esc
        // chiude solo il dialogo e non anche la Libreria aperta sotto.
        var wired = false;
        function wire() {
            if (wired) return;
            wired = true;
            win.addEventListener('keydown', function (e) {
                if (!current) return;
                if (e.key === 'Escape') {
                    e.preventDefault(); e.stopPropagation();
                    if (current.dismiss) current.dismiss();
                } else if (e.key === 'Tab') {
                    var f = focusables(current.dialog);
                    if (!f.length) { e.preventDefault(); return; }
                    var first = f[0], last = f[f.length - 1];
                    if (e.shiftKey && doc.activeElement === first) { e.preventDefault(); last.focus(); }
                    else if (!e.shiftKey && doc.activeElement === last) { e.preventDefault(); first.focus(); }
                    else if (!current.dialog.contains(doc.activeElement)) { e.preventDefault(); first.focus(); }
                    e.stopPropagation();
                }
            }, true);
        }

        function open(title, bodyNodes, actionNodes, dismiss) {
            wire();
            uid += 1;
            var tid = 'lv-dlg-t' + uid;
            var dlg = h('div', { class: 'lv-dlg', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': tid }, [
                h('h3', { id: tid, class: 'lv-dlg-title', text: title }),
                h('div', { class: 'lv-dlg-body' }, bodyNodes),
                actionNodes.length ? h('div', { class: 'lv-dlg-actions' }, actionNodes) : null
            ]);
            var overlay = h('div', { class: 'lv-dlg-overlay' }, [dlg]);
            var restore = doc.activeElement;
            doc.body.appendChild(overlay);
            current = { overlay: overlay, dialog: dlg, dismiss: dismiss, restore: restore };
            return current;
        }

        function close(inst) {
            if (!inst || !inst.overlay.parentNode) return;
            inst.overlay.parentNode.removeChild(inst.overlay);
            if (current === inst) current = null;
            if (inst.restore && typeof inst.restore.focus === 'function' && doc.contains(inst.restore)) inst.restore.focus();
        }

        function choice(o) {
            chain = chain.then(function () {
                return new Promise(function (resolve) {
                    var inst;
                    function pick(id) { close(inst); resolve(id); }
                    var body = (Array.isArray(o.body) ? o.body : [o.body]).filter(Boolean).map(function (t) { return h('p', { text: t }); });
                    var btns = o.actions.map(function (a) {
                        var b = h('button', { type: 'button', class: 'lv-btn' + (a.kind ? ' lv-btn-' + a.kind : ''), text: a.label });
                        b.addEventListener('click', function () { pick(a.id); });
                        return b;
                    });
                    inst = open(o.title, body, btns, function () { pick(o.dismissId); });
                    // Il primo focus va sull'azione piu' sicura (non distruttiva) quando c'e' un'azione primaria.
                    var primary = null;
                    o.actions.forEach(function (a, i) { if (!primary && a.kind === 'primary') primary = btns[i]; });
                    (primary || btns[0]).focus();
                });
            });
            return chain;
        }

        function prompt(o) {
            chain = chain.then(function () {
                return new Promise(function (resolve) {
                    var inst;
                    function finish(v) { close(inst); resolve(v); }
                    var id = 'lv-dlg-in' + uid;
                    var input = h('input', { type: 'text', class: 'lv-input', id: id, maxlength: o.maxLength || 64, value: o.value || '', autocomplete: 'off' });
                    var err = h('p', { class: 'lv-dlg-error', role: 'alert' });
                    var ok = h('button', { type: 'button', class: 'lv-btn lv-btn-primary', text: o.confirmLabel || 'OK' });
                    var cancel = h('button', { type: 'button', class: 'lv-btn', text: tx('library_scenes.annulla') });
                    function submit() {
                        var v = input.value.trim();
                        if (!v) { err.textContent = tx('library_scenes.inserisci_un_nome'); input.focus(); return; }
                        if (o.maxLength && v.length > o.maxLength) { err.textContent = tx('library_scenes.massimo') + o.maxLength + tx('library_scenes.caratteri'); return; }
                        finish(v);
                    }
                    ok.addEventListener('click', submit);
                    cancel.addEventListener('click', function () { finish(null); });
                    input.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); submit(); } });
                    inst = open(o.title, [h('label', { for: id, class: 'lv-label', text: o.label }), input, err], [ok, cancel], function () { finish(null); });
                    input.focus();
                    input.select();
                });
            });
            return chain;
        }

        function progress(o) {
            // Non entra in coda: e' un indicatore di attesa tra due dialoghi, senza Esc; solo `onCancel` aggiunge Annulla.
            var text = h('p', { role: 'status', 'aria-live': 'polite', text: o.text });
            var actions = [];
            if (o.onCancel) {
                var cancel = h('button', { type: 'button', class: 'lv-btn', text: tx('library_scenes.annulla') });
                cancel.addEventListener('click', o.onCancel);
                actions.push(cancel);
            }
            var inst = open(o.title, [text, h('p', { class: 'lv-dlg-hint', text: o.hint || tx('library_scenes.non_chiudere_la_pagina_il') })], actions, null);
            return {
                update: function (t) { if (text.textContent !== t) text.textContent = t; },
                close: function () { close(inst); }
            };
        }

        // Contenuto libero (esplora risorse di "Salva come"): build(done) -> {body, actions, focus, dismiss}.
        function custom(o) {
            chain = chain.then(function () {
                return new Promise(function (resolve) {
                    var inst = null;
                    var parts = o.build(function (v) { close(inst); resolve(v); });
                    inst = open(o.title, parts.body, parts.actions, parts.dismiss);
                    if (o.wide) inst.dialog.classList.add('lv-dlg-wide');
                    if (parts.focus) parts.focus.focus();
                });
            });
            return chain;
        }

        return { choice: choice, prompt: prompt, progress: progress, custom: custom, notify: toast };
    }

    /* ══════════════════ DOM: sezioni della Libreria ══════════════════ */
    function init(MS) {
        var doc = root.document;
        var api = MS.api, state = MS.state, library = MS.library, partPanel = MS.partPanel;
        if (!api || !state || !doc) return;

        function toast(m, kind) { if (MS.shell && MS.shell.toast) MS.shell.toast(m, kind); }
        var ui = createDialogUi(doc, root, toast);
        MS.dialogs = ui;            // dialoghi in pagina condivisi (Brani MIDI di Studio)
        var service = createSceneService({ api: api, state: state, ui: ui, errorText: partPanel ? partPanel.errorText : null });
        var explorer = MS.explorer;
        var folderOps = explorer.folderOps(api, 'scenes', function (r) { return partPanel ? partPanel.errorText(r) : tx('library_scenes.errore'); }, service.refresh);

        function sceneData() {
            var cur = state.get('scene') || {};
            return {
                folders: service.folders(), loading: !service.isLoaded() && !service.loadError(), error: service.loadError(),
                items: service.list().map(function (sc) {
                    var sf = sc.soundfont && sc.soundfont.file ? sc.soundfont.file : (typeof sc.soundfont === 'string' && sc.soundfont ? sc.soundfont : tx('library_scenes.non_specificato'));
                    var badges = [];
                    if (cur.scene_id === sc.id) badges.push({ text: tx('library_scenes.attuale') });
                    if (sc.favorite) badges.push({ text: '★', title: tx('library_scenes.preferita_2'), tone: 'warn' });
                    if (sc.source === 'legacy') badges.push({ text: tx('library_scenes.preset_legacy'), title: tx('library_scenes.preset_del_vecchio_formato_al'), tone: 'dim' });
                    return { id: sc.id, name: sc.name, folder: sc.folder || '', current: cur.scene_id === sc.id, invalid: sc.valid === false, badges: badges,
                        favorite: !!sc.favorite,
                        meta: sc.valid === false ? tx('library_scenes.non_valida') + (sc.error && sc.error.message ? sc.error.message : tx('library_scenes.file_illeggibile'))
                            : [tx('library_scenes.soundfont') + sf, sc.modified].filter(Boolean).join(' · ') };
                })
            };
        }
        ui.saveScene = function (name, folder) {
            var cur = service.byId((state.get('scene') || {}).scene_id);
            service.refresh();
            return explorer.saveDialog(ui, {
                title: tx('library_scenes.salva_scena_come'), label: tx('library_scenes.nome_della_scena_max_64'), confirmLabel: tx('library_scenes.salva'),
                value: name, folder: typeof folder === 'string' ? folder : (cur ? cur.folder || '' : ''),
                rootLabel: tx('library_scenes.scene_2'), icon: 'sliders-h', data: sceneData, ops: folderOps, subscribe: service.subscribe });
        };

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
        function setText(n, t) { if (n && n.textContent !== t) n.textContent = t; }

        /* ── Sezione Scene: esplora risorse ── */
        var sceneView = null;       // {box, draw} della sezione aperta (una sola alla volta)

        function drawScenes() {
            if (!sceneView) return;
            if (!sceneView.box.isConnected) { sceneView = null; return; }
            sceneView.draw();
        }

        function renderScenes(host, ctx) {
            ctx = ctx || {};
            // Contenitore proprio per ogni apertura: i listener si perdono con lui (il corpo della Libreria e' condiviso).
            var box = h('div', { class: 'lb-root' });
            host.appendChild(box);
            var cur = h('p', { class: 'lb-hero-name' });
            var saveB = h('button', { type: 'button', class: 'lv-btn lv-btn-primary' }, [icon('save'), h('span', { class: 'lb-btn-label' })]);
            var saveAsB = h('button', { type: 'button', class: 'lv-btn' }, [icon('copy'), h('span', { class: 'lb-btn-label', text: tx('library_scenes.salva_come_nuova').trim() })]);
            var stopRow = h('div', { class: 'lv-notice', role: 'status', hidden: true });
            box.appendChild(h('div', { class: 'lb-hero' }, [
                h('div', { class: 'lb-hero-id' }, [
                    h('span', { class: 'lb-hero-ico' }, [icon('sliders-h')]),
                    h('div', { class: 'lb-hero-text' }, [h('span', { class: 'lb-kicker', text: tx('library_scenes.scena_attuale') }), cur])]),
                h('div', { class: 'lb-toolbar', role: 'toolbar', 'aria-label': tx('library_scenes.scene_2') }, [
                    h('div', { class: 'lb-group', role: 'group' }, [saveB, saveAsB])])]));
            box.appendChild(stopRow);

            function recall(id) { service.recall(id).then(function (r) { if (r && r.ok && MS.shell) MS.shell.closePanel(); }); }
            var view = explorer.create(box, {
                rootLabel: tx('library_scenes.scene_2'), icon: 'sliders-h', data: sceneData, ops: folderOps,
                folder: ctx.folder, onHome: ctx.onHome, homeLabel: ctx.homeLabel,
                emptyText: tx('library_scenes.nessuna_scena_salvata_salva_lo'),
                actions: function (it) {
                    var wait = service.isBusy();
                    return [
                        { id: 'recall', label: tx('library_scenes.richiama'), icon: 'play', kind: 'primary', disabled: it.invalid || wait },
                        { id: 'fav', label: it.favorite ? tx('library_scenes.preferita_2') : tx('library_scenes.preferita_3'), icon: 'star' },
                        { id: 'rename', label: tx('library_scenes.rinomina_2'), icon: 'pen', disabled: it.invalid || wait },
                        { id: 'move', label: tx('explorer.sposta_in'), icon: 'folder-open' },
                        { id: 'delete', label: tx('library_scenes.elimina_2'), icon: 'trash', kind: 'danger', disabled: wait }];
                },
                onAction: function (act, it) {
                    if (act === 'recall') recall(it.id);
                    else if (act === 'fav') service.toggleFavorite(it.id);
                    else if (act === 'rename') service.rename(it.id);
                    else if (act === 'delete') service.remove(it.id);
                },
                onActivate: function (it) { if (!it.invalid && !service.isBusy()) recall(it.id); }
            });

            function draw() {
                var s = state.get('scene') || {};
                var tr = state.get('transport');
                cur.textContent = '';
                cur.appendChild(h('strong', { class: s.name ? '' : 'lb-dim', text: s.name || tx('library_scenes.nessuna_scena_caricata_suono_del') }));
                if (s.dirty) cur.appendChild(h('span', { class: 'lv-pill lv-pill-warn' }, [icon('pen'), tx('library_scenes.modificata')]));
                saveB.disabled = service.isBusy();
                saveAsB.disabled = service.isBusy();
                saveB.lastChild.textContent = s.scene_id ? tx('library_scenes.salva') : tx('library_scenes.salva_scena_attuale_2');
                stopRow.hidden = !transportBusy(tr);
                if (!stopRow.hidden && !stopRow.firstChild) {
                    var b = h('button', { type: 'button', class: 'lv-btn lv-btn-danger' }, [icon('stop'), tx('library_scenes.stop_2')]);
                    b.addEventListener('click', function () { service.stopTransport(); });
                    stopRow.appendChild(h('span', { text: tx('library_scenes.play_o_record_sono_attivi') }));
                    stopRow.appendChild(b);
                }
                view.draw();
            }
            saveB.addEventListener('click', function () { service.saveCurrent(); });
            saveAsB.addEventListener('click', function () { service.saveAs(''); });
            sceneView = { box: box, draw: draw };
            draw();
            service.refresh();            // dati freschi a ogni apertura della Libreria
        }

        /* ── Sezione SoundFont ── */
        var sfView = null;
        var sfFiles = { loaded: false, files: [], folders: [], error: null };

        function drawSf() {
            if (!sfView) return;
            if (!sfView.box.isConnected) { sfView = null; return; }
            sfView.draw();
        }

        function readSfFiles() {
            return Promise.all([api.request('GET', '/api/soundfonts'), api.request('GET', '/api/library/soundfonts')]).then(function (rs) {
                var r = rs[0], t = rs[1];
                if (r.ok && r.body && Array.isArray(r.body.files)) {
                    var tree = t && t.ok && t.body ? t.body : {};
                    // Cartelle vere sul disco: ID = percorso relativo ("Piani/Grand.sf2").
                    sfFiles = { loaded: true, error: null, fallback: r.body.default, folders: Array.isArray(tree.folders) ? tree.folders : [],
                        files: Array.isArray(tree.items) ? tree.items : r.body.files.map(function (f) { return { id: f, name: f.split('/').pop(), folder: f.split('/').slice(0, -1).join('/') }; }) };
                    if (isObjLike(r.body.current)) state.set('soundfont', r.body.current);
                } else {
                    sfFiles = { loaded: false, files: [], folders: [], error: tx('library_scenes.elenco_soundfont_non_letto') + (partPanel ? partPanel.errorText(r) : tx('library_scenes.errore')) };
                }
                drawSf();
            });
        }
        function isObjLike(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }

        // Spostare o rinominare un SoundFont usato da scene o brani: si dice quanti file verranno aggiornati.
        function confirmSfMove(path) {
            return api.request('GET', '/api/library/soundfonts/refs?path=' + enc(path)).then(function (r) {
                var refs = r.ok && r.body && r.body.refs ? r.body.refs : { scenes: 0, projects: 0 };
                if (!refs.scenes && !refs.projects) return true;
                return ui.choice({ title: tx('library_scenes.sf_in_uso_altrove'),
                    body: [tx('library_scenes.sf_riferimenti_aggiornati', { scenes: refs.scenes, projects: refs.projects })],
                    actions: [{ id: 'go', label: tx('library_scenes.continua'), kind: 'primary' }, { id: 'cancel', label: tx('library_scenes.annulla') }],
                    dismissId: 'cancel' }).then(function (id) { return id === 'go'; });
            });
        }
        var sfBaseOps = explorer.folderOps(api, 'soundfonts', function (r) { return partPanel ? partPanel.errorText(r) : tx('library_scenes.errore'); }, readSfFiles);
        var sfOps = {
            create: sfBaseOps.create, remove: sfBaseOps.remove,
            rename: function (p, np) { return confirmSfMove(p).then(function (yes) { return yes ? sfBaseOps.rename(p, np) : { ok: false, message: null }; }); },
            move: function (id, folder) { return confirmSfMove(id).then(function (yes) { return yes ? sfBaseOps.move(id, folder) : { ok: false, message: null }; }); }
        };
        function renameSf(it) {
            var ext = (/\.sf[23]$/i.exec(it.name) || [''])[0];
            var base = it.name.slice(0, it.name.length - ext.length);
            return ui.prompt({ title: tx('library_scenes.sf_rinomina'), label: tx('library_scenes.sf_nuovo_nome'), value: base, maxLength: 90, confirmLabel: tx('library_scenes.rinomina') }).then(function (name) {
                if (name === null || name === base) return null;
                return confirmSfMove(it.id).then(function (yes) {
                    if (!yes) return null;
                    return api.request('PATCH', '/api/library/soundfonts/item', { id: it.id, name: name + ext }).then(function (r) {
                        if (!r.ok) ui.notify(tx('library_scenes.sf_non_rinominato') + (partPanel ? partPanel.errorText(r) : ''), 'error');
                        return readSfFiles();
                    });
                });
            });
        }
        function sfItems() {
            var sf = state.get('soundfont');
            var cur = sf && sf.state === 'loaded' ? sf.file : null;
            return sfFiles.files.map(function (f) {
                var active = f.id === cur;
                return { id: f.id, name: f.name, folder: f.folder || '', icon: 'file-audio', current: active,
                    meta: f.size ? (f.size >= 1048576 ? (f.size / 1048576).toFixed(1) + ' MB' : Math.round(f.size / 1024) + ' KB') : '',
                    badges: active ? [{ text: tx('library_scenes.in_uso_2') }] : [] };
            });
        }

        function renderSoundfont(host, ctx) {
            ctx = ctx || {};
            var box = h('div', { class: 'lb-root' });
            host.appendChild(box);
            var stateLine = h('p', { class: 'lv-sfstate lb-hero-name', role: 'status', title: tx('library_scenes.un_solo_soundfont_e_attivo') });
            var note = h('p', { class: 'ms-note lb-hero-note', text: tx('library_scenes.un_solo_soundfont_e_attivo') });
            var notice = h('div', { class: 'lv-notice', role: 'status', hidden: true });
            box.appendChild(h('div', { class: 'lb-hero' }, [
                h('div', { class: 'lb-hero-id' }, [
                    h('span', { class: 'lb-hero-ico' }, [icon('wave-square')]),
                    h('div', { class: 'lb-hero-text' }, [h('span', { class: 'lb-kicker', text: 'SoundFont' }), stateLine])]),
                note]));
            box.appendChild(notice);

            function loadBlocked() {
                var sf = state.get('soundfont');
                return transportBusy(state.get('transport')) || !!(sf && sf.state === 'loading');
            }

            function sfData() {
                return { folders: sfFiles.folders || [], loading: !sfFiles.loaded && !sfFiles.error, error: sfFiles.error, items: sfItems() };
            }

            function askLoad(file) {
                if (loadBlocked()) return null;
                return ui.choice({
                    title: tx('library_scenes.caricare') + file + '»?',
                    body: [tx('library_scenes.il_soundfont_attuale_viene_scarica') + file + tx('library_scenes.caricato_il_suono_si_interrompe'),
                           tx('library_scenes.la_scena_attuale_risultera_modific')],
                    actions: [{ id: 'go', label: tx('library_scenes.carica'), kind: 'primary' }, { id: 'cancel', label: tx('library_scenes.annulla') }],
                    dismissId: 'cancel'
                }).then(function (id) {
                    if (id !== 'go') return null;
                    return service.loadSoundfont(file).then(function (res) {
                        if (res.ok) ui.notify(tx('library_scenes.soundfont_2') + file + tx('library_scenes.caricato_e_verificato'), 'ok');
                        else if (res.unknown) ui.notify(res.message || tx('library_scenes.esito_non_confermato_il_soundfont'), 'warn');
                        else ui.notify(tx('library_scenes.soundfont_non_caricato_2') + (res.message || tx('library_scenes.errore')), 'error');
                        if (res.unknown) readSfFiles();
                        drawSf();
                    });
                });
            }

            var picker = h('input', { type: 'file', accept: '.sf2,.sf3', hidden: true });
            var uploadB = h('button', { type: 'button', class: 'lv-btn', title: tx('library_scenes.sf_carica_dal_pc') },
                [icon('upload'), h('span', { text: tx('library_scenes.sf_carica_dal_pc') })]);
            uploadB.addEventListener('click', function () { picker.click(); });
            picker.addEventListener('change', function () {
                var file = picker.files && picker.files[0];
                picker.value = '';
                if (file) service.uploadSoundfont(file, ex.folder()).then(readSfFiles);
            });
            box.appendChild(picker);

            // Come "Brani" e "Scene": esplora risorse con ricerca, con cartelle vere sul disco.
            var ex = explorer.create(box, {
                rootLabel: 'SoundFont', icon: 'file-audio', data: sfData, ops: sfOps,
                folder: ctx.folder, onHome: ctx.onHome, homeLabel: ctx.homeLabel,
                emptyText: tx('library_scenes.nessun_file_sf2_sf3_trovato'),
                toolbar: [uploadB],
                actions: function (it) {
                    var sf = state.get('soundfont');
                    var loading = !!(sf && sf.state === 'loading');
                    var busy = it.current || it.id === sfFiles.fallback || (loading && sf.file === it.id);
                    return [{ id: 'load', label: it.current ? tx('library_scenes.in_uso') : tx('library_scenes.carica'),
                        icon: 'folder-open', kind: 'primary', disabled: it.current || loadBlocked() },
                    { id: 'rename', label: tx('library_scenes.rinomina'), icon: 'pen', disabled: loading || it.id === sfFiles.fallback },
                    { id: 'move', label: tx('explorer.sposta_in'), icon: 'folder-open', disabled: loading || it.id === sfFiles.fallback },
                    { id: 'delete', label: tx('library_scenes.elimina'), icon: 'trash', kind: 'danger', disabled: busy }];
                },
                onAction: function (act, it) {
                    if (act === 'load') askLoad(it.id);
                    else if (act === 'rename') renameSf(it);
                    else if (act === 'delete') service.deleteSoundfont(it.id).then(function (res) { if (!res.cancelled) readSfFiles(); });
                },
                onActivate: function (it) { if (!it.current) askLoad(it.id); }
            });

            notice.addEventListener('click', function (e) {
                var b = e.target.closest ? e.target.closest('[data-act="stop"]') : null;
                if (b) service.stopTransport();
            });

            var view = { box: box, draw: function () {
                var sf = state.get('soundfont');
                var v = soundfontView(sf);
                var prefix = { ok: tx('library_scenes.ok'), busy: tx('library_scenes.in_corso_3'), error: tx('library_scenes.errore_3'), warn: tx('library_scenes.attenzione'), dim: '' }[v.tone] || '';
                stateLine.setAttribute('data-tone', v.tone);
                setText(stateLine, prefix + v.text);
                var blocked = transportBusy(state.get('transport'));
                notice.hidden = !blocked;
                if (blocked && !notice.firstChild) {
                    notice.appendChild(h('span', { text: tx('library_scenes.play_o_record_sono_attivi_2') }));
                    notice.appendChild(h('button', { type: 'button', class: 'lv-btn lv-btn-danger', 'data-act': 'stop' }, [icon('stop'), tx('library_scenes.stop_2')]));
                }
                if (!blocked) notice.textContent = '';
                ex.draw();
            } };
            sfView = view;
            view.draw();
            readSfFiles();               // dati freschi a ogni apertura
            api.request('GET', '/api/soundfont/status').then(function (r) { if (r.ok && r.body && r.body.soundfont) state.set('soundfont', r.body.soundfont); });
        }

        // Iscrizioni a livello di modulo, UNA sola volta: le viste si ridisegnano solo se sono ancora nel DOM.
        service.subscribe(drawScenes);
        state.subscribe('scene', drawScenes);
        state.subscribe('transport', function () { drawScenes(); drawSf(); });
        state.subscribe('soundfont', drawSf);

        if (library) {
            library.registerSection('scene', { title: tx('library_scenes.scene_2'), icon: 'sliders-h', desc: tx('library_scenes.desc_scene'), render: renderScenes,
                search: function (q) { return service.refresh().then(function () { return explorer.searchItems(sceneData().items, q); }); } });
            library.registerSection('soundfont', { title: 'SoundFont', icon: 'wave-square', desc: tx('library_scenes.desc_soundfont'), render: renderSoundfont,
                search: function (q) { return readSfFiles().then(function () { return explorer.searchItems(sfItems(), q); }); } });
        }

        MS.scenes = service;
        MS.sceneTools = { filterScenes: filterScenes, neighborScene: neighborScene, favoriteScenes: favoriteScenes, transportBusy: transportBusy };
    }

    return {
        init: init, createSceneService: createSceneService, filterScenes: filterScenes, favoriteScenes: favoriteScenes,
        neighborScene: neighborScene, soundfontView: soundfontView, transportBusy: transportBusy, partList: partList
    };
});
