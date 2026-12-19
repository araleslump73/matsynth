'use strict';
// Parte pura della console batteria Matdrum (matdrum_panel.js). Il contratto del backend e' in docs/contracts.md
// (Matdrum) e in tests/test_matdrum_link.py. Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const MD = require('../../home/matteo/matsynth_web/static/js/matdrum_panel.js');

test('knobText: unita\' vere per gate, transient, compressore, drive', () => {
    assert.equal(MD.knobText('gate', 'thresh', 0.5), '-50 dB');
    assert.equal(MD.knobText('gate', 'attack', 0), '0,1 ms');
    assert.equal(MD.knobText('gate', 'hold', 1), '300 ms');
    assert.equal(MD.knobText('gate', 'release', 1), '800 ms');
    assert.equal(MD.knobText('gate', 'range', 0.5), '40 dB');
    assert.equal(MD.knobText('trans', 'attack', 0.5), '0,0 dB');
    assert.equal(MD.knobText('trans', 'sustain', 1), '+15,0 dB');
    assert.equal(MD.knobText('trans', 'sustain', 0), '-15,0 dB');
    assert.equal(MD.knobText('comp', 'thresh', 0), '-50 dB');
    assert.equal(MD.knobText('comp', 'ratio', 0), '1,0:1');
    assert.equal(MD.knobText('comp', 'ratio', 1), '20,0:1');
    assert.equal(MD.knobText('comp', 'attack', 1), '80 ms');
    assert.equal(MD.knobText('comp', 'release', 0), '30 ms');
    assert.equal(MD.knobText('comp', 'makeup', 0.5), '+12,0 dB');
    assert.equal(MD.knobText('comp', 'blend', 0.5), '50%');
    assert.equal(MD.knobText('drive', 'tone', 0), '1,2 kHz');
    assert.equal(MD.knobText('drive', 'tone', 1), '8,0 kHz');
    assert.equal(MD.knobText('drive', 'bass', 0.5), '0%');
    assert.equal(MD.knobText('drive', 'mid', 1), '+8,0 dB');
});

test('knobText: mixer (0 dB a 0,909, muto, pan, intonazione)', () => {
    assert.equal(MD.knobText('mix', 'vol', MD.VOL_ZERO), '0,0 dB');
    assert.equal(MD.knobText('mix', 'vol', 1), '+6,0 dB');
    assert.equal(MD.knobText('mix', 'vol', 0), '-inf dB');
    assert.equal(MD.knobText('mix', 'pan', 0.5), 'C');
    assert.equal(MD.knobText('mix', 'pan', 0), 'L100');
    assert.equal(MD.knobText('mix', 'pan', 1), 'R100');
    assert.equal(MD.knobText('mix', 'send', 0.25), '25%');
    assert.equal(MD.knobText('mix', 'tune', 0.5), '0,0 st');
    assert.equal(MD.knobText('mix', 'tune', 1), '+12,0 st');
    assert.equal(MD.knobText('mix', 'tune', 0), '-12,0 st');
});

test('defaults: stessa forma e lunghezze dello stato del server, tutto 0..1', () => {
    const d = MD.defaults();
    assert.equal(d.kit, 0);
    assert.equal(d.mode, 'live');
    assert.deepEqual(Object.keys(d.pieces), ['kick', 'snare', 'hihat', 'toms', 'cymbals', 'perc']);
    assert.deepEqual(Object.keys(d.bus), ['comp']);
    for (const piece of Object.values(d.pieces)) {
        for (const s of MD.STAGE_ORDER) {
            assert.equal(piece[s].p.length, MD.STAGE_LEN[s], s);
            assert.equal(piece[s].on, false);
            piece[s].p.forEach((v) => assert.ok(v >= 0 && v <= 1, s));
        }
        assert.equal(piece.pan, 0.5);
        assert.equal(piece.tune, 0.5);
        assert.equal(piece.mute, false);
        assert.equal(piece.solo, false);
        assert.ok(Math.abs(piece.vol - 0.909) < 0.001);
    }
    assert.equal(d.bus.comp.p.length, 6);
    // copie indipendenti
    d.pieces.kick.eq.p[0] = 1;
    assert.equal(MD.defaults().pieces.kick.eq.p[0], 0);
});

test('KNOBS e GROUPS: ogni indice esiste, drive senza il tipo (si sceglie coi due modelli morbidi)', () => {
    Object.keys(MD.KNOBS).forEach((s) => {
        const idx = MD.KNOBS[s].map((k) => k[1]);
        assert.equal(new Set(idx).size, idx.length, s);
        idx.forEach((i) => assert.ok(i >= 0 && i < MD.STAGE_LEN[s], s + i));
    });
    assert.equal(MD.KNOBS.drive.some((k) => k[1] === 3), false);
    assert.deepEqual(MD.DRIVE_MODELS, [['od', 0], ['ts', 0.25]]);
    assert.equal(MD.driveModelOf(0), 'od');
    assert.equal(MD.driveModelOf(0.25), 'ts');
    const stages = [].concat(...MD.GROUPS.map((g) => g[1]));
    assert.deepEqual(stages.sort(), MD.STAGE_ORDER.slice().sort());
});

