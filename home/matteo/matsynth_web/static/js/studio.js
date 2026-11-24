/* MatSynth - studio.js (fase ui-studio)
 * Vista Studio: trasporto unico, tracce (arm/mute/solo), timeline con clip e intervalli, barra contestuale,
 * inspector a scomparsa Clip | Traccia | Suono, intestazioni traccia come mini strip. Logica pura in studio_model.js.
 *
 * Regole (contracts.md 2.6, 6.4-6.8, 9; piano sez. 10):
 *  - Le modifiche sono SERIALIZZATE: una sola richiesta di editing in volo; durante l'attesa i comandi sono
 *    disabilitati. Ogni richiesta porta `expected_revision`; 409 REVISION_CONFLICT = rilettura dello stato,
 *    nessuna ripetizione automatica. Timeout = "Esito non confermato" (si rilegge lo stato, non si ripete).
 *  - Nessun "ultimo clip": ogni comando usa la selezione esplicita (state.selection); senza selezione il
 *    pulsante e' disattivato e il tocco mostra la motivazione.
 *  - Leggero per il Pi/tablet: clip come <div> ricostruiti solo quando cambia la loro firma; righello e mappa
 *    densita' su canvas grandi quanto la parte visibile, ridisegnati su scroll/zoom/dati via rAF; densita'
 *    riletta solo al cambio di revisione (debounce 150 ms) e solo con la vista visibile; nessun timer periodico.
 *  - Trascinamento: anteprima locale (transform), UNA richiesta al rilascio (un livello di undo). */
