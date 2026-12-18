'use strict';
// peq_curve.js: matematica dell'EQ parametrico (stessa di peq.h e peq_link.py).
const test = require('node:test');
const assert = require('node:assert/strict');
const C = require('../../home/matteo/matsynth_web/static/js/peq_curve.js');

function flat() { return C.defaults(); }
function bell(hz, db, q) {
    const v = flat();
    v[6] = 0.5; v[7] = C.vOfFreq(hz); v[8] = C.vOfGain(db); v[9] = C.vOfQ(q);
    return v;
}

test('conversioni parametro <-> unita\' come peq.h', () => {
    assert.ok(Math.abs(C.freqOf(0) - 20) < 1e-9 && Math.abs(C.freqOf(1) - 20000) < 1e-6);
    assert.ok(Math.abs(C.lcFreqOf(1) - 400) < 1e-9);
    assert.equal(C.gainOf(0.5), 0);
    assert.ok(Math.abs(C.gainOf(1) - 15) < 1e-9);
    assert.ok(Math.abs(C.qOf(0) - 0.3) < 1e-9 && Math.abs(C.qOf(1) - 10) < 1e-9);
    assert.equal(C.typeOf(0.24), 1);
    assert.equal(C.typeOf(0.37), 1);
    assert.equal(C.typeOf(0.38), 2);
    assert.equal(C.typeOf(1), 4);
    assert.ok(Math.abs(C.freqOf(C.vOfFreq(1234)) - 1234) < 1e-6);
    assert.ok(Math.abs(C.qOf(C.vOfQ(2.5)) - 2.5) < 1e-9);
});

test('piatto: 0 dB a tutte le frequenze', () => {
    const db = C.response(flat(), C.freqGrid(120));
    db.forEach(d => assert.ok(Math.abs(d) < 1e-6));
    assert.equal(C.isFlat(flat()), true);
});

test('campana +6 dB a 1 kHz = 6,0 dB a 1 kHz', () => {
    const db = C.response(bell(1000, 6, 1.2), [1000])[0];
    assert.ok(Math.abs(db - 6) < 0.05, String(db));
    const lo = C.response(bell(1000, 6, 1.2), [30])[0];
    assert.ok(Math.abs(lo) < 0.3);
});

test('shelf alto +6 dB: guadagno pieno in alto', () => {
    const v = flat();
    v[14] = 0.75; v[15] = C.vOfFreq(2000); v[16] = C.vOfGain(6); v[17] = C.vOfQ(0.7071);
    const hi = C.response(v, [19000])[0];
    assert.ok(Math.abs(hi - 6) < 0.2, String(hi));
});

test('passa-alto a 100 Hz: -3 dB a 100 Hz (banda e low cut)', () => {
    const v = flat();
    v[2] = 0; v[3] = C.vOfFreq(100); v[5] = C.vOfQ(0.7071);
    assert.ok(Math.abs(C.response(v, [100])[0] + 3.01) < 0.05);
    assert.ok(C.response(v, [10000])[0] > -0.01);
    assert.equal(C.isFlat(v), false);
    const w = flat();
    w[0] = 1; w[1] = C.vOfLcFreq(100);
    assert.ok(Math.abs(C.response(w, [100])[0] + 3.01) < 0.05);
    assert.ok(C.response(w, [25])[0] < -20);
    assert.equal(C.isFlat(w), false);
});

test('conversione dal vecchio EQ = peq_link.from_legacy', () => {
    assert.deepEqual(C.fromLegacy(0, 0, 0), [0.0, 0.4628, 0.25, 0.233, 0.5, 0.2445, 0.5, 0.5663, 0.5, 0.2416, 0.5, 0.699, 0.5, 0.4, 0.75, 0.8674, 0.5, 0.2445]);
    assert.deepEqual(C.fromLegacy(6, -3, 4.5), [0.0, 0.4628, 0.25, 0.233, 0.7, 0.2445, 0.5, 0.5663, 0.4, 0.2416, 0.5, 0.699, 0.5, 0.4, 0.75, 0.8674, 0.65, 0.2445]);
    assert.deepEqual(C.fromLegacy(-12, 12, -7), [0.0, 0.4628, 0.25, 0.233, 0.1, 0.2445, 0.5, 0.5663, 0.9, 0.2416, 0.5, 0.699, 0.5, 0.4, 0.75, 0.8674, 0.2667, 0.2445]);
});

test('parametri dell\'istanza <-> valori', () => {
    const p = C.toParams(C.defaults());
    assert.equal(Object.keys(p).length, 18);
    assert.equal(p.lc_on, 0);
    assert.equal(p.b1_type, 0.25);
    assert.deepEqual(C.fromParams(p), C.defaults());
    assert.deepEqual(C.fromParams({}), C.defaults());
    assert.equal(C.fromParams({ b2_gain: 2 })[8], 1);
    assert.deepEqual(C.fromList(null), C.defaults());
});

test('geometria, percorso e ricerca della maniglia', () => {
    assert.equal(C.xOf(20, 600), 0);
    assert.ok(Math.abs(C.xOf(20000, 600) - 600) < 1e-9);
    assert.ok(Math.abs(C.fOfX(C.xOf(1234, 600), 600) - 1234) < 1e-6);
    assert.equal(C.yOf(0, 200), 100);
    assert.equal(C.yOf(18, 200), 0);
    assert.ok(Math.abs(C.dbOfY(C.yOf(-7, 200), 200) + 7) < 1e-9);
    const d = C.curvePath(bell(1000, 6, 1.2), 600, 200, 200);
    assert.match(d, /^M0\.0 /);
    assert.equal((d.match(/L/g) || []).length, 199);
    assert.match(C.curvePath(flat(), 600, 200, 50, true), /Z$/);
    const hs = C.handles(bell(1000, 6, 1.2), 600, 200);
    assert.equal(hs.length, 5);
    const h2 = hs[2];
    assert.ok(Math.abs(h2.x - C.xOf(1000, 600)) < 1e-6);
    assert.ok(Math.abs(h2.y - C.yOf(6, 200)) < 1e-6);
    assert.equal(C.hitTest(hs, h2.x + 3, h2.y - 2, 20), 2);
    assert.equal(C.hitTest(hs, h2.x + 300, h2.y, 20), -1);
});

test('testi', () => {
    assert.equal(C.fmtFreq(1000), '1 kHz');
    assert.equal(C.fmtFreq(80), '80 Hz');
    assert.equal(C.fmtFreq(2500), '2.5 kHz');
    assert.equal(C.fmtGain(6), '+6 dB');
    assert.equal(C.fmtGain(-2.4), '-2.4 dB');
});
