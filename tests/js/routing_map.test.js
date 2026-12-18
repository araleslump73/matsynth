'use strict';
// Mappa dei collegamenti (routing_map.js): grafo, disposizione e percorso evidenziato. Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const R = require('../../home/matteo/matsynth_web/static/js/routing_map.js');

const part = (id, inAlias, inCh, dest) => ({ part_id: id, input: { device_alias: inAlias, channel: inCh }, destination: dest });
const internal = (ch) => ({ kind: 'internal', device_alias: null, channel: ch });
const external = (alias, ch) => ({ kind: 'external', device_alias: alias, channel: ch });
const ids = (g, col) => g.nodes.filter(n => n.col === col).map(n => n.id).sort();
const ROUTES = { fluidsynth: ['1,2'], mug73: ['3,4'] };

function base(over) {
    return Object.assign({
        parts: [part(0, 'kb', null, internal(0)), part(1, 'kb', 1, external('mug73', 1)), part(2, 'fantom', 2, external('fantom', 2))],
        daw: { track_active: { 0: true, 1: true, 2: true } },
        devices: { kb: { label: 'Tastiera', input: 'available', output: 'unbound' }, fantom: { label: 'Fantom-08', input: 'available', output: 'available' } },
        routes: ROUTES, mug73On: true, jack: { running: true, outputs: 18 }, conflicts: [], nameOf: (p) => 'Suono ' + p.part_id
    }, over || {});
}

test('buildGraph: colonne ingressi, tracce, destinazioni e uscite audio', () => {
    const g = R.buildGraph(base());
    assert.deepEqual(ids(g, 0), ['i:fantom', 'i:kb']);
    assert.deepEqual(ids(g, 1), ['t0', 't1', 't2']);
    assert.deepEqual(ids(g, 2), ['d:fantom', 'd:mug73', 'd:pi']);
    assert.deepEqual(ids(g, 4), ['o:1,2', 'o:3,4']);
    const has = (a, b, kind) => g.edges.some(e => e.from === a && e.to === b && e.kind === kind);
    assert.ok(has('i:kb', 't0', 'midi') && has('t0', 'd:pi', 'midi') && has('d:pi', 'o:1,2', 'audio') && has('d:mug73', 'o:3,4', 'audio'));
    assert.equal(g.nodes.find(n => n.id === 't1').label, '2 · Suono 1');
    assert.equal(g.nodes.find(n => n.id === 'i:fantom').label, 'Fantom-08');
});

test('buildGraph: le tracce non in uso non compaiono, e senza ingresso non ha archi in entrata', () => {
    const g = R.buildGraph(base({ daw: { track_active: { 0: true, 1: false, 2: false } }, parts: [part(0, null, null, internal(0)), part(1, 'kb', 1, internal(1))] }));
    assert.deepEqual(ids(g, 1), ['t0']);
    assert.deepEqual(ids(g, 0), []);
    assert.ok(!g.edges.some(e => e.to === 't0'));
});

test('buildGraph: conflitti e sorgenti mute sono avvisi, strumenti staccati sono spenti', () => {
    const g = R.buildGraph(base({
        conflicts: [{ type: 'shared_destination', parts: [0, 2] }],
        routes: { fluidsynth: [], mug73: ['3,4'] },
        devices: { kb: { label: 'Tastiera', input: 'missing' }, fantom: { label: 'Fantom-08', input: 'available', output: 'available' } }
    }));
    const n = (id) => g.nodes.find(x => x.id === id);
    assert.ok(n('t0').warn && n('t2').warn && !n('t1').warn);
    assert.ok(g.edges.find(e => e.from === 't0' && e.to === 'd:pi').warn);
    assert.ok(n('d:pi').warn && n('d:pi').sub, 'FluidSynth senza uscita');
    assert.ok(n('i:kb').off && !n('i:fantom').off);
    assert.deepEqual(ids(g, 4), ['o:3,4']);
});

