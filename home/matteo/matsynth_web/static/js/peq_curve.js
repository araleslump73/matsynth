/* MatSynth - peq_curve.js
 * Matematica dell'EQ parametrico stile XR18 (low cut + 4 bande), senza DOM: conversioni parametro <-> unita' vere,
 * coefficienti biquad e risposta in frequenza, percorso SVG della curva (asse delle frequenze logaritmico 20 Hz..20 kHz,
 * +-18 dB), maniglie e ricerca della maniglia sotto il dito. Le formule sono quelle di home/matteo/mateq/peq.h
 * (peq_design, peq_freq, peq_gain, peq_q) e di peq_link.py: se cambiano vanno cambiate insieme. Lo usano peq_editor.js
 * (l'editor), fx_card.js (tipo `peq`), fx_pedals.js (miniatura) e mixer.js. Provato in tests/js/peq_curve.test.js.
 *
 * Valori: 18 numeri 0..1 in quest'ordine: lc_on, lc_freq, poi per le bande 1..4 type, freq, gain, q.
 * Maniglie: 0 = low cut, 1..4 = bande. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.peqCurve = mod;
    }
})(typeof window !== 'undefined' ? window : this, function () {
    'use strict';

    var NP = 18, FS = 48000, MAX_DB = 15, VIEW_DB = 18, F_MIN = 20, F_MAX = 20000;
    var LCUT = 0, LSHELF = 1, BELL = 2, HSHELF = 3, HCUT = 4;
    var DEFAULT = [0.0, 0.4628, 0.25, 0.2311, 0.5, 0.3333, 0.5, 0.4659, 0.5, 0.4, 0.5, 0.699, 0.5, 0.4, 0.75, 0.8004, 0.5, 0.3333];
    var KEYS = ['lc_on', 'lc_freq'];
    var COLORS = ['#ff6b9d', '#ffb347', '#4cd99a', '#6fb6ff', '#b794ff'];     // una per maniglia: low cut, bande 1..4
    for (var b = 1; b <= 4; b++) ['type', 'freq', 'gain', 'q'].forEach(function (k) { KEYS.push('b' + b + '_' + k); });

    function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : v; }
    function c01(v) { v = Number(v); return v !== v ? 0 : clamp(v, 0, 1); }
    function r4(v) { return Math.round(v * 10000) / 10000; }

    /* ── Parametro <-> unita' vere ── */
    function freqOf(v) { return 20 * Math.pow(1000, v); }
    function vOfFreq(f) { return clamp(Math.log(f / 20) / Math.log(1000), 0, 1); }
    function lcFreqOf(v) { return 20 * Math.pow(20, v); }
    function vOfLcFreq(f) { return clamp(Math.log(f / 20) / Math.log(20), 0, 1); }
    function gainOf(v) { return (v - 0.5) * 2 * MAX_DB; }
    function vOfGain(db) { return clamp(0.5 + db / (2 * MAX_DB), 0, 1); }
    function qOf(v) { return 0.3 * Math.pow(10 / 0.3, v); }
    function vOfQ(q) { return clamp(Math.log(q / 0.3) / Math.log(10 / 0.3), 0, 1); }
    function typeOf(v) { return Math.floor(v * 4 + 0.5); }
    function vOfType(t) { return clamp(t, 0, 4) / 4; }

    /* ── Valori <-> parametri dell'istanza (chiavi di fx_types.py) ── */
    function defaults() { return DEFAULT.slice(); }
    function fromParams(p) {
        var out = DEFAULT.slice();
        if (p) KEYS.forEach(function (k, i) { var n = Number(p[k]); if (p[k] !== undefined && p[k] !== null && isFinite(n)) out[i] = c01(n); });
        return out;
    }
    function toParams(values) {
        var o = {};
        KEYS.forEach(function (k, i) { o[k] = r4(values[i]); });
        return o;
    }
    // Elenco (anche corto, o null) -> 18 valori; null = di fabbrica.
    function fromList(list) {
        var out = DEFAULT.slice();
        if (Array.isArray(list)) for (var i = 0; i < NP && i < list.length; i++) out[i] = c01(list[i]);
        return out;
    }

    // Il vecchio EQ a 3 bande (dB) come 18 valori: come peq_link.from_legacy (shelf 100 Hz, campana 1 kHz Q 0,7, shelf 8 kHz).
    function fromLegacy(low, mid, high) {
        var v = DEFAULT.slice();
        [[2, 0.25, 100, 0.7071, low], [6, 0.5, 1000, 0.7, mid], [14, 0.75, 8000, 0.7071, high]].forEach(function (s) {
            v[s[0]] = s[1];
            v[s[0] + 1] = vOfFreq(s[2]);
            v[s[0] + 2] = 0.5 + (Number(s[4]) || 0) / 30;
            v[s[0] + 3] = vOfQ(s[3]);
        });
        v[10] = 0.5; v[11] = DEFAULT[11]; v[12] = 0.5; v[13] = DEFAULT[13];
        return v.map(function (x) { return r4(clamp(x, 0, 1)); });
    }

    // Nessun effetto: low cut spento, nessun taglio e ogni banda a 0 dB (come peq_link.is_flat).
    function isFlat(values, eps) {
        eps = eps === undefined ? 0.001 : eps;
        if (!values) return true;
        if (values[0] >= 0.5) return false;
        for (var b = 0; b < 4; b++) {
            var t = typeOf(values[2 + 4 * b]);
            if (t === LCUT || t === HCUT || Math.abs(values[4 + 4 * b] - 0.5) > eps) return false;
        }
        return true;
    }

    /* ── Coefficienti (peq_design) ── */
    // -> [b0, b1, b2, a1, a2] normalizzati, o null se la sezione e' piatta (shelf/campana a 0 dB).
    function design(kind, fs, f, db, Q) {
        if ((kind === LSHELF || kind === BELL || kind === HSHELF) && Math.abs(db) < 0.05) return null;
        if (f > fs * 0.45) f = fs * 0.45;
        if (f < 10) f = 10;
        var A = Math.pow(10, db / 40), w0 = 2 * Math.PI * f / fs, cs = Math.cos(w0), sn = Math.sin(w0), al = sn / (2 * Q);
        var b0, b1, b2, a0, a1, a2, s;
        if (kind === LCUT) { b0 = (1 + cs) / 2; b1 = -(1 + cs); b2 = b0; a0 = 1 + al; a1 = -2 * cs; a2 = 1 - al; }
        else if (kind === HCUT) { b0 = (1 - cs) / 2; b1 = 1 - cs; b2 = b0; a0 = 1 + al; a1 = -2 * cs; a2 = 1 - al; }
        else if (kind === BELL) { b0 = 1 + al * A; b1 = -2 * cs; b2 = 1 - al * A; a0 = 1 + al / A; a1 = -2 * cs; a2 = 1 - al / A; }
        else if (kind === LSHELF) {
            s = 2 * Math.sqrt(A) * al;
            b0 = A * ((A + 1) - (A - 1) * cs + s); b1 = 2 * A * ((A - 1) - (A + 1) * cs); b2 = A * ((A + 1) - (A - 1) * cs - s);
            a0 = (A + 1) + (A - 1) * cs + s; a1 = -2 * ((A - 1) + (A + 1) * cs); a2 = (A + 1) + (A - 1) * cs - s;
        } else {
            s = 2 * Math.sqrt(A) * al;
            b0 = A * ((A + 1) + (A - 1) * cs + s); b1 = -2 * A * ((A - 1) + (A + 1) * cs); b2 = A * ((A + 1) + (A - 1) * cs - s);
            a0 = (A + 1) - (A - 1) * cs + s; a1 = 2 * ((A - 1) - (A + 1) * cs); a2 = (A + 1) - (A - 1) * cs - s;
        }
        return [b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0];
    }

    // Sezione `s` (0 = low cut, 1..4 = bande) dei 18 valori.
    function section(values, s, fs) {
        fs = fs || FS;
        if (s === 0) return values[0] >= 0.5 ? design(LCUT, fs, lcFreqOf(values[1]), 0, 0.7071) : null;
        var w = 2 + 4 * (s - 1);
        return design(typeOf(values[w]), fs, freqOf(values[w + 1]), gainOf(values[w + 2]), qOf(values[w + 3]));
    }
    function sections(values, fs) { var o = []; for (var s = 0; s < 5; s++) o.push(section(values, s, fs)); return o; }

    function magSq(c, w) {
        var cw = Math.cos(w), sw = Math.sin(w), c2 = Math.cos(2 * w), s2 = Math.sin(2 * w);
        var nr = c[0] + c[1] * cw + c[2] * c2, ni = -(c[1] * sw + c[2] * s2);
        var dr = 1 + c[3] * cw + c[4] * c2, di = -(c[3] * sw + c[4] * s2);
        return (nr * nr + ni * ni) / (dr * dr + di * di);
    }
    // Risposta in dB (somma delle sezioni) alle frequenze `freqs` (Hz). `secs` = sections() gia' calcolate (facoltativo).
    function response(values, freqs, secs) {
        secs = secs || sections(values);
        var act = secs.filter(function (c) { return c; }), out = new Array(freqs.length);
        for (var i = 0; i < freqs.length; i++) {
            var w = 2 * Math.PI * freqs[i] / FS, m = 1;
            for (var k = 0; k < act.length; k++) m *= magSq(act[k], w);
            out[i] = 10 * Math.log(m + 1e-18) / Math.LN10;
        }
        return out;
    }

    /* ── Geometria: asse log 20 Hz..20 kHz, +-18 dB, riquadro w x h ── */
    function xOf(f, w) { return Math.log(clamp(f, F_MIN, F_MAX) / F_MIN) / Math.log(F_MAX / F_MIN) * w; }
    function fOfX(x, w) { return F_MIN * Math.pow(F_MAX / F_MIN, clamp(x / w, 0, 1)); }
    function yOf(db, h) { return h / 2 - clamp(db, -VIEW_DB, VIEW_DB) / VIEW_DB * (h / 2); }
    function dbOfY(y, h) { return clamp((h / 2 - y) / (h / 2) * VIEW_DB, -VIEW_DB, VIEW_DB); }

    function freqGrid(n) {
        var fr = [];
        for (var i = 0; i < n; i++) fr.push(F_MIN * Math.pow(F_MAX / F_MIN, i / (n - 1)));
        return fr;
    }

    // Percorso della curva (stringa `d`), n punti. Con `area` chiude sulla linea dei 0 dB (per il riempimento).
    function curvePath(values, w, h, n, area) {
        n = n || 200;
        var fr = freqGrid(n), db = response(values, fr), d = '', y0 = h / 2;
        for (var i = 0; i < n; i++) d += (i ? 'L' : 'M') + (w * i / (n - 1)).toFixed(1) + ' ' + yOf(db[i], h).toFixed(1);
        if (area) d += 'L' + w.toFixed(1) + ' ' + y0.toFixed(1) + 'L0 ' + y0.toFixed(1) + 'Z';
        return d;
    }

    // Maniglie: [{band 0..4, x, y, on, type}]. y = quota della sezione sola alla sua frequenza (taglio: dove cade), campana/shelf = guadagno.
    function handles(values, w, h) {
        var out = [];
        for (var s = 0; s < 5; s++) {
            var f, db, t, on = true;
            if (s === 0) { f = lcFreqOf(values[1]); t = LCUT; on = values[0] >= 0.5; }
            else { var q = 2 + 4 * (s - 1); f = freqOf(values[q + 1]); t = typeOf(values[q]); }
            if (t === LCUT || t === HCUT) {
                var c = s === 0 ? design(LCUT, FS, f, 0, 0.7071) : section(values, s);
                db = c ? 10 * Math.log(magSq(c, 2 * Math.PI * f / FS) + 1e-18) / Math.LN10 : 0;
            } else db = gainOf(values[2 + 4 * (s - 1) + 2]);
            out.push({ band: s, x: xOf(f, w), y: yOf(db, h), on: on, type: t, freq: f, db: db });
        }
        return out;
    }

    // Maniglia piu' vicina a (x, y) entro `radius` (nelle stesse unita'); in parita' vince l'ultima disegnata. -1 se nessuna.
    function hitTest(hs, x, y, radius) {
        var best = -1, bd = radius * radius;
        for (var i = 0; i < hs.length; i++) {
            var dx = hs[i].x - x, dy = hs[i].y - y, d = dx * dx + dy * dy;
            if (d <= bd) { bd = d; best = hs[i].band; }
        }
        return best;
    }

    /* ── Testi ── */
    function n1(v) { return Math.round(v * 10) / 10; }
    function fmtFreq(hz) { return hz >= 1000 ? n1(hz / 1000) + ' kHz' : (hz < 100 ? n1(hz) : Math.round(hz)) + ' Hz'; }
    function fmtGain(db) { var g = n1(db); return (g > 0 ? '+' : '') + g + ' dB'; }
    function fmtQ(q) { return String(q < 10 ? Math.round(q * 100) / 100 : n1(q)); }

    return { NP: NP, FS: FS, KEYS: KEYS, DEFAULT: DEFAULT, COLORS: COLORS, VIEW_DB: VIEW_DB, TYPES: { LCUT: LCUT, LSHELF: LSHELF, BELL: BELL, HSHELF: HSHELF, HCUT: HCUT },
        freqOf: freqOf, vOfFreq: vOfFreq, lcFreqOf: lcFreqOf, vOfLcFreq: vOfLcFreq, gainOf: gainOf, vOfGain: vOfGain, qOf: qOf, vOfQ: vOfQ,
        typeOf: typeOf, vOfType: vOfType, defaults: defaults, fromParams: fromParams, toParams: toParams, fromList: fromList, fromLegacy: fromLegacy,
        isFlat: isFlat, design: design, section: section, sections: sections, response: response, freqGrid: freqGrid,
        xOf: xOf, fOfX: fOfX, yOf: yOf, dbOfY: dbOfY, curvePath: curvePath, handles: handles, hitTest: hitTest,
        fmtFreq: fmtFreq, fmtGain: fmtGain, fmtQ: fmtQ, clamp: clamp };
});
