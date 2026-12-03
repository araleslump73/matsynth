// Pannello "Tracce audio" (audio_panel.js): parte pura. Esecuzione: node --test tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');

const au = require(path.join('..', '..', 'home', 'matteo', 'matsynth_web', 'static', 'js', 'audio_panel.js'));

test('audio: battuta e battito vanno e tornano', () => {
    assert.deepStrictEqual(au.toBarBeat(0, 4), { bar: 1, beat: 1 });
    assert.deepStrictEqual(au.toBarBeat(9.5, 4), { bar: 3, beat: 2.5 });
    assert.deepStrictEqual(au.toBarBeat(6, 3), { bar: 3, beat: 1 });
    for (const b of [0, 1, 7.25, 40]) {
        const p = au.toBarBeat(b, 4);
        assert.strictEqual(au.fromBarBeat(p.bar, p.beat, 4), b);
    }
    assert.strictEqual(au.fromBarBeat('', '', 4), 0);
    assert.strictEqual(au.fromBarBeat(-3, 0, 4), 0);
});

test('audio: durata, presenza di audio e descrizione del file', () => {
    assert.strictEqual(au.duration(0), '0:00');
    assert.strictEqual(au.duration(125.4), '2:05');
    assert.strictEqual(au.hasAudio({}), false);
    assert.strictEqual(au.hasAudio({ audio: { tracks: [{ file: null }] } }), false);
    assert.strictEqual(au.hasAudio({ audio: { tracks: [{ file: 'x.wav' }] } }), true);
    const text = au.describe({ file: 'x.wav', source: 'base.mp3', seconds: 61, channels: 2, missing: true });
    assert.match(text, /^base\.mp3 · 1:01 · /);
    assert.notStrictEqual(au.describe({ file: null }), text);
    assert.strictEqual(au.uploadText({ state: 'idle' }), '');
    assert.match(au.uploadText({ state: 'converting', name: 'base.mp3' }), /base\.mp3/);
});
