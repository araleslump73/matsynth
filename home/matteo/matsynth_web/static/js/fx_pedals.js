/* MatSynth - fx_pedals.js
 * Tabella dei tipi di effetto di matfx per la pagina: colore, icona, nome, manopole (con la stessa formula in unita'
 * vere del DSP in home/matteo/mateq/*.h) e le visualizzazioni dei pedali da chitarra (compressore, drive, cassa, chorus,
 * phaser, tremolo, delay) come stringhe SVG. Modulo puro: nessun DOM, nessuna rete; lo usano fx_card.js (la scheda),
 * live.js (le pastiglie) e routing_map.js (la patchbay). Provato in tests/js/fx_pedals.test.js.
 *
 * Le manopole viaggiano da 0 a 100 (sul server 0..1); `fmt(v)` mostra il valore vero. Le scelte (tipo di drive, modello
 * di cassa, voci, stadi, ping-pong) sono bottoni `choice`: [[valore 0..100, chiave del testo], ...]. Le animazioni sono
 * solo CSS (transform/opacity, durata dalla velocita' vera dell'LFO): niente lavoro per fotogramma in JavaScript.
 */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.fxPedals = mod;
    }
})(typeof window !== 'undefined' ? window : this, function () {
    'use strict';

    var COLORS = { eq: '#ffb347', rev: '#b794ff', comp: '#7fd6e8', drive: '#ff7a45', cab: '#d4a76a', chorus: '#4aa3ff',
        phaser: '#e56bff', trem: '#9be36b', delay: '#46e0a8' };
    var ICONS = { eq: 'fa-sliders-h', rev: 'fa-water', comp: 'fa-compress-alt', drive: 'fa-bolt', cab: 'fa-volume-up',
        chorus: 'fa-wave-square', phaser: 'fa-wind', trem: 'fa-heartbeat', delay: 'fa-hourglass-half' };
    var NAMES = { comp: 'fxp.name_comp', drive: 'fxp.name_drive', cab: 'fxp.name_cab',
        chorus: 'fxp.name_chorus', phaser: 'fxp.name_phaser', trem: 'fxp.name_trem', delay: 'fxp.name_delay' };
    var HELP = { comp: 'fxp.aiuto_comp', drive: 'fxp.aiuto_drive', cab: 'fxp.aiuto_cab', chorus: 'fxp.aiuto_chorus', phaser: 'fxp.aiuto_phaser',
        trem: 'fxp.aiuto_trem', delay: 'fxp.aiuto_delay' };
    var ORDER = ['eq', 'rev', 'comp', 'drive', 'cab', 'chorus', 'phaser', 'trem', 'delay'];
    var SEND = { rev: true, chorus: true, delay: true };            // tipi che possono stare in send (come fx_types.py)
    var PEDALS = ['comp', 'drive', 'cab', 'chorus', 'phaser', 'trem', 'delay'];

    function pow(a, b) { return Math.pow(a, b); }
    function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : v; }
    function n1(v) { return Math.round(v * 10) / 10; }
    function r2(v) { return Math.round(v * 100) / 100; }
    function sgn(v) { return (v > 0.05 ? '+' : '') + n1(v); }

    function fmtPct(v) { return Math.round(v) + '%'; }
    function fmtHz(hz) { return hz >= 1000 ? n1(hz / 1000) + ' kHz' : (hz < 10 ? r2(hz) : Math.round(hz)) + ' Hz'; }
    function fmtMs(ms) { return ms >= 1000 ? r2(ms / 1000) + ' s' : ms < 10 ? n1(ms) + ' ms' : Math.round(ms) + ' ms'; }

    // Le stesse formule di comp.h, drive.h, cab.h, chorus.h, phaser.h, trem.h, delay.h (v = 0..100 -> unita' vera).
    var F = {
        compThresh: function (v) { return -50 + 50 * v / 100; },
        compRatio: function (v) { var x = v / 100; return 1 + 19 * x * x; },
        compAttack: function (v) { return 1 * pow(80, v / 100); },                          // ms
        compRelease: function (v) { return 30 * pow(800 / 30, v / 100); },                  // ms
        compMakeup: function (v) { return 24 * v / 100; },
        driveTone: function (v) { return 1200 * pow(8000 / 1200, v / 100); },
        cabShelf: function (v) { return (v - 50) * 0.12; },                                 // dB
        chorusRate: function (v) { return 0.1 * pow(50, v / 100); },
        chorusDepth: function (v) { return 3.5 * v / 100; },                                // ms
        phaserRate: function (v) { return 0.05 * pow(100, v / 100); },
        phaserFb: function (v) { return 85 * v / 100; },
        tremRate: function (v) { return 0.5 * pow(24, v / 100); },
        delayTime: function (v) { var x = v / 100; return 20 + 1480 * x * x; },             // ms
        delayFb: function (v) { return 92 * v / 100; },
        delayTone: function (v) { return 1500 * pow(8, v / 100); }
    };

    function knob(key, label, color, fmt) { return { key: key, label: label, color: color, fmt: fmt }; }
    function choice(key, label, options) { return { key: key, label: label, choice: options }; }

    var PARAMS = {
        comp: [knob('thresh', 'fxp.comp_thresh', '#7fd6e8', function (v) { return Math.round(F.compThresh(v)) + ' dB'; }),
            knob('ratio', 'fxp.comp_ratio', '#b794ff', function (v) { var r = F.compRatio(v); return (r < 10 ? n1(r) : Math.round(r)) + ':1'; }),
            knob('attack', 'fxp.comp_attack', '#ffb347', function (v) { return fmtMs(F.compAttack(v)); }),
            knob('release', 'fxp.comp_release', '#4cd99a', function (v) { return fmtMs(F.compRelease(v)); }),
            knob('makeup', 'fxp.comp_makeup', '#ff6b9d', function (v) { return '+' + Math.round(F.compMakeup(v)) + ' dB'; })],
        drive: [choice('type', 'fxp.drive_type', [[0, 'fxp.drive_t0'], [50, 'fxp.drive_t1'], [100, 'fxp.drive_t2']]),
            knob('gain', 'fxp.drive_gain', '#ff7a45', fmtPct),
            knob('tone', 'fxp.drive_tone', '#ffd24a', function (v) { return fmtHz(F.driveTone(v)); }),
            knob('level', 'fxp.drive_level', '#4cd99a', fmtPct)],
        cab: [choice('model', 'fxp.cab_model', [[0, 'fxp.cab_m0'], [33.3, 'fxp.cab_m1'], [66.7, 'fxp.cab_m2'], [100, 'fxp.cab_m3']]),
            knob('low', 'fxp.cab_low', '#d4a76a', function (v) { return sgn(F.cabShelf(v)) + ' dB'; }),
            knob('presence', 'fxp.cab_presence', '#ffd24a', function (v) { return sgn(F.cabShelf(v)) + ' dB'; }),
            knob('mix', 'fxp.cab_mix', '#6fb6ff', fmtPct)],
        chorus: [choice('voices', 'fxp.chorus_voices', [[0, 'fxp.voci_1'], [100, 'fxp.voci_2']]),
            knob('rate', 'fxp.chorus_rate', '#4aa3ff', function (v) { return fmtHz(F.chorusRate(v)); }),
            knob('depth', 'fxp.chorus_depth', '#b794ff', function (v) { return '±' + n1(F.chorusDepth(v)) + ' ms'; }),
            knob('mix', 'fxp.chorus_mix', '#4cd99a', fmtPct)],
        phaser: [choice('stages', 'fxp.phaser_stages', [[0, 'fxp.stadi_4'], [100, 'fxp.stadi_6']]),
            knob('rate', 'fxp.phaser_rate', '#e56bff', function (v) { return fmtHz(F.phaserRate(v)); }),
            knob('depth', 'fxp.phaser_depth', '#ffb347', fmtPct),
            knob('feedback', 'fxp.phaser_feedback', '#ff6b9d', function (v) { return Math.round(F.phaserFb(v)) + '%'; }),
            knob('mix', 'fxp.phaser_mix', '#4cd99a', fmtPct)],
        trem: [knob('rate', 'fxp.trem_rate', '#9be36b', function (v) { return fmtHz(F.tremRate(v)); }),
            knob('depth', 'fxp.trem_depth', '#ffb347', fmtPct),
            knob('shape', 'fxp.trem_shape', '#b794ff', fmtPct),
            knob('stereo', 'fxp.trem_stereo', '#6fb6ff', fmtPct)],
        delay: [choice('pingpong', 'fxp.delay_pp', [[0, 'fxp.delay_pp0'], [100, 'fxp.delay_pp1']]),
            knob('time', 'fxp.delay_time', '#46e0a8', function (v) { return fmtMs(F.delayTime(v)); }),
            knob('feedback', 'fxp.delay_feedback', '#ff6b9d', function (v) { return Math.round(F.delayFb(v)) + '%'; }),
            knob('tone', 'fxp.delay_tone', '#ffb347', function (v) { return fmtHz(F.delayTone(v)); }),
            knob('mix', 'fxp.delay_mix', '#6fb6ff', fmtPct)]
    };

    // Nomi dei preset di fabbrica dei pedali (stessi id di fx_presets.FACTORY): "tipo:id" -> chiave del testo.
    var PRESET_KEYS = {
        'comp:strum': 'fxp.p_comp_strum', 'comp:sustain': 'fxp.p_comp_sustain', 'comp:gentle': 'fxp.p_comp_gentle', 'comp:limit': 'fxp.p_comp_limit',
        'drive:blues': 'fxp.p_drive_blues', 'drive:crunch': 'fxp.p_drive_crunch', 'drive:lead': 'fxp.p_drive_lead', 'drive:fuzz': 'fxp.p_drive_fuzz',
        'cab:open12': 'fxp.p_cab_open12', 'cab:cab212': 'fxp.p_cab_cab212', 'cab:cab412': 'fxp.p_cab_cab412', 'cab:bright': 'fxp.p_cab_bright',
        'chorus:light': 'fxp.p_chorus_light', 'chorus:classic': 'fxp.p_chorus_classic', 'chorus:lush': 'fxp.p_chorus_lush', 'chorus:eighties': 'fxp.p_chorus_eighties',
        'phaser:soft': 'fxp.p_phaser_soft', 'phaser:classic': 'fxp.p_phaser_classic', 'phaser:deep': 'fxp.p_phaser_deep',
        'trem:gentle': 'fxp.p_trem_gentle', 'trem:classic': 'fxp.p_trem_classic', 'trem:pan': 'fxp.p_trem_pan', 'trem:choppy': 'fxp.p_trem_choppy',
        'delay:slap': 'fxp.p_delay_slap', 'delay:echo': 'fxp.p_delay_echo', 'delay:tape': 'fxp.p_delay_tape', 'delay:ambient': 'fxp.p_delay_ambient'
    };

    function isPedal(type) { return PARAMS.hasOwnProperty(type); }
    function sendOk(type) { return SEND[type] === true; }
    function color(type) { return COLORS[type] || '#8892a6'; }
    function icon(type) { return ICONS[type] || 'fa-magic'; }
    // Nome di base dei pedali ("Drive", "Compressore"); eq e rev hanno i loro testi storici nei chiamanti. `t` = funzione dei testi.
    function baseName(type, t) { return NAMES[type] ? t(NAMES[type]) : String(type); }
    function helpKey(type) { return HELP[type] || 'fxp.aiuto_comp'; }
    function presetKey(type, id) { return PRESET_KEYS[type + ':' + id] || null; }
    function u(v, d) { v = Number(v); return isFinite(v) ? clamp(v, 0, 1) * 100 : d; }

    /* ═══════════ Visualizzazioni (SVG 200 x 56) ═══════════ */
    var W = 200, H = 56;

    function path(pts) { return 'M' + pts.map(function (p) { return r2(p[0]) + ' ' + r2(p[1]); }).join(' L'); }

    function tanh(x) { var a = Math.exp(x), b = Math.exp(-x); return (a - b) / (a + b); }

    // Forma della saturazione del drive (drive.h) per l'ingresso x gia' moltiplicato: stesse tre curve, scala -1..1.
    function driveShape(type, v) {
        if (type === 0) return v >= 0 ? tanh(v) : 0.8 * tanh(1.25 * v);
        if (type === 1) { var a = clamp(v, -1, 1); return 1.35 * (a - a * a * a / 3); }
        return tanh(3 * v + 0.6) - 0.537;
    }
    function driveType(t) { return t < 25 ? 0 : t < 75 ? 1 : 2; }

    function vizDrive(p) {
        var type = driveType(u(p.type, 0)), g = u(p.gain, 40) / 100;
        var pre = type === 0 ? 1 + 24 * g * g : type === 1 ? 3 + 60 * g * g : 4 + 80 * g * g;
        var pts = [], n = 56, x;
        for (var i = 0; i <= n; i++) {
            x = -0.5 + i / n;                                       // ingresso da -0,5 a 0,5
            pts.push([28 + (x + 0.5) * (W - 56), H / 2 - clamp(driveShape(type, x * pre), -1.1, 1.1) * (H / 2 - 5)]);
        }
        var d = path(pts);
        return '<line class="fxv-axis" x1="28" y1="' + H / 2 + '" x2="' + (W - 28) + '" y2="' + H / 2 + '"/>' +
            '<line class="fxv-axis" x1="' + W / 2 + '" y1="4" x2="' + W / 2 + '" y2="' + (H - 4) + '"/>' +
            '<path class="fxv-glow" d="' + d + '"/><path class="fxv-line" d="' + d + '"/>';
    }

    function vizComp(p) {
        var thr = -50 + 50 * u(p.thresh, 50) / 100, ratio = F.compRatio(u(p.ratio, 45)), mk = F.compMakeup(u(p.makeup, 15));
        var pts = [], ref = [], n = 40, x0 = 30, x1 = W - 30, y0 = H - 6, y1 = 6;
        function py(db) { return y0 - clamp((db + 60) / 60, 0, 1) * (y0 - y1); }
        for (var i = 0; i <= n; i++) {
            var inDb = -60 + 60 * i / n, over = inDb - thr, red;
            red = over < -3 ? 0 : over > 3 ? over * (1 - 1 / ratio) : (1 - 1 / ratio) * (over + 3) * (over + 3) / 12;
            var px = x0 + (x1 - x0) * i / n;
            pts.push([px, py(inDb - red + mk)]);
            ref.push([px, py(inDb)]);
        }
        var tx = x0 + (x1 - x0) * (thr + 60) / 60;
        return '<path class="fxv-axis" d="' + path(ref) + '"/><line class="fxv-thr" x1="' + r2(tx) + '" y1="4" x2="' + r2(tx) + '" y2="' + (H - 4) + '"/>' +
            '<path class="fxv-glow" d="' + path(pts) + '"/><path class="fxv-line" d="' + path(pts) + '"/>' +
            '<rect class="fxv-grbar" x="' + (W - 22) + '" y="6" width="8" height="' + (H - 12) + '" rx="3"/><rect class="fxv-gr" x="' + (W - 22) + '" y="6" width="8" height="0" rx="3"/>';
    }

    // Risposta in frequenza della cassa (stessa tabella di cab.h e stesse formule RBJ).
    var CAB_MODEL = [
        [[1, 85, 0.75, 0], [2, 180, 0.9, 2.5], [2, 2400, 1.1, 4.5], [0, 5200, 0.6, 0], [0, 5800, 0.9, 0]],
        [[1, 85, 0.85, 0], [2, 150, 0.9, 3], [2, 700, 1.0, -2.5], [2, 2800, 1.2, 5], [0, 4800, 0.6, 0], [0, 5400, 1.0, 0]],
        [[1, 90, 0.9, 0], [2, 110, 0.9, 3.5], [2, 600, 1.0, -3.5], [2, 3000, 1.3, 4.5], [0, 4300, 0.6, 0], [0, 4900, 0.9, 0]],
        [[1, 100, 0.75, 0], [2, 1200, 1.0, -1.5], [2, 3500, 1.4, 6], [0, 6500, 0.6, 0], [0, 7500, 0.9, 0]]
    ];
    function bqCoef(kind, fs, f, Q, db) {
        var w = 2 * Math.PI * f / fs, cw = Math.cos(w), sw = Math.sin(w), A = pow(10, db / 40), al = sw / (2 * Q), b0, b1, b2, a0, a1, a2, s;
        if (kind === 0) { b0 = (1 - cw) / 2; b1 = 1 - cw; b2 = b0; a0 = 1 + al; a1 = -2 * cw; a2 = 1 - al; }
        else if (kind === 1) { b0 = (1 + cw) / 2; b1 = -(1 + cw); b2 = b0; a0 = 1 + al; a1 = -2 * cw; a2 = 1 - al; }
        else if (kind === 2) { b0 = 1 + al * A; b1 = -2 * cw; b2 = 1 - al * A; a0 = 1 + al / A; a1 = -2 * cw; a2 = 1 - al / A; }
        else if (kind === 3) {
            s = 2 * Math.sqrt(A) * al;
            b0 = A * ((A + 1) - (A - 1) * cw + s); b1 = 2 * A * ((A - 1) - (A + 1) * cw); b2 = A * ((A + 1) - (A - 1) * cw - s);
            a0 = (A + 1) + (A - 1) * cw + s; a1 = -2 * ((A - 1) + (A + 1) * cw); a2 = (A + 1) + (A - 1) * cw - s;
        } else {
            s = 2 * Math.sqrt(A) * al;
            b0 = A * ((A + 1) + (A - 1) * cw + s); b1 = -2 * A * ((A - 1) + (A + 1) * cw); b2 = A * ((A + 1) + (A - 1) * cw - s);
            a0 = (A + 1) - (A - 1) * cw + s; a1 = 2 * ((A - 1) - (A + 1) * cw); a2 = (A + 1) - (A - 1) * cw - s;
        }
        return [b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0];
    }
    function bqMag(c, w) {                                           // |H| a pulsazione w
        var cw = Math.cos(w), sw = Math.sin(w), c2 = Math.cos(2 * w), s2 = Math.sin(2 * w);
        var nr = c[0] + c[1] * cw + c[2] * c2, ni = -(c[1] * sw + c[2] * s2);
        var dr = 1 + c[3] * cw + c[4] * c2, di = -(c[3] * sw + c[4] * s2);
        return Math.sqrt((nr * nr + ni * ni) / (dr * dr + di * di));
    }
    // Risposta della cassa in dB a `freqs` (Hz), a 48 kHz. `p` = parametri 0..1.
    function cabResponse(p, freqs) {
        var m = Math.round(clamp(Number(p.model) || 0, 0, 1) * 3), low = Number(p.low), pres = Number(p.presence), fs = 48000;
        low = isFinite(low) ? low : 0.5; pres = isFinite(pres) ? pres : 0.5;
        var st = CAB_MODEL[m].map(function (s) { return bqCoef(s[0], fs, s[1], s[2], s[3]); });
        if (Math.abs(low - 0.5) > 0.01) st.push(bqCoef(3, fs, 150, 0.7, (low - 0.5) * 12));
        if (Math.abs(pres - 0.5) > 0.01) st.push(bqCoef(4, fs, 3500, 0.7, (pres - 0.5) * 12));
        return freqs.map(function (f) {
            var w = 2 * Math.PI * f / fs, mag = 1;
            st.forEach(function (c) { mag *= bqMag(c, w); });
            return 20 * Math.log(mag + 1e-9) / Math.LN10;
        });
    }
    function vizCab(p) {
        var n = 56, fr = [], i;
        for (i = 0; i <= n; i++) fr.push(40 * pow(16000 / 40, i / n));
        var db = cabResponse(p, fr), pts = db.map(function (d, k) { return [10 + (W - 20) * k / n, 8 + (H - 16) * (1 - clamp((d + 30) / 42, 0, 1))]; });
        var line = path(pts), mix = u(p.mix, 100) / 100;
        return '<line class="fxv-axis" x1="10" y1="' + r2(8 + (H - 16) * (1 - 30 / 42)) + '" x2="' + (W - 10) + '" y2="' + r2(8 + (H - 16) * (1 - 30 / 42)) + '"/>' +
            '<path class="fxv-fill" d="' + line + ' L' + (W - 10) + ' ' + (H - 8) + ' L10 ' + (H - 8) + ' Z" style="opacity:' + r2(0.25 + 0.55 * mix) + '"/>' +
            '<path class="fxv-glow" d="' + line + '"/><path class="fxv-line" d="' + line + '"/>';
    }

    function wavePath(period, amp, phase, x0, x1) {
        var pts = [], steps = 10;
        for (var x = x0; x <= x1 + 0.01; x += period / steps) pts.push([x, H / 2 - amp * Math.sin(2 * Math.PI * (x / period + phase))]);
        return path(pts);
    }
    function lfoSecs(hz) { return r2(clamp(1 / Math.max(hz, 0.05), 0.5, 8)); }

    function vizChorus(p) {
        var hz = F.chorusRate(u(p.rate, 25)), depth = u(p.depth, 50) / 100, two = u(p.voices, 0) >= 50;
        var amp = 6 + 14 * depth, period = 50, dur = lfoSecs(hz);
        var a = wavePath(period, amp, 0, -period, W + period), b = wavePath(period, amp, 0.25, -period, W + period);
        return '<g class="fxv-slide" style="--dur:' + dur + 's;--dx:-' + period + 'px"><path class="fxv-glow" d="' + a + '"/><path class="fxv-line" d="' + a + '"/></g>' +
            '<g class="fxv-slide fxv-b" style="--dur:' + dur + 's;--dx:-' + period + 'px;opacity:' + (two ? 0.85 : 0.35) + '"><path class="fxv-line fxv-line2" d="' + b + '"/></g>';
    }

    function vizPhaser(p) {
        var hz = F.phaserRate(u(p.rate, 30)), depth = u(p.depth, 70) / 100, notches = u(p.stages, 0) >= 50 ? 3 : 2, fb = F.phaserFb(u(p.feedback, 40)) / 85;
        var pts = [], n = 80, i, k;
        for (i = 0; i <= n; i++) {
            var x = 10 + (W - 20) * i / n, v = 0.78 - 0.12 * (i / n);
            for (k = 0; k < notches; k++) {
                var c = (0.2 + 0.2 * k) * (W - 20) + 10 + k * 10, w = 7 + 8 * (1 - fb);
                v -= (0.35 + 0.4 * fb) * Math.exp(-((x - c) * (x - c)) / (2 * w * w));
            }
            pts.push([x, 6 + (H - 12) * (1 - clamp(v, 0.05, 0.95))]);
        }
        var d = path(pts), dur = r2(clamp(1 / (2 * Math.max(hz, 0.05)), 0.4, 6));
        return '<g class="fxv-sweep" style="--dur:' + dur + 's;--dx:' + Math.round(10 + 62 * depth) + 'px"><path class="fxv-glow" d="' + d + '"/><path class="fxv-line" d="' + d + '"/></g>';
    }

    function vizTrem(p) {
        var hz = F.tremRate(u(p.rate, 40)), depth = u(p.depth, 60) / 100, shape = u(p.shape, 0) / 100, period = 9, amp = 20;
        var carrier = wavePath(period, amp, 0, 0, W);
        var dur = r2(clamp(1 / (2 * Math.max(hz, 0.05)), 0.12, 4));
        return '<g class="fxv-trem' + (shape > 0.6 ? ' is-hard' : '') + '" style="--dur:' + dur + 's;--lo:' + r2(1 - depth) + '"><path class="fxv-glow" d="' + carrier + '"/><path class="fxv-line fxv-dense" d="' + carrier + '"/></g>' +
            '<path class="fxv-env" d="M0 ' + H / 2 + ' L' + W + ' ' + H / 2 + '"/>';
    }

    function vizDelay(p) {
        var ms = F.delayTime(u(p.time, 30)), fb = F.delayFb(u(p.feedback, 35)) / 100, mix = u(p.mix, 30) / 100, pp = u(p.pingpong, 0) >= 50;
        var bars = '<line class="fxv-axis" x1="8" y1="' + H / 2 + '" x2="' + (W - 8) + '" y2="' + H / 2 + '"/>', amp = 1, span = 1500, cycle = 2.4;
        for (var t = 0; t < 9; t++) {
            var x = 14 + (W - 28) * Math.min(1, t * ms / span), h = (t === 0 ? 1 : mix * 1.6 * amp) * (H / 2 - 6), up = !pp || t % 2 === 0;
            if (t * ms > span || (t > 0 && h < 2)) break;
            h = clamp(h, 2, H / 2 - 6);
            bars += '<rect class="fxv-echo' + (t === 0 ? ' is-dry' : '') + '" x="' + r2(x - 2) + '" y="' + r2(up ? H / 2 - h : H / 2) + '" width="4" height="' + r2(h) +
                '" rx="2" style="animation-delay:' + r2(t * ms / span * cycle * 0.8) + 's;--cyc:' + cycle + 's"/>';
            if (t > 0) amp *= fb;
        }
        return bars;
    }

    var VIZ = { comp: vizComp, drive: vizDrive, cab: vizCab, chorus: vizChorus, phaser: vizPhaser, trem: vizTrem, delay: vizDelay };

    // SVG (stringa) della visualizzazione di un pedale, `params` = parametri 0..1 dell'istanza.
    function viz(type, params) {
        var f = VIZ[type];
        return f ? '<svg class="fxv" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="xMidYMid meet" aria-hidden="true" focusable="false">' + f(params || {}) + '</svg>' : '';
    }

    return { COLORS: COLORS, ICONS: ICONS, ORDER: ORDER, PEDALS: PEDALS, PARAMS: PARAMS, F: F, isPedal: isPedal, sendOk: sendOk, color: color, icon: icon,
        baseName: baseName, helpKey: helpKey, presetKey: presetKey, viz: viz, cabResponse: cabResponse, driveShape: driveShape, driveType: driveType,
        fmtHz: fmtHz, fmtMs: fmtMs, vizW: W, vizH: H };
});
