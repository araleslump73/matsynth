'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const os = require(path.join(__dirname, '../../home/matteo/matsynth_web/static/js/organ_setup.js'));

// Parametri come li manda GET /api/organ/setup (organ_setup.py, catalog()).
const grid = Array.from({ length: 128 }, (_, c) => Math.round((0.01 + c / 80) * 1e6) / 1e6);
const HORN_ACC = { key: 'whirl.horn.acceleration', kind: 'num', unit: 's', scale: 'lin', default: 0.161, min: grid[0], max: grid[127], grid, live: true };
const RPM = { key: 'whirl.horn.fastrpm', kind: 'num', unit: 'rpm', scale: 'lin', default: 423.36, min: 100, max: 900, step: 2.5 };
const HZ = { key: 'whirl.drum.filter.hz', kind: 'num', unit: 'hz', scale: 'log', default: 811.9695, min: 20, max: 8000, step: 1 };
const XT = { key: 'osc.wiring-crosstalk', kind: 'num', unit: 'gain', scale: 'lin', default: 0.01, min: 0, max: 0.5, step: 0.001 };

test('rampe del Leslie: esponenziale di setBfree, 95% in tre costanti di tempo', () => {
    assert.ok(Math.abs(os.rampAt(40, 423, 0.161, 0.161) - (423 - 383 * Math.exp(-1))) < 1e-9);
    assert.ok(Math.abs(os.settle(4.127) - 12.363) < 0.01);
    assert.equal(os.stepRotor(422.99, 423, 0.16, 0.32, 0.016), 423);
    assert.ok(os.stepRotor(40, 423, 0.16, 0.32, 0.016) > 40);
    assert.ok(os.stepRotor(423, 40, 0.16, 0.32, 0.016) < 423);
    const v = { 'whirl.horn.slowrpm': 40, 'whirl.horn.fastrpm': 423, 'whirl.drum.slowrpm': 36, 'whirl.drum.fastrpm': 357 };
    assert.deepEqual(os.leslieTargets(2, v), { horn: 423, drum: 357 });
    assert.deepEqual(os.leslieTargets(1, v), { horn: 0, drum: 0 });
    assert.deepEqual(os.leslieTargets(0, v), { horn: 40, drum: 36 });
});

test('cursori: griglia del CC, lineare, logaritmico e in dB; il valore iniziale resta esatto', () => {
    assert.equal(os.scaleOf(HORN_ACC), 'grid');
    assert.equal(os.sliderMax(HORN_ACC), 127);
    assert.equal(os.fromPos(HORN_ACC, os.toPos(HORN_ACC, 0.161)), 0.161);
    assert.equal(os.fromPos(HORN_ACC, 39), 0.4975);
    assert.equal(os.fromPos(RPM, os.toPos(RPM, 423.36)), 423.36);
    assert.equal(os.fromPos(RPM, 0), 100);
    assert.equal(os.fromPos(RPM, os.sliderMax(RPM)), 900);
    assert.equal(os.scaleOf(HZ), 'log');
    assert.equal(os.fromPos(HZ, 0), 20);
    assert.equal(os.fromPos(HZ, os.sliderMax(HZ)), 8000);
    assert.ok(Math.abs(os.fromPos(HZ, os.sliderMax(HZ) / 2) - 400) < 2);
    assert.equal(os.scaleOf(XT), 'db');
    assert.equal(os.fromPos(XT, 0), 0);                  // tutto a sinistra = spento
    assert.ok(os.fromPos(XT, 1) > 0);
    assert.equal(os.fromPos(XT, os.toPos(XT, 0.01)), 0.01);
    for (let p = 0; p <= os.sliderMax(XT); p += 7) assert.ok(Math.abs(os.toPos(XT, os.fromPos(XT, p)) - p) <= 3, 'pos ' + p);
});

test('formati con unita\'', () => {
    assert.match(os.format(HORN_ACC, 0.161), /^0[,.]16 s$/);
    assert.match(os.format(HORN_ACC, 4.13), /^4[,.]1 s$/);
    assert.match(os.format(RPM, 423.36), /^423 /);
    assert.match(os.format(HZ, 4500), /^4[,.]5 kHz$/);
    assert.match(os.format(XT, 0), /\S/);
    assert.match(os.format(XT, 0.01), /^-40[,.]0 dB$/);
    assert.match(os.format({ kind: 'num', unit: 'st' }, 2), /^\+2 /);
    assert.equal(os.format({ kind: 'num', unit: 'turn' }, 0.5), '180°');
    assert.equal(os.isDefault(RPM, 423.36), true);
    assert.equal(os.isDefault({ default: 'sine' }, 'saw'), false);
});

test('curva di tono, forme d\'onda, assi e conteggio per sezione', () => {
    const flat = { 'osc.eq.p1y': 1, 'osc.eq.r1y': 0, 'osc.eq.p4y': 1, 'osc.eq.r4y': 0 };
    [0, 0.3, 1].forEach(t => assert.ok(Math.abs(os.eqAt(flat, t) - 1) < 1e-9));
    assert.ok(Math.abs(os.eqAt({ 'osc.eq.p1y': 0.2, 'osc.eq.r1y': 0, 'osc.eq.p4y': 1.5, 'osc.eq.r4y': 0 }, 1) - 1.5) < 1e-9);
    const sine = os.waveShape({}, 5);
    assert.ok(Math.abs(sine[1] - 1) < 1e-9 && Math.abs(sine[3] + 1) < 1e-9);
    const sq = os.waveShape({ 1: 1, 3: 1 / 3, 5: 1 / 5 }, 41);
    assert.ok(Math.max(...sq.map(Math.abs)) <= 1 + 1e-9);
    assert.equal(os.niceStep(13, 6), 5);
    assert.equal(os.niceStep(0.9, 5), 0.2);
    assert.deepEqual(os.sectionsPending([{ key: 'a', section: 'leslie' }, { key: 'b', section: 'tone' }, { key: 'c', section: 'leslie' }], ['a', 'c']), { leslie: 2 });
    assert.match(os.labelOf('whirl.horn.acceleration'), /\S/);
});
