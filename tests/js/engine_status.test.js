'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const E = require('../../home/matteo/matsynth_web/static/js/engine_status.js');

test('view: carica, pronto solo dopo un caricamento visto, guasto, fermato', () => {
    assert.equal(E.view({ engine: 'dx7', phase: 'loading' }, false).hideAfter, 0);
    assert.equal(E.view({ engine: 'dx7', phase: 'ready' }, false), null);
    assert.ok(E.view({ engine: 'dx7', phase: 'ready' }, true).hideAfter > 0);
    assert.equal(E.view({ engine: 'organ', phase: 'failed' }, false).phase, 'failed');
    assert.equal(E.view({ engine: 'organ', phase: 'stopped' }, true), null);
    assert.equal(E.view({ engine: 'boh', phase: 'loading' }, false), null);
});
