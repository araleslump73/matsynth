'use strict';
// Test unitari di studio_model.js (fase ui-studio, contracts.md 6.4-6.8 e 8.2). Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const m = require('../../home/matteo/matsynth_web/static/js/studio_model.js');
const fs = require('node:fs');
const path = require('node:path');
const WEB_DIR_S4 = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web');

function daw(extra) {
    return Object.assign({
        bpm: 120, beats_per_measure: 4, revision: 7, max_duration: 0, loop_end: 0, clipboard: null,
        track_names: { 0: 'Piano' },
        clips: { 0: [{ id: 1, start_beat: 0, end_beat: 4, name: 'A' }, { id: 2, start_beat: 8, end_beat: 12, name: 'B' }] }
    }, extra || {});
}
const clipSel = (ids, track) => ({ kind: 'clip', track: track || 0, clip_ids: ids });

test('snapBeat: griglia, libero e arrotondamento', () => {
    assert.equal(m.snapBeat(1.3, 0.5), 1.5);
    assert.equal(m.snapBeat(1.2, 0.5), 1);
    assert.equal(m.snapBeat(1.2345678, 0), 1.234568);
    assert.equal(m.snapBeat('x', 1), 0);
});

test('firstNoteFrom: prima nota che inizia a beat o dopo (ricerca binaria)', () => {
    const notes = [[60, 0, 1], [62, 1, 2], [64, 1, 3], [65, 4, 5]];
    assert.equal(m.firstNoteFrom(notes, -1), 0);
    assert.equal(m.firstNoteFrom(notes, 0), 0);
    assert.equal(m.firstNoteFrom(notes, 1), 1);          // piu' note allo stesso beat: la prima
    assert.equal(m.firstNoteFrom(notes, 1.5), 3);
    assert.equal(m.firstNoteFrom(notes, 4), 3);
    assert.equal(m.firstNoteFrom(notes, 4.1), 4);        // oltre l'ultima: lunghezza dell'elenco
    assert.equal(m.firstNoteFrom([], 3), 0);
});

test('zoomStep resta nei livelli e aggancia valori fuori tabella', () => {
    const L = m.ZOOM_LEVELS;
    assert.equal(m.zoomStep(L[L.length - 1], 1), L[L.length - 1]);
    assert.equal(m.zoomStep(L[0], -1), L[0]);
    assert.ok(L.includes(m.zoomStep(33, 1)));
});

test('altezza e visibilita\' tracce producono geometria compatta senza spazi vuoti', () => {
    const sizes = Array(16).fill('medium');
    const hidden = Array(16).fill(false);
    sizes[1] = 'large';
    sizes[3] = 'compact';
    hidden[1] = true;
    const layout = m.trackGeometry(sizes, hidden);
    assert.equal(layout.heights[1], 110);
    assert.equal(layout.tops[2], 64);
    assert.equal(layout.tops[3], 128);
    assert.equal(layout.totalHeight, 14 * 64 + 40);
    assert.equal(m.trackGeometry(null, null).totalHeight, 16 * 64);
    assert.deepEqual(['large', 'compact', 'medium'], [
        m.nextTrackSize('medium'), m.nextTrackSize('large'), m.nextTrackSize('compact')
    ]);
});

test('timelineBeats: minimo 16 battute, margine di 8 oltre l\'ultimo clip', () => {
    assert.equal(m.timelineBeats(daw({ clips: {} })), 64);
    const d = daw({ clips: { 3: [{ id: 9, start_beat: 0, end_beat: 100 }] } });
    assert.equal(m.timelineBeats(d), (Math.ceil(100 / 4) + 8) * 4);
    // durata eventi liberi in secondi: 60 s a 120 BPM = 120 beat
    assert.equal(m.timelineBeats(daw({ clips: {}, max_duration: 60 })), (30 + 8) * 4);
});

test('layoutClips: corsie solo per i clip sovrapposti (D3)', () => {
    const out = m.layoutClips([
        { id: 3, start_beat: 2, end_beat: 6 },
        { id: 1, start_beat: 0, end_beat: 4 },
        { id: 4, start_beat: 3, end_beat: 5 },
        { id: 5, start_beat: 10, end_beat: 12 }
    ]);
    const by = Object.fromEntries(out.map(o => [o.clip.id, o]));
    assert.deepEqual([by[1].lane, by[3].lane, by[4].lane], [0, 1, 2]);
    assert.deepEqual([by[1].lanes, by[3].lanes, by[4].lanes], [3, 3, 3]);
    assert.deepEqual([by[5].lane, by[5].lanes], [0, 1]);
    // clip adiacenti (fine = inizio) non si sovrappongono
    const adj = m.layoutClips([{ id: 1, start_beat: 0, end_beat: 4 }, { id: 2, start_beat: 4, end_beat: 8 }]);
    assert.deepEqual(adj.map(o => [o.lane, o.lanes]), [[0, 1], [0, 1]]);
});

test('rulerTicks: etichette delle battute diradate quando lo zoom e\' basso', () => {
    const dense = m.rulerTicks(0, 16, 32, 4).filter(t => t.major).map(t => t.label);
    assert.deepEqual(dense, ['1', '2', '3', '4', '5']);
    const sparse = m.rulerTicks(0, 64, 6, 4).filter(t => t.major).map(t => t.label);
    assert.deepEqual(sparse, ['1', '3', '5', '7', '9', '11', '13', '15', '17']);
    assert.ok(m.rulerTicks(0, 16, 6, 4).every(t => t.major));
});

test('dragMove/dragResize: snap, niente beat negativi, durata minima', () => {
    const c = { start_beat: 4, end_beat: 8 };
    assert.equal(m.dragMove(c, 1.3, 1), 5);
    assert.equal(m.dragMove(c, -10, 1), 0);
    assert.equal(m.dragResize(c, 2.2, 0.5), 10);
    assert.equal(m.dragResize(c, -9, 1), 5, 'con lo snap la durata minima cade sulla griglia');
    assert.equal(m.dragResize(c, -9, 0), 4 + m.MIN_CLIP_BEATS, 'snap libero: durata minima esatta');
    assert.equal(m.dragResize(c, -9, 0.0625), 4 + m.MIN_CLIP_BEATS);
    assert.deepEqual(m.normalizeRange(6, 2), { start_beat: 2, end_beat: 6 });
});

test('dragMove/dragResize/dragResizeStart: con snap il risultato e\' sempre un multiplo del passo', () => {
    const onGrid = (v, s) => Math.abs(v / s - Math.round(v / s)) < 1e-9;
    [1, 0.5, 0.25, 0.125].forEach(s => {
        const c = { start_beat: 4, end_beat: 8.4 };
        for (let d = -12; d <= 12; d += 0.07) {
            assert.ok(onGrid(m.dragMove(c, d, s), s), 'move ' + d + ' @' + s);
            assert.ok(onGrid(m.dragResize(c, d, s), s), 'resize ' + d + ' @' + s);
            assert.ok(onGrid(m.dragResizeStart(c, d, s), s), 'resize_start ' + d + ' @' + s);
        }
    });
});

