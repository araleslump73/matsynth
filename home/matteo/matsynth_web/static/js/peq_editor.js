/* MatSynth - peq_editor.js
 * Editor dell'EQ parametrico stile XR18: curva di risposta con le maniglie da trascinare (dito o mouse), sotto la
 * riga della banda scelta (tipo, frequenza, guadagno, Q con + e -) e il tasto Piatto. Lo usano il foglio EQ del Mixer
 * (tracce audio, 18 valori in PATCH /api/audio_tracks) e la scheda dell'effetto `peq` (POST /api/fx/<id>).
 *
 * create({ color, onChange(values, final), onBlocked(), label }) -> { el, set(values, enabled), get(), select(band), destroy() }
 *   values = 18 numeri 0..1 (peq_curve.js). onChange parte al piu' ~15 volte al secondo mentre trascini e sempre una
 *   volta, `final`, al rilascio. Un gesto: un dito sposta (X = frequenza, Y = guadagno), due dita (o la rotella) = Q.
 * La curva si ricalcola solo quando cambia qualcosa (un rAF per fotogramma, ~200 punti); nessun lavoro a riposo. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.peqEditor = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var isNode = typeof module === 'object' && module.exports;
    var tx = (isNode ? require('./i18n.js') : root.MatSynth.i18n).t;
    var C = isNode ? require('./peq_curve.js') : root.MatSynth.peqCurve;

    var W = 600, H = 240, N = 200, SEND_MS = 66, HIT_PX = 34;
    var FREQ_LINES = [[50, '50'], [100, '100'], [200, '200'], [500, '500'], [1000, '1k'], [2000, '2k'], [5000, '5k'], [10000, '10k']];
    var DB_LINES = [-12, -6, 6, 12];
    var TYPE_LABEL = ['LC', 'LS', 'PEQ', 'HS', 'HC'];
    var TYPE_TITLE = ['peq.tipo_lc', 'peq.tipo_ls', 'peq.tipo_bell', 'peq.tipo_hs', 'peq.tipo_hc'];
    var SVGNS = null;

    function svgNs(doc) {                               // dal parser HTML, come in routing_map.js (niente URL scritto a mano)
        if (!SVGNS) { var probe = doc.createElement('div'); probe.innerHTML = '<svg></svg>'; SVGNS = probe.firstChild.namespaceURI; }
        return SVGNS;
    }

    function create(opts) {
        var doc = root.document;
        opts = opts || {};
        var vals = C.defaults(), enabled = true, sel = 1;
        var dragBand = -1, dragOff = null, pointers = {}, npointers = 0, pinch = null, lastTap = { band: -1, t: 0 };
        var sendTimer = null, lastSend = 0, dirty = false, rafId = 0, destroyed = false;
        var live = { sel: -1, sig: '' };                // cosa e' disegnato ora (per ricostruire la riga solo se serve)

        function h(tag, cls, text) { var n = doc.createElement(tag); if (cls) n.className = cls; if (text !== undefined && text !== null) n.textContent = text; return n; }
        function sv(tag, attrs) {
            var n = doc.createElementNS(svgNs(doc), tag);
            Object.keys(attrs).forEach(function (k) { n.setAttribute(k, attrs[k]); });
            return n;
        }
        function btn(cls, text, label) {
            var b = h('button', cls, text);
            b.type = 'button';
            if (label) { b.setAttribute('aria-label', label); b.title = label; }
            return b;
        }

        var el = h('div', 'peq');
        if (opts.color) el.style.setProperty('--pc', opts.color);

        /* ── La curva ── */
        var plot = h('div', 'peq-plot');
        plot.setAttribute('role', 'group');
        plot.setAttribute('aria-label', opts.label || tx('peq.curva'));
        var svg = sv('svg', { class: 'peq-svg', viewBox: '0 0 ' + W + ' ' + H, preserveAspectRatio: 'none', 'aria-hidden': 'true', focusable: 'false' });
        var defs = sv('defs', {}), gid = 'peq-g-' + Math.random().toString(36).slice(2, 8);
        var grad = sv('linearGradient', { id: gid, x1: '0', x2: '0', y1: '0', y2: '1' });
        grad.appendChild(sv('stop', { offset: '0', 'stop-color': 'var(--pc)', 'stop-opacity': '0.55' }));
        grad.appendChild(sv('stop', { offset: '0.5', 'stop-color': 'var(--pc)', 'stop-opacity': '0.05' }));
        grad.appendChild(sv('stop', { offset: '1', 'stop-color': 'var(--pc)', 'stop-opacity': '0.55' }));
        defs.appendChild(grad);
        svg.appendChild(defs);
        FREQ_LINES.forEach(function (f) { svg.appendChild(sv('line', { class: 'peq-grid', x1: C.xOf(f[0], W).toFixed(1), x2: C.xOf(f[0], W).toFixed(1), y1: 0, y2: H })); });
        DB_LINES.forEach(function (db) { svg.appendChild(sv('line', { class: 'peq-grid', x1: 0, x2: W, y1: C.yOf(db, H), y2: C.yOf(db, H) })); });
        svg.appendChild(sv('line', { class: 'peq-zero', x1: 0, x2: W, y1: H / 2, y2: H / 2 }));
        var bandFill = sv('path', { class: 'peq-band', d: '' });
        var area = sv('path', { class: 'peq-area', fill: 'url(#' + gid + ')', d: '' });
        var glow = sv('path', { class: 'peq-glow', d: '' });
        var line = sv('path', { class: 'peq-line', d: '' });
        svg.appendChild(bandFill);
        svg.appendChild(area);
        svg.appendChild(glow);
        svg.appendChild(line);
        plot.appendChild(svg);
        FREQ_LINES.forEach(function (f) {
            var lab = h('span', 'peq-hz', f[1]);
            lab.style.left = (C.xOf(f[0], 100)).toFixed(2) + '%';
            lab.setAttribute('aria-hidden', 'true');
            plot.appendChild(lab);
        });
        [-12, 0, 12].forEach(function (db) {
            var lab = h('span', 'peq-db', (db > 0 ? '+' : '') + db);
            lab.style.top = (C.yOf(db, 100)).toFixed(2) + '%';
            lab.setAttribute('aria-hidden', 'true');
            plot.appendChild(lab);
        });
        var tip = h('div', 'peq-tip');                  // valore mentre trascini
        tip.setAttribute('aria-hidden', 'true');
        plot.appendChild(tip);
        var hEls = [];
        for (var b = 0; b < 5; b++) hEls.push(makeHandle(b));
        function makeHandle(band) {
            var n = h('div', 'peq-h', band === 0 ? 'LC' : String(band));
            n.style.setProperty('--hc', C.COLORS[band]);
            n.setAttribute('role', 'slider');
            n.tabIndex = 0;
            n.setAttribute('aria-label', band === 0 ? tx('peq.lowcut') : tx('peq.banda_n', { nome: String(band) }));
            n.addEventListener('keydown', function (e) { keyNudge(band, e); });
            n.addEventListener('focus', function () { if (sel !== band) { sel = band; schedule(); } });
            plot.appendChild(n);
            return n;
        }
        el.appendChild(plot);

        /* ── La riga della banda scelta ── */
        var chips = h('div', 'peq-chips');
        chips.setAttribute('role', 'group');
        var chipEls = [];
        for (var c = 0; c < 5; c++) chipEls.push(makeChip(c));
        function makeChip(band) {
            var bt = btn('peq-chip', '', band === 0 ? tx('peq.lowcut') : tx('peq.banda_n', { nome: String(band) }));
            bt.style.setProperty('--hc', C.COLORS[band]);
            bt.appendChild(h('i', 'peq-chip-dot'));
            var lab = h('span', 'peq-chip-t', band === 0 ? 'LC' : String(band));
            bt.appendChild(lab);
            bt.addEventListener('click', function () { sel = band; schedule(); });
            chips.appendChild(bt);
            return { btn: bt, txt: lab };
        }
        var flatBtn = btn('peq-flat', tx('peq.piatto'), tx('peq.piatto'));
        flatBtn.addEventListener('click', function () {
            if (!blocked()) { vals = C.defaults(); schedule(); emit(true); }
        });
        chips.appendChild(flatBtn);
        el.appendChild(chips);

        var detail = h('div', 'peq-detail');
        var typeSeg = h('div', 'peq-types');
        typeSeg.setAttribute('role', 'group');
        typeSeg.setAttribute('aria-label', tx('peq.tipo'));
        var typeBtns = [0, 1, 2, 3, 4].map(function (t) {
            var bt = btn('peq-type', TYPE_LABEL[t], tx(TYPE_TITLE[t]));
            bt.addEventListener('click', function () {
                if (blocked() || sel < 1) return;
                vals[2 + 4 * (sel - 1)] = C.vOfType(t);
                schedule();
                emit(true);
            });
            typeSeg.appendChild(bt);
            return bt;
        });
        var lcToggle = btn('peq-lcon', '', tx('peq.lowcut'));
        lcToggle.addEventListener('click', function () {
            if (blocked()) return;
            vals[0] = vals[0] >= 0.5 ? 0 : 1;
            schedule();
            emit(true);
        });
        detail.appendChild(typeSeg);
        detail.appendChild(lcToggle);
        // Tre valori con - e +: frequenza (1/6 d'ottava), guadagno (0,5 dB), Q (x1,12). Un tocco = un passo.
        var steppers = {
            freq: stepper('peq.freq', function (dir) { nudgeFreq(sel, dir, 1); }),
            gain: stepper('peq.gain', function (dir) { nudgeGain(sel, dir, 1); }),
            q: stepper('peq.q', function (dir) { nudgeQ(sel, dir, 1); })
        };
        ['freq', 'gain', 'q'].forEach(function (k) { detail.appendChild(steppers[k].el); });
        el.appendChild(detail);

        function stepper(labelKey, fn) {
            var box = h('div', 'peq-step');
            var lab = tx(labelKey);
            var minus = btn('peq-stb', '−', lab + ' −'), plus = btn('peq-stb', '+', lab + ' +');
            var mid = h('div', 'peq-stv');
            mid.appendChild(h('span', 'peq-stl', lab));
            var out = h('output', 'peq-sto', '');
            mid.appendChild(out);
            minus.addEventListener('click', function () { if (!blocked()) fn(-1); });
            plus.addEventListener('click', function () { if (!blocked()) fn(1); });
            box.appendChild(minus);
            box.appendChild(mid);
            box.appendChild(plus);
            return { el: box, out: out, minus: minus, plus: plus };
        }

        /* ── Cambiare i valori ── */
        function blocked() {
            if (enabled) return false;
            if (opts.onBlocked) opts.onBlocked();
            return true;
        }
        function bandBase(b) { return 2 + 4 * (b - 1); }
        function typeOfBand(b) { return b === 0 ? C.TYPES.LCUT : C.typeOf(vals[bandBase(b) + 0]); }
        function isCut(b) { var t = typeOfBand(b); return t === C.TYPES.LCUT || t === C.TYPES.HCUT; }
        function setFreqV(b, v) {
            v = C.clamp(v, 0, 1);
            if (b === 0) vals[1] = v; else vals[bandBase(b) + 1] = v;
        }
        function freqV(b) { return b === 0 ? vals[1] : vals[bandBase(b) + 1]; }
        function nudgeFreq(b, dir, mult) {
            var f = b === 0 ? C.lcFreqOf(vals[1]) : C.freqOf(vals[bandBase(b) + 1]);
            f *= Math.pow(2, dir * mult / 6);
            setFreqV(b, b === 0 ? C.vOfLcFreq(f) : C.vOfFreq(f));
            schedule();
            emit(true);
        }
        function nudgeGain(b, dir, mult) {
            if (b < 1 || isCut(b)) return;
            var i = bandBase(b) + 2;
            vals[i] = C.vOfGain(Math.round((C.gainOf(vals[i]) + dir * 0.5 * mult) * 2) / 2);
            schedule();
            emit(true);
        }
        function nudgeQ(b, dir, mult) {
            if (b < 1) return;
            var i = bandBase(b) + 3;
            vals[i] = C.vOfQ(C.qOf(vals[i]) * Math.pow(1.12, dir * mult));
            schedule();
            emit(true);
        }
        function keyNudge(b, e) {
            var k = e.key, m = e.shiftKey ? 4 : 1;
            if (k !== 'ArrowLeft' && k !== 'ArrowRight' && k !== 'ArrowUp' && k !== 'ArrowDown') return;
            e.preventDefault();
            if (blocked()) return;
            sel = b;
            if (b === 0 && vals[0] < 0.5) vals[0] = 1;
            if (k === 'ArrowLeft' || k === 'ArrowRight') nudgeFreq(b, k === 'ArrowRight' ? 1 : -1, m);
            else nudgeGain(b, k === 'ArrowUp' ? 1 : -1, m);
        }

        // Verso il chiamante: al piu' ~15 al secondo, l'ultimo valore vince, il rilascio (final) sempre e subito.
        function emit(final) {
            if (final) {
                if (sendTimer) { root.clearTimeout(sendTimer); sendTimer = null; }
                dirty = false;
                lastSend = Date.now();
                if (opts.onChange) opts.onChange(vals.slice(), true);
                return;
            }
            dirty = true;
            var wait = SEND_MS - (Date.now() - lastSend);
            if (wait <= 0) { flush(); return; }
            if (!sendTimer) sendTimer = root.setTimeout(flush, wait);
        }
        function flush() {
            sendTimer = null;
            if (!dirty) return;
            dirty = false;
            lastSend = Date.now();
            if (opts.onChange) opts.onChange(vals.slice(), false);
        }

        /* ── Gesti sulla curva ── */
        function local(e) {
            var r = plot.getBoundingClientRect();
            return { x: e.clientX - r.left, y: e.clientY - r.top, w: r.width || 1, h: r.height || 1 };
        }
        function handlesPx(p) { return C.handles(vals, p.w, p.h); }

        plot.addEventListener('pointerdown', function (e) {
            if (e.pointerType === 'mouse' && e.button !== 0) return;
            var p = local(e);
            if (blocked()) return;
            pointers[e.pointerId] = { x: e.clientX, y: e.clientY };
            npointers = Object.keys(pointers).length;
            if (npointers === 2 && sel >= 1) {                     // la seconda punta: pizzico = Q della banda scelta
                var ids = Object.keys(pointers), a = pointers[ids[0]], bb = pointers[ids[1]];
                pinch = { d0: Math.max(10, Math.hypot(a.x - bb.x, a.y - bb.y)), q0: C.qOf(vals[bandBase(sel) + 3]), band: sel };
                dragBand = -1;
                return;
            }
            if (npointers > 2) return;
            var hs = handlesPx(p), best = C.hitTest(hs, p.x, p.y, HIT_PX);
            if (best < 0) return;
            e.preventDefault();
            sel = best;
            dragBand = best;
            dragOff = { x: hs[best].x - p.x, y: hs[best].y - p.y };
            var now = Date.now();
            if (lastTap.band === best && now - lastTap.t < 350 && !isCut(best) && best > 0) {     // doppio tocco: guadagno a zero
                vals[bandBase(best) + 2] = 0.5;
                dragBand = -1;
                emit(true);
            }
            lastTap = { band: best, t: now };
            try { plot.setPointerCapture(e.pointerId); } catch (err) { /* puntatore gia' rilasciato */ }
            plot.classList.add('is-drag');
            schedule();
        });
        plot.addEventListener('pointermove', function (e) {
            if (!pointers[e.pointerId]) return;
            pointers[e.pointerId] = { x: e.clientX, y: e.clientY };
            if (pinch && npointers === 2) {
                var ids = Object.keys(pointers), a = pointers[ids[0]], bb = pointers[ids[1]];
                var ratio = Math.hypot(a.x - bb.x, a.y - bb.y) / pinch.d0;
                vals[bandBase(pinch.band) + 3] = C.vOfQ(pinch.q0 * ratio);
                e.preventDefault();
                schedule();
                emit(false);
                return;
            }
            if (dragBand < 0) return;
            e.preventDefault();
            var p = local(e), b = dragBand, x = p.x + dragOff.x, y = p.y + dragOff.y;
            var f = C.fOfX(x, p.w);
            if (b === 0) {
                if (vals[0] < 0.5) vals[0] = 1;                    // trascinare il low cut spento lo accende
                vals[1] = C.vOfLcFreq(f);
            } else {
                vals[bandBase(b) + 1] = C.vOfFreq(f);
                if (!isCut(b)) vals[bandBase(b) + 2] = C.vOfGain(Math.round(C.dbOfY(y, p.h) * 10) / 10);
            }
            schedule();
            emit(false);
        });
        function up(e) {
            if (!pointers[e.pointerId]) return;
            delete pointers[e.pointerId];
            npointers = Object.keys(pointers).length;
            var wasMoving = dragBand >= 0 || pinch;
            if (npointers < 2) pinch = null;
            if (npointers === 0) { dragBand = -1; plot.classList.remove('is-drag'); }
            else if (npointers === 1) dragBand = -1;               // dopo un pizzico il dito rimasto non trascina
            if (wasMoving) { emit(true); schedule(); }
        }
        plot.addEventListener('pointerup', up);
        plot.addEventListener('pointercancel', up);
        plot.addEventListener('wheel', function (e) {              // rotella: Q della banda scelta
            if (sel < 1 || !e.deltaY) return;
            e.preventDefault();
            if (blocked()) return;
            nudgeQ(sel, e.deltaY < 0 ? 1 : -1, 1);
        }, { passive: false });

        /* ── Disegno ── */
        function schedule() {
            if (rafId || destroyed) return;
            rafId = (root.requestAnimationFrame || function (f) { return root.setTimeout(f, 16); })(paint);
        }
        function paint() {
            rafId = 0;
            if (destroyed) return;
            var d = C.curvePath(vals, W, H, N), secs = C.sections(vals);
            line.setAttribute('d', d);
            glow.setAttribute('d', d);
            area.setAttribute('d', C.curvePath(vals, W, H, 100, true));
            var flat = C.isFlat(vals);
            el.classList.toggle('is-flat', flat);
            el.classList.toggle('is-disabled', !enabled);
            // La sola banda scelta, riempita col suo colore: si vede cosa fa.
            var one = secs.map(function (s, i) { return i === sel ? s : null; }), fr = C.freqGrid(100), db = C.response(vals, fr, one), bd = '';
            if (one[sel]) {
                for (var i = 0; i < fr.length; i++) bd += (i ? 'L' : 'M') + (W * i / (fr.length - 1)).toFixed(1) + ' ' + C.yOf(db[i], H).toFixed(1);
                bd += 'L' + W + ' ' + H / 2 + 'L0 ' + H / 2 + 'Z';
            }
            bandFill.setAttribute('d', bd);
            bandFill.style.setProperty('--hc', C.COLORS[sel]);
            var hs = C.handles(vals, 100, 100);
            hs.forEach(function (p, i) {
                var n = hEls[i];
                n.style.left = p.x.toFixed(2) + '%';
                n.style.top = p.y.toFixed(2) + '%';
                n.classList.toggle('is-sel', i === sel);
                n.classList.toggle('is-off', !p.on);
                var t = i === 0 ? C.TYPES.LCUT : p.type;
                n.classList.toggle('is-cut', t === C.TYPES.LCUT || t === C.TYPES.HCUT);
                n.setAttribute('aria-valuetext', valueText(i));
                n.setAttribute('aria-valuenow', String(Math.round(p.freq)));
                n.setAttribute('aria-valuemin', '20');
                n.setAttribute('aria-valuemax', '20000');
            });
            var sig = sel + ':' + typeOfBand(sel);
            for (var k = 0; k < 5; k++) {
                var t2 = k === 0 ? C.TYPES.LCUT : C.typeOf(vals[bandBase(k)]);
                chipEls[k].txt.textContent = (k === 0 ? 'LC' : k + ' ' + TYPE_LABEL[t2]);
                chipEls[k].btn.setAttribute('aria-pressed', k === sel ? 'true' : 'false');
                chipEls[k].btn.classList.toggle('is-off', k === 0 && vals[0] < 0.5);
                chipEls[k].btn.classList.toggle('is-active', k === 0 ? vals[0] >= 0.5 : !isFlatBand(k));
            }
            if (live.sig !== sig) {
                live.sig = sig;
                typeSeg.hidden = sel === 0;
                lcToggle.hidden = sel !== 0;
                steppers.gain.el.hidden = sel === 0 || isCut(sel);
                steppers.q.el.hidden = sel === 0;
            }
            typeBtns.forEach(function (bt, t) { bt.setAttribute('aria-pressed', sel > 0 && typeOfBand(sel) === t ? 'true' : 'false'); });
            lcToggle.textContent = tx('peq.lowcut') + ': ' + (vals[0] >= 0.5 ? tx('peq.on') : tx('peq.off'));
            lcToggle.setAttribute('aria-pressed', vals[0] >= 0.5 ? 'true' : 'false');
            detail.style.setProperty('--hc', C.COLORS[sel]);
            steppers.freq.out.textContent = C.fmtFreq(sel === 0 ? C.lcFreqOf(vals[1]) : C.freqOf(vals[bandBase(sel) + 1]));
            if (sel > 0) {
                steppers.gain.out.textContent = C.fmtGain(C.gainOf(vals[bandBase(sel) + 2]));
                steppers.q.out.textContent = C.fmtQ(C.qOf(vals[bandBase(sel) + 3]));
            }
            tip.textContent = valueText(sel);
            tip.style.setProperty('--hc', C.COLORS[sel]);
            tip.style.left = Math.min(82, Math.max(18, hs[sel].x)).toFixed(1) + '%';
            tip.style.top = (hs[sel].y < 28 ? hs[sel].y + 14 : hs[sel].y - 16).toFixed(1) + '%';
            [steppers.freq, steppers.gain, steppers.q].forEach(function (s) { s.minus.disabled = s.plus.disabled = !enabled; });
            [flatBtn, lcToggle].concat(typeBtns).forEach(function (bt) { bt.disabled = !enabled; });
            flatBtn.disabled = !enabled || flat;
        }
        function isFlatBand(b) {
            var t = typeOfBand(b);
            return t !== C.TYPES.LCUT && t !== C.TYPES.HCUT && Math.abs(vals[bandBase(b) + 2] - 0.5) <= 0.001;
        }
        function valueText(b) {
            if (b === 0) return C.fmtFreq(C.lcFreqOf(vals[1])) + (vals[0] >= 0.5 ? '' : ' (' + tx('peq.off') + ')');
            var s = C.fmtFreq(C.freqOf(vals[bandBase(b) + 1]));
            return isCut(b) ? s : s + '  ' + C.fmtGain(C.gainOf(vals[bandBase(b) + 2]));
        }

        var api = {
            el: el,
            // Dal server: mentre muovi il dito (o un invio e' in attesa) vince il dito.
            set: function (values, en) {
                enabled = en !== false;
                if (dragBand < 0 && !pinch && !sendTimer && !dirty && Array.isArray(values) && values.length >= C.NP) vals = values.slice(0, C.NP).map(function (v) { return C.clamp(Number(v) || 0, 0, 1); });
                schedule();
            },
            get: function () { return vals.slice(); },
            select: function (b) { sel = Math.max(0, Math.min(4, b | 0)); schedule(); },
            dragging: function () { return dragBand >= 0 || !!pinch; },
            destroy: function () { destroyed = true; if (sendTimer) root.clearTimeout(sendTimer); }
        };
        schedule();
        return api;
    }

    return { create: create, W: W, H: H };
});
