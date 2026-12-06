/* MatSynth - units.js
 * Unita' musicali e tabella snap UNICA (contracts.md 1.2-1.3). Nessun altro file
 * deve ridefinire etichette o conversioni: le select snap si riempiono da qui (A12).
 * Modulo puro, senza dipendenze: gira anche sotto Node per i test (tests/js).
 * Perche' puro e senza DOM obbligatorio: costo zero sul Pi e testabile senza browser. */
(function (root, factory) {
    'use strict';
    var units = factory();
    if (typeof module === 'object' && module.exports) module.exports = units;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.units = units;
    }
})(typeof window !== 'undefined' ? window : this, function () {
    'use strict';


    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n).t;    // testi: cartella static/lang
    // Valori in beat (1 beat = 1 semiminima), etichette in valori di nota.
    // Congelata: nessuno deve poterla alterare a runtime.
    var SNAP_OPTIONS = Object.freeze([
        Object.freeze({ value: 0, label: tx('units.libero') }),
        Object.freeze({ value: 1, label: '1/4' }),
        Object.freeze({ value: 0.5, label: '1/8' }),
        Object.freeze({ value: 0.25, label: '1/16' }),
        Object.freeze({ value: 0.125, label: '1/32' }),
        Object.freeze({ value: 0.0625, label: '1/64' })
    ]);

    // Griglie di quantizzazione valide (app.py:daw_quantize): le stesse senza "Libero".
    var QUANT_OPTIONS = Object.freeze(SNAP_OPTIONS.filter(function (o) { return o.value > 0; }));

    function snapLabel(value) {
        var v = Number(value);
        for (var i = 0; i < SNAP_OPTIONS.length; i++) {
            if (SNAP_OPTIONS[i].value === v) return SNAP_OPTIONS[i].label;
        }
        return null;
    }

    // BPM non valido -> NaN (non 0): un calcolo errato non deve passare per "tempo zero".
    function validBpm(bpm) {
        var b = Number(bpm);
        return isFinite(b) && b > 0 ? b : NaN;
    }

    function beatsToSeconds(beats, bpm) {
        var b = validBpm(bpm);
        return Number(beats) * 60 / b;
    }

    function secondsToBeats(seconds, bpm) {
        var b = validBpm(bpm);
        return Number(seconds) * b / 60;
    }

    // Metro N/D (contracts.md 1.2), gemello di meter.py. Il motore conta in quarti: il metro decide
    // solo stanghette, pulsazioni e accenti. Durata battuta in quarti = N * 4 / D.
    var METER_DENS = Object.freeze([2, 4, 8, 16]);
    var ACCENT_BAR = 0, ACCENT_GROUP = 1, ACCENT_WEAK = 2;

    function validNum(num) {
        var n = Number(num);
        return n >= 1 && n <= 16 && Math.floor(n) === n ? n : 4;
    }
    function validDen(den) {
        var d = Number(den);
        return METER_DENS.indexOf(d) >= 0 ? d : 4;
    }
    function barBeats(num, den) { return validNum(num) * 4 / validDen(den); }
    function pulseBeats(den) { return 4 / validDen(den); }

    // In /2 e /4 ogni pulsazione e' un gruppo; in /8 e /16 multipli di 3 -> gruppi da 3,
    // fino a 3 -> un gruppo, altrimenti gruppi da 2 con un 3 in fondo se N e' dispari (7/8 = 2+2+3).
    function defaultGroups(num, den) {
        var n = validNum(num), d = validDen(den), out = [], i;
        if (d <= 4) { for (i = 0; i < n; i++) out.push(1); return out; }
        if (n <= 3) return [n];
        if (n % 3 === 0) { for (i = 0; i < n / 3; i++) out.push(3); return out; }
        for (i = 0; i < Math.floor((n - (n % 2 ? 3 : 0)) / 2); i++) out.push(2);
        if (n % 2) out.push(3);
        return out;
    }

    // Accento della pulsazione i (da 0): 0 = inizio battuta, 1 = inizio gruppo, 2 = altra.
    function pulseAccent(i, num, den, groups) {
        var n = validNum(num);
        var k = ((Math.floor(Number(i)) || 0) % n + n) % n;
        if (k === 0) return ACCENT_BAR;
        var g = groups && groups.length ? groups : defaultGroups(n, den), pos = 0;
        for (var j = 0; j < g.length && pos <= k; j++) {
            if (pos === k) return ACCENT_GROUP;
            pos += g[j];
        }
        return ACCENT_WEAK;
    }

    // Metro da uno stato DAW ({beats_per_measure, beat_unit, beat_groups}); valori mancanti -> 4/4.
    function meterOf(state) {
        var s = state || {};
        var num = validNum(s.beats_per_measure), den = validDen(s.beat_unit);
        var groups = s.beat_groups && s.beat_groups.length ? s.beat_groups.slice() : null;
        return { num: num, den: den, groups: groups, barBeats: num * 4 / den, pulseBeats: 4 / den,
                 text: num + '/' + den };
    }

    // Indice (da 0) della battuta che contiene `beats`; epsilon contro 3.4999999.
    function barIndex(beats, num, den) {
        return Math.floor((Number(beats) + 1e-9) / barBeats(num, den));
    }

    // battuta.pulsazione.sedicesimo (tutti da 1), contracts.md 1.2. In /4 la pulsazione e' il quarto
    // (identico a prima); in /8 l'ottavo (sedicesimo 1-2), in /2 la meta' (sedicesimo 1-8).
    // L'epsilon evita che 0.75 espresso come 0.7499999999 mostri il sedicesimo sbagliato.
    function beatsToBBT(beats, beatsPerMeasure, beatUnit) {
        var num = Number(beatsPerMeasure);
        if (!(num >= 1)) num = 4;
        var pulse = pulseBeats(beatUnit), bar = num * pulse;
        var b = Number(beats);
        if (!isFinite(b) || b < 0) b = 0;
        b += 1e-9;
        var barNo = Math.floor(b / bar) + 1;
        var inBar = b - (barNo - 1) * bar;
        var p = Math.floor(inBar / pulse);
        var sixteenth = Math.floor((inBar - p * pulse) * 4) + 1;
        return { bar: barNo, beat: p + 1, sixteenth: sixteenth, text: barNo + '.' + (p + 1) + '.' + sixteenth };
    }

    // "MM:SS.d" come il display legacy (#daw-timeline).
    function formatTime(seconds) {
        var s = Number(seconds);
        if (!isFinite(s) || s < 0) s = 0;
        var m = Math.floor(s / 60);
        var rest = s - m * 60;
        var whole = Math.floor(rest);
        var tenth = Math.floor((rest - whole) * 10);
        return (m < 10 ? '0' : '') + m + ':' + (whole < 10 ? '0' : '') + whole + '.' + tenth;
    }

    // Riempie una <select> con la tabella unica. I value restano stringhe identiche a
    // quelle storiche ("0", "1", "0.5", ...) cosi' il codice legacy che legge .value non cambia.
    function fillSnapSelect(select, selectedValue, options) {
        if (!select) return;
        var list = options || SNAP_OPTIONS;
        select.textContent = '';
        for (var i = 0; i < list.length; i++) {
            var opt = select.ownerDocument.createElement('option');
            opt.value = String(list[i].value);
            opt.textContent = list[i].label;
            if (list[i].value === Number(selectedValue)) opt.selected = true;
            select.appendChild(opt);
        }
    }

    return {
        SNAP_OPTIONS: SNAP_OPTIONS,
        QUANT_OPTIONS: QUANT_OPTIONS,
        snapLabel: snapLabel,
        beatsToSeconds: beatsToSeconds,
        secondsToBeats: secondsToBeats,
        beatsToBBT: beatsToBBT,
        METER_DENS: METER_DENS,
        barBeats: barBeats,
        pulseBeats: pulseBeats,
        defaultGroups: defaultGroups,
        pulseAccent: pulseAccent,
        meterOf: meterOf,
        barIndex: barIndex,
        formatTime: formatTime,
        fillSnapSelect: fillSnapSelect
    };
});