test('dragResizeStart: snap, mai sotto 0 ne\' oltre fine - durata minima', () => {
    const c = { start_beat: 4, end_beat: 8 };
    assert.equal(m.dragResizeStart(c, -1.3, 1), 3);
    assert.equal(m.dragResizeStart(c, -10, 1), 0);
    assert.equal(m.dragResizeStart(c, 9, 1), 7, 'con lo snap il limite cade sulla griglia');
    assert.equal(m.dragResizeStart(c, 9, 0), 8 - m.MIN_CLIP_BEATS, 'snap libero: durata minima esatta');
    const req = m.buildRequest('resize_start', { revision: 3, clips: { 0: [{ id: 1, start_beat: 4, end_beat: 8 }] } },
        { kind: 'clip', track: 0, clip_ids: [1] }, { target: 2 });
    assert.equal(req.url, '/api/daw/clip/resize_start');
    assert.equal(req.body.new_start_beat, 2);
});

test('commandStates: motivazioni con selezione vuota, clip singolo e multipli', () => {
    let st = m.commandStates({ daw: daw(), sel: { kind: 'none' } });
    assert.equal(st.copy.enabled, false);
    assert.match(st.copy.reason, /Seleziona/);
    assert.match(st.paste.reason, /traccia/);

    st = m.commandStates({ daw: daw(), sel: clipSel([1]), cursorBeat: 2 });
    for (const k of ['copy', 'cut', 'duplicate', 'split', 'delete', 'transpose', 'move', 'resize', 'loop_from_sel']) {
        assert.equal(st[k].enabled, true, k);
    }
    assert.equal(st.merge.enabled, true);              // S4: un clip singolo si unisce al successivo
    assert.match(st.paste.reason, /Appunti vuoti/);
    st = m.commandStates({ daw: daw(), sel: clipSel([2]), cursorBeat: 9 });
    assert.equal(st.merge.enabled, false);             // ultimo clip della traccia: niente dopo
    assert.match(st.merge.reason, /Nessun clip dopo/);

    st = m.commandStates({ daw: daw(), sel: clipSel([1]), cursorBeat: 6 });
    assert.match(st.split.reason, /cursore/);

    st = m.commandStates({ daw: daw(), sel: clipSel([1, 2]) });
    for (const k of ['merge', 'delete', 'duplicate', 'copy', 'cut', 'transpose', 'loop_from_sel']) assert.equal(st[k].enabled, true, k);
    for (const k of ['split', 'resize', 'move']) assert.equal(st[k].enabled, false, k);
});

test('commandStates: trasporto attivo, busy e appunti', () => {
    const d = daw({ clipboard: { kind: 'clip', length_beats: 4 } });
    let st = m.commandStates({ daw: d, sel: clipSel([1]), transport: { is_playing: true } });
    assert.equal(st.copy.enabled, true, 'copiare non modifica: ammesso in Play');
    assert.match(st.cut.reason, /Ferma/);
    assert.match(st.paste.reason, /Ferma/);
    st = m.commandStates({ daw: d, sel: { kind: 'track', track: 0 }, transport: { is_recording: true } });
    assert.match(st.clear_track.reason, /Record/);
    st = m.commandStates({ daw: d, sel: { kind: 'track', track: 0 } });
    assert.equal(st.paste.enabled, true);
    st = m.commandStates({ daw: d, sel: { kind: 'track', track: 0 }, busy: true });
    assert.match(st.paste.reason, /Attendi/);
    st = m.commandStates({ daw: d, sel: { kind: 'range', track: 0, start_beat: 2, end_beat: 6 } });
    assert.equal(st.create.enabled, true);
    assert.equal(st.clear_range.enabled, true);
    assert.equal(st.delete.enabled, false);
});

test('buildRequest: URL, channel, expected_revision e limiti', () => {
    const d = daw();
    let r = m.buildRequest('split', d, clipSel([1]), { cursorBeat: 2 });
    assert.deepEqual(r, { method: 'POST', url: '/api/daw/clip/split',
        body: { channel: 0, expected_revision: 7, clip_id: 1, split_beat: 2 } });
    r = m.buildRequest('transpose', d, clipSel([2]), { semitones: 99 });
    assert.equal(r.body.semitones, m.TRANSPOSE_MAX);
    r = m.buildRequest('merge', d, clipSel([1, 2]));
    assert.deepEqual(r.body.clip_ids, [1, 2]);
    r = m.buildRequest('copy', d, { kind: 'range', track: 0, start_beat: 1, end_beat: 3 });
    assert.deepEqual(r.body, { channel: 0, expected_revision: 7, start_beat: 1, end_beat: 3 });
    r = m.buildRequest('clear_range', d, { kind: 'range', track: 5, start_beat: 1, end_beat: 3 });
    assert.equal(r.url, '/api/daw/track/5/clear_range');
    r = m.buildRequest('move', d, clipSel([1]), { target: -3 });
    assert.equal(r.body.target_start_beat, 0);
    r = m.buildRequest('loop_from_sel', d, clipSel([2]));
    assert.deepEqual(r.body, { start_beat: 8, end_beat: 12 });
    r = m.buildRequest('delete', d, clipSel([1, 2]));
    assert.deepEqual(r, { method: 'POST', url: '/api/daw/clips/batch',
        body: { op: 'delete', items: [{ track: 0, id: 1 }, { track: 0, id: 2 }], expected_revision: 7 } });
    assert.ok(m.buildRequest('delete', d, clipSel([99])).error, 'clip sparito (ID non piu\' valido)');
    assert.ok(m.buildRequest('boh', d, clipSel([1])).error);
});

test('selectionAfter e toggleClipSelection', () => {
    const sel = clipSel([1]);
    assert.deepEqual(m.selectionAfter('split', sel, { new_clip_id: 5 }), clipSel([5]));
    assert.deepEqual(m.selectionAfter('create', { kind: 'range', track: 0 }, { clip: { id: 8 } }), clipSel([8]));
    assert.deepEqual(m.selectionAfter('delete', sel, {}), { kind: 'track', track: 0 });
    assert.equal(m.selectionAfter('move', sel, {}), null);

    let s = m.toggleClipSelection(sel, 0, 2, true);
    assert.deepEqual(s.clip_ids, [1, 2]);
    s = m.toggleClipSelection(s, 0, 1, true);
    assert.deepEqual(s.clip_ids, [2]);
    assert.deepEqual(m.toggleClipSelection(s, 0, 2, true), { kind: 'track', track: 0 });
    assert.deepEqual(m.toggleClipSelection(s, 3, 4, true),
        { kind: 'clip', track: 3, clip_ids: [4], items: [{ track: 0, id: 2 }, { track: 3, id: 4 }] }, 'altra traccia: si aggiunge');
    assert.deepEqual(m.toggleClipSelection(s, 3, 4, false), clipSel([4], 3), 'tocco semplice: riparte');
    assert.deepEqual(m.toggleClipSelection(clipSel([1, 2]), 0, 2, false), clipSel([2]));
});

