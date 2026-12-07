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
