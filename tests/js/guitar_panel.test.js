'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const GT = require('../../home/matteo/matsynth_web/static/js/guitar_panel.js');

// comandi di guitar_params.py: letti dal sorgente Python, cosi' pannello e server non si separano
const PY = fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/guitar_params.py'), 'utf8');
function pyControls(name) {
    const block = PY.split(name + ' = ModelParams(')[1].split('}, (')[0];
    const out = {};
    for (const m of block.matchAll(/'(\w+)':\s*\((\d+),\s*(\d+)\)/g)) out[m[1]] = +m[3];
    return out;
}
function pySteps(name) {
    const line = PY.split('\n').find((l) => l.startsWith(name + ' = '));
    const out = {};
    for (const m of line.matchAll(/'?(\w+)'?:\s*(\d+)/g)) out[m[1]] = +m[2];
    return out;
}

test('strum + LAYOUT e DEFAULTS: stessi comandi e valori iniziali di guitar_params.py', () => {
    const want = pyControls('CLASSICAL');
    const names = GT.STRUM.concat(...GT.LAYOUT.map((g) => g[1]));
    assert.equal(new Set(names).size, names.length);
    assert.deepEqual(names.slice().sort(), Object.keys(want).sort());
    assert.deepEqual(GT.DEFAULTS, want);
});

test('SEGMENTS: stessi valori dei *_STEPS di guitar_params.py', () => {
    assert.deepEqual(Object.fromEntries(GT.SEGMENTS.strum), pySteps('STRUM_STEPS'));
    assert.deepEqual(Object.fromEntries(GT.SEGMENTS.touch), pySteps('TOUCH_STEPS'));
    assert.deepEqual(Object.fromEntries(GT.SEGMENTS.bend_range), pySteps('BEND_STEPS'));
});

test('segmentOf: stesse fasce di guitard.cpp', () => {
    assert.deepEqual([0, 31, 32, 63, 64, 95, 96, 127].map((v) => GT.segmentOf('strum', v)),
        ['off', 'off', 'down', 'down', 'alternate', 'alternate', 'up', 'up']);
    assert.deepEqual([0, 42, 43, 85, 86].map((v) => GT.segmentOf('touch', v)), ['finger', 'finger', 'nail', 'nail', 'pick']);
    assert.deepEqual([0, 64, 110].map((v) => GT.segmentOf('bend_range', v)), ['2', '5', '12']);
    Object.keys(GT.SEGMENTS).forEach((k) => GT.SEGMENTS[k].forEach((o) => assert.equal(GT.segmentOf(k, o[1]), o[0], k)));
});

test('touchChoice: "Nessuno" (flat da 64, la classica di prima) prevale sulle fasce del tocco', () => {
    assert.equal(GT.touchChoice({ touch: 110, flat: 0 }), 'pick');
    assert.equal(GT.touchChoice({ touch: 110, flat: 63 }), 'pick');
    assert.equal(GT.touchChoice({ touch: 110, flat: 64 }), 'none');
    assert.equal(GT.touchChoice({ touch: 20 }), 'finger');   // stato salvato prima del comando flat
});

test('knobText: grandezze vere (durata del Mi basso come guitard.cpp)', () => {
    assert.equal(GT.knobText('decay', 0), '2,0 s');
    assert.equal(GT.knobText('decay', 127), '22,0 s');
    assert.equal(GT.knobText('strum_speed', 127), '4 ms');
    assert.equal(GT.knobText('strum_speed', 0), '40 ms');
    assert.equal(GT.knobText('legato', 0), 'Spento');
    assert.equal(GT.knobText('legato', 2), 'Hammer-on');
    assert.equal(GT.knobText('legato', 127), '300 ms');
    assert.equal(GT.knobText('body', 127), '100%');
});

test('sfKnobText: scarto dal campione, sustain 0 = originale, mandate in %', () => {
    assert.equal(GT.sfKnobText(74, 64), '0');
    assert.equal(GT.sfKnobText(74, 80), '+16');
    assert.equal(GT.sfKnobText(73, 40), '−24');
    assert.equal(GT.sfKnobText(85, 0), 'Originale');
    assert.equal(GT.sfKnobText(91, 127), '100%');
});

test('SF_GROUPS: i CC sono comandi delle parti del Pi (midi_router.CC_KEYS)', () => {
    const src = fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/midi_router.py'), 'utf8');
    const ccs = [].concat(...GT.SF_GROUPS.map((g) => g.ccs.map((c) => c[0])));
    assert.deepEqual(ccs.slice().sort((a, b) => a - b), [71, 72, 73, 74, 75, 85, 91, 93]);
    ccs.forEach((cc) => assert.ok(src.includes("'" + cc + "'"), 'CC ' + cc));
});

test('presetLabel: tradotti quelli di fabbrica, il nome per i tuoi', () => {
    assert.equal(GT.presetLabel({ id: 'dark' }), 'Nylon scuro');
    assert.equal(GT.presetLabel({ id: 'pick' }), 'Plettro');
    assert.equal(GT.presetLabel({ id: 'u:3', name: 'Mio', user: true }), 'Mio');
});

test('modelChips: nove modelli, la Classica spenta se in uso altrove o se guitard e\' spento', () => {
    const free = GT.modelChips({ current: 'nylon', takenBy: null, classicalOn: true });
    assert.equal(free.length, 9);
    assert.deepEqual(free.filter((c) => c.current).map((c) => c.id), ['nylon']);
    assert.ok(free.every((c) => c.ok));
    const busy = GT.modelChips({ current: 'nylon', takenBy: 3, classicalOn: true });
    assert.equal(busy[0].ok, false);
    assert.equal(busy[0].reason, 'in uso sulla traccia 4');
    assert.equal(GT.modelChips({ current: 'nylon', takenBy: null, classicalOn: false })[0].ok, false);
    // sulla Classica (anche se "occupata" dai dati di un'altra traccia) la scheda in uso resta toccabile
    assert.equal(GT.modelChips({ current: 'classical', takenBy: 3, classicalOn: true })[0].ok, true);
});

test('strumOrder: corde in sequenza giu\' / su, una sola senza strum', () => {
    assert.deepEqual(GT.strumOrder('down', false, 0), [0, 1, 2, 3, 4, 5]);
    assert.deepEqual(GT.strumOrder('up', false, 0), [5, 4, 3, 2, 1, 0]);
    assert.deepEqual(GT.strumOrder('alternate', true, 0), [5, 4, 3, 2, 1, 0]);
    assert.deepEqual(GT.strumOrder('off', false, 8), [2]);
});

test('fretPos: 12° tasto al 92%, tasti sempre piu\' stretti', () => {
    assert.equal(GT.fretPos(12), 92);
    const gaps = [];
    for (let f = 1; f <= 12; f++) gaps.push(GT.fretPos(f) - GT.fretPos(f - 1));
    for (let i = 1; i < gaps.length; i++) assert.ok(gaps[i] < gaps[i - 1]);
});
