'use strict';
// Test unitari di state.js. Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const { createState } = require('../../home/matteo/matsynth_web/static/js/state.js');

function fakeStorage(initial) {
    const m = new Map(Object.entries(initial || {}));
    return { getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), _m: m };
}

test('get/set/subscribe/unsubscribe', () => {
    const s = createState({});
    const seen = [];
    const off = s.subscribe('scene', (v) => seen.push(v.name));
    s.set('scene', { scene_id: 's-1', name: 'A', dirty: false });
    off(); off();   // doppia annullazione innocua
    s.set('scene', { scene_id: 's-2', name: 'B', dirty: true });
    assert.deepEqual(seen, ['A']);
    assert.equal(s.subscriberCount('scene'), 0);
    assert.throws(() => s.get('inesistente'));
});

test('un subscriber che lancia non blocca gli altri', () => {
    const s = createState({});
    const orig = console.error; console.error = () => {};
    let ok = false;
    s.subscribe('scene', () => { throw new Error('boom'); });
    s.subscribe('scene', () => { ok = true; });
    s.set('scene', { dirty: true });
    console.error = orig;
    assert.ok(ok);
});

test('patch notifica solo se cambia qualcosa', () => {
    const s = createState({});
    let n = 0; s.subscribe('transport', () => n++);
    assert.equal(s.patch('transport', { bpm: 120 }), false);     // stesso valore di default
    assert.equal(s.patch('transport', { bpm: 100 }), true);
    assert.equal(n, 1);
});

test('ingestDawState aggiorna daw e transport; ingestTick non tocca daw', () => {
    const s = createState({});
    const daw = { is_playing: true, is_recording: false, bpm: 90, beats_per_measure: 3, timeline_position: 2.5, revision: 7, clips: {} };
    s.ingestDawState(daw);
    assert.equal(s.get('daw'), daw);
    assert.deepEqual(s.get('transport'), { is_playing: true, is_recording: false, bpm: 90, beats_per_measure: 3, beat_unit: 4, position: 2.5 });
    s.ingestTick({ t: 3, is_playing: true, is_recording: false, bpm: 90, beats_per_measure: 7, beat_unit: 8 });
    assert.deepEqual([s.get('transport').beats_per_measure, s.get('transport').beat_unit], [7, 8]);    // il metro arriva col tick
    let dawNotified = 0; s.subscribe('daw', () => dawNotified++);
    s.ingestTick({ t: 3.1, is_playing: true, is_recording: false, bpm: 90, beats_per_measure: 3 });
    assert.equal(s.get('transport').position, 3.1);
    assert.equal(dawNotified, 0);
    assert.equal(s.get('daw'), daw);
});

test('tick: la posizione va all orologio, transport notifica solo i cambi veri', () => {
    const s = createState({ now: () => 0 });
    let n = 0, c = 0; s.subscribe('transport', () => n++); s.subscribe('clock', () => c++);
    const t = { t: 1, is_playing: true, is_recording: false, bpm: 120, beats_per_measure: 4 };
    s.ingestTick(t); s.ingestTick(Object.assign({}, t));
    assert.equal(n, 1);                                   // Play
    s.ingestTick(Object.assign({}, t, { t: 1.1 }));
    assert.equal(n, 1);                                   // solo la posizione: nessun ridisegno di chi ascolta transport
    assert.equal(c, 3);
    assert.equal(s.get('transport').position, 1.1);      // ma resta leggibile
    s.ingestTick(Object.assign({}, t, { t: 1.2, is_playing: false }));
    assert.equal(n, 2);                                   // Stop
});

