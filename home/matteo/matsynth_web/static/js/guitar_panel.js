/* MatSynth - guitar_panel.js
 * Pannello dello strumento Chitarra nella scheda Suono della parte (part_panel.js). Un solo pannello per tutti i
 * modelli (guitar_models.js):
 *  - in testa il manico: le dita sulle corde e i tasti delle note che suonano davvero (evento `guitar_notes` del
 *    router, stessa scelta di corda di guitard e strings.py) e il tratto di corda fra il dito e il ponte che vibra;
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
    // `real` = corde reali (una nota per corda, come una chitarra vera); vale anche per le chitarre del SoundFont (CC88)
    var LAYOUT = [['tono', ['bright', 'pluck', 'body', 'decay']], ['tecnica', ['real', 'bend_range']],
        ['mano', ['touch', 'flat', 'vel_touch', 'palm', 'noise']]];   // `flat` = il pulsante "Nessuno" del tocco, non un comando a se'
    // valori iniziali = preset "Nylon" (guitar_params.py)
    var DEFAULTS = { bright: 64, pluck: 64, body: 64, decay: 64, strum: 0, strum_speed: 64, real: 127, noise: 40,
        bend_range: 0, palm: 0, touch: 64, flat: 0, vel_touch: 0 };
    // comandi a scatti: [id della scelta, valore mandato], stesse fasce di guitard.cpp (guitar_params.*_STEPS)
    var SEGMENTS = {
        strum: [['off', 0], ['down', 40], ['alternate', 80], ['up', 112]],
        touch: [['finger', 20], ['nail', 64], ['pick', 110]],
        bend_range: [['2', 0], ['5', 64], ['12', 110]]
    };
    var SWITCHES = { real: true, vel_touch: true };   // real = corde reali (da 64 acceso); vel_touch = tocco secondo la velocity (da 64 acceso)
    // manopole delle chitarre del SoundFont: CC della parte (midi_router.CC_KEYS)
    var SF_GROUPS = [
        { id: 'filtro', title: 'guitar.g_filtro', ccs: [[74, 'guitar.k_tone'], [71, 'guitar.k_resonance']], color: '#ffb454' },
        { id: 'inviluppo', title: 'guitar.g_inviluppo', ccs: [[73, 'guitar.k_attack'], [75, 'guitar.k_decay'], [85, 'guitar.k_sustain'],
            [72, 'guitar.k_release']], color: '#5fd3a0' },
        { id: 'effetti', title: 'guitar.g_effetti', ccs: [[91, 'guitar.k_reverb'], [93, 'guitar.k_chorus']], color: '#7c9cff' }
    ];
    var SF_DEF = { 71: 64, 72: 64, 73: 64, 74: 64, 75: 64, 85: 0, 89: 64, 91: 0, 93: 0, 88: 127 };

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
    // Tempo fra una corda e l'altra dello strum (strum.spacing_ms, guitard.cpp): 127 -> 4 ms, 0 -> 160 ms, esponenziale.
    function strumGapMs(v) { return 4 * Math.pow(40, 1 - (Number(v) || 0) / 127); }
    function secs(t) { return (t < 1 ? Math.round(t * 1000) + ' ms' : t.toFixed(1).replace('.', ',') + ' s'); }

    // Testo sotto la manopola della Classica: le grandezze vere dove guitard ne ha una.
    function knobText(name, v) {
        v = Number(v) || 0;
        if (name === 'decay') return secs(2 + 20 * Math.pow(v / 127, 1.3));                 // T60 del Mi basso
        if (name === 'strum_speed') return Math.round(strumGapMs(v)) + ' ms';              // tra una corda e l'altra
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
        arpeggio: 'guitar.preset_arpeggio', pick: 'guitar.preset_pick' };
    var CONTROL_KEYS = { bright: 'guitar.c_bright', pluck: 'guitar.c_pluck', body: 'guitar.c_body', decay: 'guitar.c_decay',
        strum: 'guitar.c_strum', strum_speed: 'guitar.c_strum_speed', real: 'guitar.c_real', noise: 'guitar.c_noise',
        bend_range: 'guitar.c_bend_range', palm: 'guitar.c_palm', touch: 'guitar.c_touch', vel_touch: 'guitar.c_vel_touch' };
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

    // Manico disegnato: 19 tasti come una classica vera, alla distanza vera (regola del 12° tasto), il 19° al 97%.
    var FRETS_DRAWN = 19;
    function fretPos(f) { return +((1 - Math.pow(2, -f / 12)) / (1 - Math.pow(2, -FRETS_DRAWN / 12)) * 97).toFixed(2); }
    // Dove sta il dito per il tasto f: a meta' fra i due tasti; 0 = corda a vuoto (al capotasto); oltre il 19° (il
    // cantino arriva al 24°) in fila verso il bordo.
    function fingerPos(f) {
        if (f <= 0) return 0.8;
        if (f > FRETS_DRAWN) return +Math.min(99.4, 97 + (f - FRETS_DRAWN) * 0.5).toFixed(2);
        return +((fretPos(f - 1) + fretPos(f)) / 2).toFixed(2);
    }

    // Corde e tasti delle note che suonano: le regole di strings.py e di pick() in guitard.cpp, cosi' le dita disegnate
    // sono quelle che la chitarra usa davvero. 0 = Mi basso.
    var OPEN = [40, 45, 50, 55, 59, 64], FRETS_ON = [19, 19, 19, 19, 19, 24];
    var LOW = OPEN[0], HIGH = OPEN[5] + 24;
    function fold(n) { while (n < LOW) n += 12; while (n > HIGH) n -= 12; return n; }
    function Fingers() { this.held = [null, null, null, null, null, null]; this.age = 0; }
    // -> {string, fret, note (piegata nell'estensione)}: la stessa nota ripizzica la sua corda, se no la piu' acuta
    // libera che la raggiunge, se no la piu' vecchia (la nota che c'era e' fermata).
    Fingers.prototype.on = function (note) {
        var n = fold(note), h = this.held, s, best = -1;
        for (s = 0; s < 6; s++) if (h[s] && h[s].note === n) { h[s].age = ++this.age; return { string: s, fret: n - OPEN[s], note: n }; }
        for (s = 5; s >= 0; s--) {
            if (n < OPEN[s] || n > OPEN[s] + FRETS_ON[s]) continue;
            if (!h[s]) { best = s; break; }
            if (best < 0 || h[s].age < h[best].age) best = s;
        }
        if (best < 0) return null;
        h[best] = { note: n, age: ++this.age };
        return { string: best, fret: n - OPEN[best], note: n };
    };
    // -> corda lasciata, o -1
    Fingers.prototype.off = function (note) {
        var n = fold(note);
        for (var s = 0; s < 6; s++) if (this.held[s] && this.held[s].note === n) { this.held[s] = null; return s; }
        return -1;
    };
    Fingers.prototype.clear = function () { this.held = [null, null, null, null, null, null]; };

    // Vibrazione disegnata: la frequenza vera non si vedrebbe, quindi rallentata (corde gravi lente, acute veloci, 6-16 Hz);
    // durata come in guitard: le gravi e le corde a vuoto suonano piu' a lungo, i tasti alti meno (secondi a 1/e).
    function vibHz(note) { return +(6 + Math.max(0, Math.min(1, (fold(note) - LOW) / 48)) * 10).toFixed(2); }
    function ringTau(string, fret) { return +((1.6 - string * 0.16) / (1 + 1.2 * Math.min(fret, 12) / 12)).toFixed(3); }
    // Ampiezza (px) del ventre al tempo t (s) dal pizzico: smorzata, oscillante; `tau` piu' corto al rilascio.
    function vibAmp(peak, hz, tau, t) { return t < 0 ? 0 : peak * Math.exp(-t / tau) * Math.cos(2 * Math.PI * hz * t); }

    // Classica con lo strum: guitard sfalsa le note da se', al router arrivano insieme. Ritardi (ms) per le corde di un
    // accordo nell'ordine in cui le prende la pennata (giu': dal Mi basso; su: dal cantino).
    function strumDelays(strs, up, gapMs) {
        var order = strs.slice().sort(function (a, b) { return up ? b - a : a - b; });
        return strs.map(function (s) { return Math.round(order.indexOf(s) * gapMs); });
    }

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

        /* ── manico: dita sulle note vere, corda che vibra fra il dito e il ponte, nome del modello ── */
        var hero = el('div', 'gt-hero');
        var neck = el('div', 'gt-neck');
        neck.setAttribute('aria-hidden', 'true');
        for (var f = 1; f <= FRETS_DRAWN; f++) {
            var fret = el('span', 'gt-fret');
            fret.style.left = fretPos(f) + '%';
            neck.appendChild(fret);
            if ([3, 5, 7, 9, 12, 15, 17, 19].indexOf(f) >= 0) {
                var dot = el('span', 'gt-dot' + (f === 12 ? ' gt-dot2' : ''));
                dot.style.left = ((fretPos(f - 1) + fretPos(f)) / 2) + '%';
                neck.appendChild(dot);
            }
        }
        var vibs = [], dots = [];
        for (var s = 0; s < 6; s++) {          // 0 = Mi basso, in basso come guardando la chitarra suonata
            var st = el('span', 'gt-str' + (s < 3 ? ' gt-wound' : ''));
            st.style.setProperty('--i', 5 - s);
            st.style.setProperty('--w', (2.6 - s * 0.32).toFixed(2) + 'px');
            neck.appendChild(st);
            // tratto che vibra: dal dito al ponte (a destra), un solo path per corda mosso da un rAF
            var vw = el('span', 'gt-vib');
            vw.style.setProperty('--i', 5 - s);
            vw.style.setProperty('--w', (2.6 - s * 0.32).toFixed(2));
            vw.innerHTML = '<svg viewBox="0 -10 1000 20" preserveAspectRatio="none"><path class="gt-vib-glow"/><path class="gt-vib-core"/></svg>';
            neck.appendChild(vw);
            var fd = el('span', 'gt-finger');
            fd.style.setProperty('--i', 5 - s);
            fd.style.setProperty('--w', (2.6 - s * 0.32).toFixed(2));
            neck.appendChild(fd);
            var ps = vw.querySelectorAll('path');
            vibs.push({ el: vw, paths: [ps[0], ps[1]], x0: 0, t0: 0, rel: -1, peak: 0, hz: 8, tau: 1, run: false });
            dots.push(fd);
        }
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

        var fingers = new Fingers(), alt = false, lastStrum = 0, raf = 0, timers = [];
        var still = !!(root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches);
        var REL_TAU = 0.09;                    // il dito che lascia la corda la ferma in fretta
        function later(ms, fn) {
            var id = root.setTimeout(function () { timers.splice(timers.indexOf(id), 1); if (!dead) fn(); }, ms);
            timers.push(id);
        }
        function now() { return root.performance && root.performance.now ? root.performance.now() : Date.now(); }
        function frame() {
            raf = 0;
            var t1 = now(), any = false;
            vibs.forEach(function (v) {
                if (!v.run) return;
                var t = (t1 - v.t0) / 1000, env = v.peak * Math.exp(-t / v.tau);
                if (v.rel >= 0) env *= Math.exp(-Math.max(0, t1 - v.rel) / 1000 / REL_TAU);
                var a = still ? 0 : env * Math.cos(2 * Math.PI * v.hz * t);
                var d = 'M' + v.x0 + ' 0Q' + ((v.x0 + 1000) / 2) + ' ' + (2 * a).toFixed(2) + ' 1000 0';
                v.paths[0].setAttribute('d', d);
                v.paths[1].setAttribute('d', d);
                var lit = v.peak ? env / v.peak : 0;
                if (v.rel >= 0 && lit < 0.04) { v.run = false; v.el.classList.remove('gt-on'); return; }
                // tenuta: resta una scia tenue anche quando quasi non si muove piu'
                v.el.style.opacity = (v.rel >= 0 ? lit : 0.3 + 0.7 * lit).toFixed(3);
                if (lit < 0.02) { v.run = false; return; }
                any = true;
            });
            if (any) raf = root.requestAnimationFrame(frame);
        }
        function kick() { if (!raf && root.requestAnimationFrame) raf = root.requestAnimationFrame(frame); }
        function pluck(s, fretN, note, vel) {
            var v = vibs[s];
            v.x0 = Math.round(fingerPos(fretN) * 10);
            v.t0 = now(); v.rel = -1; v.run = true;
            v.peak = 1.2 + 3.8 * Math.max(1, vel) / 127;
            v.hz = vibHz(note); v.tau = ringTau(s, fretN);
            v.el.classList.add('gt-on');
            var dt = dots[s];
            dt.classList.remove('gt-press');
            void dt.offsetWidth;               // eslint-disable-line no-void
            dt.classList.add('gt-press');
            kick();
        }
        function press(r) {                    // il dito si appoggia (subito, anche se la pennata lo pizzica dopo)
            var dt = dots[r.string];
            dt.style.left = fingerPos(r.fret) + '%';
            dt.classList.toggle('gt-open', r.fret === 0);
            dt.classList.add('gt-on');
            hero.classList.add('gt-playing');
        }
        function lift(s) {
            dots[s].classList.remove('gt-on', 'gt-press');
            if (fingers.held.every(function (h) { return !h; })) hero.classList.remove('gt-playing');
            var v = vibs[s];
            if (v.el.classList.contains('gt-on') && v.rel < 0) { v.rel = now(); v.run = true; kick(); }
        }
        function clearAll() {
            timers.splice(0).forEach(function (id) { root.clearTimeout(id); });
            fingers.clear();
            for (var i = 0; i < 6; i++) lift(i);
        }
        function strike(r, vel, delay) {      // pizzica la corda del dito `r` (dopo `delay` ms se e' ancora sua)
            if (delay > 0) later(delay, function () { var h = fingers.held[r.string]; if (h && h.note === r.note) pluck(r.string, r.fret, r.note, vel); });
            else pluck(r.string, r.fret, r.note, vel);
        }
        function noteOn(note, vel) { var r = fingers.on(note); if (r) { press(r); strike(r, vel, 0); } }
        function noteOff(note) { var s = fingers.off(note); if (s >= 0) lift(s); }
        // Un gruppo di note del router (gia' in ordine, `dt` ms dal primo). Classica con lo strum: le note arrivano
        // insieme e guitard le sfalsa, quindi qui le dita si posano insieme e le corde si pizzicano in fila.
        function apply(list) {
            var mode = segmentOf('strum', values.strum), stagger = classical && mode !== 'off';
            var i = 0;
            while (i < list.length) {
                var e = list[i];
                if (stagger && e[1] >= 0 && e[2] > 0) {
                    var group = [];
                    while (i < list.length && list[i][1] >= 0 && list[i][2] > 0 && list[i][3] - e[3] <= 30) group.push(list[i++]);
                    var strumNow = function (group) {
                        var t = Date.now();
                        if (mode === 'alternate') alt = t - lastStrum > 1000 ? false : !alt;
                        lastStrum = t;
                        var up = mode === 'up' || (mode === 'alternate' && alt);
                        var rs = group.map(function (g) { var r = fingers.on(g[1]); if (r) press(r); return r; });
                        var del = strumDelays(rs.map(function (r) { return r ? r.string : -1; }), up, strumGapMs(values.strum_speed));
                        rs.forEach(function (r, k) { if (r) strike(r, group[k][2], del[k]); });
                    };
                    if (e[3] > 0) later(e[3], strumNow.bind(null, group)); else strumNow(group);
                    continue;
                }
                (function (ev) {
                    var run = function () {
                        if (ev[1] < 0) clearAll();
                        else if (ev[2] > 0) noteOn(ev[1], ev[2]);
                        else noteOff(ev[1]);
                    };
                    if (ev[3] > 0) later(ev[3], run); else run();
                })(e);
                i++;
            }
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
            def: 64, size: 'lg', color: 'var(--gt-accent)', format: function (v) { return knobText('strum_speed', v); },
            onChange: function (v, final) { setStrum('strum_speed', v, !!final, true); },
            onDrag: function (on) { dragging.strum_speed = on; } });
        speedKnob.el.classList.add('gt-speed');
        strumBar.appendChild(speedKnob.el);
        var realSw = null;                // SoundFont: le corde reali sono un comando della parte (CC88); la Classica ha il suo nel gruppo Tecnica
        if (!classical) {
            realSw = btn('gt-switch gt-real', controlLabel('real'));
            realSw.title = tx('guitar.real_hint');
            realSw.addEventListener('click', function () {
                var v = realSw.getAttribute('aria-pressed') === 'true' ? 0 : 127;
                realSw.setAttribute('aria-pressed', v >= 64 ? 'true' : 'false');
                opts.sendCC(+gm.REAL_CC, v, true);
            });
            strumBar.appendChild(realSw);
        }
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
            if (realSw) realSw.setAttribute('aria-pressed', st.real >= 64 ? 'true' : 'false');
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
        // dita e corde: le note vere della parte di questo pannello (router, max 25 Hz; -1 = tutte ferme)
        var unsubAct = api.on && Number.isInteger(opts.partId) ? api.on('guitar_notes', function (m) {
            if (dead || !m || !Array.isArray(m.notes)) return;
            var mine = m.notes.filter(function (e) { return Array.isArray(e) && (e[0] === opts.partId || e[0] === -1); });
            if (mine.length) apply(mine);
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
                dead = true; unsub(); unsubPresets(); unsubAct(); coal.flush();
                timers.splice(0).forEach(function (id) { root.clearTimeout(id); });
                if (raf && root.cancelAnimationFrame) root.cancelAnimationFrame(raf);
                box.remove();
            }
        };
    }

    return { STRUM: STRUM, LAYOUT: LAYOUT, DEFAULTS: DEFAULTS, SEGMENTS: SEGMENTS, SWITCHES: SWITCHES, SF_GROUPS: SF_GROUPS,
        segmentOf: segmentOf, touchChoice: touchChoice, knobText: knobText, strumGapMs: strumGapMs, sfKnobText: sfKnobText, presetLabel: presetLabel, modelChips: modelChips,
        strumOrder: strumOrder, fretPos: fretPos, fingerPos: fingerPos, Fingers: Fingers, fold: fold, vibHz: vibHz, ringTau: ringTau,
        vibAmp: vibAmp, strumDelays: strumDelays, mountConsole: mountConsole };
});
