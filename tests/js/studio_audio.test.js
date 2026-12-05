// Tracce audio in Studio (studio_audio.js e le parti audio di studio_model.js). Esecuzione: node --test tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');

const js = (f) => require(path.join('..', '..', 'home', 'matteo', 'matsynth_web', 'static', 'js', f));
const au = js('studio_audio.js');
const model = js('studio_model.js');

const DAW = {
    revision: 7, bpm: 120, beats_per_measure: 4, clipboard: null,
    clips: { 0: [{ id: 1, start_beat: 0, end_beat: 4 }], 16: [{ id: 5, start_beat: 0, end_beat: 4 }, { id: 6, start_beat: 4, end_beat: 6 }] },
    audio: { armed: null, tracks: [{ id: 0, name: 'Voce', clips: [{ id: 5, file: 'a.wav', offset_s: 0, dur_s: 2 }] }, { id: 1, name: 'Base', clips: [] }] }
};

test('audio: righe, nomi e geometria', () => {
    assert.strictEqual(model.isAudio(15), false);
    assert.strictEqual(model.isAudio(16), true);
    assert.strictEqual(model.trackLabel(DAW, 16), 'Voce');
    assert.strictEqual(model.trackGeometry([], new Array(24).fill(false)).totalHeight, 24 * 64);
    assert.strictEqual(model.trackGeometry([], []).totalHeight, 16 * 64);
    assert.strictEqual(model.clipsOf(DAW, 16).length, 2);
});

test('audio: stessi strumenti del MIDI, con le richieste sulle clip audio', () => {
    const sel = { kind: 'clip', track: 16, clip_ids: [5] };
    const st = model.commandStates({ daw: DAW, sel, transport: {}, busy: false, cursorBeat: 2 });
    for (const c of ['copy', 'cut', 'duplicate', 'split', 'merge', 'delete', 'move', 'resize']) assert.strictEqual(st[c].enabled, true, c);
    for (const c of ['transpose', 'create', 'duplicate_track']) assert.strictEqual(st[c].enabled, false, c);
    assert.deepStrictEqual(model.buildRequest('split', DAW, sel, { cursorBeat: 2 }),
        { method: 'POST', url: '/api/audio_clips/split', body: { channel: 16, expected_revision: 7, clip_id: 5, split_beat: 2 } });
    assert.deepStrictEqual(model.buildRequest('merge', DAW, sel).body.clip_ids, [5, 6]);
    assert.strictEqual(model.buildRequest('move', DAW, sel, { target: 8, targetTrack: 17 }).body.target_channel, 17);
    assert.strictEqual(model.buildRequest('move', DAW, sel, { target: 8, targetTrack: 2 }).body.target_channel, undefined);
    assert.strictEqual(model.buildRequest('paste', DAW, { kind: 'track', track: 17 }, { cursorBeat: 3 }).url, '/api/audio_clips/paste');
    assert.ok(model.buildRequest('transpose', DAW, sel, { semitones: 1 }).error);
    assert.strictEqual(model.buildRequest('loop_from_sel', DAW, sel).url, '/api/daw/loop_points');
    assert.strictEqual(model.buildRequest('copy', DAW, { kind: 'clip', track: 0, clip_ids: [1] }).url, '/api/daw/copy');
});

test('audio: gli appunti non passano da audio a MIDI e viceversa', () => {
    const paste = (clipboard, track) => model.commandStates({ daw: Object.assign({}, DAW, { clipboard }), sel: { kind: 'track', track }, transport: {} }).paste.enabled;
    assert.strictEqual(paste({ kind: 'clip', audio: true }, 17), true);
    assert.strictEqual(paste({ kind: 'clip', audio: true }, 0), false);
    assert.strictEqual(paste({ kind: 'clip', audio: false }, 17), false);
    assert.strictEqual(paste({ kind: 'clip', audio: false }, 0), true);
});

test('audio: forma d\'onda e scelte dell\'ingresso', () => {
    const peaks = new Uint8Array([0, 10, 200, 5]);
    assert.strictEqual(au.peakBetween(peaks, 0, 0.04), 200);
    assert.strictEqual(au.peakBetween(peaks, 0.03, 0.031), 5);
    assert.strictEqual(au.peakBetween(peaks, 1, 2), 0);
    assert.deepStrictEqual(au.findClip(DAW, 5).file, 'a.wav');
    assert.strictEqual(au.findClip(DAW, 99), null);
    assert.deepStrictEqual(au.inputOptions(0, []).map((o) => o.value), ['', '1', '2', '1,2']);
    assert.deepStrictEqual(au.inputOptions(4, [1]).map((o) => o.value), ['', '1', '2', '3', '4', '1,2', '3,4']);
    assert.strictEqual(au.importMessage({ state: 'idle' }), null);
    assert.match(au.importMessage({ state: 'converting', name: 'x.mp3' }).text, /x\.mp3/);
});

test('cambio di tempo con audio: messaggi di avanzamento e di esito', () => {
    const fx = js('studio_fx.js');
    const s = { effect: 'tempo', bpm: 100, done_n: 0, total_n: 2, error: null };
    assert.strictEqual(fx.statusMessage(Object.assign({}, s, { state: 'working' })).kind, 'ok');
    assert.match(fx.statusMessage(Object.assign({}, s, { state: 'working' })).text, /100/);
    assert.match(fx.statusMessage(Object.assign({}, s, { state: 'done' })).text, /100/);
    const bad = fx.statusMessage(Object.assign({}, s, { state: 'error', error: { message: 'cambiato' } }));
    assert.strictEqual(bad.kind, 'error');
    assert.match(bad.text, /cambiato/);
    assert.strictEqual(fx.statusMessage({ effect: 'dc', state: 'working' }), null);     // gli effetti: nel pannello
});

test('EQ della traccia: valori, curva come mateq/eq.h', () => {
    assert.deepStrictEqual(au.eqOf({}), { low: 0, mid: 0, high: 0 });
    assert.deepStrictEqual(au.eqOf({ eq: { low: 3, mid: 0, high: -2 } }), { low: 3, mid: 0, high: -2 });
    assert.ok(au.eqFlat({ low: 0, mid: 0, high: 0 }) && !au.eqFlat({ low: 0, mid: 1, high: 0 }));
    assert.strictEqual(au.eqDb(3), '+3');
    assert.strictEqual(au.eqDb(-2), '-2');
    const near = (a, b, tol) => assert.ok(Math.abs(a - b) < tol, a + ' ~ ' + b);
    au.eqResponse({ low: 0, mid: 0, high: 0 }, [20, 1000, 20000]).forEach((db) => near(db, 0, 1e-9));
    const [lo, mid, hi] = au.eqResponse({ low: 12, mid: -6, high: 9 }, [20, 1000, 20000]);
    near(lo, 12, 0.6);          // shelf: tutto il guadagno sotto la frequenza
    near(mid, -6, 0.6);         // campana: il guadagno pieno al centro
    near(hi, 9, 0.8);
    const path = au.eqPath({ low: 0, mid: 0, high: 0 }, 300, 96, 10);
    assert.ok(path.startsWith('M0.0 48.0') && path.split('L').length === 11);
});