test('buildGraph: senza dati audio niente colonna uscite; Mug-73 spento non ha uscite; coppie fuori scheda', () => {
    assert.deepEqual(ids(R.buildGraph(base({ routes: null })), 4), []);
    const off = R.buildGraph(base({ mug73On: false }));
    assert.ok(off.nodes.find(n => n.id === 'd:mug73').off);
    assert.deepEqual(ids(off, 4), ['o:1,2']);
    const small = R.buildGraph(base({ jack: { running: true, outputs: 2 } }));
    assert.ok(small.nodes.find(n => n.id === 'o:3,4').off);
    const stopped = R.buildGraph(base({ jack: { running: false, outputs: 0 } }));
    assert.ok(stopped.nodes.find(n => n.id === 'o:1,2').sub);
});

test('layout: colonne vuote non occupano spazio, i nodi stanno dentro il disegno, gli archi partono dal lato destro', () => {
    const g = R.buildGraph(base({ routes: null }));
    const L = R.layout(g);
    assert.equal(L.cols.length, 3);
    assert.equal(L.nodes.length, g.nodes.length);
    L.nodes.forEach(n => {
        assert.ok(n.x >= 0 && n.x + n.w <= L.width, n.id + ' orizzontale');
        assert.ok(n.y >= 0 && n.y + n.h <= L.height, n.id + ' verticale');
    });
    const t0 = L.nodes.find(n => n.id === 't0');
    const e = L.edges.find(x => x.from === 't0');
    assert.ok(e.d.startsWith('M' + (t0.x + t0.w) + ' '));
    const col = (c) => L.nodes.filter(n => n.col === c);
    col(1).forEach((n, i, a) => { if (i) assert.ok(n.y > a[i - 1].y, 'tracce in ordine'); });
});

test('layout: grafo vuoto non rompe', () => {
    const L = R.layout(R.buildGraph({ parts: [] }));
    assert.deepEqual(L.nodes, []);
    assert.ok(L.width >= 320);
});

test('related: solo il percorso a monte e a valle, non i fratelli', () => {
    const g = R.buildGraph(base());
    const rel = Object.keys(R.related(g, 't0')).sort();
    assert.deepEqual(rel, ['d:pi', 'i:kb', 'o:1,2', 't0']);
    assert.ok(!R.related(g, 't0')['t1'], 'la traccia 2 ha lo stesso ingresso ma non e\' sul percorso');
    assert.ok(R.related(g, 'o:3,4')['t1'] && R.related(g, 'o:3,4')['d:mug73']);
});

test('signature: cambia solo se cambia il disegno', () => {
    const a = R.signature(R.buildGraph(base()));
    assert.equal(a, R.signature(R.buildGraph(base())));
    assert.notEqual(a, R.signature(R.buildGraph(base({ conflicts: [{ type: 'shared_input', parts: [0, 1] }] }))));
});

test('buildGraph: piano elettrico come sorgente audio', () => {
    const g = R.buildGraph(base({ parts: [part(0, 'kb', null, external('epiano', 0))], epianoOn: true, routes: { epiano: ['5,6'] } }));
    assert.deepEqual(ids(g, 2), ['d:epiano']);
    assert.ok(g.edges.some(e => e.from === 'd:epiano' && e.to === 'o:5,6' && e.kind === 'audio'));
    assert.equal(R.buildGraph(base({ parts: [part(0, 'kb', null, external('epiano', 0))], epianoOn: false })).nodes.find(n => n.id === 'd:epiano').off, true);
});

const inst = (id, over) => Object.assign({ id, type: id.replace(/\d+$/, ''), mode: 'insert', on: true, params: {}, sources: [], sends: {}, out: '1,2' }, over || {});
const FXP = (instances, present) => ({ instances, present: present !== false });

test('buildGraph: un insert prende la sorgente e le toglie il collegamento diretto verso la sua coppia', () => {
    const fx = FXP([inst('eq1', { sources: ['fluidsynth'] })]);
    const g = R.buildGraph(base({ fx }));
    assert.deepEqual(ids(g, 3), ['f:eq1']);
    const has = (a, b, kind) => g.edges.some(e => e.from === a && e.to === b && (!kind || e.kind === kind));
    assert.ok(has('d:pi', 'f:eq1', 'audio') && has('f:eq1', 'o:1,2') && !has('d:pi', 'o:1,2'));
    assert.ok(has('d:mug73', 'o:3,4'), 'una sorgente non elencata resta dritta');
    const rel = R.related(g, 'd:pi');
    assert.ok(rel['f:eq1'] && rel['o:1,2'] && !rel['o:3,4']);
});

