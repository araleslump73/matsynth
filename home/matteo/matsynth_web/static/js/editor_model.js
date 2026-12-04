/* MatSynth - editor_model.js (fase ui-editor)
 * Logica PURA dell'editor note/eventi: geometria del piano roll, snap, hit-test, selezione a rettangolo,
 * trasformazioni (sposta, ridimensiona, velocity, trasponi, quantizza) e costruzione delle richieste.
 * Nessun DOM, nessuna rete: testabile sotto Node (tests/js/editor.test.js). midi_editor.js la usa.
 * Regole (contracts.md 6.2, 6.6, 8.2, D28-D31): una nota e' la coppia FIFO (on_idx, off_idx) della
 * revisione letta; ogni gesto produce UNA richiesta (notes/batch, add_note, copy/cut/paste, events/batch),
 * quindi un livello di undo e revisione +1. */
(function (root, factory) {
    var mod = factory();
    if (typeof module === 'object' && module.exports) module.exports = mod;
    else { root.MatSynth = root.MatSynth || {}; root.MatSynth.editorModel = mod; }
})(typeof window !== 'undefined' ? window : this, function () {
    'use strict';


    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n).t;    // testi: cartella static/lang
    var MAX_BEAT = 100000;          // project_store.MAX_BEAT
    var MIN_LEN = 1 / 64;           // lunghezza minima di una nota (beat)
    var ZOOM_X = [8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256];   // px per beat
    var ZOOM_Y = [8, 10, 12, 16, 20, 24, 32, 44];                   // px per semitono
    var DEFAULT_X = 64, DEFAULT_Y = 16;
    var TRANSPOSE_MAX = 24;
    var NOTE_NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'];

    function num(v, d) { var n = Number(v); return isFinite(n) ? n : d; }
    function r6(v) { return Math.round(v * 1e6) / 1e6; }
    function clamp(v, lo, hi) { return v < lo ? lo : (v > hi ? hi : v); }

    function snapBeat(beat, snap) {
        var b = num(beat, 0), s = num(snap, 0);
        if (!(s > 0)) return r6(b);
        return r6(Math.round(b / s) * s);
    }
    function snapFloor(beat, snap) {
        var b = num(beat, 0), s = num(snap, 0);
        if (!(s > 0)) return r6(b);
        return r6(Math.floor(b / s + 1e-9) * s);
    }
    function snapCeil(beat, snap) {
        var b = num(beat, 0), s = num(snap, 0);
        if (!(s > 0)) return r6(b);
        return r6(Math.ceil(b / s - 1e-9) * s);
    }

    // Spostamento in beat di una selezione trascinata per la nota `idx`: con lo snap acceso la nota afferrata
    // atterra SEMPRE su un punto della griglia, anche quando il limite (beat 0, fine del progetto) la fermerebbe
    // fra due punti. Snap libero (0): il delta grezzo, il limite lo applica clampMove.
    function snapMoveDelta(notes, sel, idx, raw, snap) {
        var s = num(snap, 0), a = notes[idx];
        if (!(s > 0) || !a) return raw;
        var minS = Infinity, maxE = -Infinity;
        sel.forEach(function (i) { var n = notes[i]; if (n) { minS = Math.min(minS, n.start); maxE = Math.max(maxE, n.end); } });
        var d = snapBeat(a.start + raw, s) - a.start;
        if (minS === Infinity) return r6(d);
        if (d < -minS) d = snapCeil(a.start - minS, s) - a.start;
        if (d > MAX_BEAT - maxE) d = snapFloor(a.start + MAX_BEAT - maxE, s) - a.start;
        return r6(d);
    }

    // Fine della nota trascinata dal bordo destro: sulla griglia e almeno un passo dopo l'inizio. Libero: durata minima.
    function snapResizeDelta(note, raw, snap) {
        var s = num(snap, 0);
        if (!(s > 0)) return Math.max(note.end + raw, note.start + MIN_LEN) - note.end;
        var end = Math.max(snapBeat(note.end + raw, s), snapFloor(note.start, s) + s);
        return r6(end - note.end);
    }

    function noteName(n) { return NOTE_NAMES[((n % 12) + 12) % 12] + (Math.floor(n / 12) - 1); }
    function isBlack(n) { var k = ((n % 12) + 12) % 12; return k === 1 || k === 3 || k === 6 || k === 8 || k === 10; }

    function zoomStep(levels, cur, dir) {
        var i = levels.indexOf(cur);
        if (i < 0) { i = 0; while (i < levels.length - 1 && levels[i] < cur) i++; }
        return levels[clamp(i + (dir > 0 ? 1 : -1), 0, levels.length - 1)];
    }

    // Risposta di GET /api/daw/track/<t>/notes -> note ordinate per inizio.
    // notes: [note, vel, start, end, on_idx, off_idx, clip_id]; off_idx = -1 = nota aperta.
    function normalizeNotes(raw) {
        var out = [];
        (raw || []).forEach(function (n) {
            if (!Array.isArray(n) || n.length < 6) return;
            out.push({ note: n[0], vel: n[1], start: n[2], end: n[3], on: n[4], off: n[5], clip: n[6] || 0 });
        });
        out.sort(function (a, b) { return a.start - b.start || a.note - b.note || a.on - b.on; });
        return out;
    }

    function maxLength(notes) {
        var m = 0;
        for (var i = 0; i < notes.length; i++) { var l = notes[i].end - notes[i].start; if (l > m) m = l; }
        return m;
    }

    // Primo indice con start >= beat (note ordinate per start).
    function lowerBound(notes, beat) {
        var lo = 0, hi = notes.length;
        while (lo < hi) { var mid = (lo + hi) >> 1; if (notes[mid].start < beat) lo = mid + 1; else hi = mid; }
        return lo;
    }

    // Indici delle note che intersecano [b0, b1): solo queste si disegnano (migliaia di note restano leggere).
    function visibleIndices(notes, b0, b1, maxLen) {
        var out = [];
        var ml = maxLen === undefined ? maxLength(notes) : maxLen;
        for (var i = lowerBound(notes, b0 - ml); i < notes.length && notes[i].start < b1; i++) {
            if (notes[i].end > b0 || notes[i].start >= b0) out.push(i);
        }
        return out;
    }

    // Vista: ppb (px/beat), rowH (px/semitono), scrollX/scrollY in px; nota 127 in alto.
    function beatToX(view, beat) { return beat * view.ppb - view.scrollX; }
    function xToBeat(view, x) { return Math.max(0, (x + view.scrollX) / view.ppb); }
    function noteToY(view, note) { return (127 - note) * view.rowH - view.scrollY; }
    function yToNote(view, y) { return clamp(127 - Math.floor((y + view.scrollY) / view.rowH), 0, 127); }

    function noteRect(view, n) {
        var x = beatToX(view, n.start);
        return { x: x, y: noteToY(view, n.note), w: Math.max(2, (n.end - n.start) * view.ppb), h: view.rowH };
    }

    // Hit-test in px: la nota sotto il punto (l'ultima disegnata vince); `part` = 'end' nella zona di
    // ridimensionamento a destra (edgePx, piu' larga al tocco, mai oltre meta' nota), altrimenti 'body'.
    // Con righe basse (< minH) la riga toccabile si allarga verticalmente fino a minH px.
    function hitTest(notes, view, x, y, opts) {
        var o = opts || {};
        var edge = o.edgePx || 10, minH = o.minH || 0;
        var beat = xToBeat(view, x);
        var cand = visibleIndices(notes, beat - (edge / view.ppb), beat + (edge / view.ppb), o.maxLen);
        var pad = Math.max(0, (minH - view.rowH) / 2);
        var best = null;
        for (var k = 0; k < cand.length; k++) {
            var n = notes[cand[k]];
            var r = noteRect(view, n);
            if (y < r.y - pad || y >= r.y + r.h + pad) continue;
            if (x < r.x || x > r.x + r.w) continue;
            var dy = Math.abs(y - (r.y + r.h / 2));
            if (best && dy > best.dy) continue;
            var zone = Math.min(edge, r.w / 2);
            best = { index: cand[k], part: (x >= r.x + r.w - zone) ? 'end' : 'body', dy: dy };
        }
        return best ? { index: best.index, part: best.part } : null;
    }

    // Selezione a rettangolo (beat x semitoni): note che lo intersecano.
    function rectSelect(notes, b0, b1, p0, p1) {
        var lo = Math.min(b0, b1), hi = Math.max(b0, b1);
        var plo = Math.min(p0, p1), phi = Math.max(p0, p1);
        var out = [];
        visibleIndices(notes, lo, hi === lo ? hi + 1e-9 : hi).forEach(function (i) {
            var n = notes[i];
            if (n.note >= plo && n.note <= phi && n.end > lo && n.start <= hi) out.push(i);
        });
        return out;
    }

    function toggleIndex(list, i) {
        var out = list.slice(), k = out.indexOf(i);
        if (k >= 0) out.splice(k, 1); else out.push(i);
        return out;
    }
    function union(a, b) {
        var seen = {}, out = [];
        a.concat(b).forEach(function (i) { if (!seen[i]) { seen[i] = true; out.push(i); } });
        return out;
    }

    // Chiave di contenuto per riselezionare dopo una modifica propria (gli indici cambiano a ogni revisione).
    // Millesimi di beat: il server arrotonda a 4 decimali, cosi' l'arrotondamento non conta.
    function r3(v) { return Math.round(v * 1e3) / 1e3; }
    function noteKey(n) { return n.note + ':' + r3(n.start) + ':' + r3(n.end); }
    function reselect(notes, keys) {
        var want = {};
        keys.forEach(function (k) { want[k] = (want[k] || 0) + 1; });
        var out = [];
        notes.forEach(function (n, i) { var k = noteKey(n); if (want[k]) { want[k]--; out.push(i); } });
        return out;
    }

    function pairOf(n) { return { on_idx: n.on, off_idx: n.off }; }

    // Voce di notes/batch per una nota con i nuovi valori; null se nulla cambia.
    function editEntry(n, next) {
        var e = pairOf(n), changed = false;
        if (next.start !== undefined && r6(next.start) !== r6(n.start)) { e.on_beat = r6(next.start); changed = true; }
        if (n.off >= 0 && next.end !== undefined && r6(next.end) !== r6(n.end)) { e.off_beat = r6(next.end); changed = true; }
        if (next.note !== undefined && next.note !== n.note) { e.note = next.note; changed = true; }
        if (next.vel !== undefined && next.vel !== n.vel) { e.velocity = next.vel; changed = true; }
        return changed ? e : null;
    }

    function collect(notes, sel, fn) {
        var edits = [], keys = [];
        for (var k = 0; k < sel.length; k++) {
            var n = notes[sel[k]];
            if (!n) continue;
            var next = fn(n);
            if (next && next.error) return { error: next.error };
            var e = next ? editEntry(n, next) : null;
            if (e) edits.push(e);
            var nn = next || {};
            keys.push(noteKey({ note: nn.note !== undefined ? nn.note : n.note,
                start: nn.start !== undefined ? nn.start : n.start,
                end: nn.end !== undefined && n.off >= 0 ? nn.end : n.end }));
        }
        return { edits: edits, keys: keys };
    }

    // Trascinamento del gruppo: lo spostamento si limita perche' nessuna nota esca da 0..127 o da 0..MAX_BEAT.
    function clampMove(notes, sel, dBeat, dPitch) {
        var minS = Infinity, maxE = -Infinity, minN = 127, maxN = 0;
        sel.forEach(function (i) {
            var n = notes[i]; if (!n) return;
            minS = Math.min(minS, n.start); maxE = Math.max(maxE, n.end);
            minN = Math.min(minN, n.note); maxN = Math.max(maxN, n.note);
        });
        if (minS === Infinity) return { dBeat: 0, dPitch: 0 };
        return { dBeat: r6(clamp(dBeat, -minS, MAX_BEAT - maxE)), dPitch: clamp(dPitch, -minN, 127 - maxN) };
    }

    function moveEdits(notes, sel, dBeat, dPitch) {
        var c = clampMove(notes, sel, dBeat, dPitch);
        return collect(notes, sel, function (n) {
            return { start: n.start + c.dBeat, end: n.off >= 0 ? n.end + c.dBeat : undefined, note: n.note + c.dPitch };
        });
    }

    function resizeEdits(notes, sel, dBeat, minLen) {
        var ml = minLen > 0 ? minLen : MIN_LEN;
        return collect(notes, sel, function (n) {
            if (n.off < 0) return null;
            return { end: clamp(n.end + dBeat, n.start + ml, MAX_BEAT) };
        });
    }

    // mode 'set': velocity = value; 'add': velocity + value. Sempre 1..127 (0 sarebbe un note-off).
    function velocityEdits(notes, sel, value, mode) {
        return collect(notes, sel, function (n) {
            var v = mode === 'add' ? n.vel + value : value;
            return { vel: clamp(Math.round(v), 1, 127) };
        });
    }

    function transposeEdits(notes, sel, semis) {
        var s = Math.round(num(semis, 0));
        if (s === 0) return { error: tx('editor.semitoni_valore_diverso_da_0') };
        if (Math.abs(s) > TRANSPOSE_MAX) return { error: tx('editor.semitoni_massimo', { max: TRANSPOSE_MAX }) };
        return collect(notes, sel, function (n) {
            var t = n.note + s;
            if (t < 0 || t > 127) return { error: tx('editor.una_nota_uscirebbe_dalla_tastiera') };
            return { note: t };
        });
    }

    // Stesso algoritmo di daw_recorder._quantize_beat_pos (grid in beat, swing 0..1 con 0.5 dritto).
    function quantizeBeat(beat, grid, swing, strength) {
        if (!(grid > 0)) return beat;
        var n = Math.round(beat / grid);
        var target = n * grid;
        if (n % 2 !== 0) target += (swing - 0.5) * grid;
        return Math.max(0, beat + (target - beat) * strength);
    }

    // Quantizza l'inizio, conserva la durata (come quantize_tracks); note aperte escluse.
    function quantizeEdits(notes, sel, grid, strength, swing) {
        var st = strength === undefined ? 1 : strength, sw = swing === undefined ? 0.5 : swing;
        return collect(notes, sel, function (n) {
            if (n.off < 0) return null;
            var q = r6(quantizeBeat(n.start, grid, sw, st));
            return { start: q, end: r6(q + (n.end - n.start)) };
        });
    }

    // Disegno: lunghezza ridotta per non sovrapporsi alla nota successiva della stessa altezza
    // (FIFO la riaccoppierebbe). null se l'inizio cade dentro una nota esistente della stessa altezza.
    function drawLength(notes, pitch, start, len) {
        var out = Math.max(MIN_LEN, len);
        for (var i = 0; i < notes.length; i++) {
            var n = notes[i];
            if (n.note !== pitch) continue;
            if (n.start <= start && n.end > start) return null;
            if (n.start > start && n.start < start + out) out = n.start - start;
        }
        return out >= MIN_LEN ? r6(out) : null;
    }

    function selectionBounds(notes, sel) {
        var s = Infinity, e = -Infinity;
        sel.forEach(function (i) { var n = notes[i]; if (n) { s = Math.min(s, n.start); e = Math.max(e, n.end); } });
        return s === Infinity ? null : { start: s, end: e };
    }

    // ── Richieste (corpo e URL; midi_editor.js le invia serializzate) ──
    function tUrl(track, tail) { return '/api/daw/track/' + track + tail; }
    function editRequest(track, rev, edits) {
        if (!edits || !edits.length) return { error: tx('editor.nessuna_modifica') };
        return { method: 'PUT', url: tUrl(track, '/notes/batch'), body: { expected_revision: rev, edits: edits } };
    }
    function deleteRequest(track, rev, notes, sel) {
        if (!sel.length) return { error: tx('editor.seleziona_almeno_una_nota') };
        return { method: 'DELETE', url: tUrl(track, '/notes/batch'),
            body: { expected_revision: rev, pairs: sel.map(function (i) { return pairOf(notes[i]); }) } };
    }
    function clipboardRequest(kind, track, rev, notes, sel) {
        if (!sel.length) return { error: tx('editor.seleziona_almeno_una_nota') };
        return { method: 'POST', url: kind === 'cut' ? '/api/daw/cut' : '/api/daw/copy',
            body: { channel: track, expected_revision: rev, pairs: sel.map(function (i) { return pairOf(notes[i]); }) } };
    }
    function pasteRequest(track, rev, beat) {
        return { method: 'POST', url: '/api/daw/paste', body: { channel: track, beat: r6(Math.max(0, beat)), expected_revision: rev } };
    }
    function addRequest(track, rev, pitch, vel, start, len) {
        return { method: 'POST', url: tUrl(track, '/add_note'),
            body: { note: pitch, velocity: clamp(vel, 1, 127), start_beat: r6(start), length_beats: r6(len), expected_revision: rev } };
    }

    // ── Eventi (lista) ──
    var EVENT_KINDS = {
        control_change: 'cc', program_change: 'pc', pitchwheel: 'pb', aftertouch: 'at', polytouch: 'at',
        note_on: 'note', note_off: 'note'
    };
    function eventKind(e) { return EVENT_KINDS[e.type] || 'other'; }
    function filterEvents(events, filter, includeNotes) {
        return (events || []).filter(function (e) {
            var k = eventKind(e);
            if (k === 'note' && !includeNotes) return false;
            return !filter || filter === 'all' || k === filter;
        });
    }
    // Campo valore modificabile per tipo: [chiave nel corpo di events/batch, min, max, chiave nell'evento].
    function valueField(e) {
        switch (eventKind(e)) {
            case 'cc': return { key: 'cc_value', lo: 0, hi: 127, prop: 'cc_val' };
            case 'pc': return { key: 'program', lo: 0, hi: 127, prop: 'program' };
            case 'pb': return { key: 'pitch', lo: -8192, hi: 8191, prop: 'pitch' };
            case 'at': return { key: 'value', lo: 0, hi: 127, prop: 'value' };
            default: return null;
        }
    }
    function eventValue(e) { var f = valueField(e); return f ? e[f.prop] : null; }
    function describeEvent(e) {
        switch (eventKind(e)) {
            case 'cc': return 'CC ' + e.cc_num;
            case 'pc': return 'Program';
            case 'pb': return tx('editor.pitch_bend');
            case 'at': return e.type === 'polytouch' ? tx('editor.aftertouch_nota', { note: noteName(e.note_num) }) : 'Aftertouch';
            case 'note': return (e.type === 'note_on' && e.vel > 0 ? tx('editor.nota_on') : tx('editor.nota_off')) + (e.note || '');
            default: return e.type;
        }
    }
    // Una voce di events/batch; `patch` = {beat?, value?, cc_num?}. Validazione locale con messaggio.
    function eventEdit(e, patch) {
        var out = { index: e.idx }, f = valueField(e), any = false;
        if (eventKind(e) === 'note') return { error: tx('editor.le_note_si_modificano_nel') };
        if (patch.beat !== undefined) {
            var b = num(patch.beat, NaN);
            if (!(b >= 0 && b <= MAX_BEAT)) return { error: 'Posizione: 0..' + MAX_BEAT + ' beat' };
            if (r6(b) !== r6(e.beat)) { out.beat = r6(b); any = true; }
        }
        if (patch.value !== undefined) {
            if (!f) return { error: tx('editor.valore_non_modificabile_per_questo') };
            var v = Math.round(num(patch.value, NaN));
            if (!(v >= f.lo && v <= f.hi)) return { error: tx('editor.valore_range', { lo: f.lo, hi: f.hi }) };
            if (v !== e[f.prop]) { out[f.key] = v; any = true; }
        }
        if (patch.cc_num !== undefined) {
            if (eventKind(e) !== 'cc') return { error: tx('editor.numero_cc_solo_per_i') };
            var c = Math.round(num(patch.cc_num, NaN));
            if (!(c >= 0 && c <= 127)) return { error: tx('editor.numero_cc_0_127') };
            if (c !== e.cc_num) { out.cc_num = c; any = true; }
        }
        return any ? out : null;
    }
    // Batch su piu' eventi: sposta di dBeat e/o imposta/somma il valore. Errore al primo evento invalido.
    function eventsBatchEdits(events, opts) {
        var edits = [];
        for (var i = 0; i < events.length; i++) {
            var e = events[i], p = {};
            if (opts.dBeat) p.beat = Math.max(0, e.beat + opts.dBeat);
            if (opts.value !== undefined && opts.value !== null && opts.value !== '') {
                var f = valueField(e);
                if (f) p.value = clamp(opts.mode === 'add' ? e[f.prop] + Number(opts.value) : Number(opts.value), f.lo, f.hi);
            }
            var r = eventEdit(e, p);
            if (r && r.error) return { error: r.error };
            if (r) edits.push(r);
        }
        return { edits: edits };
    }
    function eventsEditRequest(track, rev, edits) {
        if (!edits || !edits.length) return { error: tx('editor.nessuna_modifica') };
        return { method: 'PUT', url: tUrl(track, '/events/batch'), body: { expected_revision: rev, edits: edits } };
    }
    function eventsDeleteRequest(track, rev, indices) {
        if (!indices || !indices.length) return { error: tx('editor.seleziona_almeno_un_evento') };
        return { method: 'DELETE', url: tUrl(track, '/events/batch'), body: { expected_revision: rev, indices: indices.slice() } };
    }

    // ── Lane dei controlli (automazioni, sola lettura): catalogo, curva a gradini, formato dei valori ──
    // Id del controllo (docs/proposte/automazioni-visibili.md 5.1): 'cc:N', 'pb', 'at', 'm73:<id>'.
    var COMMON_CTRLS = [
        ['cc:7', 'editor.auto_volume'], ['cc:11', 'editor.auto_expression'], ['cc:10', 'editor.auto_pan'],
        ['cc:1', 'editor.auto_modulation'], ['cc:64', 'editor.auto_sustain'], ['pb', 'editor.auto_pitch_bend'],
        ['cc:91', 'editor.auto_reverb'], ['cc:93', 'editor.auto_chorus'], ['cc:74', 'editor.auto_cutoff'],
        ['cc:71', 'editor.auto_resonance'], ['cc:73', 'editor.auto_attack'], ['cc:72', 'editor.auto_release']
    ];
    // Stesso ordine di mug73_params.PARAMS (gli id che usa il pannello di Mug-73).
    var MUG73_IDS = [
        'tune', 'poly', 'voices', 'glide', 'modMix', 'lfoRate', 'lfoW', 'lfoSync', 'lfoDiv', 'lfoMix', 'lfoPwm',
        'lfoRes', 'o3mod', 'oscMod', 'o3kbd', 'r1', 'r2', 'r3', 'f2', 'f3', 'w1', 'w2', 'w3', 'm1', 'm2', 'm3', 'mn',
        's1', 's2', 's3', 'sn', 'xl', 'xd', 'drive', 'pink', 'cutoff', 'emph', 'contour', 'kbd1', 'kbd2', 'filtMod',
        'fA', 'fD', 'fS', 'fR', 'aA', 'aD', 'aS', 'aR', 'lfoCut', 'lfoPit', 'lfoAmp', 'vol', 'a440', 'legato', 'uni',
        'detune', 'spread', 'drift', 'fb', 'dOn', 'dType', 'dDrive', 'dTone', 'dLevel', 'cOn', 'cRate', 'cDepth',
        'cMix', 'cMode', 'rOn', 'rSpeed', 'rBal', 'rSpread', 'rInertia', 'eOn', 'eMode', 'eTime', 'eSync', 'eFb',
        'eTone', 'eMix', 'eTape', 'vOn', 'vDecay', 'vPre', 'vDamp', 'vMix', 'vType', 'kOn', 'kThr', 'kRat', 'kSpd',
        'kGain', 'kMix', 'qOn', 'qLo', 'qMid', 'qHi', 'pOn', 'pMode', 'pRate', 'pDepth', 'pFb', 'pMix', 'arpOn',
        'arpHold', 'arpMode', 'arpOct', 'arpBpm', 'arpDiv', 'arpGate', 'arpSwing', 'seqLen', 'seqDiv', 'seqDir',
        'seqGate', 'ol', 'velAcc', 'seqPlay'
    ];
    var CC_NAMES = { 0: 'Bank Select', 1: 'Modulation', 2: 'Breath', 4: 'Foot controller', 5: 'Portamento time', 6: 'Data entry',
        7: 'Volume', 8: 'Balance', 10: 'Pan', 11: 'Expression', 64: 'Sustain', 65: 'Portamento', 66: 'Sostenuto', 67: 'Soft pedal',
        68: 'Legato', 69: 'Hold 2', 71: 'Resonance', 72: 'Release', 73: 'Attack', 74: 'Cutoff', 75: 'Decay', 76: 'Vibrato rate',
        77: 'Vibrato depth', 78: 'Vibrato delay', 91: 'Reverb', 92: 'Tremolo', 93: 'Chorus', 94: 'Detune', 95: 'Phaser',
        98: 'NRPN LSB', 99: 'NRPN MSB', 100: 'RPN LSB', 101: 'RPN MSB', 120: 'All sound off', 121: 'Reset controllers',
        123: 'All notes off' };
    var DEFAULT_RANGE = { pb: [-8192, 8191] };

    function ccNumber(id) { var m = /^cc:(\d{1,3})$/.exec(String(id)); return m ? Number(m[1]) : -1; }
    function commonKey(id) { for (var i = 0; i < COMMON_CTRLS.length; i++) if (COMMON_CTRLS[i][0] === id) return COMMON_CTRLS[i][1]; return null; }
    // Nome mostrato: nome comune (tradotto), nome standard del CC, 'CC n', 'm73:x' -> x.
    // Nomi dei parametri di Mug-73 come nel suo pannello (crates/plugin/src/ui_data.rs: etichetta · sezione).
    var MUG73_LABELS = {
        "tune": "Tune · Controllers",
        "poly": "Mode · Controllers",
        "voices": "Voices · Controllers",
        "glide": "Glide · Controllers",
        "modMix": "Mod Mix · Controllers",
        "lfoRate": "Rate · LFO",
        "lfoW": "Wave · LFO",
        "lfoSync": "Sync · LFO",
        "lfoDiv": "Division · LFO",
        "lfoMix": "→Mix · LFO",
        "lfoPwm": "→PWM · LFO",
        "lfoRes": "→Emphasis · LFO",
        "o3mod": "Mod Source · Controllers",
        "oscMod": "Osc Mod · Oscillators",
        "o3kbd": "Osc 3 Kbd · Oscillators",
        "r1": "Range Osc 1 · Oscillators",
        "r2": "Range Osc 2 · Oscillators",
        "r3": "Range Osc 3 · Oscillators",
        "f2": "Freq Osc 2 · Oscillators",
        "f3": "Freq Osc 3 · Oscillators",
        "w1": "Waveform Osc 1 · Oscillators",
        "w2": "Waveform Osc 2 · Oscillators",
        "w3": "Waveform Osc 3 · Oscillators",
        "m1": "Osc 1 · Mixer",
        "m2": "Osc 2 · Mixer",
        "m3": "Osc 3 · Mixer",
        "mn": "Noise · Mixer",
        "s1": "Osc 1 On · Mixer",
        "s2": "Osc 2 On · Mixer",
        "s3": "Osc 3 On · Mixer",
        "sn": "Noise On · Mixer",
        "xl": "Ext · Mixer",
        "xd": "Ext VCA · Mixer",
        "drive": "Overload · Mixer",
        "pink": "Noise Color · Mixer",
        "cutoff": "Cutoff · Filter",
        "emph": "Emphasis · Filter",
        "contour": "Contour Amt · Filter",
        "kbd1": "Kbd Ctrl 1 · Filter",
        "kbd2": "Kbd Ctrl 2 · Filter",
        "filtMod": "Filter Mod · Filter",
        "fA": "Attack · Filter Contour",
        "fD": "Decay · Filter Contour",
        "fS": "Sustain · Filter Contour",
        "fR": "Release · Filter Contour",
        "aA": "Attack · Loudness",
        "aD": "Decay · Loudness",
        "aS": "Sustain · Loudness",
        "aR": "Release · Loudness",
        "lfoCut": "→Cutoff · LFO",
        "lfoPit": "→Pitch · LFO",
        "lfoAmp": "→Amp · LFO",
        "vol": "Volume · Output",
        "a440": "A-440 · Output",
        "legato": "Trigger · Output",
        "uni": "Unison · Voicing",
        "detune": "Detune · Voicing",
        "spread": "Spread · Voicing",
        "drift": "Drift · Voicing",
        "fb": "Feedback · Voicing",
        "dOn": "Effect · Drive",
        "dType": "Type · Drive",
        "dDrive": "Drive · Drive",
        "dTone": "Tone · Drive",
        "dLevel": "Level · Drive",
        "cOn": "Effect · Chorus",
        "cRate": "Rate · Chorus",
        "cDepth": "Depth · Chorus",
        "cMix": "Mix · Chorus",
        "cMode": "Mode · Chorus",
        "rOn": "Effect · Rotary",
        "rSpeed": "Speed · Rotary",
        "rBal": "Horn/Drum · Rotary",
        "rSpread": "Spread · Rotary",
        "rInertia": "Inertia · Rotary",
        "eOn": "Effect · Delay",
        "eMode": "Mode · Delay",
        "eTime": "Time · Delay",
        "eSync": "Sync · Delay",
        "eFb": "Feedback · Delay",
        "eTone": "Tone · Delay",
        "eMix": "Mix · Delay",
        "eTape": "Type · Delay",
        "vOn": "Effect · Reverb",
        "vDecay": "Decay · Reverb",
        "vPre": "Pre-delay · Reverb",
        "vDamp": "Damping · Reverb",
        "vMix": "Mix · Reverb",
        "vType": "Type · Reverb",
        "kOn": "Effect · Compressor",
        "kThr": "Threshold · Compressor",
        "kRat": "Ratio · Compressor",
        "kSpd": "Speed · Compressor",
        "kGain": "Makeup · Compressor",
        "kMix": "Mix · Compressor",
        "qOn": "Effect · EQ",
        "qLo": "Low · EQ",
        "qMid": "Mid · EQ",
        "qHi": "High · EQ",
        "pOn": "Effect · Phaser",
        "pMode": "Mode · Phaser",
        "pRate": "Rate · Phaser",
        "pDepth": "Depth · Phaser",
        "pFb": "Feedback · Phaser",
        "pMix": "Mix · Phaser",
        "arpOn": "Arp · Arpeggiator",
        "arpHold": "Hold · Arpeggiator",
        "arpMode": "Mode · Arpeggiator",
        "arpOct": "Octaves · Arpeggiator",
        "arpBpm": "Tempo · Arpeggiator",
        "arpDiv": "Division · Arpeggiator",
        "arpGate": "Gate · Arpeggiator",
        "arpSwing": "Swing · Arpeggiator",
        "seqLen": "Length · Sequencer",
        "seqDiv": "Division · Sequencer",
        "seqDir": "Direction · Sequencer",
        "seqGate": "Gate · Sequencer"
    };
    function ctrlLabel(id) {
        var key = commonKey(id);
        if (key) return tx(key);
        if (id === 'pb') return tx('editor.auto_pitch_bend');
        if (id === 'at') return tx('editor.auto_aftertouch');
        if (/^m73:/.test(id)) return MUG73_LABELS[String(id).slice(4)] || String(id).slice(4);
        var n = ccNumber(id);
        if (n >= 0) return CC_NAMES[n] ? CC_NAMES[n] + ' (CC ' + n + ')' : 'CC ' + n;
        return String(id);
    }
    function ctrlRange(id) { var r = DEFAULT_RANGE[id]; return r ? r.slice() : (/^m73:/.test(id) ? [0, 1] : [0, 127]); }

    // Voci del menu: {recorded, common, mug73, other}, ognuna [{id, label, count?}]. `recorded` = lista dell'API
    // [{ctrl, count}]; `isMug` = la parte suona con Mug-73 (gruppo Mug-73, dopo i comuni). `query` filtra per nome/id.
    function ctrlCatalogue(recorded, isMug, query) {
        var q = String(query || '').trim().toLowerCase().replace(/\s+/g, ' ');
        function ok(id, label) {
            if (!q) return true;
            var n = ccNumber(id);
            var hay = (label + ' ' + id + (n >= 0 ? ' cc ' + n + ' cc' + n + ' ' + n : '')).toLowerCase();
            return hay.indexOf(q) >= 0;
        }
        function entry(id, count) { var e = { id: id, label: ctrlLabel(id) }; if (count !== undefined) e.count = count; return e; }
        var out = { recorded: [], common: [], mug73: [], other: [] };
        (recorded || []).forEach(function (c) { if (ok(c.ctrl, ctrlLabel(c.ctrl))) out.recorded.push(entry(c.ctrl, c.count)); });
        COMMON_CTRLS.forEach(function (c) { if (ok(c[0], ctrlLabel(c[0]))) out.common.push(entry(c[0])); });
        if (isMug) MUG73_IDS.forEach(function (m) { if (ok('m73:' + m, m)) out.mug73.push(entry('m73:' + m)); });
        for (var n = 0; n < 128; n++) { if (ok('cc:' + n, ctrlLabel('cc:' + n))) out.other.push(entry('cc:' + n)); }
        return out;
    }

    // Ultimo valore a `beat` (curva a gradini), null prima del primo punto. `points` ordinati per beat.
    function valueAt(points, beat) {
        var lo = 0, hi = points.length - 1, r = -1;
        while (lo <= hi) { var mid = (lo + hi) >> 1; if (points[mid].beat <= beat + 1e-9) { r = mid; lo = mid + 1; } else hi = mid - 1; }
        return r < 0 ? null : points[r].value;
    }
    function formatValue(v, integer) {
        if (v === null || v === undefined || !isFinite(v)) return '\u2014';
        if (integer || Math.abs(v - Math.round(v)) < 1e-9) return String(Math.round(v));
        return String(Math.round(v * 100) / 100);
    }
    function sortPoints(points) {
        return (points || []).map(function (p) { return { beat: Number(p.beat), value: Number(p.value), clip: p.clip }; })
            .filter(function (p) { return isFinite(p.beat) && isFinite(p.value); })
            .sort(function (a, b) { return a.beat - b.beat; });
    }

    // Curva a gradini nella larghezza `w` x altezza `h` (px) della lane, stessa scala del piano roll
    // (view.ppb, view.scrollX). Valori [lo, hi] -> y da h-pad (lo) a pad (hi). Ritorna {path:[[x,y]...], dots:[[x,y]...],
    // thinned}. Con piu' di 2 vertici per pixel di larghezza si tengono per colonna di pixel primo, minimo, massimo,
    // ultimo valore (nessun punto andrebbe perso: l'estremo resta visibile) e i pallini non si disegnano.
    function stepPath(points, view, w, h, lo, hi, pad) {
        var p = pad === undefined ? 3 : pad, span = hi > lo ? hi - lo : 1;
        function yOf(v) { return p + (1 - (clamp(v, lo, hi) - lo) / span) * (h - 2 * p); }
        var xs = new Array(points.length), first = 0, last = -1, i;
        for (i = 0; i < points.length; i++) {
            xs[i] = beatToX(view, points[i].beat);
            if (xs[i] < -1) first = i + 1;   // il valore tenuto a sinistra arriva dall'ultimo punto fuori vista
            if (xs[i] <= w + 1) last = i;
        }
        var path = [], dots = [], held = null;
        if (first > 0) held = yOf(points[first - 1].value);
        if (last < first) { if (held !== null) path.push([0, held], [w, held]); return { path: path, dots: dots, thinned: false }; }
        var vis = last - first + 1, thinned = vis > 2 * w;
        if (held !== null) path.push([0, held]);
        if (!thinned) {
            for (i = first; i <= last; i++) {
                var y = yOf(points[i].value), x = xs[i];
                if (path.length) path.push([x, path[path.length - 1][1]]);
                path.push([x, y]);
                if (x >= 0 && x <= w) dots.push([x, y]);
            }
        } else {
            i = first;
            while (i <= last) {
                var col = Math.floor(xs[i]), j = i, mn = points[i].value, mx = mn;
                while (j + 1 <= last && Math.floor(xs[j + 1]) === col) { j++; mn = Math.min(mn, points[j].value); mx = Math.max(mx, points[j].value); }
                var cx = col + 0.5, yFirst = yOf(points[i].value), yLast = yOf(points[j].value), yMin = yOf(mn), yMax = yOf(mx);
                if (path.length) path.push([cx, path[path.length - 1][1]]);
                path.push([cx, yFirst]);
                // yMax (valore piu' alto = y piu' piccola): si finisce sull'estremo piu' vicino all'ultimo valore.
                if (Math.abs(yLast - yMax) < Math.abs(yLast - yMin)) path.push([cx, yMin], [cx, yMax]); else path.push([cx, yMax], [cx, yMin]);
                path.push([cx, yLast]);
                i = j + 1;
            }
        }
        path.push([w, path[path.length - 1][1]]);
        return { path: path, dots: dots, thinned: thinned };
    }


    // ── Modifica della curva di un controllo (fase 2) ──
    // meta = {min, max, integer}; clip = [start, end) del clip aperto; i beat sono assoluti della traccia.
    var MAX_AUTO_POINTS = 8192, FREE_STEP = 0.125;

    function autoStep(snap) { return snap > 0 ? snap : FREE_STEP; }
    function quantValue(v, meta) {
        var x = clamp(Number(v), meta.min, meta.max);
        return (meta.integer ? Math.round(x) : Math.round(x * 10000) / 10000) + 0;
    }
    // y del canvas (alto h, margine pad): max in alto, min in basso. Inverso: valore quantizzato dentro min..max.
    function valueToY(v, meta, h, pad) {
        var span = meta.max > meta.min ? meta.max - meta.min : 1, p = pad === undefined ? 4 : pad;
        return p + (1 - (clamp(v, meta.min, meta.max) - meta.min) / span) * (h - 2 * p);
    }
    function yToValue(y, meta, h, pad) {
        var p = pad === undefined ? 4 : pad, inner = h - 2 * p, f = inner > 0 ? 1 - (y - p) / inner : 0;
        return quantValue(meta.min + clamp(f, 0, 1) * (meta.max - meta.min), meta);
    }
    // Intervallo [from, to) portato dentro il clip; null se resta vuoto.
    function clampToClip(from, to, clip) {
        var f = Math.max(from, clip[0]), t = Math.min(to, clip[1]);
        return t > f + 1e-9 ? [r6(f), r6(t)] : null;
    }
    // Toglie i valori uguali al precedente (il primo resta sempre).
    function dedupePoints(points) {
        var out = [];
        points.forEach(function (p) { if (!out.length || out[out.length - 1].value !== p.value) out.push(p); });
        return out;
    }
    // Un punto ogni `step` da g0 a g1 (inclusi), valore da valueFn(beat); dentro il clip, senza ripetizioni.
    function stepsFrom(g0, g1, step, clip, meta, valueFn) {
        var pts = [], n = Math.min(Math.floor((g1 - g0) / step + 1e-9), MAX_AUTO_POINTS - 1), i;
        for (i = 0; i <= n; i++) {
            var b = r6(g0 + i * step);
            if (b < clip[0] - 1e-9 || b >= clip[1] - 1e-9) continue;
            pts.push({ beat: b, value: quantValue(valueFn(b, i), meta) });
        }
        pts = dedupePoints(pts);
        if (!pts.length) return null;
        return { from: pts[0].beat, to: Math.min(clip[1], r6(g0 + (n + 1) * step)), points: pts };
    }
    // Matita: `samples` [{beat, value}] nell'ordine del dito. Un punto ogni passo di snap; il valore di ogni passo e'
    // l'ultimo campione fino a meta' passo successivo (sotto il dito). Ritorna {from, to, points} o null.
    function pencilPoints(samples, step, clip, meta) {
        var s = (samples || []).filter(function (x) { return isFinite(x.beat) && isFinite(x.value); });
        if (!s.length || !(step > 0)) return null;
        var bs = s.map(function (x) { return x.beat; });
        var first = Math.min.apply(null, bs), last = Math.max.apply(null, bs);
        var g0 = snapFloor(first, step), g1 = snapFloor(last, step);
        var sorted = s.map(function (x, i) { return { beat: x.beat, value: x.value, i: i }; })
            .sort(function (a, b) { return a.beat - b.beat || a.i - b.i; });
        var k = 0, cur = sorted[0].value;
        return stepsFrom(g0, g1, step, clip, meta, function (b) {
            while (k < sorted.length && sorted[k].beat <= b + step / 2 + 1e-9) { cur = sorted[k].value; k++; }
            return cur;
        });
    }
    // Linea: rampa a gradini da a={beat,value} a b={beat,value}; il primo gradino vale A, l'ultimo B.
    function rampPoints(a, b, step, clip, meta) {
        if (!a || !b || !(step > 0)) return null;
        var p = a.beat <= b.beat ? a : b, q = p === a ? b : a;
        var g0 = snapFloor(p.beat, step), g1 = Math.max(g0, snapFloor(q.beat, step));
        return stepsFrom(g0, g1, step, clip, meta, function (bt) {
            if (g1 <= g0) return p.value;
            return p.value + (q.value - p.value) * ((bt - g0) / (g1 - g0));
        });
    }
    // Cambio di valore di un gradino: sostituisce [beat del gradino, gradino successivo o fine clip) con un punto.
    function stepEdit(points, idx, value, clip, meta) {
        var p = points[idx];
        if (!p) return null;
        var to = Math.min(idx + 1 < points.length ? points[idx + 1].beat : clip[1], clip[1]);
        if (p.beat < clip[0] - 1e-9 || p.beat >= to - 1e-9) return null;
        return { from: p.beat, to: r6(to), points: [{ beat: p.beat, value: quantValue(value, meta) }] };
    }
    // Valore fisso: un solo punto a `from` con `value` su tutto [from, to) (dentro il clip); il valore dopo `to` lo ripristina applyReplace/il server.
    function fixedValuePoints(from, to, value, clip, meta) {
        var rg = clampToClip(from, to, clip);
        if (!rg) return null;
        return { from: rg[0], to: rg[1], points: [{ beat: rg[0], value: quantValue(value, meta) }] };
    }
    // Spostare nel tempo il cambio di un gradino: passo (snap, o 1/32 se Libero) e limiti [min, max] del nuovo beat
    // (dopo il punto precedente e prima del successivo, dentro il clip); null se non c'e' spazio.
    var MOVE_FREE_STEP = 1 / 32;
    function moveStep(snap) { return snap > 0 ? snap : MOVE_FREE_STEP; }
    function stepMoveBounds(points, idx, clip, step) {
        var p = points[idx];
        if (!p) return null;
        var prev = idx > 0 ? points[idx - 1] : null, next = idx + 1 < points.length ? points[idx + 1] : null;
        var lo = prev && prev.beat >= clip[0] - 1e-9 ? prev.beat + step : clip[0];
        var hi = Math.min(next ? next.beat : clip[1], clip[1]) - step;
        return hi >= lo - 1e-9 ? [r6(lo), r6(Math.max(lo, hi))] : null;
    }
    // Il cambio del gradino `idx` passa da p.beat a `newBeat` (snappato e limitato): la curva resta identica salvo quel punto.
    // In avanti: si toglie [vecchio, nuovo) e il server ripristina il valore a `nuovo`; indietro: [nuovo, gradino successivo o fine clip)
    // con un punto a `nuovo`. Ritorna {from, to, points, move:{from, to}} o null (nessuno spostamento).
    function moveStepPoints(points, idx, newBeat, clip, step) {
        var p = points[idx], b = stepMoveBounds(points, idx, clip, step);
        if (!p || !b || p.beat < clip[0] - 1e-9 || p.beat >= clip[1] - 1e-9) return null;
        var nb = r6(clamp(snapBeat(newBeat, step), b[0], b[1]));
        if (Math.abs(nb - p.beat) < 1e-9) return null;
        if (nb > p.beat) return { from: p.beat, to: nb, points: [], move: { from: p.beat, to: nb } };
        var to = Math.min(idx + 1 < points.length ? points[idx + 1].beat : clip[1], clip[1]);
        return { from: nb, to: r6(to), points: [{ beat: nb, value: p.value }], move: { from: p.beat, to: nb } };
    }
    // Corpo della GET di una curva -> {points, range, integer} (estremi e interi dal server, altrimenti dal catalogo).
    function parseCurve(ctrl, body) {
        var b = body || {}, rg = ctrlRange(ctrl);
        return {
            points: sortPoints(b.points),
            range: isFinite(b.min) && isFinite(b.max) && b.max > b.min ? [Number(b.min), Number(b.max)] : rg,
            integer: b.integer !== undefined ? !!b.integer : !/^m73:/.test(ctrl)
        };
    }
    // Indice del gradino sotto `beat` (ultimo punto con beat <= beat) o -1.
    function stepIndexAt(points, beat) {
        var lo = 0, hi = points.length - 1, r = -1;
        while (lo <= hi) { var mid = (lo + hi) >> 1; if (points[mid].beat <= beat + 1e-9) { r = mid; lo = mid + 1; } else hi = mid - 1; }
        return r;
    }
    // Anteprima locale della richiesta (come il server): toglie [from, to), inserisce i punti e ripristina il valore a `to`.
    function applyReplace(points, req, clipId, clipEnd) {
        var out = points.filter(function (p) { return p.beat < req.from - 1e-9 || p.beat >= req.to - 1e-9; });
        var hasTo = points.some(function (p) { return Math.abs(p.beat - req.to) < 1e-9; });
        var v = valueAt(points, req.to - 1e-9);
        req.points.forEach(function (p) { out.push({ beat: p.beat, value: p.value, clip: clipId }); });
        if (!hasTo && v !== null && !(clipEnd !== undefined && req.to >= clipEnd - 1e-9)) out.push({ beat: req.to, value: v, clip: clipId });
        return sortPoints(out);
    }
    // Corpo della PUT /api/daw/track/<ch>/automation/<ctrl>.
    function automationRequest(track, ctrl, clipId, rev, req) {
        return { method: 'PUT', url: '/api/daw/track/' + track + '/automation/' + ctrl,
            body: { from_beat: req.from, to_beat: req.to, points: req.points.map(function (p) { return { beat: p.beat, value: p.value }; }), clip: clipId, expected_revision: rev } };
    }

    return {
        MAX_BEAT: MAX_BEAT, MIN_LEN: MIN_LEN, ZOOM_X: ZOOM_X, ZOOM_Y: ZOOM_Y, DEFAULT_X: DEFAULT_X, DEFAULT_Y: DEFAULT_Y,
        TRANSPOSE_MAX: TRANSPOSE_MAX,
        snapBeat: snapBeat, snapFloor: snapFloor, snapCeil: snapCeil, snapMoveDelta: snapMoveDelta, snapResizeDelta: snapResizeDelta, noteName: noteName, isBlack: isBlack, zoomStep: zoomStep,
        normalizeNotes: normalizeNotes, maxLength: maxLength, visibleIndices: visibleIndices,
        beatToX: beatToX, xToBeat: xToBeat, noteToY: noteToY, yToNote: yToNote, noteRect: noteRect,
        hitTest: hitTest, rectSelect: rectSelect, toggleIndex: toggleIndex, union: union,
        noteKey: noteKey, reselect: reselect, editEntry: editEntry, clampMove: clampMove,
        moveEdits: moveEdits, resizeEdits: resizeEdits, velocityEdits: velocityEdits, transposeEdits: transposeEdits,
        quantizeBeat: quantizeBeat, quantizeEdits: quantizeEdits, drawLength: drawLength, selectionBounds: selectionBounds,
        editRequest: editRequest, deleteRequest: deleteRequest, clipboardRequest: clipboardRequest,
        pasteRequest: pasteRequest, addRequest: addRequest,
        eventKind: eventKind, filterEvents: filterEvents, valueField: valueField, eventValue: eventValue,
        describeEvent: describeEvent, eventEdit: eventEdit, eventsBatchEdits: eventsBatchEdits,
        eventsEditRequest: eventsEditRequest, eventsDeleteRequest: eventsDeleteRequest,
        COMMON_CTRLS: COMMON_CTRLS, MUG73_IDS: MUG73_IDS, ctrlLabel: ctrlLabel, ctrlRange: ctrlRange, ctrlCatalogue: ctrlCatalogue,
        valueAt: valueAt, formatValue: formatValue, sortPoints: sortPoints, stepPath: stepPath,
        FREE_STEP: FREE_STEP, MAX_AUTO_POINTS: MAX_AUTO_POINTS, autoStep: autoStep, quantValue: quantValue, valueToY: valueToY, yToValue: yToValue,
        clampToClip: clampToClip, dedupePoints: dedupePoints, pencilPoints: pencilPoints, rampPoints: rampPoints, stepEdit: stepEdit,
        stepIndexAt: stepIndexAt, applyReplace: applyReplace, automationRequest: automationRequest,
        fixedValuePoints: fixedValuePoints, moveStep: moveStep, stepMoveBounds: stepMoveBounds, moveStepPoints: moveStepPoints, parseCurve: parseCurve
    };
});
