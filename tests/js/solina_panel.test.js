'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const SL = require('../../home/matteo/matsynth_web/static/js/solina_panel.js');

test('knobText: percentuali, tempi di attacco/rilascio, ensemble acceso/spento', () => {
    assert.equal(SL.knobText('violin', 0), '0%');
    assert.equal(SL.knobText('violin', 127), '100%');
    assert.equal(SL.knobText('attack', 0), '5 ms');
    assert.equal(SL.knobText('attack', 127), '1,5 s');
    assert.equal(SL.knobText('release', 0), '30 ms');
    assert.equal(SL.knobText('release', 127), '3,0 s');
    assert.equal(SL.knobText('ensemble', 127), 'Acceso');
    assert.equal(SL.knobText('ensemble', 0), 'Spento');
});

test('GROUPS e DEFAULTS: nove comandi, tutti con un valore iniziale 0..127', () => {
    const names = [].concat(...SL.GROUPS.map(g => g[1]));
    assert.equal(names.length, 9);
    assert.equal(new Set(names).size, 9);
    names.forEach(n => assert.ok(SL.DEFAULTS[n] >= 0 && SL.DEFAULTS[n] <= 127, n));
});

test('presetLabel usa il testo tradotto', () => {
    assert.equal(SL.presetLabel({ id: 'strings' }), 'Archi');
});
