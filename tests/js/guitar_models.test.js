'use strict';
// Strumento Chitarra (guitar_models.js): modelli, ricette, piano del cambio.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const GM = require('../../home/matteo/matsynth_web/static/js/guitar_models.js');

const pi = (program, extra) => Object.assign({ part_id: 0, destination: { kind: 'internal', device_alias: null, channel: 0 },
    sound: { bank: 0, program, name: null }, cc: { 7: 100, 10: 64 } }, extra || {});
const cl = (pid) => ({ part_id: pid, destination: { kind: 'external', device_alias: 'cguitar', channel: pid }, cc: {} });

test('MODELS: Classica + i programmi GM 24-31, come strum.GUITAR_PROGRAMS', () => {
    assert.equal(GM.MODELS[0].id, 'classical');
    assert.deepEqual(GM.MODELS.slice(1).map((m) => m.program), [24, 25, 26, 27, 28, 29, 30, 31]);
    const py = fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/strum.py'), 'utf8');
    assert.match(py, /GUITAR_PROGRAMS = range\(24, 32\)/);
    GM.MODELS.forEach((m) => assert.notEqual(GM.label(m.id), 'guitar.m_' + m.id, m.id));   // tradotti
});

test('modelOf: Classica, chitarre del SoundFont, il resto no', () => {
    assert.equal(GM.modelOf(cl(1)), 'classical');
    assert.equal(GM.modelOf(pi(24)), 'nylon');
    assert.equal(GM.modelOf(pi(30)), 'distortion');
    assert.equal(GM.modelOf(pi(0)), null);
    assert.equal(GM.modelOf(pi(25, { sound: { bank: 8, program: 25 } })), null);      // altro banco: non e' la nostra
    assert.equal(GM.modelOf({ destination: { kind: 'external', device_alias: 'dx7', channel: 0 } }), null);
    assert.equal(GM.modelOf(null), null);
});

test('classicalTakenBy: la prima traccia che usa la Classica', () => {
    assert.equal(GM.classicalTakenBy([null, pi(24), cl(5)]), 5);
    assert.equal(GM.classicalTakenBy([pi(24)]), null);
    assert.equal(GM.classicalTakenBy(undefined), null);
});

test('scaledVolume: il fader dell\'utente si scala del rapporto fra i livelli misurati', () => {
    assert.equal(GM.scaledVolume(pi(24, { cc: { 7: 90 } }), 'nylon', 'jazz'), 59);
    assert.equal(GM.scaledVolume(pi(29, { cc: { 7: 66 } }), 'overdrive', 'nylon'), 90);
    assert.equal(GM.scaledVolume(cl(0), 'classical', 'nylon'), 100);                    // senza CC7: 100, riferimento
    assert.equal(GM.scaledVolume(pi(28, { cc: { 7: 127 } }), 'nylon', 'muted'), 127);   // mai oltre 127
});

test('recipeCc: neutri + ricetta + memoria, strum e pan mantenuti', () => {
    const cc = GM.recipeCc(pi(0, { cc: { 7: 90, 10: 20, 86: 80, 87: 100 } }), 'clean');
    assert.equal(cc['74'], 70);
    assert.equal(cc['91'], 40);
    assert.equal(cc['73'], 64);
    assert.equal(cc['85'], 0);
    assert.equal(cc['86'], 80);
    assert.equal(cc['87'], 100);
    assert.equal(cc['10'], 20);
    const mem = GM.recipeCc(pi(0), 'clean', { memory: { model: 'clean', cc: { 74: 10, 7: 1 } } });
    assert.equal(mem['74'], 10);
    assert.notEqual(mem['7'], 1);                     // la memoria tiene il suono, non il volume
    assert.equal(GM.recipeCc(pi(0), 'clean', { memory: { model: 'jazz', cc: { 74: 10 } } })['74'], 70);
});

test('plan: SoundFont sul Pi = solo suono e CC; da uno strumento esterno si torna al Pi', () => {
    const a = GM.plan(pi(0), 'steel');
    assert.deepEqual(a.patch.sound, { bank: 0, program: 25, name: null });
    assert.equal(a.patch.destination, undefined);
    const b = GM.plan(cl(3), 'jazz', { others: [] });
    assert.equal(b.patch.destination.kind, 'internal');
    assert.equal(b.patch.sound.program, 26);
    assert.equal(b.patch.cc['74'], 45);
});

test('plan: Classica una traccia sola; lo strum passa a guitard', () => {
    const busy = GM.plan(pi(24), 'classical', { others: [cl(2)] });
    assert.match(busy.error, /traccia 3/);
    const ok = GM.plan(pi(24, { cc: { 86: 112, 87: 30 } }), 'classical', { others: [] });
    assert.deepEqual(ok.patch.destination, { kind: 'external', device_alias: 'cguitar', channel: 0 });
    assert.deepEqual(ok.strumToClassical, { strum: 112, speed: 30, real: 127 });
    assert.ok(GM.plan(pi(24), 'boh').error);
});

test('strumOf e memoryOf', () => {
    assert.deepEqual(GM.strumOf(pi(24)), { strum: 0, speed: 64, real: 127 });
    assert.deepEqual(GM.strumOf(cl(0), { strum: 40, strum_speed: 90 }), { strum: 40, speed: 90, real: 127 });
    assert.deepEqual(GM.strumOf(pi(24, { cc: { 88: 0 } })), { strum: 0, speed: 64, real: 0 });
    assert.deepEqual(GM.memoryOf(pi(26, { cc: { 7: 80, 74: 30, 91: 12 } })), { model: 'jazz', cc: { 74: 30, 91: 12 } });
    assert.deepEqual(GM.memoryOf(cl(0)), { model: 'classical', cc: {} });
    assert.equal(GM.memoryOf(pi(0)), null);
});