test('buildGraph: effetti sempre visibili anche senza collegamenti; spento o matfx assente non toccano le sorgenti', () => {
    let g = R.buildGraph(base({ fx: FXP([inst('eq1'), inst('rev1', { type: 'rev' })]) }));
    assert.deepEqual(ids(g, 3), ['f:eq1', 'f:rev1']);
    assert.equal(g.nodes.find(n => n.id === 'f:eq1').label, 'EQ');
    g = R.buildGraph(base({ fx: FXP([inst('eq1', { sources: ['fluidsynth'], on: false })]) }));
    assert.ok(g.nodes.find(n => n.id === 'f:eq1').off);
    assert.ok(g.edges.some(e => e.from === 'd:pi' && e.to === 'o:1,2'));
    g = R.buildGraph(base({ fx: FXP([inst('eq1', { sources: ['fluidsynth'] })], false) }));     // matfx non nel grafo JACK
    assert.ok(g.nodes.find(n => n.id === 'f:eq1').off);
    assert.ok(g.edges.some(e => e.from === 'd:pi' && e.to === 'o:1,2') && !g.edges.some(e => e.to === 'f:eq1'));
    g = R.buildGraph(base({ jack: { running: false }, fx: FXP([inst('eq1', { sources: ['fluidsynth'] })], false) }));   // JACK spento: vale l'intenzione salvata
    assert.ok(g.edges.some(e => e.from === 'd:pi' && e.to === 'f:eq1'));
});

test('buildGraph: catena, send e effetto spento nella catena', () => {
    const chain = [inst('eq1', { sources: ['fluidsynth'], out: 'fx:rev1' }), inst('rev1', { out: '1,2' })];
    let g = R.buildGraph(base({ fx: FXP(chain) }));
    const has = (a, b, kind) => g.edges.some(e => e.from === a && e.to === b && (!kind || e.kind === kind));
    assert.ok(has('d:pi', 'f:eq1') && has('f:eq1', 'f:rev1') && has('f:rev1', 'o:1,2') && !has('f:eq1', 'o:1,2'));
    chain[1].on = false;                                          // il riverbero spento si salta
    g = R.buildGraph(base({ fx: FXP(chain) }));
    assert.ok(g.edges.some(e => e.from === 'f:eq1' && e.to === 'o:1,2'));
    g = R.buildGraph(base({ fx: FXP([inst('rev1', { mode: 'send', sends: { mug73: 0.4, fluidsynth: 0 }, out: '5,6' })]) }));
    assert.ok(g.edges.some(e => e.from === 'd:mug73' && e.to === 'f:rev1' && e.kind === 'send'));
    assert.ok(g.edges.some(e => e.from === 'd:mug73' && e.to === 'o:3,4'), 'il send non toglie il diretto');
    assert.ok(!g.edges.some(e => e.to === 'f:rev1' && e.from === 'd:pi'), 'livello 0: nessun collegamento');
    assert.ok(g.edges.some(e => e.from === 'f:rev1' && e.to === 'o:5,6'));
    assert.equal(g.nodes.find(n => n.id === 'f:rev1').label, 'Riverbero');
});

test('buildGraph: una sorgente muta non entra negli effetti; piu\' istanze dello stesso tipo si numerano', () => {
    const g = R.buildGraph(base({ routes: { fluidsynth: [], mug73: ['3,4'] }, fx: FXP([inst('eq1', { sources: ['fluidsynth'] }), inst('eq2', { sources: ['mug73'], out: '3,4' })]) }));
    assert.ok(!g.edges.some(e => e.from === 'd:pi'));
    assert.deepEqual(g.nodes.filter(n => n.kind === 'fx').map(n => n.label), ['EQ 1', 'EQ 2']);
});

