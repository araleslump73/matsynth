/* MatSynth - shell.js
 * Shell della pagina: navigazione Suona | Studio, pannelli Libreria/Impostazioni, barra globale
 * (connessione, trasporto, modifiche non salvate, PANIC) e cablaggio UNICO degli eventi Socket.IO.
 *
 * Regole (piano sez. 4, 10; contracts.md 9, 11.2):
 *  - showView()/openPanel() NON inviano alcun comando musicale e non toccano il trasporto: cambiano solo
 *    visibilita' e focus. (Verifica statica: queste funzioni non chiamano api.*.)
 *  - Un solo socket (api.js) e ogni listener e' registrato UNA volta in init(): i cambi vista non ne aggiungono.
 *  - Nessun timer periodico: gli aggiornamenti arrivano da eventi; il DOM si tocca solo se il testo cambia.
 * Va caricato dopo units/state/api/part_panel/library e prima di studio.js (boot sincrono). */
(function (root) {
    'use strict';
    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n).t;    // testi: cartella static/lang
    var MS = root.MatSynth = root.MatSynth || {};
    var doc = root.document;
    var api = MS.api, state = MS.state, units = MS.units, partPanel = MS.partPanel, library = MS.library;

    var VIEWS = ['live', 'band', 'studio', 'editor'];
    // Il Mixer e' dentro Suona dal 2026-12-15: i vecchi link (#mixer, prefs.lastView) aprono Suona sulla Console.
    var ALIAS = { mixer: 'live' };
    // Pagine di navigazione (tutte allo stesso livello): tre stanno nella vista 'live' (Suona con la Console del mixer, Patchbay, Mappa),
    // Studio e' la vista 'studio'. body[data-page] pilota cosa si vede (style.css) e 'matsynth:pagechange' avvisa mixer e patchbay.
    var LIVE_PAGES = ['suona', 'patch', 'map'];
    // Band e' una vista a pagina intera (view-band, band.js): la scheda e' allo stesso livello delle altre.
    var currentPage = 'suona';
    // Vista predefinita: Suona (ui-live l'ha resa operativa). Una vista scelta in precedenza (prefs.lastView) o
    // l'hash dell'URL hanno la precedenza.
    var DEFAULT_VIEW = 'live';
    var PANELS = ['library', 'settings', 'organ', 'organ-console'];   // i Collegamenti sono la Patchbay del mixer di Suona

    var currentView = null;
    var openPanelName = null;
    var lastFocus = null;
    var initialized = false;
    var snapshotGen = 0;
    var toastTimer = null;

    function $(id) { return doc.getElementById(id); }
    function setText(el, text) { if (el && el.textContent !== text) el.textContent = text; }

    /* ── Viste ─────────────────────────────────────────────────────────── */
    function showView(view) {
        if (ALIAS[view]) view = ALIAS[view];
        if (VIEWS.indexOf(view) < 0) return false;
        var prev = currentView;
        VIEWS.forEach(function (v) {
            var el = $('view-' + v);
            if (el) el.hidden = (v !== view);
        });
        currentView = view;
        doc.body.setAttribute('data-view', view);
        // L'editor e' una sottovista di Studio: la voce di navigazione evidenziata resta Studio.
        applyPage(view);
        if (view !== 'editor' && state) state.setPref('lastView', view);
        if (view !== prev) {
            doc.dispatchEvent(new root.CustomEvent('matsynth:viewchange', { detail: { view: view, previous: prev } }));
            if (view !== 'live') {
                // I canvas (Studio, editor note) misurano la larghezza: dopo essere stati nascosti vanno rimisurati.
                root.requestAnimationFrame(function () { root.dispatchEvent(new root.Event('resize')); });
            }
        }
        return true;
    }

    var NAV_ICON = { suona: 'fa-music', band: 'fa-drum', patch: 'fa-project-diagram', map: 'fa-route', studio: 'fa-sliders-h' };
    function applyPage(view) {
        var page = view === 'live' ? currentPage : view === 'band' ? 'band' : 'studio';   // l'editor e' una sottovista di Studio
        var changed = doc.body.getAttribute('data-page') !== page;
        doc.body.setAttribute('data-page', page);
        var buttons = doc.querySelectorAll('[data-page-target]');
        var label = '';
        for (var i = 0; i < buttons.length; i++) {
            var on = buttons[i].getAttribute('data-page-target') === page;
            buttons[i].setAttribute('aria-current', on ? 'page' : 'false');
            buttons[i].classList.toggle('is-active', on);
            if (on) label = buttons[i].querySelector('.ms-nav-name').textContent;
        }
        var ico = $('ms-nav-cur-ico'), txt = $('ms-nav-cur-txt');
        if (ico) ico.className = 'fas ' + NAV_ICON[page];
        setText(txt, label);
        if (changed) doc.dispatchEvent(new root.CustomEvent('matsynth:pagechange', { detail: { page: page } }));
    }
    /* ── Ordine delle schede (Suona, Patchbay, Mappa, Studio) ────────────────────────────────────────────
     * Tieni premuto una scheda e trascinala (col mouse basta trascinare); da tastiera Alt + frecce.
     * L'ordine e' una preferenza di questo browser: tablet e PC possono averlo diverso. */
    var NAV_DEFAULT = ['suona', 'band', 'patch', 'map', 'studio'];
    // Ordine salvato + schede nuove: le mancanti entrano dopo la scheda che le precede nell'ordine predefinito
    // (Band dopo Suona, anche se l'ordine vecchio non la conosceva); gli id sconosciuti o doppi cadono.
    function mergeNavOrder(saved, defaults) {
        var seen = {}, out = [];
        (Array.isArray(saved) ? saved : []).forEach(function (id) { if (defaults.indexOf(id) >= 0 && !seen[id]) { seen[id] = true; out.push(id); } });
        defaults.forEach(function (id, i) {
            if (seen[id]) return;
            var at = -1;
            for (var j = i - 1; j >= 0 && at < 0; j--) at = out.indexOf(defaults[j]);
            out.splice(at + 1, 0, id);
            seen[id] = true;
        });
        return out;
    }
    function navList() { return $('ms-nav-list'); }
    function navButtons() { var l = navList(); return l ? [].slice.call(l.querySelectorAll('.ms-nav-btn[data-page-target]')) : []; }
    function navOrderNow() { return navButtons().map(function (b) { return b.getAttribute('data-page-target'); }); }
    function savedNavOrder() {
        var v = state ? state.getPref('navOrder', null) : null;
        if (!Array.isArray(v)) return NAV_DEFAULT.slice();
        return mergeNavOrder(v, NAV_DEFAULT);
    }
    function applyNavOrder(order) {
        var l = navList(), hint = l && l.querySelector('.ms-nav-hint');
        if (!l) return;
        order.forEach(function (id) {
            var b = l.querySelector('.ms-nav-btn[data-page-target="' + id + '"]');
            if (b) l.insertBefore(b, hint || null);
        });
    }
    function saveNavOrder() {
        var o = navOrderNow();
        if (state) state.setPref('navOrder', o.join() === NAV_DEFAULT.join() ? null : o);
    }
    function resetNavOrder() { applyNavOrder(NAV_DEFAULT); saveNavOrder(); }
    // Sposta una scheda di un posto (tastiera); rimette il fuoco sul pulsante.
    function moveNavBtn(btn, delta) {
        var all = navButtons(), i = all.indexOf(btn), j = i + delta;
        if (i < 0 || j < 0 || j >= all.length) return;
        var l = navList();
        l.insertBefore(btn, delta > 0 ? all[j].nextSibling : all[j]);
        saveNavOrder(); btn.focus();
    }
    function wireNavReorder() {
        var l = navList();
        if (!l) return;
        var HOLD_MS = 380, SLOP = 8, drag = null, swallow = false;
        function column() {
            var b = navButtons();
            return b.length > 1 && b[1].getBoundingClientRect().top > b[0].getBoundingClientRect().bottom - 4;
        }
        function place() {              // il pulsante segue il dito: transform = posizione voluta - posizione naturale
            var b = drag.btn;
            b.style.transform = '';
            var r = b.getBoundingClientRect();
            var dx = drag.col ? 0 : drag.px - drag.offX - r.left;
            var dy = drag.col ? drag.py - drag.offY - r.top : 0;
            b.style.transform = 'translate(' + dx + 'px,' + dy + 'px) scale(1.06)';
        }
        function begin() {
            if (!drag || drag.on) return;
            drag.on = true; drag.col = column();
            var r = drag.btn.getBoundingClientRect();
            drag.offX = drag.px - r.left; drag.offY = drag.py - r.top;
            try { l.setPointerCapture(drag.id); } catch (e) { /* puntatore gia' rilasciato */ }   // sulla lista: spostare il pulsante nel DOM farebbe perdere la cattura
            drag.btn.classList.add('is-dragging'); l.classList.add('is-reordering');
            if (root.navigator && root.navigator.vibrate) { try { root.navigator.vibrate(12); } catch (e2) { /* non supportato */ } }
            place();
        }
        function reorder() {
            var b = drag.btn, sibs = navButtons().filter(function (x) { return x !== b; });
            b.style.transform = '';
            var all = navButtons(), idx = all.indexOf(b), target = null;
            for (var i = 0; i < sibs.length; i++) {
                var r = sibs[i].getBoundingClientRect(), c = drag.col ? (r.top + r.bottom) / 2 : (r.left + r.right) / 2;
                var p = drag.col ? drag.py : drag.px, after = all.indexOf(sibs[i]) > idx;
                if (after ? p > c : p < c) { if (after || !target) target = sibs[i]; }   // verso destra l'ultimo sorpassato, verso sinistra il primo
            }
            if (target) {
                var first = {};
                sibs.forEach(function (x) { first[x.getAttribute('data-page-target')] = x.getBoundingClientRect(); });
                var tIdx = all.indexOf(target);
                l.insertBefore(b, tIdx > idx ? target.nextSibling : target);
                sibs.forEach(function (x) {      // FLIP: i vicini scivolano al nuovo posto invece di saltare
                    var f = first[x.getAttribute('data-page-target')], n = x.getBoundingClientRect();
                    var dx = f.left - n.left, dy = f.top - n.top;
                    if ((dx || dy) && x.animate && !(root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches)) {
                        x.animate([{ transform: 'translate(' + dx + 'px,' + dy + 'px)' }, { transform: 'none' }], { duration: 180, easing: 'ease-out' });
                    }
                });
            }
            place();
        }
        function end(commit) {
            if (!drag) return;
            clearTimeout(drag.timer);
            var d = drag; drag = null;
            if (d.on) {
                d.btn.style.transform = ''; d.btn.classList.remove('is-dragging'); l.classList.remove('is-reordering');
                try { l.releasePointerCapture(d.id); } catch (e) { /* gia' rilasciato */ }
                if (commit) saveNavOrder();
                swallow = true; root.setTimeout(function () { swallow = false; }, 350);   // il tocco che chiude il trascinamento non cambia scheda
            }
        }
        l.addEventListener('pointerdown', function (e) {
            var b = e.target.closest ? e.target.closest('.ms-nav-btn[data-page-target]') : null;
            if (!b || (e.pointerType === 'mouse' && e.button !== 0) || drag) return;
            drag = { btn: b, id: e.pointerId, touch: e.pointerType !== 'mouse', sx: e.clientX, sy: e.clientY, px: e.clientX, py: e.clientY, on: false,
                timer: e.pointerType === 'mouse' ? 0 : root.setTimeout(begin, HOLD_MS) };
        });
        l.addEventListener('pointermove', function (e) {
            if (!drag || e.pointerId !== drag.id) return;
            drag.px = e.clientX; drag.py = e.clientY;
            if (!drag.on) {
                var moved = Math.abs(e.clientX - drag.sx) + Math.abs(e.clientY - drag.sy) > SLOP;
                if (!moved) return;
                if (drag.touch) { clearTimeout(drag.timer); drag = null; return; }   // il dito si e' mosso prima del tempo: non e' un riordino
                begin();
            }
            if (e.cancelable) e.preventDefault();
            reorder();
        });
        l.addEventListener('pointerup', function (e) { if (drag && e.pointerId === drag.id) end(true); });
        l.addEventListener('pointercancel', function (e) { if (drag && e.pointerId === drag.id) end(true); });
        l.addEventListener('lostpointercapture', function () { if (drag && drag.on) end(true); });
        // Tocco lungo = menu di sistema su Android: qui serve al riordino.
        l.addEventListener('contextmenu', function (e) { if (e.target.closest && e.target.closest('.ms-nav-btn') && (drag || e.pointerType === 'touch' || e.button === 0)) e.preventDefault(); });
        l.addEventListener('click', function (e) { if (swallow) { e.stopPropagation(); e.preventDefault(); } }, true);
        l.addEventListener('keydown', function (e) {
            var b = e.target.closest ? e.target.closest('.ms-nav-btn[data-page-target]') : null;
            if (!b || !e.altKey) return;
            var k = e.key, d = (k === 'ArrowLeft' || k === 'ArrowUp') ? -1 : (k === 'ArrowRight' || k === 'ArrowDown') ? 1 : 0;
            if (!d) return;
            e.preventDefault(); moveNavBtn(b, d);
        });
        applyNavOrder(savedNavOrder());
    }

    // Apre una pagina: Suona, Console, Patchbay, Mappa (vista live) o Studio.
    function showPage(page) {
        if (page === 'studio' || page === 'band') return showView(page);
        if (LIVE_PAGES.indexOf(page) < 0) return false;
        currentPage = page;
        if (state) state.setPref('lastPage', page);
        if (currentView === 'live') { applyPage('live'); return true; }
        return showView('live');
    }

    /* ── Pannelli (Libreria, Impostazioni) ─────────────────────────────── */
    function focusables(panel) {
        var list = panel.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
        var out = [];
        for (var i = 0; i < list.length; i++) {
            var el = list[i];
            if (el.disabled || el.hidden || el.offsetParent === null) continue;
            out.push(el);
        }
        return out;
    }

    function openPanel(name, section) {
        // Vecchio pannello Collegamenti: ora e' la Patchbay del mixer di Suona.
        if (name === 'routing') {
            closePanel();
            showPage(currentPage === 'map' ? 'map' : 'patch');
            return true;
        }
        if (PANELS.indexOf(name) < 0) return false;
        var panel = $('ms-panel-' + name);
        if (!panel) return false;
        if (openPanelName && openPanelName !== name) hidePanel(openPanelName, true);
        if (!openPanelName) lastFocus = doc.activeElement;
        openPanelName = name;
        panel.hidden = false;
        doc.body.classList.add('ms-panel-open');
        if (name === 'library' && library) library.show(section || library.activeSection() || undefined);
        var f = focusables(panel);
        var close = panel.querySelector('[data-close-panel]');
        (close || f[0] || panel).focus();
        return true;
    }

    function hidePanel(name, keepFocusState) {
        var panel = $('ms-panel-' + name);
        if (panel) panel.hidden = true;
        if (!keepFocusState) {
            openPanelName = null;
            doc.body.classList.remove('ms-panel-open');
            var back = lastFocus;
            lastFocus = null;
            if (back && typeof back.focus === 'function' && doc.contains(back)) back.focus();
        }
    }

    function closePanel() {
        if (openPanelName) hidePanel(openPanelName, false);
    }

    function onPanelKeydown(e) {
        if (!openPanelName) return;
        var panel = $('ms-panel-' + openPanelName);
        if (e.key === 'Escape') {
            // Un dialogo aperto sopra il pannello (z-index maggiore) ha la precedenza: non chiudere sotto.
            var modals = doc.querySelectorAll('.modal-overlay');
            for (var m = 0; m < modals.length; m++) {
                if (modals[m].style.display !== 'none' && modals[m].offsetParent !== null) return;
            }
            e.preventDefault();
            e.stopPropagation();
            closePanel();
            return;
        }
        if (e.key === 'Tab' && panel) {
            var f = focusables(panel);
            if (!f.length) return;
            var first = f[0], last = f[f.length - 1];
            if (e.shiftKey && doc.activeElement === first) { e.preventDefault(); last.focus(); }
            else if (!e.shiftKey && doc.activeElement === last) { e.preventDefault(); first.focus(); }
            else if (!panel.contains(doc.activeElement)) { e.preventDefault(); first.focus(); }
        }
    }


    /* ── Barra globale ─────────────────────────────────────────────────── */
    function renderConnection() {
        var c = state.get('connection');
        var el = $('ms-conn');
        if (!el) return;
        var st = c.connected ? 'online' : (c.ever_connected ? 'offline' : 'connecting');
        el.setAttribute('data-state', st);
        setText($('ms-conn-text'), st === 'online' ? tx('shell.connesso') : st === 'offline' ? tx('shell.non_connesso') : tx('shell.connessione'));
        el.setAttribute('title', st === 'online' ? tx('shell.connessione_con_matsynth_attiva') :
            st === 'offline' ? tx('shell.connessione_persa_ritento_automati') : tx('shell.in_attesa_di_matsynth'));
    }

    function renderTransport() {
        var t = state.get('transport');
        var el = $('ms-transport');
        if (!el) return;
        var st = t.is_recording ? 'rec' : (t.is_playing ? 'play' : 'stop');
        if (el.getAttribute('data-state') !== st) el.setAttribute('data-state', st);
        setText($('ms-transport-text'), st === 'rec' ? 'REC' : st === 'play' ? 'PLAY' : 'STOP');
        setText($('ms-time'), units.formatTime(state.clockNow ? state.clockNow() : t.position));
    }

    function renderDirty() {
        var el = $('ms-dirty');
        if (!el) return;
        var scene = state.get('scene'), project = state.get('project');
        var what = [];
        if (project && project.dirty) what.push(tx('shell.progetto'));
        if (scene && scene.dirty) what.push(tx('shell.scena'));
        el.hidden = what.length === 0;
        if (what.length) {
            el.setAttribute('title', tx('shell.modifiche_non_salvate_2') + what.join(tx('shell.e')) + ' — ' + tx('shell.tocca_per_salvare'));
            setText($('ms-dirty-text'), tx('shell.non_salvato'));
        }
    }

    /* ── Azioni del menu e delle scorciatoie: Salva brano/scena, Esporta, Importa ── */
    function runAction(act) {
        var songs = MS.songs, scenes = MS.scenes;
        switch (act) {
            case 'song-new': if (songs && songs.newProject) songs.newProject(); break;
            case 'song-save': if (songs) songs.save(); break;
            case 'song-saveas': if (songs) songs.saveAs(''); break;
            case 'scene-save': if (scenes) scenes.saveCurrent(); break;
            case 'scene-saveas': if (scenes) scenes.saveAs(''); break;
            case 'export': if (MS.exporter) MS.exporter.open(); break;
            case 'import': if (MS.exporter) MS.exporter.importAny(); break;
            case 'save-dirty': saveDirty(); break;
            case 'nav-reset': resetNavOrder(); break;
            default: return false;
        }
        return true;
    }

    // Pallino "Non salvato": salva cio' che e' cambiato; se sono cambiati brano e scena, chiede quale.
    function saveDirty() {
        var scene = state.get('scene') || {}, project = state.get('project') || {};
        if (project.dirty && !scene.dirty) return runAction('song-save');
        if (scene.dirty && !project.dirty) return runAction('scene-save');     // senza scena aperta chiede il nome
        if (!MS.dialogs) return runAction('song-save');
        MS.dialogs.choice({ title: tx('shell.cosa_salvare'), body: [tx('shell.cosa_salvare_testo')], dismissId: 'no', actions: [
            { id: 'song', label: tx('shell.salva_brano'), kind: 'primary' }, { id: 'scene', label: tx('shell.salva_scena') },
            { id: 'both', label: tx('shell.salva_entrambi') }, { id: 'no', label: tx('shell.annulla') }] })
            .then(function (id) {
                if (id === 'both') Promise.resolve(MS.scenes ? MS.scenes.saveCurrent() : null).then(function () { runAction('song-save'); });
                else if (id === 'song') runAction('song-save');
                else if (id === 'scene') runAction('scene-save');
            });
    }

    // Ctrl+S salva il brano in ogni vista (in Studio lo fa gia' studio.js), Ctrl+Maiusc+S la scena.
    function onSaveKey(e) {
        if (!(e.ctrlKey || e.metaKey) || e.altKey || (e.key !== 's' && e.key !== 'S')) return;
        if (doc.querySelector('.lv-dlg-overlay')) return;
        e.preventDefault();
        runAction(e.shiftKey ? 'scene-save' : 'song-save');
    }

    // opts.action = {label, fn}: bottone dentro l'avviso; il tocco chiama fn una volta e chiude l'avviso.
    function toast(message, kind, ms, opts) {
        var el = $('ms-toast');
        if (!el) return;
        // opts.action = un bottone; opts.actions = piu' bottoni. Con bottoni c'e' sempre anche la ✕ per chiuderlo.
        var actions = (opts && (opts.actions || (opts.action ? [opts.action] : null))) || [];
        actions = actions.filter(function (a) { return a && typeof a.fn === 'function'; });
        el.textContent = message;
        el.setAttribute('data-kind', kind || 'info');
        el.classList.toggle('has-action', actions.length > 0);
        function close() { clearTimeout(toastTimer); el.hidden = true; }
        actions.forEach(function (action) {
            var btn = doc.createElement('button');
            btn.type = 'button';
            btn.className = 'ms-toast-action' + (action.quiet ? ' is-quiet' : '');
            btn.textContent = action.label || '';
            btn.addEventListener('click', function () {
                if (btn.disabled) return;
                btn.disabled = true;
                close();
                action.fn();
            });
            el.appendChild(btn);
        });
        if (actions.length) {
            var x = doc.createElement('button');
            x.type = 'button';
            x.className = 'ms-toast-close';
            x.setAttribute('aria-label', tx('shell.chiudi_avviso'));
            x.textContent = '\u2715';
            x.addEventListener('click', function () { close(); if (opts.onClose) opts.onClose(); });
            el.appendChild(x);
        }
        el.hidden = false;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function () { el.hidden = true; }, ms || 4000);
    }

    // PANIC e' idempotente: se l'esito e' incerto si puo' ripremere senza rischi.
    function panic() {
        var btn = $('ms-panic');
        if (btn) btn.classList.add('is-busy');
        api.command('transport_cmd', { cmd: 'panic' }, { method: 'POST', url: '/api/daw/panic' }).then(function (r) {
            if (btn) btn.classList.remove('is-busy');
            if (r.ok) toast(tx('shell.panic_inviato_note_fermate'), 'ok');
            else if (r.unknown_outcome) toast(tx('shell.panic_esito_non_confermato_riprova'), 'error');
            else toast(tx('shell.panic_non_riuscito') + (r.error ? r.error.message : tx('shell.errore')), 'error');
        });
    }

    /* ── Snapshot (apertura e riconnessione, contracts 2.6) ────────────── */
    function legacyParts(gen) {
        return api.request('GET', '/get_state').then(function (r) {
            if (gen !== snapshotGen || !r.ok || !r.body || typeof r.body !== 'object') return;
            var ccNames = { volume: 7, pan: 10, resonance: 71, release: 72, attack: 73, cutoff: 74, decay: 75 };
            var items = [];
            var channels = r.body.channels || {};
            Object.keys(channels).forEach(function (k) {
                var ch = channels[k], id = parseInt(k, 10);
                if (!(id >= 0 && id <= 15) || !ch) return;
                var cc = {};
                Object.keys(ccNames).forEach(function (n) { if (ch[n] !== undefined) cc[ccNames[n]] = parseInt(ch[n], 10); });
                items.push({ part_id: id, sound: { bank: ch.bank, program: ch.program }, cc: cc });
            });
            items.sort(function (a, b) { return a.part_id - b.part_id; });
            state.set('parts', { source: 'legacy', items: items, runtime: [], conflicts: [] });
        });
    }

    function extraSnapshots(gen) {
        // Route nuove: se mancano (backend non ancora aggiornato) l'errore e' atteso e ignorato.
        [['/api/projects/current', 'project_state', 'project'],
         ['/api/scenes/current', 'scene_state', 'scene'],
         ['/api/soundfont/status', 'soundfont', 'soundfont'],
         ['/api/drumkit', 'drum_kit', 'drumkit'],
         ['/api/midi/ports', null, 'ports']].forEach(function (spec) {
            api.request('GET', spec[0]).then(function (r) {
                if (gen !== snapshotGen || !r.ok || !r.body) return;
                state.set(spec[2], spec[1] ? r.body[spec[1]] : r.body);
            });
        });
    }

    // JACK non e' partito (startfluid.sh): suona solo FluidSynth. Si avvisa a ogni (ri)connessione.
    function warnNoJack() {
        api.request('GET', '/api/audio_devices').then(function (r) {
            if (r.ok && r.body && r.body.engine && r.body.engine.fallback === true) toast(tx('shell.jack_non_partito'), 'error', 20000);
        });
    }

    // Dopo un riavvio imprevisto: la sessione tenuta da parte dal recupero automatico si ripristina con un tocco.
    function offerRecovery() {
        api.request('GET', '/api/recovery').then(function (r) {
            if (!(r.ok && r.body && r.body.available && r.body.recovery)) return;
            // ✕ = chiude solo l'avviso (la copia resta, riappare al prossimo avvio); Scarta = la butta via.
            toast(tx('shell.recupero_disponibile', { name: r.body.recovery.name }), 'ok', 600000, {
                actions: [{ label: tx('shell.ripristina'), fn: function () {
                    api.request('POST', '/api/recovery/restore', {}).then(function (rr) {
                        toast(tx(rr.ok ? 'shell.sessione_ripristinata' : 'shell.ripristino_fallito'), rr.ok ? 'ok' : 'error', 6000);
                        if (rr.ok) loadSnapshot();
                    });
                } }, { label: tx('shell.scarta'), quiet: true, fn: function () {
                    api.request('POST', '/api/recovery/discard', {}).then(function (rr) {
                        if (rr.ok) toast(tx('shell.recupero_scartato'), 'info', 4000);
                    });
                } }]
            });
        });
    }

    function loadSnapshot() {
        warnNoJack();
        var gen = ++snapshotGen;
        api.request('GET', '/api/daw/state').then(function (r) {
            if (gen === snapshotGen && r.ok && r.body && r.body.data) state.ingestDawState(r.body.data);
        });
        api.request('GET', '/api/parts').then(function (r) {
            if (gen !== snapshotGen) return;
            if (r.ok && r.body && Array.isArray(r.body.parts)) {
                state.set('parts', { source: 'api', items: r.body.parts, runtime: r.body.runtime || [], conflicts: r.body.conflicts || [] });
                extraSnapshots(gen);
            } else {
                legacyParts(gen);   // backend precedente: stesse informazioni da /get_state
            }
        });
    }

    /* Servizio che riparte (riavvio, deploy, Pi riacceso): finche' il socket e' giu' chiede /__boot ogni 1,5 s; se
       risponde la pagina di servizio (boot_page.py, booting: true) ricarica, cosi' si vedono le fasi dell'avvio. */
    var bootProbe = null;     // timer della prossima domanda: c'e' solo mentre il socket e' giu'
    function watchBoot(on) {
        if (!on) { clearTimeout(bootProbe); bootProbe = null; return; }
        if (bootProbe || typeof fetch !== 'function') return;
        bootProbe = setTimeout(function ask() {
            fetch('/__boot', { cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; })
                .then(function (b) { if (b && b.booting) location.reload(); }).catch(function () {})
                .then(function () { if (bootProbe) bootProbe = setTimeout(ask, 1500); });
        }, 1500);
    }

    /* ── Cablaggio eventi (una volta sola) ─────────────────────────────── */
    function wireSocket() {
        api.on('connect', function () {
            watchBoot(false);
            var first = !state.get('connection').ever_connected;
            state.set('connection', { connected: true, ever_connected: true, since: Date.now(), last_error: null });
            loadSnapshot();
            if (first) offerRecovery();
        });
        api.on('disconnect', function (reason) {
            var c = state.get('connection');
            state.set('connection', { connected: false, ever_connected: c.ever_connected, since: Date.now(), last_error: reason || null });
            watchBoot(true);
        });
        api.on('connect_error', function (err) {
            var c = state.get('connection');
            state.set('connection', { connected: false, ever_connected: c.ever_connected, since: c.since, last_error: err && err.message ? err.message : tx('shell.errore') });
        });
        api.on('daw_state_update', function (d) { state.ingestDawState(d); });
        api.on('daw_tick', function (t) { state.ingestTick(t); });
        api.on('parts_update', function (p) { state.mergePartsUpdate(p); });
        api.on('scene_state', function (p) { state.set('scene', p); });
        api.on('project_state', function (p) { state.set('project', p); });
        api.on('soundfont_status', function (p) { state.set('soundfont', p); });
        api.on('drum_kit', function (p) { state.set('drumkit', p); });
        api.on('ports_status', function (p) { state.set('ports', p); });
        api.on('engine_status', function (p) { if (MS.engineStatus) MS.engineStatus.show(p); });
        api.on('audio_card_added', function (p) {
            if (!p.selected) { toast(tx('shell.scheda_audio_rilevata', { name: p.name }), 'ok', 10000); return; }
            // Il servizio NON si riavvia da solo (cancellerebbe la sessione): lo decide chi suona.
            toast(tx('shell.scheda_audio_ricollegata', { name: p.name }), 'error', 120000, {
                action: { label: tx('shell.riavvia_audio'), fn: function () {
                    api.request('POST', '/api/audio/restart', {}).then(function () { toast(tx('shell.riavvio_in_corso'), 'ok', 8000); });
                } }
            });
        });
        // Se il socket era gia' connesso prima di iscriversi (script caricati dopo), allinea subito.
        if (api.connected()) {
            state.set('connection', { connected: true, ever_connected: true, since: Date.now(), last_error: null });
            loadSnapshot();
        }
    }

    // Tendina delle viste (schermi stretti): il toggle la apre, scegliere, toccare fuori o Esc la chiudono.
    function setNavOpen(open) {
        var nav = $('ms-viewnav'), tg = $('ms-nav-toggle');
        if (!nav || !tg) return;
        nav.classList.toggle('is-open', !!open);
        tg.setAttribute('aria-expanded', open ? 'true' : 'false');
    }

    function wireUi() {
        wireNavReorder();
        var navToggle = $('ms-nav-toggle');
        if (navToggle) navToggle.addEventListener('click', function (e) {
            e.stopPropagation();
            var nav = $('ms-viewnav');
            setNavOpen(!(nav && nav.classList.contains('is-open')));
        });
        doc.addEventListener('click', function (e) {
            var nav = $('ms-viewnav');
            if (nav && nav.classList.contains('is-open') && !(e.target.closest && e.target.closest('#ms-viewnav'))) setNavOpen(false);
        });
        doc.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') { var nav = $('ms-viewnav'); if (nav && nav.classList.contains('is-open')) { setNavOpen(false); if ($('ms-nav-toggle')) $('ms-nav-toggle').focus(); } }
        });
        // Un solo listener delegato per tutta la pagina: i pulsanti non ne registrano uno ciascuno.
        doc.addEventListener('click', function (e) {
            var el = e.target.closest ? e.target.closest('[data-page-target],[data-view-target],[data-open-panel],[data-close-panel]') : null;
            if (el) {
                if (el.hasAttribute('data-page-target')) { closePanel(); setNavOpen(false); showPage(el.getAttribute('data-page-target')); }
                else if (el.hasAttribute('data-view-target')) { closePanel(); showView(el.getAttribute('data-view-target')); }
                else if (el.hasAttribute('data-open-panel')) { openPanel(el.getAttribute('data-open-panel'), el.getAttribute('data-section') || undefined); }
                else closePanel();
                return;
            }
            // Clic sullo sfondo scuro (fuori dal foglio) = chiudi.
            if (openPanelName && e.target.classList && e.target.classList.contains('ms-panel')) closePanel();
        });
        // Pannello in cattura: Esc/Tab prima di tutto.
        doc.addEventListener('keydown', onPanelKeydown, true);
        var panic_ = $('ms-panic');
        if (panic_) panic_.addEventListener('click', panic);

        // Menu della barra in alto (Libreria, Brani, Impostazioni): si chiude scegliendo, con un tocco fuori o con Esc.
        var menuBtn = $('ms-menu-btn'), menu = $('ms-menu');
        function setMenu(open) {
            if (!menu || !menuBtn) return;
            menu.hidden = !open;
            menuBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
            if (open) { var first = menu.querySelector('button'); if (first) first.focus(); }
        }
        if (menuBtn && menu) {
            menuBtn.addEventListener('click', function () { setMenu(menu.hidden); });
            menu.addEventListener('click', function (e) {
                var b = e.target.closest('button');
                if (!b) return;
                setMenu(false);
                if (b.hasAttribute('data-action')) runAction(b.getAttribute('data-action'));
            });
            doc.addEventListener('pointerdown', function (e) {
                if (!menu.hidden && !menu.contains(e.target) && !menuBtn.contains(e.target)) setMenu(false);
            }, true);
            menu.addEventListener('keydown', function (e) { if (e.key === 'Escape') { setMenu(false); menuBtn.focus(); } });
        }

        var dirty = $('ms-dirty');
        if (dirty) dirty.addEventListener('click', saveDirty);
        doc.addEventListener('keydown', onSaveKey);

        state.subscribe('connection', renderConnection);
        state.subscribe('transport', renderTransport);
        state.subscribe('scene', renderDirty);
        state.subscribe('project', renderDirty);
    }

    /* ── Boot ──────────────────────────────────────────────────────────── */
    function placeholderSection(id, title, text, href, linkText) {
        library.registerSection(id, {
            title: title,
            render: function (box) {
                var p = doc.createElement('p');
                p.className = 'ms-note';
                p.textContent = text;
                box.appendChild(p);
                if (href) {
                    var a = doc.createElement('a');
                    a.className = 'ms-btn ms-btn-secondary';
                    a.href = href;
                    a.textContent = linkText;
                    box.appendChild(a);
                }
            }
        });
    }

    // Segnaposto: ui-live (Scene, SoundFont) e ui-studio (Progetti, MIDI) li sostituiscono con registerSection
    // sullo stesso id. Finche' non ci sono, le funzioni esistenti restano raggiungibili dalle pagine attuali.
    // Ordine delle radici del pannello File: Brani, Scene, MIDI, Audio, SoundFont.
    function registerDefaultSections() {
        if (!library) return;
        placeholderSection('progetti', tx('shell.brani_midi'), tx('shell.lettura_dei_brani_salvati'));   // sostituito da library_midi.js
        placeholderSection('scene', tx('shell.scene'), tx('shell.le_scene_preset_completi_dei'), '/presets', tx('shell.apri_la_pagina_preset'));
        placeholderSection('midi', tx('shell.file_midi'), tx('shell.lettura_dei_brani_salvati'));
        placeholderSection('audio', tx('shell.file_audio'), tx('shell.lettura_dei_brani_salvati'));
        placeholderSection('soundfont', 'SoundFont', tx('shell.elenco_e_caricamento_dei_soundfont'), '/settings', tx('shell.apri_impostazioni'));
    }

    function bootSync() {
        registerDefaultSections();
    }

    function init() {
        if (initialized) return;
        initialized = true;
        bootSync();
        if (library) library.mount($('ms-library-tabs'), $('ms-library-body'));
        wireUi();
        renderConnection(); renderTransport(); renderDirty();
        var hash = (root.location && root.location.hash || '').replace('#', '');
        var start = ALIAS[hash] || (VIEWS.indexOf(hash) >= 0 ? hash : state.getPref('lastView', DEFAULT_VIEW));
        start = ALIAS[start] || start;
        var lp = state.getPref('lastPage', 'suona');
        currentPage = LIVE_PAGES.indexOf(lp) >= 0 ? lp : 'suona';
        showView(VIEWS.indexOf(start) >= 0 ? start : DEFAULT_VIEW);
        wireSocket();
    }

    MS.shell = {
        showView: showView,
        showPage: showPage,
        currentPage: function () { return doc.body.getAttribute('data-page') || currentPage; },
        openPanel: openPanel,
        closePanel: closePanel,
        currentView: function () { return currentView; },
        isStudioVisible: function () { return currentView === 'studio' || currentView === 'editor'; },
        toast: toast,
        runAction: runAction,
        init: init,
        // Diagnostica per la verifica in browser (un solo socket, nessun listener in piu' dopo i cambi vista).
        debug: function () {
            var s = {};
            state.DOMAINS.forEach(function (d) { s[d] = state.subscriberCount(d); });
            return { view: currentView, panel: openPanelName, api: api.stats(), subscribers: s };
        }
    };

    // I file sono in fondo al <body>: il DOM sopra esiste gia'. Boot sincrono, prima di studio.js.
    init();
})(window);