test('rulerTicks e timelineBeats col metro: pulsazioni e battute di 7/8 e 6/8', () => {
    const t78 = m.rulerTicks(0, 7.5, 64, 7, 8);
    assert.deepEqual(t78.filter(t => t.major).map(t => [t.beat, t.label]), [[0, '1'], [3.5, '2'], [7, '3']]);
    assert.equal(t78.filter(t => !t.major).length, 13);                       // 6 ottavi per battuta oltre al battere, +7.5
    assert.ok(t78.every(t => Number.isInteger(t.beat * 2)));                 // sempre sulla griglia degli ottavi
    assert.deepEqual(m.rulerTicks(3.6, 7.1, 64, 7, 8).filter(t => t.major).map(t => t.label), ['2', '3']);
    assert.deepEqual(m.rulerTicks(0, 6, 64, 6, 8).filter(t => t.major).map(t => t.beat), [0, 3, 6]);
    // in /4 come prima (denominatore assente = 4)
    assert.deepEqual(m.rulerTicks(0, 16, 32, 4, 4), m.rulerTicks(0, 16, 32, 4));
    assert.equal(m.timelineBeats({ beats_per_measure: 7, beat_unit: 8 }), 16 * 3.5);
    assert.equal(m.timelineBeats({ beats_per_measure: 4 }), 64);
});

test('describeSelection e trackLabel', () => {
    const d = daw();
    assert.equal(m.trackLabel(d, 0), 'Piano');
    assert.equal(m.trackLabel(d, 4), 'Traccia 5');
    assert.match(m.describeSelection(d, clipSel([1])), /«A»/);
    assert.match(m.describeSelection(d, clipSel([1, 2])), /^2 clip/);
    assert.equal(m.describeSelection(d, null), 'Nessuna selezione');
});

test('allineamento timeline: HEAD_W di studio.js = --st-head di studio.css e l\'intestazione non puo\' allargarsi', () => {
    // Regressione: l'intestazione traccia (flex-basis 168 px) cresceva a ~187 px per il contenuto, mentre righello, playhead e
    // densita' restavano a 168: le barre delle note finivano fuori dai rettangoli dei clip.
    const fs = require('node:fs');
    const path = require('node:path');
    const web = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web', 'static');
    const js = fs.readFileSync(path.join(web, 'js', 'studio.js'), 'utf8');
    const css = fs.readFileSync(path.join(web, 'css', 'studio.css'), 'utf8');
    const jsW = /var HEAD_W = (\d+);/.exec(js);
    const cssW = /--st-head:\s*(\d+)px/.exec(css);
    assert.ok(jsW && cssW, 'costanti non trovate');
    assert.equal(jsW[1], cssW[1]);
    const head = /\.st-head \{[^}]*\}/.exec(css)[0];
    assert.match(head, /min-width:\s*0/);
    assert.match(head, /max-width:\s*var\(--st-head\)/);
});

