/* MatSynth - studio_loop.js: punti di loop a battute intere, senza trascinare (pensato per il dito).
 * Popover della freccia accanto al tasto Loop: inizio (battuta, -/+ o "Qui" = dove sta il cursore), lunghezza
 * (1/2/4/8/16 battute o -/+), "Dalla selezione" e interruttore. Ogni tocco aggiorna subito la fascia sul righello;
 * il server riceve i punti dopo una breve pausa (POST /api/daw/loop_points, tramite env.apply).
 * Le battute seguono i cambi di metro (meter_map.js). Le funzioni pure (fromLoop, beatsFor, LENGTHS) girano anche
 * sotto Node (tests/js). */
(function (root, factory) {
    'use strict';
    var node = typeof module === 'object' && module.exports;
    var mm = node ? require('./meter_map.js') : root.MatSynth.meterMap;
    var mod = factory(mm, root);
    if (node) module.exports = mod;
    else { root.MatSynth = root.MatSynth || {}; root.MatSynth.studioLoop = mod; }
})(typeof window !== 'undefined' ? window : this, function (meterMap, root) {
    'use strict';

    var LENGTHS = [1, 2, 4, 8, 16];
    var DEFAULT_LEN = 4;
    var MAX_BAR = 9999, MAX_LEN = 256;
    var EPS = 1e-6;
    var SEND_MS = 250;

    // Il loop dello stato in battute: {bar (da 1), len (battute), exact (inizio e fine cadono su battute), none}.
    // Senza loop: dalla battuta di `cursorBeat`, DEFAULT_LEN battute.
    function fromLoop(state, cursorBeat) {
        var s = state || {}, map = meterMap.of(s);
        var a = Number(s.loop_start), b = Number(s.loop_end);
        if (!(isFinite(a) && isFinite(b) && b > a + EPS)) {
            return { bar: map.barAt(Math.max(0, Number(cursorBeat) || 0)).index + 1, len: DEFAULT_LEN, exact: false, none: true };
        }
        var first = map.barAt(a), last = map.barAt(b - EPS);
        var len = Math.max(1, last.index - first.index + 1);
        var exact = Math.abs(first.start - a) < EPS && Math.abs(last.start + last.length - b) < EPS;
        return { bar: first.index + 1, len: len, exact: exact, none: false };
    }

    // {start, end} in beat per `len` battute dalla battuta `bar` (da 1).
    function beatsFor(state, bar, len) {
        var map = meterMap.of(state || {});
        var b = clamp(bar, 1, MAX_BAR), n = clamp(len, 1, MAX_LEN);
        return { start: round6(map.barToBeat(b - 1)), end: round6(map.barToBeat(b - 1 + n)) };
    }

    function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, Math.floor(Number(v) || lo))); }
    function round6(v) { return Math.round(v * 1e6) / 1e6; }

    // env: tx, daw(), cursorBeat(), preview({start, end}), apply({start, end}), toggle(), fromSel() -> true se c'e'
    // una selezione da cui fare il loop, loopFromSel()
    function mount(pop, env) {
        var doc = pop.ownerDocument, tx = env.tx;
        pop.innerHTML =
            '<div class="lp-head">' +
            '<span class="lp-icon" aria-hidden="true"><i class="fas fa-retweet"></i></span>' +
            '<div class="lp-title"><h3>' + tx('loop.titolo') + '</h3><span class="lp-sub" aria-live="polite"></span></div>' +
            '<button type="button" class="lp-switch" role="switch" aria-checked="false" data-lp="power" aria-label="' + tx('loop.acceso') + '"><span class="lp-knob"></span></button>' +
            '</div>' +
            '<div class="lp-bars" aria-hidden="true"></div>' +
            '<div class="lp-label">' + tx('loop.inizio') + '</div>' +
            '<div class="lp-row">' +
            '<div class="lp-step" role="group" aria-label="' + tx('loop.inizio') + '">' +
            '<button type="button" class="lp-stepb" data-lp="start-" aria-label="' + tx('loop.inizio_prima') + '"><i class="fas fa-minus" aria-hidden="true"></i></button>' +
            '<span class="lp-val lp-start"></span>' +
            '<button type="button" class="lp-stepb" data-lp="start+" aria-label="' + tx('loop.inizio_dopo') + '"><i class="fas fa-plus" aria-hidden="true"></i></button></div>' +
            '<button type="button" class="lp-here" data-lp="here" data-pop-focus><i class="fas fa-map-marker-alt" aria-hidden="true"></i><span>' + tx('loop.qui') + '</span></button>' +
            '</div>' +
            '<div class="lp-label">' + tx('loop.lunghezza') + '</div>' +
            '<div class="lp-chips" role="radiogroup" aria-label="' + tx('loop.lunghezza') + '"></div>' +
            '<div class="lp-row">' +
            '<div class="lp-step" role="group" aria-label="' + tx('loop.lunghezza') + '">' +
            '<button type="button" class="lp-stepb" data-lp="len-" aria-label="' + tx('loop.piu_corto') + '"><i class="fas fa-minus" aria-hidden="true"></i></button>' +
            '<span class="lp-val lp-len"></span>' +
            '<button type="button" class="lp-stepb" data-lp="len+" aria-label="' + tx('loop.piu_lungo') + '"><i class="fas fa-plus" aria-hidden="true"></i></button></div>' +
            '<button type="button" class="lp-sel" data-lp="sel"><i class="fas fa-object-group" aria-hidden="true"></i><span>' + tx('loop.dalla_selezione') + '</span></button>' +
            '</div>' +
            '<p class="lp-note">' + tx('loop.nota') + '</p>';
        var chips = pop.querySelector('.lp-chips');
        LENGTHS.forEach(function (n) {
            var b = doc.createElement('button');
            b.type = 'button'; b.className = 'lp-chip'; b.setAttribute('role', 'radio'); b.setAttribute('data-lp-len', String(n));
            b.innerHTML = '<b>' + n + '</b>';
            b.setAttribute('aria-label', tx(n === 1 ? 'loop.una_battuta' : 'loop.n_battute', { n: n }));
            chips.appendChild(b);
        });
        var sub = pop.querySelector('.lp-sub'), sw = pop.querySelector('.lp-switch'), bars = pop.querySelector('.lp-bars');
        var startEl = pop.querySelector('.lp-start'), lenEl = pop.querySelector('.lp-len');
        var startPrev = pop.querySelector('[data-lp="start-"]'), lenPrev = pop.querySelector('[data-lp="len-"]');
        var selBtn = pop.querySelector('[data-lp="sel"]');

        var bar = 1, len = DEFAULT_LEN, exact = true, none = false;
        var synced = '', timer = null, dirty = false;

        function loopKey() { var d = env.daw(); return d.loop_start + '|' + d.loop_end; }
        function sync() {
            var r = fromLoop(env.daw(), env.cursorBeat());
            bar = r.bar; len = r.len; exact = r.exact; none = r.none;
            synced = loopKey();
        }
        function render() {
            if (!dirty && loopKey() !== synced) sync();          // cambiato da fuori (righello, selezione, annulla)
            var on = !!env.daw().loop_enabled;
            sw.setAttribute('aria-checked', String(on));
            pop.classList.toggle('is-on', on);
            var last = bar + len - 1;
            sub.textContent = none ? tx('loop.nessuno') : !exact ? tx('loop.non_allineato')
                : len === 1 ? tx('loop.battuta_sola', { a: bar }) : tx('loop.battute', { a: bar, b: last, n: len });
            startEl.textContent = String(bar);
            lenEl.textContent = tx(len === 1 ? 'loop.una_battuta' : 'loop.n_battute', { n: len });
            startPrev.disabled = bar <= 1;
            lenPrev.disabled = len <= 1;
            Array.prototype.forEach.call(chips.children, function (c) {
                c.setAttribute('aria-checked', String(Number(c.getAttribute('data-lp-len')) === len && exact && !none));
            });
            selBtn.hidden = !env.fromSel();
            // Mini-righello: una casella per battuta della regione (max 16, poi "…").
            var shown = Math.min(len, 16), sig = bar + ':' + len;
            if (bars.getAttribute('data-sig') !== sig) {
                bars.setAttribute('data-sig', sig);
                var html = '';
                for (var i = 0; i < shown; i++) html += '<span class="lp-cell"><b>' + (i === 0 || i === shown - 1 || shown <= 8 ? bar + i : '') + '</b></span>';
                if (len > shown) html += '<span class="lp-more">…' + last + '</span>';
                bars.innerHTML = html;
                bars.classList.remove('is-pulse'); void bars.offsetWidth; bars.classList.add('is-pulse');
            }
        }
        // Un tocco: la fascia sul righello si sposta subito; al server dopo SEND_MS senza altri tocchi.
        function change(b, n) {
            bar = clamp(b, 1, MAX_BAR); len = clamp(n, 1, MAX_LEN); exact = true; none = false;
            dirty = true;
            env.preview(beatsFor(env.daw(), bar, len));
            clearTimeout(timer);
            timer = setTimeout(flush, SEND_MS);
            render();
        }
        function flush() {
            clearTimeout(timer); timer = null;
            if (!dirty) return;
            dirty = false;
            var lp = beatsFor(env.daw(), bar, len);
            synced = lp.start + '|' + lp.end;
            env.apply(lp);
        }

        pop.addEventListener('click', function (e) {
            var chip = e.target.closest('[data-lp-len]');
            if (chip) { change(bar, Number(chip.getAttribute('data-lp-len'))); return; }
            var act = e.target.closest('[data-lp]');
            if (!act || act.disabled) return;
            switch (act.getAttribute('data-lp')) {
                case 'start-': change(bar - 1, len); break;
                case 'start+': change(bar + 1, len); break;
                case 'len-': change(bar, len - 1); break;
                case 'len+': change(bar, len + 1); break;
                case 'here': change(meterMap.of(env.daw()).barAt(Math.max(0, Number(env.cursorBeat()) || 0)).index + 1, len); break;
                case 'sel': flush(); env.loopFromSel(); break;
                case 'power': flush(); env.toggle(); break;
            }
        });

        function open() { clearTimeout(timer); timer = null; dirty = false; sync(); render(); pop.classList.remove('is-in'); void pop.offsetWidth; pop.classList.add('is-in'); }

        return { open: open, render: function () { if (!pop.hidden) render(); }, flush: flush };
    }

    return { mount: mount, fromLoop: fromLoop, beatsFor: beatsFor, LENGTHS: LENGTHS };
});