test('stageChange / mixChange: alberi parziali con le liste intere; il bus ha solo il compressore', () => {
    const p = MD.defaults().pieces.snare.comp.p.slice();
    p[0] = 0.25;
    assert.deepEqual(MD.stageChange('snare', 'comp', { p }), { pieces: { snare: { comp: { p } } } });
    assert.deepEqual(MD.stageChange('snare', 'gate', { on: true }), { pieces: { snare: { gate: { on: true } } } });
    assert.deepEqual(MD.stageChange('bus', 'comp', { on: true }), { bus: { comp: { on: true } } });
    assert.deepEqual(MD.mixChange('kick', 'solo', true), { pieces: { kick: { solo: true } } });
});

test('mergeTree: un gruppo di cambi diventa un solo albero, le liste si sostituiscono', () => {
    const pend = {};
    MD.mergeTree(pend, MD.stageChange('kick', 'comp', { p: [0, 0, 0, 0, 0, 0] }));
    MD.mergeTree(pend, MD.stageChange('kick', 'comp', { p: [1, 1, 1, 1, 1, 1] }));
    MD.mergeTree(pend, MD.stageChange('kick', 'comp', { on: true }));
    MD.mergeTree(pend, MD.mixChange('kick', 'vol', 0.5));
    MD.mergeTree(pend, MD.mixChange('snare', 'mute', true));
    assert.deepEqual(pend, { pieces: { kick: { comp: { p: [1, 1, 1, 1, 1, 1], on: true }, vol: 0.5 }, snare: { mute: true } } });
});

test('touchesBaked / applyLocal: EQ e intonazione riportano in Live, Statica chiesta insieme resta', () => {
    assert.equal(MD.touchesBaked(MD.stageChange('kick', 'eq', { on: true })), true);
    assert.equal(MD.touchesBaked(MD.mixChange('kick', 'tune', 0.6)), true);
    assert.equal(MD.touchesBaked(MD.mixChange('kick', 'vol', 0.6)), false);
    assert.equal(MD.touchesBaked(MD.stageChange('kick', 'comp', { on: true })), false);
    assert.equal(MD.touchesBaked({ kit: 1 }), false);
    const st = MD.defaults();
    st.mode = 'static';
    assert.equal(MD.applyLocal(st, MD.mixChange('kick', 'vol', 0.7)), false);
    assert.equal(st.mode, 'static');
    assert.equal(MD.applyLocal(st, MD.mixChange('kick', 'tune', 0.7)), true);
    assert.equal(st.mode, 'live');
    st.mode = 'static';
    MD.applyLocal(st, Object.assign({ mode: 'static' }, MD.stageChange('kick', 'eq', { on: true })));
    assert.equal(st.mode, 'static');
});

test('meterView: sicuro con payload mancante o incompleto, riduzioni <= 0', () => {
    assert.equal(MD.meterView(null), null);
    assert.equal(MD.meterView({}), null);
    const m = MD.meterView({ mode: 'static', progress: 0.4, kit: 2, bus: -3.5,
        pieces: [{ act: 2, gate: -6, comp: 4 }, { act: -1 }] });
    assert.equal(m.mode, 'static');
    assert.equal(m.progress, 0.4);
    assert.equal(m.pieces.length, 6);
    assert.equal(m.pieces[0].act, 1);
    assert.equal(m.pieces[0].gate, -6);
    assert.equal(m.pieces[0].comp, 0);
    assert.equal(m.pieces[1].act, 0);
    assert.equal(m.pieces[5].gate, 0);
    assert.equal(m.bus, -3.5);
    assert.equal(MD.meterView({ pieces: [], bus: { comp: -2 } }).bus, -2);
    assert.equal(MD.grFill(-12), 0.5);
    assert.equal(MD.grFill(-60), 1);
    assert.equal(MD.grFill(3), 0);
});

test('presetLabel: nomi di fabbrica tradotti, i tuoi come sono; isUserPreset', () => {
    assert.equal(MD.presetLabel({ id: 'rock' }), 'Rock');
    assert.equal(MD.presetLabel({ id: 'pop_secco' }), 'Pop secco');
    assert.equal(MD.presetLabel({ id: 'u:3', name: 'Il mio' }), 'Il mio');
    assert.equal(MD.isUserPreset({ id: 'u:3' }), true);
    assert.equal(MD.isUserPreset({ id: 'rock' }), false);
    assert.equal(MD.isUserPreset({ id: 'x', user: true }), true);
    assert.equal(MD.isUserPreset(undefined), false);
});