test('sourcePlan e fxFinalPair come in fx_link.py', () => {
    const list = [inst('eq1', { sources: ['mug73'], out: 'fx:rev1' }), inst('rev1', { out: '5,6' })];
    assert.equal(R.fxFinalPair(list, list[0]), '5,6');
    assert.deepEqual(R.fxResolve(list, list[0]), { kind: 'fx', v: 'rev1' });
    assert.deepEqual(R.sourcePlan('mug73', ['1,2', '5,6'], list), { direct: ['1,2'], inserts: ['eq1'], sends: [] });
    assert.deepEqual(R.sourcePlan('mug73', [], list), { direct: [], inserts: [], sends: [] });
    const loop = [inst('a1', { out: 'fx:b1' }), inst('b1', { out: 'fx:a1' })];
    assert.equal(R.fxFinalPair(loop, loop[0]), '1,2');                   // un ciclo non blocca il disegno
});

// Patchbay (come il Graph di qjackctl): nodi con porte, cavi da uscita a ingresso.
const FX = (over) => Object.assign({ id: 'eq1', type: 'eq', mode: 'insert', on: true, params: { low: 3, mid: 0, high: -2 }, sources: [], sends: {}, out: '1,2' }, over);
function patchIn(over) {
    return Object.assign({
        routes: { fluidsynth: ['1,2'], mug73: ['3,4', '1,2'], organ: [] },
        fx: { present: true, instances: [FX({ sources: ['mug73'], out: 'fx:rev1' }), FX({ id: 'rev1', type: 'rev', params: {} }),
            FX({ id: 'rev2', type: 'rev', mode: 'send', on: false, params: {}, sends: { fluidsynth: 0.4 }, out: '3,4' })] },
        sources: [{ id: 'fluidsynth', label: 'FluidSynth' }, { id: 'mug73', label: 'Mug-73' }, { id: 'organ', label: 'Organo' }],
        on: { mug73: true, organ: false }, jack: { running: true, outputs: 4 }
    }, over || {});
}

test('patchModel: nodi con porte, cavi come si vedono (insert prende il diretto, send col livello, spenti attenuati)', () => {
    const m = R.patchModel(patchIn());
    assert.deepEqual(m.nodes.map(n => n.id), ['src:fluidsynth', 'src:mug73', 'fx:eq1', 'fx:rev1', 'fx:rev2', 'sys']);
    const sys = m.nodes.find(n => n.id === 'sys');
    assert.deepEqual(sys.ins, ['out:1,2', 'out:3,4']);
    assert.deepEqual(sys.outs, []);
    const w = m.wires.map(x => x.from + '>' + x.to + (x.kind === 'send' ? ' send ' + x.level : '') + (x.dim ? ' dim' : ''));
    assert.deepEqual(w, ['src:fluidsynth>out:1,2', 'src:fluidsynth>fx:rev2 send 0.4 dim', 'src:mug73>out:3,4', 'src:mug73>fx:eq1',
        'fx:eq1>fx:rev1', 'fx:rev1>out:1,2', 'fx:rev2>out:3,4 dim']);
});

test('patchModel: FluidSynth e tracce audio compaiono solo se usati (progetto nuovo = nessun collegamento)', () => {
    const none = R.patchModel(patchIn({ fx: { present: true, instances: [] }, on: {}, used: { fluidsynth: false, matape: false },
        sources: [{ id: 'fluidsynth', label: 'FluidSynth' }, { id: 'matape', label: 'Tracce audio' }] }));
    assert.deepEqual(none.nodes.map(n => n.id), ['sys']);
    assert.equal(none.wires.length, 0);
    const one = R.patchModel(patchIn({ fx: { present: true, instances: [] }, on: {}, used: { fluidsynth: true, matape: false },
        sources: [{ id: 'fluidsynth', label: 'FluidSynth' }, { id: 'matape', label: 'Tracce audio' }] }));
    assert.deepEqual(one.nodes.map(n => n.id), ['src:fluidsynth', 'sys']);
    // un effetto collegato a una sorgente la tiene in vista anche senza tracce
    const wired = R.patchModel(patchIn({ used: { fluidsynth: false, matape: false } }));
    assert.ok(wired.nodes.some(n => n.id === 'src:fluidsynth'));
});