test('densita\' nei clip: il disegno ritaglia ogni barra sul rettangolo del clip', () => {
    const fs = require('node:fs');
    const path = require('node:path');
    const js = fs.readFileSync(path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web', 'static', 'js', 'studio.js'), 'utf8');
    assert.match(js, /function clipRect\(/);
    assert.match(js, /c\.rect\(rx, ry, rw, rh\); c\.clip\(\)/);
});

test('mergeTargets (S4): successivo, più clip, intervallo', () => {
    const d = daw({ clips: { 0: [{ id: 5, start_beat: 8, end_beat: 12 }, { id: 1, start_beat: 0, end_beat: 4 }, { id: 9, start_beat: 4, end_beat: 6 }] } });
    assert.deepEqual(m.mergeTargets(d, clipSel([1])).map((c) => c.id), [1, 9]);
    assert.deepEqual(m.mergeTargets(d, clipSel([9])).map((c) => c.id), [9, 5]);
    assert.deepEqual(m.mergeTargets(d, clipSel([5])).map((c) => c.id), [5]);
    assert.deepEqual(m.mergeTargets(d, clipSel([5, 1])).map((c) => c.id), [1, 5]);
    assert.deepEqual(m.mergeTargets(d, { kind: 'range', track: 0, start_beat: 3, end_beat: 9 }).map((c) => c.id), [1, 9, 5]);
    assert.deepEqual(m.mergeTargets(d, { kind: 'none' }), []);
    const r = m.buildRequest('merge', d, clipSel([1]));
    assert.deepEqual(r.body.clip_ids, [1, 9]);
    assert.ok(m.buildRequest('merge', d, clipSel([5])).error);
});

test('buildRequest move (D36): target_channel solo se la traccia cambia', () => {
    const d = daw();
    assert.equal(m.buildRequest('move', d, clipSel([1]), { target: 2, targetTrack: 3 }).body.target_channel, 3);
    assert.equal(m.buildRequest('move', d, clipSel([1]), { target: 2, targetTrack: 0 }).body.target_channel, undefined);
    assert.equal(m.buildRequest('move', d, clipSel([1]), { target: 2 }).body.target_channel, undefined);
    assert.equal(m.buildRequest('move', d, clipSel([1]), { target: 2, targetTrack: 16 }).body.target_channel, undefined);
});

test('S4: forbici, tasti S/U/B e trascinamento tra tracce cablati in studio.js', () => {
    const src = fs.readFileSync(path.join(WEB_DIR_S4, 'static/js/studio.js'), 'utf8');
    assert.match(src, /ui\.tool === 'split'/);
    assert.match(src, /function cutAt\(/);
    assert.match(src, /map = 'split'/);
    assert.match(src, /map = 'merge'/);
    assert.match(src, /targetTrack: d\.targetTrack/);
    const html = fs.readFileSync(path.join(WEB_DIR_S4, 'templates/partials/studio.html'), 'utf8');
    assert.match(html, /id="st-cutline"/);
    // fase 2: niente pulsanti strumento (forbici, manina, multipla): gesti e menu contestuale
    assert.ok(!/data-st-tool=/.test(html));
    assert.match(html, /data-st-op="split"[^>]*data-for="one"/);          // "Dividi qui" nel menu della clip
    assert.match(html, /data-st-cmd="multi"/);                            // "Seleziona anche altre clip"
});

test('fase 2: gesti e menu contestuale cablati', () => {
    const src = fs.readFileSync(path.join(WEB_DIR_S4, 'static/js/studio.js'), 'utf8');
    ['function onLongPress(', 'function startGesture(', 'function moveGesture(', 'function startInertia(', 'function openCtx(',
        'function closeCtx(', 'function onContextMenu('].forEach((f) => assert.ok(src.includes(f), f));
    assert.match(src, /LONG_MS = 450/);
    assert.match(src, /addEventListener\('contextmenu', onContextMenu\)/);
    const css = fs.readFileSync(path.join(WEB_DIR_S4, 'static/css/studio.css'), 'utf8');
    assert.match(css, /#st-rows \* \{ touch-action: none; \}/);
    assert.match(css, /-webkit-touch-callout: none/);
});

const songs = require('../../home/matteo/matsynth_web/static/js/library_midi.js');

test('library_midi: nome brano, elenco normalizzato (recenti prima), dimensioni e tipo di file', () => {
    assert.equal(songs.songName('Ballata_2.mid'), 'Ballata_2');
    assert.equal(songs.songName('X.MIDI'), 'X');
    const l = songs.normalizeList([
        { filename: 'a.mid', name: 'Àlba', size: 2048, modified: '2026-11-01 10:00' },
        { filename: 'b.mid', size: 10, modified: '2026-11-20 09:00' },
        { name: 'senza file' }, null]);
    assert.deepEqual(l.map((f) => f.filename), ['b.mid', 'a.mid']);
    assert.equal(l[0].name, 'b');
    assert.equal(songs.sizeText(2048), '2.0 KB');
    assert.equal(songs.sizeText(10), '10 B');
    assert.deepEqual(songs.normalizeList({ data: [] }), []);
    assert.ok(songs.isMidiName('a.MID') && !songs.isMidiName('a.matsynth.json'));
});

test('Studio: Quantizza e Brani MIDI al posto della vista classica', () => {
    const html = fs.readFileSync(path.join(WEB_DIR_S4, 'templates/partials/studio.html'), 'utf8');
    assert.match(fs.readFileSync(path.join(WEB_DIR_S4, 'templates/index.html'), 'utf8'), /data-st-cmd="quantize"/);   // ora nella barra in alto
    assert.match(html, /id="st-quant"/);
    const js = fs.readFileSync(path.join(WEB_DIR_S4, 'static/js/studio.js'), 'utf8');
    assert.match(js, /'\/api\/daw\/quantize'/);
    assert.match(js, /MS\.songs\.save\(\)/);
    const idx = fs.readFileSync(path.join(WEB_DIR_S4, 'templates/index.html'), 'utf8');
    assert.match(idx, /library_midi\.js" defer/);
});

test('Studio (S1/S2/S3/S5/S7): barra unica, barra flottante per tipo di selezione, inspector a scomparsa, niente Mixer', () => {
    const html = fs.readFileSync(path.join(WEB_DIR_S4, 'templates/partials/studio.html'), 'utf8');
    assert.equal((html.match(/class="st-bar /g) || []).length, 0);                 // nessuna barra propria: tutto in alto
    assert.ok(!/id="st-root"[^>]*>\s*<\/div>/.test(html), 'st-root non si chiude subito');
    const index = fs.readFileSync(path.join(WEB_DIR_S4, 'templates/index.html'), 'utf8');
    assert.match(index, /id="st-tempo"[^>]*hidden/);                        // il tempo sta nella barra in alto
    assert.equal((index.match(/id="ms-tbar"/g) || []).length, 1);
    assert.match(index, /class="st-group st-group-end ms-viewtools"/);      // Note, Quantizza, Dettagli, ⋯ di Studio
    assert.ok(!/data-st-cmd="(play|record|stop|rewind|undo|redo|metronome|loop|tempo)"/.test(html), 'trasporto fuori da Studio');
    assert.match(html, /id="st-more"[^>]*hidden/);
    assert.match(html, /id="st-selbar"[^>]*hidden/);
    assert.match(html, /id="st-inspector"[^>]*hidden/);
    assert.match(html, /id="st-empty"/);
    assert.ok(!/data-st-tab="mixer"|id="st-mixer"/.test(html));
    ['split', 'merge', 'duplicate', 'copy', 'cut', 'paste', 'transpose', 'create', 'loop_from_sel', 'clear_range', 'delete', 'move', 'resize',
        'rename', 'duplicate_track', 'clear_track', 'clear_all'].forEach((op) => assert.match(html, new RegExp('data-st-op="' + op + '"'), op));
    const js = fs.readFileSync(path.join(WEB_DIR_S4, 'static/js/studio.js'), 'utf8');
    assert.match(js, /function selKind\(/);
    assert.match(js, /function setInspector\(/);
    assert.match(js, /data-st-sound-track/);
    assert.ok(!/function buildMixer|function renderMixer/.test(js));
});

// Servizio brani con rete, stato e dialoghi finti: `replies` = risposte alle sole richieste che cambiano qualcosa.
function songHarness(project, replies, answers) {
    const calls = [], dialogs = [], notes = [], downloads = [];
    let current = project;
    const ok = (body) => ({ ok: true, body: body || {}, warnings: [] });
    const svc = songs.createSongService({
        api: { request(method, url, body) {
            if (method === 'GET' && url === '/api/projects') return Promise.resolve(ok({ projects: [], folders: [], current }));
            if (method === 'GET') return Promise.resolve(ok([]));
            calls.push([method, url, body]);
            return Promise.resolve(replies.shift() || ok());
        } },
        state: { get: () => current, set: (_k, v) => { current = v; } },
        ui: {
            choice(o) { dialogs.push(o.title); return Promise.resolve(answers.shift()); },
            prompt(o) { dialogs.push(o.title); return Promise.resolve(answers.shift()); },
            notify(m, kind) { notes.push([m, kind]); }
        },
        loadSoundfont(file) { calls.push(['SF', file]); return Promise.resolve({ ok: true }); },
        stopTransport() { calls.push(['STOP']); return Promise.resolve(); },
        download(url, filename) { downloads.push([url, filename]); }
    });
    return { svc, calls, dialogs, notes, downloads };
}
const fail = (code, details) => ({ ok: false, error: { code, message: code, details: details || {} }, warnings: [] });

test('brani: Salva scrive il progetto completo, senza nome chiede Salva come', async () => {
    let h = songHarness({ id: 'p-1', name: 'Alba' }, [], []);
    assert.equal((await h.svc.save()).ok, true);
    assert.deepEqual(h.calls[0], ['POST', '/api/projects/save', {}]);
    h = songHarness({ id: null, name: 'Senza titolo' }, [], ['Nuova']);
    assert.equal((await h.svc.save()).ok, true);
    assert.deepEqual(h.calls[0], ['POST', '/api/projects/save_as', { name: 'Nuova' }]);
});

test('brani: esportazione WAV, nessun download: popup con la cartella, solo per la pagina che l\'ha chiesta', async () => {
    const h = songHarness({ id: 'p-1', name: 'Alba' }, [{ ok: true, body: { export: { state: 'recording', kind: 'export', job: 3, filename: 'Alba.wav' } }, warnings: [] }], ['Alba', 'none']);
    assert.equal((await h.svc.exportAudio()).ok, true);
    assert.deepEqual(h.calls[0], ['POST', '/api/audio_export', { name: 'Alba' }]);
    assert.equal(h.svc.audioJob().state, 'recording');
    h.svc.audioStatus({ state: 'done', kind: 'export', job: 2, filename: 'altro.wav', warnings: [] });      // di un'altra pagina
    assert.equal(h.dialogs.length, 2);                                                                     // nome, click nel file
    h.svc.audioStatus({ state: 'done', kind: 'export', job: 3, filename: 'Alba.wav', warnings: [{ code: 'AUDIO_CLIPPED' }] });
    h.svc.audioStatus({ state: 'done', kind: 'export', job: 3, filename: 'Alba.wav', warnings: [] });       // ripetuto: un solo popup
    assert.deepEqual(h.downloads, []);
    assert.equal(h.dialogs.length, 3);
    assert.equal(h.notes.length, 1);                                                                       // solo l'avvio
    assert.equal(songs.timeText(75.4), '1:15');
    assert.equal(songs.sizeText(3 * 1048576), '3.0 MB');
});

test('brani: MP3 da un WAV, nessun download a conversione finita', async () => {
    const h = songHarness({ id: null }, [{ ok: true, body: { export: { state: 'converting', kind: 'convert', job: 4, filename: 'Alba.mp3' } }, warnings: [] }], []);
    assert.equal((await h.svc.convertAudio({ filename: 'Alba.wav' })).ok, true);
    assert.deepEqual(h.calls[0].slice(0, 2), ['POST', '/api/audio_files/Alba.wav/mp3']);
    assert.deepEqual(h.downloads, []);
    h.svc.audioStatus({ state: 'done', kind: 'convert', job: 4, filename: 'Alba.mp3', warnings: [] });
    assert.deepEqual(h.downloads, []);                                                                     // niente download: popup
    assert.equal(h.dialogs.length, 1);
});

test('brani: esportazione audio rifiutata = si dice perche', async () => {
    const h = songHarness({ id: null }, [fail('AUDIO_UNAVAILABLE')], ['x', 'none', 'close']);
    assert.equal((await h.svc.exportAudio()).ok, false);
    assert.equal(h.dialogs.length, 3);
});

test('brani: il click nel file si sceglie a ogni esportazione; chiudere la scelta annulla', async () => {
    let h = songHarness({ id: null }, [{ ok: true, body: { export: { state: 'recording', kind: 'export', job: 1 } }, warnings: [] }], ['x', 'left']);
    assert.equal((await h.svc.exportAudio()).ok, true);
    assert.deepEqual(h.calls[0], ['POST', '/api/audio_export', { name: 'x', click: 'left' }]);
    h = songHarness({ id: null }, [], ['x', 'cancel']);
    assert.equal((await h.svc.exportAudio()).cancelled, true);
    assert.deepEqual(h.calls, []);
});

test('brani: file cambiato altrove o nome gia usato = si chiede prima di sovrascrivere', async () => {
    let h = songHarness({ id: 'p-1', name: 'Alba' }, [fail('FILE_CHANGED')], ['ow']);
    assert.equal((await h.svc.save()).ok, true);
    assert.deepEqual(h.calls[1], ['POST', '/api/projects/save', { overwrite: true }]);
    h = songHarness({ id: null }, [fail('NAME_EXISTS', { existing_id: 'p-9' })], ['Alba', 'ow']);
    assert.equal((await h.svc.saveAs('')).ok, true);
    assert.deepEqual(h.calls[1], ['POST', '/api/projects/save_as', { name: 'Alba', overwrite_id: 'p-9' }]);
    h = songHarness({ id: null }, [fail('NAME_EXISTS', { existing_id: 'p-9' })], ['Alba', 'no']);
    assert.equal((await h.svc.saveAs('')).ok, false);
    assert.equal(h.calls.length, 1);
});

test('brani: Apri passa da modifiche non salvate, SoundFont diverso e strumenti scollegati', async () => {
    const h = songHarness({ id: null, dirty: true }, [
        fail('UNSAVED_CHANGES'), fail('SOUNDFONT_CHANGE_REQUIRED', { required: 'a.sf2' }),
        fail('PORTS_UNAVAILABLE', { parts: [{ part_id: 2, alias: 'fantom' }] })], ['discard', 'load', 'ok']);
    assert.equal((await h.svc.open('p-2', 'Alba')).ok, true);
    const opens = h.calls.filter((c) => c[1] === '/api/projects/open').map((c) => c[2]);
    assert.deepEqual(opens[0], { id: 'p-2', discard_changes: false, allow_partial: false, soundfont: 'require_match' });
    assert.equal(opens[1].discard_changes, true);
    assert.deepEqual(opens[3], { id: 'p-2', discard_changes: true, allow_partial: true, soundfont: 'require_match' });
    assert.ok(h.calls.some((c) => c[0] === 'SF' && c[1] === 'a.sf2'));
    assert.equal(h.svc.isBusy(), false);
});

test('brani: annullare non apre nulla; "salva e apri" salva prima di riprovare', async () => {
    let h = songHarness({ id: 'p-1', name: 'Alba', dirty: true }, [fail('UNSAVED_CHANGES')], ['no']);
    assert.equal((await h.svc.open('p-2', 'B')).ok, false);
    assert.equal(h.calls.length, 1);
    h = songHarness({ id: 'p-1', name: 'Alba', dirty: true }, [fail('UNSAVED_CHANGES')], ['save']);
    assert.equal((await h.svc.open('p-2', 'B')).ok, true);
    assert.deepEqual(h.calls.map((c) => c[1]), ['/api/projects/open', '/api/projects/save', '/api/projects/open']);
});

test('esplora risorse: cartelle, percorso, conteggio, ricerca e nomi validi', () => {
    const ex = require('../../home/matteo/matsynth_web/static/js/explorer.js');
    const folders = ['Live', 'Live/Estate', 'Bozze'];
    const items = [{ name: 'Alba', folder: 'Live/Estate' }, { name: 'Sera', folder: '' }, { name: 'Notte', folder: 'Live', meta: 'jazz' }];
    assert.deepEqual(ex.childFolders(folders, ''), ['Bozze', 'Live']);
    assert.deepEqual(ex.childFolders(folders, 'Live'), ['Live/Estate']);
    assert.deepEqual(ex.crumbs('Live/Estate'), ['', 'Live', 'Live/Estate']);
    assert.equal(ex.parentOf('Live/Estate'), 'Live');
    assert.equal(ex.baseName('Live/Estate'), 'Estate');
    assert.equal(ex.joinPath('', 'A'), 'A');
    assert.equal(ex.countIn(items, 'Live'), 2);
    assert.deepEqual(ex.itemsIn(items, '').map((i) => i.name), ['Sera']);
    assert.deepEqual(ex.searchItems(items, 'JAZZ').map((i) => i.name), ['Notte']);
    assert.deepEqual(ex.treeOf(folders).map((n) => [n.path, n.depth]), [['', 0], ['Bozze', 1], ['Live', 1], ['Live/Estate', 2]]);
    assert.equal(ex.validName('  Set A '), 'Set A');
    ['', '..', 'a/b', 'a\\b', 'x'.repeat(41)].forEach((n) => assert.equal(ex.validName(n), null, n));
});

test('D38 preconteggio: preferenza condivisa, inviata con record_start, annullabile dal Rec', () => {
    const st = fs.readFileSync(path.join(WEB_DIR_S4, 'static/js/studio.js'), 'utf8');
    const lv = fs.readFileSync(path.join(WEB_DIR_S4, 'static/js/live.js'), 'utf8');
    const html = fs.readFileSync(path.join(WEB_DIR_S4, 'templates/partials/studio.html'), 'utf8');
    assert.match(html, /id="st-countin"/);
    // un solo Rec (barra in alto, studio.js) anche per Suona: live.js non avvia piu' registrazioni
    assert.match(st, /getPref\('rec\.countIn', 0\)/);
    assert.match(st, /count_in_beats/);
    assert.match(st, /is_counting_in/);
    assert.ok(!/record_start/.test(lv));
});

test('trackGeometry: la lane delle automazioni spinge giu\' le righe sotto e conta nell\'altezza totale', () => {
    const base = m.trackGeometry(null, null);
    const withLane = m.trackGeometry(null, null, { 1: 136 });
    assert.equal(withLane.tops[1], base.tops[1]);
    assert.equal(withLane.tops[2], base.tops[2] + 136);
    assert.equal(withLane.heights[1], base.heights[1]);
    assert.equal(withLane.totalHeight, base.totalHeight + 136);
    const hidden = Array(16).fill(false); hidden[1] = true;
    assert.equal(m.trackGeometry(null, hidden, { 1: 136 }).totalHeight, m.trackGeometry(null, hidden).totalHeight);   // riga nascosta: niente lane
});

test('lane delle automazioni: script caricato dopo editor_model.js e testi in entrambe le lingue', () => {
    const fs = require('node:fs');
    const path = require('node:path');
    const web = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web');
    const html = fs.readFileSync(path.join(web, 'templates', 'index.html'), 'utf8');
    assert.ok(html.indexOf('auto_lane.js') > html.indexOf('editor_model.js'));
    const js = fs.readFileSync(path.join(web, 'static', 'js', 'auto_lane.js'), 'utf8');
    const keys = new Set([...js.matchAll(/tn?\('((?:studio|editor)\.[a-z0-9_]+)'/g)].map((x) => x[1]));
    for (const lang of ['it', 'en']) {
        const dict = JSON.parse(fs.readFileSync(path.join(web, 'static', 'lang', lang + '.json'), 'utf8'));
        for (const k of keys) assert.ok(dict[k] !== undefined || dict[k + '.one'] !== undefined, lang + ' manca ' + k);
    }
});

test('menu batterista: nome, carattere e stili; prima chi ha lo stile scelto', () => {
    const drums = require('../../home/matteo/matsynth_web/static/js/studio_drums.js');
    const it = JSON.parse(fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/static/lang/it.json'), 'utf8'));
    const t = (k, p) => String(it[k] || k).replace(/\{(\w+)\}/g, (m, n) => (p && n in p ? p[n] : m));
    const funk = drums.characterOptions('funk', t);
    assert.deepEqual(funk.map(o => o[0]).sort(), ['anna', 'luca', 'marco', 'nico', 'sara']);
    assert.equal(funk[0][0], 'anna');
    assert.match(funk[0][1], /^Anna, Jazzista \(Funk, /);
    const rock = drums.characterOptions('rock', t);
    assert.equal(rock[0][0], 'marco');
    assert.equal(rock[0][1], 'Marco, Essenziale (Rock, Punk, Pop)');
    // Niente parentesi annidate dai nomi lunghi degli stili.
    drums.characterOptions('jazz', t).forEach(o => assert.ok((o[1].match(/\(/g) || []).length === 1, o[1]));
    // Ogni stile ha un batterista di base fra quelli del menu.
    const names = drums.CHARACTERS.map(c => c[0]);
    drums.STYLES.forEach(st => assert.ok(names.includes(st[2]), st[0]));
    // Le schede "chi suona": stessi dati del menu, stella sul batterista di base dello stile.
    const sara = drums.characterInfo(drums.CHARACTERS.find(c => c[0] === 'sara'), t);
    assert.deepEqual(sara, { id: 'sara', name: 'Sara', character: 'Virtuoso', styles: ['Hard rock', 'Metal', "Drum'n'bass"] });
    assert.deepEqual(names, ['marco', 'nico', 'luca', 'sara', 'anna']);
    assert.equal(drums.baseDrummer('funk'), 'anna');
    assert.equal(drums.baseDrummer('nessuno'), null);
});

test('pad del batterista: 6 gradini di complessita x 5 di forza, ogni punto la sua casella (alto = forte)', () => {
    const drums = require('../../home/matteo/matsynth_web/static/js/studio_drums.js');
    assert.equal(drums.RUNGS, 6);
    assert.equal(drums.LOUD_STEPS, 5);
    assert.deepEqual(drums.padValue(0, 0, 600, 500), { complexity: 0, loudness: 1 });
    assert.deepEqual(drums.padValue(600, 500, 600, 500), { complexity: 1, loudness: 0 });
    assert.deepEqual(drums.padValue(250, 250, 600, 500), { complexity: 0.4, loudness: 0.5 });
    assert.deepEqual(drums.padValue(199, 101, 600, 500), { complexity: 0.2, loudness: 0.75 });   // bordo delle caselle
    assert.deepEqual(drums.padValue(201, 99, 600, 500), { complexity: 0.4, loudness: 1 });
    assert.deepEqual(drums.padValue(-30, 900, 600, 500), { complexity: 0, loudness: 0 });       // dito fuori dal pad
    assert.deepEqual(drums.padValue(1, 1, 0, 0), { complexity: 0.4, loudness: 0.5 });
    // Tutti i 30 punti sono diversi e i valori salvati in continuo vanno al punto piu' vicino.
    const seen = new Set();
    for (let x = 0; x < 6; x++) for (let y = 0; y < 5; y++) seen.add(JSON.stringify(drums.padValue(x * 100 + 50, y * 100 + 50, 600, 500)));
    assert.equal(seen.size, 30);
    assert.equal(drums.snapComplexity(0.33), 0.4);
    assert.equal(drums.snapComplexity(0.29), 0.2);
    assert.equal(drums.snapLoudness(0.9), 1);
    assert.equal(drums.snapLoudness(0.6), 0.5);
    // Le scritte del punto: gradino dello stile (tradotto) e cosa entra/esce a quella forza.
    const info = { rungs: { rock: ['essenziale', '+ cassa', 'variazione', '+ ghost', 'sedicesimi', 'pieno'] }, rungs3: {},
        soft: { rock: 'x' }, loud: { marco: [{ time: 'h', crash: null, xstick: true }, {}, {}, {}, { time: 'r', crash: 2, xstick: false }] } };
    const t = (k, p) => k + (p ? JSON.stringify(p) : ''), has = () => true;
    const pp = drums.padLabels(info, 'rock', 'marco', 4, { complexity: 0, loudness: 0 }, t, has);
    assert.equal(pp.complexity, 'drummer.lab.essenziale');
    assert.equal(pp.loudness, 'pp · drummer.backbeat_x · drummer.pezzo_h');
    const ff = drums.padLabels(info, 'rock', 'marco', 4, { complexity: 1, loudness: 1 }, t, has);
    assert.equal(ff.complexity, 'drummer.lab.pieno');
    assert.equal(ff.loudness, 'ff · drummer.pezzo_r · drummer.crash_ogni{"n":2}');
    // Senza le informazioni dal Pi: gradino n di 6.
    assert.equal(drums.padLabels(null, 'rock', 'marco', 4, { complexity: 0.6, loudness: 0.5 }, t, has).complexity, 'drummer.gradino{"n":4,"tot":6}');
    assert.equal(drums.swingAvailable('rock'), true);
    assert.equal(drums.swingAvailable('jazz'), false);
    // Ogni slider ha la sua impostazione e non c'e' due volte.
    const keys = drums.SLIDERS.concat(drums.TRACK_SLIDERS, drums.VOLUME_SLIDERS).map(s => s[0]);
    assert.deepEqual(keys, ['fill', 'ghosts', 'rolls', 'swing', 'humanizer', 'dynamics',
        'vol_kick', 'vol_snare', 'vol_hihat', 'vol_ride', 'vol_toms', 'cymbals', 'vol_perc']);
});

test('clip del batterista bloccata: restano solo Sblocca (anche in Play) e Converti', () => {
    const drums = require('../../home/matteo/matsynth_web/static/js/studio_drums.js');
    const free = { style: 'rock', locked: false }, locked = { style: 'rock', locked: true };
    assert.deepEqual(drums.controlState(free, false, false), { locked: false, settings: true, lock: true, pickup: true });
    assert.deepEqual(drums.controlState(free, false, true), { locked: false, settings: true, lock: true, pickup: false });
    assert.deepEqual(drums.controlState(locked, false, false), { locked: true, settings: false, lock: true, pickup: false });
    assert.deepEqual(drums.controlState(locked, false, true), { locked: true, settings: false, lock: true, pickup: false });
    assert.deepEqual(drums.controlState(locked, true, false), { locked: true, settings: false, lock: false, pickup: false });
    assert.deepEqual(drums.controlState({ style: 'rock' }, false, false).locked, false);       // clip salvata prima del blocco
    // Le scritte del blocco esistono in tutte e due le lingue.
    const js = fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/static/js/studio_drums.js'), 'utf8')
        + fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/static/js/studio.js'), 'utf8');
    const used = new Set([...js.matchAll(/'(drummer\.[a-z_]*bloc[a-z_]*)'/g)].map(x => x[1]));
    assert.ok(used.size >= 6, [...used].join());
    for (const lang of ['it', 'en']) {
        const dict = JSON.parse(fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/static/lang/' + lang + '.json'), 'utf8'));
        for (const k of used) assert.ok(dict[k], lang + ' manca ' + k);
    }
});

test('loopEdgeAt: prende il margine vicino, niente lontano o senza loop', () => {
    assert.equal(m.loopEdgeAt(130, 4, 8, 32, 8), 'start');
    assert.equal(m.loopEdgeAt(250, 4, 8, 32, 8), 'end');
    assert.equal(m.loopEdgeAt(190, 4, 8, 32, 8), null);
    assert.equal(m.loopEdgeAt(0, 0, 0, 32, 18), null);
    assert.equal(m.loopEdgeAt(44, 4, 5, 10, 18), 'start');      // loop stretto: vince il piu' vicino
    assert.equal(m.loopEdgeAt(47, 4, 5, 10, 18), 'end');
});

test('dragLoopEdge: muove un solo margine, sullo snap, senza scavalcare l\'altro', () => {
    assert.deepEqual(m.dragLoopEdge('end', 2.1, 4, 8, 1), { start: 4, end: 10 });
    assert.deepEqual(m.dragLoopEdge('start', -1.2, 4, 8, 1), { start: 3, end: 8 });
    assert.deepEqual(m.dragLoopEdge('start', 20, 4, 8, 1), { start: 7, end: 8 });
    assert.deepEqual(m.dragLoopEdge('end', -20, 4, 8, 1), { start: 4, end: 5 });
    assert.deepEqual(m.dragLoopEdge('start', -20, 4, 8, 1), { start: 0, end: 8 });
    assert.deepEqual(m.dragLoopEdge('end', 0.4, 1.3, 7.7, 4), { start: 1.3, end: 8 });   // l'altro resta fuori griglia
    assert.deepEqual(m.dragLoopEdge('end', -20, 4, 8, 0), { start: 4, end: 4.25 });
});

test('visibleLaneWidth: il cassetto dei dettagli toglie la parte coperta, foglio in basso e affiancato no', () => {
    const scroll = { left: 0, top: 50, right: 1280, bottom: 750, width: 1280 };
    // senza dettagli: larghezza meno intestazioni
    assert.equal(m.visibleLaneWidth(1270, 236, scroll, null), 1034);
    // cassetto a destra largo 360 sopra la timeline
    assert.equal(m.visibleLaneWidth(1270, 236, scroll, { left: 920, top: 50, width: 360, bottom: 750 }), 1270 - 236 - 350);
    // foglio in basso: parte da sinistra, non copre in larghezza
    assert.equal(m.visibleLaneWidth(1270, 236, scroll, { left: 0, top: 400, width: 1280, bottom: 750 }), 1034);
    // affiancato (schermi larghi): comincia dopo la timeline
    assert.equal(m.visibleLaneWidth(1270, 236, scroll, { left: 1290, top: 50, width: 360, bottom: 750 }), 1034);
    // mai sotto il minimo
    assert.equal(m.visibleLaneWidth(400, 236, scroll, { left: 300, top: 50, width: 360, bottom: 750 }), 120);
});

test('clampPanel: limiti delle intestazioni, dei dettagli a destra (60% dello spazio) e in basso (%)', () => {
    const L = m.PANEL_LIMITS;
    assert.equal(m.clampPanel('head', 50), L.head.min);
    assert.equal(m.clampPanel('head', 999), L.head.max);
    assert.equal(m.clampPanel('head', 250.4), 250);
    assert.equal(m.clampPanel('inspW', 800, 1000), 600);
    assert.equal(m.clampPanel('inspW', 100, 1000), L.inspW.min);
    assert.equal(m.clampPanel('inspW', 300, 300), L.inspW.min);      // schermo stretto: il minimo vince
    assert.equal(m.clampPanel('inspH', 95), L.inspH.max);
    assert.equal(m.clampPanel('inspH', 10), L.inspH.min);
    assert.equal(m.clampPanel('inspH', NaN), null);
    assert.equal(m.clampPanel('nope', 3), null);
});

test('pannelli ridimensionabili: maniglie nel righello e nei dettagli, misura salvata solo al rilascio, la vista segue solo la parte visibile', () => {
    const html = fs.readFileSync(path.join(WEB_DIR_S4, 'templates/partials/studio.html'), 'utf8');
    assert.match(html, /id="st-head-grip"/);
    assert.match(html, /id="st-insp-grip"/);
    const js = fs.readFileSync(path.join(WEB_DIR_S4, 'static/js/studio.js'), 'utf8');
    const follow = /function renderPlayhead\(\)[\s\S]*?\n    \}/.exec(js)[0];
    assert.match(follow, /laneW\(\)/);
    assert.ok(!/clientWidth - HEAD_W/.test(follow), 'il follow non deve ignorare i dettagli');
    const resizer = /function makeResizer\([\s\S]*?\n    \}/.exec(js)[0];
    assert.ok(!/setPref/.test(/'pointermove'[\s\S]*?\}\);/.exec(resizer)[0]), 'niente salvataggio durante il trascinamento');
    assert.match(resizer, /pointerup/);
    assert.match(resizer, /pointercancel/);
    assert.match(resizer, /dblclick/);
    assert.match(js, /'studio\.headW\.' \+ (band|headBand\(\))/);
    const css = fs.readFileSync(path.join(WEB_DIR_S4, 'static/css/studio.css'), 'utf8');
    assert.match(css, /width: min\(var\(--st-insp-w, 360px\), 92vw\)/);
    assert.match(css, /margin-right: min\(var\(--st-insp-w, 360px\), 92vw\)/);
    assert.match(css, /max-height: var\(--st-insp-h, 60%\)/);
    for (const lang of ['it', 'en']) {
        const j = JSON.parse(fs.readFileSync(path.join(WEB_DIR_S4, 'static/lang/' + lang + '.json'), 'utf8'));
        ['studio.ridimensiona_tracce', 'studio.ridimensiona_dettagli', 'studio.ridimensiona_aiuto'].forEach((k) => assert.ok(j[k], lang + ' ' + k));
    }
});

test('zoom verticale: scala le altezze, con limiti e mai sotto la misura compatta', () => {
    assert.equal(m.clampZoomY(9), 2.5);
    assert.equal(m.clampZoomY(0.1), 0.6);
    assert.equal(m.clampZoomY('boh'), 1);
    assert.equal(m.trackGeometry(null, null, null, 2).heights[0], 128);
    assert.equal(m.trackGeometry(['compact'], null, null, 0.6).heights[0], 40);
});

// ── Selezione multipla su piu' tracce (studio_batch.py) ──

function dawMulti(extra) {
    return daw(Object.assign({
        clips: {
            0: [{ id: 1, start_beat: 0, end_beat: 4 }, { id: 2, start_beat: 8, end_beat: 12 }],
            1: [{ id: 3, start_beat: 2, end_beat: 6, drums: { kit: 'x' } }],
            16: [{ id: 5, start_beat: 4, end_beat: 16 }], 18: [{ id: 6, start_beat: 0, end_beat: 2 }]
        },
        audio: { tracks: [{ id: 0, clips: [] }, { id: 2, clips: [] }] }
    }, extra || {}));
}
const multiSel = (...pairs) => m.clipSelOf(pairs.map(([track, id]) => ({ track, id })), pairs[pairs.length - 1][0]);

test('toggleClipSelection su piu\' tracce: aggiunge, toglie, la traccia attiva segue', () => {
    let s = m.toggleClipSelection(clipSel([1]), 16, 5, true);
    assert.equal(s.track, 16);
    assert.deepEqual(m.selItems(s), [{ track: 0, id: 1 }, { track: 16, id: 5 }]);
    assert.ok(m.isClipSelected(s, 0, 1) && m.isClipSelected(s, 16, 5) && !m.isClipSelected(s, 0, 2));
    s = m.toggleClipSelection(s, 16, 5, true);
    assert.deepEqual(s, clipSel([1], 0), 'torna su una traccia: forma di sempre');
});

test('toggleTrackSelection: aggiunge, toglie, nessuna', () => {
    let s = m.toggleTrackSelection({ kind: 'track', track: 2 }, 5, true);
    assert.deepEqual(s, { kind: 'track', track: 5, tracks: [2, 5] });
    assert.deepEqual(m.toggleTrackSelection(s, 17, true).tracks, [2, 5, 17]);
    assert.deepEqual(m.toggleTrackSelection(s, 5, true), { kind: 'track', track: 2 });
    assert.deepEqual(m.toggleTrackSelection({ kind: 'track', track: 2 }, 2, true), { kind: 'none' });
    assert.deepEqual(m.toggleTrackSelection(s, 7, false), { kind: 'track', track: 7 });
    assert.match(m.describeSelection(dawMulti(), s, 4), /2/);
});

test('commandStates con clip su piu\' tracce e con piu\' tracce', () => {
    const d = dawMulti();
    let st = m.commandStates({ daw: d, sel: multiSel([0, 1], [16, 5]) });
    for (const k of ['delete', 'duplicate', 'copy', 'cut', 'transpose']) assert.equal(st[k].enabled, true, k);
    assert.match(st.merge.reason, /traccia/);
    assert.equal(st.fx.enabled, false);
    st = m.commandStates({ daw: d, sel: multiSel([16, 5], [18, 6]) });
    assert.equal(st.transpose.enabled, false, 'solo audio: niente da trasporre');
    st = m.commandStates({ daw: d, sel: { kind: 'track', track: 0, tracks: [0, 1] } });
    assert.equal(st.clear_tracks.enabled, true);
    assert.equal(st.paste.enabled, false);
    assert.equal(st.duplicate_track.enabled, false);
    st = m.commandStates({ daw: d, sel: { kind: 'track', track: 0 } });
    assert.equal(st.clear_tracks.enabled, false);
});

test('pasteTrackMap: il tipo di riga di arrivo comanda, l\'audio salta i buchi negli id', () => {
    const d = dawMulti();
    assert.deepEqual(m.pasteTrackMap(d, { tracks: [0, 1] }, 4).map, { 0: 4, 1: 5 });
    assert.deepEqual(m.pasteTrackMap(d, { tracks: [0, 16] }, 3).map, { 0: 3, 16: 16 });
    assert.deepEqual(m.pasteTrackMap(d, { tracks: [16] }, 18).map, { 16: 18 });
    assert.ok(m.pasteTrackMap(d, { tracks: [16, 18] }, 18).error, 'la seconda traccia audio non c\'e\'');
    assert.ok(m.pasteTrackMap(d, { tracks: [0, 1] }, 15).error, 'oltre la traccia 16');
    assert.ok(m.pasteTrackMap(d, { tracks: [0] }, 16).error, 'niente audio negli appunti');
});

test('buildRequest di gruppo: trasponi, sposta, incolla, loop, svuota', () => {
    const d = dawMulti({ clipboard: { kind: 'clips', tracks: [0, 1], count: 2 } });
    const s = multiSel([0, 1], [1, 3]);
    let r = m.buildRequest('transpose', d, s, { semitones: 40 });
    assert.equal(r.body.semitones, m.TRANSPOSE_MAX);
    assert.deepEqual(r.body.items, [{ track: 0, id: 1 }, { track: 1, id: 3 }]);
    r = m.buildRequest('move_group', d, s, { deltaBeats: 2, deltaTracks: 1 });
    assert.deepEqual([r.body.op, r.body.delta_beats, r.body.delta_tracks], ['move', 2, 1]);
    r = m.buildRequest('paste', d, { kind: 'track', track: 4 }, { cursorBeat: 8 });
    assert.deepEqual(r, { method: 'POST', url: '/api/daw/clips/paste', body: { track_map: { 0: 4, 1: 5 }, beat: 8, expected_revision: 7 } });
    r = m.buildRequest('loop_from_sel', d, s);
    assert.deepEqual(r.body, { start_beat: 0, end_beat: 6 });
    r = m.buildRequest('clear_tracks', d, { kind: 'track', track: 0, tracks: [0, 16] });
    assert.deepEqual(r.body, { tracks: [0, 16], expected_revision: 7 });
    assert.deepEqual(m.selectionAfter('duplicate', s, { new_items: [{ track: 0, id: 9 }, { track: 1, id: 10 }] }),
        { kind: 'clip', track: 0, clip_ids: [9], items: [{ track: 0, id: 9 }, { track: 1, id: 10 }] });
});

test('estensione tastiera: etichetta solo sulle tracce MIDI, senza gesti sulla riga', () => {
    const src = fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/static/js/studio.js'), 'utf8');
    const build = src.slice(src.indexOf('function buildKeysChips'), src.indexOf('function buildSwatches'));
    assert.match(build, /if \(!MS\.keysRange\) return;/);
    assert.match(build, /if \(model\.isAudio\(t\)\) continue;/);
    assert.match(src, /closest\('input, select, textarea, \.kr-chip'\)\) return;/);
    assert.match(src, /closest\('\.kr-chip'\)\) return;\s*\/\/ l'etichetta non apre il menu/);
    const css = fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/static/css/studio.css'), 'utf8');
    assert.match(css, /data-size="compact"\] \.st-head-btns\.has-kr > \.kr-chip \{ display: none; \}/);
});
