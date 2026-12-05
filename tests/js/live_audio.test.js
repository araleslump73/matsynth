// Tracce audio in Suona (live_audio.js): parte pura. Esecuzione: node --test tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');

const au = require(path.join('..', '..', 'home', 'matteo', 'matsynth_web', 'static', 'js', 'live_audio.js'));

test('audio in Suona: tracce, ingresso e cursore del volume', () => {
    const daw = { audio: { input: 1, tracks: [{ id: 2, name: 'Base' }] } };
    assert.strictEqual(au.trackOf(daw, 2).name, 'Base');
    assert.strictEqual(au.trackOf(daw, 0), null);
    assert.deepStrictEqual(au.tracksOf({}), []);
    assert.notStrictEqual(au.inputLabel(daw), au.inputLabel({ audio: { input: 2, tracks: [] } }));
    assert.notStrictEqual(au.inputLabel(daw), au.inputLabel({}));
    const rect = { bottom: 112, height: 104 };
    assert.strictEqual(au.faderValue(104, rect), 0);
    assert.strictEqual(au.faderValue(16, rect), 127);
    assert.strictEqual(au.faderValue(60, rect), 64);
    assert.strictEqual(au.faderValue(500, rect), 0);
});

test('EQ della traccia: bande a zero se il campo manca', () => {
    assert.deepStrictEqual(au.eqOf({}), { low: 0, mid: 0, high: 0 });
    assert.deepStrictEqual(au.eqOf({ eq: { low: 3, mid: 0, high: -2 } }), { low: 3, mid: 0, high: -2 });
    assert.strictEqual(au.dbText(3), '+3 dB');
    assert.strictEqual(au.dbText(-2), '-2 dB');
});