test('patchModel: una traccia audio con effetti solo suoi ha il suo nodo e il suo cavo', () => {
    const fx = { present: true, instances: [{ id: 'comp1', type: 'comp', mode: 'insert', on: true, sources: ['matape_t1'], sends: {}, out: '1,2', params: {} }] };
    const m = R.patchModel(patchIn({ fx, on: {}, used: { fluidsynth: false, matape: false },
        audioIds: [1],
        sources: [{ id: 'fluidsynth', label: 'FluidSynth' }, { id: 'matape', label: 'Tracce audio' }] }));
    const n = m.nodes.find(x => x.id === 'src:matape_t1');
    assert.ok(n && n.kind === 'src' && n.outs[0] === 'src:matape_t1');
    assert.ok(m.wires.some(w => w.from === 'src:matape_t1' && w.to === 'fx:comp1'));
});

test('patchModel: riferimenti a tracce audio assenti non creano nodi o cavi fantasma', () => {
    const fx = { present: true, instances: [FX({ sources: ['matape_t0', 'matape_t1'] })] };
    const m = R.patchModel(patchIn({ fx, audioIds: [1], on: {}, used: { matape: true },
        sources: [{ id: 'matape', label: 'Tracce audio' }] }));
    assert.ok(!m.nodes.some(n => n.id === 'src:matape_t0'));
    assert.ok(!m.wires.some(w => w.from === 'src:matape_t0'));
    assert.ok(m.nodes.some(n => n.id === 'src:matape_t1'));
    assert.ok(m.wires.some(w => w.from === 'src:matape_t1' && w.to === 'fx:eq1'));
    const empty = R.patchModel(patchIn({ fx, audioIds: [], on: {}, used: { matape: false },
        sources: [{ id: 'matape', label: 'Tracce audio' }] }));
    assert.ok(!empty.nodes.some(n => n.id.startsWith('src:matape_t')));
    assert.ok(!empty.wires.some(w => w.from.startsWith('src:matape_t')));
});

test('patchModel: una traccia nel mix mostra il passaggio interno anziche cavi duplicati', () => {
    const ins = (id, sources, out) => ({ id, type: 'comp', mode: 'insert', on: true, sources, sends: {}, out, params: {} });
    const src = [{ id: 'fluidsynth', label: 'FluidSynth' }, { id: 'matape', label: 'Tracce audio' }];
    const m = R.patchModel(patchIn({ routes: { matape: ['1,2', '3,4'] }, on: {}, used: { matape: true }, sources: src, audioIds: [0, 1],
        fx: { present: true, instances: [ins('comp1', ['matape'], '1,2'), ins('comp2', ['matape_t1'], '3,4')] } }));
    const w = m.wires.map(x => x.from + '>' + x.to);
    assert.ok(m.wires.some(x => x.from === 'src:matape_t0' && x.to === 'src:matape' && x.kind === 'mix'));
    assert.ok(w.includes('src:matape>fx:comp1') && w.includes('src:matape>out:3,4'));
    assert.ok(!w.includes('src:matape_t0>fx:comp1') && !w.includes('src:matape_t0>out:3,4'));
    assert.ok(!w.includes('src:matape_t0>out:1,2') && !w.includes('src:matape_t0>fx:comp2'));
    assert.ok(w.includes('src:matape_t1>fx:comp2') && !w.includes('src:matape_t1>fx:comp1'));       // ha l'uscita sua: non e' nel mix
});

test('patchModel: uscita propria di una traccia non cambia le altre tracce del mix', () => {
    const src = [{ id: 'fluidsynth', label: 'FluidSynth' }, { id: 'matape', label: 'Tracce audio' }];
    const m = R.patchModel(patchIn({ routes: { matape: ['1,2'] }, on: {}, used: { matape: true }, sources: src,
        audioIds: [0, 1], trackOutputs: { matape_t1: '3,4' },
        fx: { present: true, instances: [] } }));
    const w = m.wires.map(x => x.from + '>' + x.to);
    assert.ok(w.includes('src:matape_t0>src:matape'));
    assert.ok(w.includes('src:matape_t1>out:3,4'));
    assert.ok(w.includes('src:matape>out:1,2'));
    assert.ok(!w.includes('src:matape_t1>out:1,2'));
});

