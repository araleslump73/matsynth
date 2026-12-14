/* MatSynth - fx_chains.js
 * Scheda "Catene" della finestra Collegamenti: ogni sorgente accesa e' una fila di pedali, da sinistra a destra come
 * il suono li attraversa. Niente cavi da tirare: "+" fra due pedali ne aggiunge uno li', tieni premuto (o trascina col
 * mouse) per cambiare l'ordine o portarlo nel cassetto, un tocco apre la sua scheda di lato.
 *
 * Specchio di fx_link.chain_view / drawer: la catena principale di una sorgente si divide in parte privata (solo sua,
 * si cambia) e coda condivisa (effetti a cui arrivano anche altre sorgenti: resta in fondo, non si sposta).
 * Ogni modifica e' una sola richiesta POST /api/fx/chain/<sorgente> {order, out?, insert?}.
 *
 * La parte pura (chainRows, moveIn, insertAt) non tocca DOM/rete ed e' provata con `node --test tests/js`.
 * La parte DOM (render) disegna senza timer: il trascinamento muove solo un fantasma con transform. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.fxChains = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    /* ══════════════════ Parte pura ══════════════════ */

    function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }
    function byId(list) { var m = {}; list.forEach(function (i) { m[i.id] = i; }); return m; }
    function isFxOut(out) { return typeof out === 'string' && out.indexOf('fx:') === 0; }

    function walk(by, start) {
        var path = [], cur = start;
        while (cur && by[cur] && path.indexOf(cur) < 0) {
            path.push(cur);
            cur = isFxOut(by[cur].out) ? by[cur].out.slice(3) : null;
        }
        return path;
    }
    function reached(list, by, src) {
        var seen = {};
        list.forEach(function (i) {
            if (i.mode === 'insert' && (i.sources || []).indexOf(src) >= 0) walk(by, i.id).forEach(function (id) { seen[id] = true; });
        });
        return seen;
    }
    function allSources(list) {
        var s = [];
        list.forEach(function (i) { (i.sources || []).forEach(function (k) { if (s.indexOf(k) < 0) s.push(k); }); });
        return s;
    }
    function pairAt(by, id) {
        var path = walk(by, id), last = by[path[path.length - 1]];
        return last && !isFxOut(last.out) ? last.out : '1,2';
    }

    // Come fx_link.chain_view: {entry, private: [id], shared: [id], extra: [id], pair}
    function chainView(list, src) {
        var by = byId(list);
        var entries = list.filter(function (i) { return i.mode === 'insert' && (i.sources || []).indexOf(src) >= 0; }).map(function (i) { return i.id; });
        if (!entries.length) return { entry: null, private: [], shared: [], extra: [], pair: null };
        var path = walk(by, entries[0]), others = {};
        allSources(list).forEach(function (s) {
            if (s === src) return;
            var r = reached(list, by, s);
            Object.keys(r).forEach(function (k) { others[k] = true; });
        });
        var k = 0;
        while (k < path.length && !others[path[k]]) k++;
        return { entry: entries[0], private: path.slice(0, k), shared: path.slice(k), extra: entries.slice(1), pair: pairAt(by, entries[0]) };
    }

    // Come fx_link.drawer: insert a cui non arriva nessuna sorgente.
    function drawer(list) {
        var by = byId(list), used = {};
        allSources(list).forEach(function (s) { var r = reached(list, by, s); Object.keys(r).forEach(function (k) { used[k] = true; }); });
        return list.filter(function (i) { return i.mode === 'insert' && !used[i.id]; }).map(function (i) { return i.id; });
    }

    // inp: { routes: {src: [coppie]}, fx: {instances}, sources: [{id, label}], on: {motore: true}, jack: {running, outputs} }
    // -> { rows: [{src, label, private, shared, extra, pair, direct, sends: [{id, level}], muted, sendOnly}], drawer: [id], pairs: [coppia] }
    function chainRows(inp) {
        var routes = isObj(inp.routes) ? inp.routes : {};
        var list = isObj(inp.fx) && Array.isArray(inp.fx.instances) ? inp.fx.instances : [];
        var on = isObj(inp.on) ? inp.on : {};
        var srcs = (Array.isArray(inp.sources) ? inp.sources : []).filter(function (s) {
            return s && (s.id === 'fluidsynth' || s.id === 'matape' || on[s.id] === true);
        });
        var sendFx = list.filter(function (i) { return i.mode === 'send'; });
        var rows = srcs.map(function (s) {
            var v = chainView(list, s.id);
            var r = Array.isArray(routes[s.id]) ? routes[s.id] : [];
            var sends = sendFx.map(function (i) { return { id: i.id, level: +((i.sends || {})[s.id]) || 0 }; });
            var anySend = sends.some(function (x) { return x.level > 0; });
            return { src: s.id, label: s.label, private: v.private, shared: v.shared, extra: v.extra, pair: v.pair,
                direct: r.filter(function (p) { return p !== v.pair; }), sends: sends, muted: !r.length && !anySend, sendOnly: !r.length && anySend };
        });
        var jack = isObj(inp.jack) ? inp.jack : null, n = jack && jack.running ? +jack.outputs || 0 : 0, pairs = [];
        for (var a = 1; a < n; a += 2) pairs.push(a + ',' + (a + 1));
        rows.forEach(function (r) { if (r.pair && pairs.indexOf(r.pair) < 0) pairs.push(r.pair); });
        if (!pairs.length) pairs.push('1,2');
        var by = byId(list), reachedBy = {};                 // effetto -> sorgenti che ci arrivano (per "condiviso con")
        allSources(list).forEach(function (s) {
            Object.keys(reached(list, by, s)).forEach(function (k) { (reachedBy[k] = reachedBy[k] || []).push(s); });
        });
        return { rows: rows, drawer: drawer(list), pairs: pairs, reachedBy: reachedBy };
    }

    // Nuovo ordine con `id` spostato in posizione `to` (contata senza di lui).
    function moveIn(order, id, to) {
        var rest = order.filter(function (x) { return x !== id; });
        to = Math.max(0, Math.min(rest.length, to | 0));
        return rest.slice(0, to).concat([id], rest.slice(to));
    }
    function insertAt(order, id, at) { return moveIn(order, id, at); }
    function without(order, id) { return order.filter(function (x) { return x !== id; }); }

    /* ══════════════════ Parte DOM ══════════════════ */

    // Chiavi scritte per esteso: i testi non si compongono a pezzi (cosi' si trovano e si traducono).
    var FACTORY_NAMES = { clean: 'fxp.chain_clean', crunch: 'fxp.chain_crunch', lead: 'fxp.chain_lead', ambient: 'fxp.chain_ambient' };

    /* opts: { doc, h(tag, attrs, text), tx, P (fx_pedals), model (chainRows), list (istanze), ui (stato che resta fra i disegni:
     *   {menu: {kind: 'add'|'chain', src, at}}), sel (id effetto scelto), srcColor(src), fxLabel(inst), sourceLabel(src),
     *   canAdd(type) -> {ok, title}, chains ([{id, name, types, user}] | null), busy,
     *   on: { redraw(), select(id), edit(src, body), place(id, from, to, at), toggle(id, on), send(fxId, src, level, final),
     *         loadChain(src, cid), saveChain(src, name), deleteChain(cid), needChains() } } -> elemento */
    function render(o) {
        var h = o.h, tx = o.tx, P = o.P, doc = o.doc, ui = o.ui, list = o.list, by = byId(list), model = o.model;
        var wrap = h('div', { class: 'fc-wrap' + (o.busy ? ' is-busy' : '') });

        function icon(cls) { return h('i', { class: 'fas ' + cls, 'aria-hidden': 'true' }); }
        function closeMenu() { if (ui.menu) { ui.menu = null; o.on.redraw(); } }
        function openMenu(m) {
            ui.menu = ui.menu && ui.menu.kind === m.kind && ui.menu.src === m.src && ui.menu.at === m.at ? null : m;
            if (ui.menu && ui.menu.kind === 'chain') o.on.needChains();
            o.on.redraw();
        }

        function tile(id, src, idx, shared, lane) {
            var inst = by[id], name = o.fxLabel(inst), color = P.color(inst.type);
            var t = h('div', { class: 'fc-tile' + (inst.on ? ' is-on' : '') + (shared ? ' is-shared' : '') + (o.sel === id ? ' is-sel' : ''),
                style: '--pc:' + color, 'data-fx': id, 'data-idx': String(idx), tabindex: '0', role: 'button',
                'aria-label': name + ', ' + (inst.on ? tx('routing.fx_acceso') : tx('patch.bypass')) + (shared ? ', ' + tx('chains.condiviso_breve') : '') });
            var top = h('div', { class: 'fc-tile-top' });
            top.appendChild(h('span', { class: 'fc-tile-ic' }, ''));
            top.firstChild.appendChild(icon(P.icon(inst.type)));
            var led = h('button', { type: 'button', class: 'fc-led', 'aria-pressed': inst.on ? 'true' : 'false',
                title: tx('chains.accendi', { nome: name }), 'aria-label': tx('chains.accendi', { nome: name }) });
            led.addEventListener('click', function (e) { e.stopPropagation(); o.on.toggle(id, !inst.on); });
            top.appendChild(led);
            t.appendChild(top);
            if (P.isPedal(inst.type) && P.viz) {
                var v = h('div', { class: 'fc-viz', 'aria-hidden': 'true' });
                v.innerHTML = P.viz(inst.type, inst.params);
                t.appendChild(v);
            }
            t.appendChild(h('span', { class: 'fc-tile-name' }, name));
            if (shared) {
                var others = (model.reachedBy[id] || []).filter(function (k) { return k !== src; }).map(o.sourceLabel).join(', ');
                var b = h('span', { class: 'fc-shared', title: tx('chains.condiviso', { nomi: others }) });
                b.appendChild(icon('fa-link'));
                b.appendChild(doc.createTextNode(' ' + others));
                t.appendChild(b);
            }
            if (o.sel === id && !shared && lane) {                 // frecce per chi non vuole trascinare
                var mv = h('div', { class: 'fc-mv' });
                [['fa-chevron-left', -1, 'chains.sposta_sx'], ['fa-chevron-right', 1, 'chains.sposta_dx']].forEach(function (d) {
                    var at = idx + d[1], max = lane.length - 1;
                    var bb = h('button', { type: 'button', title: tx(d[2]), 'aria-label': tx(d[2]) });
                    bb.appendChild(icon(d[0]));
                    if (at < 0 || at > max) bb.disabled = true;
                    bb.addEventListener('click', function (e) { e.stopPropagation(); o.on.place(id, src, src, at); });
                    mv.appendChild(bb);
                });
                t.appendChild(mv);
            }
            if (!shared) dragable(t, id, src);
            t.addEventListener('click', function () { if (!t._dragged) o.on.select(o.sel === id ? null : id); });
            t.addEventListener('keydown', function (e) {
                if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); o.on.select(o.sel === id ? null : id); }
                else if (lane && !shared && e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
                    e.preventDefault();
                    var at = idx + (e.key === 'ArrowLeft' ? -1 : 1);
                    if (at >= 0 && at < lane.length) o.on.place(id, src, src, at);
                }
            });
            return t;
        }

        function plus(src, at, order) {
            var open = ui.menu && ui.menu.kind === 'add' && ui.menu.src === src && ui.menu.at === at;
            var cell = h('div', { class: 'fc-plus-cell' });
            var b = h('button', { type: 'button', class: 'fc-plus' + (open ? ' is-open' : ''), title: tx('chains.aggiungi'), 'aria-label': tx('chains.aggiungi'),
                'aria-expanded': open ? 'true' : 'false' });
            b.appendChild(icon('fa-plus'));
            b.addEventListener('click', function (e) { e.stopPropagation(); openMenu({ kind: 'add', src: src, at: at }); });
            cell.appendChild(b);
            if (open) {
                var pop = h('div', { class: 'fc-pop', role: 'menu' });
                pop.appendChild(h('div', { class: 'fc-pop-t' }, tx('chains.aggiungi_titolo')));
                var grid = h('div', { class: 'fc-pop-grid' });
                P.ORDER.filter(function (t) { return t !== 'rev'; }).forEach(function (type) {
                    var ok = o.canAdd(type);
                    var it = h('button', { type: 'button', role: 'menuitem', class: 'fc-pop-it', style: '--pc:' + P.color(type) });
                    it.appendChild(icon(P.icon(type)));
                    it.appendChild(h('span', {}, type === 'eq' ? 'EQ' : P.baseName(type, tx)));
                    if (!ok.ok) { it.disabled = true; if (ok.title) it.title = ok.title; }
                    it.addEventListener('click', function (e) {
                        e.stopPropagation();
                        ui.menu = null;
                        o.on.edit(src, { order: order, insert: { type: type, at: at } });
                    });
                    grid.appendChild(it);
                });
                pop.appendChild(grid);
                pop.addEventListener('click', function (e) { e.stopPropagation(); });
                cell.appendChild(pop);
            }
            return cell;
        }

        function chainMenu(r) {
            var open = ui.menu && ui.menu.kind === 'chain' && ui.menu.src === r.src;
            var cell = h('div', { class: 'fc-menu-cell' });
            var b = h('button', { type: 'button', class: 'fc-menu-btn' + (open ? ' is-open' : ''), title: tx('chains.menu'), 'aria-label': tx('chains.menu'),
                'aria-expanded': open ? 'true' : 'false' });
            b.appendChild(icon('fa-layer-group'));
            b.addEventListener('click', function (e) { e.stopPropagation(); openMenu({ kind: 'chain', src: r.src }); });
            cell.appendChild(b);
            if (!open) return cell;
            var pop = h('div', { class: 'fc-pop fc-pop-chain', role: 'menu' });
            pop.addEventListener('click', function (e) { e.stopPropagation(); });
            pop.appendChild(h('div', { class: 'fc-pop-t' }, tx('chains.carica')));
            pop.appendChild(h('p', { class: 'fc-pop-hint' }, tx('chains.carica_aiuto')));
            if (!o.chains) pop.appendChild(h('p', { class: 'fc-pop-hint' }, tx('chains.caricamento')));
            (o.chains || []).forEach(function (c) {
                var row = h('div', { class: 'fc-pop-row' });
                var name = c.user ? c.name : FACTORY_NAMES[c.id] ? tx(FACTORY_NAMES[c.id]) : c.id;
                var it = h('button', { type: 'button', role: 'menuitem', class: 'fc-pop-chain-it' });
                var dots = h('span', { class: 'fc-dots', 'aria-hidden': 'true' });
                c.types.forEach(function (t) { dots.appendChild(h('span', { class: 'fc-dot' + (c.on.indexOf(t) >= 0 ? ' is-on' : ''), style: '--pc:' + P.color(t) })); });
                it.appendChild(dots);
                it.appendChild(h('span', { class: 'fc-pop-name' }, name));
                if (c.user) it.appendChild(h('span', { class: 'fc-pop-mine' }, tx('chains.mia')));
                it.addEventListener('click', function () { ui.menu = null; o.on.loadChain(r.src, c.id); });
                row.appendChild(it);
                if (c.user) {
                    var del = h('button', { type: 'button', class: 'fc-pop-del', title: tx('chains.elimina', { nome: name }), 'aria-label': tx('chains.elimina', { nome: name }) });
                    del.appendChild(icon('fa-trash-alt'));
                    del.addEventListener('click', function () { o.on.deleteChain(c.id); });
                    row.appendChild(del);
                }
                pop.appendChild(row);
            });
            var form = h('form', { class: 'fc-save' });
            var inp = h('input', { type: 'text', maxlength: '32', placeholder: tx('chains.nome'), 'aria-label': tx('chains.nome') });
            var sv = h('button', { type: 'submit', class: 'fc-save-btn' });
            sv.appendChild(icon('fa-save'));
            sv.appendChild(doc.createTextNode(' ' + tx('chains.salva')));
            if (!r.private.length) { inp.disabled = true; sv.disabled = true; sv.title = tx('chains.salva_vuota'); }
            form.appendChild(inp);
            form.appendChild(sv);
            form.addEventListener('submit', function (e) {
                e.preventDefault();
                var v = inp.value.replace(/\s+/g, ' ').trim();
                if (v) { ui.menu = null; o.on.saveChain(r.src, v); }
            });
            pop.appendChild(form);
            cell.appendChild(pop);
            return cell;
        }

        function sendBlock(r) {
            if (!r.sends.length) return null;
            var box = h('div', { class: 'fc-sends' });
            r.sends.forEach(function (sd) {
                var inst = by[sd.id], name = o.fxLabel(inst);
                var lab = h('label', { class: 'fc-send' + (sd.level > 0 ? ' is-on' : ''), style: '--pc:' + P.color(inst.type) });
                var head = h('span', { class: 'fc-send-t' });
                head.appendChild(icon(P.icon(inst.type)));
                head.appendChild(doc.createTextNode(' ' + name));
                lab.appendChild(head);
                var val = h('output', { class: 'fc-send-v' }, Math.round(sd.level * 100) + '%');
                var sl = h('input', { type: 'range', min: '0', max: '100', step: '1', value: String(Math.round(sd.level * 100)),
                    'aria-label': tx('chains.send_a', { nome: name }) });
                sl.style.setProperty('--v', Math.round(sd.level * 100) + '%');
                sl.addEventListener('input', function () {
                    val.textContent = sl.value + '%';
                    sl.style.setProperty('--v', sl.value + '%');
                    lab.classList.toggle('is-on', +sl.value > 0);
                    o.on.send(sd.id, r.src, +sl.value / 100, false);
                });
                sl.addEventListener('change', function () { o.on.send(sd.id, r.src, +sl.value / 100, true); });
                lab.appendChild(sl);
                lab.appendChild(val);
                box.appendChild(lab);
            });
            return box;
        }

        function outBlock(r) {
            var box = h('div', { class: 'fc-out' });
            box.appendChild(icon('fa-sign-out-alt'));
            var pair = r.shared.length ? null : r.pair || (r.direct[0] || null);
            if (r.shared.length) {
                var last = by[r.shared[r.shared.length - 1]];
                box.appendChild(h('span', { class: 'fc-out-v', title: tx('chains.uscita_condivisa', { nome: o.fxLabel(by[r.shared[0]]) }) },
                    String(last && !isFxOut(last.out) ? last.out : r.pair || '1,2').replace(',', '–')));
            } else {
                var selEl = h('select', { class: 'fc-out-sel', 'aria-label': tx('chains.uscita_aiuto'), title: tx('chains.uscita_aiuto') });
                if (!pair) selEl.appendChild(h('option', { value: '' }, tx('chains.muta')));
                model.pairs.forEach(function (p) {
                    var op = h('option', { value: p }, p.replace(',', '–'));
                    if (p === pair) op.selected = true;
                    selEl.appendChild(op);
                });
                selEl.addEventListener('change', function () { if (selEl.value) o.on.edit(r.src, { order: r.private, out: selEl.value }); });
                box.appendChild(selEl);
            }
            if (r.direct.length && (r.private.length || r.shared.length)) {
                box.appendChild(h('span', { class: 'fc-out-extra', title: tx('chains.anche_dritta') }, '+ ' + r.direct.map(function (p) { return p.replace(',', '–'); }).join(' ')));
            }
            return box;
        }

        function row(r) {
            var color = o.srcColor(r.src);
            var el = h('section', { class: 'fc-row' + (r.muted ? ' is-muted' : ''), style: '--sc:' + color, 'aria-label': tx('chains.fila', { nome: r.label }) });
            var head = h('div', { class: 'fc-src' });
            head.appendChild(h('span', { class: 'fc-src-dot', 'aria-hidden': 'true' }));
            var nm = h('div', { class: 'fc-src-txt' });
            nm.appendChild(h('strong', {}, r.label));
            nm.appendChild(h('span', {}, r.muted ? tx('chains.muta') : r.sendOnly ? tx('chains.solo_send') :
                r.private.length + r.shared.length === 1 ? tx('chains.un_effetto') :
                r.private.length + r.shared.length ? tx('chains.n_effetti', { n: r.private.length + r.shared.length }) : tx('chains.dritta')));
            head.appendChild(nm);
            if (!r.extra.length) head.appendChild(chainMenu(r));
            el.appendChild(head);
            var lane = h('div', { class: 'fc-lane', 'data-lane': r.src });
            lane.appendChild(h('span', { class: 'fc-jack fc-jack-in', 'aria-hidden': 'true' }));
            if (r.extra.length) {
                r.private.concat(r.shared).forEach(function (id, i) { lane.appendChild(tile(id, r.src, i, true, null)); });
                el.appendChild(lane);
                el.appendChild(h('p', { class: 'fc-warn' }, tx('chains.parallelo')));
                return el;
            }
            lane.appendChild(plus(r.src, 0, r.private));
            r.private.forEach(function (id, i) {
                lane.appendChild(tile(id, r.src, i, false, r.private));
                lane.appendChild(plus(r.src, i + 1, r.private));
            });
            r.shared.forEach(function (id) { lane.appendChild(tile(id, r.src, -1, true, null)); });
            lane.appendChild(h('span', { class: 'fc-jack fc-jack-out', 'aria-hidden': 'true' }));
            lane.appendChild(outBlock(r));
            el.appendChild(lane);
            var sb = sendBlock(r);
            if (sb) el.appendChild(sb);
            return el;
        }

        if (!model.rows.length) wrap.appendChild(h('p', { class: 'ms-note' }, tx('chains.nessuna')));
        model.rows.forEach(function (r) { wrap.appendChild(row(r)); });
        if (model.drawer.length) {
            var dr = h('section', { class: 'fc-row fc-drawer', 'aria-label': tx('chains.cassetto') });
            var dh = h('div', { class: 'fc-src' });
            dh.appendChild(icon('fa-box-open'));
            var dt = h('div', { class: 'fc-src-txt' });
            dt.appendChild(h('strong', {}, tx('chains.cassetto')));
            dt.appendChild(h('span', {}, tx('chains.cassetto_aiuto')));
            dh.appendChild(dt);
            dr.appendChild(dh);
            var dl = h('div', { class: 'fc-lane', 'data-lane': '' });
            model.drawer.forEach(function (id, i) { dl.appendChild(tile(id, null, i, false, null)); });
            dr.appendChild(dl);
            wrap.appendChild(dr);
        }
        wrap.addEventListener('click', function () { closeMenu(); });

        /* Trascinamento: col mouse dopo 6 px, col dito tenendo premuto ~280 ms (cosi' lo scorrimento resta libero).
         * Si muove solo un fantasma (transform); al rilascio una richiesta sola. */
        function dragable(t, id, from) {
            var st = null;
            function laneAt(x, y) {
                var el = doc.elementFromPoint(x, y);
                var lane = el && el.closest ? el.closest('.fc-lane') : null;
                if (!lane) {
                    var rowEl = el && el.closest ? el.closest('.fc-row') : null;
                    lane = rowEl ? rowEl.querySelector('.fc-lane') : null;
                }
                return lane && wrap.contains(lane) ? lane : null;
            }
            function indexIn(lane, x) {
                var tiles = Array.prototype.filter.call(lane.querySelectorAll('.fc-tile'), function (e) {
                    return !e.classList.contains('is-shared') && e !== t;
                });
                var at = 0;
                tiles.forEach(function (e) { var b = e.getBoundingClientRect(); if (x > b.left + b.width / 2) at++; });
                return { at: at, tiles: tiles };
            }
            function mark(lane, x) {
                var old = wrap.querySelector('.fc-mark');
                if (old) old.parentNode.removeChild(old);
                Array.prototype.forEach.call(wrap.querySelectorAll('.fc-lane.is-drop'), function (l) { l.classList.remove('is-drop'); });
                if (!lane) return null;
                lane.classList.add('is-drop');
                var ix = indexIn(lane, x), m = h('span', { class: 'fc-mark', 'aria-hidden': 'true' });
                var before = ix.tiles[ix.at];
                if (before) lane.insertBefore(m, before);
                else {
                    var tail = lane.querySelector('.fc-tile.is-shared, .fc-jack-out');
                    if (tail) lane.insertBefore(m, tail); else lane.appendChild(m);
                }
                return { src: lane.getAttribute('data-lane') || null, at: ix.at };
            }
            function lift(e) {
                st.lifted = true;
                t._dragged = true;
                var b = t.getBoundingClientRect();
                st.dx = st.x0 - b.left; st.dy = st.y0 - b.top;
                st.ghost = t.cloneNode(true);
                st.ghost.classList.add('fc-ghost');
                st.ghost.style.width = b.width + 'px';
                st.ghost.style.height = b.height + 'px';
                doc.body.appendChild(st.ghost);
                t.classList.add('is-lifted');
                wrap.classList.add('is-dragging');
                move(e);
                if (root.navigator && root.navigator.vibrate && st.touch) { try { root.navigator.vibrate(12); } catch (x) { /* niente */ } }
            }
            function move(e) {
                st.lx = e.clientX; st.ly = e.clientY;
                st.ghost.style.transform = 'translate(' + (e.clientX - st.dx) + 'px,' + (e.clientY - st.dy) + 'px) rotate(-2deg) scale(1.05)';
                st.target = mark(laneAt(e.clientX, e.clientY), e.clientX);
            }
            function end(cancel) {
                if (!st) return;
                clearTimeout(st.timer);
                if (st.lifted) {
                    if (st.ghost && st.ghost.parentNode) st.ghost.parentNode.removeChild(st.ghost);
                    t.classList.remove('is-lifted');
                    wrap.classList.remove('is-dragging');
                    var tg = st.target;
                    mark(null);
                    if (!cancel && tg) o.on.place(id, from, tg.src, tg.at);
                    setTimeout(function () { t._dragged = false; }, 0);
                }
                st = null;
            }
            t.addEventListener('pointerdown', function (e) {
                if (e.button !== 0 || (e.target.closest && e.target.closest('button'))) return;
                st = { x0: e.clientX, y0: e.clientY, touch: e.pointerType === 'touch', lifted: false, id: e.pointerId };
                if (st.touch) st.timer = setTimeout(function () { if (st && !st.lifted) { try { t.setPointerCapture(st.id); } catch (x) { /* niente */ } lift({ clientX: st.x0, clientY: st.y0 }); } }, 280);
            });
            t.addEventListener('pointermove', function (e) {
                if (!st || e.pointerId !== st.id) return;
                if (st.lifted) { move(e); return; }
                var far = Math.abs(e.clientX - st.x0) + Math.abs(e.clientY - st.y0) > 8;
                if (st.touch) { if (far) { clearTimeout(st.timer); st = null; } return; }      // scorre: niente trascinamento
                if (far) { try { t.setPointerCapture(e.pointerId); } catch (x) { /* niente */ } lift(e); }
            });
            t.addEventListener('pointerup', function () { end(false); });
            t.addEventListener('pointercancel', function () { end(true); });
            // Col dito, una volta sollevato il pedale la pagina non deve scorrere.
            t.addEventListener('touchmove', function (e) { if (st && st.lifted && e.cancelable) e.preventDefault(); }, { passive: false });
            t.addEventListener('contextmenu', function (e) { if (st) e.preventDefault(); });
        }

        return wrap;
    }

    return { chainRows: chainRows, chainView: chainView, drawer: drawer, moveIn: moveIn, insertAt: insertAt, without: without, render: render };
});
