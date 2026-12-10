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

test('watchVoice: una lettura sola, nome dai banchi, segue dx7_changed solo per banco/voce', async () => {
    let gets = 0, handler = null;
    const api = {
        request: () => { gets++; return Promise.resolve({ ok: true, body: { banks: BANKS, values: { bank: 'rom1b', voice: 2, cutoff: 127 } } }); },
        on: (ev, fn) => { assert.equal(ev, 'dx7_changed'); handler = fn; return () => {}; },
    };
    const a = [], b = [];
    DX.watchVoice(api, v => a.push(v));
    await new Promise(r => setImmediate(r));
    assert.deepEqual(a[0], { bank: 'rom1b', voice: 2, num: '03', name: 'E.PIANO 3', bankName: 'ROM 1B' });
    const unsub = DX.watchVoice(api, v => b.push(v));             // il secondo arriva subito, senza rileggere
    assert.equal(gets, 1);
    assert.equal(b.length, 1);
    handler({ values: { cutoff: 40 } });                         // le manopole non cambiano la voce
    assert.equal(a.length, 1);
    unsub();
    handler({ values: { bank: 'vrc101a', voice: 0 }, origin: 'x' });
    assert.equal(a[1].name, 'SYN.BASS 1');
    assert.equal(a[1].num, '01');
    assert.equal(b.length, 1);
});
