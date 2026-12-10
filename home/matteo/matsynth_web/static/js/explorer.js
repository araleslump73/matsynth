/* MatSynth - explorer.js
 * Libreria come un esplora risorse: percorso in alto, albero delle cartelle a sinistra (schermi larghi), cartelle e
 * file a destra, azioni sull'elemento scelto in basso. Usato da Scene (library_scenes.js) e Brani (library_midi.js),
 * anche dentro la finestra "Salva come".
 *
 * Le cartelle sono virtuali (library.json sul dispositivo, POST/PATCH/DELETE /api/library/<scenes|songs>/folders,
 * PUT /api/library/<...>/place): spostare un file non cambia il suo ID, quindi scena e brano correnti restano validi.
 * Una cartella "virtuale" (opts.virtual, es. i file MIDI) e' di sola lettura e non esiste sul server.
 *
 * Tocco: cartella = entra; file = scegli (compaiono le azioni); doppio tocco o Invio = apri. Nessun gesto solo mouse.
 * La parte pura e' provata con `node --test tests/js`. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.explorer = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n).t;    // testi: cartella static/lang
    var MAX_NAME = 40;

    /* ══════════════════ Parte pura ══════════════════ */

    function parentOf(path) { var i = String(path || '').lastIndexOf('/'); return i < 0 ? '' : path.slice(0, i); }
    function baseName(path) { return String(path || '').slice(String(path || '').lastIndexOf('/') + 1); }
    function joinPath(parent, name) { return parent ? parent + '/' + name : name; }
    function childFolders(folders, path) {
        return (folders || []).filter(function (f) { return f && parentOf(f) === path; })
            .sort(function (a, b) { return baseName(a).localeCompare(baseName(b)); });
    }
    function itemsIn(items, path) { return (items || []).filter(function (i) { return (i.folder || '') === path; }); }
    // Percorso a briciole: "A/B" -> ['', 'A', 'A/B'].
    function crumbs(path) {
        var out = [''], acc = '';
        String(path || '').split('/').forEach(function (s) { if (s) { acc = joinPath(acc, s); out.push(acc); } });
        return out;
    }
    // Quanti file ci sono dentro, sottocartelle comprese.
    function countIn(items, path) {
        return (items || []).filter(function (i) { var f = i.folder || ''; return f === path || f.indexOf(path + '/') === 0; }).length;
    }
    // Ricerca per parole (tutte presenti) su nome e dettagli, in tutte le cartelle, senza maiuscole/accenti.
    function searchItems(items, query) {
        function norm(s) { var t = String(s || '').toLowerCase(); return t.normalize ? t.normalize('NFD').replace(/[̀-ͯ]/g, '') : t; }
        var words = norm(query).split(/\s+/).filter(Boolean);
        if (!words.length) return (items || []).slice();
        return (items || []).filter(function (i) { var hay = norm(i.name) + ' ' + norm(i.meta); return words.every(function (w) { return hay.indexOf(w) >= 0; }); });
    }
    // Nome di cartella accettabile (stesse regole del server, project_store.normalize_folder).
    function validName(name) {
        var n = String(name || '').trim();
        return n && n.length <= MAX_NAME && n !== '.' && n !== '..' && !/[\/\\\x00-\x1f]/.test(n) ? n : null;
    }
    // Albero come elenco ordinato: [{path, depth}], radice compresa.
    function treeOf(folders) {
        var out = [{ path: '', depth: 0 }];
        (function walk(path, depth) {
            childFolders(folders, path).forEach(function (f) { out.push({ path: f, depth: depth }); walk(f, depth + 1); });
        })('', 1);
        return out;
    }

    // Richieste delle cartelle: ogni operazione riuscita rilegge l'elenco (`reload`).
    function folderOps(api, kind, errorText, reload) {
        function run(method, url, body) {
            return api.request(method, url, body).then(function (r) {
                if (!r.ok) return { ok: false, message: errorText(r) };
                return Promise.resolve(reload()).then(function () { return { ok: true }; });
            });
        }
        var base = '/api/library/' + kind;
        return {
            create: function (path) { return run('POST', base + '/folders', { path: path }); },
            rename: function (path, newPath) { return run('PATCH', base + '/folders', { path: path, new_path: newPath }); },
            remove: function (path) { return run('DELETE', base + '/folders', { path: path }); },
            move: function (id, folder) { return run('PUT', base + '/place', { id: id, folder: folder }); }
        };
    }

    /* ══════════════════ DOM ══════════════════ */

    /* opts: {rootLabel, data()->{items, folders, loading, error}, ops, mode:'browse'|'save', virtual:[{path, name}],
     *        icon, actions(item)->[{id,label,icon,kind,disabled}], onAction(id,item), onActivate(item), onPick(item),
     *        toolbar: [nodi], emptyText, folder, onHome?, homeLabel?}
     * onHome: pannello File con piu' radici: "File" in testa al percorso, e "Su" dalla radice torna li'. */
    function create(host, opts) {
        var doc = host.ownerDocument;
        var saveMode = opts.mode === 'save';
        var virtual = opts.virtual || [];
        var path = opts.folder || '';
        var selected = null;
        var editing = null;            // null | 'new' | 'rename' | 'move': i campi in uso non si ridisegnano
        var actionsKey = null;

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
        function button(label, cls, iconName, attrs) {
            var a = { type: 'button', class: 'lv-btn' + (cls ? ' ' + cls : '') };
            if (attrs) Object.keys(attrs).forEach(function (k) { a[k] = attrs[k]; });
            if (label && !a.title) a.title = label;          // su schermi bassi resta solo l'icona: il nome nel suggerimento
            return h('button', a, [iconName ? icon(iconName) : null, label ? h('span', { text: label }) : null]);
        }

        function virtualOf(p) { for (var i = 0; i < virtual.length; i++) if (virtual[i].path === p) return virtual[i]; return null; }
        function folderName(p) { var v = virtualOf(p); return v ? v.name : p ? baseName(p) : opts.rootLabel; }

        var up = button('', 'lv-btn-icon fx-up', 'arrow-up', { 'aria-label': tx('explorer.su'), title: tx('explorer.su') });
        var trail = h('nav', { class: 'fx-crumbs', 'aria-label': tx('explorer.percorso') });
        var search = saveMode ? null : h('input', { type: 'search', class: 'lv-input fx-search', placeholder: tx('explorer.cerca'), 'aria-label': tx('explorer.cerca'), autocomplete: 'off' });
        var newB = button(tx('explorer.nuova_cartella'), 'fx-new', 'folder-plus');
        var newRow = h('div', { class: 'fx-inline', hidden: true });
        var info = h('p', { class: 'ms-note fx-info', role: 'status' });
        var tree = h('nav', { class: 'fx-tree', 'aria-label': tx('explorer.cartelle') });
        var list = h('ul', { class: 'fx-list' });
        var actions = h('div', { class: 'fx-actions', hidden: true });
        // Tutti i comandi stanno in alto: barra del percorso, poi le azioni sull'elemento scelto (o sulla cartella aperta).
        var box = h('div', { class: 'fx', 'data-mode': saveMode ? 'save' : 'browse' }, [
            h('div', { class: 'fx-bar' }, [up, trail, search, newB].concat(opts.toolbar || [])),
            newRow, actions, info,
            h('div', { class: 'fx-body' }, [tree, list])]);
        host.appendChild(box);

        function data() { var d = opts.data(); return { items: d.items || [], folders: d.folders || [], loading: d.loading, error: d.error }; }
        function say(text, kind) { info.textContent = text || ''; info.setAttribute('data-kind', kind || ''); }
        var message = null;        // errore di un'operazione sulle cartelle: resta fino al prossimo gesto
        function report(res) {
            message = res && res.ok === false ? res.message : null;
            actionsKey = null;
            draw();
            return res;
        }

        function exists(p, d) { return !p || !!virtualOf(p) || d.folders.indexOf(p) >= 0; }
        function find(id, d) { for (var i = 0; i < d.items.length; i++) if (d.items[i].id === id) return d.items[i]; return null; }

        function go(p) {
            path = p;
            selected = null;
            editing = null;
            message = null;
            actionsKey = null;
            newRow.hidden = true;
            if (search) search.value = '';
            draw();
        }

        function row(attrs, iconName, name, meta, badges, chevron) {
            return h('li', null, [h('button', attrs, [h('span', { class: 'fx-ico' }, [icon(iconName)]),
                h('span', { class: 'fx-text' }, [
                    h('span', { class: 'fx-name' }, [h('strong', { text: name })].concat(badges || [])),
                    meta ? h('small', { class: 'fx-meta', text: meta }) : null]),
                chevron ? h('i', { class: 'fas fa-chevron-right fx-chev', 'aria-hidden': 'true' }) : null])]);
        }
        function itemRow(it, query) {
            var badges = (it.badges || []).map(function (b) { return h('span', { class: 'lv-pill' + (b.tone ? ' lv-pill-' + b.tone : ''), title: b.title, text: b.text }); });
            var where = query ? folderName(it.folder || '') : '';
            return row({ type: 'button', class: 'fx-row' + (it.current ? ' is-current' : '') + (it.invalid ? ' is-invalid' : ''),
                'data-item': it.id, 'aria-pressed': selected === it.id ? 'true' : 'false', 'aria-current': it.current ? 'true' : null },
                it.icon || opts.icon || 'file', it.name, [where, it.meta].filter(Boolean).join(' · '), badges);
        }
        function folderRow(p, count) {
            return row({ type: 'button', class: 'fx-row fx-folder', 'data-folder': p }, virtualOf(p) ? 'file-audio' : 'folder', folderName(p), null,
                [h('span', { class: 'fx-count', text: String(count) })], true);
        }

        function draw() {
            var d = data();
            if (!d.loading && !exists(path, d)) { path = ''; selected = null; actionsKey = null; }   // cartella tolta altrove
            var query = search ? search.value.trim() : '';

            up.disabled = !path && !opts.onHome;
            newB.hidden = !!virtualOf(path) || !opts.ops;      // elenco in sola lettura (es. SoundFont): nessuna cartella
            trail.textContent = '';
            if (opts.onHome && !saveMode) {
                trail.appendChild(h('button', { type: 'button', class: 'fx-crumb fx-crumb-home', 'data-home': '', text: opts.homeLabel || '' }));
                trail.appendChild(h('span', { class: 'fx-sep', 'aria-hidden': 'true', text: '›' }));
            }
            crumbs(path).forEach(function (p, i) {
                if (i) trail.appendChild(h('span', { class: 'fx-sep', 'aria-hidden': 'true', text: '›' }));
                trail.appendChild(h('button', { type: 'button', class: 'fx-crumb', 'data-go': p, 'aria-current': p === path ? 'location' : null, text: folderName(p) }));
            });

            tree.hidden = !d.folders.length && !virtual.length;
            tree.textContent = '';
            treeOf(d.folders).concat(virtual.map(function (v) { return { path: v.path, depth: 1 }; })).forEach(function (n) {
                var b = h('button', { type: 'button', class: 'fx-node', 'data-go': n.path, 'aria-current': n.path === path ? 'true' : null },
                    [icon(virtualOf(n.path) ? 'file-audio' : n.path === path ? 'folder-open' : 'folder'), h('span', { text: folderName(n.path) })]);
                b.style.paddingLeft = (8 + n.depth * 16) + 'px';
                tree.appendChild(b);
            });

            list.textContent = '';
            var shown = 0;
            if (query) {
                searchItems(d.items, query).forEach(function (it) { list.appendChild(itemRow(it, query)); shown += 1; });
            } else {
                if (!virtualOf(path)) {
                    childFolders(d.folders, path).forEach(function (f) { list.appendChild(folderRow(f, countIn(d.items, f))); shown += 1; });
                    if (!path && !saveMode) virtual.forEach(function (v) { list.appendChild(folderRow(v.path, itemsIn(d.items, v.path).length)); shown += 1; });
                }
                itemsIn(d.items, path).forEach(function (it) { list.appendChild(itemRow(it)); shown += 1; });
            }

            if (message) say(message, 'error');
            else say(d.error ? d.error : d.loading ? tx('explorer.lettura') : shown ? '' :
                query ? tx('explorer.nessun_risultato') : path ? tx('explorer.cartella_vuota') : opts.emptyText, d.error ? 'error' : '');
            drawActions(d);
        }

        /* ── azioni in basso: sull'elemento scelto, altrimenti sulla cartella aperta ── */
        function drawActions(d) {
            if (saveMode) return;
            var it = selected ? find(selected, d) : null;
            if (selected && !it && !d.loading) selected = null;
            if (editing === 'rename' || editing === 'move') return;
            var defs = it ? (opts.actions ? opts.actions(it) : []) : [];
            var key = it ? 'i|' + it.id + '|' + it.name + '|' + defs.map(function (a) { return a.id + a.label + (a.disabled ? '!' : ''); }).join()
                : 'f|' + path;
            if (key === actionsKey) return;
            actionsKey = key;
            actions.textContent = '';
            var btns = [];
            if (it) {
                defs.forEach(function (a) { btns.push(button(a.label, a.kind ? 'lv-btn-' + a.kind : '', a.icon, { 'data-act': a.id, disabled: a.disabled })); });
            } else if (opts.ops && path && !virtualOf(path)) {
                btns.push(button(tx('explorer.rinomina_cartella'), '', 'pen', { 'data-folder-act': 'rename' }));
                btns.push(button(tx('explorer.elimina_cartella'), '', 'trash', { 'data-folder-act': 'delete' }));
            }
            actions.hidden = !btns.length;
            if (!btns.length) return;
            actions.setAttribute('data-target', it ? 'item' : 'folder');
            actions.appendChild(h('span', { class: 'fx-selname' }, [icon(it ? (it.icon || opts.icon || 'file') : 'folder-open'), h('strong', { text: it ? it.name : folderName(path) })]));
            actions.appendChild(h('div', { class: 'fx-btns' }, btns));
        }

        // Campo in linea (nome della cartella): niente finestre dentro la finestra "Salva come".
        function inlineName(container, label, value, confirmLabel, onOk, onCancel) {
            var input = h('input', { type: 'text', class: 'lv-input', maxlength: MAX_NAME, value: value, 'aria-label': label, placeholder: label, autocomplete: 'off' });
            var ok = button(confirmLabel, 'lv-btn-primary', 'check');
            var cancel = button(tx('explorer.annulla'), '', 'times');
            function submit() {
                var n = validName(input.value);
                if (!n) { message = tx('explorer.nome_non_valido'); say(message, 'error'); input.focus(); return; }
                onOk(n);
            }
            ok.addEventListener('click', submit);
            cancel.addEventListener('click', function () { message = null; onCancel(); });
            input.addEventListener('keydown', function (e) {
                if (e.key === 'Enter') { e.preventDefault(); submit(); }
                else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onCancel(); }
            });
            container.textContent = '';
            [input, ok, cancel].forEach(function (n) { container.appendChild(n); });
            input.focus();
            input.select();
        }

        function endEdit() { editing = null; actionsKey = null; newRow.hidden = true; draw(); }

        newB.addEventListener('click', function () {
            editing = 'new';
            newRow.hidden = false;
            inlineName(newRow, tx('explorer.nome_cartella'), '', tx('explorer.crea'), function (n) {
                var target = joinPath(path, n);
                opts.ops.create(target).then(function (res) {
                    if (res.ok) { endEdit(); go(target); } else report(res);
                });
            }, endEdit);
        });

        function startRename() {
            editing = 'rename';
            actions.hidden = false;
            var from = path;
            inlineName(actions, tx('explorer.nome_cartella'), baseName(from), tx('explorer.rinomina'), function (n) {
                var to = joinPath(parentOf(from), n);
                opts.ops.rename(from, to).then(function (res) {
                    if (res.ok) { editing = null; go(to); } else report(res);
                });
            }, endEdit);
        }

        function startMove(it) {
            editing = 'move';
            var d = data();
            var sel = h('select', { class: 'lv-input fx-movesel', 'aria-label': tx('explorer.cartella_di_destinazione') },
                treeOf(d.folders).map(function (n) {
                    return h('option', { value: n.path, text: new Array(n.depth + 1).join('  ') + folderName(n.path) });
                }));
            sel.value = it.folder || '';
            var ok = button(tx('explorer.sposta'), 'lv-btn-primary', 'check');
            var cancel = button(tx('explorer.annulla'), '', 'times');
            ok.addEventListener('click', function () {
                var to = sel.value;
                opts.ops.move(it.id, to).then(function (res) {
                    editing = null;
                    if (res.ok) go(to); else report(res);
                });
            });
            cancel.addEventListener('click', endEdit);
            actions.textContent = '';
            [h('span', { class: 'fx-selname' }, [icon(it.icon || opts.icon || 'file'), h('strong', { text: it.name })]), h('div', { class: 'fx-btns' }, [sel, ok, cancel])].forEach(function (n) { actions.appendChild(n); });
            sel.focus();
        }

        up.addEventListener('click', function () {
            if (!path && opts.onHome && !saveMode) { opts.onHome(); return; }
            go(virtualOf(path) ? '' : parentOf(path));
        });
        if (search) search.addEventListener('input', function () { selected = null; actionsKey = null; editing = null; draw(); });

        box.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('button') : null;
            if (!b || !box.contains(b)) return;
            if (b.hasAttribute('data-home')) { if (opts.onHome) opts.onHome(); return; }
            if (b.hasAttribute('data-go')) { go(b.getAttribute('data-go')); return; }
            if (b.hasAttribute('data-folder')) { go(b.getAttribute('data-folder')); return; }
            if (b.hasAttribute('data-item')) {
                var id = b.getAttribute('data-item');
                if (selected !== id) { selected = id; editing = null; actionsKey = null; }
                message = null;
                // Si segna la riga senza ridisegnare l'elenco: il secondo tocco del doppio tocco deve trovarla ancora li'.
                Array.prototype.forEach.call(list.querySelectorAll('[data-item]'), function (r) { r.setAttribute('aria-pressed', r === b ? 'true' : 'false'); });
                var it = find(id, data());
                if (opts.onPick && it) opts.onPick(it);
                drawActions(data());
                return;
            }
            var fa = b.getAttribute('data-folder-act');
            if (fa === 'rename') { startRename(); return; }
            if (fa === 'delete') {
                var gone = path;
                opts.ops.remove(gone).then(function (res) { if (res.ok) go(parentOf(gone)); else report(res); });
                return;
            }
            var act = b.getAttribute('data-act');
            if (act && actions.contains(b)) {
                var cur = find(selected, data());
                if (!cur) return;
                if (act === 'move') startMove(cur); else opts.onAction(act, cur);
            }
        });
        function activate(target) {
            var b = target.closest ? target.closest('[data-item]') : null;
            var it = b ? find(b.getAttribute('data-item'), data()) : null;
            if (it && opts.onActivate) opts.onActivate(it);
        }
        list.addEventListener('dblclick', function (e) { activate(e.target); });
        list.addEventListener('keydown', function (e) {
            if (e.key !== 'Enter' || !e.target.getAttribute || !e.target.getAttribute('data-item')) return;
            if (e.target.getAttribute('aria-pressed') === 'true') { e.preventDefault(); activate(e.target); }
        });

        draw();
        return {
            element: box,
            draw: draw,
            folder: function () { return virtualOf(path) ? '' : path; },
            isConnected: function () { return box.isConnected; }
        };
    }

    /* Finestra "Salva come": l'esplora risorse per scegliere la cartella, sotto il nome del file.
     * Toccare un file ne riprende il nome (il server chiede poi se sovrascrivere). -> Promise<{name, folder} | null> */
    function saveDialog(dialogs, o) {
        return dialogs.custom({
            title: o.title,
            wide: true,
            build: function (done) {
                var doc = root.document;
                var wrap = doc.createElement('div');
                var input = doc.createElement('input');
                input.type = 'text';
                input.className = 'lv-input fx-savename';
                input.maxLength = o.maxLength || 64;
                input.value = o.value || '';
                input.autocomplete = 'off';
                input.setAttribute('aria-label', o.label);
                var label = doc.createElement('label');
                label.className = 'lv-label';
                label.textContent = o.label;
                var err = doc.createElement('p');
                err.className = 'lv-dlg-error';
                err.setAttribute('role', 'alert');
                var view = create(wrap, { mode: 'save', rootLabel: o.rootLabel, data: o.data, ops: o.ops, icon: o.icon, folder: o.folder,
                    emptyText: tx('explorer.cartella_vuota'), onPick: function (it) { input.value = it.name; err.textContent = ''; } });
                var off = o.subscribe ? o.subscribe(function () { view.draw(); }) : null;
                function close(v) { if (off) off(); done(v); }
                function submit() {
                    var name = input.value.trim();
                    if (!name) { err.textContent = tx('explorer.inserisci_un_nome'); input.focus(); return; }
                    close({ name: name, folder: view.folder() });
                }
                var ok = doc.createElement('button');
                ok.type = 'button';
                ok.className = 'lv-btn lv-btn-primary';
                ok.textContent = o.confirmLabel;
                var cancel = doc.createElement('button');
                cancel.type = 'button';
                cancel.className = 'lv-btn';
                cancel.textContent = tx('explorer.annulla');
                ok.addEventListener('click', submit);
                cancel.addEventListener('click', function () { close(null); });
                input.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); submit(); } });
                // Su tablet/telefono la tastiera a schermo coprirebbe le cartelle: il campo si tocca solo se serve.
                var fine = !(root.matchMedia && root.matchMedia('(pointer: coarse)').matches);
                return { body: [wrap, label, input, err], actions: [ok, cancel], focus: fine ? input : ok, dismiss: function () { close(null); } };
            }
        });
    }

    return {
        create: create, saveDialog: saveDialog, folderOps: folderOps,
        parentOf: parentOf, baseName: baseName, joinPath: joinPath, childFolders: childFolders, itemsIn: itemsIn, crumbs: crumbs,
        countIn: countIn, searchItems: searchItems, validName: validName, treeOf: treeOf
    };
});
