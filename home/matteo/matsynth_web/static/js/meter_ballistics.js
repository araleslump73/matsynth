/* MatSynth - meter_ballistics.js (balistica dei misuratori, lato pagina)
 * Il Pi manda i livelli 5 volte al secondo: disegnarli cosi' come arrivano da' una barra a gradini. Qui ogni canale
 * ha un livello mostrato che sale in fretta e scende piano, e un picco che resta fermo un po' e poi cala: tutto
 * calcolato a ogni fotogramma dalla pagina, senza chiedere niente in piu' al Pi.
 * Il ciclo dei fotogrammi gira SOLO finche' qualcosa si muove (barre ferme = zero lavoro).
 *
 *   var b = MatSynth.meterBallistics.create({ n: 2, draw: function (i, level, hold) {...} });   // level/hold 0..1
 *   b.push(i, frazione0a1);   // a ogni livello che arriva
 *   b.reset();                // tutto a zero subito
 *   b.destroy();
 * Opzioni: rise/fall = costanti di tempo in secondi (salita/discesa), holdMs = quanto resta fermo il picco,
 * holdFall = quanto cala il picco al secondo (frazione), raf/caf/now iniettabili per i test (tests/js). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.meterBallistics = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var EPS = 0.002;

    function create(opts) {
        opts = opts || {};
        var n = opts.n || 1;
        var rise = opts.rise === undefined ? 0.04 : opts.rise;
        var fall = opts.fall === undefined ? 0.2 : opts.fall;
        var holdMs = opts.holdMs === undefined ? 1500 : opts.holdMs;
        var holdFall = opts.holdFall === undefined ? 0.8 : opts.holdFall;
        var draw = opts.draw || function () {};
        var raf = opts.raf || (root && root.requestAnimationFrame ? function (f) { return root.requestAnimationFrame(f); } : null);
        var caf = opts.caf || (root && root.cancelAnimationFrame ? function (h) { root.cancelAnimationFrame(h); } : function () {});
        var now = opts.now || function () { return (root && root.performance && root.performance.now) ? root.performance.now() : Date.now(); };

        var ch = [], i;
        for (i = 0; i < n; i++) ch.push({ target: 0, level: 0, hold: 0, holdAt: 0, shown: -1, shownHold: -1 });
        var handle = 0, last = 0, dead = false;

        function paint(c, k) {
            if (Math.abs(c.level - c.shown) < 0.0005 && Math.abs(c.hold - c.shownHold) < 0.0005) return;
            c.shown = c.level; c.shownHold = c.hold;
            draw(k, c.level, c.hold);
        }

        function frame() {
            handle = 0;
            if (dead) return;
            var t = now(), dt = Math.min(0.25, Math.max(0.001, (t - last) / 1000)), moving = false;
            last = t;
            for (var k = 0; k < ch.length; k++) {
                var c = ch[k];
                var tau = c.target > c.level ? rise : fall;
                c.level = tau > 0 ? c.level + (c.target - c.level) * (1 - Math.exp(-dt / tau)) : c.target;
                if (Math.abs(c.target - c.level) < EPS) c.level = c.target;
                if (t - c.holdAt > holdMs && c.hold > c.level) c.hold = Math.max(c.level, c.hold - holdFall * dt);
                paint(c, k);
                if (c.level !== c.target || c.hold > c.level) moving = true;
            }
            if (moving && raf) handle = raf(frame);
        }

        function wake() {
            if (handle || dead) return;
            if (!raf) { ch.forEach(function (c, k) { c.level = c.target; if (c.hold < c.level) c.hold = c.level; paint(c, k); }); return; }   // senza fotogrammi: nessuna animazione
            last = now();
            handle = raf(frame);
        }

        return {
            push: function (k, frac) {
                var c = ch[k];
                if (!c) return;
                frac = frac > 1 ? 1 : frac < 0 || !(frac === frac) ? 0 : frac;
                c.target = frac;
                if (frac >= c.hold) { c.hold = frac; c.holdAt = now(); }
                wake();
            },
            reset: function () {
                if (handle) { caf(handle); handle = 0; }
                ch.forEach(function (c, k) { c.target = c.level = c.hold = 0; c.holdAt = 0; paint(c, k); });
            },
            destroy: function () { dead = true; if (handle) { caf(handle); handle = 0; } },
            _state: function () { return ch; }
        };
    }

    return { create: create };
});
