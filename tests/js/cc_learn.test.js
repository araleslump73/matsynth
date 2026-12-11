'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const CL = require('../../home/matteo/matsynth_web/static/js/cc_learn.js');
const EMB = require('../../home/matteo/matsynth_web/static/js/mug73_embed.js');

const MAP = { '74': { target: 'cutoff', mode: 'abs' }, '80': { target: 'mono', mode: 'press' } };

test('byTarget: dalla mappa del server (cc -> funzione) a funzione -> {cc, mode}', () => {
    assert.deepEqual(CL.byTarget(MAP), { cutoff: { cc: 74, mode: 'abs' }, mono: { cc: 80, mode: 'press' } });
    assert.deepEqual(CL.byTarget(null), {});
});

test('status: in attesa, assegnato, libero', () => {
    assert.equal(CL.status('cutoff', MAP, 'cutoff').kind, 'wait');
    assert.deepEqual(CL.status('cutoff', MAP, null), { kind: 'set', text: 'CC 74' });
    assert.equal(CL.status('resonance', MAP, 'cutoff').kind, 'none');
});

test('pageMap: la mappa di MatSynth nel formato della pagina di Mug-73', () => {
    assert.deepEqual(EMB.pageMap(MAP), { '74': 'cutoff', '80': 'mono' });
    assert.deepEqual(EMB.pageMap({ '5': null, '6': { mode: 'abs' } }), {});
});
