'use strict';
// Griglia degli strumenti di una traccia (instrument_picker.js): caselle, disponibilita', apply.
// Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const WEB = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web');
const ip = require(path.join(WEB, 'static/js/instrument_picker.js'));

const READY = { output: true, status: { output: 'available' } };
function devs(map) { return (alias) => (alias in map ? map[alias] : null); }
const ALL = devs({ kb: Object.assign({ label: 'Nord' }, READY), mug73: READY, organ: READY, epiano: READY, solina: READY, mellotron: READY, dx7: READY, matdrum: READY, amsynth: READY, cguitar: READY });
function piPart(extra) {
    return Object.assign({ part_id: 2, input: { device_alias: 'kb', channel: null }, destination: { kind: 'internal', device_alias: null, channel: 2 },
        sound: { bank: 0, program: 4, name: 'E.Piano 1' } }, extra || {});
}
const organOn = (ch) => ({ destination: { kind: 'external', device_alias: 'organ', channel: ch } });
const byId = (list) => Object.fromEntries(list.map((c) => [c.id, c]));

test('choices: dieci caselle nell\'ordine fisso, quella in uso segnata', () => {
    const list = ip.choices(piPart(), { device: ALL, loaded: true, others: [] });
    assert.deepEqual(list.map((c) => c.id), ['pi', 'keyboard', 'mug73', 'organ', 'epiano', 'solina', 'mellotron', 'dx7', 'matdrum', 'amsynth', 'guitar']);
    assert.deepEqual(list.filter((c) => c.current).map((c) => c.id), ['pi']);
    assert.ok(list.every((c) => c.ok && !c.reason));
    const m = byId(list);
    assert.equal(m.pi.sub, 'E.Piano 1');                // suono attuale del Pi
    assert.equal(m.keyboard.sub, 'Nord');               // nome della tastiera dal registro
});

test('choices: Pi lontano mostra il suono ricordato, altrimenti FluidSynth', () => {
    const dx = piPart({ destination: { kind: 'external', device_alias: 'dx7', channel: 2 } });
    assert.equal(byId(ip.choices(dx, { device: ALL, loaded: true, memory: { sound: { name: 'Strings' } } })).pi.sub, 'Strings');
    assert.equal(byId(ip.choices(dx, { device: ALL, loaded: true })).pi.sub, 'FluidSynth');
    assert.ok(byId(ip.choices(dx, { device: ALL, loaded: true })).dx7.current);
});

test('choices: strumenti non pronti spenti con il motivo; quello in uso resta toccabile', () => {
    const m = byId(ip.choices(piPart(), { device: devs({ kb: { output: false }, mug73: READY }), loaded: true }));
    assert.equal(m.keyboard.ok, false);
    assert.ok(m.keyboard.reason);
    assert.equal(m.mug73.ok, true);
    ['organ', 'epiano', 'solina', 'mellotron', 'dx7', 'matdrum', 'amsynth'].forEach((k) => { assert.equal(m[k].ok, false); assert.ok(m[k].reason); });
    const noIn = byId(ip.choices(piPart({ input: { device_alias: null, channel: null } }), { device: ALL, loaded: true }));
    assert.equal(noIn.keyboard.ok, false);
    const onSolina = piPart({ destination: { kind: 'external', device_alias: 'solina', channel: 2 } });
    assert.equal(byId(ip.choices(onSolina, { device: devs({}), loaded: true })).solina.ok, true);
    // registro non ancora letto: si aspetta, niente scelte a vuoto
    const wait = byId(ip.choices(piPart(), { device: ALL, loaded: false }));
    assert.equal(wait.dx7.ok, false);
    assert.equal(wait.pi.ok, true);
});

test('choices: organo spento con tre tastiere gia\' prese da altre tracce', () => {
    const others = [organOn(0), organOn(1), organOn(2)];
    assert.equal(byId(ip.choices(piPart(), { device: ALL, loaded: true, others })).organ.ok, false);
    assert.equal(byId(ip.choices(piPart(), { device: ALL, loaded: true, others: others.slice(0, 2) })).organ.ok, true);
    const onOrgan = piPart(organOn(0));
    assert.equal(byId(ip.choices(onOrgan, { device: ALL, loaded: true, others })).organ.ok, true);
});

test('moveFocus: resta dentro la griglia', () => {
    assert.equal(ip.moveFocus(7, 0, -1), 0);
    assert.equal(ip.moveFocus(7, 0, 3), 3);
    assert.equal(ip.moveFocus(7, 5, 3), 5);
    assert.equal(ip.moveFocus(7, 6, 1), 6);
});

function fakeCtx(part, others) {
    const prefs = {}, calls = [], said = [];
    const parts = [part].concat(others || []);
    const state = {
        getPart: (k) => parts[k] || null,
        get: (d) => (d === 'daw' ? { track_active: { 0: true, 1: true, 2: true, 3: true } } : null),
        getPref: (k, def) => (k in prefs ? prefs[k] : def),
        setPref: (k, v) => { prefs[k] = v; },
        mergePartsUpdate: () => {}
    };
    const api = { request: (m, url, body) => { calls.push({ m, url, body }); return Promise.resolve({ ok: true, body: {} }); } };
    const pp = { devices: { loaded: true, get: ALL }, errorText: () => 'err' };
    return { api, state, pp, say: (msg, kind) => said.push(kind), prefs, calls, said };
}

