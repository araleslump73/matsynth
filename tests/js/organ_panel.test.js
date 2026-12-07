'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const organ = require(path.join(__dirname, '../../home/matteo/matsynth_web/static/js/organ_panel.js'));

test('layout: drawbar del manuale del canale; comandi completi solo sull\'upper', () => {
    assert.equal(organ.layout(0).full, true);
    assert.equal(organ.layout(1).full, false);
    assert.equal(organ.layout(2).drawbars[8].name, 'pedal.8');
    assert.deepEqual(organ.layout(1).drawbars.map(b => b.name).slice(0, 2), ['lower.0', 'lower.1']);
    assert.equal(organ.layout(3), null);
});

test('drawbar: tirato verso il basso sale, fermo agli estremi', () => {
    assert.equal(organ.barFromDrag(0, 140), 8);
    assert.equal(organ.barFromDrag(4, -35), 2);
    assert.equal(organ.barFromDrag(8, 500), 8);
    assert.equal(organ.barFromKey(3, 'ArrowDown'), 4);
    assert.equal(organ.barFromKey(0, 'ArrowUp'), 0);
    assert.equal(organ.barFromKey(3, 'a'), null);
});

test('assegnazioni: controller di una funzione e nomi', () => {
    const map = { 17: { target: 'leslie', mode: 'press' } };
    assert.deepEqual(organ.assignedTo(map, 'leslie'), { cc: 17, mode: 'press' });
    assert.equal(organ.assignedTo(map, 'reverb'), null);
    assert.match(organ.targetLabel('drawbar.4'), /2⅔/);
});

test('disegno del manuale: tasti dentro il riquadro, la pedaliera ha meno tasti', () => {
    const keys = organ.manualShape('upper'), pedals = organ.manualShape('pedal');
    assert.equal(keys.filter(r => r[0] === 'og-pic-natural').length, 14);
    assert.equal(keys.filter(r => r[0] === 'og-pic-sharp').length, 10);
    assert.ok(pedals.length < keys.length);
    keys.concat(pedals).forEach(r => assert.ok(r[1] >= 0 && r[1] + r[3] <= 280.001 && r[2] + r[4] <= 64));
});

test('preset: gruppi nell\'ordine del server, ricerca a parole, posizione', () => {
    const list = [{ id: 'f:1', name: 'Jimmy Smith', group: 'famous' }, { id: 'f:2', name: 'Cello', group: 'accomp' },
        { id: 'u:3', name: 'Il mio Rock', group: 'mine', user: true }];
    assert.deepEqual(organ.presetGroups(list, ['famous', 'voices', 'accomp', 'mine']).map(g => [g.id, g.count]),
        [['famous', 1], ['accomp', 1], ['mine', 1]]);
    assert.deepEqual(organ.filterPresets(list, 'rock mio', '').map(p => p.id), ['u:3']);
    assert.deepEqual(organ.filterPresets(list, '', 'famous').map(p => p.id), ['f:1']);
    assert.equal(organ.presetIndex(list, 'f:2'), 1);
    assert.equal(organ.presetIndex(list, 'x'), -1);
    assert.equal(organ.presets.userNamed.call({ list }, ' il MIO rock ').id, 'u:3');
});

test('titolo della parte d\'organo: nome del preset in uso, segnato se modificato', () => {
    const pp = require(path.join(__dirname, '../../home/matteo/matsynth_web/static/js/part_panel.js'));
    const part = { destination: { kind: 'external', device_alias: 'organ', channel: 0 }, sound: {} };
    assert.ok(pp.hasSoundList(part));
    assert.equal(pp.soundTitle(part, null, null).detail.length > 0, true);
    assert.equal(pp.soundTitle(part, null, { id: 'f:1', name: 'Jimmy Smith', modified: false }).name, 'Jimmy Smith');
    assert.equal(pp.soundTitle(part, null, { id: 'f:1', name: 'Jimmy Smith', modified: true }).name, 'Jimmy Smith *');
    assert.ok(!pp.hasSoundList({ destination: { kind: 'external', device_alias: 'synth', channel: 0 }, sound: {} }));
});

test('tracce dell\'organo per manuale e tastiere che mancano a una disposizione', () => {
    const o = (ch) => ({ destination: { kind: 'external', device_alias: 'organ', channel: ch } });
    const parts = [o(0), { destination: { kind: 'internal', channel: 1 } }, o(2), null, o(0), o(1)];
    assert.deepEqual(organ.organTracks(parts), { 0: [0, 4], 1: [5], 2: [2] });
    assert.deepEqual(organ.organTracks(parts, (i) => i !== 4 && i !== 5), { 0: [0], 1: [], 2: [2] });
    const tr = organ.organTracks([o(0)]);
    assert.deepEqual(organ.missingManuals(tr, 'one'), []);
    assert.deepEqual(organ.missingManuals(tr, 'two'), [1]);
    assert.deepEqual(organ.missingManuals(tr, 'full'), [1, 2]);
    assert.deepEqual(organ.missingManuals(tr, 'boh'), []);
});

test('addManuals: una traccia per manuale, in fila; si ferma al primo errore', async () => {
    const calls = [];
    let next = 6;
    const api = { request: (m, url, body) => {
        calls.push([m, url, body]);
        if (url === '/api/daw/track/add') return Promise.resolve(next === 7 ? { ok: false, error: { code: 'TRACK_LIMIT' } } : { ok: true, body: { channel: next++ } });
        if (m === 'PATCH') return Promise.resolve({ ok: true, body: { part: { part_id: 0 } } });
        return Promise.resolve({ ok: true, body: { data: {} } });
    } };
    const merged = [];
    const state = { mergePartsUpdate: (p) => merged.push(p), ingestDawState: () => {} };
    const res = await organ.addManuals(api, state, [1, 2]);
    assert.deepEqual(res.added, [{ part: 6, channel: 1 }]);
    assert.equal(res.error.error.code, 'TRACK_LIMIT');
    assert.deepEqual(calls[1], ['PATCH', '/api/parts/6', { destination: { kind: 'external', device_alias: 'organ', channel: 1 }, monitor: true }]);
    assert.equal(merged.length, 1);
    assert.equal(calls[calls.length - 1][1], '/api/daw/state');
});
