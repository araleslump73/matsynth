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
    assert.deepEqual(ids(g, 5), ['o:1,2', 'o:3,4']);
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
    assert.deepEqual(ids(g, 5), ['o:3,4']);
});

test('buildGraph: senza dati audio niente colonna uscite; Mug-73 spento non ha uscite; coppie fuori scheda', () => {
    assert.deepEqual(ids(R.buildGraph(base({ routes: null })), 5), []);
    const off = R.buildGraph(base({ mug73On: false }));
    assert.ok(off.nodes.find(n => n.id === 'd:mug73').off);
    assert.deepEqual(ids(off, 5), ['o:1,2']);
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

test('buildGraph: le sorgenti sulla coppia dell\'EQ passano dal nodo EQ, le altre vanno dritte', () => {
    const eq = { enabled: true, pair: '1,2', present: true };
    const g = R.buildGraph(base({ eq }));
    assert.deepEqual(ids(g, 3), ['e:eq']);
    const has = (a, b) => g.edges.some(e => e.from === a && e.to === b);
    assert.ok(has('d:pi', 'e:eq') && has('e:eq', 'o:1,2') && !has('d:pi', 'o:1,2'));
    assert.ok(has('d:mug73', 'o:3,4'));
    const rel = R.related(g, 'd:pi');
    assert.ok(rel['e:eq'] && rel['o:1,2'] && !rel['o:3,4']);
});

test('buildGraph: senza EQ (spento o non nel grafo JACK) niente nodo e collegamenti diretti', () => {
    [null, { enabled: false, pair: '1,2', present: true }, { enabled: true, pair: '1,2', present: false }].forEach(eq => {
        const g = R.buildGraph(base({ eq }));
        assert.deepEqual(ids(g, 3), []);
        assert.ok(g.edges.some(e => e.from === 'd:pi' && e.to === 'o:1,2'));
    });
    // JACK spento: vale l'intenzione salvata
    assert.deepEqual(ids(R.buildGraph(base({ jack: { running: false }, eq: { enabled: true, pair: '1,2', present: false } })), 3), ['e:eq']);
});

test('buildGraph: catena EQ poi riverbero sulla stessa coppia, o riverbero da solo o su un\'altra coppia', () => {
    const eq = { enabled: true, pair: '1,2', present: true }, rev = { enabled: true, pair: '1,2', present: true };
    let g = R.buildGraph(base({ eq, rev }));
    const has = (a, b) => g.edges.some(e => e.from === a && e.to === b);
    assert.deepEqual(ids(g, 3), ['e:eq']);
    assert.deepEqual(ids(g, 4), ['e:rev']);
    assert.ok(has('d:pi', 'e:eq') && has('e:eq', 'e:rev') && has('e:rev', 'o:1,2') && !has('e:eq', 'o:1,2'));
    assert.ok(has('d:mug73', 'o:3,4'));
    g = R.buildGraph(base({ rev }));
    assert.ok(has('d:pi', 'e:rev') && has('e:rev', 'o:1,2'));
    g = R.buildGraph(base({ eq, rev: { enabled: true, pair: '3,4', present: true } }));
    assert.ok(has('d:pi', 'e:eq') && has('e:eq', 'o:1,2') && has('d:mug73', 'e:rev') && has('e:rev', 'o:3,4'));
    g = R.buildGraph(base({ eq, rev: { enabled: true, pair: '1,2', present: false } }));      // matrev non nel grafo: catena corta
    assert.deepEqual(ids(g, 4), []);
    assert.ok(has('e:eq', 'o:1,2'));
});