test('orologio: stima tra i tick, correzione dolce, salto, mai all indietro, si ferma senza tick', () => {
    let now = 0;
    const s = createState({ now: () => now });
    s.ingestTick({ t: 10, is_playing: true });
    now = 100; assert.ok(Math.abs(s.clockNow() - 10.1) < 1e-9);
    now = 250; s.ingestTick({ t: 10.24, is_playing: true });          // 10 ms indietro: correzione dolce
    const p = s.clockNow();
    assert.ok(p >= 10.245 - 1e-9 && p < 10.25, 'non torna indietro: ' + p);
    now = 300; s.ingestTick({ t: 4, is_playing: true });               // salto (loop, spostamento)
    assert.equal(s.clockNow(), 4);
    now = 5000; assert.ok(s.clockNow() <= 4.6 + 1e-9, 'senza tick si ferma');
    s.ingestTick({ t: 4.7, is_playing: false });
    now = 9000; assert.equal(s.clockNow(), 4.7);
    assert.equal(s.nextClock({ pos: 1, at: 0, playing: true }, 1.05, true, 0).jump, true);
    assert.equal(s.clockAt({ pos: 2, at: 0, playing: false }, 99999), 2);
});

test('onFrame: un ciclo solo mentre il trasporto gira', () => {
    const frames = [];
    const s = createState({ now: () => 0, raf: fn => frames.push(fn) });
    const got = [];
    s.onFrame(p => got.push(p));
    assert.equal(frames.length, 0);                       // fermo: nessun ciclo
    s.ingestTick({ t: 1, is_playing: true });
    s.ingestTick({ t: 1.01, is_playing: true });
    assert.equal(frames.length, 1);                       // uno solo, anche con piu' tick
    frames.shift()();
    assert.equal(got.length, 1);
    s.ingestTick({ t: 1.2, is_playing: false });
    frames.shift()();                                     // al fotogramma dopo lo stop il ciclo si spegne
    assert.equal(frames.length, 0);
});

test('setSelection: forma 6.8, tipo non valido rifiutato', () => {
    const s = createState({});
    s.setSelection({ kind: 'clip', track: 2, clip_ids: [3] });
    const sel = s.get('selection');
    assert.deepEqual(Object.keys(sel).sort(), ['clip_ids', 'end_beat', 'event_indices', 'kind', 'notes', 'revision', 'start_beat', 'track']);
    assert.equal(sel.kind, 'clip');
    assert.deepEqual(sel.clip_ids, [3]);
    assert.throws(() => s.setSelection({ kind: 'ultimo-clip' }));
    s.clearSelection();
    assert.equal(s.get('selection').kind, 'none');
});

test('selezione: nuova revision invalida note/eventi, filtra clip, conserva range (6.8)', () => {
    const s = createState({});
    s.ingestDawState({ revision: 1, clips: { 0: [{ id: 3 }, { id: 4 }] } });
    s.setSelection({ kind: 'notes', track: 0, notes: [{ on_idx: 1, off_idx: 2 }], clip_ids: [3, 4] });
    assert.equal(s.get('selection').revision, 1);
    s.ingestDawState({ revision: 2, clips: { 0: [{ id: 4 }] } });
    let sel = s.get('selection');
    assert.deepEqual(sel.notes, []);
    assert.deepEqual(sel.clip_ids, [4]);
    assert.equal(sel.kind, 'track');            // note invalidate -> si torna alla traccia
    assert.equal(sel.revision, 2);

    s.setSelection({ kind: 'clip', track: 0, clip_ids: [4] });
    s.ingestDawState({ revision: 3, clips: { 0: [] } });
    assert.equal(s.get('selection').kind, 'track');       // clip scomparso
    assert.deepEqual(s.get('selection').clip_ids, []);

    s.setSelection({ kind: 'range', track: 1, start_beat: 4, end_beat: 8 });
    s.ingestDawState({ revision: 4, clips: {} });
    sel = s.get('selection');
    assert.equal(sel.kind, 'range');
    assert.equal(sel.start_beat, 4);
    assert.equal(sel.end_beat, 8);
});

test('stessa revision non tocca la selezione; i tick mai', () => {
    const s = createState({});
    s.ingestDawState({ revision: 5, clips: { 0: [{ id: 1 }] } });
    s.setSelection({ kind: 'notes', track: 0, notes: [{ on_idx: 0, off_idx: 1 }] });
    let n = 0; s.subscribe('selection', () => n++);
    s.ingestDawState({ revision: 5, clips: { 0: [{ id: 1 }] } });
    s.ingestTick({ t: 9, is_playing: true });
    assert.equal(n, 0);
    assert.equal(s.get('selection').notes.length, 1);
});

