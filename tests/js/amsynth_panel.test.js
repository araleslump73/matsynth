'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const AM = require('../../home/matteo/matsynth_web/static/js/amsynth_panel.js');

test('knobText: percentuali, tempi, Hz, semitoni, scordatura e mix', () => {
    assert.equal(AM.knobText('filter_cutoff', 0), '0%');
    assert.equal(AM.knobText('filter_cutoff', 127), '100%');
    assert.equal(AM.knobText('amp_attack', 0), '1 ms');
    assert.equal(AM.knobText('amp_release', 127), '15,6 s');
    assert.equal(AM.knobText('osc2_pitch', 64), '+0 st'.replace('+', ''));
    assert.equal(AM.knobText('osc2_pitch', 127), '+12 st');
    assert.equal(AM.knobText('osc2_pitch', 0), '−12 st');
    assert.equal(AM.knobText('osc_mix', 0), '100/0');
    assert.equal(AM.knobText('osc_mix', 127), '0/100');
    assert.equal(AM.knobText('lfo_freq', 127), '56,3 Hz');
});

test('GROUPS e DEFAULTS: 36 comandi, nomi unici, valori iniziali 0..127', () => {
    const names = [].concat(...AM.GROUPS.map(g => g[1]));
    assert.equal(names.length, 36);
    assert.equal(new Set(names).size, 36);
    names.forEach(n => assert.ok(AM.DEFAULTS[n] >= 0 && AM.DEFAULTS[n] <= 127, n));
    assert.deepEqual(Object.keys(AM.DEFAULTS).sort(), names.slice().sort());
});

test('scelte a posti: indice e valore fanno il giro', () => {
    Object.keys(AM.CHOICES).forEach(name => {
        AM.CHOICES[name].forEach((_, i) => {
            assert.equal(AM.choiceIndex(name, AM.choiceValue(name, i)), i, name + ' ' + i);
        });
    });
});

test('scopePoints: n punti, y in -1..1, la sinusoide parte da zero', () => {
    const pts = AM.scopePoints(Object.assign({}, AM.DEFAULTS, { osc1_waveform: 0, osc_mix: 0 }), 64);
    assert.equal(pts.length, 64);
    pts.forEach(p => { assert.ok(p[0] >= 0 && p[0] <= 1); assert.ok(p[1] >= -1 && p[1] <= 1); });
    assert.ok(Math.abs(pts[0][1]) < 1e-9);
});

test('envPoints: sale a 1, scende al sostegno, finisce a 0', () => {
    const p = AM.envPoints(0, 20, 64, 30);
    assert.deepEqual(p[0], [0, 0]);
    assert.equal(p[1][1], 1);
    assert.ok(Math.abs(p[2][1] - 64 / 127) < 1e-9);
    assert.deepEqual(p[p.length - 1], [1, 0]);
    p.forEach((q, i) => i && assert.ok(q[0] >= p[i - 1][0]));
});

test('presetLabel usa il nome del preset', () => {
    assert.equal(AM.presetLabel({ id: 'f3', name: 'Basso' }), 'Basso');
    assert.equal(AM.presetLabel({ id: 'init' }), 'init');
});
