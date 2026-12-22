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

test('sigle: rivolti minori, bassi estranei, grafia secondo la tonalità, power chord, estensioni', () => {
    const name = (pitches, key, detail) => {
        const r = score.chords([notes(pitches)], [common], score.parseKey(key).fifths, detail);
        return r.length ? r[0].name : null;
    };
    for (const [pitches, key, expected] of [
        // rivolto di un minore, non un accordo di sesta senza quinta
        [[48, 57, 64, 69], 'C', 'Am/C'], [[46, 55, 62, 67], 'F', 'Gm/Bb'], [[43, 52, 59, 64], 'C', 'Em/G'],
        // basso estraneo: slash sull'accordo semplice, non una nona al basso
        [[43, 53, 57, 60], 'C', 'F/G'], [[38, 60, 64, 67], 'C', 'C/D'],
        // grafia: bemolle per gli accordi presi in prestito, diesis per le dominanti secondarie e la sensibile
        [[44, 60, 63, 68], 'C', 'Ab'], [[49, 56, 65], 'C', 'Db'], [[56, 64, 71, 76], 'C', 'E/G#'],
        [[56, 59, 62, 65], 'Am', 'G#dim7'], [[47, 50, 53], 'Cm', 'Bdim'], [[49, 52, 55], 'Dm', 'C#dim'],
        [[49, 52, 55, 58], 'C', 'C#dim7'], [[47, 51, 54], 'C', 'B'], [[47, 51, 54], 'Gb', 'Cb'],
        // power chord
        [[48, 55, 60], 'C', 'C5'], [[40, 47, 52], 'Em', 'E5'],
        // estensioni
        [[48, 58, 61, 64, 67], 'C', 'C7b9'], [[48, 58, 63, 64, 67], 'C', 'C7#9'], [[48, 58, 64, 69], 'C', 'C13'],
        [[48, 58, 63, 65, 67], 'C', 'Cm11'], [[48, 57, 62, 64, 67], 'C', 'C6/9'], [[48, 59, 64, 66, 67], 'C', 'Cmaj7#11'],
        [[48, 62, 63, 67], 'C', 'Cmadd9']
    ]) assert.equal(name(pitches, key), expected, pitches.join(','));
    // nei principali le estensioni tornano alla forma base e il basso estraneo sparisce
    assert.equal(name([48, 58, 61, 64, 67], 'C', 'main'), 'C7');
    assert.equal(name([48, 57, 62, 64, 67], 'C', 'main'), 'C6');
    assert.equal(name([43, 53, 57, 60], 'C', 'main'), 'F');
    assert.equal(name([56, 64, 71, 76], 'C', 'main'), 'E/G#');
});

test('in minore la sensibile si scrive col diesis anche nelle tonalità coi bemolle', () => {
    for (const [key, pitch, expected] of [['Dm', 61, 'C#'], ['Gm', 66, 'F#'], ['Cm', 71, 'B'], ['Fm', 64, 'E'], ['Am', 68, 'G#'],
        ['F', 61, 'Db'], ['C', 68, 'G#']]) {
        const k = score.parseKey(key);
        assert.equal(score.pcName(pitch % 12, k.fifths, k.mode === 'minor'), expected, key);
    }
    // nello spartito: Re minore, Do# con il diesis davanti (non Reb)
    const dm = score.compile({ bars: [common], key: 'Dm', tracks: [track(0, notes([62, 61, 62, 65], 0, 1).map((n, i) => [n[0], i, i + 1]))] }, {});
    const head = dm.tracks[0].staves[0].items[1].heads[0];
    const sp = score.spell(61, -1, true);
    assert.deepEqual([sp.letter, sp.acc, head.acc], [0, 1, 1]);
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

test('accordi dal brano intero: le tracce nascoste contano per gli accordi ma non si disegnano', () => {
    const hidden = (id, rows) => ({ ...track(id, rows), hidden: true });
    const req = { bars: [common], mode: 'auto', key: 'C', tracks: [track(0, notes([64], 0, 4)), hidden(1, notes([60, 67], 0, 4))] };
    const result = score.compile(req, {});
    assert.deepEqual(result.chords, [{ start: 0, end: 4, name: 'C' }]);
    assert.deepEqual(result.tracks.map(t => t.id), [0]);
    const alone = score.compile({ ...req, tracks: [req.tracks[0]] }, {});
    assert.deepEqual(alone.chords, [{ start: 0, end: 4, name: 'E' }]);
});

test('accordi principali: semplifica le sigle, toglie i bassi estranei e accorpa i cambi brevi', () => {
    const fifths = score.parseKey('C').fifths;
    const full = score.chords([notes([60, 64, 67, 71, 74], 0, 2)], [common], fifths);
    assert.equal(full[0].name, 'Cmaj9');
    const main = score.chords([notes([60, 64, 67, 71, 74], 0, 2)], [common], fifths, 'main');
    assert.equal(main[0].name, 'Cmaj7');
    // basso estraneo all'accordo: C/D in dettaglio, C nei principali
    const rows = [[50, 0, 2], [60, 0, 2], [64, 0, 2], [67, 0, 2]];
    assert.ok(/^C.*\/D$/.test(score.chords([rows], [common], fifths)[0].name));
    assert.equal(score.chords([rows], [common], fifths, 'main')[0].name, 'C');
    // al massimo due accordi per battuta
    const four = [].concat(notes([60, 64, 67], 0, 1), notes([65, 69, 72], 1, 2), notes([67, 71, 74], 2, 3), notes([60, 64, 67], 3, 4));
    assert.equal(score.chords([four], [common], fifths).length, 4);
    assert.equal(score.chords([four], [common], fifths, 'main').length, 2);
    // un cambio sotto il tempo si fonde col precedente
    const merged = score.absorbShort([{ start: 0, end: 2, name: 'C' }, { start: 2, end: 2.5, name: 'F' }, { start: 2.5, end: 4, name: 'G' }]);
    assert.deepEqual(merged, [{ start: 0, end: 2.5, name: 'C' }, { start: 2.5, end: 4, name: 'G' }]);
});
