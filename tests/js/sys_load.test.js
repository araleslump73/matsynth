'use strict';
// Indicatore del carico del Pi (sys_load.js): tono dei colori. Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const S = require('../../home/matteo/matsynth_web/static/js/sys_load.js');

test('tone: DSP e core pieno pesano piu\' della media, xrun recente = rosso', () => {
    assert.equal(S.tone(null), 'off');
    assert.equal(S.tone({ cpu: 20, cores: [20, 25], mem: 40, dsp: 30, temp: 50 }), 'ok');
    assert.equal(S.tone({ cpu: 30, cores: [96, 10, 10, 10], mem: 40, dsp: 30 }), 'bad');      // un core saturo
    assert.equal(S.tone({ cpu: 20, mem: 40, dsp: 65 }), 'warn');
    assert.equal(S.tone({ cpu: 20, mem: 40, dsp: 85 }), 'bad');
    assert.equal(S.tone({ cpu: 20, mem: 82, dsp: null }), 'warn');
    assert.equal(S.tone({ cpu: 20, mem: 40, dsp: 10, temp: 81 }), 'bad');
    assert.equal(S.tone({ cpu: 5, mem: 10, dsp: 5 }, true), 'bad');
    assert.equal(S.coreMax({ cores: [3, null, 40] }), 40);
});
