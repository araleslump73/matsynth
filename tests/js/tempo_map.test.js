// Traccia Tempo lato pagina: tempo_map.js, posizione in battiti, forma d'onda, studio_tempo.js. Esecuzione: node --test tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');

const js = (f) => require(path.join('..', '..', 'home', 'matteo', 'matsynth_web', 'static', 'js', f));
const tm = js('tempo_map.js');
const model = js('studio_model.js');
const au = js('studio_audio.js');
const st = js('studio_tempo.js');

const close = (a, b, msg) => assert.ok(Math.abs(a - b) < 1e-9, `${msg || ''} ${a} != ${b}`);

test('tempo_map: un gradino = la formula di prima', () => {
    const m = tm.create([{ beat: 0, bpm: 120 }]);
    assert.strictEqual(m.isConstant, true);
    for (const b of [0, 0.25, 3.7, 1234.5]) {
        assert.strictEqual(m.b2s(b), b * (60 / 120));
        assert.strictEqual(m.s2b(b), b / (60 / 120));
    }
});

test('tempo_map: gradini, conversioni e inversa', () => {
    const m = tm.create([{ beat: 0, bpm: 120 }, { beat: 4, bpm: 60 }, { beat: 8, bpm: 240 }]);
    close(m.b2s(4), 2); close(m.b2s(5), 3); close(m.b2s(8), 6); close(m.b2s(12), 7);
    close(m.s2b(3), 5); close(m.s2b(6.5), 10);
    assert.strictEqual(m.bpmAt(3.99), 120);
    assert.strictEqual(m.bpmAt(4), 60);
    assert.strictEqual(m.bpmAtSeconds(2.5), 60);
    for (let b = 0; b < 20; b += 0.37) close(m.s2b(m.b2s(b)), b);
    assert.deepStrictEqual(m.lanePoints()[1], { beat: 4, value: 60 });
});

test('tempo_map: normalizza (ordine, primo a 0, limiti, gradini ripetuti)', () => {
    assert.deepStrictEqual(tm.normalize([{ beat: 8, bpm: 100 }, { beat: 4, bpm: 120 }], 120),
        [{ beat: 0, bpm: 120 }, { beat: 8, bpm: 100 }]);
    assert.deepStrictEqual(tm.normalize([{ beat: 0, bpm: 500 }, { beat: 2, bpm: 10 }]), [{ beat: 0, bpm: 300 }, { beat: 2, bpm: 30 }]);
    assert.deepStrictEqual(tm.normalize([], 96), [{ beat: 0, bpm: 96 }]);
});

test('tempo_map: of(daw) usa la traccia o il BPM e tiene la cache', () => {
    const tempo = [{ beat: 0, bpm: 120 }, { beat: 4, bpm: 60 }];
    const a = tm.of({ bpm: 120, tempo });
    assert.strictEqual(tm.of({ bpm: 120, tempo }), a);
    assert.strictEqual(a.isConstant, false);
    const b = tm.of({ bpm: 90, tempo: null });
    assert.strictEqual(b.bpm, 90);
    assert.strictEqual(b.isConstant, true);
});

test('tempo_map: una rampa dopo la modifica resta, il gradino spostato riappare', () => {
    const pts = [{ beat: 0, value: 120 }, { beat: 32, value: 90 }];
    // Linea 120 -> 100 nella battuta 5 (battiti 16..20), a semiminime: il tempo resta 100 fino al gradino a 32
    const ramp = { from: 16, to: 20, points: [16, 17, 18, 19].map((b, i) => ({ beat: b, value: 115 - i * 5 })) };
    const out = tm.replaceRange(pts, ramp);
    assert.deepStrictEqual(out.map(p => [p.beat, p.value]), [[0, 120], [16, 115], [17, 110], [18, 105], [19, 100], [32, 90]]);
    // Cancella dall'inizio: il gradino a 0 resta (con il tempo del brano)
    assert.deepStrictEqual(tm.replaceRange(pts, { from: 0, to: 40, points: [] }), [{ beat: 0, value: 120 }]);
    // Sposta in avanti il gradino a 32 (Seleziona, trascinamento orizzontale)
    const moved = tm.replaceRange(pts, { from: 32, to: 36, points: [], move: { from: 32, to: 36 } });
    assert.deepStrictEqual(moved.map(p => [p.beat, p.value]), [[0, 120], [36, 90]]);
    assert.deepStrictEqual(tm.fromLane(out)[4], { beat: 19, bpm: 100 });
});

test('tempo_map: scala verticale della lane', () => {
    assert.deepStrictEqual(tm.laneRange([{ beat: 0, bpm: 120 }]), [100, 140]);
    assert.deepStrictEqual(tm.laneRange([{ beat: 0, bpm: 120 }, { beat: 4, bpm: 60 }]), [50, 130]);
    assert.deepStrictEqual(tm.laneRange([{ beat: 0, bpm: 35 }]), [30, 70]);
    assert.deepStrictEqual(tm.laneRange([{ beat: 0, bpm: 298 }]), [260, 300]);
});

test('studio_model: posizione della testina con la tempo map', () => {
    const daw = { bpm: 120, tempo: [{ beat: 0, bpm: 120 }, { beat: 4, bpm: 60 }] };
    close(model.positionBeats(daw, 3), 5);
    close(model.positionBeats({ bpm: 60 }, 3), 3);
    assert.strictEqual(model.positionBeats(daw, -1), 0);
});

