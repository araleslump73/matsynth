/* MatSynth - studio_model.js (fase ui-studio)
 * Logica PURA della vista Studio: geometria della timeline, snap, corsie dei clip sovrapposti, righello,
 * abilitazione dei comandi e costruzione delle richieste. Nessun DOM, nessuna rete: testabile sotto Node
 * (tests/js/studio.test.js). studio.js la usa per disegnare e per inviare i comandi.
 * Regole (contracts.md 6.4, 6.6, 6.8): ogni comando dichiara il suo oggetto (traccia, ID clip, intervallo),
 * niente "ultimo clip"; senza selezione valida il comando e' disabilitato con una motivazione. */
(function (root, factory) {
    var mod = factory();
    if (typeof module === 'object' && module.exports) module.exports = mod;
    else { root.MatSynth = root.MatSynth || {}; root.MatSynth.studioModel = mod; }
})(typeof window !== 'undefined' ? window : this, function () {
    'use strict';


    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n).t;    // testi: cartella static/lang
    var tempoMap = typeof module === 'object' && module.exports ? require('./tempo_map.js') : window.MatSynth.tempoMap;
    var units = typeof module === 'object' && module.exports ? require('./units.js') : window.MatSynth.units;
    var meterMap = typeof module === 'object' && module.exports ? require('./meter_map.js') : window.MatSynth.meterMap;
    var MIN_CLIP_BEATS = 0.125;     // come daw_recorder (lunghezza minima di un clip)
    var MIN_LOOP_BEATS = 0.25;   // loop piu' corto con lo snap spento
    var SPLIT_MARGIN = 0.01;        // margine dai bordi per Dividi (6.4)
    var TRANSPOSE_MAX = 24;         // limite della route clip/transpose
    var ZOOM_LEVELS = [1, 2, 3, 4, 6, 10, 16, 24, 32, 48, 64, 96, 128];   // px per beat
    var DEFAULT_ZOOM = 32;
    var TRACK_SIZES = { compact: 40, medium: 64, large: 110 };
    var TRACK_SIZE_ORDER = ['medium', 'large', 'compact'];
    // Stessa tavolozza della vista classica (legacy_daw.js TRACK_PALETTE): track_colors e' un indice 0-15.
    var TRACK_PALETTE = ['#00d4ff', '#ff4444', '#44ff44', '#ffcc00', '#ff66ff', '#ff8844', '#44ffff', '#88ff44',
        '#ff4488', '#4488ff', '#ffff44', '#aa44ff', '#44ffaa', '#ff8888', '#88ccff', '#cccccc'];

    // Righe di Studio: 0..15 le tracce MIDI (canali), da AUDIO_BASE le tracce audio (AUDIO_BASE + id).
    var AUDIO_BASE = 16;
    var ROWS = 24;
    function isAudio(t) { return Number.isInteger(t) && t >= AUDIO_BASE && t < ROWS; }
    function audioTrack(daw, t) {
        var tracks = daw && daw.audio ? daw.audio.tracks : null;
        if (!isAudio(t) || !tracks) return null;
        for (var i = 0; i < tracks.length; i++) if (tracks[i].id === t - AUDIO_BASE) return tracks[i];
        return null;
    }

    function num(v, d) { var n = Number(v); return isFinite(n) ? n : d; }
    function round6(v) { return Math.round(v * 1e6) / 1e6; }

    function snapBeat(beat, snap) {
        var b = num(beat, 0);
        var s = num(snap, 0);
        if (!(s > 0)) return round6(b);
        return round6(Math.round(b / s) * s);
    }

    function beatToX(beat, pxPerBeat) { return num(beat, 0) * pxPerBeat; }
    function xToBeat(x, pxPerBeat) { return pxPerBeat > 0 ? Math.max(0, num(x, 0) / pxPerBeat) : 0; }

    function zoomStep(current, dir) {
        var i = ZOOM_LEVELS.indexOf(current);
        if (i < 0) {
            i = 0;
            while (i < ZOOM_LEVELS.length - 1 && ZOOM_LEVELS[i] < current) i++;
        }
        i = Math.max(0, Math.min(ZOOM_LEVELS.length - 1, i + (dir > 0 ? 1 : -1)));
        return ZOOM_LEVELS[i];
    }

    function nextTrackSize(size) {
        var i = TRACK_SIZE_ORDER.indexOf(size);
        return TRACK_SIZE_ORDER[(i < 0 ? 0 : i + 1) % TRACK_SIZE_ORDER.length];
    }

    // Zoom verticale (pizzico): fattore sulle altezze delle tre misure, a passi del 5%; mai sotto la misura compatta.
    var ZOOM_Y_MIN = 0.6, ZOOM_Y_MAX = 2.5;
    function clampZoomY(z) {
        z = Number(z);
        return z > 0 ? Math.max(ZOOM_Y_MIN, Math.min(ZOOM_Y_MAX, Math.round(z * 20) / 20)) : 1;
    }

    function trackGeometry(sizes, hidden, extra, zoomY) {
        var tops = [], heights = [], totalHeight = 0;
        var rows = hidden && hidden.length > 16 ? hidden.length : 16;
        for (var t = 0; t < rows; t++) {
            var size = sizes && Object.prototype.hasOwnProperty.call(TRACK_SIZES, sizes[t]) ? sizes[t] : 'medium';
            var height = Math.max(TRACK_SIZES.compact, Math.round(TRACK_SIZES[size] * clampZoomY(zoomY || 1)));
            tops[t] = totalHeight;
            heights[t] = height;
            if (!(hidden && hidden[t])) totalHeight += height + (extra && extra[t] > 0 ? extra[t] : 0);   // extra: lane delle automazioni sotto la riga
        }
        return { tops: tops, heights: heights, totalHeight: totalHeight };
    }

    function clipsOf(daw, track) {
        if (!daw || !daw.clips) return [];
        return daw.clips[track] || daw.clips[String(track)] || [];
    }

    // Indice della prima nota (elenco ordinato per inizio, nota = [altezza, inizio, fine]) che inizia a `beat` o dopo.
    function firstNoteFrom(notes, beat) {
        var lo = 0, hi = notes.length;
        while (lo < hi) {
            var mid = (lo + hi) >> 1;
            if (notes[mid][1] < beat) lo = mid + 1; else hi = mid;
        }
        return lo;
    }

    function findClip(daw, track, id) {
        var list = clipsOf(daw, track);
        for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
        return null;
    }

    // Secondi del trasporto -> battiti, con la tempo map del brano (un solo gradino senza traccia Tempo).
    function positionBeats(daw, positionSeconds) {
        return Math.max(0, tempoMap.of(daw).s2b(num(positionSeconds, 0)));
    }

    // Lunghezza disegnata: tutti i clip, gli eventi liberi (durata traccia) e 8 battute di margine per
    // poter incollare/spostare oltre la fine. Minimo 16 battute.
    function timelineBeats(daw, extraBeats) {
        var mm = meterMap.of(daw);                                  // battute vere, anche coi cambi di metro
        var end = 0;
        if (daw) {
            if (daw.clips) Object.keys(daw.clips).forEach(function (t) {
                (daw.clips[t] || []).forEach(function (c) { end = Math.max(end, num(c.end_beat, 0)); });
            });
            if (daw.max_duration > 0) end = Math.max(end, positionBeats(daw, daw.max_duration));
            if (daw.loop_end > 0) end = Math.max(end, num(daw.loop_end, 0));
        }
        end = Math.max(end, num(extraBeats, 0));
        var bars = Math.max(16, mm.barAt(mm.barCeil(end)).index + 8);
        return mm.barToBeat(bars);
    }

    // Corsie per clip sovrapposti (D3): ogni clip prende la prima corsia libera; `lanes` = corsie del
    // gruppo di sovrapposizione, cosi' l'altezza si divide solo dove serve.
    function layoutClips(clips) {
        var list = (clips || []).slice().sort(function (a, b) {
            return (a.start_beat - b.start_beat) || (a.id - b.id);
        });
        var out = [];
        var group = [];
        var groupEnd = -Infinity;
        var laneEnds = [];
        function closeGroup() {
            var n = laneEnds.length || 1;
            group.forEach(function (g) { g.lanes = n; });
            group = [];
            laneEnds = [];
        }
        list.forEach(function (c) {
            var s = num(c.start_beat, 0), e = num(c.end_beat, s);
            if (group.length && s >= groupEnd) { closeGroup(); groupEnd = -Infinity; }
            var lane = 0;
            while (lane < laneEnds.length && laneEnds[lane] > s) lane++;
            laneEnds[lane] = e;
            var item = { clip: c, lane: lane, lanes: 1 };
            group.push(item);
            out.push(item);
            groupEnd = Math.max(groupEnd, e);
        });
        closeGroup();
        return out;
    }

    // Righello: tacca per battuta (etichetta) e per pulsazione del metro quando c'e' spazio (in /4 il quarto,
    // in /8 l'ottavo). Solo l'intervallo visibile. La battuta si riconosce dall'indice intero della pulsazione
    // (niente modulo su float: 7/8 dura 3.5 quarti).
    // Con una mappa del metro (meter_map.js) al posto di beatsPerMeasure le battute seguono i cambi di metro.
    function rulerTicks(fromBeat, toBeat, pxPerBeat, beatsPerMeasure, beatUnit) {
        if (beatsPerMeasure && typeof beatsPerMeasure.rulerTicks === 'function') return beatsPerMeasure.rulerTicks(fromBeat, toBeat, pxPerBeat);
        var n = beatsPerMeasure > 0 ? beatsPerMeasure : 4;
        var pulse = units.pulseBeats(beatUnit), bar = n * pulse;
        var showBeats = pulse * pxPerBeat >= 12;
        var barEvery = 1;
        while (barEvery * bar * pxPerBeat < 36) barEvery *= 2;
        var ticks = [];
        var k = Math.max(0, Math.floor(fromBeat / bar + 1e-9) * n);
        for (var b = k * pulse; b <= toBeat; k += 1, b = k * pulse) {
            var barNo = k / n;
            if (k % n === 0 && barNo % barEvery === 0) ticks.push({ beat: b, major: true, label: String(barNo + 1) });
            else if (showBeats) ticks.push({ beat: b, major: false, label: '' });
        }
        return ticks;
    }

    function normalizeRange(a, b) {
        var s = Math.max(0, Math.min(num(a, 0), num(b, 0)));
        var e = Math.max(num(a, 0), num(b, 0));
        return { start_beat: round6(s), end_beat: round6(e) };
    }

    // Trascinamento: valori calcolati SOLO dal delta in beat; la richiesta parte al rilascio (un undo).
    function dragMove(clip, deltaBeats, snap) {
        var target = snapBeat(num(clip.start_beat, 0) + num(deltaBeats, 0), snap);
        return Math.max(0, target);
    }

    // Con lo snap acceso anche il limite della durata minima cade sulla griglia (il primo punto che la rispetta):
    // il bordo trascinato non si ferma mai fra due punti.
    function dragResize(clip, deltaBeats, snap) {
        var start = num(clip.start_beat, 0);
        var end = snapBeat(num(clip.end_beat, start) + num(deltaBeats, 0), snap);
        var s = num(snap, 0);
        var minEnd = s > 0 ? Math.ceil((start + MIN_CLIP_BEATS) / s - 1e-9) * s : start + MIN_CLIP_BEATS;
        return round6(Math.max(minEnd, end));
    }

    // Bordo sinistro: l'inizio segue il dito (con snap), mai prima del beat 0 ne' oltre fine - durata minima.
    function dragResizeStart(clip, deltaBeats, snap) {
        var end = num(clip.end_beat, 0);
        var start = snapBeat(num(clip.start_beat, 0) + num(deltaBeats, 0), snap);
        var s = num(snap, 0);
        var maxStart = s > 0 ? Math.floor((end - MIN_CLIP_BEATS) / s + 1e-9) * s : end - MIN_CLIP_BEATS;
        return round6(Math.max(0, Math.min(maxStart, start)));
    }

    // Margine del loop sotto il puntatore (`x` in pixel della timeline): 'start', 'end' oppure null.
    // Con un loop stretto, dove le due zone di presa si toccano vince il margine piu' vicino.
    function loopEdgeAt(x, start, end, pxPerBeat, radius) {
        if (!(end > start)) return null;
        var ds = Math.abs(x - beatToX(start, pxPerBeat)), de = Math.abs(x - beatToX(end, pxPerBeat));
        if (Math.min(ds, de) > radius) return null;
        return ds < de ? 'start' : 'end';
    }

    // Trascinando un margine si muove solo quello: segue il dito (con snap) e si ferma a un passo di griglia
    // dall'altro, senza scavalcarlo. L'altro resta dov'e', anche se fuori griglia.
    function dragLoopEdge(edge, deltaBeats, start, end, snap) {
        var s = num(snap, 0), min = s > 0 ? s : MIN_LOOP_BEATS;
        if (edge === 'start') {
            var maxStart = s > 0 ? Math.floor((end - min) / s + 1e-9) * s : end - min;
            return { start: round6(Math.max(0, Math.min(maxStart, snapBeat(start + deltaBeats, s)))), end: end };
        }
        var minEnd = s > 0 ? Math.ceil((start + min) / s - 1e-9) * s : start + min;
        return { start: start, end: round6(Math.max(minEnd, snapBeat(end + deltaBeats, s))) };
    }

    /* Selezione di clip anche su piu' tracce: {kind:'clip', track, clip_ids, items?}. `track`/`clip_ids` sono la
     * traccia "attiva" (l'ultima toccata) e le sue clip; `items` [{track, id}] c'e' solo se le clip stanno su
     * piu' tracce, cosi' la forma di una selezione su una traccia sola resta quella di sempre. */
    function selItems(sel) {
        if (!sel || sel.kind !== 'clip') return [];
        if (sel.items) return sel.items;
        return (sel.clip_ids || []).map(function (id) { return { track: sel.track, id: id }; });
    }

    function clipSelOf(items, anchor) {
        var ids = [], other = false;
        items.forEach(function (it) { if (it.track === anchor) ids.push(it.id); else other = true; });
        var s = { kind: 'clip', track: anchor, clip_ids: ids };
        if (other) s.items = items.map(function (it) { return { track: it.track, id: it.id }; });
        return s;
    }

    // Righe di una selezione di tracce: {kind:'track', track, tracks?} (tracks solo con piu' di una).
    function selTracks(sel) {
        if (!sel || sel.kind !== 'track') return [];
        return sel.tracks && sel.tracks.length ? sel.tracks : [sel.track];
    }

    // [{track, clip}] delle clip selezionate che esistono ancora.
    function selectedItems(daw, sel) {
        var out = [];
        selItems(sel).forEach(function (it) {
            var c = findClip(daw, it.track, it.id);
            if (c) out.push({ track: it.track, clip: c });
        });
        return out;
    }

    function selectedClips(daw, sel) {
        return selectedItems(daw, sel).map(function (it) { return it.clip; });
    }

    function spansTracks(items) {
        for (var i = 1; i < items.length; i++) if (items[i].track !== items[0].track) return true;
        return false;
    }

    // Inizio e fine (battiti) di un gruppo di clip.
    function itemsSpan(items) {
        var a = Infinity, b = -Infinity;
        items.forEach(function (it) { a = Math.min(a, it.clip.start_beat); b = Math.max(b, it.clip.end_beat); });
        return { start: a, end: b };
    }

    /* Incolla degli appunti di gruppo (kind 'clips') sulla riga `dest`: le clip dello stesso tipo di `dest`
     * scendono/salgono insieme (la prima riga di quel tipo va su `dest`), quelle dell'altro tipo restano sulle
     * loro righe. Le righe audio si contano fra le tracce audio che esistono (gli id possono avere buchi).
     * -> {map: {riga origine: riga arrivo}} oppure {error}. */
    function pasteTrackMap(daw, cb, dest) {
        var rows = (cb && cb.tracks) || [];
        if (!rows.length) return { error: tx('studio_model.appunti_vuoti_prima_copia_o') };
        var audioRows = ((daw && daw.audio && daw.audio.tracks) || []).map(function (t) { return AUDIO_BASE + t.id; }).sort(function (a, b) { return a - b; });
        var destAudio = isAudio(dest);
        var same = rows.filter(function (r) { return isAudio(r) === destAudio; });
        if (!same.length) return { error: tx(destAudio ? 'studio_model.gruppo_senza_audio' : 'studio_model.gruppo_senza_midi') };
        var map = {};
        for (var i = 0; i < rows.length; i++) {
            var r = rows[i], to = r;
            if (isAudio(r) === destAudio) {
                if (destAudio) {
                    var k = audioRows.indexOf(dest) + audioRows.indexOf(r) - audioRows.indexOf(same[0]);
                    to = audioRows.indexOf(r) < 0 || k < 0 || k >= audioRows.length ? -1 : audioRows[k];
                } else to = dest + r - same[0];
            }
            var okRow = isAudio(r) ? audioRows.indexOf(to) >= 0 : to >= 0 && to < AUDIO_BASE;
            if (!okRow) return { error: tx('studio_model.gruppo_non_entra') };
            map[r] = to;
        }
        return { map: map };
    }

    function splitPointOk(clip, beat) {
        return !!clip && beat > clip.start_beat + SPLIT_MARGIN && beat < clip.end_beat - SPLIT_MARGIN;
    }

    /* Clip da unire con un tocco (redesign S4):
     *  - piu' clip selezionati: quelli;
     *  - un solo clip: lui + il clip successivo sulla stessa traccia (quello che inizia per primo dopo il suo inizio),
     *    cosi' dopo un Dividi si riunisce con un tocco;
     *  - un intervallo: tutti i clip della traccia che lo toccano.
     * Ritorna i clip ordinati per inizio (vuoto o 1 elemento = niente da unire). */
    function mergeTargets(daw, sel) {
        if (!sel || sel.kind === 'none') return [];
        var list = clipsOf(daw, sel.track).slice().sort(function (a, b) { return a.start_beat - b.start_beat || a.id - b.id; });
        if (sel.kind === 'range') {
            return list.filter(function (c) { return c.start_beat < sel.end_beat && c.end_beat > sel.start_beat; });
        }
        var picked = selectedClips(daw, sel);
        if (picked.length !== 1) return picked.slice().sort(function (a, b) { return a.start_beat - b.start_beat; });
        var one = picked[0];
        var next = null;
        for (var i = 0; i < list.length; i++) {
            var c = list[i];
            if (c.id === one.id) continue;
            if (c.start_beat > one.start_beat || (c.start_beat === one.start_beat && c.id > one.id)) { next = c; break; }
        }
        return next ? [one, next] : [one];
    }

    function hasClipboard(daw) {
        var cb = daw && daw.clipboard;
        return !!(cb && cb.kind);   // il server manda null quando gli appunti sono vuoti
    }

    function trackLabel(daw, t) {
        if (isAudio(t)) {
            var a = audioTrack(daw, t);
            return a ? a.name : tx('audio.traccia_audio');
        }
        var name = daw && daw.track_names ? (daw.track_names[t] || daw.track_names[String(t)]) : '';
        return name || tx('studio_model.traccia_n', { n: t + 1 });
    }

    /* Stato dei comandi contestuali. ctx: {daw, sel, transport:{is_playing,is_recording}, busy, cursorBeat}.
     * Ritorna {nome: {enabled, reason}}: `reason` e' la motivazione mostrata quando e' disabilitato. */
    var COMMANDS = ['copy', 'cut', 'paste', 'duplicate', 'split', 'merge', 'delete', 'transpose',
        'create', 'clear_range', 'loop_from_sel', 'move', 'resize', 'duplicate_track', 'clear_track', 'clear_tracks', 'fx'];

    function commandStates(ctx) {
        var daw = ctx.daw, sel = ctx.sel || { kind: 'none' }, tr = ctx.transport || {};
        var active = !!(tr.is_playing || tr.is_recording);
        var items = selectedItems(daw, sel);
        var clips = items.map(function (it) { return it.clip; });
        var many = clips.length > 1, cross = spansTracks(items);
        var tracks = selTracks(sel), manyTracks = tracks.length > 1;
        var audio = isAudio(sel.track);
        var hasTrack = sel.kind !== 'none' && (sel.track >= 0 && sel.track <= 15 || !!audioTrack(daw, sel.track));
        var isRange = sel.kind === 'range' && sel.end_beat > sel.start_beat;
        var one = clips.length === 1 ? clips[0] : null;
        var st = {};
        function set(name, reason) { st[name] = { enabled: !reason, reason: reason || '' }; }
        var busy = ctx.busy ? tx('studio_model.attendi_la_risposta_del_comando') : '';
        var stopFirst = active ? tx('studio_model.ferma_play_record_per_modificare') : '';
        var noObj = tx('studio_model.seleziona_un_clip_o_un');

        set('copy', busy || (one || many || isRange ? '' : noObj));
        set('cut', busy || stopFirst || (one || many || isRange ? '' : noObj));
        var groupCb = hasClipboard(daw) && daw.clipboard.kind === 'clips';
        set('paste', busy || stopFirst || (manyTracks ? tx('studio_model.una_traccia_alla_volta') : !hasTrack ? tx('studio_model.seleziona_la_traccia_di_destinazio') :
            (!hasClipboard(daw) ? tx('studio_model.appunti_vuoti_prima_copia_o') :
                groupCb ? (pasteTrackMap(daw, daw.clipboard, sel.track).error || '') :
                !!daw.clipboard.audio !== audio ? tx(audio ? 'audio.appunti_midi' : 'audio.appunti_audio') : '')));
        // Un gesto = un livello di undo (6.5): i comandi di gruppo vanno al server in una richiesta sola.
        var single = one || many ? '' : tx('studio_model.seleziona_un_clip');
        set('duplicate', busy || stopFirst || single);
        var cursor = num(ctx.cursorBeat, NaN);
        set('split', busy || stopFirst || (!one ? tx('studio_model.seleziona_un_solo_clip') :
            (!splitPointOk(one, cursor) ? tx('studio_model.porta_il_cursore_dentro_il') : '')));
        set('merge', busy || stopFirst || (cross ? tx('studio_model.unisci_una_traccia') : mergeTargets(daw, sel).length >= 2 ? '' :
            (one ? tx('studio_model.nessun_clip_dopo_questo_sulla') : tx('studio_model.seleziona_un_clip_si_unisce'))));
        set('delete', busy || stopFirst || single);
        var anyMidi = items.some(function (it) { return !isAudio(it.track); });
        set('transpose', busy || stopFirst || (many ? (anyMidi ? '' : tx('audio.solo_per_le_note')) : audio ? tx('audio.solo_per_le_note') : single));
        set('move', busy || stopFirst || (one ? '' : tx('studio_model.seleziona_un_solo_clip')));
        set('resize', busy || stopFirst || (one ? '' : tx('studio_model.seleziona_un_solo_clip')));
        set('create', busy || stopFirst || (audio ? tx('audio.solo_per_le_note') : isRange ? '' : tx('studio_model.seleziona_un_intervallo')));
        set('clear_range', busy || stopFirst || (isRange ? '' : tx('studio_model.seleziona_un_intervallo')));
        set('loop_from_sel', busy || (isRange || one || many ? '' : noObj));
        set('fx', busy || stopFirst || (cross ? tx('studio_model.effetti_una_traccia') : anyMidi || !audio ? tx('fx.solo_audio') : clips.length ? '' : tx('studio_model.seleziona_un_clip')));
        set('duplicate_track', busy || stopFirst || (manyTracks ? tx('studio_model.una_traccia_alla_volta') : audio ? tx('audio.solo_per_le_note') : hasTrack ? '' : tx('studio_model.seleziona_una_traccia')));
        set('clear_tracks', busy || (tr.is_recording ? tx('studio_model.non_disponibile_durante_il_record') : '') ||
            (manyTracks ? '' : tx('studio_model.seleziona_piu_tracce')));
        set('clear_track', busy || (tr.is_recording ? tx('studio_model.non_disponibile_durante_il_record') : '') ||
            (hasTrack ? '' : tx('studio_model.seleziona_una_traccia')));
        return st;
    }

    /* Richieste HTTP dei comandi (contracts.md 8). Ritorna {method, url, body} oppure {error}.
     * Ogni body porta channel ed expected_revision (6.6). opts: {cursorBeat, semitones, target, ...}. */
    function buildRequest(cmd, daw, sel, opts) {
        opts = opts || {};
        var rev = daw ? daw.revision : undefined;
        var items = selectedItems(daw, sel);
        var clips = items.map(function (it) { return it.clip; });
        var one = clips.length === 1 ? clips[0] : null;
        var t = sel ? sel.track : 0;
        var group = groupRequest(cmd, daw, sel, items, opts);
        if (group) return group;
        var needOne = ['split', 'move', 'resize', 'resize_start', 'delete', 'duplicate', 'transpose'];
        if (needOne.indexOf(cmd) >= 0 && !one) return { error: tx('studio_model.seleziona_un_clip') };
        var toMerge = cmd === 'merge' ? mergeTargets(daw, sel) : [];
        if (cmd === 'merge' && toMerge.length < 2) return { error: tx('studio_model.niente_da_unire') };
        function body(extra) {
            var b = { channel: t };
            if (rev !== undefined && rev !== null) b.expected_revision = rev;
            Object.keys(extra || {}).forEach(function (k) { b[k] = extra[k]; });
            return b;
        }
        function range() { return { start_beat: sel.start_beat, end_beat: sel.end_beat }; }
        if (isAudio(t)) {
            // Stessi corpi delle richieste MIDI, su /api/audio_clips/<comando>.
            var post = function (op, extra) { return { method: 'POST', url: '/api/audio_clips/' + op, body: body(extra) }; };
            switch (cmd) {
                case 'copy':
                case 'cut': return post(cmd, one ? { clip_id: one.id } : range());
                case 'paste': return post('paste', { beat: Math.max(0, num(opts.cursorBeat, 0)) });
                case 'split': return post('split', { clip_id: one.id, split_beat: num(opts.cursorBeat, 0) });
                case 'merge': return post('merge', { clip_ids: toMerge.map(function (c) { return c.id; }) });
                case 'move': {
                    var am = { clip_id: one.id, target_start_beat: Math.max(0, num(opts.target, 0)) };
                    if (isAudio(opts.targetTrack) && opts.targetTrack !== t) am.target_channel = opts.targetTrack;
                    return post('move', am);
                }
                case 'resize': return post('resize', { clip_id: one.id, new_end_beat: num(opts.target, 0) });
                case 'resize_start': return post('resize_start', { clip_id: one.id, new_start_beat: num(opts.target, 0) });
                case 'delete':
                case 'duplicate': return post(cmd, { clip_id: one.id });
                case 'clear_range': return post('clear_range', range());
                case 'clear_track': return post('clear_track', {});
                case 'loop_from_sel': break;                 // il loop e' del brano: stessa richiesta del MIDI
                default: return { error: tx('audio.solo_per_le_note') };
            }
        }
        switch (cmd) {
            case 'copy':
            case 'cut':
                return { method: 'POST', url: '/api/daw/' + cmd, body: body(one ? { clip_id: one.id } : range()) };
            case 'paste':
                return { method: 'POST', url: '/api/daw/paste', body: body({ beat: Math.max(0, num(opts.cursorBeat, 0)) }) };
            case 'split':
                return { method: 'POST', url: '/api/daw/clip/split', body: body({ clip_id: one.id, split_beat: num(opts.cursorBeat, 0) }) };
            case 'merge':
                return { method: 'POST', url: '/api/daw/clip/merge', body: body({ clip_ids: toMerge.map(function (c) { return c.id; }) }) };
            case 'move': {
                var mv = { clip_id: one.id, target_start_beat: Math.max(0, num(opts.target, 0)) };
                // D36: trascinamento su un'altra traccia
                if (Number.isInteger(opts.targetTrack) && opts.targetTrack >= 0 && opts.targetTrack <= 15 && opts.targetTrack !== t) mv.target_channel = opts.targetTrack;
                return { method: 'POST', url: '/api/daw/clip/move', body: body(mv) };
            }
            case 'resize':
                return { method: 'POST', url: '/api/daw/clip/resize', body: body({ clip_id: one.id, new_end_beat: num(opts.target, 0) }) };
            case 'resize_start':
                return { method: 'POST', url: '/api/daw/clip/resize_start', body: body({ clip_id: one.id, new_start_beat: num(opts.target, 0) }) };
            case 'delete':
                return { method: 'POST', url: '/api/daw/clip/delete', body: body({ clip_id: one.id }) };
            case 'duplicate':
                return { method: 'POST', url: '/api/daw/clip/duplicate', body: body({ clip_id: one.id }) };
            case 'transpose':
                return { method: 'POST', url: '/api/daw/clip/transpose', body: body({ clip_id: one.id,
                    semitones: Math.max(-TRANSPOSE_MAX, Math.min(TRANSPOSE_MAX, Math.round(num(opts.semitones, 0)))) }) };
            case 'create':
                return { method: 'POST', url: '/api/daw/clip/create', body: body(range()) };
            case 'clear_range':
                return { method: 'POST', url: '/api/daw/track/' + t + '/clear_range', body: body(range()) };
            case 'duplicate_track':
                return { method: 'POST', url: '/api/daw/track/' + t + '/duplicate', body: body({
                    dest_channel: opts.dest, include_config: !!opts.includeConfig, confirm_overwrite: !!opts.confirmOverwrite }) };
            case 'clear_track':
                return { method: 'POST', url: '/api/daw/track/' + t + '/clear', body: {} };
            case 'loop_from_sel': {
                var s = one ? one.start_beat : sel.start_beat, e = one ? one.end_beat : sel.end_beat;
                return { method: 'POST', url: '/api/daw/loop_points', body: { start_beat: s, end_beat: e } };
            }
            default:
                return { error: tx('studio_model.comando_sconosciuto', { cmd: cmd }) };
        }
    }

    /* Richieste di gruppo (studio_batch.py sul server): piu' clip anche su tracce diverse, appunti di gruppo,
     * piu' tracce. Una richiesta = un gesto = un passo di annulla. null = non e' un comando di gruppo. */
    var GROUP_OPS = { copy: 1, cut: 1, duplicate: 1, delete: 1, transpose: 1 };
    function groupRequest(cmd, daw, sel, items, opts) {
        var rev = daw ? daw.revision : undefined;
        function withRev(b) { if (rev !== undefined && rev !== null) b.expected_revision = rev; return b; }
        var list = function () { return items.map(function (it) { return { track: it.track, id: it.clip.id }; }); };
        if (items.length > 1 && GROUP_OPS[cmd]) {
            var b = { op: cmd, items: list() };
            if (cmd === 'transpose') b.semitones = Math.max(-TRANSPOSE_MAX, Math.min(TRANSPOSE_MAX, Math.round(num(opts.semitones, 0))));
            return { method: 'POST', url: '/api/daw/clips/batch', body: withRev(b) };
        }
        if (cmd === 'move_group') {
            if (!items.length) return { error: tx('studio_model.seleziona_un_clip') };
            return { method: 'POST', url: '/api/daw/clips/batch', body: withRev({ op: 'move', items: list(),
                delta_beats: num(opts.deltaBeats, 0), delta_tracks: Math.round(num(opts.deltaTracks, 0)) }) };
        }
        if (cmd === 'paste' && hasClipboard(daw) && daw.clipboard.kind === 'clips') {
            var pm = pasteTrackMap(daw, daw.clipboard, sel.track);
            if (pm.error) return { error: pm.error };
            return { method: 'POST', url: '/api/daw/clips/paste', body: withRev({ track_map: pm.map, beat: Math.max(0, num(opts.cursorBeat, 0)) }) };
        }
        if (cmd === 'loop_from_sel' && items.length > 1) {
            var sp = itemsSpan(items);
            return { method: 'POST', url: '/api/daw/loop_points', body: { start_beat: sp.start, end_beat: sp.end } };
        }
        if (cmd === 'clear_tracks') {
            var tr = selTracks(sel);
            if (tr.length < 2) return { error: tx('studio_model.seleziona_piu_tracce') };
            return { method: 'POST', url: '/api/daw/tracks/clear', body: withRev({ tracks: tr.slice() }) };
        }
        return null;
    }

    // Selezione dopo una risposta riuscita: il comando dice cosa diventa selezionato.
    function selectionAfter(cmd, sel, body) {
        body = body || {};
        if (body.new_items && body.new_items.length) return clipSelOf(body.new_items, body.new_items[0].track);
        if (cmd === 'split' && body.new_clip_id) return { kind: 'clip', track: sel.track, clip_ids: [body.new_clip_id] };
        if (cmd === 'merge' && body.new_clip_id) return { kind: 'clip', track: sel.track, clip_ids: [body.new_clip_id] };
        if (cmd === 'paste' && body.new_clip_id) return { kind: 'clip', track: sel.track, clip_ids: [body.new_clip_id] };
        if (cmd === 'create' && body.clip) return { kind: 'clip', track: sel.track, clip_ids: [body.clip.id] };
        if (cmd === 'duplicate' && body.new_clip_id) return { kind: 'clip', track: sel.track, clip_ids: [body.new_clip_id] };
        if (cmd === 'delete' || (cmd === 'cut' && sel.kind === 'clip')) return { kind: 'track', track: sel.track };
        return null;
    }

    function describeSelection(daw, sel, beatsPerMeasure, bbt, beatUnit) {
        if (!sel || sel.kind === 'none') return tx('studio_model.nessuna_selezione');
        var tl = trackLabel(daw, sel.track);
        var fmt = function (b) { return bbt ? bbt(b, beatsPerMeasure, beatUnit).text : String(b); };
        if (sel.kind === 'track' && selTracks(sel).length > 1) return tx('studio_model.sel_tracce', { count: selTracks(sel).length });
        if (sel.kind === 'track') return tx('studio_model.sel_traccia', { n: sel.track + 1, name: tl });
        if (sel.kind === 'range') return tx('studio_model.sel_intervallo', { from: fmt(sel.start_beat), to: fmt(sel.end_beat), n: sel.track + 1 });
        if (sel.kind === 'clip') {
            var its = selectedItems(daw, sel), clips = its.map(function (it) { return it.clip; });
            if (spansTracks(its)) {
                var rows = {};
                its.forEach(function (it) { rows[it.track] = 1; });
                return tx('studio_model.sel_clips_tracce', { count: clips.length, tracks: Object.keys(rows).length });
            }
            if (clips.length === 1) return tx('studio_model.sel_clip', { name: clips[0].name || tx('studio_model.clip_id', { id: clips[0].id }), n: sel.track + 1 });
            return tx('studio_model.sel_clips', { count: clips.length, n: sel.track + 1 });
        }
        return tx('studio_model.selezione', { kind: sel.kind });
    }

    // Selezione clip con tocco: tocco semplice = solo quel clip; in modalita' "aggiungi" alterna la clip, anche
    // su un'altra traccia (la traccia attiva diventa quella toccata).
    function toggleClipSelection(sel, track, id, additive) {
        if (!additive || !sel || sel.kind !== 'clip') return { kind: 'clip', track: track, clip_ids: [id] };
        var items = selItems(sel).slice(), at = -1;
        for (var i = 0; i < items.length; i++) if (items[i].track === track && items[i].id === id) { at = i; break; }
        if (at >= 0) items.splice(at, 1); else items.push({ track: track, id: id });
        if (!items.length) return { kind: 'track', track: track };
        var anchor = track;
        if (at >= 0) anchor = items.some(function (it) { return it.track === sel.track; }) ? sel.track : items[items.length - 1].track;
        return clipSelOf(items, anchor);
    }

    // Selezione di tracce: tocco semplice = quella sola; in modalita' "aggiungi" la alterna. Togliere l'ultima = nessuna.
    function toggleTrackSelection(sel, t, additive) {
        if (!additive || !sel || sel.kind !== 'track') return { kind: 'track', track: t };
        var tracks = selTracks(sel).slice(), at = tracks.indexOf(t);
        if (at >= 0) tracks.splice(at, 1); else tracks.push(t);
        if (!tracks.length) return { kind: 'none' };
        tracks.sort(function (a, b) { return a - b; });
        var anchor = at >= 0 ? (tracks.indexOf(sel.track) >= 0 ? sel.track : tracks[0]) : t;
        return tracks.length > 1 ? { kind: 'track', track: anchor, tracks: tracks } : { kind: 'track', track: tracks[0] };
    }

    /* Il pannello del batterista segue il Play: con selezionata una sola clip batterista, se la posizione `beat`
     * e' dentro un'altra clip batterista della stessa traccia -> la nuova selezione (quella clip); altrimenti null
     * (fra due clip, o fuori, resta quella di prima). */
    function drumFollowSelection(daw, sel, beat) {
        if (!sel || sel.kind !== 'clip' || sel.items || !sel.clip_ids || sel.clip_ids.length !== 1) return null;
        var cur = findClip(daw, sel.track, sel.clip_ids[0]);
        if (!cur || !cur.drums || !(beat >= 0)) return null;
        if (beat >= cur.start_beat && beat < cur.end_beat) return null;
        var list = clipsOf(daw, sel.track);
        for (var i = 0; i < list.length; i++) {
            var c = list[i];
            if (c.drums && c.id !== cur.id && beat >= c.start_beat && beat < c.end_beat) {
                return { kind: 'clip', track: sel.track, clip_ids: [c.id] };
            }
        }
        return null;
    }

    // La clip e' nella selezione (anche su piu' tracce)?
    function isClipSelected(sel, track, id) {
        if (!sel || sel.kind !== 'clip') return false;
        if (!sel.items) return sel.track === track && (sel.clip_ids || []).indexOf(id) >= 0;
        for (var i = 0; i < sel.items.length; i++) if (sel.items[i].track === track && sel.items[i].id === id) return true;
        return false;
    }

    // Pannelli ridimensionabili. head = intestazioni tracce (px), inspW = dettagli a destra (px, al massimo
    // maxFrac della zona di lavoro), inspH = dettagli in basso (% dell'altezza della zona di lavoro).
    var PANEL_LIMITS = {
        head: { min: 160, max: 360 },
        inspW: { min: 260, max: 900, maxFrac: 0.6 },
        inspH: { min: 25, max: 80 }
    };
    var LANE_MIN_W = 120;

    function clampPanel(kind, value, avail) {
        var lim = PANEL_LIMITS[kind];
        var v = Number(value);
        if (!lim || !isFinite(v)) return null;
        var max = lim.max;
        if (lim.maxFrac && avail > 0) max = Math.max(lim.min, Math.min(max, Math.floor(avail * lim.maxFrac)));
        return Math.round(Math.max(lim.min, Math.min(max, v)));
    }

    // Larghezza delle corsie davvero visibile: tolte le intestazioni a sinistra e, se i dettagli coprono la
    // timeline di lato (cassetto sopra le corsie), la parte coperta. Il foglio in basso e i dettagli affiancati
    // (schermi larghi) non coprono in larghezza. Rettangoli come getBoundingClientRect.
    function visibleLaneWidth(clientW, headW, scrollRect, inspRect) {
        var w = clientW - headW;
        if (scrollRect && inspRect && inspRect.width > 0 && inspRect.left > scrollRect.left + headW && inspRect.top < scrollRect.bottom) {
            w -= Math.max(0, scrollRect.left + clientW - inspRect.left);
        }
        return Math.max(LANE_MIN_W, Math.round(w));
    }

    return {
        PANEL_LIMITS: PANEL_LIMITS,
        clampPanel: clampPanel,
        visibleLaneWidth: visibleLaneWidth,
        AUDIO_BASE: AUDIO_BASE,
        ROWS: ROWS,
        isAudio: isAudio,
        audioTrack: audioTrack,
        MIN_CLIP_BEATS: MIN_CLIP_BEATS,
        SPLIT_MARGIN: SPLIT_MARGIN,
        TRANSPOSE_MAX: TRANSPOSE_MAX,
        ZOOM_LEVELS: ZOOM_LEVELS,
        DEFAULT_ZOOM: DEFAULT_ZOOM,
        TRACK_SIZES: TRACK_SIZES,
        TRACK_SIZE_ORDER: TRACK_SIZE_ORDER,
        TRACK_PALETTE: TRACK_PALETTE,
        COMMANDS: COMMANDS,
        snapBeat: snapBeat,
        beatToX: beatToX,
        xToBeat: xToBeat,
        zoomStep: zoomStep,
        nextTrackSize: nextTrackSize,
        trackGeometry: trackGeometry,
        clampZoomY: clampZoomY,
        clipsOf: clipsOf,
        firstNoteFrom: firstNoteFrom,
        findClip: findClip,
        positionBeats: positionBeats,
        timelineBeats: timelineBeats,
        layoutClips: layoutClips,
        rulerTicks: rulerTicks,
        normalizeRange: normalizeRange,
        dragMove: dragMove,
        dragResize: dragResize,
        dragResizeStart: dragResizeStart,
        loopEdgeAt: loopEdgeAt,
        dragLoopEdge: dragLoopEdge,
        selectedClips: selectedClips,
        drumFollowSelection: drumFollowSelection,
        splitPointOk: splitPointOk,
        mergeTargets: mergeTargets,
        hasClipboard: hasClipboard,
        trackLabel: trackLabel,
        commandStates: commandStates,
        buildRequest: buildRequest,
        selectionAfter: selectionAfter,
        describeSelection: describeSelection,
        toggleClipSelection: toggleClipSelection,
        toggleTrackSelection: toggleTrackSelection,
        isClipSelected: isClipSelected,
        selItems: selItems,
        selTracks: selTracks,
        selectedItems: selectedItems,
        spansTracks: spansTracks,
        pasteTrackMap: pasteTrackMap,
        clipSelOf: clipSelOf
    };
});
