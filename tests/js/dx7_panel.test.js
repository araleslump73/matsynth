'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const DX = require('../../home/matteo/matsynth_web/static/js/dx7_panel.js');

function bank(id, name, group, prefix) {
    return { id, name, group, title: '', voices: Array.from({ length: 32 }, (_, i) => prefix + ' ' + (i + 1)) };
}
const BANKS = [bank('rom1a', 'ROM 1A', 'factory', 'BRASS'), bank('rom1b', 'ROM 1B', 'factory', 'E.PIANO'),
    bank('vrc101a', 'VRC-101 A', 'vrc', 'SYN.BASS')];

test('two: numero della voce come sul DX7 (01..32)', () => {
    assert.equal(DX.two(0), '01');
    assert.equal(DX.two(8), '09');
    assert.equal(DX.two(9), '10');
    assert.equal(DX.two(31), '32');
});

test('search: per nome senza punti e spazi, o per banco + numero; limite', () => {
    const r = DX.search(BANKS, 'epiano 3');
    assert.deepEqual(r.map(x => [x.bank, x.voice]), [['rom1b', 2], ['rom1b', 29], ['rom1b', 30], ['rom1b', 31]]);
    assert.equal(DX.search(BANKS, 'synbass', 5).length, 5);
    assert.deepEqual(DX.search(BANKS, 'ROM 1A 11').map(x => [x.bank, x.voice]), [['rom1a', 10]]);
    assert.deepEqual(DX.search(BANKS, '   '), []);
    assert.deepEqual(DX.search(BANKS, 'zzz'), []);
});

test('step: attraversa i banchi e fa il giro agli estremi', () => {
    assert.deepEqual(DX.step(BANKS, 'rom1a', 5, 1), { bank: 'rom1a', voice: 6 });
    assert.deepEqual(DX.step(BANKS, 'rom1a', 31, 1), { bank: 'rom1b', voice: 0 });
    assert.deepEqual(DX.step(BANKS, 'rom1b', 0, -1), { bank: 'rom1a', voice: 31 });
    assert.deepEqual(DX.step(BANKS, 'vrc101a', 31, 1), { bank: 'rom1a', voice: 0 });
    assert.deepEqual(DX.step(BANKS, 'rom1a', 0, -1), { bank: 'vrc101a', voice: 31 });
    assert.deepEqual(DX.step(BANKS, 'sparito', 4, 1), { bank: 'rom1a', voice: 0 });
    assert.equal(DX.step([], 'rom1a', 0, 1), null);
});

test('groupsOf: fabbrica, VRC, altri, nell ordine', () => {
    const g = DX.groupsOf(BANKS.concat([bank('mio', 'mio', 'other', 'X')]));
    assert.deepEqual(g.map(x => [x[0], x[1].length]), [['factory', 2], ['vrc', 1], ['other', 1]]);
});

test('knobText: filtro aperto a 127, percentuali altrimenti', () => {
    assert.equal(DX.knobText('cutoff', 127), 'Aperto');
    assert.equal(DX.knobText('cutoff', 0), '0%');
    assert.equal(DX.knobText('resonance', 127), '100%');
    assert.deepEqual(Object.keys(DX.DEFAULTS), ['bank', 'voice', 'cutoff', 'resonance', 'mono']);
});
