// Punti di loop a battute dal popover della freccia del Loop (studio_loop.js). Esecuzione: node --test tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');

const sl = require(path.join('..', '..', 'home', 'matteo', 'matsynth_web', 'static', 'js', 'studio_loop.js'));

const FOUR = { beats_per_measure: 4, beat_unit: 4 };
// 4/4 per 2 battute, 6/8 dalla 3 (3 quarti a battuta), 4/4 dalla 5
const MIX = { beats_per_measure: 4, beat_unit: 4,
    meter_changes: [{ bar: 3, beats_per_measure: 6, beat_unit: 8 }, { bar: 5, beats_per_measure: 4 }] };

test('beatsFor: battute intere in 4/4', () => {
    assert.deepStrictEqual(sl.beatsFor(FOUR, 1, 4), { start: 0, end: 16 });
    assert.deepStrictEqual(sl.beatsFor(FOUR, 5, 2), { start: 16, end: 24 });
});

test('beatsFor: segue i cambi di metro', () => {
    // battute 3-4 in 6/8 = 3 quarti l'una
    assert.deepStrictEqual(sl.beatsFor(MIX, 3, 2), { start: 8, end: 14 });
    assert.deepStrictEqual(sl.beatsFor(MIX, 2, 4), { start: 4, end: 18 });
});

test('beatsFor: limiti (battuta >= 1, lunghezza >= 1)', () => {
    assert.deepStrictEqual(sl.beatsFor(FOUR, 0, 0), { start: 0, end: 4 });
    assert.deepStrictEqual(sl.beatsFor(FOUR, -3, 2), { start: 0, end: 8 });
});

test('fromLoop: loop su battute intere', () => {
    assert.deepStrictEqual(sl.fromLoop(Object.assign({ loop_start: 16, loop_end: 32 }, FOUR), 0),
        { bar: 5, len: 4, exact: true, none: false });
    assert.deepStrictEqual(sl.fromLoop(Object.assign({ loop_start: 8, loop_end: 14 }, MIX), 0),
        { bar: 3, len: 2, exact: true, none: false });
});

test('fromLoop: loop fuori griglia = battute che tocca, non esatto', () => {
    assert.deepStrictEqual(sl.fromLoop(Object.assign({ loop_start: 5, loop_end: 10.5 }, FOUR), 0),
        { bar: 2, len: 2, exact: false, none: false });
});

test('fromLoop: senza loop parte dalla battuta del cursore, 4 battute', () => {
    assert.deepStrictEqual(sl.fromLoop(Object.assign({ loop_start: 0, loop_end: 0 }, FOUR), 9.5),
        { bar: 3, len: 4, exact: false, none: true });
    assert.deepStrictEqual(sl.fromLoop(FOUR, undefined), { bar: 1, len: 4, exact: false, none: true });
});

test('fromLoop e beatsFor: andata e ritorno', () => {
    const lp = sl.beatsFor(MIX, 4, 3);
    const r = sl.fromLoop(Object.assign({ loop_start: lp.start, loop_end: lp.end }, MIX), 0);
    assert.deepStrictEqual(r, { bar: 4, len: 3, exact: true, none: false });
});