(function (root) {
    'use strict';
    var MS = root.MatSynth = root.MatSynth || {};
    var doc = root.document;
    var api = MS.api, state = MS.state, units = MS.units, model = MS.studioModel, shell = MS.shell;
    if (!api || !state || !units || !model) return;

    var HEAD_W = 236;          // larghezza intestazione traccia (px), impostata nel CSS --st-head da studio.js (headWidth)
    var ROW_H = 64;            // altezza corsia (px), uguale al CSS --st-row
    var DRAG_PX = 6;           // soglia oltre la quale un tocco diventa trascinamento
    var DENSITY_DEBOUNCE = 150;

    var el = {};
    var ui = {
        ppb: state.getPref('studio.zoom', model.DEFAULT_ZOOM),
        snap: state.getPref('studio.snap', 0.25),
        tool: 'select',
        multi: false,
        follow: state.getPref('studio.follow', true) !== false,
        returnToStart: state.getPref('studio.returnToStart', true) !== false,
        tab: 'clip',
        inspector: false,
        cursorBeat: null,
        busy: false,
        totalBeats: 64,
        rowSizes: Array(16).fill('medium'),
        hiddenTracks: Array(16).fill(false),
        rowSig: [],
        drag: null,
        rafPending: false,
        density: null,
        densityRev: null,
        densityTimer: null,
        densityInFlight: false,
        lastDawSeq: 0,
        partPanel: null,
        partPanelTrack: null,
        ccTimers: {},
        ledTimers: {},
        reasonTimer: null
    };
    if (model.ZOOM_LEVELS.indexOf(ui.ppb) < 0) ui.ppb = model.DEFAULT_ZOOM;

    function $(id) { return doc.getElementById(id); }
    function setText(node, text) { if (node && node.textContent !== text) node.textContent = text; }
    function daw() { return state.get('daw') || {}; }
    function sel() { return state.get('selection') || { kind: 'none' }; }
    function transport() { return state.get('transport') || {}; }
    function isActive() { var t = transport(); return !!(t.is_playing || t.is_recording); }
    function visible() {
        var v = $('view-studio');
        return !!(v && !v.hidden);
    }

    function renderHiddenTracks() {
        var hidden = [];
        for (var t = 0; t < 16; t++) if (ui.hiddenTracks[t]) hidden.push(t);
        el.hiddenBar.hidden = hidden.length === 0;
        el.hiddenTracks.innerHTML = '';
        hidden.forEach(function (t) {
            var button = doc.createElement('button');
            button.type = 'button';
            button.className = 'st-btn st-hidden-track';
            button.setAttribute('data-st-show-track', String(t));
            button.setAttribute('aria-label', 'Mostra traccia ' + (t + 1) + ', ' + model.trackLabel(daw(), t));
            button.textContent = String(t + 1);
            el.hiddenTracks.appendChild(button);
        });
        el.hiddenTracks.dispatchEvent(new root.Event('st:overflow'));
    }

    function cycleTrackSize(t) {
        ui.rowSizes[t] = model.nextTrackSize(ui.rowSizes[t]);
        renderAll();
    }

    function hideTrack(t) {
        var layout = trackLayout();
        if (layout.totalHeight <= layout.heights[t]) {
            showReason('Deve restare visibile almeno una traccia');
            return;
        }
        ui.hiddenTracks[t] = true;
        var s = sel();
        if (s.kind !== 'none' && s.track === t) state.clearSelection();
        renderAll();
    }

    function showTrack(t) {
        ui.hiddenTracks[t] = false;
        renderAll();
    }

    function showAllTracks() {
        ui.hiddenTracks.fill(false);
        renderAll();
    }
    function toast(msg, kind) { if (shell && shell.toast) shell.toast(msg, kind); }
    // Posizione dall'orologio di state.js: avanza a ogni fotogramma tra i tick del server.
    function posSec() { return state.clockNow ? state.clockNow() : transport().position; }
    function posBeat() { return model.positionBeats(daw(), posSec()); }
    function cursorOrPlayhead() { return ui.cursorBeat !== null ? ui.cursorBeat : posBeat(); }
    function fmtBeat(b) { return units.beatsToBBT(b, daw().beats_per_measure || 4).text; }
    function trackLayout() { return model.trackGeometry(ui.rowSizes, ui.hiddenTracks); }

    // Sorgente e suono nell'intestazione (stessi dati del mixer di Suona): "Pi · Grand Piano", "Tastiera", alias.
    function headSound(t) {
        var pp = MS.partPanel;
        var part = state.getPart ? state.getPart(t) : null;
        if (!part || !pp) return { src: '', snd: '', kind: 'pi' };
        var d = part.destination || {};
        var inAlias = part.input ? part.input.device_alias : null;
        var kind = d.kind !== 'external' ? 'pi' : (inAlias && d.device_alias === inAlias ? 'keyboard' : 'external');
        var src = kind === 'pi' ? 'Pi' : kind === 'keyboard' ? 'Tastiera' : (d.device_alias || 'Esterno');
        var snd = pp.soundTitle(part, pp.instruments && pp.instruments.loaded ? pp.instruments.list : null).name;
        return { src: src, snd: snd, kind: kind };
    }
    function renderHeadSound(head, t) {
        var hs = headSound(t);
        var srcEl = head.querySelector('.st-head-src');
        setText(srcEl, hs.src);
        if (srcEl.getAttribute('data-src') !== hs.kind) srcEl.setAttribute('data-src', hs.kind);
        setText(head.querySelector('.st-head-snd'), hs.kind === 'keyboard' ? '' : hs.snd);
        var vol = head.querySelector('.st-head-vol');
        if (doc.activeElement !== vol && !ui.ccTimers[t]) {
            var p = state.getPart ? state.getPart(t) : null;
            var v = String(p && p.cc && p.cc[7] !== undefined ? p.cc[7] : 100);
            if (vol.value !== v) vol.value = v;
        }
    }
    // Larghezza intestazione: piu' stretta sul telefono (corsie piu' larghe).
    function headWidth() { return root.matchMedia && root.matchMedia('(max-width: 767px)').matches ? 200 : 236; }

    function showReason(text) {
        setText(el.reason, text || '');
        clearTimeout(ui.reasonTimer);
        if (text) ui.reasonTimer = setTimeout(function () { setText(el.reason, ''); }, 4000);
    }

    /* ── Rete: comandi serializzati ─────────────────────────────────── */
    function errorText(r) {
        if (r.unknown_outcome) return 'Esito non confermato: controlla lo stato prima di ripetere';
        var e = r.error || {};
        if (e.code === 'REVISION_CONFLICT') return 'Il progetto e\' cambiato: stato riletto, ripeti il comando';
        if (e.code === 'TRANSPORT_ACTIVE') return 'Ferma Play/Record prima di modificare';
        if (e.code === 'RECORDING_ACTIVE') return 'Non disponibile durante il Record';
        if (e.code === 'EMPTY_CLIPBOARD') return 'Appunti vuoti';
        return e.message || 'Operazione non riuscita';
    }

    function refreshState() {
        return api.request('GET', '/api/daw/state').then(function (r) {
            if (r.ok && r.body && r.body.data) state.ingestDawState(r.body.data);
        });
    }

    // Una sola modifica alla volta. `after(body)` riceve il corpo della risposta riuscita.
    function edit(req, label, after) {
        if (ui.busy) { showReason('Attendi la risposta del comando precedente'); return Promise.resolve(null); }
        if (req.error) { showReason(req.error); return Promise.resolve(null); }
        ui.busy = true;
        var seq = ui.lastDawSeq;
        renderCommands();
        return api.request(req.method, req.url, req.body).then(function (r) {
            ui.busy = false;
            if (r.ok) {
                if (after) after(r.body || {});
                if (label) toast(label, 'ok');
                // daw_state_update arriva di norma prima della risposta; se manca, rileggo una volta.
                if (ui.lastDawSeq === seq) refreshState();
            } else {
                toast(errorText(r), 'error');
                if (r.unknown_outcome || (r.error && r.error.code === 'REVISION_CONFLICT')) refreshState();
            }
            renderCommands();
            return r;
        });
    }

    // Comandi senza revisione (trasporto, arm/mute/solo, BPM...): non bloccano l'editing ma un pulsante
    // resta occupato finche' non arriva la risposta.
    function simple(btn, promise, onOk) {
        if (btn) { btn.disabled = true; btn.classList.add('is-busy'); }
        return promise.then(function (r) {
            if (btn) { btn.disabled = false; btn.classList.remove('is-busy'); }
            if (r.ok) { if (onOk) onOk(r.body || {}); }
            else toast(errorText(r), 'error');
            renderTransport();
            return r;
        });
    }

    function transportCmd(cmd, extra, btn) {
        var payload = { cmd: cmd };
        Object.keys(extra || {}).forEach(function (k) { payload[k] = extra[k]; });
        var fallback = {
            play_start: '/api/daw/play/start', play_stop: '/api/daw/play/stop', record_start: '/api/daw/record/start',
            record_stop: '/api/daw/record/stop', stop_all: '/api/daw/stop_all', rewind: '/api/daw/rewind',
            undo: '/api/daw/undo', redo: '/api/daw/redo', toggle_loop: '/api/daw/loop/toggle', seek_beat: '/api/daw/seek_beat'
        }[cmd];
        var body = {};
        Object.keys(extra || {}).forEach(function (k) { body[k] = extra[k]; });
        return simple(btn, api.command('transport_cmd', payload, { method: 'POST', url: fallback, body: body }));
    }

    /* ── Costruzione DOM (una volta) ─────────────────────────────────── */
    function buildRows() {
        var frag = doc.createDocumentFragment();
        for (var t = 0; t < 16; t++) {
            var row = doc.createElement('div');
            row.className = 'st-row';
            row.setAttribute('data-track', t);
            row.innerHTML =
                '<div class="st-head" data-st-head="' + t + '">' +
                '<span class="st-head-color"></span>' +
                '<div class="st-head-main">' +
                '<button type="button" class="st-head-name" data-st-select-track="' + t + '"><span class="st-head-num">' + (t + 1) + '</span><span class="st-led" aria-hidden="true"></span><span class="st-head-label"></span></button>' +
                '<button type="button" class="st-head-sound" data-st-sound-track="' + t + '" title="Suono della traccia: tocca per cambiarlo"><span class="st-head-src"></span><span class="st-head-snd"></span></button>' +
                '<input type="range" class="st-head-vol pp-range" min="0" max="127" value="100" data-st-vol="' + t + '" aria-label="Volume traccia ' + (t + 1) + '">' +
                '</div>' +
                '<div class="st-head-btns">' +
                '<button type="button" class="st-mini st-arm" data-st-flag="arm" data-t="' + t + '" aria-pressed="false" aria-label="Arma traccia ' + (t + 1) + '">R</button>' +
                '<button type="button" class="st-mini st-mute" data-st-flag="mute" data-t="' + t + '" aria-pressed="false" aria-label="Muto traccia ' + (t + 1) + '">M</button>' +
                '<button type="button" class="st-mini st-solo" data-st-flag="solo" data-t="' + t + '" aria-pressed="false" aria-label="Solo traccia ' + (t + 1) + '">S</button>' +
                '</div></div>' +
                '<div class="st-lane" data-st-lane="' + t + '"><div class="st-range" hidden></div></div>';
            frag.appendChild(row);
        }
        el.rows.appendChild(frag);
        el.rowEls = el.rows.querySelectorAll('.st-row');
    }

    function buildSwatches() {
        var html = '';
        model.TRACK_PALETTE.forEach(function (c, i) {
            html += '<button type="button" class="st-swatch" data-st-color="' + i + '" style="background:' + c + '" aria-label="Colore ' + (i + 1) + '" aria-pressed="false"></button>';
        });
        el.swatches.innerHTML = html;
    }

    /* ── Render ──────────────────────────────────────────────────────── */
    function trackColor(d, t) {
        var idx = d.track_colors && d.track_colors[t] !== undefined ? d.track_colors[t] : t;
        return model.TRACK_PALETTE[((idx % 16) + 16) % 16];
    }
    function flag(d, key, t) { return !!(d[key] && (d[key][t] || d[key][String(t)])); }

    function renderTracks() {
        var d = daw(), s = sel();
        var width = Math.ceil(ui.totalBeats * ui.ppb);
        var geometry = trackLayout();
        el.content.style.width = (HEAD_W + width) + 'px';
        el.content.style.setProperty('--st-beat', ui.ppb + 'px');
        el.content.style.setProperty('--st-measure', (ui.ppb * (d.beats_per_measure || 4)) + 'px');
        for (var t = 0; t < 16; t++) {
            var row = el.rowEls[t];
            var rowHeight = geometry.heights[t];
            row.hidden = ui.hiddenTracks[t];
            row.style.height = rowHeight + 'px';
            if (row.getAttribute('data-size') !== ui.rowSizes[t]) row.setAttribute('data-size', ui.rowSizes[t]);   // CSS: suono/volume per altezza
            var color = trackColor(d, t);
            var head = row.firstChild;
            head.firstChild.style.background = color;
            setText(head.querySelector('.st-head-label'), model.trackLabel(d, t));
            renderHeadSound(head, t);
            ['arm:armed', 'mute:muted', 'solo:solo'].forEach(function (pair) {
                var p = pair.split(':');
                var b = head.querySelector('[data-st-flag="' + p[0] + '"]');
                var on = flag(d, p[1], t);
                if (b.getAttribute('aria-pressed') !== String(on)) b.setAttribute('aria-pressed', String(on));
            });
            row.classList.toggle('is-selected', s.kind !== 'none' && s.track === t);
            var lane = row.lastChild;
            lane.style.width = width + 'px';
            lane.style.height = rowHeight + 'px';
            var clips = model.clipsOf(d, t);
            var sig = ui.ppb + '|' + rowHeight + '|' + color + '|' + JSON.stringify(clips);
            if (ui.rowSig[t] !== sig) {
                ui.rowSig[t] = sig;
                renderClips(lane, t, clips, color, rowHeight);
            }
            var selIds = s.kind === 'clip' && s.track === t ? s.clip_ids : [];
            var nodes = lane.querySelectorAll('.st-clip');
            for (var i = 0; i < nodes.length; i++) {
                var on = selIds.indexOf(Number(nodes[i].getAttribute('data-clip'))) >= 0;
                nodes[i].classList.toggle('is-selected', on);
                nodes[i].setAttribute('aria-pressed', String(on));
            }
            var rg = lane.firstChild;
            var showRange = s.kind === 'range' && s.track === t;
            rg.hidden = !showRange;
            if (showRange) {
                rg.style.left = model.beatToX(s.start_beat, ui.ppb) + 'px';
                rg.style.width = Math.max(2, model.beatToX(s.end_beat - s.start_beat, ui.ppb)) + 'px';
            }
        }
        renderHiddenTracks();
    }

    // Rettangolo di un clip dentro la sua corsia: lo usano sia i <div> sia il disegno della densita',
    // cosi' le note non possono uscire dal clip (stesso calcolo, un solo posto).
    function clipRect(it, rowHeight) {
        var c = it.clip;
        var h = (rowHeight - 6) / it.lanes;
        return {
            x: model.beatToX(c.start_beat, ui.ppb),
            w: Math.max(6, model.beatToX(c.end_beat - c.start_beat, ui.ppb)),
            y: 3 + it.lane * h,
            h: Math.max(10, h - 2)
        };
    }

    function renderClips(lane, t, clips, color, rowHeight) {
        var old = lane.querySelectorAll('.st-clip');
        for (var i = 0; i < old.length; i++) lane.removeChild(old[i]);
        var frag = doc.createDocumentFragment();
        model.layoutClips(clips).forEach(function (it) {
            var c = it.clip;
            var div = doc.createElement('div');
            div.className = 'st-clip';
            div.setAttribute('data-clip', c.id);
            div.setAttribute('data-t', t);
            div.setAttribute('role', 'button');
            div.setAttribute('tabindex', '0');
            div.setAttribute('aria-pressed', 'false');
            div.setAttribute('aria-label', (c.name || 'Clip ' + c.id) + ', da ' + fmtBeat(c.start_beat) + ' a ' + fmtBeat(c.end_beat));
            var g = clipRect(it, rowHeight);
            div.style.left = g.x + 'px';
            div.style.width = g.w + 'px';
            div.style.top = g.y + 'px';
            div.style.height = g.h + 'px';
            div.style.borderColor = color;
            div.style.setProperty('--st-clip-color', color);
            div.innerHTML = '<span class="st-clip-name"></span><span class="st-clip-handle" data-st-handle="1" aria-hidden="true"></span>';
            div.firstChild.textContent = c.name || ('Clip ' + c.id);
            frag.appendChild(div);
        });
        lane.appendChild(frag);
    }

    function renderPlayhead() {
        navPlayhead();
        var x = model.beatToX(posBeat(), ui.ppb);
        el.playhead.style.transform = 'translateX(' + (HEAD_W + x) + 'px)';
        var sl = el.scroll.scrollLeft;
        el.rulerPlayhead.style.transform = 'translateX(' + (x - sl) + 'px)';
        if (ui.cursorBeat !== null) {
            el.cursor.hidden = false;
            el.cursor.style.transform = 'translateX(' + (HEAD_W + model.beatToX(ui.cursorBeat, ui.ppb)) + 'px)';
        } else el.cursor.hidden = true;
        var t = transport();
        if (ui.follow && t.is_playing && !ui.drag) {
            var viewW = el.scroll.clientWidth - HEAD_W;
            if (x < sl || x > sl + viewW - 24) el.scroll.scrollLeft = Math.max(0, x - 24);
        }
    }

    function renderTransport() {
        var t = transport(), d = daw();
        var b = posBeat();
        setText(el.bbt, units.beatsToBBT(b, t.beats_per_measure || d.beats_per_measure || 4).text);
        setText(el.time, units.formatTime(posSec()));
        var playing = !!t.is_playing, rec = !!t.is_recording;
        el.play.classList.toggle('is-on', playing && !rec);
        el.record.classList.toggle('is-on', rec);
        setText(el.play.querySelector('.st-btn-label'), playing && !rec ? 'Pausa' : 'Play');
        var icon = el.play.querySelector('i');
        if (icon) icon.className = playing && !rec ? 'fas fa-pause' : 'fas fa-play';
        el.play.setAttribute('aria-label', playing && !rec ? 'Pausa' : 'Play');
        el.play.disabled = rec;                                   // in Record c'e' solo Stop (piano: niente pausa)
        el.record.disabled = playing && !rec;
        var counting = !!d.is_counting_in;
        el.record.classList.toggle('is-counting', counting);
        el.record.setAttribute('aria-label', counting ? 'Annulla il preconteggio' : rec ? 'Ferma la registrazione' : 'Record' + (countIn() ? ' con preconteggio di ' + countIn() + ' battiti' : ''));
        var tgt = rec || counting ? null : recTarget();
        setText(el.record.querySelector('.st-btn-label'), counting ? 'Preconteggio…' : tgt === null ? 'Rec' : 'Rec P' + (tgt + 1));
        var ci = $('st-rec-ci');
        ci.hidden = !countIn() || counting || rec;
        setText(ci, String(countIn()));
        if (counting) el.play.disabled = true;
        el.undo.disabled = playing || rec || !d.can_undo || ui.busy;
        el.redo.disabled = playing || rec || !d.can_redo || ui.busy;
        el.bpm.disabled = playing || rec;
        el.meter.disabled = playing || rec;
        el.click.setAttribute('aria-pressed', String(!!d.metronome_enabled));
        el.loop.setAttribute('aria-pressed', String(!!d.loop_enabled));
        if (doc.activeElement !== el.bpm && d.bpm && String(Math.round(d.bpm)) !== el.bpm.value) el.bpm.value = String(Math.round(d.bpm));
        if (d.beats_per_measure && el.meter.value !== String(d.beats_per_measure)) el.meter.value = String(d.beats_per_measure);
        setText(el.tempoBpm, String(Math.round(d.bpm || 120)));
        setText(el.tempoMeter, (d.beats_per_measure || 4) + '/4');
        el.tempoBtn.disabled = playing || rec;
        renderPlayhead();
    }

    function renderCommands() {
        var states = model.commandStates({ daw: daw(), sel: sel(), transport: transport(), busy: ui.busy, cursorBeat: cursorOrPlayhead() });
        var btns = el.root.querySelectorAll('[data-st-op]');
        for (var i = 0; i < btns.length; i++) {
            var op = btns[i].getAttribute('data-st-op');
            var st = states[op];
            if (!st) {
                if (op === 'clear_all') st = { enabled: !ui.busy && !transport().is_recording, reason: transport().is_recording ? 'Non disponibile durante il Record' : 'Attendi' };
                else st = { enabled: !ui.busy, reason: 'Attendi la risposta del comando precedente' };
            }
            btns[i].setAttribute('aria-disabled', String(!st.enabled));
            btns[i].title = st.enabled ? '' : st.reason;
            btns[i].setAttribute('data-reason', st.reason);
        }
        var s = sel();
        var kind = selKind(s);
        if (kind === null) ui.ctxOpen = false;
        if (Number.isInteger(s.track)) {
            var fb = el.selbar.querySelectorAll('[data-st-cmd="track-flag"]');
            for (var f = 0; f < fb.length; f++) {
                var fk = { arm: 'armed', mute: 'muted', solo: 'solo' }[fb[f].getAttribute('data-flag')];
                fb[f].setAttribute('aria-pressed', String(flag(daw(), fk, s.track)));
            }
        }
        el.selbar.hidden = kind === null || !ui.ctxOpen;          // menu contestuale: si apre col dito (openCtx)
        if (kind !== null && el.selbar.getAttribute('data-kind') !== kind) {
            el.selbar.setAttribute('data-kind', kind);
            var items = el.selbar.querySelectorAll('[data-for]');
            for (var k = 0; k < items.length; k++) items[k].hidden = items[k].getAttribute('data-for').split(' ').indexOf(kind) < 0;
            var groups = el.selbar.querySelectorAll('.st-cmdgroup');
            for (var g = 0; g < groups.length; g++) {
                if (groups[g].hasAttribute('data-for')) continue;
                groups[g].hidden = !groups[g].querySelector('[data-for]:not([hidden])');
            }
        }
        setText(el.selText, model.describeSelection(daw(), s, daw().beats_per_measure || 4, units.beatsToBBT));
        setText(el.cursorText, 'Cursore ' + fmtBeat(cursorOrPlayhead()) + (ui.cursorBeat === null ? ' (posizione)' : ''));
        el.undo.disabled = isActive() || !daw().can_undo || ui.busy;
        el.redo.disabled = isActive() || !daw().can_redo || ui.busy;
    }

    // Tipo di selezione per la barra flottante: one | many | range | track | null (niente selezione).
    function selKind(s) {
        if (!s || s.kind === 'none') return null;
        if (s.kind === 'clip') return (s.clip_ids || []).length > 1 ? 'many' : 'one';
        if (s.kind === 'range') return 'range';
        return 'track';
    }

    function renderEmpty() {
        var d = daw();
        var any = false;
        for (var t = 0; t < 16 && !any; t++) any = flag(d, 'has_data', t) || model.clipsOf(d, t).length > 0;
        if (any) ui.emptyDismissed = false;          // il brano ha qualcosa: al prossimo brano vuoto l'avviso torna
        el.empty.hidden = any || !!transport().is_recording || !!ui.emptyDismissed;
    }
    // L'avviso "Il brano è vuoto" sparisce con un tocco fuori; torna con un nuovo progetto.
    function showEmptyHint() { ui.emptyDismissed = false; if (el.root) renderEmpty(); }

    /* ── Popover (tempo, altre opzioni, quantizza): uno alla volta, chiusi da Esc o da un tocco fuori ── */
    var POPS = { tempo: 'st-tempo-btn', more: 'st-more-btn', quant: 'st-quant-btn' };
    function openPop(name, force) {
        var pop = el[name], btn = $(POPS[name]);
        var open = force === undefined ? pop.hidden : !!force;
        Object.keys(POPS).forEach(function (n) {
            if (n !== name && !el[n].hidden) { el[n].hidden = true; $(POPS[n]).setAttribute('aria-expanded', 'false'); }
        });
        pop.hidden = !open;
        btn.setAttribute('aria-expanded', String(open));
        if (open) {
            // Sotto il pulsante, sempre dentro lo schermo (position: fixed; il tempo vive nella barra in alto).
            var r = btn.getBoundingClientRect(), bw = pop.offsetWidth, bh = pop.offsetHeight;
            var vw = root.innerWidth || doc.documentElement.clientWidth, vh = root.innerHeight || doc.documentElement.clientHeight;
            pop.style.left = Math.max(8, Math.min(r.left, vw - bw - 8)) + 'px';
            pop.style.top = Math.max(8, Math.min(r.bottom + 6, vh - bh - 8)) + 'px';
            var f = pop.querySelector('input, select, button');
            if (f && !(root.matchMedia && root.matchMedia('(pointer: coarse)').matches)) f.focus();
        }
        return open;
    }
    function closePops() { Object.keys(POPS).forEach(function (n) { if (!el[n].hidden) openPop(n, false); }); }

    /* ── Inspector a scomparsa ── */
    function setInspector(open) {
        ui.inspector = !!open;
        state.setPref('studio.inspector', ui.inspector);
        el.inspector.hidden = !ui.inspector;
        el.root.classList.toggle('has-inspector', ui.inspector);
        $('st-insp-btn').setAttribute('aria-pressed', String(ui.inspector));
        if (ui.inspector) {
            var k = selKind(sel());
            if (k === 'track' && ui.tab === 'clip') setTab('track'); else renderInspector();
        }
        scheduleCanvas();
    }

    function renderInspector() {
        var d = daw(), s = sel();
        var clips = model.selectedClips(d, s);
        var one = clips.length === 1 ? clips[0] : null;
        el.clipEmpty.hidden = !!one;
        el.clipForm.hidden = !one;
        if (clips.length > 1) setText(el.clipEmpty, clips.length + ' clip selezionati: puoi unirli con Unisci.');
        else setText(el.clipEmpty, 'Tocca un clip per selezionarlo. Trascina un clip selezionato per spostarlo, la maniglia a destra per cambiarne la fine.');
        if (one) {
            setText(el.clipName, one.name || ('Clip ' + one.id));
            setText(el.clipId, String(one.id));
            setText(el.clipSpan, fmtBeat(one.start_beat) + ' – ' + fmtBeat(one.end_beat));
            if (doc.activeElement !== el.clipStart) el.clipStart.value = String(one.start_beat);
            if (doc.activeElement !== el.clipEnd) el.clipEnd.value = String(one.end_beat);
            el.clipStart.step = String(ui.snap > 0 ? ui.snap : 0.01);
            el.clipEnd.step = el.clipStart.step;
        }
        var hasTrack = s.kind !== 'none';
        el.trackEmpty.hidden = hasTrack;
        el.trackForm.hidden = !hasTrack;
        el.soundEmpty.hidden = hasTrack;
        if (hasTrack) {
            var size = ui.rowSizes[s.track];
            var sizeName = { compact: 'Compatta', medium: 'Media', large: 'Grande' }[size] || 'Media';
            setText(el.trackSize, 'Altezza: ' + sizeName);
            el.trackSize.setAttribute('aria-label', 'Cambia altezza traccia: ' + sizeName);
            if (doc.activeElement !== el.trackName) el.trackName.value = (d.track_names && d.track_names[s.track]) || '';
            var ci = d.track_colors && d.track_colors[s.track] !== undefined ? d.track_colors[s.track] : s.track;
            var sw = el.swatches.children;
            for (var i = 0; i < sw.length; i++) sw[i].setAttribute('aria-pressed', String(i === ci));
            var opts = '';
            for (var t = 0; t < 16; t++) {
                if (t === s.track) continue;
                opts += '<option value="' + t + '">' + (t + 1) + ' · ' + escapeHtml(model.trackLabel(d, t)) + (flag(d, 'has_data', t) ? ' (con dati)' : '') + '</option>';
            }
            var keep = el.dupDest.value;
            if (el.dupDest.getAttribute('data-sig') !== opts) {
                el.dupDest.innerHTML = opts;
                el.dupDest.setAttribute('data-sig', opts);
                if (keep && Number(keep) !== s.track) el.dupDest.value = keep;
            }
        }
        if (ui.tab === 'sound') mountSound();
    }

    function escapeHtml(s) {
        return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; });
    }

    function mountSound() {
        var s = sel();
        if (s.kind === 'none' || !MS.partPanel) return;
        if (!ui.partPanel) {
            try { ui.partPanel = MS.partPanel.mount(el.soundHost, { partId: s.track }); } catch (e) { ui.partPanel = null; return; }
            ui.partPanelTrack = s.track;
        } else if (ui.partPanelTrack !== s.track) {
            ui.partPanel.setPart(s.track);
            ui.partPanelTrack = s.track;
        }
    }

    function partVolume(t) {
        var p = state.getPart ? state.getPart(t) : null;
        var v = p && p.cc ? p.cc[7] : undefined;
        return v === undefined || v === null ? 100 : Number(v);
    }

    function renderAll() {
        if (!el.root) return;
        ui.totalBeats = model.timelineBeats(daw(), ui.cursorBeat || 0);
        renderTracks();
        renderTransport();
        renderCommands();
        renderInspector();
        renderEmpty();
        scheduleCanvas();
    }

    /* ── Canvas: righello e densita' (solo la parte visibile) ────────── */
    function scheduleCanvas() {
        if (ui.rafPending || !visible()) return;
        ui.rafPending = true;
        root.requestAnimationFrame(function () { ui.rafPending = false; drawCanvas(); });
    }

    function drawCanvas() {
        var d = daw();
        var sl = el.scroll.scrollLeft;
        var w = Math.max(1, el.scroll.clientWidth - HEAD_W);
        var dpr = Math.min(2, root.devicePixelRatio || 1);
        var from = model.xToBeat(sl, ui.ppb), to = model.xToBeat(sl + w, ui.ppb);
        // Righello
        var rc = el.rulerCanvas;
        if (rc.width !== Math.round(w * dpr)) { rc.width = Math.round(w * dpr); rc.style.width = w + 'px'; }
        rc.height = Math.round(32 * dpr);
        var g = rc.getContext('2d');
        g.setTransform(dpr, 0, 0, dpr, 0, 0);
        g.clearRect(0, 0, w, 32);
        // Loop (S6): fascia su tutta l'altezza del righello con bordi marcati; spenta = grigia.
        var ls = ui.loopDrag ? ui.loopDrag.start : d.loop_start, le = ui.loopDrag ? ui.loopDrag.end : d.loop_end;
        if (le > ls) {
            var lx = model.beatToX(ls, ui.ppb) - sl, lw = model.beatToX(le - ls, ui.ppb);
            var on = ui.loopDrag || d.loop_enabled;
            g.fillStyle = on ? 'rgba(0,212,255,0.22)' : 'rgba(154,156,176,0.14)';
            g.fillRect(lx, 0, lw, 32);
            g.fillStyle = on ? '#00d4ff' : '#6a6c80';
            g.fillRect(lx, 0, lw, 4);
            g.fillRect(lx, 0, 2, 32);
            g.fillRect(lx + lw - 2, 0, 2, 32);
        }
        g.font = '11px system-ui, sans-serif';
        model.rulerTicks(from, to + 1, ui.ppb, d.beats_per_measure || 4).forEach(function (tk) {
            var x = Math.round(model.beatToX(tk.beat, ui.ppb) - sl) + 0.5;
            g.fillStyle = tk.major ? '#9a9cb0' : '#3a3a52';
            g.fillRect(x, tk.major ? 10 : 22, 1, tk.major ? 22 : 10);
            if (tk.label) { g.fillStyle = '#e6e6ee'; g.fillText(tk.label, x + 3, 21); }
        });
        // Densita' (eventi, inclusi quelli liberi fuori dai clip)
        var dc = el.density;
        var geometry = trackLayout();
        var h = Math.max(1, geometry.totalHeight);
        // spostato con transform: cambiare `left` a ogni passo di scorrimento ricalcolava la pagina
        dc.style.transform = 'translateX(' + (HEAD_W + sl) + 'px)';
        if (dc.width !== Math.round(w * dpr) || dc.height !== Math.round(h * dpr)) {
            dc.width = Math.round(w * dpr); dc.height = Math.round(h * dpr);
            dc.style.width = w + 'px'; dc.style.height = h + 'px';
        }
        var c = dc.getContext('2d');
        c.setTransform(dpr, 0, 0, dpr, 0, 0);
        c.clearRect(0, 0, w, h);
        var dm = ui.density;
        if (dm && dm.tracks) {
            var slot = dm.slot_beats || 0.125;
            var first = Math.max(0, Math.floor(from / slot)), last = Math.ceil(to / slot);
            var recording = !!transport().is_recording;
            for (var t = 0; t < 16; t++) {
                if (ui.hiddenTracks[t]) continue;
                var arr = dm.tracks[t] || dm.tracks[String(t)];
                if (!arr) continue;
                c.fillStyle = trackColor(d, t);
                var rowHeight = geometry.heights[t];
                var y0 = geometry.tops[t];
                var clips = model.clipsOf(d, t);
                // Ogni barra e' ritagliata sul rettangolo del proprio clip (bordo escluso) e alta in proporzione:
                // nessuna nota esce dal clip, nemmeno sul primo/ultimo slot o con clip sovrapposti su piu' corsie.
                model.layoutClips(clips).forEach(function (it) {
                    var cl = it.clip;
                    if (cl.end_beat < from || cl.start_beat > to) return;
                    var r = clipRect(it, rowHeight);
                    var rx = r.x - sl + 2, ry = y0 + r.y + 2, rw = r.w - 4, rh = r.h - 4;
                    if (rw <= 0 || rh <= 0) return;
                    var room = rh > 30 ? rh - 17 : rh * 0.6;      // sopra le barre resta il nome del clip
                    c.save();
                    c.beginPath(); c.rect(rx, ry, rw, rh); c.clip();
                    c.globalAlpha = 0.9;
                    var a = Math.max(first, Math.floor(cl.start_beat / slot)), b = Math.min(last, Math.ceil(cl.end_beat / slot), arr.length);
                    for (var i = a; i < b; i++) {
                        var n = arr[i];
                        if (!n) continue;
                        var bh = Math.min(room, 3 + n * 3);
                        c.fillRect(model.beatToX(i * slot, ui.ppb) - sl, ry + rh - bh, Math.max(1, slot * ui.ppb - 0.5), bh);
                    }
                    c.restore();
                });
                if (recording) {
                    // Take in corso: ancora senza clip (nasce allo Stop). Barre tenui sul fondo della corsia.
                    c.globalAlpha = 0.4;
                    for (var j = first; j < Math.min(last, arr.length); j++) {
                        if (!arr[j]) continue;
                        var mid = (j + 0.5) * slot, covered = false;
                        for (var k = 0; k < clips.length; k++) if (mid >= clips[k].start_beat && mid < clips[k].end_beat) { covered = true; break; }
                        if (covered) continue;
                        var fh = Math.min(rowHeight - 14, 3 + arr[j] * 3);
                        c.fillRect(model.beatToX(j * slot, ui.ppb) - sl, y0 + rowHeight - 5 - fh, Math.max(1, slot * ui.ppb - 0.5), fh);
                    }
                }
            }
            c.globalAlpha = 1;
        }
        drawRecNotes(c, d, geometry, from, to, sl);
        renderPlayhead();
        renderNav();
    }

    /* ── Registrazione che si compone ───────────────────────────────────
     * Barra che cresce sulle tracce armate (un div per traccia scalato con transform a ogni fotogramma: nessun
     * ridisegno) e note in arrivo (dal campo `rec` dei tick, pochi al secondo) disegnate sul canvas. Allo Stop
     * arriva lo stato vero e tutto questo sparisce. Costo per il Pi: nessuno in piu' (le note viaggiano nel tick). */
    var REC_BASE = 1000;
    function recArmed(d, t) { var a = d.armed || {}; return !!(a[t] || a[String(t)]); }
    function renderRecGrow() {
        var d = daw(), start = d.record_start_beat;
        var on = !!transport().is_recording && typeof start === 'number';
        ui.recEls = ui.recEls || {};
        var geo = on ? trackLayout() : null;
        var x0 = on ? model.beatToX(start, ui.ppb) : 0;
        var w = on ? Math.max(0, model.beatToX(posBeat(), ui.ppb) - x0) : 0;
        for (var t = 0; t < 16; t++) {
            var show = on && recArmed(d, t) && !ui.hiddenTracks[t];
            var e = ui.recEls[t];
            if (!show) { if (e && !e.hidden) e.hidden = true; continue; }
            if (!e) {
                e = ui.recEls[t] = doc.createElement('div');
                e.className = 'st-recgrow';
                e.setAttribute('aria-hidden', 'true');
                el.content.appendChild(e);
            }
            e.hidden = false;
            var key = [x0, geo.tops[t], geo.heights[t], HEAD_W].join(',');
            if (e._key !== key) {                     // posizione e altezza: solo quando cambiano
                e._key = key;
                e.style.left = (HEAD_W + x0) + 'px';
                e.style.top = (geo.tops[t] + 3) + 'px';
                e.style.height = Math.max(4, geo.heights[t] - 6) + 'px';
                e.style.background = hexA(trackColor(d, t), 0.22);
                e.style.borderColor = trackColor(d, t);
            }
            e.style.transform = 'scaleX(' + (w / REC_BASE) + ')';
        }
    }
    function hexA(color, a) {
        var m = /^#([0-9a-f]{6})$/i.exec(color || '');
        if (!m) return 'rgba(255,82,82,' + a + ')';
        var n = parseInt(m[1], 16);
        return 'rgba(' + (n >> 16) + ',' + ((n >> 8) & 255) + ',' + (n & 255) + ',' + a + ')';
    }
    // Note registrate in arrivo: ui.recNotes[traccia] = [[inizio, fine o null, nota]]
    function ingestRecNotes(list) {
        if (!Array.isArray(list) || !list.length) return;
        ui.recNotes = ui.recNotes || {};
        list.forEach(function (r) {
            if (!Array.isArray(r) || r.length < 4) return;
            var t = r[0], beat = r[1], note = r[2], vel = r[3];
            var arr = ui.recNotes[t] = ui.recNotes[t] || [];
            if (vel > 0) arr.push([beat, null, note]);
            else for (var i = arr.length - 1; i >= 0; i--) if (arr[i][2] === note && arr[i][1] === null) { arr[i][1] = beat; break; }
        });
        scheduleCanvas();
    }
    function drawRecNotes(c, d, geometry, from, to, sl) {
        if (!ui.recNotes || !transport().is_recording) return;
        var now = posBeat();
        for (var t = 0; t < 16; t++) {
            var arr = ui.recNotes[t];
            if (!arr || !arr.length || ui.hiddenTracks[t]) continue;
            var y0 = geometry.tops[t] + 6, hh = Math.max(6, geometry.heights[t] - 12);
            c.fillStyle = trackColor(d, t);
            c.globalAlpha = 0.95;
            for (var i = 0; i < arr.length; i++) {
                var a = arr[i][0], b = arr[i][1] === null ? now : arr[i][1];
                if (b < from || a > to) continue;
                var y = y0 + hh - (Math.max(24, Math.min(96, arr[i][2])) - 24) / 72 * hh;
                c.fillRect(model.beatToX(a, ui.ppb) - sl, y - 1.5, Math.max(2, model.beatToX(b - a, ui.ppb)), 3);
            }
        }
        c.globalAlpha = 1;
    }

    /* ── Navigatore orizzontale (al posto della scrollbar nativa) ──────
     * Striscia sotto la timeline: la miniatura mostra i clip di tutte le tracce, il riquadro e' la parte visibile.
     * Si trascina il riquadro oppure si tocca un punto per centrarvi la vista: bersaglio ampio, adatto al dito. */
    var NAV = { sig: '', drag: null, m: null };

    function navMetrics() {
        var laneW = Math.max(0, el.scroll.scrollWidth - HEAD_W);
        var viewW = Math.max(1, el.scroll.clientWidth - HEAD_W);
        var total = Math.max(laneW, viewW);
        var navW = el.nav.clientWidth;
        return { total: total, viewW: viewW, navW: navW, scrollable: total > viewW + 1 };
    }

    function renderNav() {
        if (!el.nav) return;
        var m = navMetrics();
        if (!m.navW) return;
        var thumbW = m.scrollable ? Math.max(40, Math.min(m.navW, m.navW * m.viewW / m.total)) : m.navW;
        var range = m.total - m.viewW;
        var left = m.scrollable ? (m.navW - thumbW) * Math.min(1, el.scroll.scrollLeft / range) : 0;
        el.navThumb.style.width = thumbW + 'px';
        el.navThumb.style.transform = 'translateX(' + left + 'px)';
        el.nav.classList.toggle('is-static', !m.scrollable);
        el.nav.setAttribute('aria-valuenow', String(m.scrollable ? Math.round(100 * el.scroll.scrollLeft / range) : 0));
        NAV.m = m;
        navPlayhead();
        // Miniatura: ridisegnata solo se cambiano clip, colori, zoom o larghezza (non a ogni scorrimento).
        var d = daw(), parts = [m.navW, m.total, ui.ppb];
        for (var t = 0; t < 16; t++) parts.push(ui.hiddenTracks[t] ? 'h' : JSON.stringify(model.clipsOf(d, t)) + trackColor(d, t));
        var sig = parts.join('|');
        if (sig === NAV.sig) return;
        NAV.sig = sig;
        var dpr = Math.min(2, root.devicePixelRatio || 1), h = el.nav.clientHeight;
        var cv = el.navCanvas;
        cv.width = Math.round(m.navW * dpr); cv.height = Math.round(h * dpr);
        cv.style.width = m.navW + 'px'; cv.style.height = h + 'px';
        var g = cv.getContext('2d');
        g.setTransform(dpr, 0, 0, dpr, 0, 0);
        g.clearRect(0, 0, m.navW, h);
        var shown = [];
        for (var k = 0; k < 16; k++) if (!ui.hiddenTracks[k]) shown.push(k);
        var lineH = Math.max(1.5, Math.min(3, (h - 8) / Math.max(1, shown.length)));
        var pitch = shown.length > 1 ? (h - 8 - lineH) / (shown.length - 1) : 0;
        shown.forEach(function (tr, i) {
            g.fillStyle = trackColor(d, tr);
            model.clipsOf(d, tr).forEach(function (c) {
                var x = model.beatToX(c.start_beat, ui.ppb) / m.total * m.navW;
                var w = Math.max(2, model.beatToX(c.end_beat - c.start_beat, ui.ppb) / m.total * m.navW);
                g.fillRect(x, 4 + i * pitch, w, lineH);
            });
        });
    }

    // Solo trasformazione su misure gia' note: si chiama a ogni tick del trasporto senza rileggere il layout.
    function navPlayhead() {
        var m = NAV.m;
        if (!m || !el.navPlayhead) return;
        el.navPlayhead.style.transform = 'translateX(' + Math.max(0, Math.min(m.navW - 2, model.beatToX(posBeat(), ui.ppb) / m.total * m.navW)) + 'px)';
    }

    function navScrollTo(x, grab) {
        var m = navMetrics();
        if (!m.scrollable) return;
        var thumbW = Math.max(40, Math.min(m.navW, m.navW * m.viewW / m.total));
        var frac = (x - grab) / Math.max(1, m.navW - thumbW);
        el.scroll.scrollLeft = Math.max(0, Math.min(1, frac)) * (m.total - m.viewW);
    }

    function onNavDown(e) {
        var m = navMetrics();
        if (!m.scrollable) return;
        var rect = el.nav.getBoundingClientRect();
        var x = e.clientX - rect.left;
        var tr = el.navThumb.getBoundingClientRect();
        var onThumb = e.clientX >= tr.left && e.clientX <= tr.right;
        // Tocco fuori dal riquadro: lo centra sul punto toccato, poi si puo' proseguire trascinando.
        var grab = onThumb ? e.clientX - tr.left : tr.width / 2;
        NAV.drag = { grab: grab, id: e.pointerId };
        try { el.nav.setPointerCapture(e.pointerId); } catch (err) { /* puntatore gia' rilasciato */ }
        navScrollTo(x, grab);
        e.preventDefault();
    }
    function onNavMove(e) {
        if (!NAV.drag || e.pointerId !== NAV.drag.id) return;
        navScrollTo(e.clientX - el.nav.getBoundingClientRect().left, NAV.drag.grab);
    }
    function onNavUp(e) { if (NAV.drag && e.pointerId === NAV.drag.id) NAV.drag = null; }
    function onNavKey(e) {
        var step = Math.max(40, el.scroll.clientWidth * 0.25), dir = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
        if (e.key === 'Home') el.scroll.scrollLeft = 0;
        else if (e.key === 'End') el.scroll.scrollLeft = el.scroll.scrollWidth;
        else if (dir) el.scroll.scrollLeft += dir * step;
        else return;
        e.preventDefault();
    }

    // Barre che scorrono in orizzontale senza scrollbar: una sfumatura sul lato dove c'e' altro da vedere.
    var watched = [];
    function watchOverflow(node) {
        if (!node) return;
        watched.push(node);
        function upd() {
            var more = node.scrollWidth > node.clientWidth + 2;
            node.classList.toggle('has-more-r', more && node.scrollLeft + node.clientWidth < node.scrollWidth - 2);
            node.classList.toggle('has-more-l', more && node.scrollLeft > 2);
        }
        node.addEventListener('scroll', upd, { passive: true });
        root.addEventListener('resize', upd);
        root.requestAnimationFrame(upd);
        node.addEventListener('st:overflow', upd);
    }

    function scheduleDensity() {
        if (!visible()) return;
        var rev = daw().revision;
        if (ui.densityRev === rev && ui.density && !transport().is_recording) return;
        clearTimeout(ui.densityTimer);
        ui.densityTimer = setTimeout(loadDensity, DENSITY_DEBOUNCE);
    }

    function loadDensity() {
        ui.densityTimer = null;
        if (ui.densityInFlight || !visible()) return;
        ui.densityInFlight = true;
        api.request('GET', '/api/daw/full_density_map').then(function (r) {
            ui.densityInFlight = false;
            if (r.ok && r.body && r.body.map) {
                ui.density = r.body.map;
                ui.densityRev = r.body.revision;
                scheduleCanvas();
                if (ui.densityRev !== daw().revision) scheduleDensity();
            }
        });
    }

    /* ── Selezione e puntatore sulla timeline ────────────────────────── */
    function laneBeat(lane, clientX) {
        var rect = lane.getBoundingClientRect();
        return model.xToBeat(clientX - rect.left, ui.ppb);
    }

    function selectTrack(t) {
        var s = sel();
        if (s.kind !== 'none' && s.track === t && s.kind !== 'track') return;
        state.setSelection({ kind: 'track', track: t });
    }

    /* Gesti (redesign fase 2). Tocco: 1 dito sul vuoto o sulle intestazioni = scorre (con inerzia); 1 dito su una
     * clip = la trascina; 2 dita = scorrono, pizzico = zoom; tieni premuto = menu (sul vuoto, trascinando dopo,
     * selezioni un intervallo); tocco su una clip gia' selezionata = menu. Mouse: come prima (trascinare sul vuoto =
     * intervallo), tasto destro = menu. Tutto nel browser: nessun messaggio in piu' al Pi. */
    var LONG_MS = 450;
    function isTouch(e) { return e.pointerType === 'touch' || e.pointerType === 'pen'; }
    function headTrack(target) {
        var h = target.closest ? target.closest('.st-head') : null;
        return h ? Number(h.getAttribute('data-st-head')) : null;
    }
    function clearLong(d) { if (d && d.longTimer) { clearTimeout(d.longTimer); d.longTimer = null; } }
    function stopInertia() { if (ui.inertia) { ui.inertia.stop = true; ui.inertia = null; } }

    function onPointerDown(e) {
        if (e.button !== undefined && e.button !== 0) return;
        if (e.target.closest && e.target.closest('input, select, textarea')) return;   // volume della traccia: e' un cursore
        stopInertia();
        if (isTouch(e)) {
            ui.touches = ui.touches || {};
            ui.touches[e.pointerId] = { x: e.clientX, y: e.clientY };
            var ids = Object.keys(ui.touches);
            if (ids.length >= 2) { startGesture(); return; }
            ui.lastTouch = Date.now();
        }
        var clipEl = e.target.closest('.st-clip');
        var lane = e.target.closest('.st-lane');
        var ht = lane ? null : headTrack(e.target);
        if (!lane && ht === null) return;
        var t = lane ? Number(lane.getAttribute('data-st-lane')) : ht;
        var s = sel();
        var d0 = { x: e.clientX, y: e.clientY, t: t, lane: lane, pointerId: e.pointerId, moved: false, touch: isTouch(e),
                   startBeat: lane ? laneBeat(lane, e.clientX) : 0, sl: el.scroll.scrollLeft, st: el.scroll.scrollTop, samples: [] };
        if (ht !== null) {
            // Intestazione: il tocco resta ai suoi pulsanti; se il dito si muove scorre, se resta premuto apre il menu traccia.
            if (!d0.touch) return;
            d0.mode = 'pan';
            d0.head = true;
        } else if (ui.tool === 'split' && !d0.touch) {
            // Forbici (solo tastiera/mouse, tasto B): un clic su un clip lo divide in quel punto.
            d0.mode = clipEl ? 'cut' : 'tap-lane';
            if (clipEl) d0.clipId = Number(clipEl.getAttribute('data-clip'));
            ui.drag = d0;
            return;
        } else if (clipEl) {
            var id = Number(clipEl.getAttribute('data-clip'));
            d0.clipEl = clipEl;
            d0.clipId = id;
            d0.wasSelected = s.kind === 'clip' && s.track === t && s.clip_ids.indexOf(id) >= 0;
            if (!isActive() && !ui.multi) {
                d0.mode = d0.wasSelected && e.target.hasAttribute('data-st-handle') ? 'resize' : 'move';
                d0.clip = model.findClip(daw(), t, id);
                e.preventDefault();
            } else d0.mode = 'tap-clip';
        } else {
            d0.mode = d0.touch ? 'pan' : 'range';
        }
        try { (d0.lane || el.rows).setPointerCapture(e.pointerId); } catch (x) { /* ignore */ }
        if (d0.touch) d0.longTimer = setTimeout(function () { onLongPress(d0); }, LONG_MS);
        ui.drag = d0;
    }

    // Tieni premuto: menu della clip, dello spazio vuoto (poi trascinando: intervallo) o della traccia.
    function onLongPress(d) {
        d.longTimer = null;
        if (ui.drag !== d || d.moved) return;
        d.longFired = true;
        if (root.navigator && root.navigator.vibrate) { try { root.navigator.vibrate(15); } catch (x) { /* ignore */ } }
        if (d.clipId !== undefined) {
            var s = sel();
            if (!(s.kind === 'clip' && s.track === d.t && s.clip_ids.indexOf(d.clipId) >= 0)) {
                state.setSelection({ kind: 'clip', track: d.t, clip_ids: [d.clipId] });
            }
            ui.cursorBeat = model.snapBeat(d.startBeat, ui.snap);      // "Dividi qui"
            d.mode = 'menu';
        } else if (d.head) {
            selectTrack(d.t);
            d.mode = 'menu';
        } else {
            ui.cursorBeat = model.snapBeat(d.startBeat, ui.snap);
            state.setSelection({ kind: 'track', track: d.t });
            d.mode = 'range';                                           // trascinando ora: intervallo
        }
        renderAll();
        openCtx(d.x, d.y);
    }

    // Due dita: scorrimento e pizzico (zoom sui livelli di ZOOM_LEVELS, fermo il punto sotto le dita).
    function touchCentre() {
        var ids = Object.keys(ui.touches), a = ui.touches[ids[0]], b = ui.touches[ids[1]];
        return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, dist: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)) };
    }
    function startGesture() {
        var d = ui.drag;
        if (d) {
            clearLong(d);
            if (d.clipEl) { d.clipEl.style.transform = ''; d.clipEl.classList.remove('is-dragging'); }
            if (d.lane && d.lane.firstChild) d.lane.firstChild.hidden = true;
            ui.drag = null;
            showReason('');
        }
        closeCtx();
        var c = touchCentre();
        var rect = el.scroll.getBoundingClientRect();
        ui.gest = { cx: c.x, cy: c.y, dist: c.dist, sl: el.scroll.scrollLeft, st: el.scroll.scrollTop, ppb: ui.ppb,
                    beat: model.xToBeat(el.scroll.scrollLeft + c.x - rect.left - HEAD_W, ui.ppb) };
        ui.suppressClick = true;
    }
    function moveGesture() {
        var g = ui.gest, c = touchCentre();
        var want = g.ppb * c.dist / g.dist, levels = model.ZOOM_LEVELS, best = ui.ppb;
        for (var i = 0; i < levels.length; i++) if (Math.abs(Math.log(levels[i] / want)) < Math.abs(Math.log(best / want))) best = levels[i];
        if (best !== ui.ppb) {
            ui.ppb = best;
            state.setPref('studio.zoom', best);
            renderAll();
        }
        var rect = el.scroll.getBoundingClientRect();
        el.scroll.scrollLeft = Math.max(0, model.beatToX(g.beat, ui.ppb) - (c.x - rect.left - HEAD_W));
        el.scroll.scrollTop = Math.max(0, g.st - (c.y - g.cy));
    }

    function onPointerMove(e) {
        if (ui.touches && ui.touches[e.pointerId]) ui.touches[e.pointerId] = { x: e.clientX, y: e.clientY };
        if (ui.gest) { moveGesture(); e.preventDefault(); return; }
        var d = ui.drag;
        if (!d || e.pointerId !== d.pointerId) return;
        var dx = e.clientX - d.x, dy = e.clientY - d.y;
        var dist = d.mode === 'move' || d.mode === 'pan' ? Math.max(Math.abs(dx), Math.abs(dy)) : Math.abs(dx);
        if (!d.moved && dist < DRAG_PX) return;
        clearLong(d);
        if (d.mode === 'menu') return;                                  // menu aperto col dito fermo: il resto lo fa il menu
        if (d.mode === 'tap-clip' || d.mode === 'tap-lane') return;
        if (d.mode === 'cut') { d.moved = true; return; }
        if (!d.moved && d.longFired) closeCtx();                        // dopo il menu, trascinando si seleziona l'intervallo
        d.moved = true;
        if (d.mode === 'pan') {
            el.scroll.scrollLeft = Math.max(0, d.sl - dx);
            el.scroll.scrollTop = Math.max(0, d.st - dy);
            d.samples.push({ t: e.timeStamp, x: e.clientX, y: e.clientY });
            if (d.samples.length > 5) d.samples.shift();
            ui.suppressClick = true;
            e.preventDefault();
            return;
        }
        var delta = dx / ui.ppb;
        if (d.mode === 'move' && d.clip) {
            if (!d.wasSelected && !d.selectedNow) {                     // trascinare una clip la seleziona
                d.selectedNow = true;
                state.setSelection({ kind: 'clip', track: d.t, clip_ids: [d.clipId] });
            }
            d.target = model.dragMove(d.clip, delta, ui.snap);
            // D36: la traccia di arrivo e' quella sotto il dito (righe visibili; le nascoste hanno altezza 0).
            var over = rowAt(e.clientY);
            d.targetTrack = over ? over.t : d.t;
            var oy = over ? over.top - d.lane.getBoundingClientRect().top : 0;
            d.clipEl.style.transform = 'translate(' + model.beatToX(d.target - d.clip.start_beat, ui.ppb) + 'px,' + oy + 'px)';
            d.clipEl.classList.add('is-dragging');
            var srcRow = el.rowEls[d.t];
            if (srcRow && !srcRow.classList.contains('is-drag-src')) srcRow.classList.add('is-drag-src');
            showReason('Sposta a ' + fmtBeat(d.target) + (d.targetTrack !== d.t ? ' · traccia ' + (d.targetTrack + 1) + ' (' + model.trackLabel(daw(), d.targetTrack) + ')' : ''));
        } else if (d.mode === 'resize' && d.clip) {
            d.target = model.dragResize(d.clip, delta, ui.snap);
            d.clipEl.style.width = Math.max(6, model.beatToX(d.target - d.clip.start_beat, ui.ppb)) + 'px';
            d.clipEl.classList.add('is-dragging');
            showReason('Fine a ' + fmtBeat(d.target));
        } else if (d.mode === 'range' && d.lane) {
            var r = model.normalizeRange(model.snapBeat(d.startBeat, ui.snap), model.snapBeat(laneBeat(d.lane, e.clientX), ui.snap));
            d.range = r;
            var rg = d.lane.firstChild;
            rg.hidden = false;
            rg.style.left = model.beatToX(r.start_beat, ui.ppb) + 'px';
            rg.style.width = Math.max(2, model.beatToX(r.end_beat - r.start_beat, ui.ppb)) + 'px';
        }
        e.preventDefault();
    }

    // Inerzia dopo uno scorrimento col dito (rallenta e si ferma; un nuovo tocco la interrompe).
    function startInertia(d) {
        var sm = d.samples;
        if (sm.length < 2) return;
        var a = sm[0], b = sm[sm.length - 1], dt = Math.max(1, b.t - a.t);
        if (dt > 120) return;
        var vx = (b.x - a.x) / dt, vy = (b.y - a.y) / dt;                 // px/ms
        if (Math.abs(vx) < 0.2 && Math.abs(vy) < 0.2) return;
        var it = ui.inertia = { stop: false }, last = null;
        root.requestAnimationFrame(function step(ts) {
            if (it.stop) return;
            var ms = last === null ? 16 : Math.min(40, ts - last);
            last = ts;
            el.scroll.scrollLeft -= vx * ms;
            el.scroll.scrollTop -= vy * ms;
            var k = Math.pow(0.94, ms / 16);
            vx *= k; vy *= k;
            if (Math.abs(vx) < 0.02 && Math.abs(vy) < 0.02) { ui.inertia = null; return; }
            root.requestAnimationFrame(step);
        });
    }

    function onPointerUp(e) {
        if (ui.touches && ui.touches[e.pointerId]) {
            delete ui.touches[e.pointerId];
            if (ui.gest) {
                if (Object.keys(ui.touches).length < 2) { ui.gest = null; scheduleCanvas(); }
                setTimeout(function () { ui.suppressClick = false; }, 0);
                return;
            }
        }
        var d = ui.drag;
        if (!d || e.pointerId !== d.pointerId) return;
        ui.drag = null;
        clearLong(d);
        setTimeout(function () { ui.suppressClick = false; }, 0);
        if (e.type === 'pointercancel') { renderAll(); return; }
        var s = sel();
        var srcRow = el.rowEls[d.t];
        if (srcRow) srcRow.classList.remove('is-drag-src');
        if (d.mode === 'cut') { if (!d.moved) cutAt(d.t, d.clipId, model.snapBeat(d.startBeat, ui.snap)); return; }
        if (d.mode === 'menu') return;
        if (d.mode === 'pan') {
            if (d.moved) { startInertia(d); return; }
            if (d.head) return;                                         // tocco sull'intestazione: i suoi pulsanti
            if (d.longFired) return;
        }
        if (!d.moved) {
            if (d.longFired) return;
            if (d.clipId !== undefined) {
                if (d.wasSelected && !ui.multi && !(e.shiftKey || e.ctrlKey || e.metaKey)) {
                    openCtx(e.clientX, e.clientY);                      // seconda volta sulla stessa clip: il menu
                    return;
                }
                state.setSelection(model.toggleClipSelection(s, d.t, d.clipId, ui.multi || e.shiftKey || e.ctrlKey || e.metaKey));
            } else {
                if (ui.multi) { ui.multi = false; showReason(''); }
                ui.cursorBeat = model.snapBeat(d.startBeat, ui.snap);
                state.setSelection({ kind: 'track', track: d.t });
                closeCtx();
            }
            renderAll();
            return;
        }
        if (d.mode === 'range' && d.range) {
            if (d.range.end_beat > d.range.start_beat) {
                state.setSelection({ kind: 'range', track: d.t, start_beat: d.range.start_beat, end_beat: d.range.end_beat });
                renderAll();
                if (d.touch) openCtx(e.clientX, e.clientY);              // intervallo col dito: subito le sue azioni
                return;
            }
            renderAll();
            return;
        }
        if ((d.mode === 'move' || d.mode === 'resize') && d.clip && d.target !== undefined) {
            var across = d.mode === 'move' && d.targetTrack !== undefined && d.targetTrack !== d.t;
            var unchanged = d.mode === 'move' ? d.target === d.clip.start_beat && !across : d.target === d.clip.end_beat;
            if (unchanged) { ui.rowSig[d.t] = null; renderAll(); return; }
            showReason('');
            var req = model.buildRequest(d.mode, daw(), sel(), { target: d.target, targetTrack: d.targetTrack });
            edit(req, d.mode === 'move' ? (across ? 'Clip spostato sulla traccia ' + (d.targetTrack + 1) : 'Clip spostato') : 'Clip ridimensionato', function () {
                if (across) state.setSelection({ kind: 'clip', track: d.targetTrack, clip_ids: [d.clipId] });
            }).then(function (r) {
                if (r && r.ok) return;
                ui.rowSig[d.t] = null;          // annulla l'anteprima locale
                renderAll();
                if (r && r.error && r.error.code === 'CLIP_RESIZE_WOULD_EXCLUDE' && r.error.details) {
                    showReason('Fine minima: ' + fmtBeat(r.error.details.min_end_beat));
                }
            });
        }
    }

    // Tasto destro (mouse) sulle tracce: stesso menu del "tieni premuto". Su Android il menu di Chrome non si apre mai.
    function onContextMenu(e) {
        e.preventDefault();
        if (ui.lastTouch && Date.now() - ui.lastTouch < 1500) return;  // col dito ci pensa il tieni premuto
        var clipEl = e.target.closest('.st-clip'), lane = e.target.closest('.st-lane');
        var ht = lane ? null : headTrack(e.target);
        if (!lane && ht === null) return;
        var t = lane ? Number(lane.getAttribute('data-st-lane')) : ht;
        if (clipEl) {
            var id = Number(clipEl.getAttribute('data-clip')), s = sel();
            if (!(s.kind === 'clip' && s.track === t && s.clip_ids.indexOf(id) >= 0)) state.setSelection({ kind: 'clip', track: t, clip_ids: [id] });
            ui.cursorBeat = model.snapBeat(laneBeat(lane, e.clientX), ui.snap);
        } else if (lane) {
            var s2 = sel();
            if (!(s2.kind === 'range' && s2.track === t)) {
                ui.cursorBeat = model.snapBeat(laneBeat(lane, e.clientX), ui.snap);
                state.setSelection({ kind: 'track', track: t });
            }
        } else selectTrack(t);
        renderAll();
        openCtx(e.clientX, e.clientY);
    }

    /* Menu contestuale: la barra delle operazioni sulla selezione, aperta vicino al dito e sempre dentro lo schermo. */
    function openCtx(x, y) {
        if (selKind(sel()) === null) return;
        ui.ctxOpen = true;
        renderCommands();
        var m = el.selbar;
        m.hidden = false;
        m.style.left = '0px'; m.style.top = '0px';
        var vw = root.innerWidth, vh = root.innerHeight, w = m.offsetWidth, h = m.offsetHeight;
        var left = Math.max(8, Math.min(x + 12, vw - w - 8));
        var top = y + 12 + h <= vh - 8 ? y + 12 : Math.max(8, y - h - 12);    // sotto il dito, o sopra se non c'e' spazio
        m.style.left = left + 'px';
        m.style.top = top + 'px';
    }
    function closeCtx() {
        if (!ui.ctxOpen) return;
        ui.ctxOpen = false;
        if (el.selbar) el.selbar.hidden = true;
    }

    // Riga visibile sotto una coordinata verticale: {t, top} oppure null.
    function rowAt(clientY) {
        for (var i = 0; i < el.rowEls.length; i++) {
            var r = el.rowEls[i];
            if (r.hidden) continue;
            var b = r.getBoundingClientRect();
            if (b.height > 0 && clientY >= b.top && clientY < b.bottom) return { t: Number(r.getAttribute('data-track')), top: b.top };
        }
        return null;
    }

    // Forbici: divide il clip `id` della traccia `t` a `beat`. Un tocco = una richiesta = un livello di undo.
    function cutAt(t, id, beat) {
        var c = model.findClip(daw(), t, id);
        if (!c) return;
        if (!model.splitPointOk(c, beat)) { showReason('Tocca dentro il clip, lontano dai bordi'); return; }
        var s = { kind: 'clip', track: t, clip_ids: [id] };
        state.setSelection(s);
        var req = model.buildRequest('split', daw(), s, { cursorBeat: beat });
        edit(req, null, function (b) {
            var next = model.selectionAfter('split', s, b);
            if (next) state.setSelection(next);
            toast('Clip diviso a ' + fmtBeat(beat), 'ok');
        });
    }

    // Anteprima del taglio sotto il mouse (solo puntatori con hover: sul touch il tocco divide direttamente).
    function onCutHover(e) {
        if (ui.tool !== 'split' || ui.drag) { if (!el.cutline.hidden) el.cutline.hidden = true; return; }
        var clipEl = e.target.closest ? e.target.closest('.st-clip') : null;
        var lane = e.target.closest ? e.target.closest('.st-lane') : null;
        if (!clipEl || !lane) { el.cutline.hidden = true; return; }
        var beat = model.snapBeat(laneBeat(lane, e.clientX), ui.snap);
        el.cutline.hidden = false;
        el.cutline.style.transform = 'translate(' + (HEAD_W + model.beatToX(beat, ui.ppb)) + 'px,' + lane.parentNode.offsetTop + 'px)';
        el.cutline.style.height = lane.offsetHeight + 'px';
    }

    // Trascinare sul righello disegna la regione di loop (con lo snap); al rilascio la imposta e accende il Loop.
    function rulerBeat(clientX) {
        var rect = el.ruler.getBoundingClientRect();
        return model.snapBeat(model.xToBeat(clientX - rect.left + el.scroll.scrollLeft, ui.ppb), ui.snap);
    }
    function onRulerDown(e) {
        if (e.button !== undefined && e.button !== 0) return;
        ui.rulerDown = { x: e.clientX, id: e.pointerId, beat: rulerBeat(e.clientX) };
        try { el.ruler.setPointerCapture(e.pointerId); } catch (x) { /* ignore */ }
    }
    function onRulerMove(e) {
        var r = ui.rulerDown;
        if (!r || e.pointerId !== r.id) return;
        if (!ui.loopDrag && Math.abs(e.clientX - r.x) < DRAG_PX) return;
        var rg = model.normalizeRange(r.beat, rulerBeat(e.clientX));
        ui.loopDrag = { start: rg.start_beat, end: rg.end_beat };
        showReason('Loop ' + fmtBeat(rg.start_beat) + ' – ' + fmtBeat(rg.end_beat));
        scheduleCanvas();
        e.preventDefault();
    }
    function onRulerUp(e) {
        var r = ui.rulerDown;
        if (!r || e.pointerId !== r.id) return;
        ui.rulerDown = null;
        var lp = ui.loopDrag;
        ui.loopDrag = null;
        if (!lp) return;                                   // era un tocco: lo gestisce onRulerTap (click)
        ui.rulerDragged = true;
        if (lp.end - lp.start < (ui.snap || 0.25)) { scheduleCanvas(); return; }
        var wasOn = !!daw().loop_enabled;
        simple(null, api.request('POST', '/api/daw/loop_points', { start_beat: lp.start, end_beat: lp.end }), function () {
            if (!wasOn) transportCmd('toggle_loop', null, el.loop);
            toast('Loop ' + fmtBeat(lp.start) + ' – ' + fmtBeat(lp.end), 'ok');
            refreshIfNoUpdate();
        });
        scheduleCanvas();
    }

    function onRulerTap(e) {
        if (ui.rulerDragged) { ui.rulerDragged = false; return; }   // il click dopo un trascinamento non sposta la posizione
        var rect = el.ruler.getBoundingClientRect();
        var beat = model.snapBeat(model.xToBeat(e.clientX - rect.left + el.scroll.scrollLeft, ui.ppb), ui.snap);
        if (transport().is_recording) { showReason('Spostare la posizione durante il Record non e\' consentito'); return; }
        ui.cursorBeat = beat;
        transportCmd('seek_beat', { beat: beat });
        renderAll();
    }

    /* ── Operazioni contestuali ──────────────────────────────────────── */
    function runOp(op, btn) {
        if (btn && btn.getAttribute('aria-disabled') === 'true') { showReason(btn.getAttribute('data-reason')); return; }
        var d = daw(), s = sel();
        var cursor = cursorOrPlayhead();
        var req, label, after = null;
        switch (op) {
            case 'copy':
                req = model.buildRequest('copy', d, s);
                label = 'Copiato negli appunti';
                after = function (b) { label = (b.copied || 0) + ' eventi copiati'; };
                break;
            case 'cut': req = model.buildRequest('cut', d, s); label = 'Tagliato'; break;
            case 'paste': req = model.buildRequest('paste', d, s, { cursorBeat: cursor }); label = 'Incollato a ' + fmtBeat(cursor); break;
            case 'duplicate': req = model.buildRequest('duplicate', d, s); label = 'Clip duplicato'; break;
            case 'split': req = model.buildRequest('split', d, s, { cursorBeat: cursor }); label = 'Clip diviso a ' + fmtBeat(cursor); break;
            case 'merge': req = model.buildRequest('merge', d, s); label = 'Clip uniti'; break;
            case 'delete': req = model.buildRequest('delete', d, s); label = 'Clip eliminato'; break;
            case 'transpose': {
                var st = Number(btn.getAttribute('data-semitones'));
                req = model.buildRequest('transpose', d, s, { semitones: st });
                label = 'Trasposto ' + (st > 0 ? '+' : '') + st;
                break;
            }
            case 'create': req = model.buildRequest('create', d, s); label = 'Clip creato'; break;
            case 'clear_range':
                if (!root.confirm('Cancellare gli eventi dell\'intervallo selezionato?')) return;
                req = model.buildRequest('clear_range', d, s); label = 'Intervallo cancellato';
                break;
            case 'loop_from_sel': req = model.buildRequest('loop_from_sel', d, s); label = 'Punti di loop impostati'; break;
            case 'move':
            case 'resize': {
                var v = Number(op === 'move' ? el.clipStart.value : el.clipEnd.value);
                if (!isFinite(v) || v < 0) { showReason('Valore non valido'); return; }
                req = model.buildRequest(op, d, s, { target: v });
                label = op === 'move' ? 'Clip spostato' : 'Clip ridimensionato';
                break;
            }
            case 'rename': {
                var name = el.trackName.value.trim();
                if (!name) { showReason('Scrivi un nome'); return; }
                req = { method: 'POST', url: '/api/daw/track/' + s.track + '/rename', body: { name: name } };
                label = 'Traccia rinominata';
                break;
            }
            case 'duplicate_track': return duplicateTrack(false);
            case 'clear_track':
                if (!root.confirm('Svuotare la traccia ' + (s.track + 1) + ' (' + model.trackLabel(d, s.track) + ')? Si puo\' annullare con Annulla.')) return;
                req = model.buildRequest('clear_track', d, s); label = 'Traccia svuotata';
                break;
            case 'clear_all':
                if (!root.confirm('Svuotare TUTTE le tracce? Si puo\' annullare con Annulla.')) return;
                req = { method: 'POST', url: '/api/daw/clear_all', body: {} }; label = 'Tutte le tracce svuotate';
                break;
            default: return;
        }
        edit(req, null, function (b) {
            if (after) after(b);
            var next = model.selectionAfter(op, s, b);
            if (next) state.setSelection(next);
            toast(label, 'ok');
        }).then(function (r) {
            if (r && !r.ok && r.error && r.error.code === 'CLIP_RESIZE_WOULD_EXCLUDE' && r.error.details) {
                showReason('Fine minima: ' + fmtBeat(r.error.details.min_end_beat));
            }
        });
    }

    function duplicateTrack(confirmOverwrite) {
        var d = daw(), s = sel();
        var dest = Number(el.dupDest.value);
        if (!(dest >= 0 && dest <= 15)) { showReason('Scegli la traccia di destinazione'); return; }
        var req = model.buildRequest('duplicate_track', d, s, { dest: dest, includeConfig: el.dupConfig.checked, confirmOverwrite: confirmOverwrite });
        edit(req, null, function (b) {
            var msg = 'Traccia duplicata su ' + (dest + 1);
            if (el.dupConfig.checked && b.config_copied === false) msg += ' (configurazione non copiata)';
            toast(msg, b.config_copied === false && el.dupConfig.checked ? 'error' : 'ok');
        }).then(function (r) {
            if (r && !r.ok && r.error && r.error.code === 'DEST_NOT_EMPTY' && !confirmOverwrite) {
                if (root.confirm('La traccia ' + (dest + 1) + ' contiene gia\' dati: sostituirli?')) duplicateTrack(true);
            }
        });
    }

    function onFlag(btn) {
        var t = Number(btn.getAttribute('data-t'));
        var f = btn.getAttribute('data-st-flag');
        var on = btn.getAttribute('aria-pressed') !== 'true';
        var key = { arm: 'armed', mute: 'muted', solo: 'solo' }[f];
        var body = {};
        body[key] = on;
        if (f === 'arm' && transport().is_recording) { showReason('Cambia l\'arm prima del Record'); }
        simple(btn, api.request('POST', '/api/daw/track/' + t + '/' + f, body), function () { refreshIfNoUpdate(); });
    }

    function refreshIfNoUpdate() {
        var seq = ui.lastDawSeq;
        setTimeout(function () { if (ui.lastDawSeq === seq) refreshState(); }, 250);
    }

    function sendVolume(t, val, final) {
        // Coalescenza: al massimo un invio ogni 40 ms per parte + il valore finale (contracts 9.1).
        var key = t;
        ui.ccPending = ui.ccPending || {};
        ui.ccPending[key] = val;
        function fire() {
            ui.ccTimers[key] = null;
            if (ui.ccPending[key] === undefined) return;
            var v = ui.ccPending[key];
            delete ui.ccPending[key];
            api.command('cc_update', { chan: t, cc: 7, val: v }, null);
            if (state.updatePartCC) state.updatePartCC(t, 7, v);
        }
        if (final) { clearTimeout(ui.ccTimers[key]); fire(); return; }
        if (!ui.ccTimers[key]) { fire(); ui.ccTimers[key] = setTimeout(fire, 40); }
    }

    function onTransport(cmd, btn) {
        var t = transport();
        switch (cmd) {
            case 'rewind':
                if (t.is_recording) { showReason('Ferma il Record prima di tornare all\'inizio'); return; }
                ui.cursorBeat = null;
                return transportCmd('rewind', null, btn);
            case 'play': return transportCmd(t.is_playing ? 'play_stop' : 'play_start', null, btn);
            case 'record': {
                if (daw().is_counting_in) return transportCmd('stop_all', null, btn);    // secondo tocco: annulla il preconteggio
                if (t.is_recording) return transportCmd('record_stop', null, btn);
                // Rec unico (barra in alto, Suona e Studio): le tracce armate; se nessuna lo e', la parte selezionata,
                // armata ora e disarmata allo stop.
                var target = recTarget();
                if (target === null) return transportCmd('record_start', recordOpts(), btn);
                return simple(btn, api.request('POST', '/api/daw/track/' + target + '/arm', { armed: true }), function (r) {
                    if (r && r.ok === false) return;
                    ui.autoArmed = target;
                    refreshIfNoUpdate();
                    transportCmd('record_start', recordOpts(), btn);
                });
            }
            case 'stop': return transportCmd('stop_all', null, btn);
            case 'undo': return edit({ method: 'POST', url: '/api/daw/undo', body: {} }, 'Annullato');
            case 'redo': return edit({ method: 'POST', url: '/api/daw/redo', body: {} }, 'Ripetuto');
            case 'metronome': return simple(btn, api.request('POST', '/api/daw/metronome/toggle', {}), refreshIfNoUpdate);
            case 'loop': return transportCmd('toggle_loop', null, btn);
            case 'multi':
                // dal menu: i prossimi tocchi su altre clip le aggiungono alla selezione; un tocco sul vuoto finisce
                ui.multi = true;
                showReason('Tocca le altre clip da unire, poi tienine premuta una per Unisci');
                return;
            case 'track-flag': {
                var tf = sel().track;
                if (!Number.isInteger(tf)) return;
                var fl = btn.getAttribute('data-flag'), key = { arm: 'armed', mute: 'muted', solo: 'solo' }[fl];
                if (fl === 'arm' && transport().is_recording) { showReason('Cambia l\'arm prima del Record'); return; }
                var body = {};
                body[key] = !flag(daw(), key, tf);
                return simple(btn, api.request('POST', '/api/daw/track/' + tf + '/' + fl, body), function () { refreshIfNoUpdate(); });
            }
            case 'track-sound':
                setInspector(true);
                return setTab('sound');
            case 'track-edit':
                setInspector(true);
                return setTab('track');
            case 'follow':
                ui.follow = !ui.follow;
                state.setPref('studio.follow', ui.follow);
                btn.setAttribute('aria-pressed', String(ui.follow));
                return;
            case 'zoom-in':
            case 'zoom-out': return setZoom(model.zoomStep(ui.ppb, cmd === 'zoom-in' ? 1 : -1));
            case 'track-size': {
                var sizeSel = sel();
                if (sizeSel.kind !== 'none') cycleTrackSize(sizeSel.track);
                return;
            }
            case 'hide-track': {
                var hideSel = sel();
                if (hideSel.kind !== 'none') hideTrack(hideSel.track);
                return;
            }
            case 'show-all-tracks': return showAllTracks();
            case 'quantize': return toggleQuant();
            case 'tempo': return openPop('tempo');
            case 'more': $('st-countin').value = String(countIn()); return openPop('more');   // preferenza condivisa: riallinea
            case 'inspector': return setInspector(!ui.inspector);
            case 'deselect': state.clearSelection(); ui.cursorBeat = null; renderAll(); return;
            case 'quick-rec':
                // Stato vuoto: arma la traccia 1 (se nessuna e' armata) e avvia il Record.
                var armed = false;
                for (var a = 0; a < 16; a++) armed = armed || flag(daw(), 'armed', a);
                var go = function () { transportCmd('record_start', recordOpts(), btn); };
                if (armed) return go();
                return simple(btn, api.request('POST', '/api/daw/track/0/arm', { armed: true }), function () { refreshIfNoUpdate(); go(); });
            case 'editor': return openEditor();
        }
    }

    // Opzioni del Record: ritorno al punto di partenza (D6) e preconteggio (D38, preferenza condivisa con Suona).
    function countIn() { var n = Number(state.getPref('rec.countIn', 0)); return [0, 2, 4, 8].indexOf(n) >= 0 ? n : 0; }
    // Traccia da armare per il Rec se nessuna e' armata (null = ce n'e' gia' almeno una): in Studio la traccia
    // selezionata, altrimenti la parte selezionata in Suona.
    function recTarget() {
        for (var a = 0; a < 16; a++) if (flag(daw(), 'armed', a)) return null;
        var s = sel();
        if (doc.body.getAttribute('data-view') === 'studio' && s && s.kind !== 'none' && Number.isInteger(s.track)) return s.track;
        var p = state.getPref('livePart', 0);
        return Number.isInteger(p) && p >= 0 && p <= 15 ? p : 0;
    }

    function recordOpts() {
        var o = { return_to_start: ui.returnToStart };
        if (countIn()) o.count_in_beats = countIn();
        return o;
    }

    // Editor note/eventi (midi_editor.js) sulla traccia/clip della selezione; senza selezione la traccia 1.
    function openEditor() {
        if (!MS.editor) return;
        var s = sel();
        var track = s.kind === 'none' ? 0 : s.track;
        var clipId = s.kind === 'clip' && s.clip_ids && s.clip_ids.length ? s.clip_ids[0] : null;
        var c = clipId !== null ? model.findClip(daw(), track, clipId) : null;
        MS.editor.open({ track: track, clipId: clipId, startBeat: c ? c.start_beat : null });
    }

    function setZoom(ppb) {
        if (ppb === ui.ppb) return;
        // Mantiene fermo il beat al centro della parte visibile.
        var w = el.scroll.clientWidth - HEAD_W;
        var centre = model.xToBeat(el.scroll.scrollLeft + w / 2, ui.ppb);
        ui.ppb = ppb;
        state.setPref('studio.zoom', ppb);
        renderAll();
        el.scroll.scrollLeft = Math.max(0, model.beatToX(centre, ppb) - w / 2);
        scheduleCanvas();
    }

    function setTool(tool) {
        ui.tool = tool;
        el.root.setAttribute('data-tool', tool);
        var b = el.root.querySelectorAll('[data-st-tool]');
        for (var i = 0; i < b.length; i++) b[i].setAttribute('aria-pressed', String(b[i].getAttribute('data-st-tool') === tool));
    }

    /* ── Quantizza (dalla vecchia vista classica) ── */
    var quantAll = false;
    function toggleQuant(force) {
        var open = openPop('quant', force);
        if (open) {
            var g = String(ui.snap);
            if (el.quant.querySelector('#st-q-grid option[value="' + g + '"]')) $('st-q-grid').value = g;   // parte dallo snap attuale
            drawQuant();
        }
    }
    function drawQuant() {
        var s = sel();
        var hasTrack = s.kind !== 'none' && s.track >= 0;
        if (!hasTrack) quantAll = true;
        $('st-q-one').disabled = !hasTrack;
        $('st-q-one').textContent = hasTrack ? 'Traccia ' + (s.track + 1) + ' (' + model.trackLabel(daw(), s.track) + ')' : 'Nessuna traccia selezionata';
        $('st-q-one').setAttribute('aria-pressed', String(!quantAll));
        $('st-q-all').setAttribute('aria-pressed', String(quantAll));
        $('st-q-str-v').textContent = $('st-q-str').value + '%';
        var sw = Number($('st-q-sw').value);
        $('st-q-sw-v').textContent = sw + '%' + (sw === 50 ? ' (dritto)' : '');
    }
    function applyQuant() {
        var s = sel();
        var body = { grid: Number($('st-q-grid').value), strength: Number($('st-q-str').value), swing: Number($('st-q-sw').value),
            channels: quantAll || s.kind === 'none' ? [] : [s.track] };
        edit({ method: 'POST', url: '/api/daw/quantize', body: body }, null, function (b) {
            toast(b.events_modified ? b.events_modified + ' note quantizzate' : 'Nessuna nota da quantizzare', 'ok');
        });
    }
    function wireQuant() {
        el.quant.addEventListener('input', drawQuant);
        $('st-q-one').addEventListener('click', function () { quantAll = false; drawQuant(); });
        $('st-q-all').addEventListener('click', function () { quantAll = true; drawQuant(); });
        $('st-q-apply').addEventListener('click', applyQuant);
        $('st-q-close').addEventListener('click', function () { toggleQuant(false); });
        el.quant.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.stopPropagation(); toggleQuant(false); } });
        state.subscribe('selection', function () { if (!el.quant.hidden) drawQuant(); });
    }

    function setTab(tab) {
        ui.tab = tab;
        var tabs = el.root.querySelectorAll('[data-st-tab]');
        for (var i = 0; i < tabs.length; i++) tabs[i].setAttribute('aria-selected', String(tabs[i].getAttribute('data-st-tab') === tab));
        var panes = el.root.querySelectorAll('[data-st-pane]');
        for (var j = 0; j < panes.length; j++) panes[j].hidden = panes[j].getAttribute('data-st-pane') !== tab;
        renderInspector();
    }

    /* ── Tastiera (solo vista nuova visibile) ────────────────────────── */
    // Ascoltato su body in bubbling: arriva dopo i listener degli elementi (Invio sui clip, campi).
    function onKeydown(e) {
        if (!visible()) return;
        if (doc.body.classList.contains('ms-panel-open')) return;
        if (e.target.closest && e.target.closest('.ms-globalbar, .ms-panel')) return;
        e.stopPropagation();
        var tag = e.target && e.target.tagName;
        if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
        var k = e.key, ctrl = e.ctrlKey || e.metaKey;
        var map = null;
        if (ctrl && (k === 'c' || k === 'C')) map = 'copy';
        else if (ctrl && (k === 'x' || k === 'X')) map = 'cut';
        else if (ctrl && (k === 'v' || k === 'V')) map = 'paste';
        else if (ctrl && (k === 'd' || k === 'D')) map = 'duplicate';
        else if (k === 'Delete' || k === 'Backspace') map = 'delete';
        else if (!ctrl && !e.altKey && (k === 's' || k === 'S')) map = 'split';      // dividi alla posizione/cursore
        else if (!ctrl && !e.altKey && (k === 'u' || k === 'U')) map = 'merge';      // unisci (col successivo)
        else if (!ctrl && !e.altKey && (k === 'b' || k === 'B')) { e.preventDefault(); setTool(ui.tool === 'split' ? 'select' : 'split'); return; }
        else if (!ctrl && !e.altKey && (k === 'v' || k === 'V')) { e.preventDefault(); setTool('select'); return; }
        else if (!ctrl && !e.altKey && (k === 'h' || k === 'H')) { e.preventDefault(); setTool('pan'); return; }
        else if (!ctrl && !e.altKey && (k === 'l' || k === 'L')) { e.preventDefault(); onTransport('loop', el.loop); return; }
        else if (!ctrl && !e.altKey && (k === 'i' || k === 'I')) { e.preventDefault(); setInspector(!ui.inspector); return; }
        else if (!ctrl && !e.altKey && (k === 'r' || k === 'R')) {
            e.preventDefault();
            var rs = sel();
            if (rs.kind !== 'none') { var ab = el.rowEls[rs.track].querySelector('[data-st-flag="arm"]'); if (ab) onFlag(ab); }
            return;
        }
        else if (!ctrl && k === 'Home') { e.preventDefault(); onTransport('rewind'); return; }
        else if (!ctrl && (k === '+' || k === '=')) { e.preventDefault(); onTransport('zoom-in'); return; }
        else if (!ctrl && (k === '-' || k === '_')) { e.preventDefault(); onTransport('zoom-out'); return; }
        if (map) {
            e.preventDefault();
            runOp(map, el.root.querySelector('[data-st-op="' + map + '"]'));
            return;
        }
        if (ctrl && (k === 's' || k === 'S')) { e.preventDefault(); if (MS.songs) MS.songs.save(); return; }   // Salva brano MIDI
        if (ctrl && (k === 'z' || k === 'Z')) { e.preventDefault(); onTransport(e.shiftKey ? 'redo' : 'undo'); return; }
        if (ctrl && (k === 'y' || k === 'Y')) { e.preventDefault(); onTransport('redo'); return; }
        if (k === ' ' && !(e.target.closest && e.target.closest('button'))) { e.preventDefault(); onTransport(transport().is_recording ? 'stop' : 'play'); return; }
        if (k === 'Escape') {
            if (ui.ctxOpen) { closeCtx(); return; }
            if (Object.keys(POPS).some(function (n) { return !el[n].hidden; })) { closePops(); return; }
            state.clearSelection(); ui.cursorBeat = null; renderAll();
        }
    }

    /* ── Cablaggio ───────────────────────────────────────────────────── */
    function wire() {
        // barra in alto: trasporto (ogni vista) e strumenti di Studio (visibili solo in Studio)
        doc.querySelectorAll('#ms-tbar, .ms-viewtools').forEach(function (bar) {
            bar.addEventListener('click', function (e) {
                var b = e.target.closest('button[data-st-cmd]');
                if (b && bar.contains(b)) onTransport(b.getAttribute('data-st-cmd'), b);
            });
        });
        el.root.addEventListener('click', function (e) {
            var b = e.target.closest('button');
            if (!b || !el.root.contains(b)) return;
            if (ui.ctxOpen && el.selbar.contains(b) && b.getAttribute('aria-disabled') !== 'true') setTimeout(closeCtx, 0);
            if (b.hasAttribute('data-st-op')) return runOp(b.getAttribute('data-st-op'), b);
            if (b.hasAttribute('data-st-cmd')) return onTransport(b.getAttribute('data-st-cmd'), b);
            if (b.hasAttribute('data-st-flag')) return onFlag(b);
            if (b.hasAttribute('data-st-tool')) return setTool(b.getAttribute('data-st-tool'));
            if (b.hasAttribute('data-st-tab')) return setTab(b.getAttribute('data-st-tab'));
            if (b.hasAttribute('data-st-show-track')) return showTrack(Number(b.getAttribute('data-st-show-track')));
            if (b.hasAttribute('data-st-sound-track')) {
                // Riga "sorgente · suono" dell'intestazione: seleziona la traccia e apre i dettagli sul Suono.
                state.setSelection({ kind: 'track', track: Number(b.getAttribute('data-st-sound-track')) });
                setTab('sound');
                if (!ui.inspector) setInspector(true);
                return;
            }
            if (b.hasAttribute('data-st-select-track')) {
                var t = Number(b.getAttribute('data-st-select-track'));
                state.setSelection({ kind: 'track', track: t });
                return;
            }
            if (b.hasAttribute('data-st-color')) {
                var s = sel();
                if (s.kind === 'none') return;
                edit({ method: 'POST', url: '/api/daw/track/' + s.track + '/color', body: { color_index: Number(b.getAttribute('data-st-color')) } }, 'Colore impostato');
            }
        });
        el.rows.addEventListener('pointerdown', onPointerDown);
        el.rows.addEventListener('pointermove', onPointerMove);
        el.rows.addEventListener('pointerup', onPointerUp);
        el.rows.addEventListener('pointercancel', onPointerUp);
        el.rows.addEventListener('contextmenu', onContextMenu);
        // dopo uno scorrimento o un gesto a due dita il "click" finale non deve premere pulsanti delle intestazioni
        el.rows.addEventListener('click', function (e) { if (ui.suppressClick) { e.stopPropagation(); e.preventDefault(); } }, true);
        el.rows.addEventListener('pointermove', onCutHover);
        el.rows.addEventListener('pointerleave', function () { el.cutline.hidden = true; });
        el.rows.addEventListener('keydown', function (e) {
            var c = e.target.closest && e.target.closest('.st-clip');
            if (c && (e.key === 'Enter' || e.key === ' ')) {
                e.preventDefault();
                e.stopPropagation();
                state.setSelection(model.toggleClipSelection(sel(), Number(c.getAttribute('data-t')), Number(c.getAttribute('data-clip')), ui.multi || e.shiftKey));
            }
        });
        el.ruler.addEventListener('click', onRulerTap);
        el.ruler.addEventListener('pointerdown', onRulerDown);
        el.ruler.addEventListener('pointermove', onRulerMove);
        el.ruler.addEventListener('pointerup', onRulerUp);
        el.ruler.addEventListener('pointercancel', function () { ui.rulerDown = null; ui.loopDrag = null; scheduleCanvas(); });
        el.scroll.addEventListener('scroll', scheduleCanvas, { passive: true });
        el.nav.addEventListener('pointerdown', onNavDown);
        el.nav.addEventListener('pointermove', onNavMove);
        el.nav.addEventListener('pointerup', onNavUp);
        el.nav.addEventListener('pointercancel', onNavUp);
        el.nav.addEventListener('keydown', onNavKey);
        Array.prototype.forEach.call(el.root.querySelectorAll('.st-bar, .st-context-cmds, .st-hidden-tracks'), watchOverflow);
        // Comandi a sola icona: il nome compare come suggerimento (e resta nell'etichetta per i lettori di schermo).
        Array.prototype.forEach.call(el.root.querySelectorAll('.st-btn'), function (b) {
            var lab = b.querySelector('.st-btn-label');
            if (!b.getAttribute('title')) b.setAttribute('title', b.getAttribute('aria-label') || (lab ? lab.textContent : ''));
            if (lab && !b.getAttribute('aria-label')) b.setAttribute('aria-label', lab.textContent);
        });
        root.addEventListener('resize', scheduleCanvas);
        el.bpm.addEventListener('change', function () {
            var v = Number(el.bpm.value);
            if (!(v >= 20 && v <= 300)) { showReason('BPM tra 20 e 300'); renderTransport(); return; }
            simple(null, api.request('POST', '/api/daw/bpm', { bpm: v }), refreshIfNoUpdate);
        });
        el.meter.addEventListener('change', function () {
            simple(null, api.request('POST', '/api/daw/time_signature', { beats_per_measure: Number(el.meter.value) }), refreshIfNoUpdate);
        });
        el.snap.addEventListener('change', function () {
            ui.snap = Number(el.snap.value);
            state.setPref('studio.snap', ui.snap);
            renderInspector();
        });
        var ciSel = $('st-countin');
        ciSel.value = String(countIn());
        ciSel.addEventListener('change', function () { state.setPref('rec.countIn', Number(ciSel.value)); renderTransport(); });
        el.returnStart.addEventListener('change', function () {
            ui.returnToStart = !!el.returnStart.checked;
            state.setPref('studio.returnToStart', ui.returnToStart);
        });
        el.rows.addEventListener('input', function (e) {
            if (!e.target.hasAttribute('data-st-vol')) return;
            sendVolume(Number(e.target.getAttribute('data-st-vol')), Number(e.target.value), false);
        });
        el.rows.addEventListener('change', function (e) {
            if (!e.target.hasAttribute('data-st-vol')) return;
            sendVolume(Number(e.target.getAttribute('data-st-vol')), Number(e.target.value), true);
        });
        // Spia d'ingresso per traccia (stesso evento del mixer di Suona).
        if (api.on) api.on('input_activity', function (d) {
            if (!visible() || !d || !Array.isArray(d.parts)) return;
            d.parts.forEach(function (t) {
                var led = el.rowEls[t] && el.rowEls[t].querySelector('.st-led');
                if (!led) return;
                led.classList.add('is-on');
                clearTimeout(ui.ledTimers[t]);
                ui.ledTimers[t] = setTimeout(function () { led.classList.remove('is-on'); }, 150);
            });
        });
        root.addEventListener('resize', function () {
            var w = headWidth();
            if (w === HEAD_W) return;
            HEAD_W = w;
            el.root.style.setProperty('--st-head', HEAD_W + 'px');
            if (visible()) renderAll();
        });
        doc.body.addEventListener('keydown', onKeydown);
        el.trackName.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); runOp('rename'); }
        });

        state.subscribe('daw', function () {
            ui.lastDawSeq++;
            if (!visible()) { renderTransport(); return; }        // la barra in alto (trasporto, annulla) vale in ogni vista
            renderAll();
            scheduleDensity();
        });
        var wasRec = false;
        state.subscribe('transport', function (_v, _d, meta) {
            var rec = !!transport().is_recording;
            if (wasRec && !rec) {
                ui.recNotes = {}; renderRecGrow();                              // allo Stop arriva lo stato vero
                if (ui.autoArmed !== null && ui.autoArmed !== undefined) {      // armata dal Rec: si disarma
                    var aa = ui.autoArmed; ui.autoArmed = null;
                    if (flag(daw(), 'armed', aa)) api.request('POST', '/api/daw/track/' + aa + '/arm', { armed: false });
                }
            }
            if (!wasRec && rec) ui.recNotes = {};
            wasRec = rec;
            renderTransport();                                                  // barra in alto: in ogni vista
            if (!visible()) return;
            if (!(meta && meta.tick)) renderCommands();
        });
        api.on('daw_tick', function (t) { if (t && t.rec && transport().is_recording) ingestRecNotes(t.rec); });
        // Trasporto in moto: a ogni fotogramma si spostano solo le barre (transform, nessun ricalcolo della pagina);
        // battuta e tempo 10 volte al secondo; la registrazione che cresce.
        var lastText = 0;
        if (state.onFrame) state.onFrame(function () {
            if (visible()) { renderPlayhead(); renderRecGrow(); }
            var now = Date.now();
            if (now - lastText >= 100) {                                        // battuta e tempo: barra in alto
                lastText = now;
                setText(el.bbt, units.beatsToBBT(posBeat(), transport().beats_per_measure || daw().beats_per_measure || 4).text);
                setText(el.time, units.formatTime(posSec()));
            }
        });
        state.subscribe('selection', function () { if (visible()) { renderTracks(); renderCommands(); renderInspector(); } });
        state.subscribe('parts', function () {
            if (!visible()) return;
            for (var t = 0; t < 16; t++) renderHeadSound(el.rowEls[t].firstChild, t);
        });
        doc.addEventListener('matsynth:viewchange', function (e) {
            if (e.detail && e.detail.view === 'studio') {
                root.requestAnimationFrame(function () {
                    renderAll(); scheduleDensity();
                    // Con la vista nascosta le misure erano 0: alla prima apparizione si ricalcolano le sfumature.
                    watched.forEach(function (n) { n.dispatchEvent(new root.Event('st:overflow')); });
                });
            }
        });
    }

    function init() {
        el.root = $('st-root');
        if (!el.root) return;
        ['rows', 'scroll', 'content', 'playhead', 'cursor', 'density', 'ruler', 'bpm', 'meter', 'snap', 'play',
            'record', 'undo', 'redo', 'click', 'loop', 'bbt', 'time', 'reason', 'swatches', 'cutline', 'quant', 'selbar', 'inspector', 'empty', 'tempo', 'more'].forEach(function (k) { el[k] = $('st-' + k); });
        el.nav = $('st-nav'); el.navThumb = $('st-nav-thumb'); el.navCanvas = $('st-nav-canvas'); el.navPlayhead = $('st-nav-playhead');
        el.rulerCanvas = $('st-ruler-canvas');
        el.rulerPlayhead = $('st-ruler-playhead');
        el.selText = $('st-sel-text');
        el.cursorText = $('st-cursor-text');
        el.returnStart = $('st-return-start');
        el.clipEmpty = $('st-clip-empty'); el.clipForm = $('st-clip-form');
        el.clipName = $('st-clip-name'); el.clipId = $('st-clip-id'); el.clipSpan = $('st-clip-span');
        el.clipStart = $('st-clip-start'); el.clipEnd = $('st-clip-end');
        el.trackEmpty = $('st-track-empty'); el.trackForm = $('st-track-form'); el.trackName = $('st-track-name');
        el.trackSize = $('st-track-size'); el.hiddenBar = $('st-hidden-bar'); el.hiddenTracks = $('st-hidden-tracks');
        el.dupDest = $('st-dup-dest'); el.dupConfig = $('st-dup-config');
        el.tempoBtn = $('st-tempo-btn'); el.tempoBpm = $('st-tempo-bpm'); el.tempoMeter = $('st-tempo-meter');
        el.soundEmpty = $('st-sound-empty'); el.soundHost = $('st-sound-host');
        HEAD_W = headWidth();
        el.root.style.setProperty('--st-head', HEAD_W + 'px');
        el.root.style.setProperty('--st-row', ROW_H + 'px');
        // Nome accessibile stabile: le etichette si nascondono sugli schermi stretti e il title dei
        // pulsanti disabilitati diventa la motivazione, quindi il nome va fissato in aria-label.
        var named = el.root.querySelectorAll('.st-btn');
        for (var n = 0; n < named.length; n++) {
            if (named[n].hasAttribute('aria-label')) continue;
            var lab = named[n].querySelector('.st-btn-label');
            var txt = lab ? lab.textContent.trim() : named[n].getAttribute('title');
            if (txt) named[n].setAttribute('aria-label', txt);
        }
        units.fillSnapSelect(el.snap, ui.snap);
        el.returnStart.checked = ui.returnToStart;
        el.root.querySelector('#st-follow').setAttribute('aria-pressed', String(ui.follow));
        buildRows();
        buildSwatches();
        setTool('select');
        wire();
        wireQuant();
        // Popover: un tocco fuori li chiude (non i tocchi sul loro pulsante, che fa da interruttore).
        doc.addEventListener('pointerdown', function (e) {
            if (ui.ctxOpen && !el.selbar.contains(e.target)) closeCtx();
            if (!el.empty.hidden && doc.body.dataset.view === 'studio' && !el.empty.contains(e.target)) { ui.emptyDismissed = true; el.empty.hidden = true; }
            Object.keys(POPS).forEach(function (n) {
                if (el[n].hidden) return;
                if (el[n].contains(e.target) || $(POPS[n]).contains(e.target)) return;
                openPop(n, false);
            });
        }, true);
        // Doppio tocco su un clip o su una corsia: apre i dettagli.
        el.rows.addEventListener('dblclick', function (e) { if (e.target.closest('.st-lane')) setInspector(true); });
        setInspector(state.getPref('studio.inspector', false) === true);
        el.root.hidden = false;
        if (state.getPref('studio.legacy', false)) state.setPref('studio.legacy', false);   // la vista classica non esiste piu'
    }

    MS.studio = {
        // Barra in alto (trasporto, "Rec P#"): Suona la ridisegna quando cambia la parte selezionata.
        renderTransport: function () { if (el.play) renderTransport(); },
        showEmptyHint: showEmptyHint,
        // Diagnostica per i test in browser.
        debug: function () { return { ppb: ui.ppb, busy: ui.busy, cursorBeat: ui.cursorBeat, densityRev: ui.densityRev }; }
    };

    init();
})(window);