test('patchModel: nomi e send appartengono alle singole tracce', () => {
    const fx = { present: true, instances: [FX({ id: 'rev1', type: 'rev', mode: 'send', sends: { matape_aux0: 1 } })] };
    const m = R.patchModel(patchIn({ routes: { matape: ['1,2'] }, fx, on: {}, used: { matape: true },
        sources: [{ id: 'matape', label: 'Tracce audio' }], audioIds: [0, 1],
        audioTracks: [{ id: 0, name: 'Voce', sends: { rev1: 0.3 } }, { id: 1, name: 'Basso', sends: {} }] }));
    assert.equal(m.nodes.find(n => n.id === 'src:matape_t0').label, 'Voce');
    assert.equal(m.nodes.find(n => n.id === 'src:matape_t1').label, 'Basso');
    assert.ok(m.wires.some(w => w.from === 'src:matape_t0' && w.to === 'fx:rev1' && w.kind === 'send' && w.level === 0.3));
    assert.ok(!m.wires.some(w => w.from === 'src:matape_t1' && w.to === 'fx:rev1'));
});

test('patchModel: insert disattivato ripristina la propria uscita senza rientrare nel mix', () => {
    const m = R.patchModel(patchIn({ routes: { matape: ['1,2'] }, on: {}, used: { matape: true },
        sources: [{ id: 'matape', label: 'Tracce audio' }], audioIds: [0], trackOutputs: { matape_t0: '3,4' },
        fx: { present: true, instances: [FX({ sources: ['matape_t0'], on: false })] } }));
    assert.ok(m.wires.some(w => w.from === 'src:matape_t0' && w.to === 'out:3,4'));
    assert.ok(!m.wires.some(w => w.from === 'src:matape_t0' && w.to === 'out:1,2'));
    const shared = R.patchModel(patchIn({ routes: { matape: ['1,2'] }, on: {}, used: { matape: true },
        sources: [{ id: 'matape', label: 'Tracce audio' }], audioIds: [0],
        fx: { present: true, instances: [FX({ sources: ['matape_t0'], on: false })] } }));
    assert.ok(shared.wires.some(w => w.from === 'src:matape_t0' && w.to === 'out:1,2' && w.kind === 'fallback'));
});

test('patchModel: sorgente muta in avviso, uscite usate ma assenti dalla scheda in avviso, matfx assente = tutto in bypass', () => {
    const m = R.patchModel(patchIn({ routes: { fluidsynth: [], mug73: ['7,8'] }, fx: { present: false, instances: [FX({ sources: ['mug73'], out: '7,8' })] } }));
    assert.ok(m.nodes.find(n => n.id === 'src:fluidsynth').warn);
    const sys = m.nodes.find(n => n.id === 'sys');
    assert.deepEqual(sys.ins, ['out:1,2', 'out:3,4', 'out:7,8']);
    assert.deepEqual(sys.portWarn, [false, false, true]);
    assert.ok(m.nodes.find(n => n.id === 'fx:eq1').off);
    assert.ok(m.wires.some(x => x.from === 'src:mug73' && x.to === 'out:7,8' && !x.dim));      // in bypass il suono va dritto
    assert.ok(m.wires.some(x => x.from === 'src:mug73' && x.to === 'fx:eq1' && x.dim));
});

