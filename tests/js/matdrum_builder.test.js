'use strict';
// Parte pura del costruttore di kit della Matdrum (matdrum_builder.js). Il backend e' in tests/test_matdrum_compose.py.
// Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const B = require('../../home/matteo/matsynth_web/static/js/matdrum_builder.js');

const RECIPE = { slots: { snare: { src: 'pearl', trim_db: 1.5, tune_st: 0, layers: 'all', rr: 'all', tail_s: null },
                          ride: { src: 'drs', trim_db: 0, tune_st: -1, layers: 'half', rr: 1, tail_s: 4 } } };

test('setSource: cambia solo il kit del pezzo, tiene le sue regolazioni, non tocca la ricetta di partenza', () => {
    const r = B.setSource(RECIPE, 'snare', 'drs');
    assert.equal(r.slots.snare.src, 'drs');
    assert.equal(r.slots.snare.trim_db, 1.5);
    assert.deepEqual(r.slots.ride, RECIPE.slots.ride);
    assert.equal(RECIPE.slots.snare.src, 'pearl');
    assert.ok(!B.sameRecipe(r, RECIPE));
    assert.ok(B.sameRecipe(B.setSource(r, 'snare', 'pearl'), RECIPE));
});

test('setOpt: un valore di un pezzo, copia', () => {
    const r = B.setOpt(RECIPE, 'ride', 'tail_s', null);
    assert.equal(r.slots.ride.tail_s, null);
    assert.equal(RECIPE.slots.ride.tail_s, 4);
});

test('ramState: ok, attenzione vicino al budget, sopra, bloccato oltre il limite', () => {
    const e = (mb) => ({ mb, budget: 31, hard: 45 });
    assert.equal(B.ramState(e(20)).level, 'ok');
    assert.equal(B.ramState(e(29)).level, 'warn');
    assert.equal(B.ramState(e(38.3)).level, 'over');
    assert.equal(B.ramState(e(46)).level, 'block');
    assert.equal(B.ramState(e(27.23)).text, '27,2 / 31 MB');
    assert.equal(B.ramState(e(90)).pct, 1);
    assert.ok(Math.abs(B.ramState(e(20)).mark - 31 / 45) < 1e-9);
    assert.equal(B.ramState(null).level, 'ok');
});

test('fallbacksOf: le articolazioni di ripiego del pezzo nel kit scelto', () => {
    const choices = { snare: [
        { kit: 'drs', arts: [{ note: 38, fallback: false }, { note: 40, fallback: true, why: 'ricavato' }] },
        { kit: 'pearl', arts: [{ note: 38, fallback: false }, { note: 40, fallback: false }] }] };
    assert.deepEqual(B.fallbacksOf(choices, 'snare', 'drs').map((a) => a.note), [40]);
    assert.deepEqual(B.fallbacksOf(choices, 'snare', 'pearl'), []);
    assert.deepEqual(B.fallbacksOf(choices, 'ride', 'drs'), []);
});

test('sourceInfo e kitColor: colore stabile per posizione, sconosciuto grigio', () => {
    const src = [{ id: 'drs', name: 'DRS Studio' }, { id: 'pearl', name: 'Black Pearl' }];
    assert.equal(B.sourceInfo(src, 'pearl').color, B.kitColor(1));
    assert.equal(B.sourceInfo(src, 'zz').index, -1);
    assert.equal(B.kitColor(B.KIT_COLORS.length), B.kitColor(0));
});

test('shortName e formati', () => {
    assert.equal(B.shortName('Black Pearl'), 'Pearl');
    assert.equal(B.shortName('Red Zeppelin'), 'Zeppelin');
    assert.equal(B.shortName('DRS Studio'), 'DRS');
    assert.equal(B.shortName('Supercalifragilistico'), 'Supercali…');
    assert.equal(B.fmtDb(-2.25), '−2,3 dB');
    assert.equal(B.fmtDb(0), '0,0 dB');
    assert.equal(B.fmtSt(1.5), '+1,5 st');
    assert.equal(B.fmtSt(0), '0');
});

test('disegno: ogni pezzo del costruttore ha la sua forma', () => {
    ['kick', 'snare', 'hihat', 'tom1', 'tom2', 'floor', 'crash1', 'crash2', 'ride', 'china', 'splash', 'perc']
        .forEach((id) => assert.ok(B.SHAPES[id], id));
});
