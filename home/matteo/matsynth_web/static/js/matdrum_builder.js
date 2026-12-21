/* MatSynth - matdrum_builder.js
 * Costruttore di kit della Matdrum: un kit fatto di pezzi presi da kit diversi (il rullante di Pearl, il ride di
 * Zeppelin, la cassa di DRS...). Disegno della batteria (SVG) con i pezzi toccabili: un tocco fa sentire il pezzo (tre
 * forze, anteprima nel daemon senza ricostruire il kit) e apre il selettore del TIPO: i kit sorgente del pezzo, ognuno
 * ascoltabile, con le sue articolazioni (anch'esse ascoltabili, marcate se ricavate per ripiego), livello, intonazione
 * e alleggerimenti per la RAM. In alto: kit da modificare, nome, RAM stimata col suo budget, Prova e Salva.
 * Backend: /api/matdrum/builder (GET, estimate, preview, try, close, save, kits/<id>) in app.py, matdrum_compose.py.
 * Layout: in verticale il selettore sta sotto il disegno, in orizzontale e su PC di lato (CSS, .mdb). Nessun ridisegno
 * continuo: il pezzo si illumina per ~1 s al tocco (animazione CSS di opacity/transform). Parte pura in cima, per node. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.matdrumBuilder = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    // Colori dei kit sorgente (per indice nell'elenco): l'etichetta del pezzo prende il colore del kit da cui viene.
    var KIT_COLORS = ['#ffb347', '#4fc3f7', '#ff6b6b', '#8bd17c', '#c792ea', '#f78fb3', '#ffe066', '#5eead4'];
    function kitColor(index) { return KIT_COLORS[((index % KIT_COLORS.length) + KIT_COLORS.length) % KIT_COLORS.length]; }

    // Disegno: forma di ogni pezzo nel viewBox 1000 x 640 (vista frontale, il batterista dietro la cassa).
    // kind: 'drum' (pelle ellisse + fusto), 'kick' (pelle frontale), 'cym' (piatto), 'hat' (due piatti), 'perc'.
    var SHAPES = {
        crash1: { kind: 'cym', x: 245, y: 118, rx: 125, ry: 24, lx: 245, ly: 62 },
        splash: { kind: 'cym', x: 500, y: 74, rx: 62, ry: 13, lx: 500, ly: 34 },
        crash2: { kind: 'cym', x: 745, y: 112, rx: 128, ry: 25, lx: 745, ly: 56 },
        china: { kind: 'china', x: 935, y: 190, rx: 58, ry: 14, lx: 935, ly: 140 },
        ride: { kind: 'cym', x: 862, y: 292, rx: 116, ry: 26, lx: 880, ly: 362 },
        hihat: { kind: 'hat', x: 112, y: 280, rx: 92, ry: 18, lx: 112, ly: 222 },
        tom1: { kind: 'drum', x: 405, y: 262, rx: 74, ry: 30, h: 58, lx: 405, ly: 206 },
        tom2: { kind: 'drum', x: 598, y: 262, rx: 80, ry: 32, h: 62, lx: 598, ly: 206 },
        snare: { kind: 'drum', x: 268, y: 418, rx: 96, ry: 36, h: 46, lx: 268, ly: 360 },
        floor: { kind: 'drum', x: 738, y: 440, rx: 104, ry: 40, h: 104, lx: 712, ly: 378 },
        kick: { kind: 'kick', x: 500, y: 470, r: 128, lx: 500, ly: 470 },
        perc: { kind: 'perc', x: 104, y: 540, r: 52, lx: 104, ly: 470 }
    };

    // Nome breve del kit per l'etichetta sul disegno (prima parola significativa, al piu' 10 caratteri).
    function shortName(name) {
        var w = String(name || '').split(/\s+/).filter(function (x) { return x && !/^(kit|studio|the)$/i.test(x); });
        var s = !w.length ? String(name || '') : w.length > 1 && /^(black|red|blue|green|white)$/i.test(w[0]) ? w[1] : w[0];
        return s.length > 10 ? s.slice(0, 9) + '…' : s;
    }

    function num(v, dec) { return (Math.round(v * Math.pow(10, dec)) / Math.pow(10, dec)).toFixed(dec).replace('.', ','); }
    function fmtDb(v) { return (v > 0 ? '+' : v < 0 ? '−' : '') + num(Math.abs(v), 1) + ' dB'; }
    function fmtSt(v) { return v === 0 ? '0' : (v > 0 ? '+' : '−') + num(Math.abs(v), 1) + ' st'; }

    // RAM: livello del misuratore. ok sotto il 90% del budget, warn fino al budget, over sopra, block oltre il limite.
    function ramState(est) {
        if (!est) return { level: 'ok', pct: 0, text: '' };
        var level = est.mb > est.hard ? 'block' : est.mb > est.budget ? 'over' : est.mb > est.budget * 0.9 ? 'warn' : 'ok';
        return { level: level, pct: Math.max(0, Math.min(1, est.mb / est.hard)), mark: est.budget / est.hard,
                 text: num(est.mb, 1) + ' / ' + num(est.budget, 0) + ' MB' };
    }

    function clone(o) { return JSON.parse(JSON.stringify(o)); }

    // Cambia il kit sorgente di un pezzo: sostituisce in blocco tutte le sue articolazioni (le note le decide il
    // server); trim, intonazione e alleggerimenti restano quelli scelti dall'utente per quel pezzo.
    function setSource(recipe, slot, kit) {
        var r = clone(recipe);
        r.slots[slot].src = kit;
        return r;
    }
    function setOpt(recipe, slot, key, value) {
        var r = clone(recipe);
        r.slots[slot][key] = value;
        return r;
    }
    function sameRecipe(a, b) { return JSON.stringify(a) === JSON.stringify(b); }

    // Il pezzo nel kit scelto ha articolazioni di ripiego? -> elenco (per il segno sul disegno e nel selettore)
    function fallbacksOf(choices, slot, kit) {
        var c = (choices[slot] || []).filter(function (x) { return x.kit === kit; })[0];
        return c ? c.arts.filter(function (a) { return a.fallback; }) : [];
    }

    // Colore e nome del kit sorgente (dall'elenco dei sorgenti, per indice)
    function sourceInfo(sources, kit) {
        for (var i = 0; i < sources.length; i++) if (sources[i].id === kit) return { name: sources[i].name, color: kitColor(i), index: i };
        return { name: kit, color: '#9aa0ad', index: -1 };
    }

    /* ══════════════════ DOM ══════════════════ */

    var SVGNS = 'http:' + '//www.w3.org/2000/svg';
    var openNow = null;

    // opts: {api, say, errorText, onClose} -> {close}. Un costruttore alla volta.
    function open(opts) {
        if (openNow) return openNow;
        var d = root.document, api = opts.api, dead = false;
        var body = null, recipe = null, saved = null, editId = null, name = '', sel = 'snare', estT = 0, estSeq = 0;
        var trying = false;

        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        function sv(tag, attrs, cls) {
            var n = d.createElementNS(SVGNS, tag);
            Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
            if (cls) n.setAttribute('class', cls);
            return n;
        }
        function icon(name) { var i = el('i', 'fas ' + name); i.setAttribute('aria-hidden', 'true'); return i; }
        function button(cls, label, text, ic) {
            var b = el('button', cls);
            b.type = 'button';
            if (ic) b.appendChild(icon(ic));
            if (text) b.appendChild(el('span', '', text));
            if (label) { b.setAttribute('aria-label', label); b.title = label; }
            return b;
        }
        function fail(r) { if (!dead && opts.say) opts.say(opts.errorText(r), 'error'); }
        function say(t) { if (!dead && opts.say) opts.say(t, 'info'); }

        var box = el('div', 'mdb');
        box.setAttribute('role', 'dialog');
        box.setAttribute('aria-label', tx('matdrum_builder.titolo'));
        d.body.appendChild(box);

        /* ── Barra in alto: chiudi, kit da modificare, nome, RAM, Prova, Salva, altro ── */
        var bar = el('div', 'mdb-bar');
        box.appendChild(bar);
        var closeBtn = button('mdb-btn mdb-close', tx('matdrum_builder.chiudi'), '', 'fa-times');
        closeBtn.addEventListener('click', function () { close(); });
        bar.appendChild(closeBtn);
        bar.appendChild(el('span', 'mdb-title', tx('matdrum_builder.titolo')));
        var kitSel = el('select', 'mdb-select');
        kitSel.setAttribute('aria-label', tx('matdrum_builder.modifica'));
        kitSel.addEventListener('change', function () { load(kitSel.value || null, kitSel.value ? null : kitSel.selectedOptions[0].dataset.src); });
        bar.appendChild(kitSel);
        var nameIn = el('input', 'mdb-name');
        nameIn.type = 'text';
        nameIn.maxLength = 40;
        nameIn.setAttribute('aria-label', tx('matdrum_builder.nome'));
        nameIn.addEventListener('input', function () { name = nameIn.value; paintDirty(); });
        bar.appendChild(nameIn);

        var ram = el('button', 'mdb-ram');
        ram.type = 'button';
        ram.setAttribute('aria-label', tx('matdrum_builder.ram'));
        var ramBar = el('span', 'mdb-ram-bar'), ramFill = el('span', 'mdb-ram-fill'), ramMark = el('span', 'mdb-ram-mark');
        ramBar.appendChild(ramFill); ramBar.appendChild(ramMark);
        var ramTxt = el('span', 'mdb-ram-txt');
        ram.appendChild(el('span', 'mdb-ram-lbl', 'RAM'));
        ram.appendChild(ramBar);
        ram.appendChild(ramTxt);
        ram.addEventListener('click', function () { tips.hidden = !tips.hidden; });
        bar.appendChild(ram);

        var tryBtn = button('mdb-btn mdb-try', tx('matdrum_builder.prova_tip'), tx('matdrum_builder.prova'), 'fa-play');
        tryBtn.addEventListener('click', doTry);
        bar.appendChild(tryBtn);
        var saveBtn = button('mdb-btn mdb-save', tx('matdrum_builder.salva_tip'), tx('matdrum_builder.salva'), 'fa-save');
        saveBtn.addEventListener('click', doSave);
        bar.appendChild(saveBtn);
        var dupBtn = button('mdb-btn mdb-ghost', tx('matdrum_builder.duplica'), '', 'fa-clone');
        dupBtn.addEventListener('click', function () { manage('duplicate'); });
        bar.appendChild(dupBtn);
        var delBtn = button('mdb-btn mdb-ghost mdb-danger', tx('matdrum_builder.elimina'), '', 'fa-trash');
        delBtn.addEventListener('click', function () { manage('delete'); });
        bar.appendChild(delBtn);

        var tips = el('div', 'mdb-tips');
        tips.hidden = true;
        box.appendChild(tips);

        /* ── Corpo: disegno + selettore ── */
        var main = el('div', 'mdb-main');
        box.appendChild(main);
        var stage = el('div', 'mdb-stage');
        main.appendChild(stage);
        var svg = sv('svg', { viewBox: '0 0 1000 640', role: 'group' }, 'mdb-kit');
        svg.setAttribute('aria-label', tx('matdrum_builder.disegno'));
        stage.appendChild(svg);
        var side = el('div', 'mdb-side');
        main.appendChild(side);

        var pieces = {};
        function drawKit() {
            svg.textContent = '';
            // aste e pedale: sotto a tutto, solo decorazione
            var deco = sv('g', { 'aria-hidden': 'true' }, 'mdb-stands');
            [[245, 142, 245, 620], [745, 137, 745, 620], [862, 318, 900, 620], [112, 300, 112, 620], [935, 204, 965, 620],
             [500, 88, 500, 170]].forEach(function (l) {
                deco.appendChild(sv('line', { x1: l[0], y1: l[1], x2: l[2], y2: l[3] }));
            });
            svg.appendChild(deco);
            (body ? body.slots : []).forEach(function (s) { drawPiece(s); });
            paintPieces();
        }
        function drawPiece(s) {
            var sh = SHAPES[s.id];
            if (!sh) return;
            var g = sv('g', { tabindex: '0', role: 'button', 'data-slot': s.id }, 'mdb-pc mdb-k-' + sh.kind);
            g.setAttribute('aria-label', s.name);
            var hit;
            if (sh.kind === 'kick') {
                hit = sv('circle', { cx: sh.x, cy: sh.y, r: sh.r + 10 }, 'mdb-hit');
                g.appendChild(hit);
                g.appendChild(sv('circle', { cx: sh.x, cy: sh.y, r: sh.r }, 'mdb-shell'));
                g.appendChild(sv('circle', { cx: sh.x, cy: sh.y, r: sh.r - 14 }, 'mdb-head'));
                g.appendChild(sv('circle', { cx: sh.x, cy: sh.y, r: sh.r * 0.42 }, 'mdb-port'));
            } else if (sh.kind === 'drum') {
                hit = sv('rect', { x: sh.x - sh.rx - 12, y: sh.y - sh.ry - 14, width: 2 * sh.rx + 24, height: sh.h + 2 * sh.ry + 26, rx: 20 }, 'mdb-hit');
                g.appendChild(hit);
                g.appendChild(sv('path', { d: 'M' + (sh.x - sh.rx) + ',' + sh.y + ' v' + sh.h + ' a' + sh.rx + ',' + sh.ry + ' 0 0,0 ' + (2 * sh.rx) + ',0 v-' + sh.h }, 'mdb-shell'));
                g.appendChild(sv('ellipse', { cx: sh.x, cy: sh.y, rx: sh.rx, ry: sh.ry }, 'mdb-head'));
            } else if (sh.kind === 'perc') {
                hit = sv('circle', { cx: sh.x, cy: sh.y, r: sh.r + 14 }, 'mdb-hit');
                g.appendChild(hit);
                g.appendChild(sv('circle', { cx: sh.x, cy: sh.y, r: sh.r }, 'mdb-shell'));
                g.appendChild(sv('circle', { cx: sh.x, cy: sh.y, r: sh.r - 12 }, 'mdb-head'));
                for (var j = 0; j < 8; j++) {
                    var a = j * Math.PI / 4;
                    g.appendChild(sv('circle', { cx: sh.x + Math.cos(a) * (sh.r - 6), cy: sh.y + Math.sin(a) * (sh.r - 6), r: 7 }, 'mdb-jingle'));
                }
            } else {
                hit = sv('ellipse', { cx: sh.x, cy: sh.y, rx: sh.rx + 14, ry: sh.ry + 30 }, 'mdb-hit');
                g.appendChild(hit);
                if (sh.kind === 'hat') g.appendChild(sv('ellipse', { cx: sh.x, cy: sh.y + 14, rx: sh.rx, ry: sh.ry }, 'mdb-cym mdb-cym-lo'));
                var cy = sv('ellipse', { cx: sh.x, cy: sh.y, rx: sh.rx, ry: sh.ry }, 'mdb-cym');
                g.appendChild(cy);
                if (sh.kind === 'china') g.appendChild(sv('path', { d: 'M' + (sh.x - sh.rx) + ',' + sh.y + ' q-10,-14 -6,-18 M' + (sh.x + sh.rx) + ',' + sh.y + ' q10,-14 6,-18' }, 'mdb-cym-edge'));
                g.appendChild(sv('ellipse', { cx: sh.x, cy: sh.y - 3, rx: Math.max(10, sh.rx * 0.18), ry: Math.max(4, sh.ry * 0.45) }, 'mdb-bell'));
            }
            var lblY = sh.kind === 'kick' ? sh.y + 4 : sh.ly;
            var name = sv('text', { x: sh.lx, y: lblY - 22, 'text-anchor': 'middle' }, 'mdb-lbl');
            name.textContent = s.name;
            var tagG = sv('g', {}, 'mdb-tag');
            var tagR = sv('rect', { x: sh.lx - 58, y: lblY - 10, width: 116, height: 34, rx: 17 });
            var tagT = sv('text', { x: sh.lx, y: lblY + 15, 'text-anchor': 'middle' });
            var warn = sv('text', { x: sh.lx + 68, y: lblY + 15, 'text-anchor': 'middle' }, 'mdb-warn');
            warn.textContent = '!';
            tagG.appendChild(tagR); tagG.appendChild(tagT); tagG.appendChild(warn);
            g.appendChild(name);
            g.appendChild(tagG);
            g.addEventListener('click', function () { pick(s.id, true); });
            g.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(s.id, true); } });
            svg.appendChild(g);
            pieces[s.id] = { g: g, tagR: tagR, tagT: tagT, warn: warn, src: null };
        }
        function paintPieces() {
            if (!body || !recipe) return;
            Object.keys(pieces).forEach(function (id) {
                var p = pieces[id], src = recipe.slots[id].src, info = sourceInfo(body.sources, src);
                p.g.style.setProperty('--kc', info.color);
                p.tagT.textContent = shortName(info.name);
                p.g.classList.toggle('is-sel', id === sel);
                p.g.setAttribute('aria-pressed', id === sel ? 'true' : 'false');
                var fb = fallbacksOf(body.choices, id, src);
                p.warn.style.display = fb.length ? '' : 'none';
                if (p.src && p.src !== src) flash(p.g, 'is-swap', 650);
                p.src = src;
            });
        }
        function flash(node, cls, ms) {
            node.classList.remove(cls);
            void node.getBoundingClientRect();                    // riparte l'animazione
            node.classList.add(cls);
            root.setTimeout(function () { node.classList.remove(cls); }, ms);
        }

        /* ── Anteprima ── */
        function preview(slot, kit, extra) {
            if (pieces[slot]) flash(pieces[slot].g, 'is-hit', 1100);
            var b = { slot: slot, src: kit };
            Object.keys(extra || {}).forEach(function (k) { b[k] = extra[k]; });
            api.request('POST', '/api/matdrum/builder/preview', b).then(function (r) { if (!r.ok) fail(r); });
        }

        function pick(slot, listen) {
            sel = slot;
            paintPieces();
            drawSide();
            if (listen && recipe) preview(slot, recipe.slots[slot].src, { forces: true });
        }

        /* ── Selettore del tipo ── */
        function drawSide() {
            side.textContent = '';
            if (!body || !recipe) return;
            var meta = body.slots.filter(function (s) { return s.id === sel; })[0];
            var o = recipe.slots[sel];
            var head = el('div', 'mdb-side-head');
            head.appendChild(el('h3', 'mdb-side-title', meta.name));
            var auto = (body.auto || {})[sel] || 0;
            head.appendChild(el('span', 'mdb-side-sub', tx('matdrum_builder.scegli_tipo')));
            side.appendChild(head);

            var list = el('div', 'mdb-cards');
            list.setAttribute('role', 'radiogroup');
            list.setAttribute('aria-label', meta.name);
            (body.choices[sel] || []).forEach(function (c) {
                var info = sourceInfo(body.sources, c.kit), on = c.kit === o.src;
                var card = el('div', 'mdb-card' + (on ? ' is-on' : ''));
                card.style.setProperty('--kc', info.color);
                var top = el('div', 'mdb-card-top');
                var choose = el('button', 'mdb-card-pick');
                choose.type = 'button';
                choose.setAttribute('role', 'radio');
                choose.setAttribute('aria-checked', on ? 'true' : 'false');
                choose.appendChild(el('span', 'mdb-chip'));
                choose.appendChild(el('span', 'mdb-card-name', c.name));
                var fb = c.arts.filter(function (a) { return a.fallback; }).length;
                choose.appendChild(el('span', 'mdb-card-meta', num(c.mb, 1) + ' MB' + (fb ? ' · ' + fb + ' ' + tx('matdrum_builder.ripieghi') : '')));
                choose.addEventListener('click', function () {
                    if (recipe.slots[sel].src !== c.kit) { recipe = setSource(recipe, sel, c.kit); changed(); }
                    preview(sel, c.kit, { forces: true });
                    drawSide();
                });
                var play = button('mdb-play', tx('matdrum_builder.ascolta') + ' ' + c.name, '', 'fa-play');
                play.addEventListener('click', function () { preview(sel, c.kit, { forces: true }); });
                top.appendChild(choose);
                top.appendChild(play);
                card.appendChild(top);
                if (on) card.appendChild(artList(c));
                list.appendChild(card);
            });
            side.appendChild(list);
            side.appendChild(controls(o, auto));
        }
        function artList(c) {
            var wrap = el('div', 'mdb-arts');
            c.arts.forEach(function (a) {
                var b = el('button', 'mdb-art' + (a.fallback ? ' is-fb' : ''));
                b.type = 'button';
                b.appendChild(icon('fa-play'));
                b.appendChild(el('span', 'mdb-art-name', a.name));
                if (a.fallback || a.why) b.appendChild(el('span', 'mdb-art-why', (a.fallback ? '⚠ ' : '') + a.why));
                b.setAttribute('aria-label', tx('matdrum_builder.ascolta') + ' ' + a.name + (a.why ? ' (' + a.why + ')' : ''));
                b.addEventListener('click', function () { preview(sel, c.kit, { note: a.note, velocity: 105 }); });
                wrap.appendChild(b);
            });
            if (c.choke && c.arts.length) {
                var ch = el('button', 'mdb-art mdb-choke');
                ch.type = 'button';
                ch.appendChild(icon('fa-hand-paper'));
                ch.appendChild(el('span', 'mdb-art-name', tx('matdrum_builder.choke')));
                ch.appendChild(el('span', 'mdb-art-why', tx('matdrum_builder.choke_tip')));
                ch.addEventListener('click', function () { preview(sel, c.kit, { note: c.arts[0].note, velocity: 115, choke: true }); });
                wrap.appendChild(ch);
            }
            return wrap;
        }
        function slider(label, min, max, step, value, fmt, onSet) {
            var row = el('label', 'mdb-ctl');
            var l = el('span', 'mdb-ctl-lbl', label), v = el('span', 'mdb-ctl-val', fmt(value));
            var r = el('input', 'mdb-range');
            r.type = 'range'; r.min = min; r.max = max; r.step = step; r.value = value;
            r.addEventListener('input', function () { v.textContent = fmt(Number(r.value)); });
            r.addEventListener('change', function () { onSet(Number(r.value)); });
            r.addEventListener('dblclick', function () { r.value = 0; v.textContent = fmt(0); onSet(0); });
            row.appendChild(l); row.appendChild(r); row.appendChild(v);
            return row;
        }
        function seg(label, opts2, value, onSet) {
            var row = el('div', 'mdb-ctl mdb-seg');
            row.appendChild(el('span', 'mdb-ctl-lbl', label));
            var g = el('div', 'mdb-seg-btns');
            g.setAttribute('role', 'group');
            g.setAttribute('aria-label', label);
            opts2.forEach(function (op) {
                var b = el('button', 'mdb-seg-btn', op[1]);
                b.type = 'button';
                b.setAttribute('aria-pressed', op[0] === value ? 'true' : 'false');
                b.addEventListener('click', function () { onSet(op[0]); });
                g.appendChild(b);
            });
            row.appendChild(g);
            return row;
        }
        function controls(o, auto) {
            var box2 = el('div', 'mdb-ctls');
            var trim = slider(tx('matdrum_builder.livello'), -12, 12, 0.5, o.trim_db, fmtDb, function (v) { recipe = setOpt(recipe, sel, 'trim_db', v); changed(); });
            if (auto) trim.appendChild(el('span', 'mdb-auto', tx('matdrum_builder.auto') + ' ' + fmtDb(auto)));
            box2.appendChild(trim);
            box2.appendChild(slider(tx('matdrum_builder.intonazione'), -6, 6, 0.5, o.tune_st, fmtSt, function (v) { recipe = setOpt(recipe, sel, 'tune_st', v); changed(); }));
            var light = el('details', 'mdb-light');
            light.appendChild(el('summary', '', tx('matdrum_builder.alleggerisci')));
            light.open = o.layers !== 'all' || o.rr !== 'all' || o.tail_s !== null || ramState(body.estimate).level !== 'ok';
            light.appendChild(seg(tx('matdrum_builder.strati'), [['all', tx('matdrum_builder.tutti')], ['half', tx('matdrum_builder.meta')]], o.layers,
                function (v) { recipe = setOpt(recipe, sel, 'layers', v); changed(); drawSide(); }));
            light.appendChild(seg(tx('matdrum_builder.giro'), [['all', tx('matdrum_builder.tutti')], [1, tx('matdrum_builder.uno')]], o.rr,
                function (v) { recipe = setOpt(recipe, sel, 'rr', v); changed(); drawSide(); }));
            var meta = body.slots.filter(function (s) { return s.id === sel; })[0];
            if (meta.choke) light.appendChild(seg(tx('matdrum_builder.code'), [[null, tx('matdrum_builder.intere')], [4, '4 s'], [2, '2 s']], o.tail_s,
                function (v) { recipe = setOpt(recipe, sel, 'tail_s', v); changed(); drawSide(); }));
            var mb = (body.estimate && body.estimate.slots || {})[sel];
            if (mb !== undefined) light.appendChild(el('p', 'mdb-light-mb', tx('matdrum_builder.pezzo_occupa') + ' ' + num(mb, 1) + ' MB'));
            box2.appendChild(light);
            return box2;
        }

        /* ── Stima, stato, Prova, Salva ── */
        function paintRam() {
            var e = body && body.estimate, s = ramState(e);
            ram.dataset.level = s.level;
            ramFill.style.transform = 'scaleX(' + s.pct.toFixed(3) + ')';
            ramMark.style.left = ((s.mark || 0) * 100).toFixed(1) + '%';
            ramTxt.textContent = s.text;
            tips.textContent = '';
            var list = (e && e.tips) || [];
            if (s.level === 'ok' || s.level === 'warn') {
                tips.appendChild(el('p', '', tx('matdrum_builder.ram_ok')));
            } else {
                tips.appendChild(el('p', 'mdb-tips-h', s.level === 'block' ? tx('matdrum_builder.ram_block') : tx('matdrum_builder.ram_over')));
                list.forEach(function (t) {
                    var b = button('mdb-tip', '', t.text + ' (−' + num(t.save_mb, 1) + ' MB)', 'fa-feather-alt');
                    b.addEventListener('click', function () {
                        recipe = setOpt(recipe, t.slot, t.change, t.value);
                        changed();
                        pick(t.slot, false);
                    });
                    tips.appendChild(b);
                });
            }
            if (s.level !== 'ok' && s.level !== 'warn' && tips.hidden && !paintRam.shown) { tips.hidden = false; paintRam.shown = true; }
            saveBtn.disabled = s.level === 'block';
            tryBtn.disabled = s.level === 'block' || trying;
        }
        function paintDirty() {
            var dirty = !saved || !sameRecipe(recipe, saved.recipe) || name !== saved.name;
            box.classList.toggle('is-dirty', dirty);
            saveBtn.classList.toggle('is-ready', dirty);
            delBtn.hidden = !editId;
        }
        function changed() {
            paintPieces();
            paintDirty();
            root.clearTimeout(estT);
            estT = root.setTimeout(function () {
                var seq = ++estSeq;
                api.request('POST', '/api/matdrum/builder/estimate', { recipe: recipe }).then(function (r) {
                    if (dead || seq !== estSeq) return;
                    if (!r.ok) { fail(r); return; }
                    body.estimate = r.body.estimate;
                    body.auto = r.body.auto;
                    paintRam();
                    drawSide();
                });
            }, 160);
        }
        function drawKitSel() {
            kitSel.textContent = '';
            var cur = el('optgroup');
            cur.label = tx('matdrum_builder.tuoi_kit');
            (body.composed || []).forEach(function (k) {
                var o = el('option', '', k.name);
                o.value = k.id;
                cur.appendChild(o);
            });
            var fresh = el('optgroup');
            fresh.label = tx('matdrum_builder.nuovo_da');
            body.sources.forEach(function (k) {
                var o = el('option', '', '＋ ' + k.name);
                o.value = '';
                o.dataset.src = k.id;
                fresh.appendChild(o);
            });
            if (cur.children.length) kitSel.appendChild(cur);
            kitSel.appendChild(fresh);
            if (editId) kitSel.value = editId;
            else {
                var base = body.base;
                Array.prototype.forEach.call(fresh.children, function (o) { if (o.dataset.src === base) o.selected = true; });
            }
        }
        function take(b, keepRecipe) {
            body = b;
            if (!keepRecipe) recipe = clone(b.recipe);
            drawKit();
            drawKitSel();
            drawSide();
            paintRam();
            paintDirty();
        }
        function load(kid, fromSrc) {
            var url = '/api/matdrum/builder' + (kid || fromSrc ? '?kit=' + encodeURIComponent(kid || fromSrc) : '');
            api.request('GET', url).then(function (r) {
                if (dead) return;
                if (!r.ok) { fail(r); return; }
                var comp = (r.body.composed || []).filter(function (k) { return k.id === (kid || r.body.kit_id); })[0];
                editId = kid || (!fromSrc && comp ? comp.id : null);
                name = editId && comp ? comp.name : tx('matdrum_builder.nome_nuovo');
                nameIn.value = name;
                saved = editId ? { recipe: clone(r.body.recipe), name: name } : null;
                take(r.body);
            });
        }
        function doTry() {
            trying = true;
            paintRam();
            tryBtn.classList.add('is-busy');
            api.request('POST', '/api/matdrum/builder/try', { recipe: recipe }).then(function (r) {
                trying = false;
                tryBtn.classList.remove('is-busy');
                if (dead) return;
                paintRam();
                if (!r.ok) { fail(r); return; }
                say(tx('matdrum_builder.prova_ok'));
            });
        }
        function doSave() {
            name = (nameIn.value || '').trim();
            if (!name) { nameIn.focus(); say(tx('matdrum_builder.nome_vuoto')); return; }
            saveBtn.classList.add('is-busy');
            api.request('POST', '/api/matdrum/builder/save', { name: name, recipe: recipe, id: editId }).then(function (r) {
                saveBtn.classList.remove('is-busy');
                if (dead) return;
                if (!r.ok) { fail(r); return; }
                editId = r.body.id;
                saved = { recipe: clone(recipe), name: name };
                take(r.body, true);
                say(tx('matdrum_builder.salvato') + ' ' + name);
            });
        }
        function manage(action) {
            if (action === 'delete') {
                if (!editId || (root.confirm && !root.confirm(tx('matdrum_builder.conferma_elimina') + ' ' + name + '?'))) return;
            }
            var src = editId || (recipe && body && body.base);
            if (!src) return;
            var b = { action: action };
            if (action === 'duplicate') b.name = (nameIn.value || name || '').trim() + ' ' + tx('matdrum_builder.copia');
            api.request('POST', '/api/matdrum/builder/kits/' + encodeURIComponent(src), b).then(function (r) {
                if (dead) return;
                if (!r.ok) { fail(r); return; }
                load(r.body.id || null, r.body.id ? null : body.base);
            });
        }

        function onKey(e) { if (e.key === 'Escape') close(); }
        d.addEventListener('keydown', onKey);

        function close() {
            if (dead) return;
            dead = true;
            d.removeEventListener('keydown', onKey);
            root.clearTimeout(estT);
            api.request('POST', '/api/matdrum/builder/close', {}).then(function () { if (opts.onClose) opts.onClose(); });
            box.remove();
            openNow = null;
        }

        load(null, null);
        openNow = { close: close };
        return openNow;
    }

    return {
        open: open, kitColor: kitColor, shortName: shortName, fmtDb: fmtDb, fmtSt: fmtSt, ramState: ramState,
        setSource: setSource, setOpt: setOpt, sameRecipe: sameRecipe, fallbacksOf: fallbacksOf, sourceInfo: sourceInfo,
        SHAPES: SHAPES, KIT_COLORS: KIT_COLORS
    };
});