test('updatePartCC copy-on-write con meta.origin', () => {
    const s = createState({});
    s.set('parts', { source: 'api', items: [{ part_id: 0, cc: { 7: 100 } }, { part_id: 1, cc: {} }], conflicts: [], runtime: [] });
    const before = s.get('parts');
    const metas = []; s.subscribe('parts', (v, d, m) => metas.push(m));
    s.updatePartCC(0, 7, 64, { origin: 'pannello-1' });
    assert.equal(before.items[0].cc[7], 100, 'lo snapshot precedente non cambia');
    assert.equal(s.getPart(0).cc['7'], 64);
    assert.equal(s.getPart(1).cc['7'], undefined);
    assert.deepEqual(metas[0], { part_id: 0, cc: 7, value: 64, origin: 'pannello-1' });
    s.updatePartCC(5, 10, 33);             // parte non presente: creata
    assert.equal(s.getPart(5).cc['10'], 33);
});

test('mergePartsUpdate sostituisce solo le parti indicate', () => {
    const s = createState({});
    s.set('parts', { source: 'api', items: [{ part_id: 0, v: 1 }, { part_id: 1, v: 1 }], conflicts: [], runtime: [] });
    s.mergePartsUpdate({ parts: [{ part_id: 1, v: 2 }], conflicts: [{ type: 'shared_input' }] });
    assert.deepEqual(s.get('parts').items, [{ part_id: 0, v: 1 }, { part_id: 1, v: 2 }]);
    assert.equal(s.get('parts').conflicts.length, 1);
    s.mergePartsUpdate(null);             // payload malformato ignorato
    assert.equal(s.get('parts').items.length, 2);
});

test('prefs: persistenza in matsynth.prefs.v1, storage corrotto o che lancia', () => {
    const st = fakeStorage();
    const s = createState({ storage: st });
    s.setPref('lastView', 'live');
    assert.equal(s.getPref('lastView', 'studio'), 'live');
    assert.deepEqual(JSON.parse(st._m.get('matsynth.prefs.v1')), { lastView: 'live' });
    const s2 = createState({ storage: st });
    assert.equal(s2.getPref('lastView', 'studio'), 'live');

    assert.equal(createState({ storage: fakeStorage({ 'matsynth.prefs.v1': '{non json' }) }).getPref('x', 7), 7);
    assert.equal(createState({ storage: fakeStorage({ 'matsynth.prefs.v1': '[1,2]' }) }).getPref('x', 8), 8);

    const throwing = { getItem() { throw new Error('SecurityError'); }, setItem() { throw new Error('QuotaExceeded'); } };
    const s3 = createState({ storage: throwing });
    assert.doesNotThrow(() => s3.setPref('a', 1));
    assert.equal(s3.getPref('a', 0), 1, 'resta in memoria');
    assert.doesNotThrow(() => createState({}).setPref('b', 2));
});

test('selezione multipla: items e tracks sopravvivono a setSelection e alle revisioni', () => {
    const s = createState({});
    s.ingestDawState({ revision: 1, clips: { 0: [{ id: 3 }], 16: [{ id: 9 }] } });
    s.setSelection({ kind: 'clip', track: 16, clip_ids: [9], items: [{ track: 0, id: 3 }, { track: 16, id: 9 }] });
    assert.deepEqual(s.get('selection').items, [{ track: 0, id: 3 }, { track: 16, id: 9 }]);
    s.ingestDawState({ revision: 2, clips: { 0: [{ id: 3 }], 16: [] } });
    let sel = s.get('selection');
    assert.equal(sel.kind, 'clip');
    assert.equal(sel.track, 0, 'la traccia attiva passa a una che ha ancora clip');
    assert.deepEqual(sel.clip_ids, [3]);
    assert.equal(sel.items, undefined, 'una traccia sola: forma di sempre');
    s.setSelection({ kind: 'track', track: 2, tracks: [2, 5] });
    assert.deepEqual(s.get('selection').tracks, [2, 5]);
    s.setSelection({ kind: 'track', track: 2, tracks: [2] });
    assert.equal(s.get('selection').tracks, undefined);
});

