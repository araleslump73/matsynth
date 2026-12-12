/* MatSynth - guitar_panel.js
 * Pannello dello strumento Chitarra nella scheda Suono della parte (part_panel.js). Un solo pannello per tutti i
 * modelli (guitar_models.js):
 *  - in testa il manico con le sei corde, che vibrano quando la traccia suona (in sequenza se lo strum e' acceso);
 *  - le schede dei Modelli: Classica (guitard, una traccia sola: spenta se e' in uso altrove) e le otto chitarre del
 *    SoundFont;
 *  - lo Strum (spento, giu', alternato, su) e la sua velocita', uguali per ogni modello: per la Classica vanno a
 *    guitard (/api/cguitar), per il SoundFont sono i CC 86/87 della parte (li esegue il router, strum.py);
 *  - Classica: preset, tocco (polpastrello, unghia, plettro), tono, tecnica, mano, palm mute a pressione, MIDI learn;
 *  - SoundFont: filtro, inviluppo (con il sustain, CC 85 -> NRPN), riverbero e chorus della parte.
 * Animazioni solo transform/opacity e solo quando la traccia suona; ferme con prefers-reduced-motion (guitar.css). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.guitarPanel = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var NODE = typeof module === 'object' && module.exports;
    var tx = (NODE ? require('./i18n.js') : root.MatSynth.i18n).t;
    function GM() { return NODE ? require('./guitar_models.js') : root.MatSynth.guitarModels; }
    function L() { return NODE ? require('./live.js') : root.MatSynth.live; }

    /* ══════════════════ Parte pura ══════════════════ */

    var STRUM = ['strum', 'strum_speed'];               // in cima, per ogni modello
    // comandi della Classica fuori dallo strum, a gruppi (guitar_params.CLASSICAL)
    var LAYOUT = [['tono', ['bright', 'pluck', 'body', 'decay']], ['tecnica', ['legato', 'bend_range', 'harmonics']],
        ['mano', ['touch', 'flat', 'palm', 'noise']]];   // `flat` = il pulsante "Nessuno" del tocco, non un comando a se'
    // valori iniziali = preset "Nylon" (guitar_params.py)
    var DEFAULTS = { bright: 64, pluck: 64, body: 64, decay: 64, strum: 0, strum_speed: 50, legato: 0, noise: 40,
        harmonics: 0, bend_range: 0, palm: 0, touch: 64, flat: 0 };
    // comandi a scatti: [id della scelta, valore mandato], stesse fasce di guitard.cpp (guitar_params.*_STEPS)
    var SEGMENTS = {
        strum: [['off', 0], ['down', 40], ['alternate', 80], ['up', 112]],
        touch: [['finger', 20], ['nail', 64], ['pick', 110]],
        bend_range: [['2', 0], ['5', 64], ['12', 110]]
    };
    var SWITCHES = { harmonics: true };
    // manopole delle chitarre del SoundFont: CC della parte (midi_router.CC_KEYS)
    var SF_GROUPS = [
        { id: 'filtro', title: 'guitar.g_filtro', ccs: [[74, 'guitar.k_cutoff'], [71, 'guitar.k_resonance']], color: '#ffb454' },
        { id: 'inviluppo', title: 'guitar.g_inviluppo', ccs: [[73, 'guitar.k_attack'], [75, 'guitar.k_decay'], [85, 'guitar.k_sustain'],
            [72, 'guitar.k_release']], color: '#5fd3a0' },
        { id: 'effetti', title: 'guitar.g_effetti', ccs: [[91, 'guitar.k_reverb'], [93, 'guitar.k_chorus']], color: '#7c9cff' }
    ];
    var SF_DEF = { 71: 64, 72: 64, 73: 64, 74: 64, 75: 64, 85: 0, 91: 0, 93: 0 };

    // Scelta attiva di un comando a scatti per il valore v (fasce di guitard.cpp e di strum.py).
    function segmentOf(name, v) {
        v = Number(v) || 0;
        if (name === 'strum') return v < 32 ? 'off' : v < 64 ? 'down' : v < 96 ? 'alternate' : 'up';
        var i = v < 43 ? 0 : v < 86 ? 1 : 2;
        return SEGMENTS[name][i][0];
    }

    // Scelta del tocco da mostrare: "Nessuno" (la classica di prima, CC83 `flat` da 64) prevale sulle tre fasce del CC82.
    function touchChoice(values) { return (Number(values.flat) || 0) >= 64 ? 'none' : segmentOf('touch', values.touch); }

    function pct(v) { return Math.round(v * 100 / 127) + '%'; }
    function secs(t) { return (t < 1 ? Math.round(t * 1000) + ' ms' : t.toFixed(1).replace('.', ',') + ' s'); }

    // Testo sotto la manopola della Classica: le grandezze vere dove guitard ne ha una.
    function knobText(name, v) {
        v = Number(v) || 0;
        if (name === 'decay') return secs(2 + 20 * Math.pow(v / 127, 1.3));                 // T60 del Mi basso
        if (name === 'strum_speed') return Math.round(4 + 36 * (1 - v / 127)) + ' ms';     // tra una corda e l'altra
        if (name === 'legato') {
            if (v === 0) return tx('guitar.spento');
            var ms = (v - 1) / 126 * 300;
            return ms < 8 ? tx('guitar.hammer') : Math.round(ms) + ' ms';
        }
        return pct(v);
    }
    // Testo sotto le manopole del SoundFont: scarto dal suono del campione (64 = com'e'), sustain 0 = originale.
    function sfKnobText(cc, v) {
        v = Number(v) || 0;
        if (cc === 91 || cc === 93) return pct(v);
        if (cc === 85) return v === 0 ? tx('guitar.originale') : pct(v);
        var d = v - 64;
        return d === 0 ? '0' : (d > 0 ? '+' : '−') + Math.abs(d);
    }

    var PRESET_KEYS = { nylon: 'guitar.preset_nylon', dark: 'guitar.preset_dark', flamenco: 'guitar.preset_flamenco',
        arpeggio: 'guitar.preset_arpeggio', harmonic: 'guitar.preset_harmonic', pick: 'guitar.preset_pick' };
    var CONTROL_KEYS = { bright: 'guitar.c_bright', pluck: 'guitar.c_pluck', body: 'guitar.c_body', decay: 'guitar.c_decay',
        strum: 'guitar.c_strum', strum_speed: 'guitar.c_strum_speed', legato: 'guitar.c_legato', noise: 'guitar.c_noise',
        harmonics: 'guitar.c_harmonics', bend_range: 'guitar.c_bend_range', palm: 'guitar.c_palm', touch: 'guitar.c_touch' };
    var GROUP_KEYS = { tono: 'guitar.g_tono', tecnica: 'guitar.g_tecnica', mano: 'guitar.g_mano' };
    var CHOICE_KEYS = { off: 'guitar.s_off', down: 'guitar.s_down', alternate: 'guitar.s_alternate', up: 'guitar.s_up',
        finger: 'guitar.t_finger', nail: 'guitar.t_nail', pick: 'guitar.t_pick', none: 'guitar.t_none' };
    var STRUM_ICON = { off: 'fa-ban', down: 'fa-arrow-down', alternate: 'fa-exchange-alt', up: 'fa-arrow-up' };

    function presetLabel(p) { return !p.user && PRESET_KEYS[p.id] ? tx(PRESET_KEYS[p.id]) : String(p.name || p.id); }
    function controlLabel(name) { return tx(CONTROL_KEYS[name]); }

    // Schede dei modelli: [{id, label, theme, icon, sub, current, ok, reason}].
    // ctx: {current (modello della parte), takenBy (traccia 0-based che usa la Classica, o null), classicalOn (bool|null)}
    function modelChips(ctx) {
        var gm = GM();
        return gm.MODELS.map(function (m) {
            var c = { id: m.id, label: gm.label(m.id), theme: m.theme, icon: m.icon,
                sub: m.engine === 'guitard' ? tx('guitar.d_classical') : tx('guitar.d_sf') + ' · GM ' + (m.program + 1),
                current: m.id === ctx.current, ok: true, reason: '' };
            if (m.engine === 'guitard' && !c.current) {
                if (ctx.takenBy !== null && ctx.takenBy !== undefined) { c.ok = false; c.reason = tx('guitar.in_uso', { n: ctx.takenBy + 1 }); }
                else if (ctx.classicalOn === false) { c.ok = false; c.reason = tx('guitar.classica_spenta'); }
            }
            return c;
        });
    }

    // Corde da far vibrare per un colpo: con lo strum tutte, in ordine (giu': dal Mi basso, su: dal cantino); se no una.
    // -> [indice della corda 0 = Mi basso], `alt` = colpo alternato corrente (true = su)
    function strumOrder(mode, alt, one) {
        if (mode === 'off') return [one % 6];
        var up = mode === 'up' || (mode === 'alternate' && alt);
        return up ? [5, 4, 3, 2, 1, 0] : [0, 1, 2, 3, 4, 5];
    }

    // Posizione del tasto f sul manico disegnato, in % (0 = capotasto, 12° tasto al 92%).
    function fretPos(f) { return +((1 - Math.pow(2, -f / 12)) / 0.5 * 92).toFixed(2); }

    /* ══════════════════ DOM ══════════════════ */

    var uid = 0;
    // icone del tocco: nessuno, dito, unghia, plettro (disegnate, cosi' non dipendono dal set di icone)
    var TOUCH_SVG = {
        none: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 2.4c1.7 0 3.3.6 4.6 1.5L5.9 16.6A7.6 7.6 0 0 1 12 4.4zm0 15.2c-1.7 0-3.3-.6-4.6-1.5L18.1 7.4A7.6 7.6 0 0 1 12 19.6z',
        finger: 'M9 22c-2.8 0-5-2.2-5-5v-6c0-.8.7-1.5 1.5-1.5S7 10.2 7 11v2V4.5C7 3.7 7.7 3 8.5 3S10 3.7 10 4.5V11l.1-1.5c0-.8.7-1.5 1.5-1.5s1.5.7 1.5 1.5V11V10c0-.8.7-1.5 1.5-1.5s1.4.7 1.4 1.5v1.2c0-.8.7-1.4 1.5-1.4S19 11.4 19 12.2V16c0 3.3-2.7 6-6 6H9z',
        nail: 'M12 2c2.6 0 4.5 2.2 4.5 4.8V20c0 1.1-.9 2-2 2h-5c-1.1 0-2-.9-2-2V6.8C7.5 4.2 9.4 2 12 2zm0 1.6c-1.6 0-2.8 1.3-2.8 3.2 0 1.2 1.2 2 2.8 2s2.8-.8 2.8-2c0-1.9-1.2-3.2-2.8-3.2z',
        pick: 'M12 22C8 18.5 3 12 3 7.5 3 4 6.8 2 12 2s9 2 9 5.5C21 12 16 18.5 12 22z'
    };
    function svgIcon(d, path) {           // dal parser HTML: l'SVG in linea prende il suo namespace da solo
        var w = d.createElement('span');
        w.className = 'gt-ticon-w';
        w.innerHTML = '<svg class="gt-ticon" viewBox="0 0 24 24" aria-hidden="true"><path d="' + path + '"/></svg>';
        return w;
    }

    // opts: {api, state, partId, model, getPart(), sendCC(cc, v, final), createKnob, createCoalescer, say, errorText}
    // -> {destroy, sync(part)}
    function mountConsole(host, opts) {
        var d = root.document, api = opts.api, gm = GM();
        var modelId = opts.model || 'classical', model = gm.model(modelId) || gm.model('classical');
        var classical = model.engine === 'guitard';
        var url = '/api/' + gm.CLASSICAL_ALIAS, me = 'gt' + (++uid), dead = false;
        var values = Object.assign({}, DEFAULTS), presets = [], current = null, classicalOn = null;
        var dragging = {}, knobs = {}, presetBtns = {}, switches = {}, segs = {}, sfKnobs = {};
        var palmHeld = null;
        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        function btn(cls, text) { var b = el('button', cls, text); b.type = 'button'; return b; }
        function fail(r) { if (!dead && opts.say) opts.say(opts.errorText(r), 'error'); }
        function part() { return opts.getPart ? opts.getPart() : null; }

        var box = el('div', 'gt gt-' + model.theme + (classical ? ' gt-classical' : ' gt-sf'));
        box.setAttribute('data-model', model.id);
        host.appendChild(box);

        /* ── manico: corde che vibrano, nome del modello ── */
        var hero = el('div', 'gt-hero');
        var neck = el('div', 'gt-neck');
        neck.setAttribute('aria-hidden', 'true');
        for (var f = 1; f <= 12; f++) {          // tasti alla distanza vera (regola del 12° tasto), 12° al 92%
            var fret = el('span', 'gt-fret');
            fret.style.left = fretPos(f) + '%';
            neck.appendChild(fret);
            if ([3, 5, 7, 9, 12].indexOf(f) >= 0) {
                var dot = el('span', 'gt-dot' + (f === 12 ? ' gt-dot2' : ''));
                dot.style.left = ((fretPos(f - 1) + fretPos(f)) / 2) + '%';
                neck.appendChild(dot);
            }
        }
        var strings = [];
        for (var s = 0; s < 6; s++) {          // 0 = Mi basso, in basso come guardando la chitarra suonata
            var st = el('span', 'gt-str' + (s < 3 ? ' gt-wound' : ''));
            st.style.setProperty('--i', 5 - s);
            st.style.setProperty('--w', (2.6 - s * 0.32).toFixed(2) + 'px');
            neck.appendChild(st);
            strings.push(st);
        }
        neck.appendChild(el('span', 'gt-glare'));
        hero.appendChild(neck);
        var plate = el('div', 'gt-plate');
        var pi = el('i', 'fas ' + model.icon + ' gt-plate-icon');
        pi.setAttribute('aria-hidden', 'true');
        plate.appendChild(pi);
        var pt = el('div', 'gt-plate-text');
        pt.appendChild(el('span', 'gt-plate-name', gm.label(model.id)));
        pt.appendChild(el('span', 'gt-plate-sub', classical ? tx('guitar.d_classical') : tx('guitar.d_sf') + ' · GM ' + (model.program + 1)));
        plate.appendChild(pt);
        hero.appendChild(plate);
        box.appendChild(hero);

        var oneString = 0, alt = false, lastHit = 0;
        function pluck() {
            var mode = segmentOf('strum', values.strum);
            var now = Date.now();
            if (mode === 'alternate') { alt = now - lastHit > 1000 ? false : !alt; }
            lastHit = now;
            var order = strumOrder(mode, alt, oneString);
            oneString = (oneString + 2) % 6;
            var gap = mode === 'off' ? 0 : Math.round(4 + 36 * (1 - values.strum_speed / 127)) * 1.5;   // un po' piu' lento: si vede
            order.forEach(function (i, k) {
                var e = strings[i];
                e.classList.remove('gt-pluck');
                void e.offsetWidth;          // eslint-disable-line no-void
                e.style.animationDelay = (k * gap) + 'ms';
                e.classList.add('gt-pluck');
            });
            box.classList.remove('gt-hit');
            void box.offsetWidth;            // eslint-disable-line no-void
            box.classList.add('gt-hit');
        }

        /* ── modelli ── */
        var chipsRow = el('div', 'gt-models');
        chipsRow.setAttribute('role', 'group');
        chipsRow.setAttribute('aria-label', tx('guitar.modello'));
        box.appendChild(chipsRow);
        var chipsKey = null, switching = false;
        function others() {
            var st = opts.state, live = L(), out = [];
            if (!st) return out;
            var daw = st.get ? st.get('daw') : null;
            for (var k = 0; k < 16; k++) if (k !== opts.partId && live.trackActive(daw, k)) out.push(st.getPart(k));
            return out;
        }
        function drawChips() {
            var list = modelChips({ current: model.id, takenBy: gm.classicalTakenBy(others()), classicalOn: classicalOn });
            var key = JSON.stringify(list);
            if (key === chipsKey) return;
            chipsKey = key;
            chipsRow.textContent = '';
            list.forEach(function (c) {
                var b = btn('gt-chip gt-' + c.theme);
                b.setAttribute('data-model', c.id);
                b.setAttribute('aria-pressed', c.current ? 'true' : 'false');
                if (!c.ok) b.setAttribute('aria-disabled', 'true');
                var ic = el('i', 'fas ' + c.icon + ' gt-chip-icon');
                ic.setAttribute('aria-hidden', 'true');
                b.appendChild(ic);
                b.appendChild(el('span', 'gt-chip-name', c.label));
                b.appendChild(el('span', 'gt-chip-sub', c.reason || c.sub));
                b.setAttribute('aria-label', c.label + ', ' + (c.reason || c.sub));
                chipsRow.appendChild(b);
            });
        }
        chipsRow.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('[data-model]') : null;
            if (!b || switching || b.getAttribute('aria-pressed') === 'true') return;
            if (b.getAttribute('aria-disabled') === 'true') {
                var why = b.querySelector('.gt-chip-sub');
                if (why && opts.say) opts.say(why.textContent, 'warn');
                return;
            }
            switching = true;
            box.classList.add('gt-switching');
            b.classList.add('gt-chip-go');
            gm.apply(opts.partId, b.getAttribute('data-model'), { api: api, state: opts.state, others: others(), say: opts.say,
                errorText: opts.errorText }).then(function () {
                switching = false;                      // se e' andato, part_panel rimonta il pannello col modello nuovo
                if (!dead) { box.classList.remove('gt-switching'); b.classList.remove('gt-chip-go'); }
            }, function () { switching = false; if (!dead) box.classList.remove('gt-switching'); });
        });

        var face = el('div', 'gt-face');
        box.appendChild(face);

        /* ── strum: per tutti i modelli ── */
        var strumBar = el('div', 'gt-strum');
        strumBar.appendChild(el('span', 'gt-sec-title', tx('guitar.g_strum')));
        var strumSeg = el('div', 'gt-strum-seg');
        strumSeg.setAttribute('role', 'group');
        strumSeg.setAttribute('aria-label', controlLabel('strum'));
        segs.strum = {};
        SEGMENTS.strum.forEach(function (o) {
            var b = btn('gt-sbtn');
            b.setAttribute('data-v', o[0]);
            var ic = el('i', 'fas ' + STRUM_ICON[o[0]]);
            ic.setAttribute('aria-hidden', 'true');
            b.appendChild(ic);
            b.appendChild(el('span', '', tx(CHOICE_KEYS[o[0]])));
            b.addEventListener('click', function () { setStrum('strum', o[1]); });
            segs.strum[o[0]] = b;
            strumSeg.appendChild(b);
        });
        strumBar.appendChild(strumSeg);
        var speedKnob = opts.createKnob({ label: controlLabel('strum_speed'), ariaLabel: controlLabel('strum_speed'), min: 0, max: 127,
            def: 50, size: 'lg', color: 'var(--gt-accent)', format: function (v) { return knobText('strum_speed', v); },
            onChange: function (v, final) { setStrum('strum_speed', v, !!final, true); },
            onDrag: function (on) { dragging.strum_speed = on; } });
        speedKnob.el.classList.add('gt-speed');
        strumBar.appendChild(speedKnob.el);
        face.appendChild(strumBar);

        var coal = opts.createCoalescer(function (name, value) {
            var changes = {};
            changes[name] = value;
            api.request('POST', url, { changes: changes, origin: me }).then(function (r) {
                if (!r.ok) fail(r); else if (!dead && r.body) { current = r.body.preset; paint(); }
            });
        }, 40);
        function setStrum(name, v, final, fromKnob) {
            values[name] = v;
            if (!fromKnob) paint(); else paintStrum();
            if (classical) { current = null; coal.push(name, v, null, final !== false); paintPresets(); return; }
            opts.sendCC(name === 'strum' ? +gm.STRUM_CC : +gm.SPEED_CC, v, final !== false);
        }
        function paintStrum() {
            var on = segmentOf('strum', values.strum);
            Object.keys(segs.strum).forEach(function (id) { segs.strum[id].setAttribute('aria-pressed', id === on ? 'true' : 'false'); });
            box.setAttribute('data-strum', on);
            if (!dragging.strum_speed) speedKnob.set(values.strum_speed);
        }

        function paintPresets() {
            Object.keys(presetBtns).forEach(function (id) { presetBtns[id].setAttribute('aria-pressed', id === current ? 'true' : 'false'); });
        }
        function paint() {
            paintStrum();
            Object.keys(knobs).forEach(function (k) { if (!dragging[k]) knobs[k].set(values[k]); });
            paintPresets();
            Object.keys(switches).forEach(function (k) { switches[k].setAttribute('aria-pressed', values[k] >= 64 ? 'true' : 'false'); });
            Object.keys(segs).forEach(function (k) {
                if (k === 'strum') return;
                var on = k === 'touch' ? touchChoice(values) : segmentOf(k, values[k]);
                Object.keys(segs[k]).forEach(function (id) { segs[k][id].setAttribute('aria-pressed', id === on ? 'true' : 'false'); });
            });
            if (classical) box.setAttribute('data-touch', touchChoice(values));
        }
        function take(body) {
            if (!body) return;
            if ('enabled' in body) { classicalOn = body.enabled !== false; drawChips(); }
            if (!classical) return;
            if (body.values) Object.keys(body.values).forEach(function (k) {
                if (!(k in values)) return;
                if (k === 'palm' && palmHeld !== null) return;   // durante il tocco lungo resta alzato
                values[k] = body.values[k];
            });
            if ('preset' in body) current = body.preset;
            if (body.presets) { presets = body.presets; drawPresets(); }
            paint();
        }

        var presetRow = null, learnTargets = {};
        function drawPresets() {
            if (!presetRow) return;
            presetRow.textContent = '';
            presetBtns = {};
            presets.forEach(function (p) {
                var b = btn('gt-preset', presetLabel(p));
                b.addEventListener('click', function () {
                    api.request('POST', url, { preset: p.id, origin: me }).then(function (r) { if (!r.ok) fail(r); else take(r.body); });
                });
                presetBtns[p.id] = b;
                if (!p.user) { presetRow.appendChild(b); return; }
                var wrap = el('div', 'gt-pwrap');
                wrap.appendChild(b);
                var x = btn('gt-pdel', '×');
                x.setAttribute('aria-label', tx('guitar.cancella') + ': ' + p.name);
                x.title = tx('guitar.cancella');
                x.addEventListener('click', function () {
                    if (root.confirm && !root.confirm(tx('guitar.confirm_del') + ' ' + p.name + '?')) return;
                    api.request('DELETE', url + '/presets/' + encodeURIComponent(p.id)).then(function (r) { if (!r.ok) fail(r); else take(r.body); });
                });
                wrap.appendChild(x);
                presetRow.appendChild(wrap);
            });
            paint();
        }

        function group(title, cls) {
            var g = el('div', 'gt-group ' + (cls || ''));
            g.appendChild(el('span', 'gt-sec-title', title));
            var row = el('div', 'gt-row');
            g.appendChild(row);
            return { el: g, row: row };
        }

        if (classical) buildClassical(); else buildSoundFont();

        function buildClassical() {
            presetRow = el('div', 'gt-presets');
            presetRow.setAttribute('role', 'group');
            presetRow.setAttribute('aria-label', tx('guitar.suono'));
            face.appendChild(presetRow);
            var saveRow = el('div', 'gt-save');
            var nameIn = el('input', 'gt-save-name');
            nameIn.type = 'text';
            nameIn.maxLength = 32;
            nameIn.placeholder = tx('guitar.nome_preset');
            nameIn.setAttribute('aria-label', tx('guitar.nome_preset'));
            var saveBtn = btn('gt-save-btn', tx('guitar.salva'));
            function save() {
                var name = nameIn.value.trim();
                if (!name) { nameIn.focus(); return; }
                api.request('POST', url + '/presets', { name: name }).then(function (r) {
                    if (!r.ok) { fail(r); return; }
                    if (!dead) { nameIn.value = ''; take(r.body); }
                });
            }
            saveBtn.addEventListener('click', save);
            nameIn.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); save(); } });
            saveRow.appendChild(nameIn);
            saveRow.appendChild(saveBtn);

            var groups = el('div', 'gt-groups');
            face.appendChild(groups);
            LAYOUT.forEach(function (g) {
                var gr = group(tx(GROUP_KEYS[g[0]]), 'gt-g-' + g[0]);
                g[1].forEach(function (name) {
                    var label = controlLabel(name);
                    if (name === 'flat') return;      // e' il primo pulsante del tocco, qui sotto
                    if (name === 'touch') {           // quattro icone grandi: nessuno (la classica di prima) + tre tocchi
                        var tw = el('div', 'gt-touch');
                        tw.setAttribute('role', 'group');
                        tw.setAttribute('aria-label', label);
                        tw.appendChild(el('span', 'gt-seg-lbl', label));
                        var tb = el('div', 'gt-touch-btns');
                        segs.touch = {};
                        [['none', null]].concat(SEGMENTS.touch).forEach(function (o) {
                            var b = btn('gt-tbtn');
                            b.setAttribute('data-v', o[0]);
                            b.appendChild(svgIcon(d, TOUCH_SVG[o[0]]));
                            b.appendChild(el('span', '', tx(CHOICE_KEYS[o[0]])));
                            b.addEventListener('click', function () {
                                if (o[1] === null) { set('flat', 127); return; }
                                if (values.flat >= 64) set('flat', 0);
                                set(name, o[1]);
                            });
                            segs.touch[o[0]] = b;
                            tb.appendChild(b);
                        });
                        tw.appendChild(tb);
                        gr.row.appendChild(tw);
                        learnTargets[name] = tw;
                        return;
                    }
                    if (SEGMENTS[name]) {
                        var seg = el('div', 'gt-seg');
                        seg.setAttribute('role', 'group');
                        seg.setAttribute('aria-label', label);
                        seg.appendChild(el('span', 'gt-seg-lbl', label));
                        var btns = el('div', 'gt-seg-btns');
                        segs[name] = {};
                        SEGMENTS[name].forEach(function (o) {
                            var b = btn('gt-seg-btn', '±' + o[0]);
                            b.addEventListener('click', function () { set(name, o[1]); });
                            segs[name][o[0]] = b;
                            btns.appendChild(b);
                        });
                        seg.appendChild(btns);
                        gr.row.appendChild(seg);
                        learnTargets[name] = seg;
                        return;
                    }
                    if (SWITCHES[name]) {
                        var sw = btn('gt-switch', label);
                        sw.addEventListener('click', function () { set(name, values[name] >= 64 ? 0 : 127); });
                        switches[name] = sw;
                        gr.row.appendChild(sw);
                        learnTargets[name] = sw;
                        return;
                    }
                    var k = opts.createKnob({ label: label, ariaLabel: label, min: 0, max: 127, def: DEFAULTS[name], size: 'lg',
                        color: 'var(--gt-accent)', format: function (v) { return knobText(name, v); },
                        onChange: function (v, final) {
                            values[name] = v;
                            current = null;
                            paintPresets();
                            coal.push(name, v, null, !!final);
                        },
                        onDrag: function (on) { dragging[name] = on; } });
                    knobs[name] = k;
                    gr.row.appendChild(k.el);
                    learnTargets[name] = k.el;
                });
                if (g[0] === 'mano') gr.row.appendChild(palmButton());
                groups.appendChild(gr.el);
            });
            face.appendChild(saveRow);
        }

        function set(name, v, final) {
            values[name] = v;
            current = null;
            paint();
            coal.push(name, v, null, final !== false);
        }

        function palmButton() {          // palm mute a pressione: col dito o col mouse, finche' resta premuto
            var hold = btn('gt-palm', tx('guitar.palm_hold'));
            hold.setAttribute('aria-pressed', 'false');
            var down = function (e) {
                if (palmHeld !== null) return;
                if (e && e.pointerId !== undefined && hold.setPointerCapture) {
                    try { hold.setPointerCapture(e.pointerId); } catch (_) { /* non serve */ }
                }
                palmHeld = values.palm;
                hold.setAttribute('aria-pressed', 'true');
                values.palm = 127;
                paint();
                coal.push('palm', 127, null, true);
            };
            var up = function () {
                if (palmHeld === null) return;
                var back = palmHeld;
                palmHeld = null;
                hold.setAttribute('aria-pressed', 'false');
                values.palm = back;
                paint();
                coal.push('palm', back, null, true);
            };
            hold.addEventListener('pointerdown', function (e) { e.preventDefault(); down(e); });
            hold.addEventListener('pointerup', up);
            hold.addEventListener('pointercancel', up);
            hold.addEventListener('lostpointercapture', up);
            hold.addEventListener('contextmenu', function (e) { e.preventDefault(); });   // tocco lungo: niente menu
            hold.addEventListener('keydown', function (e) { if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) { e.preventDefault(); down(); } });
            hold.addEventListener('keyup', function (e) { if (e.key === ' ' || e.key === 'Enter') up(); });
            hold.addEventListener('blur', up);
            return hold;
        }

        function buildSoundFont() {
            var groups = el('div', 'gt-groups');
            face.appendChild(groups);
            SF_GROUPS.forEach(function (g) {
                var gr = group(tx(g.title), 'gt-g-' + g.id);
                g.ccs.forEach(function (c) {
                    var cc = c[0], label = tx(c[1]);
                    var k = opts.createKnob({ label: label, ariaLabel: label + ' (CC' + cc + ')', min: 0, max: 127, def: SF_DEF[cc],
                        size: 'lg', bipolar: cc !== 91 && cc !== 93 && cc !== 85, color: g.color,
                        format: function (v) { return sfKnobText(cc, v); },
                        onChange: function (v, final) { opts.sendCC(cc, v, !!final); },
                        onDrag: function (on) { dragging['cc' + cc] = on; } });
                    sfKnobs[cc] = k;
                    gr.row.appendChild(k.el);
                });
                groups.appendChild(gr.el);
            });
            face.appendChild(el('p', 'gt-note', tx('guitar.sf_nota')));
        }

        // Chitarra del SoundFont: manopole e strum dai CC della parte (part_panel chiama sync a ogni aggiornamento).
        function sync(p) {
            if (dead) return;
            drawChips();
            if (classical || !p) return;
            var cc = p.cc || {};
            Object.keys(sfKnobs).forEach(function (k) {
                if (dragging['cc' + k]) return;
                sfKnobs[k].set(Number.isInteger(cc[k]) ? cc[k] : SF_DEF[k]);
            });
            var st = gm.strumOf(p);
            values.strum = st.strum;
            values.strum_speed = st.speed;
            paintStrum();
        }

        paint();
        sync(part());

        // MIDI learn (cc_learn.js) della Classica: quale controller della tastiera muove ogni comando
        var CL = root.MatSynth && root.MatSynth.ccLearn;
        var learn = null;
        if (classical && CL) {
            learnTargets.strum = strumSeg;
            learnTargets.strum_speed = speedKnob.el;
            learn = CL.mount({ api: api, inst: gm.CLASSICAL_ALIAS, host: box, bar: plate, switches: SWITCHES,
                label: controlLabel, say: opts.say, errorText: opts.errorText });
            if (learn) Object.keys(learnTargets).forEach(function (k) { learn.bind(learnTargets[k], k); });
        }

        var unsub = api.on && classical ? api.on(gm.CLASSICAL_ALIAS + '_changed', function (m) {
            if (!m || !m.values || m.origin === me) return;
            take({ values: m.values });
            current = null;
            api.request('GET', url).then(function (r) { if (r.ok && !dead) take(r.body); });
        }) : function () {};
        var unsubPresets = api.on && classical ? api.on(gm.CLASSICAL_ALIAS + '_presets', function (m) { if (!dead) take(m); }) : function () {};
        // corde che vibrano: la parte di questo pannello sta suonando (max ~10 eventi al secondo dal router)
        var unsubAct = api.on && Number.isInteger(opts.partId) ? api.on('input_activity', function (m) {
            if (dead || !m || !Array.isArray(m.parts) || m.parts.indexOf(opts.partId) < 0) return;
            pluck();
        }) : function () {};
        // Classica: valori e preset; per tutti: se guitard e' acceso (scheda Classica)
        api.request('GET', url).then(function (r) {
            if (dead) return;
            if (!r.ok) { if (classical) fail(r); else { classicalOn = false; drawChips(); } return; }
            take(r.body);
        });
        root.requestAnimationFrame && root.requestAnimationFrame(function () { box.classList.add('gt-in'); });

        return {
            sync: sync,
            destroy: function () {
                if (palmHeld !== null) coal.push('palm', palmHeld, null, true);   // chiuso col dito ancora giu'
                if (learn) learn.destroy();
                dead = true; unsub(); unsubPresets(); unsubAct(); coal.flush(); box.remove();
            }
        };
    }

    return { STRUM: STRUM, LAYOUT: LAYOUT, DEFAULTS: DEFAULTS, SEGMENTS: SEGMENTS, SWITCHES: SWITCHES, SF_GROUPS: SF_GROUPS,
        segmentOf: segmentOf, touchChoice: touchChoice, knobText: knobText, sfKnobText: sfKnobText, presetLabel: presetLabel, modelChips: modelChips,
        strumOrder: strumOrder, fretPos: fretPos, mountConsole: mountConsole };
});
