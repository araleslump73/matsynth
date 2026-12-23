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

    var isNode = typeof module === 'object' && module.exports;
    var tx = (isNode ? require('./i18n.js') : root.MatSynth.i18n).t;
    var P = isNode ? require('./fx_pedals.js') : root.MatSynth.fxPedals;
    var api = {};

    /* ══════════════════ Parte pura ══════════════════ */

    var MUG73_ALIAS = 'mug73', ORGAN_ALIAS = 'organ', EPIANO_ALIAS = 'epiano', SOLINA_ALIAS = 'solina', DX7_ALIAS = 'dx7', AMSYNTH_ALIAS = 'amsynth', MATDRUM_ALIAS = 'matdrum';
    var MELLOTRON_ALIAS = 'mellotron';
    var NODE_W = 170, NODE_H = 46, STEP = 58, HEAD = 34, PAD = 20, GAP_MIN = 70;
    var COLS = ['input', 'track', 'dest', 'fx', 'out'];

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

    /* Effetti (matfx), specchio di fx_link.py: dove esce davvero un'istanza accesa (le spente si saltano) e dove va una sorgente. */
    function fxById(list) { var m = {}; list.forEach(function (i) { m[i.id] = i; }); return m; }
    function fxResolve(list, inst) {
        var by = fxById(list), out = inst.out, seen = {};
        seen[inst.id] = true;
        while (typeof out === 'string' && out.indexOf('fx:') === 0) {
            var nx = by[out.slice(3)];
            if (!nx || seen[nx.id]) return { kind: 'pair', v: '1,2' };
            if (nx.on) return { kind: 'fx', v: nx.id };
            seen[nx.id] = true;
            out = nx.out;
        }
        return { kind: 'pair', v: out };
    }
    function fxFinalPair(list, inst) {
        var by = fxById(list), seen = {};
        for (;;) {
            var r = fxResolve(list, inst);
            if (r.kind === 'pair') return r.v;
            inst = by[r.v];
            if (seen[inst.id]) return '1,2';
            seen[inst.id] = true;
        }
    }
    function sourcePlan(src, pairs, list) {
        var direct = pairs.slice(), inserts = [], sends = [];
        if (!direct.length) return { direct: [], inserts: [], sends: [] };
        list.forEach(function (i) {
            if (!i.on) return;
            if (i.mode === 'insert' && (i.sources || []).indexOf(src) >= 0) {
                inserts.push(i.id);
                var at = direct.indexOf(fxFinalPair(list, i));
                if (at >= 0) direct.splice(at, 1);
            } else if (i.mode === 'send' && ((i.sends || {})[src] || 0) > 0) sends.push(i.id);
        });
        return { direct: direct, inserts: inserts, sends: sends };
    }
    function fxLabel(inst, list) {
        if (inst.name) return inst.name;
        var base = inst.type === 'eq' ? 'EQ' : inst.type === 'rev' ? tx('routing.riverbero') : P.baseName(inst.type, tx);
        var same = list.filter(function (i) { return i.type === inst.type; });
        return same.length > 1 ? base + ' ' + String(inst.id).replace(/^\D+/, '') : base;
    }

    // inp: { parts: [part], daw, devices: {alias: {label, input, output}} | null, routes: {fluidsynth:[], mug73:[]} | null,
    //        mug73On, organOn, epianoOn, solinaOn, mellotronOn, dx7On, fx: {instances: [...], present} | null, jack: {running, outputs} | null, conflicts: [], nameOf(part) }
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
        function devOff(alias, dir) { return !!(devices && devices[alias] && devices[alias][dir] !== 'available' && devices[alias][dir] !== 'loading'); }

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
            } else if (d.kind === 'external' && d.device_alias === MELLOTRON_ALIAS) {
                dn = node('d:mellotron', 2, 'mellotron', 'Mellotron', { off: inp.mellotronOn === false, open: { type: 'settings', section: 'audio' } });
            } else if (d.kind === 'external' && d.device_alias === DX7_ALIAS) {
                dn = node('d:dx7', 2, 'dx7', 'DX7', { off: inp.dx7On === false, open: { type: 'settings', section: 'audio' } });
            } else if (d.kind === 'external' && d.device_alias === MATDRUM_ALIAS) {
                dn = node('d:matdrum', 2, 'matdrum', 'Matdrum', { off: inp.matdrumOn === false, open: { type: 'settings', section: 'audio' } });
            } else if (d.kind === 'external' && d.device_alias === AMSYNTH_ALIAS) {
                dn = node('d:amsynth', 2, 'amsynth', 'Amsynth', { off: inp.amsynthOn === false, open: { type: 'settings', section: 'audio' } });
            } else if (d.kind === 'external' && d.device_alias === 'cguitar') {
                dn = node('d:cguitar', 2, 'cguitar', tx('guitar.classica'), { off: inp.cguitarOn === false, open: { type: 'settings', section: 'audio' } });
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

        // Audio: solo le sorgenti che qualche traccia usa davvero. Gli effetti (matfx) si vedono sempre, anche senza
        // collegamenti, perche' da qui si creano e si collegano.
        var routes = isObj(inp.routes) ? inp.routes : null;
        if (routes) {
            var fxList = isObj(inp.fx) && Array.isArray(inp.fx.instances) ? inp.fx.instances : [];
            var fxUp = !(jack && jack.running && isObj(inp.fx) && inp.fx.present === false);       // matfx non nel grafo JACK: si salta
            var eff = fxList.map(function (i) { return Object.assign({}, i, { on: i.on === true && fxUp }); });
            var running = !!(jack && jack.running);
            function outNode(p) {
                var n = node('o:' + p, 4, 'out', pairLabel(p), { open: { type: 'settings', section: 'audio' }, pair: p });
                if (running && jack.outputs && pairEnd(p) > jack.outputs) { n.off = true; n.sub = tx('routing.non_sulla_scheda'); }
                else if (!running) n.sub = tx('routing.jack_spento');
                return n;
            }
            fxList.forEach(function (i, k) {
                var live = eff[k].on;
                node('f:' + i.id, 3, 'fx', fxLabel(i, fxList), {
                    sub: !fxUp ? tx('routing.fx_assente') : !i.on ? tx('routing.fx_spento') : i.mode === 'send' ? tx('routing.fx_send') : tx('routing.fx_insert'),
                    off: !live, fxId: i.id, fxType: i.type, open: { type: 'fx', id: i.id }
                });
            });
            [['d:pi', 'fluidsynth'], ['d:mug73', 'mug73'], ['d:organ', 'organ'], ['d:epiano', 'epiano'], ['d:solina', 'solina'], ['d:mellotron', 'mellotron'], ['d:dx7', 'dx7'], ['d:matdrum', 'matdrum'], ['d:amsynth', 'amsynth'], ['d:cguitar', 'cguitar'], ['d:matape', 'matape']].forEach(function (pair) {
                var src = byId[pair[0]];
                if (!src || src.off) return;
                var list = Array.isArray(routes[pair[1]]) ? routes[pair[1]] : [];
                if (!list.length) { src.warn = true; src.sub = tx('routing.senza_uscita'); return; }
                var plan = sourcePlan(pair[1], list, eff);
                plan.direct.forEach(function (p) { edge(src.id, outNode(p).id, 'audio', false); });
                plan.inserts.forEach(function (id) { edge(src.id, 'f:' + id, 'audio', false); });
                plan.sends.forEach(function (id) { edge(src.id, 'f:' + id, 'send', false); });
            });
            eff.forEach(function (i) {                                   // uscita di ogni effetto acceso: la coppia o il prossimo effetto
                if (!i.on) return;
                var r = fxResolve(eff, i);
                edge('f:' + i.id, r.kind === 'fx' ? 'f:' + r.v : outNode(r.v).id, 'audio', false);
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

    /* Filtro "solo collegati": da `id` si segue il segnale a valle (in avanti) e a monte (all'indietro), separatamente.
     * Restano solo i collegamenti percorsi: il diretto di una sorgente non entra nel filtro di un'uscita che non tocca. */
    function walk(edges, id) {
        var nodes = {}, used = [];
        nodes[id] = true;
        [['from', 'to'], ['to', 'from']].forEach(function (d) {
            var visited = {}, stack = [id];
            visited[id] = true;
            while (stack.length) {
                var cur = stack.pop();
                edges.forEach(function (e, k) {
                    if (e[d[0]] !== cur) return;
                    used[k] = true;
                    var next = e[d[1]];
                    if (!visited[next]) { visited[next] = true; nodes[next] = true; stack.push(next); }
                });
            }
        });
        return { nodes: nodes, edges: edges.filter(function (e, k) { return used[k]; }) };
    }
    function focusGraph(graph, id) {
        var w = walk(graph.edges, id);
        return { nodes: graph.nodes.filter(function (n) { return w.nodes[n.id]; }), edges: w.edges };
    }
    // Patchbay: `id` e' 'src:x', 'fx:x' o una coppia di uscite 'out:1,2'. Della scheda audio restano solo le coppie raggiunte.
    function focusPatch(model, id) {
        var w = walk(model.wires, id), nodes = [];
        model.nodes.forEach(function (n) {
            if (n.kind !== 'sys') { if (w.nodes[n.id]) nodes.push(n); return; }
            var keep = [];
            n.ins.forEach(function (p, i) { if (w.nodes[p]) keep.push(i); });
            function pick(list) { return keep.map(function (i) { return list[i]; }); }
            if (keep.length) nodes.push(Object.assign({}, n, { ins: pick(n.ins), portLabels: pick(n.portLabels), portWarn: pick(n.portWarn) }));
        });
        return { nodes: nodes, wires: w.edges };
    }

    function signature(g) {
        return JSON.stringify([g.nodes.map(function (n) { return [n.id, n.label, n.sub, n.warn, n.off]; }),
            g.edges.map(function (e) { return [e.from, e.to, e.warn]; })]);
    }


    /* ══════════════════ Patchbay audio (come il Graph di qjackctl) ══════════════════
     * Nodi con le loro porte: sorgenti (solo uscita), effetti di matfx (ingresso e uscita), scheda audio (un ingresso per
     * coppia). Un cavo va da un'uscita a un ingresso; il server (POST /api/audio_graph, fx_link.graph_edit) lo traduce
     * in collegamenti JACK ed effetti. Qui: modello dei nodi e dei cavi, disposizione e forma dei cavi. */

    var SRC_COLORS = { fluidsynth: '#29b6f6', mug73: '#ff9f43', organ: '#e8c547', epiano: '#ff6b9d', solina: '#4cd99a', mellotron: '#e8dcc0', dx7: '#3fd0c0', amsynth: '#5b8cff', matdrum: '#ff5a36', matdrum_rev: '#ff8a6b', cguitar: '#e0a95a', matape: '#9aa4b8' };
    var FX_COLORS = P.COLORS;
    var SYS_COLOR = '#8892a6';
    var PB = { W: 200, HEAD: 38, ROW: 28, PAD: 40, GAPX: 120, GAPY: 28, VIZ: 40 };

    function destSort(a, b) {
        var x = parseInt(a, 10) || 0, y = parseInt(b, 10) || 0;
        return x - y || (a.indexOf(',') < 0) - (b.indexOf(',') < 0);
    }

    // inp: { routes, fx: {instances, present}, sources: [{id, label}], trackOutputs: {matape_t0: '1,2'}, on: {mug73, organ, epiano, solina, mellotron, dx7, cguitar}, jack: {running, outputs} }
    // -> { nodes: [{id, kind, label, sub, color, ins: [porta], outs: [porta], portLabels, off, warn, fxId, type}], wires: [{from, to, kind, level, dim, color}] }
    function patchModel(inp) {
        var routes = isObj(inp.routes) ? inp.routes : {};
        var fx = isObj(inp.fx) ? inp.fx : {};
        var list = Array.isArray(fx.instances) ? fx.instances : [];
        var jack = isObj(inp.jack) ? inp.jack : null;
        var running = !!(jack && jack.running);
        var fxUp = !(running && fx.present === false);
        var on = isObj(inp.on) ? inp.on : {};
        var nodes = [], wires = [];
        // FluidSynth e tracce audio ci sono sempre, ma in patchbay compaiono solo se una traccia li usa (`used`) o se un
        // effetto li ha collegati: un progetto nuovo non mostra collegamenti.
        var used = isObj(inp.used) ? inp.used : null;
        function wired(id) {
            return list.some(function (i) { return (i.sources || []).indexOf(id) >= 0 || ((i.sends || {})[id] || 0) > 0; });
        }
        var srcs = (Array.isArray(inp.sources) ? inp.sources : []).filter(function (s) {
            if (!s) return false;
            if (s.id === 'fluidsynth' || s.id === 'matape') return !used || used[s.id] === true || wired(s.id);
            return on[s.id] === true;
        });
        srcs.forEach(function (s) {
            var r = Array.isArray(routes[s.id]) ? routes[s.id] : [];
            var sent = list.some(function (i) { return i.mode === 'send' && ((i.sends || {})[s.id] || 0) > 0; });
            var inner = s.id === 'fluidsynth' && inp.fluidRev > 0;      // riverbero interno: non e' un cavo, si legge sul nodo
            nodes.push({ id: 'src:' + s.id, kind: 'src', key: s.id, label: s.label, color: SRC_COLORS[s.id] || SYS_COLOR,
                sub: (r.length ? tx('patch.sorgente') : sent ? tx('patch.solo_send') : tx('patch.muta')) + (inner ? ' · ' + tx('patch.rev_interno', { pct: Math.round(inp.fluidRev * 100) }) : ''),
                warn: !r.length && !sent,
                ins: s.id === 'matape' ? ['src:matape'] : [], outs: ['src:' + s.id] });
        });
        // Solo le tracce esistenti: gli effetti possono conservare riferimenti a tracce non presenti nel progetto.
        var trackKeys = [], audioByKey = {};
        (Array.isArray(inp.audioTracks) ? inp.audioTracks : []).forEach(function (a) {
            if (a) audioByKey['matape_t' + a.id] = a;
        });
        (Array.isArray(inp.audioIds) ? inp.audioIds : []).forEach(function (id) {   // ogni traccia audio ha il suo nodo, anche senza effetti
            var k = 'matape_t' + id;
            if (/^matape_t\d$/.test(k) && trackKeys.indexOf(k) < 0) trackKeys.push(k);
        });
        trackKeys.sort();
        trackKeys.forEach(function (k) {
            nodes.push({ id: 'src:' + k, kind: 'src', key: k, label: (audioByKey[k] || {}).name || tx('mixer.audio_n', { n: +k.slice(8) + 1 }), color: SRC_COLORS.matape,
                sub: tx('patch.sorgente'), warn: false, ins: [], outs: ['src:' + k] });
        });
        var eff = list.map(function (i) { return Object.assign({}, i, { on: i.on === true && fxUp }); });
        list.forEach(function (i, k) {
            nodes.push({ id: 'fx:' + i.id, kind: 'fx', type: i.type, fxId: i.id, label: fxLabel(i, list), color: FX_COLORS[i.type] || SYS_COLOR,
                sub: (i.mode === 'send' ? tx('patch.send') : tx('patch.insert')) + ' · ' + (!fxUp ? tx('routing.fx_assente') : i.on ? tx('routing.fx_acceso') : tx('patch.bypass')),
                off: !eff[k].on, params: i.params, ins: ['fx:' + i.id], outs: ['fx:' + i.id] });
        });
        // Scheda audio: le coppie che ha davvero, piu' quelle usate (anche se mancano: si vedono in avviso).
        var n = running && jack.outputs ? +jack.outputs : 0, dests = [], seen = {};
        var trackOutputs = isObj(inp.trackOutputs) ? inp.trackOutputs : {};
        function addDest(d) { if (typeof d === 'string' && d && !seen[d]) { seen[d] = true; dests.push(d); } }
        for (var a = 1; a < n; a += 2) addDest(a + ',' + (a + 1));
        Object.keys(routes).forEach(function (k) { (Array.isArray(routes[k]) ? routes[k] : []).forEach(addDest); });
        Object.keys(trackOutputs).forEach(function (k) { addDest(trackOutputs[k]); });
        list.forEach(function (i) { if (i.out && i.out.indexOf('fx:') !== 0) addDest(i.out); });
        if (!dests.length) addDest('1,2');
        dests.sort(destSort);
        nodes.push({ id: 'sys', kind: 'sys', label: tx('patch.scheda'), color: SYS_COLOR,
            sub: running ? tx('patch.uscite_n', { n: n }) : tx('routing.jack_spento'), off: !running,
            ins: dests.map(function (d) { return 'out:' + d; }), outs: [],
            portLabels: dests.map(function (d) { return d.indexOf(',') < 0 ? d + ' mono' : pairLabel(d); }),
            portWarn: dests.map(function (d) { return running && pairEnd(d.indexOf(',') < 0 ? d + ',' + d : d) > n; }) });

        srcs.forEach(function (s) {
            var r = Array.isArray(routes[s.id]) ? routes[s.id] : [];
            if (!r.length) return;
            var color = SRC_COLORS[s.id] || SYS_COLOR;
            sourcePlan(s.id, r, eff).direct.forEach(function (p) { wires.push({ from: 'src:' + s.id, to: 'out:' + p, kind: 'audio', color: color, dim: false }); });
            eff.forEach(function (i) {
                if (i.mode === 'insert' && (i.sources || []).indexOf(s.id) >= 0) wires.push({ from: 'src:' + s.id, to: 'fx:' + i.id, kind: 'audio', color: color, dim: !i.on });
                else if (i.mode === 'send' && ((i.sends || {})[s.id] || 0) > 0) wires.push({ from: 'src:' + s.id, to: 'fx:' + i.id, kind: 'send', level: i.sends[s.id], color: color, dim: !i.on });
            });
        });
        var tapeOut = Array.isArray(routes.matape) ? routes.matape : [];
        trackKeys.forEach(function (k) {
            var output = trackOutputs[k];
            var track = audioByKey[k] || {}, sends = isObj(track.sends) ? track.sends : {};
            eff.forEach(function (i) {
                if (i.mode === 'send' && +sends[i.id] > 0) wires.push({ from: 'src:' + k, to: 'fx:' + i.id,
                    kind: 'send', level: +sends[i.id], color: SRC_COLORS.matape, dim: !i.on });
            });
            var ownInsert = eff.some(function (i) { return i.mode === 'insert' && (i.sources || []).indexOf(k) >= 0; });
            if (ownInsert) {
                var active = false;
                eff.forEach(function (i) {
                    if (i.mode === 'insert' && (i.sources || []).indexOf(k) >= 0) {
                        wires.push({ from: 'src:' + k, to: 'fx:' + i.id, kind: 'audio', color: SRC_COLORS.matape, dim: !i.on });
                        if (i.on || fxResolve(eff, i).kind === 'fx') active = true;
                    }
                });
                if (!active) (output ? [output] : tapeOut).forEach(function (p) {
                    wires.push({ from: 'src:' + k, to: 'out:' + p, kind: output ? 'audio' : 'fallback', color: SRC_COLORS.matape, dim: false });
                });
                return;
            }
            if (typeof output === 'string' && output) {
                wires.push({ from: 'src:' + k, to: 'out:' + output, kind: 'audio', color: SRC_COLORS.matape, dim: false });
                return;
            }
            // Il mix e' interno a matape, non un collegamento JACK modificabile.
            if (srcs.some(function (s) { return s.id === 'matape'; }))
                wires.push({ from: 'src:' + k, to: 'src:matape', kind: 'mix', color: SRC_COLORS.matape, dim: false });
        });
        eff.forEach(function (i) {
            var to = typeof i.out === 'string' && i.out.indexOf('fx:') === 0 ? i.out : 'out:' + i.out;
            wires.push({ from: 'fx:' + i.id, to: to, kind: 'audio', color: FX_COLORS[i.type] || SYS_COLOR, dim: !i.on });
        });
        return { nodes: nodes, wires: wires };
    }

    function nodeHeight(n) {
        var rows = Math.max(n.ins.length, n.outs.length, 1);
        return PB.HEAD + rows * PB.ROW + (n.kind === 'fx' ? PB.VIZ : 0) + (n.kind === 'src' ? 2 : 10);
    }
    // Centro di una porta: `dir` 'in' (lato sinistro) o 'out' (destro), `idx` = riga.
    function portXY(n, dir, idx) {
        return { x: dir === 'in' ? n.x : n.x + PB.W, y: n.y + PB.HEAD + idx * PB.ROW + PB.ROW / 2 };
    }
    function wirePath(x1, y1, x2, y2) {
        var dx = Math.max(60, Math.abs(x2 - x1) * 0.5);
        return 'M' + x1.toFixed(1) + ' ' + y1.toFixed(1) + ' C' + (x1 + dx).toFixed(1) + ' ' + y1.toFixed(1) + ' ' + (x2 - dx).toFixed(1) + ' ' +
            y2.toFixed(1) + ' ' + x2.toFixed(1) + ' ' + y2.toFixed(1);
    }

    // Posizioni: quelle salvate (trascinate) o, per i nodi nuovi, colonne sorgenti -> effetti (chi alimenta un altro
    // effetto piu' a sinistra) -> scheda audio. -> { nodes: [nodo + x, y, h], width, height }
    function layoutPatch(model, saved) {
        saved = isObj(saved) ? saved : {};
        var next = {};
        model.wires.forEach(function (w) { if (w.from.indexOf('fx:') === 0 && w.to.indexOf('fx:') === 0) next[w.from] = w.to; });
        function depth(id) { var d = 0, cur = id; while (next[cur] && d < 10) { cur = next[cur]; d++; } return d; }
        var maxD = 0;
        model.nodes.forEach(function (n) { if (n.kind === 'fx') maxD = Math.max(maxD, depth(n.id)); });
        var hasFx = model.nodes.some(function (n) { return n.kind === 'fx'; });
        var hasMix = model.nodes.some(function (n) { return n.id === 'src:matape'; });
        function col(n) {
            if (n.kind === 'src') return n.id === 'src:matape' ? 1 : 0;
            return n.kind === 'fx' ? 1 + (hasMix ? 1 : 0) + maxD - depth(n.id) : hasFx ? maxD + 2 + (hasMix ? 1 : 0) : 1 + (hasMix ? 1 : 0);
        }
        var cols = {};
        model.nodes.forEach(function (n) { var c = col(n); (cols[c] = cols[c] || []).push(n); });
        var heights = {}, tallest = 0;
        Object.keys(cols).forEach(function (c) {
            heights[c] = cols[c].reduce(function (s, n) { return s + nodeHeight(n) + PB.GAPY; }, -PB.GAPY);
            tallest = Math.max(tallest, heights[c]);
        });
        var out = [];
        Object.keys(cols).forEach(function (c) {
            var y = PB.PAD + (tallest - heights[c]) / 2;
            cols[c].forEach(function (n) {
                var h = nodeHeight(n), p = saved[n.id];
                var at = isObj(p) && isFinite(p.x) && isFinite(p.y) ? { x: Math.max(0, +p.x), y: Math.max(0, +p.y) } : { x: PB.PAD + (+c) * (PB.W + PB.GAPX), y: y };
                out.push(Object.assign({}, n, { x: at.x, y: at.y, h: h }));
                y += h + PB.GAPY;
            });
        });
        var order = {};
        model.nodes.forEach(function (n, i) { order[n.id] = i; });
        out.sort(function (a, b) { return order[a.id] - order[b.id]; });
        var width = 640, height = 360;
        out.forEach(function (n) { width = Math.max(width, n.x + PB.W + PB.PAD); height = Math.max(height, n.y + n.h + PB.PAD); });
        return { nodes: out, width: width, height: height };
    }

    api.patchModel = patchModel;
    api.focusPatch = focusPatch;
    api.focusGraph = focusGraph;
    api.layoutPatch = layoutPatch;
    api.portXY = portXY;
    api.wirePath = wirePath;
    api.nodeHeight = nodeHeight;
    api.PB = PB;

    api.buildGraph = buildGraph;
    api.fxResolve = fxResolve;
    api.fxFinalPair = fxFinalPair;
    api.sourcePlan = sourcePlan;
    api.fxLabel = fxLabel;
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
        var goSuona = doc.getElementById('rt-go-suona');
        if (goSuona) goSuona.addEventListener('click', function () { if (MS.shell && MS.shell.showPage) MS.shell.showPage('suona'); });   // la pagina Collegamenti si lascia passando a Suona

        // Il parser HTML da' a <svg> il suo spazio dei nomi: lo si legge da li' (niente URL scritto a mano).
        var probe = doc.createElement('div');
        probe.innerHTML = '<svg></svg>';
        var SVG = probe.firstChild.namespaceURI;
        var data = { devices: null, routes: null, mug73On: true, jack: null, fx: null, sources: [], running: [] };
        var gen = 0, lastSig = null, redrawTimer = null, laidOut = null, note = null;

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
                parts: ps.items, daw: state.get('daw'), devices: data.devices, routes: data.routes, mug73On: data.mug73On, organOn: data.organOn, epianoOn: data.epianoOn, solinaOn: data.solinaOn, mellotronOn: data.mellotronOn, dx7On: data.dx7On, amsynthOn: data.amsynthOn, matdrumOn: data.matdrumOn,
                cguitarOn: data.cguitarOn, fx: data.fx,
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

        /* ── Effetti e patchbay ── */
        var TAB_KEY = 'matsynth.routing.tab', POS_KEY = 'matsynth.patchbay.pos', ZOOM_KEY = 'matsynth.patchbay.zoom';
        var ZMIN = 0.4, ZMAX = 2;
        var focus = null, focusPos = {}, focusAnim = false;          // filtro "solo collegati" (non si salva)
        var tab = 'patch', sel = null, armedPort = null, posSaved = {}, patchEls = null, inspSig = null, card = null, zoom = 1;
        var inspMin = false;                                    // dettaglio ridotto alla riga del titolo (foglio in verticale)
        // Dettaglio spostato o ridimensionato a mano (schermo largo): { x, y, w, h } in px dentro .pb-work, null = posto
        // normale in alto a destra. Si ricorda fra un disegno e l'altro e fra le aperture; doppio tocco sul titolo = torna a posto.
        var INSP_KEY = 'matsynth.patchbay.insp', inspGeom = null;
        try { inspGeom = JSON.parse(root.localStorage.getItem(INSP_KEY) || 'null'); } catch (e) { inspGeom = null; }
        if (!inspGeom || !(inspGeom.w > 0 && inspGeom.h > 0)) inspGeom = null;
        // Vista della patchbay (scorrimento del grafo e del riquadro di dettaglio) tenuta fra un disegno e l'altro:
        // scegliere un nodo o girare una manopola non sposta piu' quello che si sta guardando.
        var view = null, revealSel = false;
        try {
            tab = root.localStorage.getItem(TAB_KEY) === 'map' ? 'map' : 'patch';   // una scheda 'chains' salvata vecchia ricade su Patchbay
            posSaved = JSON.parse(root.localStorage.getItem(POS_KEY) || '{}') || {};
            zoom = clampZoom(+root.localStorage.getItem(ZOOM_KEY) || 1);
        } catch (e) { /* storage bloccato */ }
        function clampZoom(z) { return Math.min(ZMAX, Math.max(ZMIN, isFinite(z) && z > 0 ? z : 1)); }
        function saveZoom() { try { root.localStorage.setItem(ZOOM_KEY, String(Math.round(zoom * 100) / 100)); } catch (e) { /* niente */ } }
        function savePos() { try { root.localStorage.setItem(POS_KEY, JSON.stringify(posSaved)); } catch (e) { /* resta per questa volta */ } }
        function fxList() { return data.fx && Array.isArray(data.fx.instances) ? data.fx.instances : []; }
        function fxInst(id) { return fxList().filter(function (i) { return i.id === id; })[0] || null; }
        function setFocus(id) {
            focus = id;
            focusPos = {};                                   // posizioni del filtro: quelle salvate non si toccano
            focusAnim = true;
            if (patchEls) { patchEls.stage.scrollLeft = 0; patchEls.stage.scrollTop = 0; }
            draw(true);
        }
        function errText(r) { return MS.partPanel && MS.partPanel.errorText ? MS.partPanel.errorText(r) : tx('routing.errore'); }
        function changed() { doc.dispatchEvent(new root.CustomEvent('matsynth:fxchange')); }
        function absorb(b) {                                 // corpo di _routes_body (audio_routes, audio_graph)
            if (!b) return;
            if (isObj(b.routes)) data.routes = b.routes;
            if (isObj(b.fx) && Array.isArray(b.fx.instances)) data.fx = b.fx;
            if (Array.isArray(b.sources)) data.sources = b.sources;
            if (Array.isArray(b.running)) data.running = b.running;
            if (isObj(b.jack)) data.jack = { running: b.jack.running === true, outputs: +b.jack.outputs || 0 };
            ['mug73', 'organ', 'epiano', 'solina', 'mellotron', 'dx7', 'matdrum', 'amsynth', 'cguitar'].forEach(function (k) { if (typeof b[k] === 'boolean') data[k + 'On'] = b[k]; });
        }
        function refreshStatus() {
            var my = gen;
            http.request('GET', '/api/audio_routes').then(function (r) {
                if (my !== gen || !r.ok || !r.body) return;
                absorb(r.body);
                draw(false);
            });
        }
        function fail(r) { note = { text: tx('routing.fx_errore') + errText(r), kind: 'error' }; draw(true); }
        function edit(op, from, to) {
            return http.request('POST', '/api/audio_graph', { op: op, from: from, to: to }).then(function (r) {
                if (!r.ok) { fail(r); return r; }
                note = r.body && r.body.message ? { text: r.body.message, kind: 'info' } : null;
                absorb(r.body);
                if (op === 'disconnect' && sel && sel.kind === 'wire') sel = null;
                draw(true);
                changed();
                return r;
            });
        }
        // POST /api/fx/<id>: la risposta porta le istanze aggiornate; `quiet` = trascinamento, niente ridisegno
        function fxPost(id, body, quiet) {
            return http.request('POST', '/api/fx/' + id, body).then(function (r) {
                if (!r.ok) { fail(r); return r; }
                if (!quiet && r.body && Array.isArray(r.body.instances)) { data.fx.instances = r.body.instances; note = null; draw(true); refreshStatus(); changed(); }
                return r;
            });
        }
        function addFx(type) {
            focus = null;                                    // il nuovo effetto potrebbe non essere nel filtro
            http.request('POST', '/api/fx', { type: type, mode: type === 'rev' ? 'send' : 'insert' }).then(function (r) {
                if (!r.ok) { fail(r); return; }
                note = null;
                data.fx.instances = r.body.instances;
                if (r.body.added) sel = { kind: 'fx', id: r.body.added };
                draw(true);
                refreshStatus();
                changed();
            });
        }
        // "Catena chitarra": un menu con le catene pronte (fx_presets.CHAINS), una richiesta sola.
        function chainMenu() {
            var wrap = h('span', { class: 'pb-chain' });
            var btn = h('button', { type: 'button', class: 'pb-btn pb-btn-chain', 'aria-haspopup': 'true', 'aria-expanded': 'false', title: tx('fxp.catena_aiuto') });
            btn.appendChild(h('i', { class: 'fas fa-guitar', 'aria-hidden': 'true' }));
            btn.appendChild(doc.createTextNode(' ' + tx('fxp.catena')));
            var menu = h('div', { class: 'pb-chain-menu', role: 'menu', hidden: 'hidden' });
            [['clean', tx('fxp.chain_clean')], ['crunch', tx('fxp.chain_crunch')], ['lead', tx('fxp.chain_lead')], ['ambient', tx('fxp.chain_ambient')]].forEach(function (c) {
                var it = h('button', { type: 'button', class: 'pb-chain-it', role: 'menuitem' }, c[1]);
                it.addEventListener('click', function () {
                    menu.hidden = true;
                    focus = null;
                    btn.setAttribute('aria-expanded', 'false');
                    http.request('POST', '/api/fx/chain', { chain: c[0] }).then(function (r) {
                        if (!r.ok) { fail(r); return; }
                        note = { text: tx('fxp.chain_creata', { n: (r.body.added || []).length }), kind: 'info' };
                        if (r.body.fx && Array.isArray(r.body.fx.instances)) data.fx.instances = r.body.fx.instances;
                        if (r.body.routes) data.routes = r.body.routes;
                        draw(true);
                        refreshStatus();
                        changed();
                    });
                });
                menu.appendChild(it);
            });
            btn.addEventListener('click', function () { menu.hidden = !menu.hidden; btn.setAttribute('aria-expanded', menu.hidden ? 'false' : 'true'); });
            wrap.appendChild(btn);
            wrap.appendChild(menu);
            return wrap;
        }
        function removeFx(id) {
            http.request('DELETE', '/api/fx/' + id).then(function (r) {
                if (!r.ok) { fail(r); return; }
                note = null;
                data.fx.instances = r.body.instances;
                delete posSaved['fx:' + id];
                savePos();
                sel = null;
                draw(true);
                refreshStatus();
                changed();
            });
        }

        function patchInput() {
            var on = {};                                        // in patchbay solo i motori accesi (engines.py)
            data.running.forEach(function (k) { on[k] = true; });
            var ps = state.get('parts') || {}, daw = state.get('daw') || {}, used = { fluidsynth: false, matape: !!(daw.audio && daw.audio.tracks && daw.audio.tracks.length) };
            var fluidRev = 0;                                   // riverbero interno di FluidSynth: CC91 piu' alto fra le parti in uso
            (ps.items || []).forEach(function (p) {
                if (p && p.destination && p.destination.kind === 'internal' && trackActive(daw, p.part_id)) {
                    used.fluidsynth = true;
                    var cc = +(p.cc && (p.cc[91] !== undefined ? p.cc[91] : p.cc['91']));
                    if (cc > 0) fluidRev = Math.max(fluidRev, Math.min(1, cc / 127));
                }
            });
            var audio = ((daw.audio && daw.audio.tracks) || []).map(function (a) {
                return { id: a.id, name: a.name, sends: a.sends, output: a.output };
            }), trackOutputs = {};
            audio.forEach(function (a) { if (a && typeof a.output === 'string') trackOutputs['matape_t' + a.id] = a.output; });
            return { routes: data.routes, fx: data.fx, sources: data.sources, jack: data.jack, on: on, used: used, fluidRev: fluidRev,
                audioIds: audio.map(function (a) { return a.id; }), audioTracks: audio, trackOutputs: trackOutputs };
        }
        function nodeName(id) {
            var m = patchEls && patchEls.byId[id.indexOf('out:') === 0 ? 'sys' : id];
            if (!m) return id;
            if (id.indexOf('out:') === 0) return m.label + ' ' + m.portLabels[m.ins.indexOf(id)];
            return m.label;
        }

        // Carico DSP di JACK (jack_cpu_load, tutto il sistema audio) riportato da matfx: arriva col giro dei misuratori
        // (api.sysWatch, lo stesso dell'indicatore nella barra alta) solo a pannello visibile. Se il carico e' spento in
        // Impostazioni il Pi non lo manda e qui non compare.
        var cpuEl = null, cpuStopWatch = null, cpuLast = null, cpuX0 = null;
        function cpuPaint() {
            if (!cpuEl) return;
            var l = cpuLast;
            if (!l) { cpuEl.hidden = true; return; }
            cpuEl.hidden = false;
            if (cpuX0 === null || l.xruns < cpuX0) cpuX0 = l.xruns;      // matfx riavviato: il contatore riparte da zero
            var bad = l.xruns > cpuX0;
            cpuEl.textContent = tx('fxp.cpu_reale', { cpu: Math.round(l.cpu), xrun: l.xruns });
            cpuEl.className = 'pb-cpu' + (bad || l.cpu > 80 ? ' is-bad' : l.cpu > 60 ? ' is-warn' : '');
        }
        function cpuStop() { if (cpuStopWatch) { cpuStopWatch(); cpuStopWatch = null; } }
        function cpuStart() {
            if (cpuStopWatch || panel.hidden || !http.sysWatch) return;
            cpuStopWatch = http.sysWatch(function (v) {
                if (panel.hidden || !cpuEl || !cpuEl.isConnected) { cpuStop(); return; }
                cpuLast = v && typeof v.dsp === 'number' ? { cpu: v.dsp, xruns: v.xruns | 0 } : null;
                cpuPaint();
            });
        }

        // Scheda in alto: Patchbay | Mappa, e i comandi della patchbay.
        function header() {
            var bar = h('div', { class: 'pb-bar' });
            var tabs = h('div', { class: 'pb-tabs', role: 'tablist' });
            [['patch', tx('patch.titolo'), 'fa-project-diagram'], ['map', tx('patch.mappa'), 'fa-route']].forEach(function (d) {
                var b = h('button', { type: 'button', role: 'tab', class: 'pb-tab', 'aria-selected': tab === d[0] ? 'true' : 'false' });
                b.appendChild(h('i', { class: 'fas ' + d[2], 'aria-hidden': 'true' }));
                b.appendChild(doc.createTextNode(' ' + d[1]));
                b.addEventListener('click', function () {
                    if (tab === d[0]) return;
                    tab = d[0];
                    focus = null;                            // le viste hanno nodi diversi
                    if (sel && sel.kind !== 'fx') sel = null;      // un effetto scelto resta scelto fra le schede
                    try { root.localStorage.setItem(TAB_KEY, tab); } catch (e) { /* niente */ }
                    draw(true);
                });
                tabs.appendChild(b);
            });
            bar.appendChild(tabs);
            if (tab === 'patch' && data.fx) {
                var list = fxList(), max = data.fx.max || 16, types = data.fx.types || {};
                var budget = data.fx.budget || 0, load = list.reduce(function (a, i) { return a + ((types[i.type] || {}).cost || 0); }, 0);
                var full = false;
                var tools = h('div', { class: 'pb-tools' });
                // Chiavi scritte per esteso: i testi non si compongono a pezzi (cosi' si trovano e si traducono).
                var addWrap = h('span', { class: 'pb-chain pb-add' });
                var addBtn = h('button', { type: 'button', class: 'pb-btn pb-btn-add', 'aria-haspopup': 'true', 'aria-expanded': 'false' });
                addBtn.appendChild(h('i', { class: 'fas fa-plus', 'aria-hidden': 'true' }));
                addBtn.appendChild(doc.createTextNode(' ' + tx('routing.fx_aggiungi') + ' '));
                addBtn.appendChild(h('i', { class: 'fas fa-caret-down', 'aria-hidden': 'true' }));
                var addMenu = h('div', { class: 'pb-chain-menu pb-add-menu', role: 'menu', hidden: 'hidden' });
                // Chiavi scritte per esteso: i testi non si compongono a pezzi (cosi' si trovano e si traducono).
                [['eq', tx('routing.fx_aggiungi_eq')], ['rev', tx('routing.fx_aggiungi_rev')], ['comp', tx('fxp.aggiungi_comp')], ['drive', tx('fxp.aggiungi_drive')],
                    ['cab', tx('fxp.aggiungi_cab')], ['chorus', tx('fxp.aggiungi_chorus')], ['phaser', tx('fxp.aggiungi_phaser')],
                    ['trem', tx('fxp.aggiungi_trem')], ['delay', tx('fxp.aggiungi_delay')], ['amp', tx('fxp.aggiungi_amp')],
                    ['gate', tx('fxp.aggiungi_gate')], ['flanger', tx('fxp.aggiungi_flanger')], ['wah', tx('fxp.aggiungi_wah')]].forEach(function (d) {
                    var info = types[d[0]] || {}, n = list.filter(function (i) { return i.type === d[0]; }).length;
                    var heavy = budget && load + (info.cost || 0) > budget;
                    if (heavy) full = true;
                    var it = h('button', { type: 'button', class: 'pb-chain-it pb-add-it', role: 'menuitem', style: '--pc:' + P.color(d[0]) });
                    it.appendChild(h('i', { class: 'fas ' + P.icon(d[0]), 'aria-hidden': 'true', style: 'color:' + P.color(d[0]) }));
                    it.appendChild(doc.createTextNode(' ' + String(d[1]).replace(/^\+\s*/, '')));
                    if (list.length >= max || n >= (info.max || (d[0] === 'rev' ? data.fx.max_rev || 4 : max)) || heavy) {
                        it.disabled = true;
                        if (heavy) it.title = tx('fxp.rack_pieno');
                    }
                    it.addEventListener('click', function () {
                        addMenu.hidden = true;
                        addBtn.setAttribute('aria-expanded', 'false');
                        addFx(d[0]);
                    });
                    addMenu.appendChild(it);
                });
                addBtn.addEventListener('click', function () {
                    addMenu.hidden = !addMenu.hidden;
                    addBtn.setAttribute('aria-expanded', addMenu.hidden ? 'false' : 'true');
                });
                doc.addEventListener('pointerdown', function away(e) {      // tocco fuori: chiude (e si stacca da solo)
                    if (!addWrap.isConnected) { doc.removeEventListener('pointerdown', away); return; }
                    if (!addWrap.contains(e.target)) { addMenu.hidden = true; addBtn.setAttribute('aria-expanded', 'false'); }
                });
                addWrap.appendChild(addBtn);
                addWrap.appendChild(addMenu);
                tools.appendChild(addWrap);
                if (budget) {
                    var pct = Math.min(100, Math.round(load / budget * 100));
                    var meter = h('span', { class: 'pb-load' + (pct >= 85 ? ' is-high' : ''), title: tx('fxp.carico', { pct: pct }), role: 'img', 'aria-label': tx('fxp.carico', { pct: pct }) });
                    meter.appendChild(h('span', { class: 'pb-load-bar', style: 'width:' + pct + '%' }));
                    tools.appendChild(meter);
                }
                cpuEl = h('span', { class: 'pb-cpu', role: 'status', hidden: 'hidden', title: tx('fxp.cpu_titolo') });
                tools.appendChild(cpuEl);
                cpuPaint();
                cpuStart();
                tools.appendChild(chainMenu());
                var re = h('button', { type: 'button', class: 'pb-btn pb-btn-ghost', title: tx('patch.riordina'), 'aria-label': tx('patch.riordina') });
                re.appendChild(h('i', { class: 'fas fa-magic', 'aria-hidden': 'true' }));
                re.addEventListener('click', function () { posSaved = {}; focusPos = {}; savePos(); draw(true); });
                tools.appendChild(re);
                bar.appendChild(tools);
            }
            return bar;
        }

        function drawPatch() {
            if (!data.routes) { body.appendChild(h('p', { class: 'ms-note' }, tx('patch.caricamento'))); return; }
            var full = patchModel(patchInput());
            var exists = function (id) {
                return full.nodes.some(function (n) { return n.id === id || (n.kind === 'sys' && n.ins.indexOf(id) >= 0); });
            };
            if (focus && !exists(focus)) focus = null;          // effetto eliminato, motore spento...
            if (sel && (sel.kind === 'src' || sel.kind === 'out') && !exists(sel.id)) sel = null;
            var model = focus ? focusPatch(full, focus) : full;
            var L = layoutPatch(model, focus ? focusPos : posSaved);
            var byId = {};
            L.nodes.forEach(function (n) { byId[n.id] = n; });
            function selId() { return !sel || sel.kind === 'wire' ? null : sel.kind === 'fx' ? 'fx:' + sel.id : sel.id; }
            function nameIn(id) {                               // nome di un nodo o di una coppia, anche se filtrato via
                var sys = id.indexOf('out:') === 0;
                var n = full.nodes.filter(function (x) { return x.id === (sys ? 'sys' : id); })[0];
                return !n ? id : sys ? n.label + ' ' + n.portLabels[n.ins.indexOf(id)] : n.label;
            }
            if (sel && sel.kind === 'fx' && !fxInst(sel.id)) sel = null;
            if (sel && sel.kind === 'wire' && !model.wires.some(function (w) { return w.from === sel.from && w.to === sel.to; })) sel = null;

            var work = h('div', { class: 'pb-work' + (sel ? ' has-sel' : '') });
            var wrapEl = h('div', { class: 'pb-stagewrap' });
            var stage = h('div', { class: 'pb-stage' });
            var svg = s('svg', { width: Math.round(L.width * zoom), height: Math.round(L.height * zoom), viewBox: '0 0 ' + L.width + ' ' + L.height, class: 'pb-svg', role: 'group', 'aria-label': tx('patch.aria') });
            var defs = s('defs');
            var pat = s('pattern', { id: 'pb-dots', width: 22, height: 22, patternUnits: 'userSpaceOnUse' });
            pat.appendChild(s('circle', { cx: 1.5, cy: 1.5, r: 1.2, class: 'pb-dot' }));
            defs.appendChild(pat);
            var sh = s('filter', { id: 'pb-shadow', x: '-20%', y: '-20%', width: '140%', height: '160%' });
            sh.appendChild(s('feDropShadow', { dx: 0, dy: 6, stdDeviation: 8, 'flood-color': '#000', 'flood-opacity': 0.45 }));
            defs.appendChild(sh);
            svg.appendChild(defs);
            svg.appendChild(s('rect', { x: 0, y: 0, width: L.width, height: L.height, fill: 'url(#pb-dots)', class: 'pb-bg' }));
            var wiresG = s('g', { class: 'pb-wires' }), nodesG = s('g', { class: 'pb-nodes' }), tempG = s('g', { class: 'pb-temp' });
            svg.appendChild(wiresG);
            svg.appendChild(nodesG);
            svg.appendChild(tempG);

            function portAt(id, dir) {
                var n = byId[id.indexOf('out:') === 0 ? 'sys' : id];
                if (!n) return null;
                var idx = (dir === 'in' ? n.ins : n.outs).indexOf(id);
                return idx < 0 ? null : portXY(n, dir, idx);
            }
            function drawWires() {
                wiresG.textContent = '';
                model.wires.forEach(function (w, k) {
                    var a = portAt(w.from, 'out'), b = portAt(w.to, 'in');
                    if (!a || !b) return;
                    var d = wirePath(a.x, a.y, b.x, b.y);
                    var isSel = sel && sel.kind === 'wire' && sel.from === w.from && sel.to === w.to;
                    var rel = selId() && (w.from === selId() || w.to === selId());
                    var attrs = { class: 'pb-wire pb-' + w.kind + (w.dim ? ' is-dim' : '') + (isSel ? ' is-sel' : '') + (rel ? ' is-rel' : ''),
                        style: '--wc:' + w.color };
                    if (w.kind !== 'mix' && w.kind !== 'fallback') attrs['data-wire'] = k;
                    var g = s('g', attrs);
                    g.appendChild(s('path', { d: d, class: 'pb-wire-glow' }));
                    g.appendChild(s('path', { d: d, class: 'pb-wire-line' }));
                    g.appendChild(s('path', { d: d, class: 'pb-wire-hit' }));
                    if (w.kind === 'send') {
                        var mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2, t = Math.round(w.level * 100) + '%';
                        g.appendChild(s('rect', { x: mx - 21, y: my - 10, width: 42, height: 20, rx: 10, class: 'pb-pill' }));
                        g.appendChild(s('text', { x: mx, y: my + 4, 'text-anchor': 'middle', class: 'pb-pill-t' }, t));
                    }
                    g.appendChild(s('title', {}, nodeName(w.from) + ' → ' + nodeName(w.to) + (w.kind === 'send' ? ' (send ' + Math.round(w.level * 100) + '%)' : '')));
                    wiresG.appendChild(g);
                });
            }
            function port(gEl, n, id, dir, idx, label, warn) {
                var p = portXY(n, dir, idx);
                var picked = sel && sel.kind === 'out' && sel.id === id;
                var connected = model.wires.some(function (w) { return dir === 'in' ? w.to === id : w.from === id; });
                var attrs = { class: 'pb-port pb-port-' + dir + (connected ? ' is-linked' : '') + (warn ? ' is-warn' : '') + (armedPort === id && dir === 'out' ? ' is-armed' : '') + (picked ? ' is-picked' : '') };
                if (id === 'src:matape' && dir === 'in') attrs['aria-hidden'] = 'true';
                else {
                    attrs['data-port'] = id; attrs['data-dir'] = dir; attrs.role = 'button'; attrs.tabindex = '-1';
                    attrs['aria-label'] = (dir === 'in' ? tx('patch.ingresso') : tx('patch.uscita')) + ' ' + nodeName(id);
                }
                var pg = s('g', attrs);
                pg.appendChild(s('circle', { cx: p.x, cy: p.y, r: 16, class: 'pb-port-hit' }));
                pg.appendChild(s('circle', { cx: p.x, cy: p.y, r: 7, class: 'pb-port-ring' }));
                pg.appendChild(s('circle', { cx: p.x, cy: p.y, r: 3, class: 'pb-port-core' }));
                gEl.appendChild(pg);
                if (label) gEl.appendChild(s('text', { x: dir === 'in' ? p.x + 16 : p.x - 16, y: p.y + 4, class: 'pb-port-t' + (warn ? ' is-warn' : ''), 'text-anchor': dir === 'in' ? 'start' : 'end' }, label));
            }
            function vizPedal(gEl, n) {                  // la stessa visualizzazione della scheda, ridotta: SVG annidato
                var x0 = n.x + 16, y0 = n.y + PB.HEAD + PB.ROW + 4, w = PB.W - 32, hh = PB.VIZ - 8;
                gEl.appendChild(s('rect', { x: x0, y: y0, width: w, height: hh, rx: 6, class: 'pb-viz-bg' }));
                var tmp = doc.createElement('div');
                tmp.innerHTML = P.viz(n.type, n.params);
                var sv = tmp.firstChild;
                if (!sv) return;
                sv.setAttribute('x', String(x0));
                sv.setAttribute('y', String(y0));
                sv.setAttribute('width', String(w));
                sv.setAttribute('height', String(hh));
                sv.setAttribute('class', 'fxv pb-viz-pedal');
                gEl.appendChild(sv);
            }
            function vizRev(gEl, n) {
                var p = n.params || {}, x0 = n.x + 16, y0 = n.y + PB.HEAD + PB.ROW + 4, w = PB.W - 32, hh = PB.VIZ - 8;
                gEl.appendChild(s('rect', { x: x0, y: y0, width: w, height: hh, rx: 6, class: 'pb-viz-bg' }));
                var pre = (+p.pre || 0) * 0.25 * w, len = 0.25 * w + (+p.decay || 0) * 0.7 * w, top = hh - 4 - (0.3 + 0.7 * (+p.mix || 0)) * (hh - 6);
                var sx = x0 + 6 + pre, ex = Math.min(x0 + w - 4, sx + len);
                gEl.appendChild(s('path', { d: 'M' + (x0 + 6) + ' ' + (y0 + hh - 3) + ' L' + sx + ' ' + (y0 + hh - 3) + ' L' + sx + ' ' + (y0 + top) +
                    ' Q' + (sx + (ex - sx) * 0.25) + ' ' + (y0 + hh - 3) + ' ' + ex + ' ' + (y0 + hh - 3) + ' Z', class: 'pb-viz-rev' }));
            }
            L.nodes.forEach(function (n) {
                var isSel = n.id === selId();
                var gEl = s('g', { class: 'pb-node pb-k-' + n.kind + (n.type ? ' pb-t-' + n.type : '') + (n.off ? ' is-off' : '') + (n.warn ? ' is-warn' : '') + (isSel ? ' is-sel' : ''),
                    'data-node': n.id, style: '--nc:' + n.color, tabindex: '0', role: 'button', 'aria-label': n.label + ', ' + n.sub });
                gEl.appendChild(s('rect', { x: n.x, y: n.y, width: PB.W, height: n.h, rx: 14, class: 'pb-card', filter: 'url(#pb-shadow)' }));
                gEl.appendChild(s('rect', { x: n.x, y: n.y, width: PB.W, height: n.h, rx: 14, class: 'pb-card-edge' }));
                gEl.appendChild(s('rect', { x: n.x + 1, y: n.y + 1, width: PB.W - 2, height: PB.HEAD - 4, rx: 13, class: 'pb-head' }));
                gEl.appendChild(s('rect', { x: n.x + 14, y: n.y + 12, width: 4, height: 16, rx: 2, class: 'pb-accent' }));
                gEl.appendChild(s('text', { x: n.x + 26, y: n.y + 20, class: 'pb-title' }, cut(n.label, 18)));
                gEl.appendChild(s('text', { x: n.x + 26, y: n.y + 32, class: 'pb-sub' }, cut(n.sub, 30)));
                if (n.warn) gEl.appendChild(s('text', { x: n.x + PB.W - 14, y: n.y + 24, class: 'pb-flag', 'text-anchor': 'end' }, '⚠'));
                n.ins.forEach(function (id, i) { port(gEl, n, id, 'in', i, n.kind === 'sys' ? n.portLabels[i] : n.kind === 'fx' ? 'in' : '', n.portWarn && n.portWarn[i]); });
                n.outs.forEach(function (id, i) { port(gEl, n, id, 'out', i, n.kind === 'fx' ? 'out' : '', false); });
                if (n.kind === 'fx') ((P.isPedal(n.type) || n.type === 'eq' || n.type === 'peq') ? vizPedal : vizRev)(gEl, n);
                gEl.appendChild(s('title', {}, n.label + ' · ' + n.sub));
                nodesG.appendChild(gEl);
            });
            drawWires();

            if (focusAnim) { svg.classList.add('is-focusing'); focusAnim = false; }
            stage.appendChild(svg);
            wrapEl.appendChild(stage);
            var id = selId();
            if (focus || id) placeFocusBar(focusBar(focus && nameIn(focus), id && id !== focus ? id : null, id && nameIn(id)));
            wrapEl.appendChild(zoomBar());
            var msg = note ? note : sel ? null : { text: tx(armedPort ? 'patch.tocca_ingresso' : 'patch.aiuto', { nome: armedPort ? nodeName(armedPort) : '' }), kind: 'hint' };
            if (msg) wrapEl.appendChild(h('p', { class: 'pb-toast pb-note-' + msg.kind, role: msg.kind === 'error' ? 'alert' : 'status' }, msg.text));
            work.appendChild(wrapEl);
            var insp = inspector(model);
            if (insp) {
                if (!view || view.sel !== JSON.stringify(sel)) insp.classList.add('is-new');      // entra con un'animazione solo se la scelta e' nuova
                work.appendChild(insp);
            }
            body.appendChild(work);
            if (insp) placeInsp(insp, work);
            patchEls = { svg: svg, stage: stage, insp: insp, byId: byId, model: model, L: L, drawWires: drawWires, tempG: tempG, portAt: portAt };
            wire(stage, svg);
            restoreView();
        }

        // Barra del filtro sopra il grafo: "Solo: X ✕" quando e' attivo, "Solo collegati" sulla scelta.
        function focusBar(on, pick, pickName) {
            var bar = h('div', { class: 'pb-focus' + (on ? ' is-on' : '') });
            function button(cls, icon, text, label, run) {
                var b = h('button', { type: 'button', class: cls, title: label, 'aria-label': label });
                b.appendChild(h('i', { class: 'fas ' + icon, 'aria-hidden': 'true' }));
                if (text) b.appendChild(h('span', {}, text));
                b.addEventListener('click', run);
                bar.appendChild(b);
            }
            if (on) button('pb-focus-off', 'fa-times', tx('patch.solo_di', { nome: on }), tx('patch.solo_togli'), function () { setFocus(null); });
            if (pick) button('pb-focus-go', 'fa-filter', tx('patch.solo'), tx('patch.solo_aiuto', { nome: pickName }), function () { setFocus(pick); });
            return bar;
        }

        // Accanto alle schede, non sopra il grafo: non copre i nodi.
        function placeFocusBar(el) {
            var bar = body.querySelector('.pb-bar');
            bar.insertBefore(el, bar.children[1] || null);
        }

        /* ── Zoom e vista ── */
        function zoomLabel() { return Math.round(zoom * 100) + '%'; }
        // Nuovo zoom tenendo fermo il punto (cx, cy) dello schermo, relativo allo stage (predefinito: il centro).
        function setZoom(z, cx, cy) {
            if (!patchEls) return;
            z = clampZoom(z);
            var st = patchEls.stage, L = patchEls.L;
            if (cx === undefined) { cx = st.clientWidth / 2; cy = st.clientHeight / 2; }
            var ux = (st.scrollLeft + cx) / zoom, uy = (st.scrollTop + cy) / zoom;
            zoom = z;
            patchEls.svg.setAttribute('width', Math.round(L.width * zoom));
            patchEls.svg.setAttribute('height', Math.round(L.height * zoom));
            st.scrollLeft = ux * zoom - cx;
            st.scrollTop = uy * zoom - cy;
            var lab = body.querySelector('.pb-zoom-v');
            if (lab) lab.textContent = zoomLabel();
            var bm = body.querySelector('[data-zoom="out"]'), bp = body.querySelector('[data-zoom="in"]');
            if (bm) bm.disabled = zoom <= ZMIN + 1e-3;
            if (bp) bp.disabled = zoom >= ZMAX - 1e-3;
        }
        function fitZoom() {
            if (!patchEls) return;
            var st = patchEls.stage, L = patchEls.L;
            setZoom(Math.min((st.clientWidth - 8) / L.width, (st.clientHeight - 8) / L.height, 1.25));
            st.scrollLeft = 0;
            st.scrollTop = 0;
            saveZoom();
        }
        function zoomBar() {
            var bar = h('div', { class: 'pb-zoom', role: 'group', 'aria-label': tx('patch.zoom') });
            [['out', 'fa-search-minus', tx('patch.zoom_meno')], ['v', '', tx('patch.zoom_100')], ['in', 'fa-search-plus', tx('patch.zoom_piu')], ['fit', 'fa-expand', tx('patch.zoom_adatta')]].forEach(function (d) {
                var b = h('button', { type: 'button', class: d[0] === 'v' ? 'pb-zoom-v' : 'pb-zoom-b', 'data-zoom': d[0], title: d[2], 'aria-label': d[2] });
                if (d[1]) b.appendChild(h('i', { class: 'fas ' + d[1], 'aria-hidden': 'true' }));
                else b.textContent = zoomLabel();
                if (d[0] === 'out' && zoom <= ZMIN + 1e-3) b.disabled = true;
                if (d[0] === 'in' && zoom >= ZMAX - 1e-3) b.disabled = true;
                b.addEventListener('click', function () {
                    if (d[0] === 'fit') { fitZoom(); return; }
                    setZoom(d[0] === 'v' ? 1 : d[0] === 'in' ? zoom * 1.25 : zoom / 1.25);
                    saveZoom();
                });
                bar.appendChild(b);
            });
            return bar;
        }
        function keepView() {
            if (!patchEls || !patchEls.stage.isConnected) return;
            view = { l: patchEls.stage.scrollLeft, t: patchEls.stage.scrollTop, it: patchEls.insp ? patchEls.insp.scrollTop : 0, sel: JSON.stringify(sel) };
        }
        function restoreView() {
            var st = patchEls.stage;
            if (view) {
                st.scrollLeft = view.l;
                st.scrollTop = view.t;
                if (patchEls.insp && view.sel === JSON.stringify(sel)) patchEls.insp.scrollTop = view.it;
            }
            view = null;
            if (!revealSel) return;
            revealSel = false;
            // Il riquadro di dettaglio stringe lo stage: la vista resta dov'e', e si sposta solo se il nodo scelto e' finito
            // tutto fuori (allora gli si mette davanti il minimo, con un margine).
            var n = sel && sel.kind === 'fx' ? patchEls.byId['fx:' + sel.id] : null;
            if (!n) return;
            var x0 = n.x * zoom, x1 = (n.x + PB.W) * zoom, y0 = n.y * zoom, y1 = (n.y + n.h) * zoom, m = 24;
            var l = st.scrollLeft, t = st.scrollTop, r = l + st.clientWidth, b = t + st.clientHeight;
            if (x1 > l + m && x0 < r - m && y1 > t + m && y0 < b - m) return;
            if (x0 >= r - m) st.scrollLeft = Math.min(x0 - m, x1 - st.clientWidth + m);
            else if (x1 <= l + m) st.scrollLeft = x0 - m;
            if (y0 >= b - m) st.scrollTop = Math.min(y0 - m, y1 - st.clientHeight + m);
            else if (y1 <= t + m) st.scrollTop = y0 - m;
        }

        function pickOf(n, pair) {
            if (n.kind === 'fx') return { kind: 'fx', id: n.fxId };
            if (n.kind === 'src') return { kind: 'src', id: n.id };
            return pair ? { kind: 'out', id: pair } : null;
        }

        // Interazione: cavi trascinati da un'uscita a un ingresso (o tocca uscita, poi ingresso), nodi trascinati,
        // sfondo trascinato = scorrimento. Una sola gestione col puntatore: niente differenze fra mouse, penna e dito.
        function wire(stage, svg) {
            var g = null, touches = {};
            function pt(e) { var r = svg.getBoundingClientRect(); return { x: (e.clientX - r.left) / zoom, y: (e.clientY - r.top) / zoom }; }
            function stageXY(x, y) { var r = stage.getBoundingClientRect(); return { x: x - r.left, y: y - r.top }; }
            function pinchInfo() {
                var ids = Object.keys(touches);
                var a = touches[ids[0]], b = touches[ids[1]];
                return { d: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
            }
            // Ctrl + rotella (o pinch del touchpad) = zoom attorno al puntatore; la rotella da sola scorre come sempre.
            stage.addEventListener('wheel', function (e) {
                if (!e.ctrlKey && !e.metaKey) return;
                e.preventDefault();
                var c = stageXY(e.clientX, e.clientY);
                setZoom(zoom * Math.exp(-e.deltaY * 0.0025), c.x, c.y);
                clearTimeout(stage._zt);
                stage._zt = setTimeout(saveZoom, 300);
            }, { passive: false });
            function portUnder(e) {
                var el = doc.elementFromPoint(e.clientX, e.clientY);
                var p = el && el.closest ? el.closest('[data-port]') : null;
                return p && p.getAttribute('data-dir') === 'in' ? p : null;
            }
            function hover(p) {
                var old = svg.querySelector('.pb-port.is-target');
                if (old && old !== p) old.classList.remove('is-target');
                if (p) p.classList.add('is-target');
            }
            svg.addEventListener('pointerdown', function (e) {
                if (e.button !== undefined && e.button !== 0) return;
                if (e.pointerType !== 'mouse') touches[e.pointerId] = { x: e.clientX, y: e.clientY };
                try { svg.setPointerCapture(e.pointerId); } catch (err) { /* puntatore gia' andato */ }
                e.preventDefault();
                if (Object.keys(touches).length === 2) {          // secondo dito: zoom a due dita, il gesto in corso si annulla
                    if (g && g.kind === 'cable') g.path.remove();
                    if (g && g.kind === 'node' && g.moved) { g.n.x = g.ox; g.n.y = g.oy; g.el.removeAttribute('transform'); g.el.classList.remove('is-drag'); patchEls.drawWires(); }
                    var pi = pinchInfo();
                    g = { kind: 'pinch', d0: pi.d, z0: zoom };
                    return;
                }
                if (Object.keys(touches).length > 2 || (g && g.kind === 'pinch')) return;
                var t = e.target;
                var port = t.closest ? t.closest('[data-port]') : null;
                var nodeEl = t.closest ? t.closest('[data-node]') : null;
                var wireEl = t.closest ? t.closest('[data-wire]') : null;
                var p = pt(e);
                if (port && port.getAttribute('data-dir') === 'out') {
                    var a = patchEls.portAt(port.getAttribute('data-port'), 'out');
                    var col = (nodeEl && nodeEl.style.getPropertyValue('--nc')) || '#b794ff';
                    g = { kind: 'cable', from: port.getAttribute('data-port'), a: a, start: p, moved: false,
                        path: s('path', { class: 'pb-cable', style: '--wc:' + col }) };
                    patchEls.tempG.appendChild(g.path);
                } else if (port && armedPort) {
                    g = { kind: 'tapin', to: port.getAttribute('data-port') };
                } else if (nodeEl) {
                    var n = patchEls.byId[nodeEl.getAttribute('data-node')];
                    var row = Math.floor((p.y - n.y - PB.HEAD) / PB.ROW);       // riga toccata (porta o etichetta)
                    g = { kind: 'node', el: nodeEl, n: n, start: p, ox: n.x, oy: n.y, moved: false, pair: n.kind === 'sys' ? n.ins[row] : null };
                } else if (wireEl) {
                    g = { kind: 'wire', k: +wireEl.getAttribute('data-wire') };
                } else {
                    g = { kind: 'pan', sx: e.clientX, sy: e.clientY, l: stage.scrollLeft, t: stage.scrollTop, moved: false };
                }
            });
            svg.addEventListener('pointermove', function (e) {
                if (touches[e.pointerId]) touches[e.pointerId] = { x: e.clientX, y: e.clientY };
                if (!g) return;
                if (g.kind === 'pinch') {
                    if (Object.keys(touches).length < 2) return;
                    var pi = pinchInfo(), c = stageXY(pi.x, pi.y);
                    setZoom(g.z0 * pi.d / g.d0, c.x, c.y);
                    return;
                }
                var p = pt(e);
                if (g.kind === 'cable') {
                    if (Math.abs(p.x - g.start.x) + Math.abs(p.y - g.start.y) > 6) g.moved = true;
                    if (!g.moved) return;
                    var tp = portUnder(e);
                    hover(tp);
                    var b = tp ? patchEls.portAt(tp.getAttribute('data-port'), 'in') : p;
                    g.path.setAttribute('d', wirePath(g.a.x, g.a.y, b.x, b.y));
                } else if (g.kind === 'node') {
                    var dx = p.x - g.start.x, dy = p.y - g.start.y;
                    if (!g.moved && Math.abs(dx) + Math.abs(dy) < 6) return;
                    g.moved = true;
                    g.n.x = Math.max(0, Math.round(g.ox + dx));
                    g.n.y = Math.max(0, Math.round(g.oy + dy));
                    g.el.setAttribute('transform', 'translate(' + (g.n.x - g.ox) + ' ' + (g.n.y - g.oy) + ')');
                    g.el.classList.add('is-drag');
                    patchEls.drawWires();
                } else if (g.kind === 'pan') {
                    var mx = e.clientX - g.sx, my = e.clientY - g.sy;
                    if (Math.abs(mx) + Math.abs(my) > 4) g.moved = true;
                    stage.scrollLeft = g.l - mx;
                    stage.scrollTop = g.t - my;
                }
            });
            function end(e, cancel) {
                delete touches[e.pointerId];
                if (g && g.kind === 'pinch') {
                    if (!Object.keys(touches).length) { g = null; saveZoom(); }
                    return;
                }
                var cur = g;
                g = null;
                if (!cur) return;
                if (cur.kind === 'cable') {
                    cur.path.remove();
                    var tp = cancel ? null : portUnder(e);
                    hover(null);
                    if (cur.moved) { armedPort = null; if (tp) edit('connect', cur.from, tp.getAttribute('data-port')); else draw(true); return; }
                    armedPort = armedPort === cur.from ? null : cur.from;          // tocco: l'uscita resta pronta, poi si tocca l'ingresso
                    note = armedPort ? { text: tx('patch.tocca_ingresso', { nome: nodeName(armedPort) }), kind: 'info' } : null;
                    draw(true);
                } else if (cur.kind === 'tapin') {
                    var from = armedPort;
                    armedPort = null;
                    note = null;
                    edit('connect', from, cur.to);
                } else if (cur.kind === 'node') {
                    if (cur.moved) {
                        (focus ? focusPos : posSaved)[cur.n.id] = { x: cur.n.x, y: cur.n.y };
                        savePos();
                        draw(true);
                        return;
                    }
                    if (armedPort) { armedPort = null; note = null; }
                    var next = pickOf(cur.n, cur.pair);
                    sel = next && !(sel && sel.kind === next.kind && sel.id === next.id) ? next : null;
                    revealSel = true;
                    draw(true);
                } else if (cur.kind === 'wire') {
                    var w = patchEls.model.wires[cur.k];
                    sel = w && !(sel && sel.kind === 'wire' && sel.from === w.from && sel.to === w.to) ? { kind: 'wire', from: w.from, to: w.to } : null;
                    armedPort = null;
                    draw(true);
                } else if (cur.kind === 'pan' && !cur.moved && (sel || armedPort)) {
                    sel = null;
                    armedPort = null;
                    note = null;
                    draw(true);
                }
            }
            svg.addEventListener('pointerup', function (e) { end(e, false); });
            svg.addEventListener('pointercancel', function (e) { end(e, true); });
            svg.addEventListener('keydown', function (e) {
                var n = e.target.closest ? e.target.closest('[data-node]') : null;
                if ((e.key === 'Enter' || e.key === ' ') && n) {
                    e.preventDefault();
                    var m = patchEls.byId[n.getAttribute('data-node')];
                    var next = m && pickOf(m, m.kind === 'sys' ? m.ins[0] : null);
                    if (next) { sel = next; revealSel = true; draw(true); }
                }
            });
        }

        /* ── Dettaglio spostabile e ridimensionabile (solo dove e' un pannello sopra il grafo, non il foglio in verticale) ── */
        var INSP_MINW = 280, INSP_MINH = 160;
        function isSheet(minBtn) { return !!(root.getComputedStyle && root.getComputedStyle(minBtn).display !== 'none'); }
        function clampGeom(g, work) {
            var W = work.clientWidth, H = work.clientHeight;
            var w = Math.max(Math.min(INSP_MINW, W), Math.min(g.w, W)), hh = Math.max(Math.min(INSP_MINH, H), Math.min(g.h, H));
            return { x: Math.max(0, Math.min(g.x, W - w)), y: Math.max(0, Math.min(g.y, H - hh)), w: w, h: hh };
        }
        function applyGeom(box, g) {
            box.style.left = g.x + 'px'; box.style.top = g.y + 'px'; box.style.right = 'auto';
            box.style.width = g.w + 'px'; box.style.height = g.h + 'px'; box.style.maxHeight = 'none';
            box.classList.add('is-placed');
        }
        function placeInsp(box, work) {
            var minBtn = box.querySelector('.pb-insp-min');
            if (!inspGeom || (minBtn && isSheet(minBtn))) return;
            applyGeom(box, clampGeom(inspGeom, work));
        }
        function saveGeom() {
            try { if (inspGeom) root.localStorage.setItem(INSP_KEY, JSON.stringify(inspGeom)); else root.localStorage.removeItem(INSP_KEY); } catch (e) { /* niente */ }
        }
        function geomOf(box) {
            return { x: box.offsetLeft, y: box.offsetTop, w: box.offsetWidth, h: box.offsetHeight };
        }
        // Trascina col dito o col mouse: pointer capture, soglia di 4 px (un tocco sui pulsanti resta un tocco).
        function dragWith(handle, box, onMove) {
            handle.addEventListener('pointerdown', function (e) {
                if (e.button > 0 || (e.target.closest && e.target.closest('button'))) return;
                var minBtn = box.querySelector('.pb-insp-min');
                if (minBtn && isSheet(minBtn)) return;
                var work = box.parentNode;
                if (!work) return;
                var start = geomOf(box), sx = e.clientX, sy = e.clientY, moved = false;
                try { handle.setPointerCapture(e.pointerId); } catch (err) { /* niente */ }
                function move(ev) {
                    var dx = ev.clientX - sx, dy = ev.clientY - sy;
                    if (!moved && Math.abs(dx) + Math.abs(dy) < 4) return;
                    moved = true;
                    box.classList.add('is-moving');
                    inspGeom = clampGeom(onMove(start, dx, dy), work);
                    applyGeom(box, inspGeom);
                }
                function up() {
                    handle.removeEventListener('pointermove', move);
                    handle.removeEventListener('pointerup', up);
                    handle.removeEventListener('pointercancel', up);
                    box.classList.remove('is-moving');
                    if (moved) saveGeom();
                }
                handle.addEventListener('pointermove', move);
                handle.addEventListener('pointerup', up);
                handle.addEventListener('pointercancel', up);
            });
        }
        function movable(box, top, minBtn) {
            top.classList.add('pb-insp-drag');
            top.title = tx('patch.sposta_dettaglio');
            dragWith(top, box, function (g, dx, dy) { return { x: g.x + dx, y: g.y + dy, w: g.w, h: g.h }; });
            top.addEventListener('dblclick', function (e) {
                if (e.target.closest && e.target.closest('button')) return;
                if (isSheet(minBtn) || !inspGeom) return;
                inspGeom = null; saveGeom();
                box.removeAttribute('style'); box.classList.remove('is-placed');
            });
            var grip = h('div', { class: 'pb-insp-grip', title: tx('patch.ridimensiona_dettaglio'), 'aria-hidden': 'true' });
            dragWith(grip, box, function (g, dx, dy) { return { x: g.x, y: g.y, w: g.w + dx, h: g.h + dy }; });
            return grip;                       // inspector() la mette in fondo, dopo tutte le righe
        }

        // Riquadro sotto il grafo: il cavo scelto (livello del send, Scollega) o l'effetto scelto (modo, manopole, Elimina).
        function inspector(model) {
            if (!sel || sel.kind === 'src' || sel.kind === 'out') {       // sorgenti e uscite: solo la barra del filtro
                if (card && card.destroy) card.destroy();
                card = null;
                inspSig = null;
                return null;
            }
            var box = h('aside', { class: 'pb-insp', 'aria-live': 'polite' });
            var close = h('button', { type: 'button', class: 'pb-insp-x', title: tx('patch.chiudi_dettaglio'), 'aria-label': tx('patch.chiudi_dettaglio') });
            close.appendChild(h('i', { class: 'fas fa-times', 'aria-hidden': 'true' }));
            close.addEventListener('click', function () { sel = null; note = null; draw(true); });
            // Riduci / allarga: serve dove il dettaglio e' un foglio sopra il grafo (tablet in verticale, telefono, routing.css);
            // ridotto resta la sola riga del titolo e il grafo torna tutto visibile. Altrove il pulsante non si vede.
            if (inspMin) box.classList.add('is-min');
            var minBtn = h('button', { type: 'button', class: 'pb-insp-min', 'aria-expanded': inspMin ? 'false' : 'true',
                title: tx('patch.riduci_dettaglio'), 'aria-label': tx('patch.riduci_dettaglio') });
            minBtn.appendChild(h('i', { class: 'fas fa-chevron-down', 'aria-hidden': 'true' }));
            function toggleMin() {
                inspMin = !inspMin;
                box.classList.toggle('is-min', inspMin);
                minBtn.setAttribute('aria-expanded', inspMin ? 'false' : 'true');
            }
            minBtn.addEventListener('click', toggleMin);
            var top = h('div', { class: 'pb-insp-top' });
            var kLabel = h('span', { class: 'pb-insp-k' }, tx(sel.kind === 'wire' ? 'patch.cavo' : 'patch.effetto'));
            kLabel.addEventListener('click', function () { if (root.getComputedStyle && root.getComputedStyle(minBtn).display !== 'none') toggleMin(); });
            top.appendChild(kLabel);
            top.appendChild(minBtn);
            top.appendChild(close);
            box.appendChild(top);
            var grip = movable(box, top, minBtn);
            if (sel && sel.kind === 'wire') {
                var w = model.wires.filter(function (x) { return x.from === sel.from && x.to === sel.to; })[0];
                var row = h('div', { class: 'pb-insp-row' });
                var path = h('div', { class: 'pb-insp-path' });
                var dot = h('span', { class: 'pb-swatch' });
                dot.style.background = w.color;
                path.appendChild(dot);
                path.appendChild(h('strong', {}, nodeName(w.from)));
                path.appendChild(h('span', { class: 'pb-arrow' }, w.kind === 'send' ? ' ⇢ ' : ' → '));
                path.appendChild(h('strong', {}, nodeName(w.to)));
                row.appendChild(path);
                if (w.kind === 'send') {
                    var fxId = w.to.slice(3), src = w.from.slice(4);
                    var lab = h('label', { class: 'pb-level' });
                    lab.appendChild(h('span', { class: 'pb-level-t' }, tx('routing.fx_livello')));
                    var sl = h('input', { type: 'range', min: '1', max: '100', value: String(Math.round(w.level * 100)), 'aria-label': tx('routing.fx_livello') });
                    var out = h('output', { class: 'pb-level-v' }, Math.round(w.level * 100) + '%');
                    var busy = false, pending = null;
                    var push = function (v, final) {
                        var inst = fxInst(fxId);
                        if (!inst) return;
                        if (busy) { pending = { value: v, final: final }; return; }
                        busy = true;
                        var track = /^matape_t(\d+)$/.exec(src), req;
                        if (track) {
                            var levels = {}; levels[fxId] = v / 100;
                            req = http.request('PATCH', '/api/mixer/track/' + (16 + Number(track[1])), { sends: levels, save: !!final });
                        } else {
                            var sends = Object.assign({}, inst.sends);
                            sends[src] = v / 100;
                            inst.sends = sends;
                            req = fxPost(fxId, { sends: sends, save: !!final }, true);
                        }
                        req.then(function (r) {
                            if (track && !r.ok) fail(r);
                            busy = false;
                            if (pending !== null) {
                                var q = pending; pending = null; push(q.value, q.final);
                            } else if (final) { if (track) refreshStatus(); draw(true); }
                        });
                    };
                    sl.addEventListener('input', function () { out.textContent = sl.value + '%'; push(+sl.value, false); });
                    sl.addEventListener('change', function () { push(+sl.value, true); });
                    lab.appendChild(sl);
                    lab.appendChild(out);
                    row.appendChild(lab);
                }
                var cutBtn = h('button', { type: 'button', class: 'pb-btn pb-btn-danger' });
                cutBtn.appendChild(h('i', { class: 'fas fa-cut', 'aria-hidden': 'true' }));
                cutBtn.appendChild(doc.createTextNode(' ' + tx('patch.scollega')));
                var isFxOut = w.from.indexOf('fx:') === 0 && w.to.indexOf('fx:') !== 0;   // effetto -> effetto si stacca: esce dove usciva l'altro
                if (isFxOut) { cutBtn.disabled = true; cutBtn.title = tx('patch.uscita_fx_sposta'); }
                cutBtn.addEventListener('click', function () { edit('disconnect', w.from, w.to); });
                row.appendChild(cutBtn);
                box.appendChild(row);
                if (isFxOut) box.appendChild(h('p', { class: 'pb-hint' }, tx('patch.uscita_fx_sposta')));
                if (card && card.destroy) card.destroy();
                card = null;
                inspSig = null;
            } else if (sel && sel.kind === 'fx') {
                var inst = fxInst(sel.id), list = fxList();
                var head = h('div', { class: 'pb-insp-row' });
                var ttl = h('div', { class: 'pb-insp-title' });
                var sw = h('span', { class: 'pb-swatch' });
                sw.style.background = FX_COLORS[inst.type];
                ttl.appendChild(sw);
                var base = fxLabel(Object.assign({}, inst, { name: '' }), list);
                var nameIn = h('input', { type: 'text', class: 'pb-name', maxlength: '24', value: inst.name || '', placeholder: base,
                    'aria-label': tx('patch.nome_effetto'), title: tx('patch.nome_effetto') });
                function rename() {
                    var v = nameIn.value.replace(/\s+/g, ' ').trim();
                    if (v !== (inst.name || '')) fxPost(inst.id, { name: v });
                }
                nameIn.addEventListener('change', rename);
                nameIn.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); nameIn.blur(); } });
                ttl.appendChild(nameIn);
                ttl.appendChild(h('i', { class: 'fas fa-pen pb-name-ic', 'aria-hidden': 'true' }));
                head.appendChild(ttl);
                if (P.sendOk(inst.type)) {
                    var seg = h('div', { class: 'pb-seg', role: 'group', 'aria-label': tx('patch.modo') });
                    [['insert', tx('patch.insert')], ['send', tx('patch.send')]].forEach(function (m) {
                        var b = h('button', { type: 'button', 'aria-pressed': inst.mode === m[0] ? 'true' : 'false' }, m[1]);
                        b.addEventListener('click', function () { if (inst.mode !== m[0]) fxPost(inst.id, { mode: m[0] }); });
                        seg.appendChild(b);
                    });
                    head.appendChild(seg);
                }
                var del = h('button', { type: 'button', class: 'pb-btn pb-btn-danger' });
                del.appendChild(h('i', { class: 'fas fa-trash-alt', 'aria-hidden': 'true' }));
                del.appendChild(doc.createTextNode(' ' + tx('routing.fx_elimina')));
                del.addEventListener('click', function () { removeFx(inst.id); });
                head.appendChild(del);
                box.appendChild(head);
                var sig = inst.id + '|' + fxLabel(inst, list);
                if (!card || inspSig !== sig) {
                    inspSig = sig;
                    if (card && card.destroy) card.destroy();
                    card = MS.fxCard.create({ inst: inst, title: fxLabel(inst, list), api: http, errorText: errText, compact: false, presets: true,
                        sourceLabel: function (id) { var x = (data.sources || []).filter(function (q) { return q.id === id; })[0]; return x ? x.label : id; },
                        onParams: function (p) { inst.params = Object.assign({}, inst.params, p); draw(true); },
                        say: function (m, k) { note = { text: m, kind: k || 'info' }; draw(true); },
                        onBlocked: function () { note = { text: tx('live.fx_non_disponibile'), kind: 'warn' }; draw(true); },
                        onToggle: function (on) { inst.on = on; draw(true); setTimeout(refreshStatus, 400); changed(); } });
                }
                card.update(inst, !!(data.fx && data.fx.present));
                box.appendChild(card.el);
            } else {
                if (card && card.destroy) card.destroy();
                card = null;
                inspSig = null;
            }
            box.appendChild(grip);
            return box;
        }

        function draw(force) {
            panel.classList.toggle('is-patch', tab === 'patch');
            if (tab === 'patch') {
                // patchInput(): quali sorgenti compaiono (tracce audio, FluidSynth in uso) dipende da daw/parts, non solo dai dati del server.
                var pin = patchInput();
                var psig = 'p|' + JSON.stringify([data.routes, data.fx, data.jack, data.sources, sel, armedPort, note, data.running, focus,
                    [pin.used, pin.fluidRev, pin.audioTracks, pin.trackOutputs]]);
                if (!force && psig === lastSig) return;
                lastSig = psig;
                keepView();
                body.textContent = '';
                body.appendChild(header());
                drawPatch();
                return;
            }
            drawMap(force);
        }

        function drawMap(force) {
            var g = graph();
            var sig = signature(g) + '|' + JSON.stringify([data.jack, data.fx, focus]);
            if (!force && sig === lastSig) return;
            lastSig = sig;
            body.textContent = '';
            body.appendChild(header());
            if (!g.nodes.some(function (n) { return n.col === 1; })) {
                body.appendChild(h('p', { class: 'ms-note' }, tx('routing.nessuna_traccia')));
                return;
            }
            if (focus && !g.nodes.some(function (n) { return n.id === focus; })) focus = null;
            if (focus) {
                var name = g.nodes.filter(function (n) { return n.id === focus; })[0].label;
                g = focusGraph(g, focus);
                placeFocusBar(focusBar(name, null, null));
            }
            var L = layout(g);
            laidOut = { graph: g };
            var wrap = h('div', { class: 'rt-scroll' + (focusAnim ? ' is-focusing' : '') });
            focusAnim = false;
            var svg = s('svg', { viewBox: '0 0 ' + L.width + ' ' + L.height, width: L.width, height: L.height, class: 'rt-svg', role: 'group', 'aria-label': tx('routing.mappa_aria') });
            var heads = { 0: tx('routing.ingressi'), 1: tx('routing.tracce'), 2: tx('routing.suonano_con'), 3: tx('routing.effetti'), 4: tx('routing.uscite_audio') };
            L.cols.forEach(function (c) { svg.appendChild(s('text', { x: c.x, y: 18, class: 'rt-head' }, heads[c.col])); });
            L.edges.forEach(function (e) {
                svg.appendChild(s('path', { d: e.d, class: 'rt-edge rt-' + e.kind + (e.warn ? ' rt-warn' : ''), 'data-from': e.from, 'data-to': e.to }));
            });
            L.nodes.forEach(function (n) {
                var gEl = s('g', { class: 'rt-node rt-k-' + n.kind + (n.warn ? ' rt-warn' : '') + (n.off ? ' rt-off' : '') + '', 'data-node': n.id, tabindex: '0', role: 'button',
                    'aria-label': n.label + (n.sub ? ', ' + n.sub : '') + (n.warn ? ', ' + tx('routing.attenzione') : '') });
                gEl.appendChild(s('rect', { x: n.x, y: n.y, width: n.w, height: n.h, rx: 12 }));
                gEl.appendChild(s('text', { x: n.x + 14, y: n.y + (n.sub ? 20 : 28), class: 'rt-label' }, cut(n.label, 20)));
                if (n.sub) gEl.appendChild(s('text', { x: n.x + 14, y: n.y + 36, class: 'rt-sub' }, cut(n.sub, 26)));
                if (n.warn) gEl.appendChild(s('text', { x: n.x + n.w - 14, y: n.y + 28, class: 'rt-flag', 'text-anchor': 'end' }, '⚠'));
                gEl.appendChild(s('title', {}, n.label + (n.sub ? ' · ' + n.sub : '')));
                if (n.id !== focus) {                        // imbuto nell'angolo: il tocco sul nodo continua ad aprire la schermata
                    var label = tx('patch.solo_aiuto', { nome: n.label });
                    var fb = s('g', { class: 'rt-filter', 'data-focus': n.id, tabindex: '0', role: 'button', 'aria-label': label });
                    var cx = n.x + n.w - 3, cy = n.y + 3;
                    fb.appendChild(s('circle', { cx: cx, cy: cy, r: 17, class: 'rt-filter-hit' }));
                    fb.appendChild(s('circle', { cx: cx, cy: cy, r: 10, class: 'rt-filter-bg' }));
                    fb.appendChild(s('path', { d: 'M' + (cx - 5) + ' ' + (cy - 4) + 'h10l-4 4.5v4.5l-2-1.5v-3z', class: 'rt-filter-ic' }));
                    fb.appendChild(s('title', {}, label));
                    gEl.appendChild(fb);
                }
                svg.appendChild(gEl);
            });
            wrap.appendChild(svg);
            body.appendChild(wrap);
            body.appendChild(h('p', { class: 'rt-hint ms-note' }, tx('routing.tocca_un_nodo')));
            var lg = h('div', { class: 'rt-legend' });
            lg.appendChild(h('span', { class: 'rt-lg rt-lg-midi' }, tx('routing.legenda_midi')));
            lg.appendChild(h('span', { class: 'rt-lg rt-lg-audio' }, tx('routing.legenda_audio')));
            lg.appendChild(h('span', { class: 'rt-lg rt-lg-send' }, tx('routing.legenda_send')));
            lg.appendChild(h('span', { class: 'rt-lg rt-lg-warn' }, tx('routing.attenzione')));
            body.appendChild(lg);

            wrap.addEventListener('pointerover', function (e) { var n = e.target.closest ? e.target.closest('[data-node]') : null; highlight(wrap, n ? n.getAttribute('data-node') : null); });
            wrap.addEventListener('pointerleave', function () { highlight(wrap, null); });
            wrap.addEventListener('focusin', function (e) { var n = e.target.closest ? e.target.closest('[data-node]') : null; highlight(wrap, n ? n.getAttribute('data-node') : null); });
            wrap.addEventListener('focusout', function () { highlight(wrap, null); });
            wrap.addEventListener('click', function (e) {
                var fb = e.target.closest ? e.target.closest('[data-focus]') : null;
                if (fb) { setFocus(fb.getAttribute('data-focus')); return; }
                var n = e.target.closest ? e.target.closest('[data-node]') : null;
                if (!n) return;
                var id = n.getAttribute('data-node');
                var found = laidOut.graph.nodes.filter(function (x) { return x.id === id; })[0];
                if (!found) return;
                if (found.kind === 'fx') { tab = 'patch'; sel = { kind: 'fx', id: found.fxId }; draw(true); }   // l'effetto si regola nella patchbay
                else openTarget(found.open);
            });
            wrap.addEventListener('keydown', function (e) {
                if (e.key !== 'Enter' && e.key !== ' ') return;
                var n = e.target.closest ? e.target.closest('[data-focus], [data-node]') : null;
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
                data.mellotronOn = r.body.mellotron === true;
                data.dx7On = r.body.dx7 === true;
                data.amsynthOn = r.body.amsynth === true;
                data.matdrumOn = r.body.matdrum === true;
                data.cguitarOn = r.body.cguitar === true;
                data.fx = isObj(r.body.fx) && Array.isArray(r.body.fx.instances) ? r.body.fx : null;
                data.sources = Array.isArray(r.body.sources) ? r.body.sources : [];
                data.running = Array.isArray(r.body.running) ? r.body.running : [];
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
        // Pagine Patchbay | Mappa della navigazione in alto: scelgono la scheda (le schede interne restano nascoste).
        function pageTab(pg) {
            var want = pg === 'map' ? 'map' : pg === 'patch' ? 'patch' : null;
            if (!want || want === tab) return;
            tab = want; focus = null;
            if (sel && sel.kind !== 'fx') sel = null;
            try { root.localStorage.setItem(TAB_KEY, tab); } catch (e) { /* niente */ }
            if (!panel.hidden) draw(true);
        }
        doc.addEventListener('matsynth:pagechange', function (e) { pageTab(e.detail && e.detail.page); });
        pageTab(doc.body.getAttribute('data-page'));
        // Effetti cambiati da un altro tablet o da Suona (manopola rilasciata, accensione, collegamenti): si rilegge.
        if (http.on) http.on('fx_changed', function () { if (!panel.hidden) refreshStatus(); });
        // Un motore che si accende o si spegne a pannello aperto entra o esce dal grafo.
        if (http.on) http.on('engine_status', function () { if (!panel.hidden) refreshStatus(); });
        // Patchbay da tastiera: Canc scollega il cavo scelto, Esc lascia la scelta.
        doc.addEventListener('keydown', function (e) {
            if (panel.hidden) return;
            if (focus && e.key === 'Escape' && !(sel || armedPort)) { e.preventDefault(); e.stopPropagation(); setFocus(null); return; }
            if (tab !== 'patch' || !(sel || armedPort)) return;
            var t = e.target;
            if (t && /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)) return;
            if ((e.key === 'Delete' || e.key === 'Backspace') && sel && sel.kind === 'wire' && sel.from.indexOf('fx:') !== 0) {
                e.preventDefault();
                edit('disconnect', sel.from, sel.to);
            } else if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                sel = null; armedPort = null; note = null;
                draw(true);
            }
        }, true);
        state.subscribe('ports', function () { if (!panel.hidden) load(); });

        var wasVisible = !panel.hidden;
        new root.MutationObserver(function () {
            var visible = !panel.hidden;
            if (visible === wasVisible) return;
            wasVisible = visible;
            if (visible) load();
            else { gen += 1; clearTimeout(redrawTimer); cpuStop(); focus = null; }
        }).observe(panel, { attributes: true, attributeFilter: ['hidden'] });
    };

    return api;
});