// ── Orologio con l'ora del Pi (`pm`): il ritardo di rete non muove il cursore ────────────────────────────────
function simulate(opts) {
    // Il Pi suona dal secondo `start`; manda un tick ogni 250 ms con `pm` = suo orologio; la rete li ritarda.
    let now = 0, seed = opts.seed || 7;
    const rnd = () => { seed = (seed * 1664525 + 1013904223) % 4294967296; return seed / 4294967296; };
    const s = createState({ now: () => now });
    const piOffset = 123456;                               // l'orologio del Pi non c'entra con quello della pagina
    const truth = ms => opts.start + ms / 1000;            // posizione vera a `ms` dall'avvio (senza loop)
    const wrap = p => (opts.loop && p >= opts.loop[1]) ? opts.loop[0] + (p - opts.loop[1]) % (opts.loop[1] - opts.loop[0]) : p;
    const inbox = [];
    let worst = 0, back = 0, jumps = 0, prev = null, prevTrue = null;
    for (now = 0; now <= opts.ms; now += 4) {
        if (now % 250 === 0) {
            const delay = opts.base + rnd() * opts.jitter;
            inbox.push({ at: now + delay, tick: Object.assign({ t: wrap(truth(now)), pm: (now + piOffset) / 1000, is_playing: true }, opts.loop ? { loop: opts.loop } : {}) });
        }
        while (inbox.length && inbox[0].at <= now) s.ingestTick(inbox.shift().tick);
        inbox.sort((a, b) => a.at - b.at);
        if (now % 16 === 0 && s.get('clock').playing) {
            const p = s.clockNow(), tr = wrap(truth(now));
            if (now > 2000) {
                let d = p - tr;
                if (opts.loop) { const L = opts.loop[1] - opts.loop[0]; d = ((d % L) + L + L / 2) % L - L / 2; }
                worst = Math.max(worst, Math.abs(d));
                if (prev !== null && p < prev - 0.001 && !(opts.loop && prev - p > 1)) back++;     // il giro del loop e' un salto indietro lungo il giro
                if (prev !== null && Math.abs(p - prev) > 0.05 && !(opts.loop && prev - p > 1)) jumps++;
            }
            prev = p; prevTrue = tr;
        }
    }
    return { worst, back, jumps };
}

test('orologio con pm: ritardi di rete casuali 5-125 ms non fanno saltare ne tornare indietro il cursore', () => {
    const r = simulate({ start: 10, ms: 30000, base: 5, jitter: 120 });
    assert.equal(r.back, 0);
    assert.equal(r.jumps, 0);
    assert.ok(r.worst < 0.05, 'scarto massimo dalla posizione vera (resta indietro del ritardo minimo): ' + r.worst);
});

test('orologio con pm: giro del loop senza sforare ne fermarsi', () => {
    const r = simulate({ start: 3, ms: 30000, base: 5, jitter: 100, loop: [2, 6] });
    assert.equal(r.back, 0);
    assert.ok(r.worst < 0.06, 'scarto massimo: ' + r.worst);
});

test('orologio con pm: spostamento grande = salto, tick senza pm = comportamento di prima', () => {
    let now = 0;
    const s = createState({ now: () => now });
    s.ingestTick({ t: 5, pm: 100, is_playing: true });
    now = 250; s.ingestTick({ t: 5.25, pm: 100.25, is_playing: true });
    now = 500; s.ingestTick({ t: 1, pm: 100.5, is_playing: true });     // il Pi e' stato spostato
    assert.ok(Math.abs(s.clockNow() - 1) < 0.01);
    const k = s.createSkew();
    assert.equal(k.at(10, 1000), 10000 + (1000 - 10000));              // un solo campione: vale il suo arrivo
    assert.equal(k.at(10.25, 1300), 10000 + (1000 - 10000) + 250);     // 50 ms di ritardo in piu': non conta
    assert.equal(s.nextClock({ pos: 1, at: 0, playing: true }, 1.05, true, 0).jump, true);
});