test('apply: PATCH con le regole di sourcePatch e suono del Pi ricordato', async () => {
    const ctx = fakeCtx(piPart({ part_id: 0 }));
    await ip.apply(0, 'dx7', ctx);
    assert.equal(ctx.calls.length, 1);
    assert.equal(ctx.calls[0].url, '/api/parts/0');
    assert.deepEqual(ctx.calls[0].body.destination, { kind: 'external', device_alias: 'dx7', channel: 2 });
    assert.equal(ctx.prefs.livePiSound[0].sound.name, 'E.Piano 1');
    assert.deepEqual(ctx.said, ['ok']);
});

test('apply: stesso strumento = nessuna richiesta; organo sulla tastiera libera', async () => {
    const same = fakeCtx(piPart({ part_id: 0 }));
    await ip.apply(0, 'pi', same);
    assert.equal(same.calls.length, 0);
    const org = fakeCtx(piPart({ part_id: 0 }), [organOn(0)]);
    await ip.apply(0, 'organ', org);
    assert.deepEqual(org.calls[0].body.destination, { kind: 'external', device_alias: 'organ', channel: 1 });
});

const sfGuitar = (program, extra) => piPart(Object.assign({ part_id: 0, sound: { bank: 0, program, name: 'Steel Guitar' }, cc: { 7: 100 } }, extra || {}));
const classical = (pid) => ({ part_id: pid, destination: { kind: 'external', device_alias: 'cguitar', channel: pid } });

test('choices: una sola casella Chitarra, in uso per la Classica e per le chitarre del SoundFont', () => {
    const sf = byId(ip.choices(sfGuitar(25), { device: ALL, loaded: true }));
    assert.equal(sf.guitar.current, true);
    assert.equal(sf.pi.current, false);                 // e' una chitarra, non "un suono del Pi"
    assert.equal(sf.guitar.sub, 'Acciaio');
    const cl = byId(ip.choices(piPart(classical(2)), { device: ALL, loaded: true }));
    assert.equal(cl.guitar.current, true);
    assert.equal(cl.guitar.sub, 'Classica');
    const no = byId(ip.choices(piPart(), { device: devs({}), loaded: true }));
    assert.equal(no.guitar.ok, true);                   // il SoundFont c'e' sempre
    assert.equal(no.guitar.current, false);
    assert.equal(ip.tileOf(sfGuitar(26)), 'guitar');
    assert.equal(ip.tileOf(piPart()), 'pi');
});

test('guitarTarget: memoria, poi Classica se libera, poi Nylon', () => {
    assert.equal(ip.guitarTarget(null, true), 'classical');
    assert.equal(ip.guitarTarget(null, false), 'nylon');
    assert.equal(ip.guitarTarget({ model: 'jazz' }, true), 'jazz');
    assert.equal(ip.guitarTarget({ model: 'classical' }, false), 'nylon');
    assert.equal(ip.guitarTarget({ model: 'boh' }, true), 'classical');
});

test('apply guitar: Classica libera -> cguitar, e lo strum passa a guitard', async () => {
    const ctx = fakeCtx(piPart({ part_id: 0 }));
    await ip.apply(0, 'guitar', ctx);
    assert.equal(ctx.calls[0].m, 'PATCH');
    assert.deepEqual(ctx.calls[0].body.destination, { kind: 'external', device_alias: 'cguitar', channel: 2 });
    assert.equal(ctx.calls[1].url, '/api/cguitar');
    assert.deepEqual(ctx.calls[1].body, { changes: { strum: 0, strum_speed: 64, real: 127 } });
    assert.equal(ctx.prefs.livePiSound[0].sound.name, 'E.Piano 1');   // il suono del Pi si ritrova
    assert.deepEqual(ctx.said, ['ok']);
});

test('apply guitar: Classica occupata da un\'altra traccia -> Nylon del SoundFont, stesso canale', async () => {
    const ctx = fakeCtx(piPart({ part_id: 0, cc: { 7: 100, 10: 30 } }), [classical(1)]);
    await ip.apply(0, 'guitar', ctx);
    assert.equal(ctx.calls.length, 1);
    const b = ctx.calls[0].body;
    assert.deepEqual(b.sound, { bank: 0, program: 24, name: null });
    assert.equal(b.destination, undefined);              // gia' sul Pi
    assert.equal(b.cc['91'], 35);
    assert.equal(b.cc['10'], 30);                         // pan mantenuto
});

test('apply guitar: riprende il modello ricordato della traccia', async () => {
    const ctx = fakeCtx(piPart({ part_id: 0 }));
    ctx.prefs.liveGuitarModel = { 0: { model: 'jazz', cc: { 74: 20 } } };
    await ip.apply(0, 'guitar', ctx);
    assert.equal(ctx.calls[0].body.sound.program, 26);
    assert.equal(ctx.calls[0].body.cc['74'], 20);
});

test('apply pi da una chitarra del SoundFont: torna il suono del Pi, la chitarra si ricorda', async () => {
    const ctx = fakeCtx(sfGuitar(25));
    await ip.apply(0, 'pi', ctx);
    assert.equal(ctx.calls.length, 1);
    assert.deepEqual(ctx.calls[0].body.sound, { bank: 0, program: 0, name: null });
    assert.equal(ctx.prefs.liveGuitarModel[0].model, 'steel');
    assert.equal(ctx.prefs.livePiSound, undefined);      // la chitarra non diventa "il suono del Pi"
    const again = fakeCtx(sfGuitar(25));
    await ip.apply(0, 'guitar', again);                  // gia' una chitarra: niente
    assert.equal(again.calls.length, 0);
});
