/* MatSynth - routing_map.js
 * Pannello "Collegamenti": mappa in sola lettura di tutto il percorso di una nota e del suono.
 *   strumenti MIDI in ingresso -> tracce -> chi suona (FluidSynth, Mug-73, strumenti esterni) -> uscite audio.
 * Un tocco su un nodo apre la schermata dove quel pezzo si cambia (traccia in Suona, MIDI o Audio in Impostazioni).
 *
 * Regole:
 *  - Nessuna richiesta all'avvio della pagina: dispositivi e collegamenti audio si leggono quando il pannello si apre.
 *  - Nessun timer periodico: la mappa si ridisegna sugli eventi di stato (parti, tracce, porte) solo se il pannello e'
 *    aperto e il disegno e' davvero cambiato.
 *  - La parte pura (buildGraph, layout, related) non tocca DOM/rete ed e' provata con `node --test tests/js`. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.routingMap = mod;
        mod.init();
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;
    var api = {};

    /* ══════════════════ Parte pura ══════════════════ */

    var MUG73_ALIAS = 'mug73', ORGAN_ALIAS = 'organ', EPIANO_ALIAS = 'epiano', SOLINA_ALIAS = 'solina';
    var NODE_W = 170, NODE_H = 46, STEP = 58, HEAD = 34, PAD = 20, GAP_MIN = 70;
    var COLS = ['input', 'track', 'dest', 'eq', 'rev', 'out'];

    function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }
    function pairLabel(p) { return String(p).replace(',', '–'); }
    function pairEnd(p) { return +String(p).split(',')[1] || 0; }

    // Traccia in uso (stesso criterio di live.js): senza `track_active` sono tutte attive.
    function trackActive(daw, t) {
        var a = daw && daw.track_active;
        if (!a) return true;
        var v = a[String(t)];
        if (v === undefined) v = a[t];
        return v === undefined ? true : !!v;
    }

    function chText(c) { return c === null || c === undefined ? tx('routing.tutti') : String((c | 0) + 1); }

    // inp: { parts: [part], daw, devices: {alias: {label, input, output}} | null, routes: {fluidsynth:[], mug73:[]} | null,
    //        mug73On, organOn, epianoOn, solinaOn, eq / rev: {enabled, pair, present} | null, jack: {running, outputs} | null, conflicts: [], nameOf(part) }
    // -> { nodes: [{id, col, kind, label, sub, warn, off, open, order}], edges: [{from, to, kind, warn}] }
    function buildGraph(inp) {
        var parts = Array.isArray(inp.parts) ? inp.parts.slice().sort(function (a, b) { return a.part_id - b.part_id; }) : [];
        var devices = isObj(inp.devices) ? inp.devices : null;
        var jack = isObj(inp.jack) ? inp.jack : null;
        var conflicts = Array.isArray(inp.conflicts) ? inp.conflicts : [];
        var nameOf = typeof inp.nameOf === 'function' ? inp.nameOf : function () { return ''; };
        var nodes = [], edges = [], byId = {};

        function node(id, col, kind, label, extra) {
            if (byId[id]) return byId[id];
            var n = { id: id, col: col, kind: kind, label: label, sub: '', warn: false, off: false, open: null, order: nodes.length };
            Object.keys(extra || {}).forEach(function (k) { n[k] = extra[k]; });
            byId[id] = n;
            nodes.push(n);
            return n;
        }
        function edge(from, to, kind, warn) {
            for (var i = 0; i < edges.length; i++) if (edges[i].from === from && edges[i].to === to) { edges[i].warn = edges[i].warn || !!warn; return; }
            edges.push({ from: from, to: to, kind: kind, warn: !!warn });
        }
        function devLabel(alias) { return devices && devices[alias] && devices[alias].label ? devices[alias].label : alias; }
        // Con l'elenco dei dispositivi letto: lo strumento e' "spento" se la sua porta non e' disponibile.
        function devOff(alias, dir) { return !!(devices && devices[alias] && devices[alias][dir] !== 'available'); }

        parts.forEach(function (p) {
            if (!p || !p.input || !p.destination || !trackActive(inp.daw, p.part_id)) return;
            var id = p.part_id;
            var warn = conflicts.some(function (c) { return c && Array.isArray(c.parts) && c.parts.indexOf(id) >= 0; });
            var d = p.destination;
            var tn = node('t' + id, 1, 'track', (id + 1) + ' · ' + (nameOf(p) || tx('routing.parte', { n: id + 1 })),
                { sub: tx('routing.canali', { i: chText(p.input.channel), o: (d.channel | 0) + 1 }), warn: warn, open: { type: 'track', part: id } });

            var alias = p.input.device_alias;
            if (alias) {
                var inN = node('i:' + alias, 0, 'input', devLabel(alias), { off: devOff(alias, 'input'), open: { type: 'settings', section: 'midi' } });
                edge(inN.id, tn.id, 'midi', warn);
            }
            var dn;
            if (d.kind === 'external' && d.device_alias === MUG73_ALIAS) {
                dn = node('d:mug73', 2, 'mug73', 'Mug-73', { off: inp.mug73On === false, open: { type: 'settings', section: 'audio' } });
            } else if (d.kind === 'external' && d.device_alias === EPIANO_ALIAS) {
                dn = node('d:epiano', 2, 'epiano', tx('live.piano_elettrico'), { off: inp.epianoOn === false, open: { type: 'settings', section: 'audio' } });
            } else if (d.kind === 'external' && d.device_alias === SOLINA_ALIAS) {
                dn = node('d:solina', 2, 'solina', 'Solina', { off: inp.solinaOn === false, open: { type: 'settings', section: 'audio' } });
            } else if (d.kind === 'external' && d.device_alias === ORGAN_ALIAS) {
                dn = node('d:organ', 2, 'organ', tx('live.organo'), { off: inp.organOn === false, open: { type: 'settings', section: 'audio' } });
            } else if (d.kind === 'external') {
                dn = node('d:' + d.device_alias, 2, 'ext', devLabel(d.device_alias), { off: devOff(d.device_alias, 'output'), open: { type: 'settings', section: 'midi' } });
            } else {
                dn = node('d:pi', 2, 'pi', 'FluidSynth', { open: { type: 'settings', section: 'audio' } });
            }
            edge(tn.id, dn.id, 'midi', warn);
        });

        // Tracce audio: l'ingresso di registrazione scelto (se c'e') e matape, che le suona sulle sue uscite.
        var au = inp.daw && inp.daw.audio;
        var audio = au && Array.isArray(au.tracks) ? au.tracks : [];
        audio.forEach(function (a) {
            if (!a) return;
            var missing = (a.clips || []).some(function (c) { return c.missing; });
            var tn = node('a' + a.id, 1, 'track', a.name, { sub: au.armed === a.id ? tx('audio.armata') : '', warn: missing, open: { type: 'studio', track: 16 + a.id } });
            if (au.input) {
                var inN = node('i:audio', 0, 'input', tx('audio.ingresso_di_registrazione'), { open: { type: 'settings', section: 'audio' } });
                edge(inN.id, tn.id, 'audio', false);
            }
            var dn = node('d:matape', 2, 'audio', tx('audio.tracce_audio'), { open: { type: 'settings', section: 'audio' } });
            edge(tn.id, dn.id, 'audio', missing);
        });

        // Audio: solo le sorgenti che qualche traccia usa davvero.
        var routes = isObj(inp.routes) ? inp.routes : null;
        if (routes) {
            // Moduli sul percorso del segnale, in ordine di catena: EQ (mateq) poi riverbero (matrev). Le sorgenti su
            // una coppia passano dai moduli di quella coppia; un modulo spento o non nel grafo JACK si salta.
            var mods = [['eq', 'EQ', 3], ['rev', tx('routing.riverbero'), 4]].map(function (m) {
                var cfg = isObj(inp[m[0]]) && inp[m[0]].enabled && /^\d+,\d+$/.test(String(inp[m[0]].pair)) ? inp[m[0]] : null;
                if (cfg && jack && jack.running && !cfg.present) cfg = null;
                return cfg ? { id: 'e:' + m[0], label: m[1], col: m[2], pair: cfg.pair, kind: m[0] } : null;
            }).filter(Boolean);
            [['d:pi', 'fluidsynth'], ['d:mug73', 'mug73'], ['d:organ', 'organ'], ['d:epiano', 'epiano'], ['d:solina', 'solina'], ['d:matape', 'matape']].forEach(function (pair) {
                var src = byId[pair[0]];
                if (!src || src.off) return;
                var list = Array.isArray(routes[pair[1]]) ? routes[pair[1]] : [];
                if (!list.length) { src.warn = true; src.sub = tx('routing.senza_uscita'); return; }
                list.forEach(function (p) {
                    var n = node('o:' + p, 5, 'out', pairLabel(p), { open: { type: 'settings', section: 'audio' }, pair: p });
                    var running = !!(jack && jack.running);
                    if (running && jack.outputs && pairEnd(p) > jack.outputs) { n.off = true; n.sub = tx('routing.non_sulla_scheda'); }
                    else if (!running) n.sub = tx('routing.jack_spento');
                    var chain = mods.filter(function (m) { return m.pair === p; }).map(function (m) {
                        return node(m.id, m.col, m.kind, m.label, { sub: pairLabel(p), open: { type: 'settings', section: 'audio' } });
                    });
                    var prev = src;
                    chain.concat([n]).forEach(function (next) { edge(prev.id, next.id, 'audio', false); prev = next; });
                });
            });
        }
        nodes.forEach(function (n) { if (n.off && !n.sub) n.sub = tx('routing.non_collegato'); });
        return { nodes: nodes, edges: edges };
    }

    // Ordine dentro ogni colonna: per la traccia piu' bassa collegata (meno incroci), le uscite per coppia.
    function sortColumn(list, graph) {
        if (list.length && list[0].kind === 'out') {
            return list.slice().sort(function (a, b) { return (parseInt(a.pair, 10) || 0) - (parseInt(b.pair, 10) || 0); });
        }
        function firstTrack(n) {
            if (n.kind === 'track') return n.order;
            var best = 1e9;
            graph.edges.forEach(function (e) {
                var other = e.from === n.id ? e.to : e.to === n.id ? e.from : null;
                if (!other) return;
                graph.nodes.forEach(function (m) { if (m.id === other && m.kind === 'track' && m.order < best) best = m.order; });
            });
            return best;
        }
        return list.slice().sort(function (a, b) { return firstTrack(a) - firstTrack(b) || a.order - b.order; });
    }

    // Posizioni in coordinate SVG. Colonne vuote non occupano spazio. -> {width, height, cols, nodes, edges}
    function layout(graph) {
        var cols = COLS.map(function (_, c) { return graph.nodes.filter(function (n) { return n.col === c; }); })
            .map(function (list, c) { return { col: c, list: sortColumn(list, graph) }; })
            .filter(function (c) { return c.list.length; });
        var n = cols.length;
        var most = cols.reduce(function (m, c) { return Math.max(m, c.list.length); }, 0);
        var width = Math.max(PAD * 2 + n * NODE_W + Math.max(0, n - 1) * GAP_MIN, 320);
        var height = HEAD + most * STEP + 12;
        var gapX = n > 1 ? (width - PAD * 2 - n * NODE_W) / (n - 1) : 0;
        var pos = {};
        cols.forEach(function (c, ci) {
            var x = PAD + ci * (NODE_W + gapX);
            var y0 = HEAD + (height - HEAD - 12 - c.list.length * STEP) / 2;
            c.x = x;
            c.list.forEach(function (nd, i) { pos[nd.id] = { x: x, y: y0 + i * STEP + (STEP - NODE_H) / 2 - 6, w: NODE_W, h: NODE_H }; });
        });
        var nodes = graph.nodes.filter(function (nd) { return pos[nd.id]; }).map(function (nd) { return Object.assign({}, nd, pos[nd.id]); });
        var edges = graph.edges.map(function (e) {
            var a = pos[e.from], b = pos[e.to];
            var x1 = a.x + a.w, y1 = a.y + a.h / 2, x2 = b.x, y2 = b.y + b.h / 2, mx = (x1 + x2) / 2;
            return Object.assign({}, e, { d: 'M' + x1 + ' ' + y1 + ' C' + mx + ' ' + y1 + ' ' + mx + ' ' + y2 + ' ' + x2 + ' ' + y2 });
        });
        return { width: width, height: height, cols: cols.map(function (c) { return { col: c.col, x: c.x }; }), nodes: nodes, edges: edges };
    }

    // Nodi sul percorso di `id`: a monte (da dove arriva) e a valle (dove va), compreso `id`.
    function related(graph, id) {
        var seen = {};
        seen[id] = true;
        // Due visite separate: a valle (solo archi in avanti) e a monte (solo archi all'indietro). Mescolarle
        // accenderebbe anche i "fratelli" (altre tracce dello stesso ingresso).
        [1, -1].forEach(function (dir) {
            var visited = {};
            visited[id] = true;
            var stack = [id];
            while (stack.length) {
                var cur = stack.pop();
                graph.edges.forEach(function (e) {
                    var from = dir > 0 ? e.from : e.to, to = dir > 0 ? e.to : e.from;
                    if (from === cur && !visited[to]) { visited[to] = true; seen[to] = true; stack.push(to); }
                });
            }
        });
        return seen;
    }

    function signature(g) {
        return JSON.stringify([g.nodes.map(function (n) { return [n.id, n.label, n.sub, n.warn, n.off]; }),
            g.edges.map(function (e) { return [e.from, e.to, e.warn]; })]);
    }

    api.buildGraph = buildGraph;
    api.layout = layout;
    api.related = related;
    api.signature = signature;
    api.trackActive = trackActive;

    /* ══════════════════ Parte DOM (solo in pagina) ══════════════════ */

    api.init = function init() {
        var MS = root.MatSynth, doc = root.document;
        var http = MS.api, state = MS.state;
        var panel = doc.getElementById('ms-panel-routing');
        var body = doc.getElementById('rt-body');
        if (!panel || !body) return;

        // Il parser HTML da' a <svg> il suo spazio dei nomi: lo si legge da li' (niente URL scritto a mano).
        var probe = doc.createElement('div');
        probe.innerHTML = '<svg></svg>';
        var SVG = probe.firstChild.namespaceURI;
        var data = { devices: null, routes: null, mug73On: true, jack: null };
        var gen = 0, lastSig = null, redrawTimer = null, laidOut = null;

        function s(tag, attrs, text) {
            var el = doc.createElementNS(SVG, tag);
            Object.keys(attrs || {}).forEach(function (k) { if (attrs[k] !== null && attrs[k] !== undefined) el.setAttribute(k, attrs[k]); });
            if (text !== undefined) el.textContent = text;
            return el;
        }
        function h(tag, attrs, text) {
            var el = doc.createElement(tag);
            Object.keys(attrs || {}).forEach(function (k) { if (attrs[k] !== null && attrs[k] !== undefined) el.setAttribute(k, attrs[k]); });
            if (text !== undefined) el.textContent = text;
            return el;
        }
        function cut(text, n) { return text.length > n ? text.slice(0, n - 1) + '…' : text; }

        function nameOf(part) {
            var pp = MS.partPanel;
            if (!pp || !pp.soundTitle) return '';
            return pp.soundTitle(part, pp.instruments && pp.instruments.loaded ? pp.instruments.list : null).name || '';
        }

        function graph() {
            var ps = state.get('parts') || {};
            return buildGraph({
                parts: ps.items, daw: state.get('daw'), devices: data.devices, routes: data.routes, mug73On: data.mug73On, organOn: data.organOn, epianoOn: data.epianoOn, solinaOn: data.solinaOn, eq: data.eq, rev: data.rev,
                jack: data.jack, conflicts: ps.conflicts, nameOf: nameOf
            });
        }

        function openTarget(o) {
            if (!o) return;
            if (o.type === 'track') {
                MS.shell.closePanel();
                MS.shell.showView('live');
                if (MS.live && MS.live.selectPart) MS.live.selectPart(o.part);
            } else if (o.type === 'studio') {
                MS.shell.closePanel();
                MS.shell.showView('studio');
                state.setSelection({ kind: 'track', track: o.track });
            } else {
                MS.shell.openPanel('settings', o.section);
            }
        }

        function highlight(map, id) {
            var rel = id ? related(laidOut.graph, id) : null;
            var nodesEls = map.querySelectorAll('[data-node]');
            for (var i = 0; i < nodesEls.length; i++) nodesEls[i].classList.toggle('is-dim', !!rel && !rel[nodesEls[i].getAttribute('data-node')]);
            var edgeEls = map.querySelectorAll('[data-from]');
            for (var j = 0; j < edgeEls.length; j++) {
                var on = !rel || (rel[edgeEls[j].getAttribute('data-from')] && rel[edgeEls[j].getAttribute('data-to')]);
                edgeEls[j].classList.toggle('is-dim', !on);
            }
        }

        function draw(force) {
            var g = graph();
            var sig = signature(g);
            if (!force && sig === lastSig) return;
            lastSig = sig;
            body.textContent = '';
            if (!g.nodes.some(function (n) { return n.col === 1; })) {
                body.appendChild(h('p', { class: 'ms-note' }, tx('routing.nessuna_traccia')));
                return;
            }
            var L = layout(g);
            laidOut = { graph: g };
            var wrap = h('div', { class: 'rt-scroll' });
            var svg = s('svg', { viewBox: '0 0 ' + L.width + ' ' + L.height, width: L.width, height: L.height, class: 'rt-svg', role: 'group', 'aria-label': tx('routing.mappa_aria') });
            var heads = { 0: tx('routing.ingressi'), 1: tx('routing.tracce'), 2: tx('routing.suonano_con'), 3: tx('routing.equalizzatore'), 4: tx('routing.riverbero'), 5: tx('routing.uscite_audio') };
            L.cols.forEach(function (c) { svg.appendChild(s('text', { x: c.x, y: 18, class: 'rt-head' }, heads[c.col])); });
            L.edges.forEach(function (e) {
                svg.appendChild(s('path', { d: e.d, class: 'rt-edge rt-' + e.kind + (e.warn ? ' rt-warn' : ''), 'data-from': e.from, 'data-to': e.to }));
            });
            L.nodes.forEach(function (n) {
                var gEl = s('g', { class: 'rt-node rt-k-' + n.kind + (n.warn ? ' rt-warn' : '') + (n.off ? ' rt-off' : ''), 'data-node': n.id, tabindex: '0', role: 'button',
                    'aria-label': n.label + (n.sub ? ', ' + n.sub : '') + (n.warn ? ', ' + tx('routing.attenzione') : '') });
                gEl.appendChild(s('rect', { x: n.x, y: n.y, width: n.w, height: n.h, rx: 12 }));
                gEl.appendChild(s('text', { x: n.x + 14, y: n.y + (n.sub ? 20 : 28), class: 'rt-label' }, cut(n.label, 20)));
                if (n.sub) gEl.appendChild(s('text', { x: n.x + 14, y: n.y + 36, class: 'rt-sub' }, cut(n.sub, 26)));
                if (n.warn) gEl.appendChild(s('text', { x: n.x + n.w - 14, y: n.y + 28, class: 'rt-flag', 'text-anchor': 'end' }, '⚠'));
                gEl.appendChild(s('title', {}, n.label + (n.sub ? ' · ' + n.sub : '')));
                svg.appendChild(gEl);
            });
            wrap.appendChild(svg);
            body.appendChild(wrap);
            body.appendChild(h('p', { class: 'rt-hint ms-note' }, tx('routing.tocca_un_nodo')));
            var lg = h('div', { class: 'rt-legend' });
            lg.appendChild(h('span', { class: 'rt-lg rt-lg-midi' }, tx('routing.legenda_midi')));
            lg.appendChild(h('span', { class: 'rt-lg rt-lg-audio' }, tx('routing.legenda_audio')));
            lg.appendChild(h('span', { class: 'rt-lg rt-lg-warn' }, tx('routing.attenzione')));
            body.appendChild(lg);

            wrap.addEventListener('pointerover', function (e) { var n = e.target.closest ? e.target.closest('[data-node]') : null; highlight(wrap, n ? n.getAttribute('data-node') : null); });
            wrap.addEventListener('pointerleave', function () { highlight(wrap, null); });
            wrap.addEventListener('focusin', function (e) { var n = e.target.closest ? e.target.closest('[data-node]') : null; highlight(wrap, n ? n.getAttribute('data-node') : null); });
            wrap.addEventListener('focusout', function () { highlight(wrap, null); });
            wrap.addEventListener('click', function (e) {
                var n = e.target.closest ? e.target.closest('[data-node]') : null;
                if (!n) return;
                var id = n.getAttribute('data-node');
                var found = laidOut.graph.nodes.filter(function (x) { return x.id === id; })[0];
                if (found) openTarget(found.open);
            });
            wrap.addEventListener('keydown', function (e) {
                if (e.key !== 'Enter' && e.key !== ' ') return;
                var n = e.target.closest ? e.target.closest('[data-node]') : null;
                if (!n) return;
                e.preventDefault();
                n.dispatchEvent(new root.MouseEvent('click', { bubbles: true }));
            });
        }

        function load() {
            var my = ++gen;
            lastSig = null;
            draw(true);
            http.request('GET', '/api/midi/devices').then(function (r) {
                if (my !== gen || !r.ok || !r.body || !Array.isArray(r.body.devices)) return;
                var map = {};
                r.body.devices.forEach(function (d) {
                    var st = d.status || {};
                    map[d.alias] = { label: d.label || d.alias, input: st.input, output: st.output };
                });
                data.devices = map;
                draw(false);
            });
            http.request('GET', '/api/audio_routes').then(function (r) {
                if (my !== gen || !r.ok || !r.body || !isObj(r.body.routes)) return;
                data.routes = r.body.routes;
                data.mug73On = r.body.mug73 === true;
                data.organOn = r.body.organ === true;
                data.epianoOn = r.body.epiano === true;
                data.solinaOn = r.body.solina === true;
                ['eq', 'rev'].forEach(function (k) {
                    var m = r.body[k];
                    data[k] = isObj(m) ? { enabled: m.enabled === true, pair: m.pair, present: m.present === true } : null;
                });
                data.jack = isObj(r.body.jack) ? { running: r.body.jack.running === true, outputs: +r.body.jack.outputs || 0 } : null;
                draw(false);
            });
        }

        // Ridisegno sugli eventi di stato, solo a pannello aperto; piu' eventi ravvicinati = un disegno.
        function soon() {
            if (panel.hidden) return;
            clearTimeout(redrawTimer);
            redrawTimer = setTimeout(function () { if (!panel.hidden) draw(false); }, 120);
        }
        ['parts', 'daw'].forEach(function (d) { state.subscribe(d, soon); });
        state.subscribe('ports', function () { if (!panel.hidden) load(); });

        var wasVisible = !panel.hidden;
        new root.MutationObserver(function () {
            var visible = !panel.hidden;
            if (visible === wasVisible) return;
            wasVisible = visible;
            if (visible) load();
            else { gen += 1; clearTimeout(redrawTimer); }
        }).observe(panel, { attributes: true, attributeFilter: ['hidden'] });
    };

    return api;
});
