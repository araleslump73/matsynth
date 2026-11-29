/* MatSynth - library_midi.js (redesign Studio)
 * Brani MIDI salvati sul Pi: sostituisce il menu File e la "Gestione MIDI" della vecchia vista classica.
 * Libreria > Brani: Nuovo, Salva, Salva come, Importa dal PC, elenco con Apri / Scarica / Elimina.
 * MS.songs espone le stesse azioni a Studio (menu e Ctrl+S).
 *
 * Route usate (invariate, contracts.md 8): POST /api/daw/midi/save {name}, GET /api/daw/midi/list,
 * GET /api/daw/midi/load/<file>?discard_changes=..., GET /api/daw/midi/download/<file>,
 * DELETE /api/daw/midi/delete/<file>, POST /api/daw/midi/upload (multipart), POST /api/daw/clear_all.
 * Con `discard_changes` esplicito il server controlla le modifiche non salvate (UNSAVED_CHANGES): si chiede
 * all'utente e si ripete con discard_changes=true. Funzioni pure in testa (node --test tests/js). */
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

    // Salva sul brano aperto: conferma se in questa pagina non c'e' ancora stato un salvataggio/apertura (il nome
    // arriva dalle preferenze di QUESTO browser) o se il brano del server e' cambiato da allora (un altro
    // dispositivo ha aperto o importato altro). `projectName` = nome del progetto del server (project_state).
    function needsOverwriteConfirm(sessionOk, lastProjectName, projectName) {
        if (!sessionOk) return true;
        return !!(projectName && lastProjectName !== null && lastProjectName !== undefined && projectName !== lastProjectName);
    }

    function sizeText(bytes) { return bytes >= 1024 ? (bytes / 1024).toFixed(1) + ' KB' : bytes + ' B'; }

    // Filtra per parole (tutte presenti), senza maiuscole/accenti.
    function filterSongs(list, query) {
        function norm(s) { var t = String(s || '').toLowerCase(); return t.normalize ? t.normalize('NFD').replace(/[̀-ͯ]/g, '') : t; }
        var words = norm(query).split(/\s+/).filter(Boolean);
        if (!words.length) return list.slice();
        return list.filter(function (f) { var hay = norm(f.name); return words.every(function (w) { return hay.indexOf(w) >= 0; }); });
    }

    /* ══════════════════ DOM ══════════════════ */
    function init(MS) {
        var doc = root.document;
        var api = MS.api, state = MS.state, library = MS.library;
        if (!doc || !api || !state) return;

        function toast(m, kind) { if (MS.shell && MS.shell.toast) MS.shell.toast(m, kind); }
        function dlg() { return MS.dialogs || null; }           // dialoghi in pagina di library_scenes.js
        function errText(r) { return MS.partPanel ? MS.partPanel.errorText(r) : (r && r.error && r.error.message) || tx('library_midi.errore'); }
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

        var current = state.getPref('songName', null);         // brano aperto/salvato per ultimo (Salva lo riusa)
        var sessionOk = false;                                  // in questa pagina c'e' gia' stato un salva/apri/importa riuscito
        var lastProject = null;                                 // nome del progetto del server a quel momento
        function projectName() { var pr = state.get('project'); return pr && pr.name ? String(pr.name) : null; }
        var markUntil = 0;
        function markSession() { sessionOk = true; lastProject = projectName(); markUntil = Date.now() + 3000; }
        // Il nome del progetto lo aggiorna il server via socket, a volte dopo la risposta HTTP: un cambio che arriva
        // subito dopo un'operazione di questo client e' nostro, non di un altro dispositivo.
        state.subscribe('project', function () { if (Date.now() < markUntil) lastProject = projectName(); });
        var list = [], loaded = false, loading = false, busy = false;
        var listeners = [];
        function emit() { listeners.slice().forEach(function (fn) { try { fn(); } catch (e) { /* una vista non blocca le altre */ } }); }
        function setCurrent(name) { current = name || null; state.setPref('songName', current); emit(); }

        function refreshDaw() {
            return api.request('GET', '/api/daw/state').then(function (r) { if (r.ok && r.body && r.body.data) state.ingestDawState(r.body.data); });
        }

        function load() {
            if (loading) return Promise.resolve(list);
            loading = true; emit();
            return api.request('GET', '/api/daw/midi/list').then(function (r) {
                loading = false;
                if (r.ok) { list = normalizeList(r.body); loaded = true; }
                emit();
                return list;
            });
        }

        function askName(title, value, label) {
            var d = dlg();
            if (d) return d.prompt({ title: title, label: label || tx('library_midi.nome_del_brano'), value: value || '', confirmLabel: tx('library_midi.salva'), maxLength: 60 });
            var v = root.prompt(title, value || '');
            return Promise.resolve(v === null ? null : v);
        }
        function confirmBox(title, body, okLabel, danger) {
            var d = dlg();
            if (d) return d.choice({ title: title, body: body, actions: [{ id: 'ok', label: okLabel, kind: danger ? 'danger' : 'primary' }, { id: 'no', label: tx('library_midi.annulla') }], dismissId: 'no' })
                .then(function (id) { return id === 'ok'; });
            return Promise.resolve(root.confirm(title + '\n' + body));
        }

        function doSave(name, overwrite) {
            if (busy) return Promise.resolve(null);
            busy = true; emit();
            return api.request('POST', '/api/daw/midi/save', { name: name, overwrite: !!overwrite }).then(function (r) {
                busy = false;
                if (!r.ok) { toast(tx('library_midi.brano_non_salvato') + errText(r), 'error'); emit(); return r; }
                var file = r.body && (r.body.filename || (r.body.data && r.body.data.filename));
                setCurrent(file ? songName(file) : name);
                markSession();
                toast(tx('library_midi.brano_salvato') + (current || name), 'ok');
                load();
                return r;
            });
        }
        // Salva = riscrive il brano aperto; senza nome chiede come Salva come (che non sovrascrive mai: suffisso _2...).
        // Prima di riscrivere un file chiede conferma se il nome potrebbe non corrispondere a cio' che c'e' in Studio.
        function save() {
            if (!current) return saveAs();
            if (!needsOverwriteConfirm(sessionOk, lastProject, projectName())) return doSave(current, true);
            var d = dlg();
            var ask = d ? d.choice({ title: tx('library_midi.sovrascrivere') + current + '»?', body: tx('library_midi.il_file') + current + tx('library_midi.sul_pi_viene_sostituito_con'),
                actions: [{ id: 'ow', label: tx('library_midi.sovrascrivi'), kind: 'danger' }, { id: 'as', label: tx('library_midi.salva_come'), kind: 'primary' }, { id: 'no', label: tx('library_midi.annulla') }], dismissId: 'no' })
                : Promise.resolve(root.confirm(tx('library_midi.sovrascrivere') + current + '»?') ? 'ow' : 'no');
            return ask.then(function (id) { return id === 'ow' ? doSave(current, true) : id === 'as' ? saveAs() : null; });
        }
        function saveAs() {
            return askName(tx('library_midi.salva_brano_come'), current || '').then(function (v) {
                v = v ? String(v).trim() : '';
                if (!v) return null;
                return doSave(v);
            });
        }

        function open(f) {
            if (busy) return Promise.resolve(null);
            function attempt(discard) {
                busy = true; emit();
                return api.request('GET', '/api/daw/midi/load/' + encodeURIComponent(f.filename) + '?discard_changes=' + (discard ? 'true' : 'false'), null, { timeout: 30000 }).then(function (r) {
                    busy = false; emit();
                    if (!r.ok && r.error && r.error.code === 'UNSAVED_CHANGES' && !discard) {
                        return confirmBox(tx('library_midi.modifiche_non_salvate'), tx('library_midi.aprendo') + f.name + tx('library_midi.le_tracce_attuali_vengono_sostitui'), tx('library_midi.apri_comunque'), true)
                            .then(function (yes) { return yes ? attempt(true) : null; });
                    }
                    if (!r.ok) { toast(tx('library_midi.brano_non_aperto') + errText(r), 'error'); return r; }
                    setCurrent(f.name);
                    markSession();
                    var w = r.body && Array.isArray(r.body.warnings) && r.body.warnings.length;
                    toast(tx('library_midi.brano_aperto') + f.name + (w ? ' (con avvisi)' : ''), w ? 'warn' : 'ok');
                    refreshDaw();
                    return r;
                });
            }
            return confirmBox(tx('library_midi.aprire') + f.name + '»?', tx('library_midi.le_tracce_attuali_di_studio'), tx('library_midi.apri')).then(function (yes) { return yes ? attempt(false) : null; });
        }

        function remove(f) {
            return confirmBox(tx('library_midi.eliminare') + f.name + '»?', tx('library_midi.il_file_viene_cancellato_dal'), tx('library_midi.elimina'), true).then(function (yes) {
                if (!yes) return null;
                return api.request('DELETE', '/api/daw/midi/delete/' + encodeURIComponent(f.filename)).then(function (r) {
                    if (!r.ok) { toast(tx('library_midi.non_eliminato') + errText(r), 'error'); return r; }
                    if (current === f.name) setCurrent(null);
                    toast(tx('library_midi.brano_eliminato'), 'ok');
                    load();
                    return r;
                });
            });
        }

        function download(f) {
            var a = h('a', { href: '/api/daw/midi/download/' + encodeURIComponent(f.filename), download: f.filename });
            doc.body.appendChild(a); a.click(); doc.body.removeChild(a);
        }

        function importFile(file) {
            if (!file || busy) return Promise.resolve(null);
            var fd = new root.FormData();
            fd.append('file', file);
            busy = true; emit();
            return api.request('POST', '/api/daw/midi/upload', fd, { timeout: 60000 }).then(function (r) {
                busy = false; emit();
                if (!r.ok) { toast(tx('library_midi.importazione_non_riuscita') + errText(r), 'error'); return r; }
                // Nome con cui il server l'ha salvato (puo' avere il suffisso _2 se esisteva gia').
                setCurrent(songName(r.body && r.body.filename ? r.body.filename : file.name));
                markSession();
                toast(tx('library_midi.brano_importato') + (current || file.name), 'ok');
                refreshDaw();
                load();
                return r;
            });
        }
        var picker = null;
        function pickAndImport() {
            if (!picker) {
                picker = h('input', { type: 'file', accept: '.mid,.midi,audio/midi', hidden: true });
                picker.addEventListener('change', function () { var f = picker.files && picker.files[0]; picker.value = ''; importFile(f); });
                doc.body.appendChild(picker);
            }
            picker.click();
        }

        function newSong() {
            return confirmBox(tx('library_midi.nuovo_brano'), tx('library_midi.tutte_le_tracce_vengono_svuotate'), tx('library_midi.nuovo_brano_2'), true).then(function (yes) {
                if (!yes) return null;
                return api.request('POST', '/api/daw/clear_all', {}).then(function (r) {
                    if (!r.ok) { toast(errText(r), 'error'); return r; }
                    setCurrent(null);
                    markSession();
                    toast(tx('library_midi.nuovo_brano_2'), 'ok');
                    refreshDaw();
                    return r;
                });
            });
        }

        // Nuovo progetto dal menu in alto: azzera tracce, clip, tempo, loop e (se scelto) i suoni delle parti
        // FluidSynth. I collegamenti delle parti (Mug-73, tastiera) restano. Modifiche non salvate: lo dice e le scarta.
        function newProject() {
            var st = MS.state, dirty = st && st.get('project') && st.get('project').dirty;
            var body = tx('library_midi.si_svuotano_tracce_e_clip') +
                (dirty ? tx('library_midi.le_modifiche_non_salvate_andranno') : '') +
                tx('library_midi.azzera_tutto_riporta_anche_i');
            var d = dlg();
            var ask = d ? d.choice({ title: tx('library_midi.nuovo_progetto'), body: body, dismissId: 'no', actions: [
                    { id: 'all', label: tx('library_midi.azzera_tutto'), kind: 'danger' }, { id: 'tracks', label: tx('library_midi.solo_tracce_e_tempo') }, { id: 'no', label: tx('library_midi.annulla') }] })
                : Promise.resolve(root.confirm(tx('library_midi.nuovo_progetto_2') + body) ? 'all' : 'no');
            return ask.then(function (id) {
                if (id !== 'all' && id !== 'tracks') return null;
                return api.request('POST', '/api/projects/new', { discard_changes: true, reset_parts: id === 'all' }).then(function (r) {
                    if (!r.ok) { toast(tx('library_midi.nuovo_progetto_non_creato') + errText(r), 'error'); return r; }
                    setCurrent(null);
                    markSession();
                    if (MS.studio && MS.studio.showEmptyHint) MS.studio.showEmptyHint();
                    toast(id === 'all' ? tx('library_midi.nuovo_progetto_tutto_azzerato') : tx('library_midi.nuovo_progetto_tracce_e_tempo'), 'ok');
                    refreshDaw();
                    return r;
                });
            });
        }

        /* ── Sezione Libreria "Brani" ── */
        function render(host) {
            host.textContent = '';
            var q = h('input', { type: 'search', class: 'lv-input', placeholder: tx('library_midi.cerca_brano'), autocomplete: 'off', 'aria-label': tx('library_midi.cerca_brano') });
            var cur = h('p', { class: 'lb-songcur' });
            var info = h('p', { class: 'ms-note', role: 'status' });
            var ul = h('ul', { class: 'lb-list' });
            var actions = h('div', { class: 'lv-actions lb-songacts' }, [
                h('button', { type: 'button', class: 'lv-btn lv-btn-primary', 'data-act': 'save' }, [icon('save'), tx('library_midi.salva_2')]),
                h('button', { type: 'button', class: 'lv-btn', 'data-act': 'saveas' }, [icon('plus'), tx('library_midi.salva_come_2')]),
                h('button', { type: 'button', class: 'lv-btn', 'data-act': 'import' }, [icon('upload'), tx('library_midi.importa_dal_pc')]),
                h('button', { type: 'button', class: 'lv-btn', 'data-act': 'new' }, [icon('file'), tx('library_midi.nuovo_brano_3')])]);
            var box = h('div', { class: 'lb-root' }, [cur, actions, q, info, ul]);
            host.appendChild(box);
            function draw() {
                if (!box.isConnected) { off(); return; }
                cur.textContent = '';
                cur.appendChild(h('span', { class: 'lv-scenepick-label', text: tx('library_midi.brano_aperto_2') }));
                cur.appendChild(h('strong', { text: current || tx('library_midi.senza_nome_non_ancora_salvato') }));
                var shown = filterSongs(list, q.value);
                info.textContent = loading && !loaded ? tx('library_midi.lettura_dei_brani') : !list.length ? tx('library_midi.nessun_brano_salvato_sul_pi') :
                    q.value.trim() ? shown.length + (shown.length === 1 ? tx('library_midi.brano') : tx('library_midi.brani')) : list.length + (list.length === 1 ? tx('library_midi.brano_salvato_2') : tx('library_midi.brani_salvati'));
                ul.textContent = '';
                shown.forEach(function (f) {
                    var isCur = current === f.name;
                    ul.appendChild(h('li', { class: 'lb-item' + (isCur ? ' is-current' : '') }, [
                        h('div', { class: 'lb-name' }, [isCur ? h('span', { class: 'lb-mark', 'aria-hidden': 'true', text: '▶' }) : null, h('strong', { text: f.name })]),
                        h('small', { class: 'lb-meta', text: f.modified + ' · ' + sizeText(f.size) }),
                        h('div', { class: 'lv-actions' }, [
                            h('button', { type: 'button', class: 'lv-btn lv-btn-primary', 'data-open': f.filename, disabled: busy }, [icon('folder-open'), tx('library_midi.apri_2')]),
                            h('button', { type: 'button', class: 'lv-btn', 'data-download': f.filename }, [icon('download'), tx('library_midi.scarica')]),
                            h('button', { type: 'button', class: 'lv-btn lv-btn-danger', 'data-delete': f.filename }, [icon('trash-alt'), tx('library_midi.elimina_2')])])]));
                });
                Array.prototype.forEach.call(actions.querySelectorAll('button'), function (b) { b.disabled = busy; });
            }
            function byFile(fn) { for (var i = 0; i < list.length; i++) if (list[i].filename === fn) return list[i]; return null; }
            box.addEventListener('click', function (e) {
                var b = e.target.closest ? e.target.closest('button') : null;
                if (!b) return;
                var act = b.getAttribute('data-act');
                if (act === 'save') save(); else if (act === 'saveas') saveAs(); else if (act === 'import') pickAndImport(); else if (act === 'new') newSong();
                var f;
                if ((f = byFile(b.getAttribute('data-open')))) open(f);
                else if ((f = byFile(b.getAttribute('data-download')))) download(f);
                else if ((f = byFile(b.getAttribute('data-delete')))) remove(f);
            });
            q.addEventListener('input', draw);
            listeners.push(draw);
            function off() { var i = listeners.indexOf(draw); if (i >= 0) listeners.splice(i, 1); }
            draw();
            load();
        }

        if (library && library.registerSection) library.registerSection('progetti', { title: tx('library_midi.brani_midi'), render: render });

        MS.songs = {
            save: save, saveAs: saveAs, newSong: newSong, newProject: newProject, importFromPc: pickAndImport, reload: load,
            current: function () { return current; }, subscribe: function (fn) { listeners.push(fn); return function () { var i = listeners.indexOf(fn); if (i >= 0) listeners.splice(i, 1); }; }
        };
    }

    return { init: init, songName: songName, normalizeList: normalizeList, filterSongs: filterSongs, sizeText: sizeText,
        needsOverwriteConfirm: needsOverwriteConfirm };
});
