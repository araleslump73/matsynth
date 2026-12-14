'use strict';
// Scheda Catene (fx_chains.js): righe per sorgente, parte privata/condivisa, cassetto, riordino. Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const C = require('../../home/matteo/matsynth_web/static/js/fx_chains.js');

const ins = (id, sources, out, on) => ({ id, type: id.replace(/\d+$/, ''), mode: 'insert', on: on !== false, sources: sources || [], sends: {}, out: out || '1,2', params: {} });
const send = (id, sends) => ({ id, type: id.replace(/\d+$/, ''), mode: 'send', on: true, sources: [], sends, out: '1,2', params: {} });

// comp1 > drive1 > cab1 > eq1 (eq1 condiviso con fluidsynth), delay1 nel cassetto, rev1 in send
const RACK = [ins('comp1', ['cguitar'], 'fx:drive1'), ins('drive1', [], 'fx:cab1'), ins('cab1', [], 'fx:eq1'), ins('eq1', ['fluidsynth']),
    ins('delay1'), send('rev1', { cguitar: 0.3 })];
const SOURCES = [{ id: 'fluidsynth', label: 'FluidSynth' }, { id: 'cguitar', label: 'Classica' }, { id: 'dx7', label: 'DX7' }, { id: 'mug73', label: 'Mug-73' }];

function model(over) {
    return C.chainRows(Object.assign({ routes: { cguitar: ['1,2'], fluidsynth: ['1,2'], dx7: [] }, fx: { instances: RACK }, sources: SOURCES,
        on: { cguitar: true, dx7: true }, jack: { running: true, outputs: 4 } }, over || {}));
}

test('chainView divide parte privata e coda condivisa', () => {
    assert.deepEqual(C.chainView(RACK, 'cguitar'), { entry: 'comp1', private: ['comp1', 'drive1', 'cab1'], shared: ['eq1'], extra: [], pair: '1,2' });
    assert.deepEqual(C.chainView(RACK, 'fluidsynth').shared, ['eq1']);
    assert.equal(C.chainView(RACK, 'dx7').entry, null);
});

test('cassetto: solo gli insert a cui non arriva nessuno', () => {
    assert.deepEqual(C.drawer(RACK), ['delay1']);
});

test('chainRows: solo i motori accesi, send, muta, coppie, condivisi', () => {
    const m = model();
    assert.deepEqual(m.rows.map(r => r.src), ['fluidsynth', 'cguitar', 'dx7']);           // mug73 spento
    const g = m.rows[1];
    assert.deepEqual([g.private, g.shared, g.pair, g.direct], [['comp1', 'drive1', 'cab1'], ['eq1'], '1,2', []]);
    assert.deepEqual(g.sends, [{ id: 'rev1', level: 0.3 }]);
    assert.equal(m.rows[2].muted, true);
    assert.deepEqual(m.pairs, ['1,2', '3,4']);
    assert.deepEqual(m.reachedBy.eq1.sort(), ['cguitar', 'fluidsynth']);
    assert.deepEqual(m.drawer, ['delay1']);
});

test('solo send: senza uscite ma con un send acceso non e\' muta', () => {
    const r = model({ routes: { cguitar: [], fluidsynth: ['1,2'] } }).rows[1];
    assert.equal(r.muted, false);
    assert.equal(r.sendOnly, true);
});

test('moveIn / insertAt / without', () => {
    assert.deepEqual(C.moveIn(['a', 'b', 'c'], 'c', 0), ['c', 'a', 'b']);
    assert.deepEqual(C.moveIn(['a', 'b', 'c'], 'a', 2), ['b', 'c', 'a']);
    assert.deepEqual(C.moveIn(['a', 'b', 'c'], 'a', 9), ['b', 'c', 'a']);
    assert.deepEqual(C.insertAt(['a', 'b'], 'x', 1), ['a', 'x', 'b']);
    assert.deepEqual(C.without(['a', 'b'], 'a'), ['b']);
});

test('ciclo nelle uscite: la camminata si ferma', () => {
    const loop = [ins('comp1', ['dx7'], 'fx:drive1'), ins('drive1', [], 'fx:comp1')];
    assert.deepEqual(C.chainView(loop, 'dx7').private, ['comp1', 'drive1']);
});
