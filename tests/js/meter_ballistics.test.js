'use strict';
// Test unitari di meter_ballistics.js. Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const { create } = require('../../home/matteo/matsynth_web/static/js/meter_ballistics.js');

function rig(opts) {
    let t = 0, pending = null;
    const drawn = [];
    const b = create(Object.assign({ n: 1, now: () => t, raf: f => { pending = f; return 1; }, caf: () => { pending = null; },
        draw: (i, l, h) => drawn.push([i, l, h]) }, opts));
    const step = ms => { t += ms; const f = pending; pending = null; if (f) f(); };
    return { b, drawn, step, running: () => !!pending, at: ms => { t = ms; } };
}

test('sale in fretta, scende piano, il picco resta fermo e poi cala', () => {
    const r = rig();
    r.b.push(0, 0.8);
    for (let i = 0; i < 6; i++) r.step(16);
    assert.ok(r.drawn[r.drawn.length - 1][1] > 0.7, 'sale presto');
    r.b.push(0, 0.1);
    r.step(16);
    const l = r.drawn[r.drawn.length - 1];
    assert.ok(l[1] > 0.6, 'dopo un fotogramma è ancora alto: ' + l[1]);
    assert.equal(l[2], 0.8, 'il picco resta');
    for (let i = 0; i < 200; i++) r.step(16);               // ~3,2 s
    const e = r.drawn[r.drawn.length - 1];
    assert.ok(Math.abs(e[1] - 0.1) < 0.01);
    assert.ok(e[2] < 0.2, 'il picco è sceso: ' + e[2]);
});

test('fermo = nessun fotogramma; il ciclo riparte da un nuovo livello', () => {
    const r = rig({ holdMs: 0 });
    r.b.push(0, 0.5);
    for (let i = 0; i < 400 && r.running(); i++) r.step(16);
    assert.equal(r.running(), false);
    const n = r.drawn.length;
    r.step(16); r.step(16);
    assert.equal(r.drawn.length, n);
    r.b.push(0, 0.2);
    assert.equal(r.running(), true);
});

test('reset azzera subito; valori fuori scala o non numerici sono limitati', () => {
    const r = rig();
    r.b.push(0, 5); r.step(16);
    assert.ok(r.drawn[r.drawn.length - 1][1] <= 1);
    r.b.push(0, NaN);
    r.b.reset();
    assert.deepEqual(r.drawn[r.drawn.length - 1], [0, 0, 0]);
    assert.equal(r.running(), false);
});

test('senza requestAnimationFrame mostra subito il valore', () => {
    const drawn = [];
    const b = create({ n: 1, raf: null, now: () => 0, draw: (i, l, h) => drawn.push([l, h]) });
    b.push(0, 0.6);
    assert.deepEqual(drawn[drawn.length - 1], [0.6, 0.6]);
});
