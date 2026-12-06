/* MatSynth - tempo_map.js (traccia Tempo, docs/proposte/traccia-tempo.md)
 * Gemello di tempo_map.py: tempo a GRADINI [{beat, bpm}], il primo a beat 0. Battiti <-> secondi esatti (secondi cumulati
 * a ogni gradino, ricerca binaria). Senza traccia Tempo la map ha un solo punto (`daw.bpm`) e i conti sono quelli di prima
 * (`secondi * bpm / 60`). Modulo puro, senza DOM: gira anche sotto Node per i test (tests/js). */
(function (root, factory) {
    'use strict';
    var tm = factory();
    if (typeof module === 'object' && module.exports) module.exports = tm;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.tempoMap = tm;
    }
})(typeof window !== 'undefined' ? window : this, function () {
    'use strict';

    var BPM_MIN = 30, BPM_MAX = 300, MAX_POINTS = 1000, DEFAULT_BPM = 120;

    function num(v, d) { var n = Number(v); return isFinite(n) ? n : d; }
    function bpm2(v) { return Math.round(v * 100) / 100; }

    // Punti validi e ordinati: primo a 0, bpm 30..300 a due decimali, senza gradini che ripetono il precedente.
    function normalize(points, fallbackBpm) {
        var pts = (points || []).map(function (p) { return { beat: num(p.beat, NaN), bpm: num(p.bpm, NaN) }; })
            .filter(function (p) { return isFinite(p.beat) && p.beat >= 0 && isFinite(p.bpm); })
            .sort(function (a, b) { return a.beat - b.beat; });
        var out = [];
        pts.forEach(function (p) {
            var b = bpm2(Math.max(BPM_MIN, Math.min(BPM_MAX, p.bpm)));
            if (out.length && Math.abs(out[out.length - 1].beat - p.beat) < 1e-9) { out[out.length - 1].bpm = b; return; }
            out.push({ beat: p.beat, bpm: b });
        });
        if (!out.length || out[0].beat > 1e-9) out.unshift({ beat: 0, bpm: bpm2(num(fallbackBpm, out.length ? out[0].bpm : DEFAULT_BPM)) });
        out[0].beat = 0;
        var clean = [out[0]];
        for (var i = 1; i < out.length; i++) if (out[i].bpm !== clean[clean.length - 1].bpm) clean.push(out[i]);
        return clean;
    }

    function create(points, fallbackBpm) {
        var pts = normalize(points, fallbackBpm), n = pts.length;
        var beats = pts.map(function (p) { return p.beat; });
        var spb = pts.map(function (p) { return 60 / p.bpm; });
        var secs = [0];
        for (var i = 1; i < n; i++) secs.push(secs[i - 1] + (beats[i] - beats[i - 1]) * spb[i - 1]);

        function idx(arr, v) {                      // ultimo indice con arr[i] <= v (almeno 0)
            var lo = 0, hi = n - 1, r = 0;
            while (lo <= hi) { var mid = (lo + hi) >> 1; if (arr[mid] <= v + 1e-12) { r = mid; lo = mid + 1; } else hi = mid - 1; }
            return r;
        }
        function b2s(beat) {
            var b = num(beat, 0);
            if (n === 1) return b * spb[0];
            var i = idx(beats, b);
            return secs[i] + (b - beats[i]) * spb[i];
        }
        function s2b(seconds) {
            var s = num(seconds, 0);
            if (n === 1) return s / spb[0];
            var i = idx(secs, s);
            return beats[i] + (s - secs[i]) / spb[i];
        }
        return {
            points: pts,
            bpm: pts[0].bpm,
            isConstant: n === 1,
            b2s: b2s,
            s2b: s2b,
            bpmAt: function (beat) { return pts[idx(beats, num(beat, 0))].bpm; },
            bpmAtSeconds: function (s) { return pts[idx(secs, num(s, 0))].bpm; },
            // Gradini come punti della lane delle automazioni ({beat, value}).
            lanePoints: function () { return pts.map(function (p) { return { beat: p.beat, value: p.bpm }; }); }
        };
    }

    // La map del brano dallo stato DAW (`tempo` = gradini della traccia, o null; `bpm` = tempo a beat 0). In cache per
    // riferimento: lo stato cambia oggetto solo quando cambia davvero.
    var cache = { tempo: undefined, bpm: undefined, map: null };
    function of(daw) {
        var tempo = daw && Array.isArray(daw.tempo) ? daw.tempo : null;
        var bpm = daw && daw.bpm > 0 ? Number(daw.bpm) : DEFAULT_BPM;
        if (cache.map && cache.tempo === tempo && cache.bpm === bpm) return cache.map;
        cache = { tempo: tempo, bpm: bpm, map: create(tempo || [{ beat: 0, bpm: bpm }], bpm) };
        return cache.map;
    }

    // Modifica di un tratto della traccia Tempo: toglie i gradini in [from, to) e mette quelli nuovi (`req.points` in
    // {beat, value}). A differenza delle automazioni NON ripristina il tempo di prima a `to`: dopo una rampa il tempo
    // nuovo resta fino al gradino successivo. Il gradino a beat 0 c'e' sempre.
    function replaceRange(points, req) {
        var keep = (points || []).filter(function (p) { return p.beat < req.from - 1e-9 || p.beat >= req.to - 1e-9; });
        var first = (points || [])[0], add = (req.points || []).map(function (p) { return { beat: p.beat, value: p.value }; });
        if (req.move && !add.length) {                     // gradino spostato in avanti: riappare al battito nuovo
            var moved = (points || []).filter(function (p) { return Math.abs(p.beat - req.move.from) < 1e-9; })[0];
            if (moved) add.push({ beat: req.move.to, value: moved.value });
        }
        var out = keep.map(function (p) { return { beat: p.beat, value: p.value }; }).concat(add)
            .sort(function (a, b) { return a.beat - b.beat; });
        if (!out.length || out[0].beat > 1e-9) out.unshift({ beat: 0, value: first ? first.value : DEFAULT_BPM });
        var clean = [];
        out.forEach(function (p) {
            if (clean.length && Math.abs(clean[clean.length - 1].beat - p.beat) < 1e-9) clean[clean.length - 1] = p;
            else if (!clean.length || clean[clean.length - 1].value !== p.value) clean.push(p);
        });
        return clean;
    }
    function fromLane(points) { return normalize((points || []).map(function (p) { return { beat: p.beat, bpm: p.value }; })); }

    // Scala verticale della lane: attorno ai tempi usati (+-10), almeno 40 BPM, a decine.
    function laneRange(points) {
        var vs = (points || []).map(function (p) { return num(p.bpm !== undefined ? p.bpm : p.value, DEFAULT_BPM); });
        if (!vs.length) vs = [DEFAULT_BPM];
        var lo = Math.floor((Math.min.apply(null, vs) - 10) / 10) * 10, hi = Math.ceil((Math.max.apply(null, vs) + 10) / 10) * 10;
        if (hi - lo < 40) { var mid = (lo + hi) / 2; lo = Math.floor((mid - 20) / 10) * 10; hi = lo + 40; }
        lo = Math.max(BPM_MIN, lo); hi = Math.min(BPM_MAX, Math.max(hi, lo + 40));
        if (hi - lo < 40) lo = Math.max(BPM_MIN, hi - 40);
        return [lo, hi];
    }

    // Il cambio da `a` a `b` tocca l'audio? (una clip finisce dopo il primo battito cambiato; clip in battiti come in Studio)
    function firstDifference(a, b) {
        var beats = a.points.map(function (p) { return p.beat; }).concat(b.points.map(function (p) { return p.beat; }))
            .sort(function (x, y) { return x - y; });
        for (var i = 0; i < beats.length; i++) if (a.bpmAt(beats[i]) !== b.bpmAt(beats[i])) return beats[i];
        return null;
    }

    return {
        BPM_MIN: BPM_MIN, BPM_MAX: BPM_MAX, MAX_POINTS: MAX_POINTS, DEFAULT_BPM: DEFAULT_BPM,
        normalize: normalize, create: create, of: of, replaceRange: replaceRange, fromLane: fromLane, laneRange: laneRange,
        firstDifference: firstDifference
    };
});
