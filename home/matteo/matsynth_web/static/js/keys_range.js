/* MatSynth - keys_range.js
 * Estensione di tastiera delle tracce MIDI (part.keys: {lo, hi, octave, pedal}). Una sola finestra con tutte le tracce:
 * la tastiera in alto e sotto una fascia per traccia, allineata ai tasti; min/max col dito o col mouse, fascia intera
 * trascinabile, ottava, pedale, "Impara" e "Dividi qui". La chip compatta (mini-fascia) la usano Suona, Studio e il mixer.
 *  - lo/hi sono i tasti FISICI premuti (estremi compresi); l'ottava si applica dopo. Senza `keys`: 0..127, 0, acceso.
 *  - La PATCH parte al rilascio del gesto: durante il gesto si disegna solo in locale (bozza), l'eco non sposta nulla.
 *  - I tasti suonati arrivano con 'keys_played', solo finche' la finestra rinnova 'keys_sub'.
 *  - Un solo mapping nota->x (unita' = un tasto bianco) per tastiera, fasce e chip.
 * Parte pura in testa (provata con node --test tests/js). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.keysRange = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var NODE = typeof module === 'object' && module.exports;
    var tx = (NODE ? require('./i18n.js') : window.MatSynth.i18n).t;
    // caricati dopo (defer o piu' sotto nella pagina): si leggono al momento dell'uso
    function L() { return NODE ? require('./live.js') : root.MatSynth.live; }
    function SM() { return NODE ? require('./studio_model.js') : root.MatSynth.studioModel; }
    function EM() { return NODE ? require('./editor_model.js') : root.MatSynth.editorModel; }
    function noteName(n) { return EM().noteName(n); }

    /* ══════════════════ Parte pura ══════════════════ */

    var DEFAULT = Object.freeze({ lo: 0, hi: 127, octave: 0, pedal: true });
    var ONE_PEDAL = ['dx7', 'epiano', 'solina', 'mellotron', 'amsynth', 'mug73', 'cguitar'];   // un pedale solo per motore

    function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }

    function of(part) {
        var k = part && part.keys ? part.keys : {};
        return {
            lo: Number.isInteger(k.lo) ? k.lo : 0,
            hi: Number.isInteger(k.hi) ? k.hi : 127,
            octave: Number.isInteger(k.octave) ? k.octave : 0,
            pedal: k.pedal !== false
        };
    }
    function isDrum(part) {
        var d = part && part.destination;
        if (!d) return false;
        if (d.device_alias === 'matdrum') return true;
        return d.kind === 'internal' && (d.channel === 9 || !!(part.sound && part.sound.bank === 128));
    }
    function effOctave(part) { return isDrum(part) ? 0 : of(part).octave; }
    function isDefault(part) { var k = of(part); return k.lo === 0 && k.hi === 127 && effOctave(part) === 0; }
    function octaveText(o) { return o > 0 ? '+' + o : o < 0 ? '−' + (-o) : '0'; }
    function rangeText(k) { return noteName(k.lo) + '–' + noteName(k.hi); }
    function label(part) {
        var k = of(part), o = effOctave(part), out = [];
        if (k.lo !== 0 || k.hi !== 127) out.push(rangeText(k));
        if (o) out.push(octaveText(o));
        return out.join(' · ');
    }

    // Gruppi di tracce il cui pedale e' uno solo: stessa destinazione e canale, o stesso motore a pedale unico.
    function pedalShared(parts, activeIds) {
        var byId = {};
        (parts || []).forEach(function (p, i) { if (p) byId[Number.isInteger(p.part_id) ? p.part_id : i] = p; });
        var groups = {}, order = [];
        (activeIds || []).forEach(function (t) {
            var d = byId[t] && byId[t].destination;
            if (!d) return;
            var key = d.kind === 'external' && ONE_PEDAL.indexOf(d.device_alias) >= 0
                ? d.device_alias : d.kind + '|' + d.device_alias + '|' + d.channel;
            if (!groups[key]) { groups[key] = []; order.push(key); }
            groups[key].push(t);
        });
        return order.map(function (k) { return groups[k]; }).filter(function (g) { return g.length > 1; });
    }

    // Divisione: `note` = primo tasto della mano destra (1..127). Il pedale non si tocca.
    function split(a, b, note) {
        var n = clamp(note | 0, 1, 127), ka = of(a), kb = of(b);
        return { left: { lo: ka.lo <= n - 1 ? ka.lo : 0, hi: n - 1 }, right: { lo: n, hi: kb.hi >= n ? kb.hi : 127 } };
    }
    function sameInput(a, b) {
        var x = (a && a.input) || {}, y = (b && b.input) || {};
        if ((x.device_alias || null) !== (y.device_alias || null)) return false;
        return !(Number.isInteger(x.channel) && Number.isInteger(y.channel) && x.channel !== y.channel);
    }

    /* ── nota <-> x ── unita': un tasto bianco. I neri stanno a cavallo del confine fra due bianchi. */

    var WHITES = 75;                 // bianchi in 0..127 (do -1 .. sol 9)
    var BLACK_HALF = 0.3;
    var WHITE_IN_OCTAVE = [0, 1, 1, 2, 2, 3, 4, 4, 5, 5, 6, 6];
    function isBlack(n) { var k = n % 12; return k === 1 || k === 3 || k === 6 || k === 8 || k === 10; }
    function span(n) {
        var u = Math.floor(n / 12) * 7 + WHITE_IN_OCTAVE[n % 12];
        return isBlack(n) ? [u - BLACK_HALF, u + BLACK_HALF] : [u, u + 1];
    }
    // Nota il cui bordo visivo (side 'lo' = sinistro, 'hi' = destro) e' il piu' vicino a u.
    function noteAtEdge(u, side) {
        var i = side === 'hi' ? 1 : 0, best = 0, dist = Infinity;
        for (var n = 0; n < 128; n++) {
            var d = Math.abs(span(n)[i] - u);
            if (d < dist) { dist = d; best = n; }
        }
        return best;
    }
    // Tasto sotto il punto (u, altezza relativa 0..1): prima i neri, che stanno sopra.
    function noteAt(u, yFrac) {
        var n;
        if (yFrac === undefined || yFrac < 0.6) for (n = 0; n < 128; n++) if (isBlack(n) && u >= span(n)[0] && u <= span(n)[1]) return n;
        for (n = 0; n < 128; n++) if (!isBlack(n) && u < span(n)[1]) return n;
        return 127;
    }
    // m = {w: larghezza di un bianco in px, g: margine ai due lati}
    function xOf(n, side, m) { return m.g + span(n)[side === 'hi' ? 1 : 0] * m.w; }
    function noteFromX(x, side, m) { return noteAtEdge((x - m.g) / m.w, side); }

    // Fascia spostata di `delta` semitoni conservando l'ampiezza, ferma ai bordi.
    function shiftBand(lo, hi, delta) {
        var d = clamp(delta, -lo, 127 - hi);
        return { lo: lo + d, hi: hi + d };
    }
    // Sposta un estremo. push = l'altro segue (Impara); senza, l'estremo si ferma contro l'altro.
    function setEnd(k, which, n, push) {
        var lo = k.lo, hi = k.hi;
        n = clamp(n, 0, 127);
        if (which === 'lo') { lo = push ? n : Math.min(n, hi); hi = Math.max(hi, lo); }
        else { hi = push ? n : Math.max(n, lo); lo = Math.min(lo, hi); }
        return { lo: lo, hi: hi };
    }
    function keyStep(k, which, key) {
        var v = which === 'lo' ? k.lo : k.hi;
        var to = { ArrowLeft: v - 1, ArrowDown: v - 1, ArrowRight: v + 1, ArrowUp: v + 1, PageDown: v - 12, PageUp: v + 12, Home: 0, End: 127 }[key];
        return to === undefined ? null : setEnd(k, which, to, false);
    }

    // Dove disegnare fascia e maniglie (px nel contenuto). a..b = fascia vera; hitL..hitR = zona di presa (>= 44 px,
    // le maniglie da 44 le stanno fuori); tutto resta dentro la parte visibile [left, left+width].
    function layout(lo, hi, m, left, width) {
        var H = 44, a = xOf(lo, 'lo', m), b = xOf(hi, 'hi', m), c = (a + b) / 2;
        var wantL = Math.min(a, c - H / 2), wantR = Math.max(b, c + H / 2);
        var hitL = clamp(wantL, left + H, Math.max(left + H, left + width - 2 * H));
        var hitR = clamp(wantR, hitL + H, Math.max(hitL + H, left + width - H));
        return { a: a, b: b, hitL: hitL, hitR: hitR, pinL: Math.abs(hitL - wantL) > 0.5, pinR: Math.abs(hitR - wantR) > 0.5 };
    }

    /* ══════════════════ DOM: utilita' ══════════════════ */

    function mk(d, tag, cls, parent, text) {
        var n = d.createElement(tag);
        if (cls) n.className = cls;
        if (text) n.textContent = text;
        if (parent) parent.appendChild(n);
        return n;
    }
    function icon(d, cls, parent) { var i = mk(d, 'i', 'fas ' + cls, parent); i.setAttribute('aria-hidden', 'true'); return i; }
    // Pedale del pianoforte visto di fronte; la sbarra compare da spento (CSS).
    function pedalIcon(d, parent) {
        var i = mk(d, 'span', 'kr-pedico', parent);
        i.setAttribute('aria-hidden', 'true');
        i.innerHTML = '<svg viewBox="0 0 16 16"><path d="M6.6 1h2.8l.5 6.2c1.9.7 3.1 2.2 3.1 4 0 2.3-2.2 3.8-5 3.8s-5-1.5-5-3.8c0-1.8 1.2-3.3 3.1-4z" fill="currentColor"/>' +
            '<path class="kr-pedoff" d="M2 14.5 14 1.5"/></svg>';
        return i;
    }
    function button(d, cls, parent, text) { var b = mk(d, 'button', cls, parent, text); b.type = 'button'; return b; }
    function setText(el, v) { if (el.textContent !== v) el.textContent = v; }
    function setAttr(el, k, v) { if (el.getAttribute(k) !== v) el.setAttribute(k, v); }

    /* ══════════════════ Chip ══════════════════ */

    function chip(t, opts) {
        var d = opts.document || root.document;
        var el = button(d, 'kr-chip', null);
        var row = mk(d, 'span', 'kr-chip-row', el);
        var kb = icon(d, 'fa-keyboard kr-chip-kb', row);
        var text = mk(d, 'span', 'kr-chip-text', row);
        var ped = mk(d, 'span', 'kr-chip-ped', row);
        pedalIcon(d, ped);
        var bar = mk(d, 'span', 'kr-mini', el);
        mk(d, 'i', '', bar);
        var drawn = null, color = opts.color;
        function update(part, c) {
            if (c !== undefined) color = c;
            var col = (typeof color === 'function' ? color() : color) || '';
            var k = of(part), def = isDefault(part), lab = label(part);
            var key = [k.lo, k.hi, effOctave(part), k.pedal, col].join();
            if (key === drawn) return;
            drawn = key;
            el.className = 'kr-chip' + (def ? ' is-default' : '') + (k.pedal ? '' : ' is-pedoff');
            if (col) el.style.setProperty('--kr-c', col);
            el.style.setProperty('--kr-lo', (span(k.lo)[0] / WHITES * 100).toFixed(2) + '%');
            el.style.setProperty('--kr-w', ((span(k.hi)[1] - span(k.lo)[0]) / WHITES * 100).toFixed(2) + '%');
            text.textContent = lab;
            kb.hidden = !def;
            ped.hidden = k.pedal;
            var aria = tx('kr.chip', { n: t + 1, v: lab || tx('kr.tutta') }) + (k.pedal ? '' : '. ' + tx('kr.pedale_spento'));
            el.setAttribute('aria-label', aria);
            el.title = aria;
        }
        el.addEventListener('click', function (e) {
            e.stopPropagation();
            open({ t: t, anchor: el, api: opts.api, state: opts.state, pp: opts.pp, say: opts.say });
        });
        // dentro una striscia che si trascina o seleziona: il tocco resta della chip
        el.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
        update(opts.state && opts.state.getPart ? opts.state.getPart(t) : null);
        return { el: el, update: update };
    }

    /* ══════════════════ Finestra ══════════════════ */

    var cur = null;

    function close(refocus) {
        if (!cur) return;
        var c = cur;
        cur = null;
        c.cleanup();
        if (c.box.parentNode) c.box.parentNode.removeChild(c.box);
        if (c.back.parentNode) c.back.parentNode.removeChild(c.back);
        if (refocus && c.anchor && c.anchor.focus) c.anchor.focus();
    }
    function isOpen() { return !!cur; }

    var G = 44;                      // margine ai lati della tastiera: ci stanno le maniglie di 0 e 127
    var SUB_MS = 2000, HOLD_MS = 120, STALE_MS = 30000, KEY_MS = 150, EDGE = 30;

    function open(opts) {
        var d = root.document, state = opts.state, pp = opts.pp, say = opts.say || function () {};
        var same = cur && cur.t === opts.t && cur.anchor === opts.anchor;
        close(false);
        if (same) return;

        var back = mk(d, 'div', 'kr-back', d.body);
        var box = mk(d, 'div', 'kr', d.body);
        box.setAttribute('role', 'dialog');
        box.setAttribute('aria-modal', 'true');
        box.setAttribute('aria-label', tx('kr.titolo'));

        var head = mk(d, 'div', 'kr-head', box);
        var title = mk(d, 'div', 'kr-title', head);
        icon(d, 'fa-keyboard', title);
        mk(d, 'span', '', title, tx('kr.titolo'));
        var splitBtn = button(d, 'kr-btn kr-split-open', head);
        icon(d, 'fa-arrows-alt-h', splitBtn);
        mk(d, 'span', '', splitBtn, tx('kr.dividi'));
        splitBtn.setAttribute('aria-pressed', 'false');
        var x = button(d, 'kr-x', head);
        x.setAttribute('aria-label', tx('kr.chiudi'));
        icon(d, 'fa-times', x);

        var body = mk(d, 'div', 'kr-scroll', box);
        var content = mk(d, 'div', 'kr-content', body);
        var top = mk(d, 'div', 'kr-top', content);
        var kbd = mk(d, 'div', 'kr-kb', top);
        kbd.setAttribute('role', 'img');
        kbd.setAttribute('aria-label', tx('kr.tastiera'));
        var keys = [];
        for (var n = 0; n < 128; n++) {
            var key = mk(d, 'span', 'kr-key ' + (isBlack(n) ? 'is-black' : 'is-white'), kbd);
            key.style.setProperty('--l', span(n)[0]);
            if (n % 12 === 0) mk(d, 'small', '', key, noteName(n));
            key.setAttribute('data-n', n);
            keys.push(key);
        }
        var mark = mk(d, 'span', 'kr-mark', kbd);
        mark.hidden = true;
        var splitBar = mk(d, 'div', 'kr-splitbar', top);
        splitBar.hidden = true;
        var list = mk(d, 'div', 'kr-list', content);

        var m = { w: 16, g: G };
        var cards = {}, ids = [];
        var draft = {}, dirty = {}, inflight = {}, chain = {}, timers = {};
        var drag = null, learn = null, sp = null;
        var held = {};
        var subTimer = null, scrollRaf = 0;

        function partOf(t) { return state.getPart(t); }
        function view(t) { return Object.assign(of(partOf(t)), draft[t] || {}); }
        function daw() { return state.get('daw'); }
        function activeIds() {
            var live = L(), out = [], dw = daw();
            for (var t = 0; t < 16; t++) if (live.trackActive(dw, t) && partOf(t)) out.push(t);
            return out;
        }
        function colorOf(t) {
            var dw = daw(), pal = SM().TRACK_PALETTE;
            var c = dw && dw.track_colors && dw.track_colors[t] !== undefined ? dw.track_colors[t] : t;
            return pal[((c % 16) + 16) % 16];
        }
        function nameOf(t) { return SM().trackLabel(daw(), t); }
        function soundOf(t) {
            var p = partOf(t), so = L().sourceOf(p);
            return so.kind === 'pi' && p && p.sound && p.sound.name ? p.sound.name : so.label;
        }

        /* ── scrittura ── */

        function change(t, patch, delay) {
            draft[t] = Object.assign({}, draft[t], patch);
            dirty[t] = Object.assign({}, dirty[t], patch);
            if (timers[t]) { root.clearTimeout(timers[t]); delete timers[t]; }
            if (delay) timers[t] = root.setTimeout(function () { flush(t); }, delay);
            else flush(t);
            renderAll();
        }
        function settle(t) {
            if (!inflight[t] && !dirty[t] && !(drag && drag.t === t)) delete draft[t];
        }
        function flush(t) {
            if (timers[t]) { root.clearTimeout(timers[t]); delete timers[t]; }
            var patch = dirty[t];
            if (!patch) return Promise.resolve();
            delete dirty[t];
            return send(t, { keys: patch });
        }
        // Le PATCH di una traccia partono in fila: l'ultima scritta e' l'ultima fatta.
        function send(t, body_) {
            inflight[t] = (inflight[t] || 0) + 1;
            var p = (chain[t] || Promise.resolve()).then(function () {
                return opts.api.request('PATCH', '/api/parts/' + t, body_);
            }).then(function (r) {
                inflight[t]--;
                if (!r.ok) {
                    delete draft[t];
                    delete dirty[t];
                    say(tx('live.parte') + (t + 1) + ': ' + pp.errorText(r), 'error');
                } else if (r.body && r.body.part) {
                    state.mergePartsUpdate({ parts: [r.body.part], runtime: r.body.runtime ? [r.body.runtime] : undefined, conflicts: r.body.conflicts });
                }
                settle(t);
                if (cur && cur.box === box) renderAll();
            });
            chain[t] = p.catch(function () {});
            return p;
        }

        /* ── schede delle tracce ── */

        function makeCard(t) {
            var el = mk(d, 'section', 'kr-track', null);
            el.setAttribute('data-t', t);
            var info = mk(d, 'div', 'kr-info', el);
            var who = mk(d, 'div', 'kr-who', info);
            mk(d, 'span', 'kr-dot', who);
            var name = mk(d, 'span', 'kr-name', who);
            var sound = mk(d, 'span', 'kr-sound', who);
            var ctl = mk(d, 'div', 'kr-ctl', info);
            function end(which) {
                var b = button(d, 'kr-btn kr-end', ctl);
                b.setAttribute('data-act', 'learn-' + which);
                mk(d, 'span', 'kr-cap', b, tx(which === 'lo' ? 'kr.min' : 'kr.max'));
                var v = mk(d, 'b', '', b);
                return { b: b, v: v };
            }
            var lo = end('lo'), hi = end('hi');
            var oct = mk(d, 'div', 'kr-oct', ctl);
            var om = button(d, 'kr-btn', oct, '−');
            om.setAttribute('data-act', 'oct-');
            var ov = mk(d, 'span', 'kr-octv', oct);
            mk(d, 'small', '', ov, tx('kr.ottava'));
            var ovn = mk(d, 'b', '', ov);
            var op = button(d, 'kr-btn', oct, '+');
            op.setAttribute('data-act', 'oct+');
            var ped = button(d, 'kr-btn kr-ped', ctl);
            ped.setAttribute('data-act', 'pedal');
            pedalIcon(d, ped);
            var pedText = mk(d, 'span', '', ped);
            var all = button(d, 'kr-btn kr-all', ctl);
            all.setAttribute('data-act', 'all');
            icon(d, 'fa-expand', all);
            mk(d, 'span', '', all, tx('kr.tutta'));
            var drumNote = mk(d, 'div', 'kr-note', info, tx('kr.batteria_ottava'));
            var kbNote = mk(d, 'div', 'kr-note is-warn', info, tx('kr.avviso_tastiera'));
            var pedNote = mk(d, 'div', 'kr-note', info);

            var lane = mk(d, 'div', 'kr-lane', el);
            var fill = mk(d, 'div', 'kr-fill', lane);
            var grab = mk(d, 'div', 'kr-grab', lane);
            grab.setAttribute('data-drag', 'band');
            grab.setAttribute('aria-hidden', 'true');
            function handle(which) {
                var h = button(d, 'kr-handle is-' + which, lane);
                h.setAttribute('data-drag', which);
                h.setAttribute('role', 'slider');
                h.setAttribute('aria-valuemin', '0');
                h.setAttribute('aria-valuemax', '127');
                h.setAttribute('aria-label', tx(which === 'lo' ? 'kr.maniglia_min' : 'kr.maniglia_max', { n: t + 1 }));
                mk(d, 'span', 'kr-grip', h);
                return h;
            }
            var hl = handle('lo'), hh = handle('hi');
            var bubble = mk(d, 'output', 'kr-bubble', lane);
            bubble.hidden = true;

            var c = { t: t, el: el, name: name, sound: sound, lo: lo, hi: hi, om: om, op: op, ovn: ovn, ped: ped, pedText: pedText,
                drumNote: drumNote, kbNote: kbNote, pedNote: pedNote, lane: lane, fill: fill, grab: grab, hl: hl, hh: hh, bubble: bubble };
            el.addEventListener('click', function (e) {
                var b = e.target.closest('[data-act]');
                if (b && !b.disabled) act(t, b.getAttribute('data-act'));
            });
            lane.addEventListener('pointerdown', function (e) { startDrag(c, e); });
            lane.addEventListener('keydown', function (e) {
                var h = e.target.closest('[role="slider"]');
                if (!h) return;
                var which = h.getAttribute('data-drag');
                var next = keyStep(view(t), which, e.key);
                if (!next) return;
                e.preventDefault();
                change(t, next, KEY_MS);
                reveal(next[which], which);
            });
            return c;
        }

        function act(t, what) {
            var p = partOf(t), k = view(t);
            if (what === 'pedal') change(t, { pedal: !k.pedal });
            else if (what === 'all') change(t, { lo: 0, hi: 127, octave: 0 });
            else if (what === 'oct-' || what === 'oct+') {
                if (isDrum(p)) return;
                var o = clamp(k.octave + (what === 'oct+' ? 1 : -1), -4, 4);
                if (o !== k.octave) change(t, { octave: o }, KEY_MS);
            } else {
                var which = what === 'learn-lo' ? 'lo' : 'hi';
                learn = learn && learn.t === t && learn.which === which ? null : { t: t, which: which };
                renderAll();
            }
        }

        function renderCard(c, shared) {
            var t = c.t, p = partOf(t), k = view(t), drum = isDrum(p), o = drum ? 0 : k.octave;
            c.el.style.setProperty('--kr-c', colorOf(t));
            setText(c.name, nameOf(t));
            setText(c.sound, soundOf(t));
            ['lo', 'hi'].forEach(function (w) {
                var listening = !!learn && learn.t === t && learn.which === w;
                setText(c[w].v, listening ? tx('kr.premi') : noteName(k[w]));
                c[w].b.classList.toggle('is-listen', listening);
                setAttr(c[w].b, 'aria-pressed', listening ? 'true' : 'false');
                setAttr(c[w].b, 'aria-label', tx(w === 'lo' ? 'kr.impara_min' : 'kr.impara_max', { v: noteName(k[w]) }));
            });
            setText(c.ovn, octaveText(o));
            c.om.disabled = drum || o <= -4;
            c.op.disabled = drum || o >= 4;
            setAttr(c.om, 'aria-label', tx('kr.ottava_giu'));
            setAttr(c.op, 'aria-label', tx('kr.ottava_su'));
            c.drumNote.hidden = !drum;
            setAttr(c.ped, 'aria-pressed', k.pedal ? 'true' : 'false');
            setText(c.pedText, tx(k.pedal ? 'kr.pedale_on' : 'kr.pedale_off'));
            var so = L().sourceOf(p);
            c.kbNote.hidden = !(so.kind === 'keyboard' && p.monitor === false);
            var group = shared.filter(function (g) { return g.indexOf(t) >= 0; })[0];
            c.pedNote.hidden = !group;
            if (group) {
                var others = group.filter(function (u) { return u !== t; });
                setText(c.pedNote, tx('kr.pedale_comune', { v: others.map(nameOf).join(', ') }));
                var differ = others.some(function (u) { return view(u).pedal !== k.pedal; });
                c.pedNote.classList.toggle('is-warn', differ);
            }
            [['hl', k.lo], ['hh', k.hi]].forEach(function (h) {
                setAttr(c[h[0]], 'aria-valuenow', String(h[1]));
                setAttr(c[h[0]], 'aria-valuetext', noteName(h[1]));
            });
            drawLane(c, k);
        }

        function drawLane(c, k) {
            var g = layout(k.lo, k.hi, m, body.scrollLeft, body.clientWidth);
            c.fill.style.left = g.a + 'px';
            c.fill.style.width = Math.max(2, g.b - g.a) + 'px';
            c.fill.classList.toggle('is-openl', k.lo === 0);
            c.fill.classList.toggle('is-openr', k.hi === 127);
            var full = k.lo === 0 && k.hi === 127;
            c.grab.style.left = g.hitL + 'px';
            c.grab.style.width = (g.hitR - g.hitL) + 'px';
            c.grab.classList.toggle('is-full', full);
            c.hl.style.left = (g.hitL - 44) + 'px';
            c.hh.style.left = g.hitR + 'px';
            c.hl.classList.toggle('is-pinned', g.pinL);
            c.hh.classList.toggle('is-pinned', g.pinR);
            c.geo = g;
        }

        function renderAll() {
            var now = activeIds();
            if (now.join() !== ids.join()) {
                ids = now;
                now.forEach(function (t) { if (!cards[t]) cards[t] = makeCard(t); });
                Object.keys(cards).forEach(function (t) {
                    if (now.indexOf(+t) < 0) { if (cards[t].el.parentNode) list.removeChild(cards[t].el); delete cards[t]; }
                });
                now.forEach(function (t) { list.appendChild(cards[t].el); });
                if (sp && (now.indexOf(sp.left) < 0 || now.indexOf(sp.right) < 0)) sp = null;
            }
            var parts = now.map(function (t) {
                var p = partOf(t);
                return Object.assign({}, p, { part_id: t });
            });
            var shared = pedalShared(parts, now);
            now.forEach(function (t) {
                renderCard(cards[t], shared);
                cards[t].el.classList.toggle('is-target', t === opts.t);
            });
            splitBtn.disabled = now.length < 2;
            renderSplit();
            paintLit();
        }

        /* ── trascinamento ── */

        function contentX(clientX) { return clientX - body.getBoundingClientRect().left + body.scrollLeft; }

        function startDrag(c, e) {
            var h = e.target.closest('[data-drag]');
            if (!h || drag || (e.button !== undefined && e.button !== 0)) return;
            var which = h.getAttribute('data-drag'), k = view(c.t), x0 = contentX(e.clientX);
            var pinned = which === 'lo' ? c.geo.pinL : c.geo.pinR;
            drag = { c: c, t: c.t, id: e.pointerId, el: h, which: which, k0: { lo: k.lo, hi: k.hi }, x0: x0, cx0: e.clientX, cx: e.clientX,
                pinned: pinned && which !== 'band', grab: x0 - (which === 'lo' ? c.geo.hitL : c.geo.hitR), moved: false, raf: 0 };
            try { h.setPointerCapture(e.pointerId); } catch (err) { /* puntatore gia' sparito */ }
            draft[c.t] = Object.assign({}, draft[c.t], drag.k0);
            h.classList.add('is-drag');
            showBubble();
            h.addEventListener('pointermove', moveDrag);
            h.addEventListener('pointerup', endDrag);
            h.addEventListener('pointercancel', cancelDrag);
            h.addEventListener('lostpointercapture', cancelDrag);
            if (e.pointerType === 'mouse') { e.preventDefault(); h.focus({ preventScroll: true }); }
        }
        function moveDrag(e) {
            if (!drag || e.pointerId !== drag.id) return;
            drag.cx = e.clientX;
            if (Math.abs(e.clientX - drag.cx0) > 3) drag.moved = true;
            if (!drag.raf) drag.raf = root.requestAnimationFrame(frame);
        }
        function frame() {
            if (!drag) return;
            drag.raf = 0;
            if (!drag.moved) return;
            // oltre il bordo visibile la tastiera scorre: cosi' si arriva a 0 e a 127
            var r = body.getBoundingClientRect(), v = 0, dx = drag.cx - drag.cx0;
            if (drag.cx < r.left + EDGE && dx < -4) v = -Math.min(14, 3 + (r.left + EDGE - drag.cx) / 3);
            else if (drag.cx > r.right - EDGE && dx > 4) v = Math.min(14, 3 + (drag.cx - r.right + EDGE) / 3);
            var moved = false;
            if (v) { var before = body.scrollLeft; body.scrollLeft = before + v; moved = body.scrollLeft !== before; }
            var x = contentX(drag.cx), k0 = drag.k0, next;
            if (drag.which === 'band') {
                next = shiftBand(k0.lo, k0.hi, noteFromX(xOf(k0.lo, 'lo', m) + x - drag.x0, 'lo', m) - k0.lo);
                if (k0.hi === 127 && x > drag.x0) next = k0;
            } else {
                var at = drag.pinned ? x - drag.grab : xOf(k0[drag.which], drag.which, m) + x - drag.x0;
                next = setEnd(view(drag.t), drag.which, noteFromX(at, drag.which, m), false);
            }
            draft[drag.t] = Object.assign({}, draft[drag.t], next);
            drawLane(drag.c, view(drag.t));
            var k = view(drag.t);
            setText(drag.c.lo.v, noteName(k.lo));
            setText(drag.c.hi.v, noteName(k.hi));
            showBubble();
            if (moved || v) drag.raf = root.requestAnimationFrame(frame);
        }
        function showBubble() {
            var c = drag.c, k = view(drag.t), b = c.bubble;
            b.hidden = false;
            setText(b, drag.which === 'band' ? rangeText(k) : noteName(k[drag.which]));
            var g = c.geo, at = drag.which === 'lo' ? g.hitL - 22 : drag.which === 'hi' ? g.hitR + 22 : (g.hitL + g.hitR) / 2;
            var half = drag.which === 'band' ? 46 : 24;
            b.style.left = clamp(at, body.scrollLeft + half, body.scrollLeft + body.clientWidth - half) + 'px';
        }
        function stopDrag() {
            var g = drag;
            drag = null;
            if (g.raf) root.cancelAnimationFrame(g.raf);
            g.el.removeEventListener('pointermove', moveDrag);
            g.el.removeEventListener('pointerup', endDrag);
            g.el.removeEventListener('pointercancel', cancelDrag);
            g.el.removeEventListener('lostpointercapture', cancelDrag);
            g.el.classList.remove('is-drag');
            g.c.bubble.hidden = true;
            return g;
        }
        function endDrag(e) {
            if (!drag || e.pointerId !== drag.id) return;
            drag.cx = e.clientX;
            if (drag.raf) root.cancelAnimationFrame(drag.raf);
            frame();
            var g = stopDrag(), k = view(g.t);
            if (k.lo !== g.k0.lo || k.hi !== g.k0.hi) change(g.t, { lo: k.lo, hi: k.hi });
            else { settle(g.t); renderAll(); }
        }
        // il browser si e' preso il gesto (scorrimento verticale): tutto com'era
        function cancelDrag(e) {
            if (!drag || e.pointerId !== drag.id) return;
            var g = stopDrag();
            draft[g.t] = Object.assign({}, draft[g.t], g.k0, dirty[g.t]);
            settle(g.t);
            renderAll();
        }

        /* ── Dividi qui ── */

        function startSplit() {
            if (sp) { sp = null; learn = null; renderAll(); return; }
            if (ids.length < 2) return;
            var i = Math.max(0, ids.indexOf(opts.t));
            if (i === ids.length - 1) i--;
            sp = { left: ids[i], right: ids[i + 1], point: 60, done: false };
            learn = null;
            buildSplit();
            renderAll();
            body.scrollTop = 0;
            reveal(sp.point);
        }
        var spEls = null;
        function buildSplit() {
            splitBar.textContent = '';
            var wrap = mk(d, 'div', 'kr-splitin', splitBar);
            var hint = mk(d, 'p', 'kr-hint', wrap);
            var row = mk(d, 'div', 'kr-ctl', wrap);
            function sel(side) {
                var lab = mk(d, 'label', 'kr-sel', row);
                mk(d, 'span', 'kr-cap', lab, tx(side === 'left' ? 'kr.sinistra' : 'kr.destra'));
                var s = mk(d, 'select', '', lab);
                s.setAttribute('data-side', side);
                s.addEventListener('change', function () {
                    var other = side === 'left' ? 'right' : 'left', old = sp[side];
                    sp[side] = +s.value;
                    if (sp[other] === sp[side]) sp[other] = old;
                    sp.done = false;
                    renderAll();
                });
                return s;
            }
            var left = sel('left'), right = sel('right');
            var pt = mk(d, 'div', 'kr-oct', row);
            var minus = button(d, 'kr-btn', pt, '−');
            minus.setAttribute('aria-label', tx('kr.punto_giu'));
            var pv = mk(d, 'span', 'kr-octv', pt);
            mk(d, 'small', '', pv, tx('kr.punto'));
            var pn = mk(d, 'b', '', pv);
            var plus = button(d, 'kr-btn', pt, '+');
            plus.setAttribute('aria-label', tx('kr.punto_su'));
            var lrn = button(d, 'kr-btn kr-learn', row, tx('kr.impara'));
            var go = button(d, 'kr-btn kr-go', row, tx('kr.applica'));
            var after = mk(d, 'div', 'kr-after', wrap);
            var peds = ['left', 'right'].map(function (side) {
                var line = mk(d, 'div', 'kr-pedline', after);
                var name = mk(d, 'span', 'kr-name', line);
                var b = button(d, 'kr-btn kr-ped', line);
                pedalIcon(d, b);
                var text = mk(d, 'span', '', b);
                b.addEventListener('click', function () { change(sp[side], { pedal: !view(sp[side]).pedal }); });
                return { line: line, name: name, b: b, text: text };
            });
            var warn = mk(d, 'div', 'kr-inwarn', wrap);
            mk(d, 'span', 'kr-note is-warn', warn, tx('kr.ingressi_diversi'));
            var fix = button(d, 'kr-btn', warn, tx('kr.stesso_ingresso'));
            var done = button(d, 'kr-btn kr-done', wrap, tx('kr.annulla'));
            minus.addEventListener('click', function () { setPoint(sp.point - 1); });
            plus.addEventListener('click', function () { setPoint(sp.point + 1); });
            lrn.addEventListener('click', function () { learn = learn && learn.split ? null : { split: true }; renderAll(); });
            go.addEventListener('click', applySplit);
            fix.addEventListener('click', function () {
                var src = partOf(sp.left);
                send(sp.right, { input: Object.assign({}, src.input) });
            });
            done.addEventListener('click', function () { sp = null; learn = null; renderAll(); });
            spEls = { hint: hint, left: left, right: right, pn: pn, lrn: lrn, go: go, after: after, peds: peds, warn: warn, done: done };
        }
        function setPoint(n) {
            if (!sp) return;
            sp.point = clamp(n, 1, 127);
            sp.done = false;
            renderAll();
            reveal(sp.point);
        }
        function applySplit() {
            var keys_ = split({ keys: view(sp.left) }, { keys: view(sp.right) }, sp.point);
            sp.done = true;
            learn = null;
            change(sp.left, keys_.left);
            change(sp.right, keys_.right);
        }
        function renderSplit() {
            splitBar.hidden = !sp;
            mark.hidden = !sp;
            splitBtn.setAttribute('aria-pressed', sp ? 'true' : 'false');
            kbd.classList.toggle('is-picking', !!sp);
            if (!sp) return;
            var s = spEls;
            mark.style.setProperty('--l', span(sp.point)[0]);
            ['left', 'right'].forEach(function (side, i) {
                var sel = s[side];
                var opt = ids.map(function (t) { return t + ':' + nameOf(t) + ' · ' + soundOf(t); }).join('|');
                if (sel.getAttribute('data-opt') !== opt) {
                    sel.setAttribute('data-opt', opt);
                    sel.textContent = '';
                    ids.forEach(function (t) { var o = mk(d, 'option', '', sel, nameOf(t) + ' · ' + soundOf(t)); o.value = t; });
                }
                sel.value = String(sp[side]);
                var pl = s.peds[i], t = sp[side], on = view(t).pedal;
                pl.line.style.setProperty('--kr-c', colorOf(t));
                setText(pl.name, nameOf(t) + ' · ' + tx(side === 'left' ? 'kr.sinistra' : 'kr.destra'));
                setText(pl.text, tx(on ? 'kr.pedale_on' : 'kr.pedale_off'));
                setAttr(pl.b, 'aria-pressed', on ? 'true' : 'false');
                setAttr(pl.b, 'aria-label', tx(on ? 'kr.pedale_on' : 'kr.pedale_off') + ', ' + nameOf(t));
            });
            setText(s.pn, noteName(sp.point));
            var listening = !!learn && !!learn.split;
            setText(s.lrn, listening ? tx('kr.premi') : tx('kr.impara'));
            s.lrn.classList.toggle('is-listen', listening);
            s.lrn.setAttribute('aria-pressed', listening ? 'true' : 'false');
            setText(s.hint, sp.done ? tx('kr.scegli_pedali') : tx('kr.scegli_punto'));
            s.after.hidden = !sp.done;
            s.warn.hidden = sameInput(partOf(sp.left), partOf(sp.right));
            setText(s.done, tx(sp.done ? 'kr.fatto' : 'kr.annulla'));
        }
        kbd.addEventListener('click', function (e) {
            if (!sp) return;
            var r = kbd.getBoundingClientRect();
            setPoint(noteAt((e.clientX - r.left - m.g) / m.w, (e.clientY - r.top) / r.height));
        });

        /* ── tasti suonati ── */

        function paintLit() {
            var lit = {};
            Object.keys(held).forEach(function (n) { held[n].parts.forEach(function (t) { lit[t] = true; }); });
            keys.forEach(function (k, n) {
                var on = !!held[n];
                if (k._on !== on) { k._on = on; k.classList.toggle('is-on', on); }
                var col = on && held[n].parts.length ? colorOf(held[n].parts[0]) : '';
                if (k._col !== col) { k._col = col; k.style.setProperty('--kr-c', col || '#00d4ff'); }
            });
            ids.forEach(function (t) { if (cards[t]) cards[t].el.classList.toggle('is-lit', !!lit[t]); });
        }
        function release(n) {
            var h = held[n];
            if (!h) return;
            root.clearTimeout(h.timer);
            delete held[n];
            paintLit();
        }
        function onPlayed(msg) {
            if (!cur || cur.box !== box || !msg || !Array.isArray(msg.notes)) return;
            msg.notes.forEach(function (ev) {
                var n = ev[0], vel = ev[1], parts = ev[2] || [], h = held[n];
                if (!(n >= 0 && n < 128)) return;
                if (vel > 0) {
                    if (h) root.clearTimeout(h.timer);
                    h = held[n] = { n: h && !h.off ? h.n + 1 : 1, parts: parts, at: Date.now(), off: false, timer: 0 };
                    h.timer = root.setTimeout(function () { release(n); }, STALE_MS);
                    learned(n);
                } else if (h && --h.n <= 0) {
                    h.off = true;
                    root.clearTimeout(h.timer);
                    h.timer = root.setTimeout(function () { release(n); }, Math.max(0, h.at + HOLD_MS - Date.now()));
                }
            });
            paintLit();
        }
        function learned(n) {
            if (!learn) return;
            var l = learn;
            learn = null;
            if (l.split) setPoint(n);
            else change(l.t, setEnd(view(l.t), l.which, n, true));
        }
        function subscribeKeys(on) {
            var s = opts.api.socket ? opts.api.socket() : null;
            if (s && s.connected !== false) s.emit('keys_sub', { on: on });
        }
        function keep() {
            if (!d.hidden) subscribeKeys(true);
            subTimer = root.setTimeout(keep, SUB_MS);
        }

        /* ── misure e scorrimento ── */

        function measure() {
            var vw = body.clientWidth;
            var narrow = vw < 600;
            m.w = narrow ? 26 : Math.max(14, (vw - 2 * G) / 52);      // largo: da A0 a C8; stretto: si scorre
            content.style.setProperty('--w', m.w + 'px');
            content.style.width = (2 * G + WHITES * m.w) + 'px';
            box.style.setProperty('--kr-vw', vw + 'px');
        }
        function reveal(n, which) {
            var vw = body.clientWidth, px = xOf(n, which || 'lo', m);
            var pad = Math.min(100, vw / 3);
            if (px < body.scrollLeft + pad) body.scrollLeft = px - pad;
            else if (px > body.scrollLeft + vw - pad) body.scrollLeft = px - vw + pad;
        }
        function position(t) {
            var vw = body.clientWidth, k = cards[t] ? view(t) : DEFAULT;
            var a = xOf(k.lo, 'lo', m), b = xOf(k.hi, 'hi', m);
            if (vw >= 600) body.scrollLeft = xOf(21, 'lo', m) - G;
            else if (k.lo === 0 && k.hi === 127) body.scrollLeft = xOf(60, 'lo', m) - vw / 2;
            else body.scrollLeft = b - a < vw - 2 * G ? (a + b) / 2 - vw / 2 : a - G;
            if (cards[t]) body.scrollTop = ids.indexOf(t) > 0 ? cards[t].el.offsetTop - top.offsetHeight : 0;
        }
        function drawLanes() { ids.forEach(function (t) { if (cards[t]) drawLane(cards[t], view(t)); }); }
        body.addEventListener('scroll', function () {
            if (!scrollRaf) scrollRaf = root.requestAnimationFrame(function () { scrollRaf = 0; drawLanes(); });
        }, { passive: true });

        /* ── apertura, chiusura ── */

        splitBtn.addEventListener('click', startSplit);
        x.addEventListener('click', function () { close(true); });
        back.addEventListener('click', function () { close(true); });
        function escape() {
            if (learn) { learn = null; renderAll(); }
            else if (sp) { sp = null; renderAll(); }
            else close(true);
        }
        function onKey(e) {
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); escape(); return; }
            if (box.contains(e.target)) e.stopPropagation();           // le scorciatoie delle viste non scattano
        }
        box.addEventListener('keydown', onKey);
        function onDocKey(e) { if (e.key === 'Escape' && !box.contains(e.target)) onKey(e); }
        function onResize() {
            var vw = body.clientWidth, mid = (body.scrollLeft + vw / 2 - m.g) / m.w;
            measure();
            body.scrollLeft = m.g + mid * m.w - body.clientWidth / 2;
            renderAll();
        }
        d.addEventListener('keydown', onDocKey);
        root.addEventListener('resize', onResize);
        var offParts = state.subscribe('parts', function () { if (cur && cur.box === box) renderAll(); });
        var offDaw = state.subscribe('daw', function () { if (cur && cur.box === box) renderAll(); });
        var offPlayed = opts.api.on ? opts.api.on('keys_played', onPlayed) : null;

        cur = { t: opts.t, box: box, back: back, anchor: opts.anchor, cleanup: function () {
            if (drag) stopDrag();
            Object.keys(dirty).forEach(function (t) { flush(+t); });      // frecce non ancora spedite
            Object.keys(held).forEach(function (n) { root.clearTimeout(held[n].timer); });
            held = {};
            root.clearTimeout(subTimer);
            if (scrollRaf) root.cancelAnimationFrame(scrollRaf);
            subscribeKeys(false);
            d.removeEventListener('keydown', onDocKey);
            root.removeEventListener('resize', onResize);
            if (typeof offParts === 'function') offParts();
            if (typeof offDaw === 'function') offDaw();
            if (typeof offPlayed === 'function') offPlayed();
        } };

        measure();
        renderAll();
        measure();                  // con le schede dentro puo' esserci la barra di scorrimento verticale
        position(opts.t);
        renderAll();
        keep();
        root.requestAnimationFrame(function () { box.classList.add('is-in'); back.classList.add('is-in'); });
        var first = cards[opts.t] ? cards[opts.t].lo.b : x;
        first.focus({ preventScroll: true });
    }

    return { DEFAULT: DEFAULT, of: of, isDrum: isDrum, effOctave: effOctave, isDefault: isDefault, label: label, octaveText: octaveText,
        pedalShared: pedalShared, split: split, sameInput: sameInput, WHITES: WHITES, isBlack: isBlack, span: span, noteAt: noteAt,
        noteAtEdge: noteAtEdge, xOf: xOf, noteFromX: noteFromX, shiftBand: shiftBand, setEnd: setEnd, keyStep: keyStep, layout: layout,
        chip: chip, open: open, close: close, isOpen: isOpen };
});
