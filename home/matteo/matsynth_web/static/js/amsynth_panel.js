/* MatSynth - amsynth_panel.js
 * Pannello dell'Amsynth (amsynth senza interfaccia, synth sottrattivo a due oscillatori) nella scheda Suono della
 * parte: stesso scheletro del piano elettrico (live.css .ep) e identita' propria (.ep.am: alluminio anodizzato scuro,
 * oscilloscopio blu, LED). Oltre alle manopole ha l'oscilloscopio con la forma d'onda che esce dai due oscillatori e le
 * curve degli inviluppi, ridisegnati a ogni movimento.
 * Lo stato e' uno solo e sta sul server: GET/POST /api/amsynth, eventi `amsynth_changed` e `amsynth_presets`.
 * I comandi sono quelli di amsynth_params.py: 36 valori 0..127 (manopole, scelte a posti, interruttori). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.amsynthPanel = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    // gruppi e comandi, nell'ordine di amsynth_params.GROUPS
    var GROUPS = [
        ['osc1', ['osc1_waveform', 'osc1_pulsewidth']],
        ['osc2', ['osc2_waveform', 'osc2_pulsewidth', 'osc2_range', 'osc2_pitch', 'osc2_detune', 'osc2_sync']],
        ['mix', ['osc_mix', 'osc_mix_mode']],
        ['filter', ['filter_type', 'filter_slope', 'filter_cutoff', 'filter_resonance', 'filter_env_amount',
            'filter_kbd_track', 'filter_vel_sens']],
        ['fenv', ['filter_attack', 'filter_decay', 'filter_sustain', 'filter_release']],
        ['aenv', ['amp_attack', 'amp_decay', 'amp_sustain', 'amp_release', 'amp_vel_sens']],
        ['lfo', ['lfo_waveform', 'lfo_freq', 'freq_mod_amount', 'freq_mod_osc', 'filter_mod_amount', 'amp_mod_amount']],
        ['voice', ['keyboard_mode', 'portamento_time', 'portamento_mode', 'distortion_crunch']]
    ];
    // scelte a posti: nome -> etichette (le stesse dell'ordine di amsynth); interruttori: nome -> true
    var WAVES = ['sine', 'pulse', 'trisaw', 'noise', 'sh'];
    var CHOICES = {
        osc1_waveform: WAVES, osc2_waveform: WAVES,
        osc2_range: ['-3', '-2', '-1', '0', '+1', '+2', '+3', '+4'],
        filter_type: ['LP', 'HP', 'BP', 'NOTCH', 'OFF'],
        lfo_waveform: ['sine', 'square', 'tri', 'noise', 'sh', 'sawup', 'sawdown'],
        freq_mod_osc: ['1+2', '1', '2'],
        keyboard_mode: ['poly', 'mono', 'legato']
    };
    var SWITCHES = { osc2_sync: true, osc_mix_mode: true, filter_slope: true, portamento_mode: true };
    var BIG = { filter_cutoff: true, filter_resonance: true };      // le due manopole grandi del filtro
    var BIPOLAR = { osc2_pitch: true, osc2_detune: true, osc_mix: true, filter_env_amount: true };
    var ENV_TIME = { amp_attack: 1, amp_decay: 1, amp_release: 1, filter_attack: 1, filter_decay: 1, filter_release: 1 };
    var DEFAULTS = { // come amsynth_params.defaults(): il server li ridice in GET, questi valgono solo prima della risposta
        osc1_waveform: 64, osc1_pulsewidth: 127, osc2_waveform: 64, osc2_pulsewidth: 127,
        osc2_range: 54, osc2_pitch: 64, osc2_detune: 64, osc2_sync: 0,
        osc_mix: 64, osc_mix_mode: 0, filter_type: 0, filter_slope: 127,
        filter_cutoff: 127, filter_resonance: 0, filter_env_amount: 64, filter_kbd_track: 127,
        filter_vel_sens: 127, filter_attack: 0, filter_decay: 0, filter_sustain: 127,
        filter_release: 0, amp_attack: 0, amp_decay: 0, amp_sustain: 127,
        amp_release: 0, amp_vel_sens: 127, lfo_waveform: 0, lfo_freq: 0,
        freq_mod_amount: 0, freq_mod_osc: 0, filter_mod_amount: 0, amp_mod_amount: 0,
        keyboard_mode: 0, portamento_time: 0, portamento_mode: 0, distortion_crunch: 0
    };

    function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : v; }
    function pct(v) { return Math.round(v * 100 / 127) + '%'; }
    function signed(n, unit) { return (n > 0 ? '+' : n < 0 ? '−' : '') + Math.abs(n) + (unit || ''); }
    function secs(t) { return t < 1 ? Math.round(t * 1000) + ' ms' : t.toFixed(1).replace('.', ',') + ' s'; }

    // tempo di un inviluppo in secondi: amsynth usa 0,0005 + valore^3 con il valore da 0 a 2,5
    function envSeconds(v) { return 0.0005 + Math.pow(clamp(v, 0, 127) / 127 * 2.5, 3); }

    // Testo sotto la manopola, con le unita' vere dove amsynth le dichiara.
    function knobText(name, v) {
        v = Number(v) || 0;
        if (ENV_TIME[name]) return secs(envSeconds(v));
        switch (name) {
            case 'lfo_freq': return (Math.pow(v / 127 * 7.5, 2)).toFixed(1).replace('.', ',') + ' Hz';
            case 'osc2_pitch': return signed(Math.round(v / 127 * 24 - 12), ' st');
            case 'osc2_detune': return signed(Math.round((v / 127 * 2 - 1) * 386), ' ¢');
            case 'osc_mix': {
                var b = Math.round(v / 127 * 100);          // quanto osc 2, il resto osc 1
                return (100 - b) + '/' + b;
            }
            case 'filter_env_amount': return signed(Math.round((v / 127 * 2 - 1) * 16));
            case 'filter_resonance': return Math.round(v * 100 / 127) + '%';
            default: return pct(v);
        }
    }

    function choiceIndex(name, v) {
        var n = CHOICES[name].length;
        return clamp(Math.round(v / 127 * (n - 1)), 0, n - 1);
    }
    function choiceValue(name, i) {
        var n = CHOICES[name].length;
        return Math.round(i * 127 / (n - 1));
    }

    // Forma d'onda di un oscillatore a fase p (0..1): -1..1. Il disegno e' un'anteprima, non la matematica di amsynth.
    function wave(kind, p, pw, seed) {
        switch (kind) {
            case 'sine': return Math.sin(2 * Math.PI * p);
            case 'pulse': return p < 0.5 * (0.05 + 0.95 * pw) ? 1 : -1;
            case 'trisaw': {                   // pw 1 = dente di sega, pw 0 = triangolo
                var saw = 2 * p - 1, tri = 1 - 4 * Math.abs(p - 0.5);
                return tri + (saw - tri) * pw;
            }
            case 'noise': return noise(seed);
            default: return noise(Math.floor(p * 6) + 977);       // sample & hold: gradini
        }
    }
    function noise(i) {                        // rumore ripetibile: lo stesso disegno a ogni ridisegno
        var x = Math.sin(i * 12.9898 + 78.233) * 43758.5453;
        return (x - Math.floor(x)) * 2 - 1;
    }

    // Punti (x 0..1, y -1..1) dell'oscilloscopio: due periodi dell'oscillatore 1 e l'oscillatore 2 alla sua
    // altezza (ottava, semitoni, scordatura), mescolati come fa il pannello (osc_mix; anello = prodotto).
    function scopePoints(values, n) {
        var v = values || DEFAULTS;
        var k1 = CHOICES.osc1_waveform[choiceIndex('osc1_waveform', v.osc1_waveform)];
        var k2 = CHOICES.osc2_waveform[choiceIndex('osc2_waveform', v.osc2_waveform)];
        var pw1 = v.osc1_pulsewidth / 127, pw2 = v.osc2_pulsewidth / 127;
        var oct = choiceIndex('osc2_range', v.osc2_range) - 3;
        var semis = Math.round(v.osc2_pitch / 127 * 24 - 12);
        var det = (v.osc2_detune / 127 * 2 - 1) * 386 / 1200;       // ottave (la scordatura e' in centesimi)
        var ratio = Math.pow(2, oct + semis / 12 + det);
        var mix = v.osc_mix / 127;                                  // 0 = solo osc 1, 1 = solo osc 2
        var ring = v.osc_mix_mode >= 64;
        var sync = v.osc2_sync >= 64;
        var pts = [];
        for (var i = 0; i < n; i++) {
            var x = i / (n - 1), t = x * 2;                         // 2 periodi dell'oscillatore 1
            var p1 = t - Math.floor(t);
            var t2 = sync ? p1 * ratio : t * ratio;
            var p2 = t2 - Math.floor(t2);
            var a = wave(k1, p1, pw1, i), b = wave(k2, p2, pw2, i + 5000);
            var y = ring ? a * b : a * (1 - mix) + b * mix;
            pts.push([x, clamp(y, -1, 1)]);
        }
        return pts;
    }

    // Curva ADSR (x 0..1, y 0..1 con 1 in alto) con le larghezze in radice del tempo, cosi' tempi corti e lunghi si vedono.
    function envPoints(a, d, s, r) {
        var ta = Math.sqrt(envSeconds(a)), td = Math.sqrt(envSeconds(d)), tr = Math.sqrt(envSeconds(r));
        var hold = 0.18 * (ta + td + tr + 0.3), sus = clamp(s, 0, 127) / 127;
        var total = ta + td + hold + tr;
        var x = 0, pts = [[0, 0]];
        x += ta; pts.push([x / total, 1]);
        x += td; pts.push([x / total, sus]);
        x += hold; pts.push([x / total, sus]);
        x += tr; pts.push([1, 0]);
        return pts;
    }

    var OPT_KEYS = { poly: 'amsynth.o_poly', mono: 'amsynth.o_mono', legato: 'amsynth.o_legato' };
    var PORT_KEYS = ['amsynth.o_sempre', 'amsynth.o_legato'];
    var GROUP_KEYS = {}, CONTROL_KEYS = {};
    GROUPS.forEach(function (g) {
        GROUP_KEYS[g[0]] = 'amsynth.g_' + g[0];
        g[1].forEach(function (n) { CONTROL_KEYS[n] = 'amsynth.c_' + n; });
    });

    function presetLabel(p) { return String(p.name || p.id); }

    // Percorso SVG (viewBox 24x12) del simbolo di una forma d'onda, per i tasti delle scelte.
    var WAVE_ICON = {
        sine: 'M1 6 C5 -2 8 -2 12 6 S19 14 23 6', pulse: 'M1 10 V2 H9 V10 H17 V2 H23', trisaw: 'M1 10 L12 2 V10 L23 2',
        noise: 'M1 6 L3 2 L5 10 L7 4 L9 9 L11 1 L13 8 L15 3 L17 10 L19 5 L21 9 L23 4', sh: 'M1 8 H5 V3 H9 V9 H13 V5 H17 V10 H23',
        square: 'M1 10 V2 H9 V10 H17 V2 H23', tri: 'M1 10 L7 2 L13 10 L19 2 L23 6', sawup: 'M1 10 L9 2 V10 L17 2 V10 L23 6',
        sawdown: 'M1 2 L9 10 V2 L17 10 V2 L23 6'
    };

    /* ══════════════════ DOM ══════════════════ */

    var uid = 0;
    var SVGNS = 'http:' + '//www.w3.org/2000/svg';

    // opts: {api, createKnob, createCoalescer, say, errorText} -> {destroy}
    function mountConsole(host, opts) {
        var d = root.document, api = opts.api, me = 'amsynth' + (++uid), dead = false;
        var values = Object.assign({}, DEFAULTS), defaults = Object.assign({}, DEFAULTS), presets = [], current = null;
        var dragging = {}, knobs = {}, switches = {}, segs = {}, presetBtns = {};
        var raf = 0, drawer = false;
        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        function svg(tag, attrs) {
            var n = d.createElementNS(SVGNS, tag);
            Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
            return n;
        }
        var box = el('div', 'ep am');
        host.appendChild(box);
        var rail = el('div', 'ep-rail');
        rail.appendChild(el('span', 'ep-logo', 'amsynth'));
        rail.appendChild(el('span', 'ep-model', 'Analogue Modelling Synth'));
        rail.appendChild(el('span', 'ep-lamp'));
        Array.prototype.forEach.call(rail.children, function (c) { c.setAttribute('aria-hidden', 'true'); });
        box.appendChild(rail);
        var face = el('div', 'ep-face');
        box.appendChild(face);

        /* --- in alto: preset (display + frecce) e oscilloscopio --- */
        var top = el('div', 'am-top');
        face.appendChild(top);
        var bar = el('div', 'am-bar');
        var prev = el('button', 'am-step'), next = el('button', 'am-step');
        prev.type = next.type = 'button';
        prev.appendChild(el('i', 'fas fa-chevron-left'));
        next.appendChild(el('i', 'fas fa-chevron-right'));
        prev.setAttribute('aria-label', tx('amsynth.precedente'));
        next.setAttribute('aria-label', tx('amsynth.successivo'));
        var lcd = el('button', 'am-lcd');
        lcd.type = 'button';
        lcd.setAttribute('aria-expanded', 'false');
        var lcdName = el('span', 'am-lcd-name'), lcdSub = el('span', 'am-lcd-sub');
        lcd.appendChild(lcdName);
        lcd.appendChild(lcdSub);
        bar.appendChild(prev);
        bar.appendChild(lcd);
        bar.appendChild(next);
        top.appendChild(bar);

        var scope = el('div', 'am-scope');
        scope.setAttribute('aria-hidden', 'true');
        var scopeSvg = svg('svg', { viewBox: '0 0 200 60', preserveAspectRatio: 'none', 'class': 'am-scope-svg' });
        scopeSvg.appendChild(svg('path', { d: 'M0 30H200M50 0V60M100 0V60M150 0V60M0 15H200M0 45H200', 'class': 'am-grid' }));
        var scopeGlow = svg('path', { 'class': 'am-trace am-trace-glow', d: '' }), scopeLine = svg('path', { 'class': 'am-trace', d: '' });
        scopeSvg.appendChild(scopeGlow);
        scopeSvg.appendChild(scopeLine);
        scope.appendChild(scopeSvg);
        scope.appendChild(el('span', 'am-sweep'));
        top.appendChild(scope);

        /* --- cassetto con tutti i preset --- */
        var presetRow = el('div', 'ep-presets am-drawer');
        presetRow.hidden = true;
        presetRow.setAttribute('role', 'group');
        presetRow.setAttribute('aria-label', tx('amsynth.suono'));
        face.appendChild(presetRow);
        function setDrawer(on) {
            drawer = on;
            presetRow.hidden = !on;
            lcd.setAttribute('aria-expanded', on ? 'true' : 'false');
        }
        lcd.addEventListener('click', function () { setDrawer(!drawer); });
        function step(dir) {
            if (!presets.length) return;
            var i = presets.findIndex(function (p) { return p.id === current; });
            var to = presets[((i < 0 ? (dir > 0 ? -1 : 0) : i) + dir + presets.length) % presets.length];
            choosePreset(to.id);
        }
        prev.addEventListener('click', function () { step(-1); });
        next.addEventListener('click', function () { step(1); });
        function choosePreset(id) {
            api.request('POST', '/api/amsynth', { preset: id, origin: me }).then(function (r) {
                if (!r.ok) fail(r); else take(r.body);
            });
        }
        function drawPresets() {
            presetRow.textContent = '';
            presetBtns = {};
            presets.forEach(function (p) {
                var b = el('button', 'ep-preset', presetLabel(p));
                b.type = 'button';
                b.addEventListener('click', function () { choosePreset(p.id); });
                presetBtns[p.id] = b;
                if (!p.user) { presetRow.appendChild(b); return; }
                var wrap = el('div', 'ep-pwrap');
                wrap.appendChild(b);
                var x = el('button', 'ep-pdel', '×');
                x.type = 'button';
                x.setAttribute('aria-label', tx('amsynth.cancella') + ': ' + p.name);
                x.title = tx('amsynth.cancella');
                x.addEventListener('click', function () {
                    if (root.confirm && !root.confirm(tx('amsynth.confirm_del') + ' ' + p.name + '?')) return;
                    api.request('DELETE', '/api/amsynth/presets/' + encodeURIComponent(p.id)).then(function (r) {
                        if (!r.ok) fail(r); else take(r.body);
                    });
                });
                wrap.appendChild(x);
                presetRow.appendChild(wrap);
            });
        }

        var saveRow = el('div', 'ep-save');
        var nameIn = el('input', 'ep-save-name');
        nameIn.type = 'text';
        nameIn.maxLength = 32;
        nameIn.placeholder = tx('amsynth.nome_preset');
        nameIn.setAttribute('aria-label', tx('amsynth.nome_preset'));
        var saveBtn = el('button', 'ep-save-btn', tx('amsynth.salva'));
        saveBtn.type = 'button';
        function save() {
            var name = nameIn.value.trim();
            if (!name) { nameIn.focus(); return; }
            api.request('POST', '/api/amsynth/presets', { name: name }).then(function (r) {
                if (!r.ok) { fail(r); return; }
                if (!dead) { nameIn.value = ''; take(r.body); }
            });
        }
        saveBtn.addEventListener('click', save);
        nameIn.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); save(); } });
        saveRow.appendChild(nameIn);
        saveRow.appendChild(saveBtn);
        face.appendChild(saveRow);

        /* --- coalescer: un POST ogni 40 ms al massimo per comando --- */
        var coal = opts.createCoalescer(function (name, value) {
            var changes = {};
            changes[name] = value;
            api.request('POST', '/api/amsynth', { changes: changes, origin: me }).then(function (r) {
                if (!r.ok) fail(r); else if (!dead && r.body) { current = r.body.preset; paintPreset(); }
            });
        }, 40);
        function fail(r) { if (!dead && opts.say) opts.say(opts.errorText(r), 'error'); }
        function setValue(name, v, final) {
            values[name] = v;
            current = null;
            paint();                       // pulsanti e selettori compresi: l'eco del server esclude questo pannello
            coal.push(name, v, null, !!final);
        }

        /* --- sezioni --- */
        var groupsEl = el('div', 'am-groups');
        face.appendChild(groupsEl);
        var envSvgs = {};
        function waveIcon(kind) {
            var s = svg('svg', { viewBox: '0 0 24 12', 'class': 'am-wico', 'aria-hidden': 'true' });
            s.appendChild(svg('path', { d: WAVE_ICON[kind] || WAVE_ICON.sine }));
            return s;
        }
        function choiceLabel(name, i) {
            var opt = CHOICES[name][i];
            if (name === 'keyboard_mode') return tx(OPT_KEYS[opt]);
            return opt;
        }
        function makeChoice(name) {
            var label = tx(CONTROL_KEYS[name]);
            var wrap = el('div', 'am-choice');
            wrap.appendChild(el('span', 'kb-lbl am-clbl', label));
            var row = el('div', 'am-seg');
            row.setAttribute('role', 'radiogroup');
            row.setAttribute('aria-label', label);
            var btns = CHOICES[name].map(function (opt, i) {
                var b = el('button', 'am-opt');
                b.type = 'button';
                b.setAttribute('role', 'radio');
                if (WAVE_ICON[opt] && (name.indexOf('waveform') > 0)) { b.appendChild(waveIcon(opt)); b.title = opt; b.setAttribute('aria-label', label + ' ' + opt); }
                else b.textContent = choiceLabel(name, i);
                b.addEventListener('click', function () { setValue(name, choiceValue(name, i), true); });
                row.appendChild(b);
                return b;
            });
            wrap.appendChild(row);
            segs[name] = btns;
            return wrap;
        }
        function makeSwitch(name) {
            var label = tx(CONTROL_KEYS[name]);
            var sw = el('button', 'ep-preset ep-switch am-sw', label);
            sw.type = 'button';
            sw.addEventListener('click', function () { setValue(name, values[name] >= 64 ? 0 : 127, true); });
            switches[name] = sw;
            return sw;
        }
        function makeKnob(name) {
            var label = tx(CONTROL_KEYS[name]);
            var k = opts.createKnob({ label: label, ariaLabel: label, min: 0, max: 127, def: defaults[name],
                bipolar: !!BIPOLAR[name], color: '#5b8cff', size: 'lg',
                format: function (v) { return knobText(name, v); },
                onChange: function (v, final) { setValue(name, v, final); },
                onDrag: function (on) { dragging[name] = on; } });
            knobs[name] = k;
            if (BIG[name]) k.el.classList.add('am-big');
            return k.el;
        }
        function makeEnvSvg(key) {
            var s = svg('svg', { viewBox: '0 0 100 36', preserveAspectRatio: 'none', 'class': 'am-env', 'aria-hidden': 'true' });
            var fill = svg('path', { 'class': 'am-env-fill', d: '' }), line = svg('path', { 'class': 'am-env-line', d: '' });
            s.appendChild(fill);
            s.appendChild(line);
            envSvgs[key] = { fill: fill, line: line };
            return s;
        }
        GROUPS.forEach(function (g) {
            var grp = el('div', 'og-group ep-group am-sec am-sec-' + g[0]);
            grp.appendChild(el('span', 'pp-kg-title', tx(GROUP_KEYS[g[0]])));
            if (g[0] === 'fenv' || g[0] === 'aenv') grp.appendChild(makeEnvSvg(g[0]));
            var row = el('div', 'og-row og-row-knobs am-row');
            grp.appendChild(row);
            g[1].forEach(function (name) {
                if (CHOICES[name]) row.appendChild(makeChoice(name));
                else if (SWITCHES[name]) row.appendChild(makeSwitch(name));
                else row.appendChild(makeKnob(name));
            });
            groupsEl.appendChild(grp);
        });
        box.appendChild(el('div', 'ep-felt'));
        box.lastChild.setAttribute('aria-hidden', 'true');

        /* --- disegno --- */
        function pathOf(pts, w, h, flipY) {
            return pts.map(function (p, i) {
                var y = flipY ? h - p[1] * h : h / 2 - p[1] * (h / 2 - 3);
                return (i ? 'L' : 'M') + (p[0] * w).toFixed(1) + ' ' + y.toFixed(1);
            }).join('');
        }
        function drawScope() {
            var p = pathOf(scopePoints(values, 120), 200, 60, false);
            scopeLine.setAttribute('d', p);
            scopeGlow.setAttribute('d', p);
        }
        function drawEnv(key, prefix) {
            var pts = envPoints(values[prefix + '_attack'], values[prefix + '_decay'], values[prefix + '_sustain'], values[prefix + '_release']);
            var line = pathOf(pts, 100, 34, true);
            envSvgs[key].line.setAttribute('d', line);
            envSvgs[key].fill.setAttribute('d', line + 'L100 34L0 34Z');
        }
        function draw() {
            raf = 0;
            if (dead) return;
            drawScope();
            drawEnv('fenv', 'filter');
            drawEnv('aenv', 'amp');
        }
        function schedule() {
            if (raf || dead) return;
            raf = root.requestAnimationFrame ? root.requestAnimationFrame(draw) : (draw(), 0);
        }
        function paintPreset() {
            Object.keys(presetBtns).forEach(function (id) { presetBtns[id].setAttribute('aria-pressed', id === current ? 'true' : 'false'); });
            var p = presets.find(function (x) { return x.id === current; });
            lcdName.textContent = p ? presetLabel(p) : tx('amsynth.modificato');
            lcdSub.textContent = p ? (p.user ? tx('amsynth.tuo') : tx('amsynth.fabbrica')) : tx('amsynth.da_salvare');
            lcd.classList.toggle('is-edited', !p);
        }
        function paint() {
            Object.keys(knobs).forEach(function (k) { if (!dragging[k]) knobs[k].set(values[k]); });
            Object.keys(switches).forEach(function (k) { switches[k].setAttribute('aria-pressed', values[k] >= 64 ? 'true' : 'false'); });
            Object.keys(segs).forEach(function (k) {
                var on = choiceIndex(k, values[k]);
                segs[k].forEach(function (b, i) { b.setAttribute('aria-checked', i === on ? 'true' : 'false'); b.classList.toggle('is-on', i === on); });
            });
            paintPreset();
            schedule();
        }
        function take(body) {
            if (!body) return;
            if (body.defaults) Object.keys(body.defaults).forEach(function (k) { if (k in defaults) defaults[k] = body.defaults[k]; });
            if (body.values) Object.keys(body.values).forEach(function (k) { if (k in values) values[k] = body.values[k]; });
            if ('preset' in body) current = body.preset;
            if (body.presets) { presets = body.presets; drawPresets(); }
            paint();
        }
        paint();

        // MIDI learn (cc_learn.js): quale controller della tastiera muove ogni comando
        var CL = root.MatSynth && root.MatSynth.ccLearn;
        var learn = CL ? CL.mount({ api: api, inst: 'amsynth', host: box, bar: rail, switches: SWITCHES,
            label: function (t) { return tx(CONTROL_KEYS[t]); }, say: opts.say, errorText: opts.errorText }) : null;
        if (learn) {
            Object.keys(knobs).forEach(function (k) { learn.bind(knobs[k].el, k); });
            Object.keys(switches).forEach(function (k) { learn.bind(switches[k], k); });
        }

        var unsub = api.on ? api.on('amsynth_changed', function (m) {
            if (!m || !m.values || m.origin === me) return;
            Object.keys(m.values).forEach(function (k) { if (k in values) values[k] = m.values[k]; });
            current = null;
            api.request('GET', '/api/amsynth').then(function (r) { if (r.ok && !dead) take(r.body); });
            paint();
        }) : function () {};
        var unsubPresets = api.on ? api.on('amsynth_presets', function (m) { if (!dead) take(m); }) : function () {};
        api.request('GET', '/api/amsynth').then(function (r) {
            if (!r.ok) { fail(r); return; }
            if (!dead) take(r.body);
        });

        return { destroy: function () {
            if (learn) learn.destroy();
            dead = true;
            if (raf && root.cancelAnimationFrame) root.cancelAnimationFrame(raf);
            unsub(); unsubPresets(); coal.flush(); box.remove();
        } };
    }

    return { knobText: knobText, presetLabel: presetLabel, mountConsole: mountConsole, GROUPS: GROUPS, DEFAULTS: DEFAULTS,
        CHOICES: CHOICES, SWITCHES: SWITCHES, choiceIndex: choiceIndex, choiceValue: choiceValue, envSeconds: envSeconds,
        scopePoints: scopePoints, envPoints: envPoints };
});
