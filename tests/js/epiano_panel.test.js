'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const EP = require('../../home/matteo/matsynth_web/static/js/epiano_panel.js');

test('knobText: percentuali, tremolo bipolare, velocita\' LFO in Hz', () => {
    assert.equal(EP.knobText('decay', 0), '0%');
    assert.equal(EP.knobText('decay', 127), '100%');
    assert.equal(EP.knobText('drive', 64), '50%');
    assert.equal(EP.knobText('tremolo', 64), 'Spento');
    assert.equal(EP.knobText('tremolo', 127), 'Tremolo 100%');
    assert.equal(EP.knobText('tremolo', 1), 'Autopan 100%');
    assert.equal(EP.knobText('rate', 83), '4,3 Hz');        // come il preset Default di mda ePiano
    assert.equal(EP.knobText('rate', 127), '37 Hz');
});

test('GROUPS e DEFAULTS: nove comandi, tutti con un valore iniziale 0..127', () => {
    const names = [].concat(...EP.GROUPS.map(g => g[1]));
    assert.equal(names.length, 9);
    assert.equal(new Set(names).size, 9);
    names.forEach(n => assert.ok(EP.DEFAULTS[n] >= 0 && EP.DEFAULTS[n] <= 127, n));
});

test('presetLabel usa il testo tradotto', () => {
    assert.equal(EP.presetLabel({ id: 'bright' }), 'Brillante');
});
