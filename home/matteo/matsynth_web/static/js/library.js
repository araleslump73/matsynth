/* MatSynth - library.js
 * Pannello "File": un esplora risorse con cinque cartelle radice (Brani, Scene, MIDI, Audio, SoundFont).
 *   library.registerSection(id, {title, icon, desc?, render(container, ctx), onShow?, search?(query) -> Promise<[risultato]>})
 *   risultato = {name, meta?, icon?, folder?}: toccarlo apre la radice nella sua cartella.
 * Una sezione registrata con lo stesso id sostituisce la precedente (i moduli rimpiazzano i segnaposto della shell).
 * La pagina iniziale ("File") elenca le radici e cerca in tutte. `ctx` = {folder, onHome, homeLabel}: l'esplora
 * risorse della radice mette "File" in testa al percorso e "Su" dalla radice torna qui.
 * Il contenitore (#ms-library-tabs / #ms-library-body) e' creato dalla shell; la finestra (apertura, focus,
 * chiusura) e' di shell.openPanel. Nessuna richiesta di rete parte da qui: le fanno le sezioni. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.library = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';


    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n).t;    // testi: cartella static/lang
    var HOME = 'home';
    var sections = [];          // [{id, title, icon, desc, render, onShow, search}] in ordine di registrazione
    var active = null;          // id mostrato (HOME = pagina iniziale)
    var mounted = null;         // {tabs, body}

    function find(id) {
        for (var i = 0; i < sections.length; i++) if (sections[i].id === id) return i;
        return -1;
    }

    function registerSection(id, def) {
        if (typeof id !== 'string' || !id || id === HOME) throw new Error(tx('library.library_registersection_id_mancant'));
        if (!def || typeof def.render !== 'function') throw new Error(tx('library.library_registersection_render_man'));
        var entry = { id: id, title: def.title || id, icon: def.icon || null, desc: def.desc || '', render: def.render,
            onShow: def.onShow || null, search: def.search || null };
        var i = find(id);
        if (i >= 0) sections[i] = entry; else sections.push(entry);
        if (mounted) buildTabs();
        if (mounted && active === id) show(id);
    }

    function listSections() { return sections.map(function (s) { return { id: s.id, title: s.title }; }); }

    function el(tag, cls, text) {
        var n = root.document.createElement(tag);
        if (cls) n.className = cls;
        if (text !== undefined) n.textContent = text;
        return n;
    }
    function iconEl(name) { var i = el('i', 'fas fa-' + name); i.setAttribute('aria-hidden', 'true'); return i; }

    // Barra delle radici (a sinistra su schermi larghi): "File" e poi le cartelle radice.
    function buildTabs() {
        var tabs = mounted.tabs;
        tabs.textContent = '';
        [{ id: HOME, title: tx('library.file'), icon: 'hdd' }].concat(sections).forEach(function (s) {
            var b = el('button', 'ms-tab' + (s.id === HOME ? ' ms-tab-home' : ''));
            b.type = 'button';
            b.id = 'ms-lib-tab-' + s.id;
            b.setAttribute('role', 'tab');
            b.setAttribute('aria-controls', 'ms-library-body');
            b.setAttribute('aria-selected', s.id === active ? 'true' : 'false');
            b.tabIndex = s.id === active ? 0 : -1;
            b.dataset.section = s.id;
            if (s.icon) b.appendChild(iconEl(s.icon));
            b.appendChild(el('span', null, s.title));
            tabs.appendChild(b);
        });
    }

    /* ── Pagina iniziale: le radici e la ricerca in tutte ── */
    function renderHome(body) {
        var box = el('div', 'lb-root lf-home');
        var search = el('input', 'lv-input lf-search');
        search.type = 'search';
        search.placeholder = tx('library.cerca_ovunque');
        search.setAttribute('aria-label', tx('library.cerca_ovunque'));
        search.autocomplete = 'off';
        var info = el('p', 'ms-note fx-info');
        info.setAttribute('role', 'status');
        var list = el('ul', 'fx-list lf-roots');
        box.appendChild(search);
        box.appendChild(info);
        box.appendChild(list);
        body.appendChild(box);

        function rootRow(s) {
            var li = el('li');
            var b = el('button', 'fx-row fx-folder');
            b.type = 'button';
            b.setAttribute('data-root', s.id);
            var ico = el('span', 'fx-ico');
            ico.appendChild(iconEl(s.icon || 'folder'));
            var text = el('span', 'fx-text');
            var name = el('span', 'fx-name');
            name.appendChild(el('strong', null, s.title));
            text.appendChild(name);
            if (s.desc) text.appendChild(el('small', 'fx-meta', s.desc));
            b.appendChild(ico);
            b.appendChild(text);
            b.appendChild(iconEl('chevron-right')).classList.add('fx-chev');
            li.appendChild(b);
            return li;
        }
        function drawRoots() {
            list.textContent = '';
            info.textContent = '';
            sections.forEach(function (s) { list.appendChild(rootRow(s)); });
        }
        var seq = 0, timer = null;
        function runSearch() {
            var q = search.value.trim();
            var my = ++seq;
            if (!q) { drawRoots(); return; }
            info.textContent = tx('explorer.lettura');
            var withSearch = sections.filter(function (s) { return s.search; });
            Promise.all(withSearch.map(function (s) {
                return Promise.resolve(s.search(q)).then(function (r) { return { s: s, items: r || [] }; }, function () { return { s: s, items: [] }; });
            })).then(function (groups) {
                if (my !== seq || !box.isConnected) return;
                list.textContent = '';
                var n = 0;
                groups.forEach(function (g) {
                    g.items.forEach(function (it) {
                        n += 1;
                        var li = el('li');
                        var b = el('button', 'fx-row');
                        b.type = 'button';
                        b.setAttribute('data-root', g.s.id);
                        b.setAttribute('data-folder', it.folder || '');
                        var ico = el('span', 'fx-ico');
                        ico.appendChild(iconEl(it.icon || g.s.icon || 'file'));
                        var text = el('span', 'fx-text');
                        var name = el('span', 'fx-name');
                        name.appendChild(el('strong', null, it.name));
                        text.appendChild(name);
                        text.appendChild(el('small', 'fx-meta', [g.s.title + (it.folder ? ' › ' + it.folder.replace(/\//g, ' › ') : '')].concat(it.meta ? [it.meta] : []).join(' · ')));
                        b.appendChild(ico);
                        b.appendChild(text);
                        li.appendChild(b);
                        list.appendChild(li);
                    });
                });
                info.textContent = n ? '' : tx('explorer.nessun_risultato');
            });
        }
        search.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(runSearch, 250); });
        list.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('[data-root]') : null;
            if (!b) return;
            show(b.getAttribute('data-root'), { folder: b.getAttribute('data-folder') || '' });
        });
        drawRoots();
    }

    function show(id, opts) {
        if (!mounted) return;
        var i = find(id);
        if (!id || id === HOME || i < 0 || !sections.length) id = HOME;
        active = id;
        buildTabs();
        var body = mounted.body;
        body.setAttribute('aria-labelledby', 'ms-lib-tab-' + id);
        body.textContent = '';
        if (id === HOME) { renderHome(body); return; }
        var s = sections[i];
        var ctx = { folder: opts && typeof opts.folder === 'string' ? opts.folder : '', homeLabel: tx('library.file'),
            onHome: function () { show(HOME); } };
        s.render(body, ctx);                       // si ridisegna a ogni apertura: dati sempre freschi
        if (s.onShow) { try { s.onShow(body); } catch (e) { console.error('[library] onShow', e); } }
    }

    function mount(tabsEl, bodyEl) {
        mounted = { tabs: tabsEl, body: bodyEl };
        tabsEl.addEventListener('click', function (e) {
            var t = e.target.closest ? e.target.closest('.ms-tab') : null;
            if (t) show(t.dataset.section);
        });
        tabsEl.addEventListener('keydown', function (e) {
            var keys = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
            if (!keys[e.key]) return;
            var ids = [HOME].concat(sections.map(function (s) { return s.id; }));
            var i = (ids.indexOf(active) + keys[e.key] + ids.length) % ids.length;
            show(ids[i]);
            var t = root.document.getElementById('ms-lib-tab-' + ids[i]);
            if (t) t.focus();
            e.preventDefault();
        });
        buildTabs();
    }

    return { registerSection: registerSection, listSections: listSections, show: show, mount: mount, HOME: HOME,
             activeSection: function () { return active; } };
});
