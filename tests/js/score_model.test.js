'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const score = require('../../home/matteo/matsynth_web/static/js/score_model.js');
const view = require('../../home/matteo/matsynth_web/static/js/score_view.js');
const meter = require('../../home/matteo/matsynth_web/static/js/meter_map.js');

const common = { start: 0, length: 4, num: 4, den: 4 };
const notes = (pitches, start = 0, end = 1) => pitches.map(p => [p, start, end]);
const track = (id, rows, drums = false) => ({ id, notes: rows, sig: score.signature(rows), drums });

test('nomi inglesi, rivolti ed enarmonia; una nota non è un accordo', () => {
    for (const [pitches, key, expected] of [
        [[60, 64, 67], 'C', 'C'], [[52, 55, 60], 'C', 'C/E'],
        [[59, 62, 65, 69], 'C', 'Bm7b5'], [[54, 57, 61, 64], 'B', 'F#m7'],
        [[49, 53, 56, 60], 'Db', 'Dbmaj7'], [[70], 'F', 'Bb'], [[70], 'B', 'A#'],
        [[60, 64], 'C', null]
    ]) {
        const result = score.chords([notes(pitches)], [common], score.parseKey(key).fifths);
        assert.deepEqual(result, expected ? [{ start: 0, end: 1, name: expected }] : []);
    }
    assert.equal(score.parseKey('Gb').fifths, -6);
    assert.equal(score.parseKey('F#').fifths, 6);
});

test('figure puntate, cambi di metro, gruppi e legature seguono le battute reali', () => {
    const map = meter.of({ beats_per_measure: 4, beat_unit: 4, meter_changes: [
        { bar: 2, beats_per_measure: 7, beat_unit: 8, beat_groups: [2, 2, 3] }
    ] });
    const bars = [0, 4].map(beat => {
        const b = map.barAt(beat);
        return { start: b.start, length: b.length, ...b.meter };
    });
    assert.deepEqual(bars.map(b => [b.start, b.length]), [[0, 4], [4, 3.5]]);
    assert.deepEqual(score.groupsOf(bars[1]), [0, 1, 2, 3.5]);
    assert.deepEqual(score.splitDurations(0, 1.5, bars[0], 'auto').map(f => [f.base, f.dots]), [[1, 1]]);
    const sixEight = { start: 0, length: 3, num: 6, den: 8 };
    assert.deepEqual(score.splitDurations(0, 0.75, sixEight, 'auto').map(f => [f.base, f.dots]), [[0.5, 1]]);
    const staff = score.compileTrack({ notes: notes([48], 3.5, 4.5) }, bars, 'auto', 0);
    assert.equal(staff.clef, 'bass');
    assert.deepEqual(staff.staves[0].items.filter(i => !i.rest).map(i => [i.bar, i.heads[0].tieOut]), [[0, true], [1, false]]);
    assert.equal(score.compileTrack({ notes: notes([36, 84]) }, bars, 'auto', 0).clef, 'grand');
});

test('accordi tra più tracce senza batteria; cache aggiornata soltanto per note o metro cambiati', () => {
    const cache = {};
    const req = { bars: [common], mode: 'auto', key: 'C', tracks: [
        track(0, notes([60], 0, 2)), track(1, notes([64, 67], 0, 2)), track(9, notes([35, 38]), true)
    ] };
    const first = score.compile(req, cache);
    assert.deepEqual(first.chords, [{ start: 0, end: 2, name: 'C' }]);
    assert.deepEqual(first.tracks[2].hits, [{ start: 0, end: 0.25 }]);
    req.tracks[1] = track(1, notes([63, 67], 0, 2));
    const edited = score.compile(req, cache);
    assert.equal(edited.chords[0].name, 'Cm');
    assert.equal(edited.tracks[0], first.tracks[0]);
    assert.notEqual(edited.tracks[1], first.tracks[1]);
    req.bars = [{ ...common, num: 5, den: 8, length: 2.5, groups: [2, 3] }];
    const changed = score.compile(req, cache);
    req.bars = [{ ...req.bars[0], groups: [3, 2] }];
    assert.notEqual(score.compile(req, cache).tracks[0], changed.tracks[0]);
});

test('note accese dopo avanzamento, salto e ritorno in loop', () => {
    const heads = [{ start: 0, end: 5 }, { start: 1, end: 2 }, { start: 1.5, end: 3 }, { start: 12, end: 14 }];
    const cursor = { ptr: 0, last: Infinity }, out = [];
    for (const [beat, expected] of [[0, [0]], [1.5, [0, 1, 2]], [2, [0, 2]], [13, [3]], [1, [0, 1]], [5, []]]) {
        assert.equal(view.activeAt(heads, 5, beat, cursor, out), out);
        assert.deepEqual(out, expected);
    }
});

test('la pagina prioritaria usa la tonalità del brano e comprende le note dalla battuta precedente', () => {
    const req = {
        key: 'C', bars: [common, { ...common, start: 4 }, { ...common, start: 8 }],
        preview: { from: 1, to: 2 },
        tracks: [track(0, notes([48, 52, 55], 3, 5))]
    };
    const first = score.preview(req, score.chooseKey(req));
    assert.deepEqual(first.bars, [req.bars[1]]);
    assert.equal(first.result.key.name, 'C');
    assert.deepEqual(first.result.chords, [{ start: 4, end: 5, name: 'C' }]);
    assert.equal(first.result.tracks[0].clef, 'bass');
});
