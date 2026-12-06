/* MatSynth - touch_gesture.js
 * Controlli dentro pannelli che scorrono: chi prende il dito, lo scroll o il controllo?
 * Stessa regola dei sistemi nativi (iOS UIScrollView.delaysContentTouches, Android touch slop + tap timeout):
 * al tocco NON si decide niente; il controllo prende il dito solo quando il gesto e' chiaramente suo.
 *   - movimento lungo l'asse del controllo (oltre SOGLIA_PX)   -> controllo
 *   - movimento lungo l'altro asse                              -> scroll del browser (pointercancel)
 *   - dito fermo per HOLD_MS                                    -> controllo (poi si muove libero, niente scroll)
 *   - tocco secco                                               -> controllo (il valore salta li')
 * Il mouse non e' toccato: nessuna ambiguita' col desktop.
 *
 * Due usi:
 *   installRanges(document)  ogni input range (anche creato dopo): input/change in sospeso fermati in cattura;
 *                            se il gesto diventa scroll il valore torna com'era, in silenzio.
 *   gate(el, {onGrab, axis}) controlli fatti a mano (pad XY, fader, manopole): el.pointerdown tattile -> gate.down(e);
 *                            onGrab({pointerId, clientX, clientY, target}) quando il dito e' del controllo
 *                            (target = l'elemento toccato all'appoggio: serve ai gestori delegati su un contenitore).
 *                            In CSS el deve lasciare scorrere l'altro asse (axis 'x' -> pan-y, axis 'y' -> pan-x). */
(function (root, factory) {
    'use strict';
    var api = factory();
    if (typeof module === 'object' && module.exports) module.exports = api;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.touchGesture = api;
        api.installRanges(document);
    }
})(typeof window !== 'undefined' ? window : this, function () {
    'use strict';

    var SOGLIA_PX = 8;      // movimento minimo per decidere la direzione
    var HOLD_MS = 150;      // dito fermo: e' il controllo (iOS usa 150 ms)

    function isRange(t) { return !!t && t.tagName === 'INPUT' && t.type === 'range'; }

    // Decisione pura (testabile): dopo (dx, dy) dal punto di appoggio il gesto e' 'x', 'y' o ancora null.
    function direction(dx, dy) {
        var ax = Math.abs(dx), ay = Math.abs(dy);
        if (ax < SOGLIA_PX && ay < SOGLIA_PX) return null;
        return ax > ay ? 'x' : 'y';
    }

    function point(e, target) { return { pointerId: e.pointerId, clientX: e.clientX, clientY: e.clientY, target: target }; }

    function installRanges(doc) {
        var pending = null;      // { input, value, pointerId, x, y } mentre la direzione non e' decisa
        var passing = false;     // sto rimandando io input/change: lasciali passare

        function fire(input, type) {
            passing = true;
            try { input.dispatchEvent(new Event(type, { bubbles: true })); } finally { passing = false; }
        }

        // Conferma: il gesto e' dello slider. Da qui gli eventi nativi passano da soli.
        function confirm(sendChange) {
            if (!pending) return;
            var p = pending;
            pending = null;
            if (p.input.value !== p.value) {
                fire(p.input, 'input');
                if (sendChange) fire(p.input, 'change');
            }
        }

        doc.addEventListener('pointerdown', function (e) {
            if (e.pointerType !== 'touch' || !e.isPrimary || !isRange(e.target)) return;
            pending = { input: e.target, value: e.target.value, pointerId: e.pointerId, x: e.clientX, y: e.clientY };
        }, true);

        doc.addEventListener('pointermove', function (e) {
            if (!pending || e.pointerId !== pending.pointerId) return;
            if (direction(e.clientX - pending.x, e.clientY - pending.y) === 'x') confirm(false);
        }, true);

        doc.addEventListener('pointerup', function (e) {
            if (pending && e.pointerId === pending.pointerId) confirm(true);     // tocco sulla barra: il valore salta li'
        }, true);

        // Il browser ha preso il gesto per scorrere: il valore toccato per sbaglio torna com'era, in silenzio.
        doc.addEventListener('pointercancel', function (e) {
            if (!pending || e.pointerId !== pending.pointerId) return;
            pending.input.value = pending.value;
            pending = null;
        }, true);

        ['input', 'change'].forEach(function (type) {
            doc.addEventListener(type, function (e) {
                if (pending && !passing && e.target === pending.input) e.stopImmediatePropagation();
            }, true);
        });
    }

    // Arbitro per un controllo fatto a mano. Ascoltatori in cattura su el: girano prima di quelli del controllo,
    // cosi' un tocco secco chiama onGrab prima che il controllo veda il suo pointerup.
    function gate(el, opts) {
        var axis = opts.axis || 'x';
        var holdMs = opts.holdMs == null ? HOLD_MS : opts.holdMs;
        var p = null;            // { pointerId, x, y, target, timer, grabbed }

        function clear() { if (p) clearTimeout(p.timer); p = null; }
        function grab(pt) {
            if (!p || p.grabbed) return;
            clearTimeout(p.timer);
            p.grabbed = true;
            opts.onGrab(pt);
        }
        function mine(e) { return p && e.pointerId === p.pointerId; }

        el.addEventListener('pointermove', function (e) {
            if (!mine(e) || p.grabbed) return;
            var d = direction(e.clientX - p.x, e.clientY - p.y);
            if (d === axis) grab(point(e, p.target));
            else if (d) clear();                         // l'altro asse: e' uno scroll, il browser lo prende
        }, true);
        el.addEventListener('pointerup', function (e) {
            if (!mine(e)) return;
            grab(point(e, p.target));                    // tocco secco: il valore va dove ha toccato
            clear();
        }, true);
        el.addEventListener('pointercancel', function (e) { if (mine(e)) clear(); }, true);
        // Preso il dito, il browser non deve piu' scorrere (anche dove touch-action non basta: WebKit, WebView).
        el.addEventListener('touchmove', function (e) {
            if (p && p.grabbed && e.cancelable) e.preventDefault();
        }, { passive: false });

        return {
            down: function (e) {
                clear();
                var pt = point(e, e.target);
                p = { pointerId: e.pointerId, x: e.clientX, y: e.clientY, target: e.target, grabbed: false, timer: null };
                p.timer = setTimeout(function () { grab(pt); }, holdMs);
            },
            active: function () { return !!(p && p.grabbed); }
        };
    }

    return { installRanges: installRanges, gate: gate, direction: direction, SOGLIA_PX: SOGLIA_PX, HOLD_MS: HOLD_MS };
});