test('layoutPatch: colonne sorgenti -> effetti in catena -> scheda; le posizioni salvate vincono', () => {
    const m = R.patchModel(patchIn());
    const L = R.layoutPatch(m, {});
    const x = id => L.nodes.find(n => n.id === id).x;
    assert.ok(x('src:mug73') < x('fx:eq1') && x('fx:eq1') < x('fx:rev1') && x('fx:rev1') < x('sys'));
    const L2 = R.layoutPatch(m, { 'fx:eq1': { x: 900, y: 500 }, sys: { x: 'boh' } });
    const eq = L2.nodes.find(n => n.id === 'fx:eq1');
    assert.deepEqual([eq.x, eq.y], [900, 500]);
    assert.ok(L2.width >= 900 + R.PB.W && L2.height >= 500 + eq.h);
    assert.equal(L2.nodes.find(n => n.id === 'sys').x, x('sys'));
    const p = R.portXY(eq, 'out', 0);
    assert.deepEqual([p.x, p.y], [900 + R.PB.W, 500 + R.PB.HEAD + R.PB.ROW / 2]);
    assert.match(R.wirePath(0, 0, 100, 50), /^M0\.0 0\.0 C/);
});

test('patchModel: catena chitarra comp -> drive -> cab -> chorus -> delay, colori e nomi dei pedali', () => {
    const chain = ['comp', 'drive', 'cab', 'chorus', 'delay'].map((t, k, a) => FX({ id: t + '1', type: t, params: {}, out: k + 1 < a.length ? 'fx:' + a[k + 1] + '1' : '1,2',
        sources: k ? [] : ['cguitar'], on: t !== 'cab' }));
    const m = R.patchModel(patchIn({ routes: { cguitar: ['1,2'] }, on: { cguitar: true }, sources: [{ id: 'cguitar', label: 'Chitarra' }],
        fx: { present: true, instances: chain } }));
    assert.deepEqual(m.nodes.filter(n => n.kind === 'fx').map(n => n.id), ['fx:comp1', 'fx:drive1', 'fx:cab1', 'fx:chorus1', 'fx:delay1']);
    const colors = m.nodes.filter(n => n.kind === 'fx').map(n => n.color);
    assert.equal(new Set(colors).size, 5, 'ogni tipo ha il suo colore');
    const w = m.wires.map(x => x.from + '>' + x.to + (x.dim ? ' dim' : ''));
    assert.deepEqual(w, ['src:cguitar>fx:comp1', 'fx:comp1>fx:drive1', 'fx:drive1>fx:cab1', 'fx:cab1>fx:chorus1 dim', 'fx:chorus1>fx:delay1', 'fx:delay1>out:1,2']);
    assert.equal(m.nodes.find(n => n.id === 'fx:cab1').off, true);
    assert.ok(!/\d$/.test(R.fxLabel(chain[1], chain)));
    const two = chain.concat([FX({ id: 'drive2', type: 'drive', params: {} })]);
    assert.match(R.fxLabel(two[1], two), /1$/);
});

test('focusPatch: solo il percorso scelto; dell uscita restano le coppie raggiunte, senza il diretto estraneo', () => {
    const m = R.patchModel(patchIn({ routes: { fluidsynth: ['1,2'], mug73: ['3,4'] }, fx: { present: true, instances: [] }, on: { mug73: true } }));
    const f = R.focusPatch(m, 'out:3,4');
    assert.deepStrictEqual(f.nodes.map((n) => n.id), ['src:mug73', 'sys']);
    assert.deepStrictEqual(f.nodes[1].ins, ['out:3,4']);
    assert.strictEqual(f.nodes[1].portLabels.length, 1);
    assert.deepStrictEqual(f.wires.map((w) => w.from + '>' + w.to), ['src:mug73>out:3,4']);
    assert.deepStrictEqual(R.focusPatch(m, 'src:fluidsynth').nodes.map((n) => n.id), ['src:fluidsynth', 'sys']);
});

test('focusGraph: a monte e a valle, senza i fratelli', () => {
    const g = { nodes: ['i', 't1', 't2', 'a', 'b'].map((id) => ({ id })), edges: [
        { from: 'i', to: 't1' }, { from: 'i', to: 't2' }, { from: 't1', to: 'a' }, { from: 't2', to: 'b' }] };
    const f = R.focusGraph(g, 't1');
    assert.deepStrictEqual(f.nodes.map((n) => n.id), ['i', 't1', 'a']);
    assert.strictEqual(f.edges.length, 2);
});