test('studio_audio: la forma d\'onda segue i battiti dentro la clip', () => {
    const clip = { start_s: 1, offset_s: 0.5, dur_s: 3 };     // battiti 2..? con il cambio a 4
    const m = tm.create([{ beat: 0, bpm: 120 }, { beat: 4, bpm: 60 }]);
    close(au.fileTimeAt(clip, null, 0.5), 2);                 // senza map: lineare
    // battiti: inizio 2 (1 s), fine 4 + 2 = 6 (4 s); a meta' (battito 4) = 2 s di timeline = 1,5 s nel file
    close(au.fileTimeAt(clip, m, 0.5), 1.5);
    close(au.fileTimeAt(clip, m, 1), 3.5);
});

test('studio_tempo: dove tocca l\'audio e richieste', () => {
    const daw = { revision: 3, bpm: 120, tempo: [{ beat: 0, bpm: 120 }], clips: { 0: [{ id: 1, start_beat: 0, end_beat: 64 }], 16: [{ id: 5, start_beat: 0, end_beat: 8 }] } };
    assert.deepStrictEqual(st.audioImpact(daw, tm.create([{ beat: 0, bpm: 120 }, { beat: 4, bpm: 60 }])), { first: 4, audio: true });
    assert.deepStrictEqual(st.audioImpact(daw, tm.create([{ beat: 0, bpm: 120 }, { beat: 8, bpm: 60 }])), { first: 8, audio: false });
    assert.deepStrictEqual(st.audioImpact(daw, tm.create([{ beat: 0, bpm: 120 }])), { first: null, audio: false });
    const pts = st.pointsAfter(daw, { from: 4, to: 6, points: [{ beat: 4, value: 110 }, { beat: 5, value: 100 }] });
    assert.deepStrictEqual(pts, [{ beat: 0, bpm: 120 }, { beat: 4, bpm: 110 }, { beat: 5, bpm: 100 }]);
    assert.deepStrictEqual(st.putRequest(daw, pts, 'stretch'),
        { method: 'PUT', url: '/api/daw/tempo', body: { points: pts, audio: 'stretch', expected_revision: 3 } });
    assert.deepStrictEqual(st.trackRequest(daw, false, 'anchor').body, { on: false, expected_revision: 3, audio: 'anchor' });
    assert.deepStrictEqual(st.trackRequest(daw, true).body, { on: true, expected_revision: 3 });
});

test('studio_tempo: posizione scritta battuta.battito.sedicesimo', () => {
    assert.strictEqual(st.parsePos('17', 4), 64);
    assert.strictEqual(st.parsePos('17.3', 4), 66);
    assert.strictEqual(st.parsePos('17.3.2', 4), 66.25);
    assert.strictEqual(st.parsePos(' 5,2 ', 3), 13);
    for (const bad of ['', '0', '17.5', '17.1.5', 'x', '1.0']) assert.strictEqual(st.parsePos(bad, 4), null, bad);
    // metro N/D: battuta.pulsazione.sedicesimo (in 7/8 la pulsazione e' l'ottavo: 2 sedicesimi)
    assert.strictEqual(st.parsePos('2', 7, 8), 3.5);
    assert.strictEqual(st.parsePos('2.3.2', 7, 8), 4.75);
    assert.strictEqual(st.parsePos('2.8', 7, 8), null);
    assert.strictEqual(st.parsePos('1.1.3', 7, 8), null);
    assert.strictEqual(st.parsePos('17.3', 4, 4), 66);
});

test('studio_tempo: modulo dei valori precisi', () => {
    const pts = [{ beat: 0, value: 120 }, { beat: 96, value: 90 }];
    const f = { at: 64, to: 100, from: 120, bars: 0, step: 0.25, bpmeas: 4, origin: null };
    // cambio netto a 100.5 dalla battuta 17: resta fino al gradino a 96
    assert.deepStrictEqual(st.formPoints(pts, Object.assign({}, f, { to: 100.5 })).points.map(p => [p.beat, p.value]),
        [[0, 120], [64, 100.5], [96, 90]]);
    // rampa da 120 a 100 in una battuta, a semiminime: 120 al battito 64 (uguale: tolto), 100 al 68
    const ramp = st.formPoints(pts, Object.assign({}, f, { bars: 1, step: 1 })).points.map(p => [p.beat, p.value]);
    assert.deepStrictEqual(ramp, [[0, 120], [65, 115], [66, 110], [67, 105], [68, 100], [96, 90]]);
    // un gradino spostato: via dal posto di prima
    const moved = st.formPoints(pts, Object.assign({}, f, { at: 80, to: 90, origin: 96 })).points.map(p => [p.beat, p.value]);
    assert.deepStrictEqual(moved, [[0, 120], [80, 90]]);
    // il gradino a 0 non si sposta: il valore cambia e il nuovo si aggiunge
    assert.deepStrictEqual(st.formPoints(pts, Object.assign({}, f, { at: 0, to: 110, origin: 0 })).points[0], { beat: 0, value: 110 });
    assert.strictEqual(st.formPoints(pts, Object.assign({}, f, { to: 20 })).error, 'studio.tf_bpm_non_valido');
    assert.strictEqual(st.formPoints(pts, Object.assign({}, f, { at: null })).error, 'studio.tf_pos_non_valida');
    assert.strictEqual(st.formPoints(pts, Object.assign({}, f, { bars: 1, from: NaN })).error, 'studio.tf_bpm_non_valido');
    assert.strictEqual(st.formPoints(pts, Object.assign({}, f, { bars: 64, step: 0.25 })).error, 'studio.tf_troppi');
    assert.strictEqual(st.formPoints(pts, Object.assign({}, f, { ramp: true, bars: 0 })).error, 'studio.tf_durata_non_valida');
    assert.deepStrictEqual(st.withoutStep(pts, 96), [{ beat: 0, value: 120 }]);
    assert.deepStrictEqual(st.withoutStep(pts, 0), pts);
});
