/* MatSynth - touch_gesture.js
 * Controlli dentro pannelli che scorrono: chi prende il dito, lo scroll o il controllo?
 * Stessa regola dei sistemi nativi (iOS UIScrollView.delaysContentTouches, Android touch slop + tap timeout):
 * al tocco NON si decide niente; il controllo prende il dito solo quando il gesto e' chiaramente suo.
 *   - movimento lungo l'asse del controllo (oltre SOGLIA_PX)   -> controllo
 *   - movimento lungo l'altro asse                              -> scroll del browser (pointercancel)
 *   - dito fermo per HOLD_MS                                    -> controllo (poi si muove libero, niente scroll)
 *   - tocco secco                                               -> controllo (il valore salta li')
 * Se lungo l'altro asse non c'e' niente da scorrere non c'e' niente da decidere: il controllo prende il dito al tocco.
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

    // Pizzico: di quanto sono cambiati i due zoom rispetto all'appoggio. Decide la posizione INIZIALE delle dita:
    // affiancate (entro 30 gradi dall'orizzontale) = solo x, una sopra l'altra = solo y, in diagonale = tutti e due.
    // Il rapporto e' sulla distanza tra le dita: stabile anche quando un lato e' quasi nullo.
    function pinch(a0, b0, a, b) {
        var dx = Math.abs(a0.x - b0.x), dy = Math.abs(a0.y - b0.y);
        var k = Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)) / Math.max(1, Math.hypot(a0.x - b0.x, a0.y - b0.y));
        var t = Math.tan(Math.PI / 6);
        return { x: dy > dx && dx < dy * t ? 1 : k, y: dx >= dy && dy < dx * t ? 1 : k };
    }

    // Livello di zoom (tabella crescente) piu' vicino in proporzione a `want`.
    function nearest(levels, want) {
        return levels.reduce(function (best, z) { return Math.abs(Math.log(z / want)) < Math.abs(Math.log(best / want)) ? z : best; });
    }

    /* Inerzia dopo uno scorrimento fatto da noi (dove il browser non scorre da se': touch-action none). */
    var CAMPIONI_MS = 100;  // si guarda solo l'ultimo tratto del movimento

    function sample(samples, t, x, y) {
        samples.push({ t: t, x: x, y: y });
        while (samples.length > 2 && t - samples[0].t > CAMPIONI_MS) samples.shift();
    }

    // Velocita' del dito al rilascio (px/ms); null se era quasi fermo o si e' fermato prima di alzarsi.
    function velocity(samples, now) {
        if (samples.length < 2) return null;
        var a = samples[0], b = samples[samples.length - 1], dt = Math.max(1, b.t - a.t);
        if (dt > 150 || now - b.t > 80) return null;
        var vx = (b.x - a.x) / dt, vy = (b.y - a.y) / dt;
        return Math.abs(vx) < 0.2 && Math.abs(vy) < 0.2 ? null : { x: vx, y: vy };
    }

    // Continua a scorrere `node` rallentando. Ritorna null se non parte, altrimenti { done, stop() }.
    function fling(node, samples, now) {
        var v = velocity(samples, now);
        if (!v) return null;
        var vx = v.x, vy = v.y, last = null;
        var it = { done: false, stop: function () { it.done = true; } };
        requestAnimationFrame(function step(ts) {
            if (it.done) return;
            var ms = last === null ? 16 : Math.min(40, ts - last);
            last = ts;
            node.scrollLeft -= vx * ms;
            node.scrollTop -= vy * ms;
            var k = Math.pow(0.94, ms / 16);
            vx *= k; vy *= k;
            if (Math.abs(vx) < 0.02 && Math.abs(vy) < 0.02) { it.done = true; return; }
            requestAnimationFrame(step);
        });
        return it;
    }

    function point(e, target) { return { pointerId: e.pointerId, clientX: e.clientX, clientY: e.clientY, target: target }; }

    // Da `node` in su, c'e' qualcosa che il dito puo' scorrere lungo `axis` ('x' o 'y')? Se no il controllo non ha niente
    // da cui proteggersi e prende il dito subito. Senza DOM (test) si risponde si': si arbitra come sempre.
    function scrollsAlong(node, axis) {
        var doc = node && node.ownerDocument, win = doc && doc.defaultView;
        if (!win || !win.getComputedStyle) return true;
        for (var n = node; n && n.nodeType === 1; n = n.parentElement) {
            if (n === doc.body) continue;                  // il suo overflow passa alla pagina: lo conta documentElement
            var over = axis === 'x' ? n.scrollWidth - n.clientWidth : n.scrollHeight - n.clientHeight;
            if (over < 1) continue;
            var ov = win.getComputedStyle(n)[axis === 'x' ? 'overflowX' : 'overflowY'];
            if (ov === 'auto' || ov === 'scroll' || ov === 'overlay') return true;
            if (n === doc.documentElement && ov !== 'hidden' && ov !== 'clip') return true;
        }
        return false;
    }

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
        // Presa dopo l'appoggio: il dito e' gia' catturato (implicitamente) dall'elemento toccato, spesso un figlio del
        // controllo (il valore al centro della manopola, la barra del fader). onGrab sposta la cattura sul controllo e
        // il figlio riceve lostpointercapture, che risale: non e' la fine del gesto, i gestori non devono vederlo
        // (lo prenderebbero per un rilascio e il controllo resterebbe fermo finche' non si tiene premuto).
        el.addEventListener('lostpointercapture', function (e) {
            if (!mine(e) || !p.grabbed) return;
            for (var n = e.target; n && n !== el;) {
                n = n.parentNode;
                if (n && n.hasPointerCapture && n.hasPointerCapture(e.pointerId)) { e.stopPropagation(); return; }
            }
        }, true);
        // Preso il dito, il browser non deve piu' scorrere (anche dove touch-action non basta: WebKit, WebView).
        el.addEventListener('touchmove', function (e) {
            if (p && p.grabbed && e.cancelable) e.preventDefault();
        }, { passive: false });

        return {
            down: function (e) {
                clear();
                var pt = point(e, e.target);
                p = { pointerId: e.pointerId, x: e.clientX, y: e.clientY, target: e.target, grabbed: false, timer: null };
                if (!scrollsAlong(e.target, axis === 'x' ? 'y' : 'x')) { grab(pt); return; }   // niente da scorrere: subito
                p.timer = setTimeout(function () { grab(pt); }, holdMs);
            },
            active: function () { return !!(p && p.grabbed); }
        };
    }

    return { installRanges: installRanges, gate: gate, direction: direction, pinch: pinch, nearest: nearest, sample: sample, velocity: velocity, fling: fling, SOGLIA_PX: SOGLIA_PX, HOLD_MS: HOLD_MS };
});
