// Cambi di metro lato pagina: meter_map.js (gemello di meter_map.py), righello, posizioni e richieste del popover
// (studio_meter.js). Esecuzione: node --test tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');

const js = (f) => require(path.join('..', '..', 'home', 'matteo', 'matsynth_web', 'static', 'js', f));
const mm = js('meter_map.js');
const model = js('studio_model.js');
const st = js('studio_tempo.js');
const sm = js('studio_meter.js');

// 4/4 per 2 battute, 6/8 dalla 3 (3 quarti a battuta), 4/4 dalla 5
const SONG = { beats_per_measure: 4, beat_unit: 4,
    meter_changes: [{ bar: 3, beats_per_measure: 6, beat_unit: 8 }, { bar: 5, beats_per_measure: 4 }] };

test('meter_map: senza cambi = la griglia di prima', () => {
    const m = mm.of({ beats_per_measure: 7, beat_unit: 8 });
    assert.strictEqual(m.isConstant, true);
    assert.deepStrictEqual(m.barAt(7.1), Object.assign({}, m.barAt(7.1), { index: 2, start: 7, length: 3.5 }));
    assert.strictEqual(m.bbt(7.5).text, '3.2.1');
    assert.deepStrictEqual(m.changes(), []);
    assert.deepStrictEqual(model.rulerTicks(0, 8, 32, m).map(({ change, ...t }) => t), model.rulerTicks(0, 8, 32, 7, 8));
});

test('meter_map: battute, posizioni e tratti coi cambi', () => {
    const m = mm.of(SONG);
    assert.deepStrictEqual([2, 3, 4, 5].map(m.barToBeat), [8, 11, 14, 18]);
    assert.strictEqual(m.barAt(12.5).index, 3);
    assert.strictEqual(m.barAt(12.5).start, 11);
    assert.strictEqual(m.meterAt(8).text, '6/8');
    assert.strictEqual(m.meterAt(7.99).text, '4/4');
    assert.strictEqual(m.barCeil(8.5), 11);
    assert.strictEqual(m.bbt(8).text, '3.1.1');
    assert.strictEqual(m.bbt(9.5).text, '3.4.1');            // in 6/8 la pulsazione e' l'ottavo
    assert.strictEqual(m.bbt(14).text, '5.1.1');
    assert.deepStrictEqual(m.segments(9, 20).map((s) => [s.start, s.meter.text]), [[8, '6/8'], [14, '4/4']]);
    assert.deepStrictEqual(m.changes(), SONG.meter_changes);
});

test('meter_map: righello con la bandierina sul cambio', () => {
    const ticks = mm.of(SONG).rulerTicks(0, 20, 32);
    const bars = ticks.filter((t) => t.major).map((t) => [t.beat, t.label, t.change]);
    assert.deepStrictEqual(bars, [[0, '1', ''], [4, '2', ''], [8, '3', '6/8'], [11, '4', ''], [14, '5', '4/4'], [18, '6', '']]);
    // in 6/8 le tacche minori sono gli ottavi
    assert.ok(ticks.some((t) => !t.major && t.beat === 8.5));
});

test('meter_map: i cambi ridondanti spariscono, withChange mette e toglie', () => {
    assert.strictEqual(mm.of({ beats_per_measure: 4, meter_changes: [{ bar: 3, beats_per_measure: 4 }] }).isConstant, true);
    assert.deepStrictEqual(mm.withChange(SONG, 7, { num: 3, den: 4 }),
        SONG.meter_changes.concat([{ bar: 7, beats_per_measure: 3 }]));
    assert.deepStrictEqual(mm.withChange(SONG, 3, null), []);    // via il 6/8: il 4/4 dalla 5 ripete il primo
});

test('studio_model.timelineBeats conta battute vere', () => {
    const d = Object.assign({ clips: { 0: [{ start_beat: 0, end_beat: 12 }] } }, SONG);
    // fine a 12 -> battuta 5 (14); +8 = 13 battute, minimo 16 -> inizio della battuta 17
    assert.strictEqual(model.timelineBeats(d), mm.of(SONG).barToBeat(16));
});

test('studio_tempo.parsePos con la mappa del metro', () => {
    const m = mm.of(SONG);
    assert.strictEqual(st.parsePos('3', m), 8);
    assert.strictEqual(st.parsePos('3.4', m), 9.5);
    assert.strictEqual(st.parsePos('3.7', m), null);        // in 6/8 non c'e' la settima pulsazione
    assert.strictEqual(st.parsePos('5.2', m), 15);
    assert.strictEqual(st.parsePos('2.3', 4, 4), 6);         // senza mappa come prima
});

test('studio_meter.requestFor: battuta 1 = metro del brano, altrimenti PUT dei cambi', () => {
    const d = Object.assign({ revision: 7 }, SONG);
    assert.deepStrictEqual(sm.requestFor(d, 1, { num: 3, den: 4 }),
        { method: 'POST', url: '/api/daw/time_signature', body: { beats_per_measure: 3, beat_unit: 4 } });
    assert.deepStrictEqual(sm.requestFor(d, 9, { num: 7, den: 8 }), { method: 'PUT', url: '/api/daw/meter',
        body: { changes: SONG.meter_changes.concat([{ bar: 9, beats_per_measure: 7, beat_unit: 8 }]), expected_revision: 7 } });
    assert.deepStrictEqual(sm.requestFor(d, 5, null).body.changes, [SONG.meter_changes[0]]);
    assert.strictEqual(sm.requestFor(d, 3, { num: 6, den: 8 }), null);           // gia' cosi'
    assert.strictEqual(sm.requestFor(d, 9, { num: 4, den: 4 }), null);           // uguale al metro di prima: niente
    assert.strictEqual(sm.requestFor(d, 9, { num: 4, den: 3 }), null);           // non valido
    assert.deepStrictEqual(sm.listItems(d), [{ bar: 3, text: '6/8', beat: 8 }, { bar: 5, text: '4/4', beat: 14 }]);
});

test('studio_meter.requestFor con `from`: sposta il cambio (-/+ nel popover)', () => {
    const d = { revision: 3, beats_per_measure: 7, beat_unit: 8, meter_changes: [{ bar: 9, beats_per_measure: 4 }] };
    assert.deepStrictEqual(sm.requestFor(d, 8, { num: 4, den: 4 }, 9), { method: 'PUT', url: '/api/daw/meter',
        body: { changes: [{ bar: 8, beats_per_measure: 4 }], expected_revision: 3 } });
    // Metro diverso alla nuova battuta = un cambio in piu', il vecchio resta (4/4 dalla 9, poi 3/4 dalla 10).
    assert.deepStrictEqual(sm.requestFor(d, 10, { num: 3, den: 4 }, 9).body.changes,
        [{ bar: 9, beats_per_measure: 4 }, { bar: 10, beats_per_measure: 3 }]);
    const e = { revision: 1, beats_per_measure: 7, beat_unit: 8, meter_changes: [{ bar: 6, beats_per_measure: 4 }] };
    assert.deepStrictEqual(sm.requestFor(e, 7, { num: 7, den: 8 }, 6).body.changes,
        [{ bar: 6, beats_per_measure: 4 }, { bar: 7, beats_per_measure: 7, beat_unit: 8 }]);
    assert.strictEqual(sm.requestFor(d, 9, { num: 4, den: 4 }, 9), null);        // non spostato, uguale: niente
    assert.deepStrictEqual(sm.requestFor(d, 9, { num: 5, den: 4 }, 9).body.changes, [{ bar: 9, beats_per_measure: 5 }]);
});
