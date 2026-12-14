'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const SE = require('../../home/matteo/matsynth_web/static/js/strum_editor.js');
const GT = require('../../home/matteo/matsynth_web/static/js/guitar_panel.js');

const WEB = path.join(__dirname, '../../home/matteo/matsynth_web');
const USER = fs.readFileSync(path.join(WEB, 'strum_user.py'), 'utf8');

test('metri, passi e gesti: come strum_user.py', () => {
    const block = USER.split('METERS = {')[1].split('}')[0];
    const want = {};
    for (const m of block.matchAll(/'(\d+\/\d+)':\s*\(([^)]*)\)/g)) want[m[1]] = m[2].split(',').filter((x) => x.trim()).map(Number);
    assert.deepEqual(SE.METERS, want);
    const gestures = USER.match(/GESTURES = frozenset\('([^']+)'\)/)[1].split('').sort();
    assert.deepEqual(SE.GESTURES.flatMap((g) => g[2].map((x) => x[0])).sort(), gestures);
});

test('forza: quella scritta, altrimenti quella del gesto', () => {
    const bar = { g: 'Du.X', f: '3...' };
    assert.equal(SE.forceOf(bar, 0), 3);
    assert.equal(SE.percent(SE.forceOf(bar, 1)), 60);
    assert.equal(SE.percent(9), 100);
});

test('resize: i colpi restano al loro tempo', () => {
    assert.deepEqual(SE.resize({ g: 'Dudu', f: '9876' }, 8), { g: 'D.u.d.u.', f: '9.8.7.6.' });
    assert.deepEqual(SE.resize({ g: 'D.u.d.u.', f: '9.8.7.6.' }, 4), { g: 'Dudu', f: '9876' });
    assert.equal(SE.resize({ g: 'D.du.udu', f: '........' }, 6).g.length, 6);
});

test('conteggio e nomi', () => {
    assert.deepEqual(SE.counts('4/4', 8), ['1', '&', '2', '&', '3', '&', '4', '&']);
    assert.deepEqual(SE.counts('3/4', 9).slice(0, 4), ['1', '·', '·', '2']);
    assert.equal(SE.freeName([{ name: 'Il mio 1' }], 'Il mio'), 'Il mio 2');
});

test('i tuoi strumming nel pannello: valore 17+ senza "a tempo", altrimenti il vecchio Ripeti', () => {
    GT.setUserStyles([{ value: 17, name: 'Mio', meter: '4/4', speed: 80, bars: [{ g: 'D.du', f: '....' }] }]);
    assert.equal(GT.styleIdOf(17, 0), 'u17');
    assert.equal(GT.styleIdOf(17, 127), 'rock');
    assert.equal(GT.styleValue('u17'), 17);
    GT.setUserStyles([]);
    assert.equal(GT.styleIdOf(17, 0), null);
});
