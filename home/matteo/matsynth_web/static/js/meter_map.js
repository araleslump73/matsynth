/* MatSynth - meter_map.js (cambi di metro a meta' brano)
 * Gemello di meter_map.py. Il metro e' a SEGMENTI: la battuta 1 ha il metro del brano (beats_per_measure,
 * beat_unit, beat_groups dello stato), ogni cambio di `meter_changes` [{bar (da 2), beats_per_measure, beat_unit?,
 * beat_groups?}] vale dall'inizio della sua battuta. Il motore resta in quarti: qui si decide solo dove cadono le
 * stanghette (righello, griglia, battuta.pulsazione.sedicesimo). Senza cambi i conti sono quelli di units.js.
 * Modulo puro, senza DOM: gira anche sotto Node per i test (tests/js). */
(function (root, factory) {
    'use strict';
    var units = typeof module === 'object' && module.exports ? require('./units.js') : root.MatSynth.units;
    var mm = factory(units);
    if (typeof module === 'object' && module.exports) module.exports = mm;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.meterMap = mm;
    }
})(typeof window !== 'undefined' ? window : this, function (units) {
    'use strict';

    var EPS = 1e-9;

    function sameMeter(a, b) {
        return a.num === b.num && a.den === b.den && String(a.groups || '') === String(b.groups || '');
    }

    // Mappa dallo stato DAW (o da {beats_per_measure, beat_unit, beat_groups, meter_changes}).
    function of(state) {
        var s = state || {};
        var first = units.meterOf(s);
        var segs = [{ bar: 0, start: 0, meter: first }];
        var raw = (s.meter_changes || []).slice().sort(function (a, b) { return a.bar - b.bar; });
        raw.forEach(function (c) {
            var bar = Math.floor(Number(c.bar)) - 1;
            var last = segs[segs.length - 1];
            if (!(bar > last.bar)) return;
            var m = units.meterOf(c);
            if (sameMeter(m, last.meter)) return;
            segs.push({ bar: bar, start: last.start + (bar - last.bar) * last.meter.barBeats, meter: m });
        });
        return create(segs);
    }

    function create(segs) {
        var n = segs.length;

        function segAtBeat(beat) {          // ultimo segmento con start <= beat
            var lo = 0, hi = n - 1, r = 0, b = Number(beat) + EPS;
            while (lo <= hi) { var mid = (lo + hi) >> 1; if (segs[mid].start <= b) { r = mid; lo = mid + 1; } else hi = mid - 1; }
            return r;
        }
        function segAtBar(bar) {
            var r = 0;
            for (var i = 1; i < n && segs[i].bar <= bar; i++) r = i;
            return r;
        }
        function meterAt(beat) { return segs[segAtBeat(Math.max(0, Number(beat) || 0))].meter; }
        // {index (da 0), start, length, meter} della battuta che contiene `beat`.
        function barAt(beat) {
            var b = Math.max(0, Number(beat) || 0), i = segAtBeat(b), sg = segs[i], len = sg.meter.barBeats;
            var k = Math.floor((b - sg.start + EPS) / len);
            return { index: sg.bar + k, start: sg.start + k * len, length: len, meter: sg.meter };
        }
        function barToBeat(bar) {
            var b = Math.max(0, Math.floor(Number(bar) || 0)), sg = segs[segAtBar(b)];
            return sg.start + (b - sg.bar) * sg.meter.barBeats;
        }
        function barCeil(beat) {
            var r = barAt(beat);
            return Number(beat) - r.start < EPS ? r.start : r.start + r.length;
        }
        // battuta.pulsazione.sedicesimo (tutti da 1), come units.beatsToBBT ma con i cambi.
        function bbt(beat) {
            var b = Number(beat);
            if (!isFinite(b) || b < 0) b = 0;
            var r = barAt(b), m = r.meter, inBar = b - r.start + EPS;
            var p = Math.floor(inBar / m.pulseBeats);
            var six = Math.floor((inBar - p * m.pulseBeats) * 4) + 1;
            return { bar: r.index + 1, beat: p + 1, sixteenth: six, text: (r.index + 1) + '.' + (p + 1) + '.' + six };
        }
        // Tratti a metro costante che toccano [from, to): [{start, end, bar, meter}] (l'ultimo finisce a Infinity).
        function segments(from, to) {
            var out = [];
            for (var i = segAtBeat(Math.max(0, from)); i < n; i++) {
                if (segs[i].start >= to - EPS && out.length) break;
                out.push({ start: segs[i].start, end: i + 1 < n ? segs[i + 1].start : Infinity, bar: segs[i].bar, meter: segs[i].meter });
            }
            return out;
        }
        // Righello: tacca per battuta (etichetta = numero) e per pulsazione quando c'e' spazio; una battuta su
        // 2, 4, 8... quando sono strette (contate dall'inizio del brano). `change` = testo del metro sulle battute
        // dove cambia.
        function rulerTicks(fromBeat, toBeat, pxPerBeat) {
            var ticks = [];
            segments(fromBeat, toBeat + EPS).forEach(function (sg) {
                var m = sg.meter, pulse = m.pulseBeats, bar = m.barBeats, num = m.num;
                var showBeats = pulse * pxPerBeat >= 12, every = 1;
                while (every * bar * pxPerBeat < 36) every *= 2;
                var k = Math.max(0, Math.floor((Math.max(fromBeat, sg.start) - sg.start) / bar + EPS) * num);
                for (var b = sg.start + k * pulse; b <= toBeat && b < sg.end - EPS; k += 1, b = sg.start + k * pulse) {
                    var barNo = sg.bar + k / num;
                    if (k % num === 0) {
                        var change = k === 0 && sg.bar > 0;
                        if (barNo % every === 0 || change) ticks.push({ beat: b, major: true, label: String(barNo + 1), change: change ? m.text : '' });
                        else if (showBeats) ticks.push({ beat: b, major: false, label: '' });
                    } else if (showBeats) ticks.push({ beat: b, major: false, label: '' });
                }
            });
            return ticks;
        }
        // Cambi (bar da 1) per l'API, senza la battuta 1.
        function changes() {
            return segs.slice(1).map(function (sg) { return toChange(sg.bar + 1, sg.meter); });
        }
        return {
            isConstant: n === 1, first: segs[0].meter, segs: segs,
            meterAt: meterAt, barAt: barAt, barToBeat: barToBeat, barCeil: barCeil, bbt: bbt,
            segments: segments, rulerTicks: rulerTicks, changes: changes
        };
    }

    function toChange(bar, m) {
        var c = { bar: bar, beats_per_measure: m.num };
        if (m.den !== 4) c.beat_unit = m.den;
        if (m.groups && m.groups.length) c.beat_groups = m.groups.slice();
        return c;
    }

    // I cambi con quello alla battuta `bar` (da 2) messo, sostituito (meter = {num, den}) o tolto (meter null).
    function withChange(state, bar, meter) {
        var s = state || {}, b = Math.floor(Number(bar));
        var list = (s.meter_changes || []).filter(function (c) { return c.bar !== b; });
        if (meter) list.push(toChange(b, { num: meter.num, den: meter.den || 4, groups: meter.groups || null }));
        list.sort(function (x, y) { return x.bar - y.bar; });
        return of({ beats_per_measure: s.beats_per_measure, beat_unit: s.beat_unit, beat_groups: s.beat_groups,
                    meter_changes: list }).changes();
    }

    return { of: of, withChange: withChange, toChange: toChange };
});
