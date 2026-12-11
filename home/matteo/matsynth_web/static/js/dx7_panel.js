/* MatSynth - dx7_panel.js
 * Pannello del DX7 (dx7d, motore FM di Dexed) nella scheda Suono della parte.
 * Display LCD con banco e voce, numero a LED, cartucce (banchi), 32 tasti voce, ricerca per nome fra tutte le voci,
 * frecce che scorrono le voci attraverso i banchi, filtro (brillantezza, risonanza) e mono.
 * Lo stato e' uno solo e sta sul server: GET/POST /api/dx7, evento `dx7_changed` (dx7_params.py). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.dx7Panel = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    var DEFAULTS = { bank: 'rom1a', voice: 10, cutoff: 127, resonance: 0, mono: 0 };
    var GROUP_ORDER = ['factory', 'vrc', 'other'];
    var GROUP_KEYS = { factory: 'dx7.g_factory', vrc: 'dx7.g_vrc', other: 'dx7.g_other' };
    var KNOB_KEYS = { cutoff: 'dx7.c_cutoff', resonance: 'dx7.c_resonance' };
    var MAX_RESULTS = 48;

    function two(n) { return (n < 9 ? '0' : '') + (n + 1); }          // voce 0..31 -> "01".."32", come sul DX7

    function knobText(name, v) {
        v = Number(v) || 0;
        if (name === 'cutoff') return v >= 127 ? tx('dx7.aperto') : Math.round(v * 100 / 127) + '%';
        return Math.round(v * 100 / 127) + '%';
    }

    // Normalizza per la ricerca: minuscole, senza punti/trattini/spazi ("E.PIANO 1" ~ "epiano1")
    function fold(s) { return String(s || '').toLowerCase().replace(/[\s.\-_'’]+/g, ''); }

    // Voci il cui nome contiene `q` (o il nome del banco + numero, es. "rom1a 11"), al massimo `limit`.
    function search(banks, q, limit) {
        var f = fold(q), out = [];
        if (!f) return out;
        limit = limit || MAX_RESULTS;
        for (var i = 0; i < (banks || []).length && out.length < limit; i++) {
            var b = banks[i];
            for (var v = 0; v < 32 && out.length < limit; v++) {
                var name = b.voices[v];
                if (fold(name).indexOf(f) >= 0 || fold(b.name + two(v)) === f || fold(b.id + two(v)) === f)
                    out.push({ bank: b.id, voice: v, name: name, bankName: b.name });
            }
        }
        return out;
    }

    // Voce dopo/prima di (bank, voice), attraverso i banchi in ordine; giro completo agli estremi.
    function step(banks, bank, voice, dir) {
        if (!banks || !banks.length) return null;
        var i = -1;
        for (var k = 0; k < banks.length; k++) if (banks[k].id === bank) { i = k; break; }
        if (i < 0) return { bank: banks[0].id, voice: 0 };
        var v = voice + (dir < 0 ? -1 : 1);
        if (v > 31) { i = (i + 1) % banks.length; v = 0; }
        if (v < 0) { i = (i - 1 + banks.length) % banks.length; v = 31; }
        return { bank: banks[i].id, voice: v };
    }

    function groupsOf(banks) {
        var by = {};
        (banks || []).forEach(function (b) { (by[b.group] = by[b.group] || []).push(b); });
        return GROUP_ORDER.filter(function (g) { return by[g]; }).map(function (g) { return [g, by[g]]; });
    }

    /* ══════════════════ DOM ══════════════════ */

    var uid = 0;

    // opts: {api, createKnob, createCoalescer, say, errorText} -> {destroy}
    function mountConsole(host, opts) {
        var d = root.document, api = opts.api, me = 'dx7' + (++uid), dead = false;
        var values = Object.assign({}, DEFAULTS), banks = [], byId = {};
        var dragging = {}, knobs = {}, cartBtns = {}, voiceBtns = [], monoBtn = null;
        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        function btn(cls, text, label) {
            var b = el('button', cls, text);
            b.type = 'button';
            if (label) { b.setAttribute('aria-label', label); b.title = label; }
            return b;
        }
        function setText(n, t) { if (n.textContent !== t) n.textContent = t; }
        function fail(r) { if (!dead && opts.say) opts.say(opts.errorText(r), 'error'); }

        var box = el('div', 'dx');
        host.appendChild(box);

        // testata: nome, modello e spia
        var rail = el('div', 'dx-rail');
        rail.appendChild(el('span', 'dx-brand', 'MatSynth'));
        rail.appendChild(el('span', 'dx-mark', 'DX7'));
        rail.appendChild(el('span', 'dx-sub', 'Digital FM · 6 Operator'));
        rail.appendChild(el('span', 'dx-lamp'));
        Array.prototype.forEach.call(rail.children, function (c) { c.setAttribute('aria-hidden', 'true'); });
        box.appendChild(rail);
        var face = el('div', 'dx-face');
        box.appendChild(face);

        // display: numero a LED, LCD a due righe, frecce
        var top = el('div', 'dx-top');
        face.appendChild(top);
        var led = el('div', 'dx-led');
        led.setAttribute('aria-hidden', 'true');
        var ledGhost = el('span', 'dx-led-ghost', '88'), ledNum = el('span', 'dx-led-num', '--');
        led.appendChild(ledGhost);
        led.appendChild(ledNum);
        top.appendChild(led);
        var lcd = el('div', 'dx-lcd');
        lcd.setAttribute('role', 'status');
        lcd.setAttribute('aria-live', 'polite');
        var lcd1 = el('div', 'dx-lcd-l1'), lcd2 = el('div', 'dx-lcd-l2');
        lcd.appendChild(lcd1);
        lcd.appendChild(lcd2);
        top.appendChild(lcd);
        var nav = el('div', 'dx-nav');
        var prev = btn('dx-key dx-arrow', undefined, tx('dx7.precedente')), next = btn('dx-key dx-arrow', undefined, tx('dx7.successiva'));
        prev.appendChild(el('i', 'fas fa-chevron-left'));
        next.appendChild(el('i', 'fas fa-chevron-right'));
        nav.appendChild(prev);
        nav.appendChild(next);
        top.appendChild(nav);

        // ricerca fra tutte le voci
        var findRow = el('div', 'dx-find');
        var findIn = el('input', 'dx-find-in');
        findIn.type = 'search';
        findIn.placeholder = tx('dx7.cerca');
        findIn.setAttribute('aria-label', tx('dx7.cerca'));
        findIn.autocomplete = 'off';
        findIn.spellcheck = false;
        var results = el('div', 'dx-results');
        results.setAttribute('role', 'listbox');
        results.hidden = true;
        var findIco = el('i', 'fas fa-search dx-find-ico');
        findIco.setAttribute('aria-hidden', 'true');
        findRow.appendChild(findIco);
        findRow.appendChild(findIn);
        findRow.appendChild(results);
        face.appendChild(findRow);

        // cartucce: la fessura mostra quella inserita; il cassetto con tutte si apre a richiesta (occupano molto)
        var slot = btn('dx-slot');
        var drawerId = me + '-carts';
        slot.setAttribute('aria-expanded', 'false');
        slot.setAttribute('aria-controls', drawerId);
        var slotTag = el('span', 'dx-slot-tag', tx('dx7.cartuccia'));
        var slotCart = el('span', 'dx-slot-cart');
        var slotLed = el('span', 'dx-slot-led');
        slotLed.setAttribute('aria-hidden', 'true');
        var slotName = el('span', 'dx-slot-name', '—'), slotSub = el('span', 'dx-slot-sub', '');
        var slotText = el('span', 'dx-slot-text');
        slotText.appendChild(slotName);
        slotText.appendChild(slotSub);
        slotCart.appendChild(slotLed);
        slotCart.appendChild(slotText);
        var slotAct = el('span', 'dx-slot-act');
        var slotLbl = el('span', 'dx-slot-lbl', tx('dx7.cambia_cartuccia'));
        var slotCount = el('span', 'dx-slot-count', '');
        var chev = el('i', 'fas fa-chevron-down dx-slot-chev');
        chev.setAttribute('aria-hidden', 'true');
        slotAct.appendChild(slotLbl);
        slotAct.appendChild(slotCount);
        slotAct.appendChild(chev);
        slot.appendChild(slotTag);
        slot.appendChild(slotCart);
        slot.appendChild(slotAct);
        face.appendChild(slot);
        var drawer = el('div', 'dx-drawer'), drawerIn = el('div', 'dx-drawer-in');
        drawer.id = drawerId;
        var carts = el('div', 'dx-carts');
        drawerIn.appendChild(carts);
        drawer.appendChild(drawerIn);
        face.appendChild(drawer);
        var drawerOpen = false;
        function setDrawer(on) {
            drawerOpen = !!on;
            box.classList.toggle('dx-open', drawerOpen);
            slot.setAttribute('aria-expanded', drawerOpen ? 'true' : 'false');
            drawer.inert = !drawerOpen;                         // chiuso: le cartucce non prendono il fuoco
            drawer.setAttribute('aria-hidden', drawerOpen ? 'false' : 'true');
        }
        setDrawer(false);
        slot.addEventListener('click', function () { setDrawer(!drawerOpen); });
        drawer.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') { setDrawer(false); slot.focus(); }
        });
        function inserted() {                                   // la fessura "riceve" la cartuccia
            slot.classList.remove('dx-insert');
            void slot.offsetWidth;
            slot.classList.add('dx-insert');
        }

        // 32 tasti voce
        var grid = el('div', 'dx-voices');
        grid.setAttribute('role', 'group');
        grid.setAttribute('aria-label', tx('dx7.voci'));
        face.appendChild(grid);
        for (var vi = 0; vi < 32; vi++) {
            (function (v) {
                var b = btn('dx-v dx-v' + (v >> 3));
                b.appendChild(el('span', 'dx-v-n', String(v + 1)));
                var nm = el('span', 'dx-v-name', '');
                b.appendChild(nm);
                b.addEventListener('click', function () { choose(values.bank, v); });
                voiceBtns.push({ el: b, name: nm });
                grid.appendChild(b);
            })(vi);
        }

        // filtro e mono
        var ctl = el('div', 'dx-ctl');
        face.appendChild(ctl);
        var grp = el('div', 'dx-group');
        grp.appendChild(el('span', 'dx-group-title', tx('dx7.g_filtro')));
        var row = el('div', 'og-row og-row-knobs');
        grp.appendChild(row);
        ctl.appendChild(grp);
        var coal = opts.createCoalescer(function (name, value) {
            var changes = {};
            changes[name] = value;
            api.request('POST', '/api/dx7', { changes: changes, origin: me }).then(function (r) { if (!r.ok) fail(r); });
        }, 40);
        ['cutoff', 'resonance'].forEach(function (name) {
            var label = tx(KNOB_KEYS[name]);
            var k = opts.createKnob({ label: label, ariaLabel: label, min: 0, max: 127, def: DEFAULTS[name],
                bipolar: false, color: '#3fd0c0', size: 'lg',
                format: function (v) { return knobText(name, v); },
                onChange: function (v, final) { values[name] = v; coal.push(name, v, null, !!final); },
                onDrag: function (on) { dragging[name] = on; } });
            knobs[name] = k;
            row.appendChild(k.el);
        });
        var mgrp = el('div', 'dx-group');
        mgrp.appendChild(el('span', 'dx-group-title', tx('dx7.g_tastiera')));
        monoBtn = btn('dx-key dx-switch', tx('dx7.mono'));
        monoBtn.addEventListener('click', function () {
            values.mono = values.mono >= 64 ? 0 : 127;
            paint();
            coal.push('mono', values.mono, null, true);
        });
        mgrp.appendChild(monoBtn);
        ctl.appendChild(mgrp);

        // MIDI learn (cc_learn.js): quale controller della tastiera muove brillantezza, risonanza e mono
        var CL = root.MatSynth && root.MatSynth.ccLearn;
        var learn = CL ? CL.mount({ api: api, inst: 'dx7', host: box, bar: rail, switches: { mono: true },
            label: function (t) { return t === 'mono' ? tx('dx7.mono') : tx(KNOB_KEYS[t]); },
            say: opts.say, errorText: opts.errorText }) : null;
        if (learn) {
            learn.bind(knobs.cutoff.el, 'cutoff');
            learn.bind(knobs.resonance.el, 'resonance');
            learn.bind(monoBtn, 'mono');
        }

        var stripe = el('div', 'dx-stripe');
        stripe.setAttribute('aria-hidden', 'true');
        box.appendChild(stripe);

        function drawCarts() {
            carts.textContent = '';
            cartBtns = {};
            byId = {};
            banks.forEach(function (b) { byId[b.id] = b; });
            if (!banks.length) { carts.appendChild(el('p', 'dx-empty', tx('dx7.nessun_banco'))); return; }
            var n = 0;
            groupsOf(banks).forEach(function (g) {
                var sec = el('div', 'dx-cart-group');
                sec.setAttribute('data-g', g[0]);                    // colore del filetto sull'etichetta
                sec.appendChild(el('span', 'dx-cart-title', tx(GROUP_KEYS[g[0]])));
                var strip = el('div', 'dx-cart-row');
                strip.setAttribute('role', 'group');
                strip.setAttribute('aria-label', tx(GROUP_KEYS[g[0]]));
                g[1].forEach(function (b) {
                    var c = btn('dx-cart');
                    c.style.setProperty('--i', String(n++));            // entrata a cascata quando il cassetto si apre
                    c.appendChild(el('span', 'dx-cart-name', b.name));
                    if (b.title) c.appendChild(el('span', 'dx-cart-sub', b.title));
                    c.title = b.name + (b.title ? ' — ' + b.title : '');
                    c.addEventListener('click', function () {
                        var same = values.bank === b.id;
                        choose(b.id, same ? values.voice : 0);
                        setDrawer(false);
                        if (!same) inserted();
                    });
                    cartBtns[b.id] = c;
                    strip.appendChild(c);
                });
                sec.appendChild(strip);
                carts.appendChild(sec);
            });
        }

        var lastShown = '';
        function paint() {
            var b = byId[values.bank];
            var name = b ? b.voices[values.voice] : '';
            ledNum.textContent = two(values.voice);
            lcd1.textContent = b ? b.name + (b.title ? '  ' + b.title : '') : (banks.length ? tx('dx7.banco_mancante') : '');
            lcd2.textContent = name || '';
            var shown = values.bank + ':' + values.voice;
            if (shown !== lastShown) {                          // il display "riscrive" la voce nuova
                lcd.classList.remove('dx-flash');
                void lcd.offsetWidth;
                lcd.classList.add('dx-flash');
                lastShown = shown;
            }
            setText(slotName, b ? b.name : '—');
            setText(slotSub, b ? b.title || '' : '');
            setText(slotCount, banks.length ? tx('dx7.n_cartucce', { n: banks.length }) : '');
            slot.title = tx('dx7.cambia_cartuccia') + (b ? ' — ' + b.name + (b.title ? ' · ' + b.title : '') : '');
            Object.keys(cartBtns).forEach(function (id) { cartBtns[id].setAttribute('aria-pressed', id === values.bank ? 'true' : 'false'); });
            voiceBtns.forEach(function (vb, i) {
                vb.name.textContent = b ? b.voices[i] : '';
                vb.el.setAttribute('aria-pressed', i === values.voice ? 'true' : 'false');
                vb.el.setAttribute('aria-label', (i + 1) + ' ' + (b ? b.voices[i] : ''));
                vb.el.disabled = !b;
            });
            Object.keys(knobs).forEach(function (k) { if (!dragging[k]) knobs[k].set(values[k]); });
            monoBtn.setAttribute('aria-pressed', values.mono >= 64 ? 'true' : 'false');
            prev.disabled = next.disabled = !banks.length;
        }

        function take(body) {
            if (!body) return;
            if (body.banks) { banks = body.banks; drawCarts(); }
            if (body.values) Object.keys(body.values).forEach(function (k) { if (k in values) values[k] = body.values[k]; });
            paint();
        }

        var pending = 0;
        function choose(bank, voice) {
            if (!byId[bank]) return;
            var before = { bank: values.bank, voice: values.voice };
            values.bank = bank;
            values.voice = voice;
            paint();
            var mine = ++pending;
            api.request('POST', '/api/dx7', { changes: { bank: bank, voice: voice }, origin: me }).then(function (r) {
                if (dead) return;
                if (!r.ok) {
                    fail(r);
                    if (mine === pending) { values.bank = before.bank; values.voice = before.voice; paint(); }
                }
            });
        }
        prev.addEventListener('click', function () { var s = step(banks, values.bank, values.voice, -1); if (s) choose(s.bank, s.voice); });
        next.addEventListener('click', function () { var s = step(banks, values.bank, values.voice, 1); if (s) choose(s.bank, s.voice); });

        function drawResults() {
            var list = search(banks, findIn.value);
            results.textContent = '';
            results.hidden = !findIn.value.trim();
            if (results.hidden) return;
            if (!list.length) { results.appendChild(el('p', 'dx-empty', tx('dx7.nessuna_voce'))); return; }
            list.forEach(function (it) {
                var r = btn('dx-res');
                r.setAttribute('role', 'option');
                r.appendChild(el('span', 'dx-res-name', it.name));
                r.appendChild(el('span', 'dx-res-where', it.bankName + ' · ' + two(it.voice)));
                r.addEventListener('click', function () {
                    choose(it.bank, it.voice);
                    findIn.value = '';
                    drawResults();
                });
                results.appendChild(r);
            });
        }
        findIn.addEventListener('input', drawResults);
        findIn.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') { findIn.value = ''; drawResults(); }
            if (e.key === 'Enter') {
                e.preventDefault();
                var first = results.querySelector('.dx-res');
                if (first) first.click();
            }
        });

        paint();

        var unsub = api.on ? api.on('dx7_changed', function (m) {
            if (!m || !m.values || m.origin === me || dead) return;
            Object.keys(m.values).forEach(function (k) { if (k in values) values[k] = m.values[k]; });
            paint();
        }) : function () {};
        api.request('GET', '/api/dx7').then(function (r) {
            if (!r.ok) { fail(r); return; }
            if (!dead) take(r.body);
        });

        return { destroy: function () { if (learn) learn.destroy(); dead = true; unsub(); coal.flush(); box.remove(); } };
    }

    /* Voce in uso per chi la mostra soltanto (mobile nel mixer di Suona, intestazioni di Studio): una lettura sola
     * di /api/dx7 (banchi compresi, per i nomi), poi `dx7_changed`. cb({bank, voice, num, name, bankName}). */
    var voiceWatch = null;
    function voiceInfo(w) {
        var v = w.values, b = w.banks[v.bank];
        return { bank: v.bank, voice: v.voice, num: two(v.voice), name: b ? String(b.voices[v.voice] || '').trim() : '', bankName: b ? b.name : '' };
    }
    function watchVoice(api, cb) {
        if (!voiceWatch) {
            var w = voiceWatch = { subs: [], cur: null, banks: {}, values: null };
            var emit = function () {
                if (!w.values) return;
                w.cur = voiceInfo(w);
                w.subs.slice().forEach(function (f) { f(w.cur); });
            };
            if (api.on) api.on('dx7_changed', function (m) {
                if (!m || !m.values || !w.values || !('bank' in m.values || 'voice' in m.values)) return;
                Object.keys(m.values).forEach(function (k) { w.values[k] = m.values[k]; });
                emit();
            });
            api.request('GET', '/api/dx7').then(function (r) {
                if (!r || !r.ok || !r.body || !r.body.values) { voiceWatch = null; return; }   // si riprova alla prossima richiesta
                (r.body.banks || []).forEach(function (b) { w.banks[b.id] = b; });
                w.values = { bank: r.body.values.bank, voice: r.body.values.voice };
                emit();
            }, function () { voiceWatch = null; });
        }
        var cur = voiceWatch;
        cur.subs.push(cb);
        if (cur.cur) cb(cur.cur);
        return function () { var i = cur.subs.indexOf(cb); if (i >= 0) cur.subs.splice(i, 1); };
    }

    return { knobText: knobText, search: search, step: step, groupsOf: groupsOf, two: two, fold: fold,
        mountConsole: mountConsole, watchVoice: watchVoice, DEFAULTS: DEFAULTS };
});
