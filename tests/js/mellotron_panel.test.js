'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const ML = require('../../home/matteo/matsynth_web/static/js/mellotron_panel.js');

test('knobText: percentuali, interruttori, pitch in semitoni col segno', () => {
    assert.equal(ML.knobText('tone', 0), '0%');
    assert.equal(ML.knobText('tone', 127), '100%');
    assert.equal(ML.knobText('pitch', 64), '0 st');
    assert.equal(ML.knobText('pitch', 127), '+3,0 st');
    assert.equal(ML.knobText('pitch', 0), '−3,0 st');
    assert.equal(ML.knobText('dyn', 127), 'Acceso');
    assert.equal(ML.knobText('dyn', 0), 'Spento');
});

test('selettore: tacche, testo e potenza costante', () => {
    assert.deepEqual(ML.STOPS.map(s => s[0]), [0, 32, 64, 96, 127]);
    assert.deepEqual(ML.mixGains(0), [1, 0, 0]);
    assert.deepEqual(ML.mixGains(64), [0, 1, 0]);
    assert.deepEqual(ML.mixGains(127), [0, 0, 1]);
    for (let m = 0; m <= 127; m++) assert.ok(Math.abs(ML.mixGains(m).reduce((s, g) => s + g * g, 0) - 1) < 1e-9, 'mix ' + m);
    assert.equal(ML.mixText(32), 'A+B');
    assert.equal(ML.mixText(127), 'C');
    assert.equal(ML.mixText(16), 'A 75 · B 25');
});

test('comandi nell\'ordine del contratto, tutti con un valore iniziale', () => {
    const names = [].concat(ML.TRACKS, ['mix'], ...ML.GROUPS.map(g => g[1]));
    assert.deepEqual(names, Object.keys(ML.DEFAULTS));
    assert.equal(names.length, 15);
    assert.equal(ML.TAPES.length, 10);
    ML.TRACKS.forEach(n => assert.ok(ML.DEFAULTS[n] >= 0 && ML.DEFAULTS[n] <= 9, n));
});

test('presetLabel usa il testo tradotto, o il nome dei preset tuoi', () => {
    assert.equal(ML.presetLabel({ id: 'flute' }), 'Flauto');
    assert.equal(ML.presetLabel({ id: 'u:1', name: 'Mio' }), 'Mio');
});
