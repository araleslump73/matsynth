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
    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n).t;    // testi: cartella static/lang
    var MS = root.MatSynth = root.MatSynth || {};
    var doc = root.document;
    var api = MS.api, state = MS.state, units = MS.units, model = MS.studioModel, shell = MS.shell;
    if (!api || !state || !units || !model) return;

    var HEAD_W = 236;          // larghezza intestazione traccia (px), impostata nel CSS --st-head da studio.js (headWidth)
    var ROW_H = 64;            // altezza corsia (px), uguale al CSS --st-row
    var DRAG_PX = 6;           // soglia oltre la quale un tocco diventa trascinamento
    var RULER_HOLD_MS = 450;   // tocco lungo sul righello (dito/penna): "Metro dalla battuta N"
    var RULER_HOLD_PX = 12;    // il dito puo' tremare di tanto senza annullare il tocco lungo
    var DENSITY_DEBOUNCE = 150;

    var el = {};
    var ui = {
        ppb: state.getPref('studio.zoom', model.DEFAULT_ZOOM),
        zoomY: model.clampZoomY(state.getPref('studio.zoomY', 1)),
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
        rowSizes: Array(24).fill('medium'),          // 16 MIDI + 8 audio (model.ROWS)
        hiddenTracks: Array(24).fill(false),
        rowSig: [],
        drag: null,
        drumsTouch: false,     // dito sul pannello del batterista (followDrumClip)
        rafPending: false,
        noteMap: null,
        noteMapRev: null,
        noteMapTimer: null,
        noteMapInFlight: false,
        lastDawSeq: 0,
        partPanel: null,
        partPanelTrack: null,
        ccTimers: {},
        ledTimers: {},
        reasonTimer: null,
        laneW: null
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

    // Tracce in uso (aggiungi/togli traccia): uno slot non attivo non si vede mai. Senza il campo (server vecchio) tutte.
    function trackActive(t) {
        if (model.isAudio(t)) return !!model.audioTrack(daw(), t);
        var a = daw().track_active;
        if (!a) return true;
        var v = a[t];
        return v === undefined ? true : !!v;
    }
    function activeCount() { var n = 0; for (var t = 0; t < 16; t++) if (trackActive(t)) n++; return n; }
    function firstActive() { for (var t = 0; t < 16; t++) if (trackActive(t)) return t; return 0; }
    // Nascosta alla vista: dall'utente ("Nascondi traccia") o perche' non e' in uso.
    function isHidden(t) { return !!ui.hiddenTracks[t] || !trackActive(t); }
    function hiddenNow() { var h = []; for (var t = 0; t < model.ROWS; t++) h[t] = isHidden(t); return h; }
    function audioId(t) { return t - model.AUDIO_BASE; }
    function audioUrl(t) { return '/api/audio_tracks/' + audioId(t); }
    function audioCount() { var d = daw(); return d.audio ? d.audio.tracks.length : 0; }
    // Stato di "arm", "mute" e "solo" di una riga, MIDI o audio.
    function trackFlag(d, f, t) {
        if (!model.isAudio(t)) return flag(d, { arm: 'armed', mute: 'muted', solo: 'solo' }[f], t);
        var a = model.audioTrack(d, t);
        if (!a) return false;
        return f === 'arm' ? d.audio.armed === a.id : !!a[f];
    }
    function flagRequest(f, t, on) {
        var body = {};
        if (!model.isAudio(t)) {
            body[{ arm: 'armed', mute: 'muted', solo: 'solo' }[f]] = on;
            return api.request('POST', '/api/daw/track/' + t + '/' + f, body);
        }
        if (f === 'arm') return api.request('POST', audioUrl(t) + '/arm', { armed: on });
        body[f] = on;
        return api.request('PATCH', audioUrl(t), body);
    }
    function setTrackFlag(btn, f, t, on) {
        return simple(btn, flagRequest(f, t, on), function () { refreshIfNoUpdate(); });
    }
    // Arm/Mute/Solo su piu' tracce: se almeno una e' spenta si accendono tutte, altrimenti si spengono tutte.
    // Richieste in parallelo (non hanno annulla), poi una sola rilettura dello stato.
    function setTracksFlag(btn, f) {
        var tracks = model.selTracks(sel()), d = daw();
        if (f === 'arm' && transport().is_recording) { showReason(tx('studio.cambia_l_arm_prima_del')); return; }
        var on = !tracks.every(function (t) { return trackFlag(d, f, t); });
        var all = Promise.all(tracks.map(function (t) { return flagRequest(f, t, on); })).then(function (rs) {
            return rs.filter(function (r) { return !r.ok; })[0] || rs[0];
        });
        return simple(btn, all, function () { refreshIfNoUpdate(); });
    }

    /* Modalita' "seleziona altre" (pensata per il dito; col mouse bastano Shift/Ctrl): 'clips' o 'tracks'.
     * Un banner fisso dice quante ne hai prese e ha un pulsante Fine grande. */
    function setMulti(kind) {
        ui.multi = kind === 'clips';
        ui.multiTracks = kind === 'tracks';
        renderMultiBanner();
    }
    function renderMultiBanner() {
        if (!el.multi) return;
        var on = !!(ui.multi || ui.multiTracks);
        el.multi.hidden = !on;
        if (!on) return;
        var s = sel();
        var n = ui.multi ? model.selItems(s).length : model.selTracks(s).length;
        setText(el.multiText, tx(ui.multi ? 'studio.multi_clip_banner' : 'studio.multi_tracce_banner', { n: n }));
    }
    function haptic(ms) {
        if (root.navigator && root.navigator.vibrate) { try { root.navigator.vibrate(ms); } catch (x) { /* ignore */ } }
    }

    function renderHiddenTracks() {
        var hidden = [];
        for (var t = 0; t < model.ROWS; t++) if (ui.hiddenTracks[t] && trackActive(t)) hidden.push(t);
        el.hiddenBar.hidden = hidden.length === 0;
        el.hiddenTracks.innerHTML = '';
        hidden.forEach(function (t) {
            var button = doc.createElement('button');
            button.type = 'button';
            button.className = 'st-btn st-hidden-track';
            button.setAttribute('data-st-show-track', String(t));
            button.setAttribute('aria-label', tx('studio.mostra_traccia') + (t + 1) + ', ' + model.trackLabel(daw(), t));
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
            showReason(tx('studio.deve_restare_visibile_almeno_una'));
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
    // Metro del brano (units.js): {num, den, groups, barBeats, pulseBeats, text}.
    // E' il metro della battuta 1; coi cambi di metro (meter_map.js) quello di un punto e' meterAt(beat).
    function meterNow() { return units.meterOf(daw()); }
    var mmCache = { key: null, map: null };
    function meterKey() {
        var d = daw();
        return [d.beats_per_measure, d.beat_unit, String(d.beat_groups || ''), JSON.stringify(d.meter_changes || [])].join('|');
    }
    function meterMapNow() {
        var key = meterKey();
        if (mmCache.key !== key) { mmCache.key = key; mmCache.map = MS.meterMap.of(daw()); }
        return mmCache.map;
    }
    function meterAt(b) { return meterMapNow().meterAt(b); }
    function fmtBeat(b) { return meterMapNow().bbt(b).text; }
    // Battuta.pulsazione.sedicesimo della testina, con i cambi di metro.
    function fmtPos(b) { return meterMapNow().bbt(b).text; }

    var scoreAssets = {};
    var scoreSelection = [];
    var scoreNotesVersion = 0;
    var scoreFrameOff = null;
    function loadScoreAsset(path, css) {
        if (!scoreAssets[path]) {
            scoreAssets[path] = new Promise(function (resolve, reject) {
                var asset = doc.createElement(css ? 'link' : 'script');
                if (css) { asset.rel = 'stylesheet'; asset.href = path; }
                else asset.src = path;
                asset.onload = resolve;
                asset.onerror = function () { asset.remove(); reject(new Error(path)); };
                doc.head.appendChild(asset);
            }).catch(function (err) { delete scoreAssets[path]; throw err; });
        }
        return scoreAssets[path];
    }

    function scoreTrackIds() {
        var s = sel(), ids = model.selTracks(s);
        if (s.kind === 'clip') ids = model.selectedItems(daw(), s).map(function (item) { return item.track; });
        if (s.kind === 'range') ids = [s.track];
        ids = Array.from(new Set(ids.filter(function (t) { return Number.isInteger(t) && trackActive(t); })));
        if (ids.length) scoreSelection = ids.sort(function (a, b) { return a - b; });
        return scoreSelection.filter(trackActive);
    }

    // opts.chordSrc: 'song' (default) = gli accordi vengono da tutte le tracce MIDI attive, anche mutate o non mostrate:
    // le altre tracce finiscono in `hidden` (non si disegnano, servono solo agli accordi).
    function scoreTracks(opts) {
        var d = daw(), ids = scoreTrackIds(), list = [], hidden = [];
        var noteTracks = ui.noteMap && ui.noteMap.tracks || {};
        var sm = MS.scoreModel;
        ids.forEach(function (t) {
            if (model.isAudio(t)) return;
            var name = model.trackLabel(d, t), color = trackColor(d, t);
            var notes = noteTracks[t] ? noteTracks[t].notes : [];
            var live = ui.recNotes && ui.recNotes[t];
            if (live && live.length) notes = notes.concat(live.map(function (n) {
                return [n[2], n[0], n[1] === null ? n[0] + 0.25 : n[1]];
            }));
            function add(id, rows, drums) {
                list.push({ id: id, name: name, color: color, notes: rows, sig: sm.signature(rows), drums: drums });
            }
            if (t === 9) { add(t, notes, true); return; }
            var clips = model.clipsOf(d, t).filter(function (c) { return c.drums; });
            if (!clips.length) { add(t, notes, false); return; }
            var pitched = [], hits = [];
            notes.forEach(function (n) {
                var drum = clips.some(function (c) { return n[1] >= c.start_beat && n[1] < c.end_beat; });
                (drum ? hits : pitched).push(n);
            });
            if (pitched.length) add(t, pitched, false);
            add(t + '-drums', hits, true);
        });
        if (list.length && !(opts && opts.chordSrc === 'tracks')) {
            for (var t = 0; t < 16; t++) {
                if (ids.indexOf(t) >= 0 || t === 9 || !trackActive(t) || model.isAudio(t)) continue;
                var rows = noteTracks[t] ? noteTracks[t].notes : [];
                var clips = model.clipsOf(d, t).filter(function (c) { return c.drums; });
                if (clips.length) rows = rows.filter(function (n) {
                    return !clips.some(function (c) { return n[1] >= c.start_beat && n[1] < c.end_beat; });
                });
                if (rows.length) hidden.push({ id: t, sig: sm.signature(rows), notes: rows, hidden: true });
            }
        }
        return { list: list, hidden: hidden, audioOnly: ids.length > 0 && !list.length };
    }

    function scoreBars(end, limit) {
        var map = meterMapNow(), bars = [];
        for (var start = 0; start < end && bars.length < limit;) {
            var bar = map.barAt(start), m = bar.meter;
            bars.push({ index: bar.index, start: bar.start, length: bar.length, num: m.num, den: m.den,
                groups: m.groups || units.defaultGroups(m.num, m.den) });
            start = bar.start + bar.length;
        }
        return bars;
    }

    function syncScore() { if (ui.score && ui.score.isOpen() && visible()) ui.score.sync(); }
    function showScore(on, remember) {
        if (!on) {
            if (scoreFrameOff) { scoreFrameOff(); scoreFrameOff = null; }
            if (ui.score) ui.score.close();
            el.scoreBtn.setAttribute('aria-pressed', 'false');
            if (remember) state.setPref('score.open', false);
            return;
        }
        if (!visible() || ui.scoreLoading || (ui.score && ui.score.isOpen())) return;
        ui.scoreLoading = true;
        el.scoreBtn.disabled = true;
        Promise.all([
            loadScoreAsset('/static/css/score.css', true),
            loadScoreAsset('/static/js/score_model.js').then(function () { return loadScoreAsset('/static/js/score_view.js'); })
        ]).then(function () {
            if (!visible()) return;
            if (!ui.score) ui.score = MS.scoreView.mount(el.score, {
                tx: tx, tracks: scoreTracks, bars: scoreBars, visible: visible, playing: isActive,
                posBeat: function () { return isActive() ? posBeat() : cursorOrPlayhead(); },
                bbt: fmtPos, seek: seekBeat,
                signature: function () {
                    var d = daw();
                    var ids = scoreTrackIds();
                    return JSON.stringify([d.revision, scoreNotesVersion, meterKey(), ids.map(function (t) {
                        return [t, model.trackLabel(d, t), trackColor(d, t)];
                    })]);
                },
                close: function () { showScore(false, true); el.scoreBtn.focus(); },
                togglePlay: function () { onTransport(transport().is_recording ? 'stop' : 'play'); },
                stop: function () { onTransport('stop'); },
                getPref: state.getPref, setPref: state.setPref
            });
            ui.score.open();
            if (state.onFrame) scoreFrameOff = state.onFrame(ui.score.frame);
            el.scoreBtn.setAttribute('aria-pressed', 'true');
            if (remember) state.setPref('score.open', true);
        }).catch(function (err) {
            showScore(false, false);
            root.console.error('[score] apertura', err);
            toast(tx('score.errore'), 'error');
        }).finally(function () { ui.scoreLoading = false; el.scoreBtn.disabled = false; });
    }
    function trackLayout() { return model.trackGeometry(ui.rowSizes, hiddenNow(), laneExtra(), ui.zoomY); }
    function laneExtra() { var ex = []; if (lanes) for (var t = 0; t < 16; t++) ex[t] = lanes.extra(t); return ex; }

    // Sorgente e suono nell'intestazione (stessi dati del mixer di Suona): "Pi · Grand Piano", "Tastiera", alias.
    function headSound(t) {
        var pp = MS.partPanel;
        var part = state.getPart ? state.getPart(t) : null;
        if (!part || !pp) return { src: '', snd: '', kind: 'pi', kit: null };
        var d = part.destination || {};
        var inAlias = part.input ? part.input.device_alias : null;
        var kind = d.kind !== 'external' ? 'pi' : d.device_alias === 'organ' ? 'organ' : d.device_alias === 'mug73' ? 'mug73'
            : d.device_alias === 'epiano' ? 'epiano' : d.device_alias === 'solina' ? 'solina' : d.device_alias === 'mellotron' ? 'mellotron' : d.device_alias === 'dx7' ? 'dx7' : d.device_alias === 'amsynth' ? 'amsynth' : d.device_alias === 'matdrum' ? 'matdrum'
            : d.device_alias === 'cguitar' ? 'cguitar' : (inAlias && d.device_alias === inAlias ? 'keyboard' : 'external');
        // organo: il legno dice gia' "organo", la pillola nomina solo la tastiera (come nel mobile di Suona)
        var manual = ['live.organo_man_sup', 'live.organo_man_inf', 'live.organo_man_ped'][d.channel];
        var src = kind === 'pi' ? 'Pi' : kind === 'keyboard' ? tx('studio.tastiera_2') : kind === 'mug73' ? 'Mug-73'
            : kind === 'organ' ? tx(manual || 'live.organo') : kind === 'epiano' ? 'E-Piano' : kind === 'solina' ? 'Solina' : kind === 'mellotron' ? 'Mellotron' : kind === 'dx7' ? 'DX7' : kind === 'amsynth' ? 'Amsynth' : kind === 'matdrum' ? 'Matdrum'
            : kind === 'cguitar' ? tx('guitar.classica_breve') : (d.device_alias || tx('studio.esterno'));
        var title = pp.soundTitle(part, pp.instruments && pp.instruments.loaded ? pp.instruments.list : null);
        return { src: src, snd: title.name, kind: kind, kit: title.kit || null };   // kit: batteria AVL (Pearl, Zeppelin) sul canale 10
    }
    // Voce del DX7 (unica per tutto il sistema): letta la prima volta che una traccia lo usa, poi seguita.
    var dx7Voice = null, dx7Watching = false;
    function dx7VoiceText() {
        var DX = MS.dx7Panel;
        if (!dx7Watching && DX && DX.watchVoice) {
            dx7Watching = true;
            DX.watchVoice(api, function (v) {
                dx7Voice = v;
                if (!visible() || !el.rows) return;
                Array.prototype.forEach.call(el.rows.querySelectorAll('.st-head[data-inst="dx7"]'), function (h) {
                    renderHeadSound(h, Number(h.getAttribute('data-st-head')));
                });
            });
        }
        return dx7Voice ? dx7Voice.name : '';
    }
    function renderHeadSound(head, t) {
        var hs = headSound(t);
        var srcEl = head.querySelector('.st-head-src');
        if (head.krChip) head.krChip.update(state.getPart ? state.getPart(t) : null, trackColor(daw(), t));
        setText(srcEl, hs.src);
        if (srcEl.getAttribute('data-src') !== hs.kind) srcEl.setAttribute('data-src', hs.kind);
        // organo, Mug-73, piano elettrico e DX7: l'intestazione prende il "mobile" dello strumento (studio.css, come nel mixer di Suona)
        var inst = hs.kind === 'organ' || hs.kind === 'mug73' || hs.kind === 'epiano' || hs.kind === 'dx7' ? hs.kind : null;
        if (head.getAttribute('data-inst') !== inst) { if (inst) head.setAttribute('data-inst', inst); else head.removeAttribute('data-inst'); }
        // batteria MatSynth: l'intestazione prende i colori del kit (studio.css, come nel pannello di Suona)
        if (head.getAttribute('data-kit') !== hs.kit) { if (hs.kit) head.setAttribute('data-kit', hs.kit); else head.removeAttribute('data-kit'); }
        // DX7: il nome della voce in uso, nel piccolo LCD verde dell'intestazione (studio.css)
        var snd = hs.kind === 'dx7' ? dx7VoiceText() : hs.kind === 'keyboard' || hs.kind === 'epiano' || hs.kind === 'solina' || hs.kind === 'mellotron' || hs.kind === 'amsynth' || hs.kind === 'matdrum'
            || hs.kind === 'cguitar' ? '' : hs.snd;
        setText(head.querySelector('.st-head-snd'), snd);
        var vol = head.querySelector('.st-head-vol');
        if (doc.activeElement !== vol && !ui.ccTimers[t]) {
            var p = state.getPart ? state.getPart(t) : null;
            var v = String(p && p.cc && p.cc[7] !== undefined ? p.cc[7] : 100);
            if (vol.value !== v) vol.value = v;
        }
    }
    // Larghezza intestazione: piu' stretta sul telefono (corsie piu' larghe).
    // Intestazioni tracce: larghezza scelta dall'utente (trascinando la maniglia nel righello), una per fascia
    // di schermo: stretta (<=767 px, predefinita 200) e larga (predefinita 236).
    function headBand() { return root.matchMedia && root.matchMedia('(max-width: 767px)').matches ? 'narrow' : 'wide'; }
    function headWidth() {
        var band = headBand(), def = band === 'narrow' ? 200 : 236;
        return model.clampPanel('head', state.getPref('studio.headW.' + band, def)) || def;
    }
    function applyHeadW(w) {
        HEAD_W = w;
        el.root.style.setProperty('--st-head', w + 'px');
        el.root.classList.toggle('is-head-narrow', w < 200);
        ui.laneW = null;
    }

    // Larghezza delle corsie visibile, misurata solo quando cambia la disposizione (dettagli aperti/chiusi,
    // resize, maniglie), non a ogni tick del trasporto. Con la vista nascosta non si mette in cache.
    function laneW() {
        if (ui.laneW) return ui.laneW;
        var cw = el.scroll.clientWidth;
        if (!cw) return Math.max(0, cw - HEAD_W);
        var ir = ui.inspector && !el.inspector.hidden ? el.inspector.getBoundingClientRect() : null;
        ui.laneW = model.visibleLaneWidth(cw, HEAD_W, el.scroll.getBoundingClientRect(), ir);
        return ui.laneW;
    }

    // Dettagli (inspector): a destra come cassetto (larghezza in px) o in basso come foglio (altezza in %
    // della zona di lavoro), secondo la stessa media query del CSS.
    function inspIsSheet() {
        return !!(root.matchMedia && root.matchMedia('(max-width: 700px), (max-width: 1023px) and (orientation: portrait)').matches);
    }
    function workW() { return el.work ? el.work.clientWidth : 0; }
    function applyInspW(w) {
        var v = model.clampPanel('inspW', w, workW());
        if (v === null) el.root.style.removeProperty('--st-insp-w'); else el.root.style.setProperty('--st-insp-w', v + 'px');
        ui.laneW = null;
    }
    function applyInspH(pct) {
        var v = model.clampPanel('inspH', pct);
        if (v === null) el.root.style.removeProperty('--st-insp-h'); else el.root.style.setProperty('--st-insp-h', v + '%');
        ui.laneW = null;
    }
    function applyPanelSizes() {
        var w = state.getPref('studio.inspW', null), h = state.getPref('studio.inspH', null);
        applyInspW(w === null ? NaN : w);
        applyInspH(h === null ? NaN : h);
    }

    // Maniglia di ridimensionamento: dito, mouse o penna (pointer events). L'anteprima segue il dito a un
    // aggiornamento per frame; la misura si salva solo al rilascio. Doppio tocco = misura predefinita.
    function makeResizer(handle, o) {
        var drag = null, raf = 0;
        handle.addEventListener('pointerdown', function (e) {
            if (e.button > 0) return;
            e.preventDefault();
            e.stopPropagation();
            drag = { id: e.pointerId, x: e.clientX, y: e.clientY, v0: o.get(), v: null };
            try { handle.setPointerCapture(e.pointerId); } catch (err) { /* puntatore gia' rilasciato */ }
            handle.classList.add('is-dragging');
        });
        handle.addEventListener('pointermove', function (e) {
            if (!drag || e.pointerId !== drag.id) return;
            drag.v = o.compute(drag.v0, e.clientX - drag.x, e.clientY - drag.y);
            if (raf) return;
            raf = root.requestAnimationFrame(function () { raf = 0; if (drag && drag.v !== null) o.apply(drag.v); });
        });
        function end(e) {
            if (!drag || e.pointerId !== drag.id) return;
            var v = drag.v;
            drag = null;
            handle.classList.remove('is-dragging');
            if (v !== null) { o.apply(v); o.commit(v); }
        }
        handle.addEventListener('pointerup', end);
        handle.addEventListener('pointercancel', end);
        // Dentro l'etichetta del righello un clic aprirebbe il menu dello snap.
        handle.addEventListener('click', function (e) { e.preventDefault(); e.stopPropagation(); });
        handle.addEventListener('dblclick', function (e) { e.preventDefault(); e.stopPropagation(); o.reset(); });
    }

    function wireResizers() {
        var headGrip = $('st-head-grip'), inspGrip = $('st-insp-grip');
        if (headGrip) makeResizer(headGrip, {
            get: function () { return HEAD_W; },
            compute: function (v0, dx) { return model.clampPanel('head', v0 + dx); },
            apply: function (v) { if (v !== HEAD_W) { applyHeadW(v); if (visible()) renderAll(); } },
            commit: function (v) { state.setPref('studio.headW.' + headBand(), v); },
            reset: function () {
                state.setPref('studio.headW.' + headBand(), undefined);
                applyHeadW(headWidth());
                if (visible()) renderAll();
            }
        });
        if (inspGrip) makeResizer(inspGrip, {
            get: function () {
                var r = el.inspector.getBoundingClientRect();
                if (!inspIsSheet()) return r.width;
                var h = el.work.clientHeight;
                return h ? 100 * r.height / h : 60;
            },
            compute: function (v0, dx, dy) {
                if (!inspIsSheet()) return model.clampPanel('inspW', v0 - dx, workW());
                var h = el.work.clientHeight;
                return model.clampPanel('inspH', h ? v0 - 100 * dy / h : v0);
            },
            apply: function (v) { if (inspIsSheet()) applyInspH(v); else applyInspW(v); scheduleCanvas(); },
            commit: function (v) { state.setPref(inspIsSheet() ? 'studio.inspH' : 'studio.inspW', v); },
            reset: function () {
                state.setPref(inspIsSheet() ? 'studio.inspH' : 'studio.inspW', undefined);
                applyPanelSizes();
                scheduleCanvas();
            }
        });
    }

    function showReason(text) {
        setText(el.reason, text || '');
        clearTimeout(ui.reasonTimer);
        if (text) ui.reasonTimer = setTimeout(function () { setText(el.reason, ''); }, 4000);
    }

    /* ── Rete: comandi serializzati ─────────────────────────────────── */
    function errorText(r) {
        if (r.unknown_outcome) return tx('studio.esito_non_confermato_controlla_lo');
        var e = r.error || {};
        if (e.code === 'REVISION_CONFLICT') return tx('studio.il_progetto_e_cambiato_stato');
        if (e.code === 'TRANSPORT_ACTIVE') return tx('studio.ferma_play_record_prima_di');
        if (e.code === 'RECORDING_ACTIVE') return tx('studio.non_disponibile_durante_il_record');
        if (e.code === 'EMPTY_CLIPBOARD') return tx('studio.appunti_vuoti');
        if (e.code === 'TRACK_LIMIT') return tx('studio.al_massimo_16_tracce');
        if (e.code === 'LAST_TRACK') return tx('studio.deve_restare_almeno_una_traccia');
        if (e.code === 'DRUM_LOCKED') return tx('drummer.errore_bloccata');
        return e.message || tx('studio.operazione_non_riuscita');
    }

    function refreshState() {
        return api.request('GET', '/api/daw/state').then(function (r) {
            if (r.ok && r.body && r.body.data) state.ingestDawState(r.body.data);
        });
    }

    // Una sola modifica alla volta. `after(body)` riceve il corpo della risposta riuscita.
    function edit(req, label, after) {
        if (ui.busy) { showReason(tx('studio.attendi_la_risposta_del_comando')); return Promise.resolve(null); }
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
        for (var t = 0; t < model.ROWS; t++) {
            var row = doc.createElement('div');
            row.className = 'st-row';
            row.setAttribute('data-track', t);
            if (model.isAudio(t)) {
                row.className = 'st-row st-row-audio';
                row.innerHTML = '<div class="st-head" data-st-head="' + t + '">' + MS.studioAudio.headHtml(t, audioId(t) + 1) + '</div>' +
                    '<div class="st-lane" data-st-lane="' + t + '"><div class="st-range" hidden></div></div>';
                frag.appendChild(row);
                continue;
            }
            row.innerHTML =
                '<div class="st-head" data-st-head="' + t + '">' +
                '<span class="st-head-color"></span>' +
                '<div class="st-head-main">' +
                '<button type="button" class="st-head-name" data-st-select-track="' + t + '"><span class="st-head-num">' + (t + 1) + '</span><span class="st-led" aria-hidden="true"></span><span class="st-head-label"></span></button>' +
                '<button type="button" class="st-head-sound" data-st-sound-track="' + t + '" title="' + tx('studio.suono_traccia_tocca') + '"><span class="st-head-src" title="' + tx('ipk.tocca_per_scegliere') + '"></span><span class="st-head-snd"></span></button>' +
                '<input type="range" class="st-head-vol pp-range" min="0" max="127" value="100" data-st-vol="' + t + '" aria-label="' + tx('studio.volume_traccia_n', { n: t + 1 }) + '">' +
                '<button type="button" class="st-auto-btn" data-st-auto="' + t + '" aria-pressed="false" title="' + tx('studio.auto_pulsante') + '" aria-label="' + tx('studio.auto_pulsante_n', { n: t + 1 }) + '"><i class="fas fa-chart-line" aria-hidden="true"></i></button>' +
                '</div>' +
                '<div class="st-head-btns">' +
                '<button type="button" class="st-mini st-arm" data-st-flag="arm" data-t="' + t + '" aria-pressed="false" aria-label="' + tx('studio.arma_traccia_n', { n: t + 1 }) + '">R</button>' +
                '<button type="button" class="st-mini st-mute" data-st-flag="mute" data-t="' + t + '" aria-pressed="false" aria-label="' + tx('studio.muto_traccia_n', { n: t + 1 }) + '">M</button>' +
                '<button type="button" class="st-mini st-solo" data-st-flag="solo" data-t="' + t + '" aria-pressed="false" aria-label="' + tx('studio.solo_traccia_n', { n: t + 1 }) + '">S</button>' +
                '</div></div>' +
                '<div class="st-lane" data-st-lane="' + t + '"><div class="st-range" hidden></div></div>';
            frag.appendChild(row);
        }
        el.rows.appendChild(frag);
        el.rowEls = el.rows.querySelectorAll('.st-row');
        buildKeysChips();
    }

    // Estensione tastiera (keys_range.js): etichetta sotto i pulsanti R M S delle sole tracce MIDI.
    function buildKeysChips() {
        if (!MS.keysRange) return;
        for (var t = 0; t < model.ROWS; t++) {
            if (model.isAudio(t)) continue;
            var head = el.rowEls[t].firstChild, btns = head.querySelector('.st-head-btns');
            head.krChip = MS.keysRange.chip(t, { api: api, state: state, pp: MS.partPanel, say: showReason });
            btns.classList.add('has-kr');
            btns.appendChild(head.krChip.el);
        }
    }

    function buildSwatches() {
        var html = '';
        model.TRACK_PALETTE.forEach(function (c, i) {
            html += '<button type="button" class="st-swatch" data-st-color="' + i + '" style="background:' + c + '" aria-label="' + tx('studio.colore_n', { n: i + 1 }) + '" aria-pressed="false"></button>';
        });
        el.swatches.innerHTML = html;
    }

    /* ── Render ──────────────────────────────────────────────────────── */
    function trackColor(d, t) {
        if (model.isAudio(t)) return model.TRACK_PALETTE[(audioId(t) * 3 + 1) % 16];
        var idx = d.track_colors && d.track_colors[t] !== undefined ? d.track_colors[t] : t;
        return model.TRACK_PALETTE[((idx % 16) + 16) % 16];
    }
    function flag(d, key, t) { return !!(d[key] && (d[key][t] || d[key][String(t)])); }

    function renderTracks() {
        var d = daw(), s = sel();
        var selRows = model.selTracks(s).length > 1 ? model.selTracks(s) : [];   // piu' tracce: bagliore su ognuna
        var inGroup = model.selItems(s).length > 1;
        var width = Math.ceil(ui.totalBeats * ui.ppb);
        var geometry = trackLayout();
        el.content.style.width = (HEAD_W + width) + 'px';
        var mt = units.meterOf(d);                                                // pulsazione: in /8 l'ottavo
        var freeGrid = !meterMapNow().isConstant;           // coi cambi di metro battute e pulsazioni le disegna il canvas
        el.content.style.setProperty('--st-bar-color', freeGrid ? 'transparent' : 'rgba(255, 255, 255, 0.20)');
        el.content.style.setProperty('--st-beat-color', freeGrid ? 'transparent' : 'rgba(255, 255, 255, 0.11)');
        el.content.style.setProperty('--st-beat', (ui.ppb * mt.pulseBeats) + 'px');
        el.content.style.setProperty('--st-measure', (ui.ppb * mt.barBeats) + 'px');
        var subGrid = ui.snap > 0 && ui.snap < mt.pulseBeats && ui.snap * ui.ppb >= 8;        // stessa soglia dell'editor note
        el.content.style.setProperty('--st-sub', (subGrid ? ui.snap * ui.ppb : ui.ppb * mt.pulseBeats) + 'px');
        el.content.style.setProperty('--st-sub-color', subGrid ? 'rgba(255, 255, 255, 0.06)' : 'transparent');
        for (var t = 0; t < model.ROWS; t++) {
            var row = el.rowEls[t];
            var rowHeight = geometry.heights[t];
            row.hidden = isHidden(t);
            row.style.height = rowHeight + 'px';
            var size = rowHeight < model.TRACK_SIZES.medium - 8 ? 'compact' : rowHeight >= model.TRACK_SIZES.large - 10 ? 'large' : 'medium';
            if (row.getAttribute('data-size') !== size) row.setAttribute('data-size', size);   // CSS: suono/volume secondo l'altezza vera
            var color = trackColor(d, t);
            var head = row.firstChild;
            head.firstChild.style.background = color;
            if (head.getAttribute('data-c') !== color) { head.setAttribute('data-c', color); head.style.setProperty('--st-row-c', color); }   // CSS: traccia selezionata
            setText(head.querySelector('.st-head-label'), model.trackLabel(d, t));
            if (model.isAudio(t)) renderAudioHead(d, row, head, t);
            else renderHeadSound(head, t);
            ['arm', 'mute', 'solo'].forEach(function (f) {
                var b = head.querySelector('[data-st-flag="' + f + '"]');
                var on = trackFlag(d, f, t);
                if (b.getAttribute('aria-pressed') !== String(on)) b.setAttribute('aria-pressed', String(on));
            });
            row.classList.toggle('is-selected', s.kind !== 'none' && s.track === t);
            row.classList.toggle('is-multi', selRows.indexOf(t) >= 0);
            var lane = row.lastChild;
            lane.style.width = width + 'px';
            lane.style.height = rowHeight + 'px';
            var clips = model.clipsOf(d, t);
            var a = model.audioTrack(d, t);
            var sig = ui.ppb + '|' + rowHeight + '|' + color + '|' + JSON.stringify(clips) + (a ? JSON.stringify(a.clips) : '');
            if (ui.rowSig[t] !== sig) {
                ui.rowSig[t] = sig;
                renderClips(lane, t, clips, color, rowHeight);
            }
            var nodes = lane.querySelectorAll('.st-clip');
            for (var i = 0; i < nodes.length; i++) {
                var on = model.isClipSelected(s, t, Number(nodes[i].getAttribute('data-clip')));
                nodes[i].classList.toggle('in-group', on && inGroup);     // gruppo: niente maniglie, bagliore comune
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
        if (lanes) lanes.layout(HEAD_W + width, el.scroll.clientWidth - HEAD_W);
        renderHiddenTracks();
        // "+ Traccia" sotto l'ultima intestazione (come GarageBand); sparisce a 16 tracce, spento durante il Record.
        el.addRow.hidden = activeCount() >= 16 && audioCount() >= ((d.audio && d.audio.max) || 8);
    }

    function renderAudioHead(d, row, head, t) {
        var a = model.audioTrack(d, t);
        var vol = head.querySelector('.st-head-vol');
        if (a && doc.activeElement !== vol && !ui.ccTimers[t] && vol.value !== String(a.volume)) vol.value = String(a.volume);
        if (!a || d.audio.armed !== a.id) MS.studioAudio.setLevel(row, 0);
        var load = head.querySelector('.st-au-load');
        load.disabled = !!(transport().is_playing || transport().is_recording);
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
            div.setAttribute('aria-label', (c.name || 'Clip ' + c.id) + tx('studio.da') + fmtBeat(c.start_beat) + ' a ' + fmtBeat(c.end_beat));
            var g = clipRect(it, rowHeight);
            div.style.left = g.x + 'px';
            div.style.width = g.w + 'px';
            div.style.top = g.y + 'px';
            div.style.height = g.h + 'px';
            div.style.borderColor = color;
            div.style.setProperty('--st-clip-color', color);
            div.innerHTML = '<span class="st-clip-handle st-clip-handle-l" data-st-handle="start" aria-hidden="true"></span><span class="st-clip-name"></span><span class="st-clip-handle" data-st-handle="end" aria-hidden="true"></span>';
            div.querySelector('.st-clip-name').textContent = c.name || ('Clip ' + c.id);
            if (c.drums) div.classList.add('st-clip-drums');
            if (c.drums && c.drums.locked) {
                div.classList.add('st-clip-locked');           // le note restano queste: lucchetto accanto al nome
                div.setAttribute('aria-label', div.getAttribute('aria-label') + ', ' + tx('drummer.clip_bloccata'));
            }
            if (model.isAudio(t)) {
                div.classList.add('st-clip-audio');
                MS.studioAudio.paintClip(div, daw(), c.id, g.w, g.h, color, function () { ui.rowSig[t] = null; renderTracks(); });
            }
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
        var active = !!(t.is_playing || t.is_recording);
        // Segue il cursore in Play/Record e, appena si ferma (es. ritorno al punto di
        // partenza del Rec), riporta in vista la posizione.
        if (ui.follow && (active || ui.wasActive) && !ui.drag) {
            var viewW = laneW();          // senza la parte coperta dai dettagli: la linea non finisce sotto il cassetto
            if (x < sl || x > sl + viewW - 24) el.scroll.scrollLeft = Math.max(0, x - 24);
        }
        ui.wasActive = active;
    }

    /* In Play il pannello del batterista mostra la clip che sta suonando: se e' selezionata una clip batterista e
     * il cursore entra in un'altra clip batterista della stessa traccia, la selezione passa a quella (cosi' i
     * comandi mostrano e cambiano le sue impostazioni). Non mentre si tocca il pannello o si trascina una clip. */
    function followDrumClip() {
        var t = transport();
        if (!t.is_playing || t.is_recording || !ui.inspector || ui.tab !== 'clip' || ui.drag || ui.drumsTouch) return;
        if (el.drums && el.drums.contains(doc.activeElement) && doc.activeElement.tagName === 'INPUT') return;
        var next = model.drumFollowSelection(daw(), sel(), posBeat());
        if (next) state.setSelection(next);
    }

    function renderTransport() {
        var t = transport(), d = daw();
        var b = posBeat();
        setText(el.bbt, fmtPos(b));
        setText(el.time, units.formatTime(posSec()));
        var playing = !!t.is_playing, rec = !!t.is_recording;
        el.play.classList.toggle('is-on', playing && !rec);
        el.record.classList.toggle('is-on', rec);
        setText(el.play.querySelector('.st-btn-label'), playing && !rec ? tx('studio.pausa') : 'Play');
        var icon = el.play.querySelector('i');
        if (icon) icon.className = playing && !rec ? 'fas fa-pause' : 'fas fa-play';
        el.play.setAttribute('aria-label', playing && !rec ? tx('studio.pausa') : 'Play');
        el.play.disabled = rec;                                   // in Record c'e' solo Stop (piano: niente pausa)
        el.record.disabled = playing && !rec;
        var counting = !!d.is_counting_in;
        el.record.classList.toggle('is-counting', counting);
        el.record.setAttribute('aria-label', counting ? tx('studio.annulla_il_preconteggio') : rec ? tx('studio.ferma_la_registrazione') : 'Record' + (countIn() ? tx('studio.con_preconteggio_di') + countInText() : ''));
        var tgt = rec || counting ? null : recTarget();
        setText(el.record.querySelector('.st-btn-label'), counting ? tx('studio.preconteggio') : tgt === null ? tx('studio.rec')
            : model.isAudio(tgt) ? tx('audio.rec_a') + (audioId(tgt) + 1) : tx('studio.rec_p') + (tgt + 1));
        var ci = $('st-rec-ci');
        ci.hidden = !countIn() || counting || rec;
        setText(ci, String(countIn()));
        if (counting) el.play.disabled = true;
        renderHistory(playing || rec);
        el.bpm.disabled = playing || rec;
        Array.prototype.forEach.call(doc.querySelectorAll('[data-bpm-step]'), function (b) { b.disabled = playing || rec; });
        if (playing || rec) bpmStepStop();
        el.meter.disabled = playing || rec;
        el.click.setAttribute('aria-pressed', String(!!d.metronome_enabled));
        el.loop.setAttribute('aria-pressed', String(!!d.loop_enabled));
        el.muteLive.setAttribute('aria-pressed', String(d.mute_live === 'song'));
        if (doc.activeElement !== el.bpm && ui.bpmPending == null && d.bpm && String(Math.round(d.bpm)) !== el.bpm.value) el.bpm.value = String(Math.round(d.bpm));
        var mt = units.meterOf(d);
        if (d.beats_per_measure) syncMeterSelect(mt);
        setText(el.tempoBpm, ui.bpmPending != null ? String(ui.bpmPending) : String(chipBpm()));
        var unitNote = $('st-tempo-unit');                // in /8 e /2 il BPM resta in quarti: "♩ = 120"
        if (unitNote) unitNote.hidden = mt.den === 4;
        if (mt.den !== ui.countInDen) fillCountIn(mt);
        var tnote = $('st-bpm-tempo-note');
        if (tnote) tnote.hidden = !Array.isArray(d.tempo);
        var here = meterAt(posBeat());
        setText(el.tempoMeter, here.text);
        el.tempoMeter.classList.toggle('has-changes', !meterMapNow().isConstant);
        if (ui.meterPop) {
            ui.meterPop.render();
            ui.meterPop.renderList($('st-meter-changes'), Math.max(2, meterMapNow().barAt(cursorOrPlayhead()).index + 1));
        }
        el.tempoBtn.disabled = playing || rec;
        if (ui.clickPop) ui.clickPop.render();
        if (ui.loopPop) ui.loopPop.render();
        renderPlayhead();
    }

    /* ── BPM con - / + (barra e popover Tempo): senza scrivere il valore ──
     * Un tocco = 1 BPM; tenendo premuto ripete e dopo un po' va a passi di 5. Il display mostra subito il nuovo
     * valore; si invia una sola volta, a dita ferme (cosi' con clip audio la domanda "adattare?" arriva una volta). */
    var BPM_COMMIT_MS = 700;
    function bpmStep(delta) {
        if (el.bpm.disabled) return;
        var base = ui.bpmPending != null ? ui.bpmPending : (Number(el.bpm.value) || Math.round(daw().bpm || 120));
        if (Math.abs(delta) > 1) base = delta > 0 ? Math.floor(base / 5) * 5 : Math.ceil(base / 5) * 5;   // passi tondi
        var v = Math.max(20, Math.min(300, Math.round(base + delta)));
        ui.bpmPending = v;
        el.bpm.value = String(v);
        setText(el.tempoBpm, String(v));
        var box = el.tempoBtn;
        box.classList.remove('is-bump'); void box.offsetWidth; box.classList.add('is-bump');
        clearTimeout(ui.bpmCommitT);
        ui.bpmCommitT = setTimeout(bpmCommit, BPM_COMMIT_MS);
    }
    function bpmCommit() {
        clearTimeout(ui.bpmCommitT);
        if (ui.bpmPending == null) return;
        if (ui.bpmHold) { ui.bpmCommitT = setTimeout(bpmCommit, BPM_COMMIT_MS); return; }   // ancora premuto
        ui.bpmPending = null;
        if (Math.round(daw().bpm) === Number(el.bpm.value) && !Array.isArray(daw().tempo)) return renderTransport();
        el.bpm.dispatchEvent(new Event('change'));
    }
    function bpmStepStop() {
        if (!ui.bpmHold) return;
        clearTimeout(ui.bpmHold.t);
        ui.bpmHold = null;
    }
    function bindBpmStep(btn) {
        var dir = Number(btn.getAttribute('data-bpm-step')) > 0 ? 1 : -1;
        btn.addEventListener('pointerdown', function (e) {
            if (e.button !== 0 || btn.disabled) return;
            e.preventDefault();
            bpmStepStop();
            var h = ui.bpmHold = { n: 0, t: 0 };
            bpmStep(dir);
            (function again(delay) {
                h.t = setTimeout(function () {
                    if (ui.bpmHold !== h) return;
                    h.n++;
                    bpmStep(h.n > 10 ? dir * 5 : dir);
                    again(h.n > 10 ? 160 : 90);
                }, delay);
            })(420);
        });
        ['pointerup', 'pointercancel', 'pointerleave'].forEach(function (ev) { btn.addEventListener(ev, bpmStepStop); });
        btn.addEventListener('click', function (e) { if (e.detail === 0) { bpmStep(dir); } });   // tastiera (Invio/Spazio)
        btn.addEventListener('contextmenu', function (e) { e.preventDefault(); });                // tocco lungo: niente menu
    }

    // Spia del battito nel display della posizione: lampeggia a ogni movimento, piu' forte sul primo della battuta.
    var lastLedBeat = '';
    function beatLed() {
        var led = el.beatLed;
        if (!led) return;
        var t = transport(), b = t.is_playing || t.is_recording ? String(el.bbt.textContent || '').split('.')[1] || '' : '';
        if (b === lastLedBeat) return;
        lastLedBeat = b;
        led.classList.remove('is-beat', 'is-down');
        if (ui.clickPop) ui.clickPop.beat(b);
        if (!b) return;
        void led.offsetWidth;
        led.classList.add(b === '1' ? 'is-down' : 'is-beat');
    }

    // Annulla/Ripeti in evidenza: il nome dell'ultima azione (es. "Registrazione") compare sotto il pulsante.
    function renderHistory(active) {
        var d = daw();
        var u = d.can_undo ? (d.undo_label || tx('studio.modifica')) : '', r = d.can_redo ? (d.redo_label || tx('studio.modifica')) : '';
        el.undo.disabled = active || !d.can_undo || ui.busy;
        el.redo.disabled = active || !d.can_redo || ui.busy;
        setText($('st-undo-what'), u || tx('shell.annulla'));   // mai vuoto: il pulsante non cambia aspetto
        setText($('st-redo-what'), r || tx('shell.ripeti'));
        el.undo.title = u ? tx('studio.annulla') + u + tx('studio.ctrl_z') : tx('studio.niente_da_annullare');
        el.redo.title = r ? tx('studio.ripeti') + r + tx('studio.ctrl_y') : tx('studio.niente_da_ripetere');
        el.undo.classList.toggle('has-action', !!u);
        el.redo.classList.toggle('has-action', !!r);
    }

    function renderCommands() {
        var states = model.commandStates({ daw: daw(), sel: sel(), transport: transport(), busy: ui.busy, cursorBeat: cursorOrPlayhead() });
        // Le note del batterista si trasportano solo dopo "Converti in MIDI": comando spento, non nascosto.
        // Con piu' clip le clip del batterista si saltano (il server le conta): spento solo se sono tutte cosi'.
        var picked = model.selectedItems(daw(), sel()).filter(function (it) { return !model.isAudio(it.track); });
        if (picked.length && picked.every(function (it) { return it.clip.drums; })) states.transpose = { enabled: false, reason: tx('drummer.solo_dopo_conversione') };
        var btns = el.root.querySelectorAll('[data-st-op]');
        for (var i = 0; i < btns.length; i++) {
            var op = btns[i].getAttribute('data-st-op');
            var st = states[op];
            if (!st) {
                if (op === 'remove_track') {
                    var rec = !!transport().is_recording;
                    st = { enabled: !ui.busy && !rec,
                           reason: rec ? tx('studio.non_disponibile_durante_il_record') : tx('studio.attendi') };
                } else if (op === 'clear_all') st = { enabled: !ui.busy && !transport().is_recording, reason: transport().is_recording ? tx('studio.non_disponibile_durante_il_record') : tx('studio.attendi') };
                else st = { enabled: !ui.busy, reason: tx('studio.attendi_la_risposta_del_comando') };
            }
            btns[i].setAttribute('aria-disabled', String(!st.enabled));
            btns[i].title = st.enabled ? '' : st.reason;
            btns[i].setAttribute('data-reason', st.reason);
        }
        el.addBtn.disabled = !!transport().is_recording || ui.busy;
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
        var many = model.selTracks(s);
        if (many.length > 1) {
            var tf = el.selbar.querySelectorAll('[data-st-cmd="tracks-flag"]');
            for (var q = 0; q < tf.length; q++) {
                var qf = tf[q].getAttribute('data-flag');
                tf[q].setAttribute('aria-pressed', String(many.every(function (t) { return trackFlag(daw(), qf, t); })));
            }
        }
        renderMultiBanner();
        var mixed = model.selectedItems(daw(), s);
        el.selbar.classList.toggle('is-audio', mixed.length > 1 ? mixed.every(function (it) { return model.isAudio(it.track); }) : model.isAudio(s.track));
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
        setText(el.selText, model.describeSelection(daw(), s, daw().beats_per_measure || 4, units.beatsToBBT, daw().beat_unit || 4));
        setText(el.cursorText, tx('studio.cursore') + fmtBeat(cursorOrPlayhead()) + (ui.cursorBeat === null ? tx('studio.posizione_2') : ''));
        renderHistory(isActive());
        syncScore();
    }

    // Tipo di selezione per la barra flottante: one | many | range | track | null (niente selezione).
    function selKind(s) {
        if (!s || s.kind === 'none') return null;
        if (s.kind === 'clip') return model.selItems(s).length > 1 ? 'many' : 'one';
        if (s.kind === 'range') return 'range';
        return model.selTracks(s).length > 1 ? 'tracks' : 'track';
    }

    function renderEmpty() {
        var d = daw();
        var any = false;
        for (var t = 0; t < model.ROWS && !any; t++) any = flag(d, 'has_data', t) || model.clipsOf(d, t).length > 0;
        if (any) ui.emptyDismissed = false;          // il brano ha qualcosa: al prossimo brano vuoto l'avviso torna
        el.empty.hidden = true;  // messaggio "brano vuoto" disattivato
    }
    // L'avviso "Il brano è vuoto" sparisce con un tocco fuori; torna con un nuovo progetto.
    function showEmptyHint() { ui.emptyDismissed = false; if (el.root) renderEmpty(); }

    /* ── Popover (tempo, altre opzioni, quantizza): uno alla volta, chiusi da Esc o da un tocco fuori ── */
    var POPS = { tempo: 'st-tempo-btn', more: 'st-more-btn', quant: 'st-quant-btn', clickpop: 'st-click-more', looppop: 'st-loop-more' };
    function openPop(name, force) {
        var pop = el[name], btn = $(POPS[name]);
        var open = force === undefined ? pop.hidden : !!force;
        Object.keys(POPS).forEach(function (n) {
            if (n !== name && !el[n].hidden) { el[n].hidden = true; $(POPS[n]).setAttribute('aria-expanded', 'false'); }
        });
        if (ui.loopPop && (name !== 'looppop' || !open)) ui.loopPop.flush();   // i punti ancora in attesa partono subito
        pop.hidden = !open;
        btn.setAttribute('aria-expanded', String(open));
        if (open && name === 'clickpop' && ui.clickPop) ui.clickPop.open();
        if (open && name === 'looppop' && ui.loopPop) ui.loopPop.open();
        if (open) {
            // Sotto il pulsante, sempre dentro lo schermo (position: fixed; il tempo vive nella barra in alto).
            var r = btn.getBoundingClientRect(), bw = pop.offsetWidth, bh = pop.offsetHeight;
            var vw = root.innerWidth || doc.documentElement.clientWidth, vh = root.innerHeight || doc.documentElement.clientHeight;
            pop.style.left = Math.max(8, Math.min(r.left, vw - bw - 8)) + 'px';
            pop.style.top = Math.max(8, Math.min(r.bottom + 6, vh - bh - 8)) + 'px';
            var f = pop.querySelector('[data-pop-focus]') || pop.querySelector('input, select, button');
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
        ui.laneW = null;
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
        var hasTrack = s.kind !== 'none';
        if (hasTrack) paintInspectorColor(trackColor(d, s.track));
        el.clipEmpty.hidden = !!one;
        el.clipForm.hidden = !one;
        if (clips.length > 1) setText(el.clipEmpty, clips.length + tx('studio.clip_selezionati_puoi_unirli_con'));
        else setText(el.clipEmpty, tx('studio.tocca_un_clip_per_selezionarlo_2'));
        if (one) {
            var audioClip = model.isAudio(s.track);
            var kind = audioClip ? 'audio' : one.drums ? 'drums' : 'midi';
            if (el.clipForm.getAttribute('data-kind') !== kind) el.clipForm.setAttribute('data-kind', kind);
            setText(el.clipName, one.name || ('Clip ' + one.id));
            setText(el.clipTrack, (audioClip ? '' : (s.track + 1) + ' · ') + model.trackLabel(d, s.track));
            setText(el.clipId, String(one.id));
            setText(el.clipFrom, fmtBeat(one.start_beat));
            setText(el.clipTo, fmtBeat(one.end_beat));
            setText(el.clipLen, fmtLen(one.start_beat, one.end_beat));
            if (doc.activeElement !== el.clipStart) el.clipStart.value = String(one.start_beat);
            if (doc.activeElement !== el.clipEnd) el.clipEnd.value = String(one.end_beat);
            el.clipStart.step = String(ui.snap > 0 ? ui.snap : 0.01);
            el.clipEnd.step = el.clipStart.step;
        }
        drawClipPreview(one, s.track);
        if (MS.studioDrums) MS.studioDrums.update(el.drums, one && !model.isAudio(s.track) ? one : null, s.track, (one ? meterAt(one.start_beat) : meterNow()).barBeats, !!(transport().is_recording || daw().is_counting_in), drumsOptions(s.track));
        el.trackEmpty.hidden = hasTrack;
        el.trackForm.hidden = !hasTrack;
        var audioSel = hasTrack && model.isAudio(s.track);
        el.soundEmpty.hidden = hasTrack;
        el.soundHost.hidden = audioSel;                                  // una traccia audio non ha un suono da scegliere
        renderInspectorAudio(d, s, audioSel);
        if (hasTrack) {
            var size = ui.rowSizes[s.track];
            var sizeName = { compact: tx('studio.compatta'), medium: tx('studio.media'), large: tx('studio.grande') }[size] || tx('studio.media');
            setText(el.trackSize, tx('studio.altezza') + sizeName);
            el.trackSize.setAttribute('aria-label', tx('studio.cambia_altezza_traccia') + sizeName);
            var audio = model.isAudio(s.track);
            el.trackForm.classList.toggle('is-audio', audio);
            setText(el.trackNum, String(audio ? audioId(s.track) + 1 : s.track + 1));
            if (doc.activeElement !== el.trackName) el.trackName.value = audio ? model.trackLabel(d, s.track) : (d.track_names && d.track_names[s.track]) || '';
            var ci = d.track_colors && d.track_colors[s.track] !== undefined ? d.track_colors[s.track] : s.track;
            var sw = el.swatches.children;
            for (var i = 0; i < sw.length; i++) sw[i].setAttribute('aria-pressed', String(i === ci));
            var opts = activeCount() < 16 ? '<option value="new">' + escapeHtml(tx('studio.nuova_traccia')) + '</option>' : '';
            for (var t = 0; t < 16; t++) {
                if (t === s.track || !trackActive(t)) continue;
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

    // Colore della traccia selezionata sui Dettagli: --st-tc e le sue trasparenze (rgba: l'esadecimale con alfa e
    // color-mix() mancano sui tablet vecchi). Si scrive solo quando cambia.
    function paintInspectorColor(color) {
        if (ui.inspColor === color) return;
        ui.inspColor = color;
        var st = el.inspector.style;
        st.setProperty('--st-tc', color);
        [10, 20, 35, 60].forEach(function (a) { st.setProperty('--st-tc-' + a, hexA(color, a / 100)); });
    }

    // Durata di una clip: in battute se sono intere, altrimenti in battiti.
    function fmtLen(a, b) {
        var m = meterMapNow(), ra = m.barAt(a), rb = m.barAt(b), whole = rb.index - ra.index;
        if (whole >= 1 && Math.abs(ra.start - a) < 1e-6 && Math.abs(rb.start - b) < 1e-6) return whole === 1 ? tx('studio.1_battuta') : tx('studio.n_battute', { n: whole });
        return tx('studio.n_battiti', { n: Math.round((b - a) * 100) / 100 });
    }

    // Anteprima della clip selezionata (scheda Clip): un piccolo piano roll nel colore della traccia sulla griglia delle
    // battute, con le note che toccano la clip, nell'estensione delle sue altezze. Si ridisegna solo se cambia la clip, la
    // mappa delle note, il colore o la misura; con la scheda nascosta (larghezza 0) aspetta di essere vista.
    function drawClipPreview(one, t) {
        var cv = el.clipPreview;
        var show = !!one && !model.isAudio(t);
        cv.hidden = !show;
        var w = cv.clientWidth, h = cv.clientHeight;
        if (!show || !w || !h) { ui.previewKey = null; return; }
        var d = daw(), color = trackColor(d, t), mmap = meterMapNow();
        var key = [one.id, one.start_beat, one.end_beat, color, w, h, meterKey(), ui.noteMapRev].join('|');
        if (ui.previewKey === key) return;
        ui.previewKey = key;
        var dpr = Math.min(2, root.devicePixelRatio || 1);
        cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
        var c = cv.getContext('2d');
        c.setTransform(dpr, 0, 0, dpr, 0, 0);
        c.clearRect(0, 0, w, h);
        var a = one.start_beat, b = one.end_beat, kx = w / Math.max(0.25, b - a);
        // griglia: pulsazioni e battute vere (anche coi cambi di metro); troppo fitte = solo le battute
        var ticks = mmap.rulerTicks(a, b, 1e4).filter(function (tk) { return tk.beat >= a - 1e-9 && tk.beat < b - 1e-9; });
        var dense = ticks.length > 96;
        ticks.forEach(function (tk) {
            if (!tk.major && dense) return;
            c.fillStyle = tk.major ? 'rgba(255, 255, 255, 0.14)' : 'rgba(255, 255, 255, 0.05)';
            c.fillRect(Math.round((tk.beat - a) * kx), 0, 1, h);
        });
        var tr = ui.noteMap && ui.noteMap.tracks && (ui.noteMap.tracks[t] || ui.noteMap.tracks[String(t)]);
        var notes = (tr && tr.notes) || [], list = [], lo = 127, hi = 0;
        for (var i = model.firstNoteFrom(notes, a - ((tr && tr.maxLen) || 0)); i < notes.length && notes[i][1] < b; i++) {
            if (notes[i][2] <= a) continue;
            list.push(notes[i]);
            lo = Math.min(lo, notes[i][0]); hi = Math.max(hi, notes[i][0]);
        }
        if (!list.length) return;
        if (hi - lo < 12) { var mid = (hi + lo) / 2; lo = Math.floor(mid - 6); hi = lo + 12; }
        var pad = 6, rowH = (h - 2 * pad) / (hi - lo + 1), th = Math.max(2, Math.min(6, rowH));
        c.fillStyle = color;
        if (list.length <= 300) { c.shadowColor = color; c.shadowBlur = 6; }      // bagliore: solo se le note sono poche
        list.forEach(function (n) {
            var x = Math.max(0, (n[1] - a) * kx), x2 = Math.min(w, (n[2] - a) * kx);
            var y = pad + (hi - n[0]) * rowH + (rowH - th) / 2, nw = Math.max(2, x2 - x - 1);
            if (c.roundRect) { c.beginPath(); c.roundRect(x, y, nw, th, th / 2); c.fill(); } else c.fillRect(x, y, nw, th);
        });
    }
    function refreshClipPreview() {
        if (!ui.inspector || ui.tab !== 'clip') return;
        var s = sel(), clips = model.selectedClips(daw(), s);
        drawClipPreview(clips.length === 1 ? clips[0] : null, s.track);
    }

    // Le parti dell'ispettore che dipendono dal tipo di traccia, e i comandi che ripetono il menu e l'intestazione.
    function renderInspectorAudio(d, s, audioSel) {
        var has = s.kind !== 'none';
        el.inspector.classList.toggle('is-audio', audioSel);
        el.clipOps.hidden = !has;
        if (has) {
            ['arm', 'mute', 'solo'].forEach(function (f) {
                var b = el.inspector.querySelector('[data-st-cmd="track-flag"][data-flag="' + f + '"]');
                b.setAttribute('aria-pressed', String(trackFlag(d, f, s.track)));
            });
            if (doc.activeElement !== el.inspVol && !ui.ccTimers[s.track]) {
                var a = audioSel ? model.audioTrack(d, s.track) : null;
                el.inspVol.value = String(a ? a.volume : partVolume(s.track));
            }
            setText(el.inspVolText, el.inspVol.value);
            MS.studioAudio.paintRange(el.inspVol);
            if (audioSel) inspEq().update(model.audioTrack(d, s.track), false);
            inspMix(s.track);
            el.inspVol.disabled = !audioSel && !volumeAllowed(s.track);      // come il cursore di Suona
            el.inspLoad.setAttribute('data-st-load', String(s.track));
            el.inspLoad.disabled = isActive();
        }
        var showInput = audioSel && ui.tab === 'sound';
        el.soundAudio.hidden = !showInput;
        if (showInput && !ui.inputShown) loadInput();
        ui.inputShown = showInput;
    }

    // EQ della traccia audio selezionata: lo stesso riquadro di Suona, creato alla prima traccia audio aperta.
    function inspEq() {
        if (!ui.eqCard) {
            ui.eqCard = MS.studioAudio.eqCard({ send: function (slot, body) {
                return api.request('PATCH', '/api/audio_tracks/' + slot, body).then(function (r) { if (!r.ok) showReason(r.message); return r; });
            } });
            el.inspEq.appendChild(ui.eqCard.el);
        }
        return ui.eqCard;
    }

    // Send e effetti in serie della traccia selezionata (MIDI o audio): la riga compatta del Mixer, creata al primo uso.
    function inspMix(t) {
        if (!MS.mixStrip || !el.inspMix) return;
        if (!ui.mixBlock) {
            ui.mixBlock = MS.mixStrip.sendsBlock({ index: t, api: api, say: showReason });
            el.inspMix.appendChild(ui.mixBlock.el);
        } else ui.mixBlock.setIndex(t);
    }

    function volumeAllowed(t) {
        var pp = MS.partPanel, part = state.getPart ? state.getPart(t) : null;
        if (!pp || !part) return !!part;
        var dev = pp.isExternal(part) ? pp.devices.get(part.destination.device_alias) : null;
        return pp.allowedControls(part, dev).indexOf(7) >= 0;
    }

    function loadInput() {
        api.request('GET', '/api/audio_input').then(function (r) {
            if (!r.ok || !r.body) return;
            MS.studioAudio.fillInputSelect(el.inputSel, r.body);
            setText(el.inputNote, r.body.restart_needed ? tx('audio.ingresso_dopo_il_riavvio') : '');
        });
    }

    function escapeHtml(s) {
        return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; });
    }

    function mountSound() {
        var s = sel();
        if (s.kind === 'none' || !MS.partPanel || model.isAudio(s.track)) return;
        if (!ui.partPanel) {
            // `browserHost`: il menu dei suoni e' quello di Suona (pannello a destra / a tutto schermo).
            try { ui.partPanel = MS.partPanel.mount(el.soundHost, { partId: s.track, browserHost: el.soundBrowser }); } catch (e) { ui.partPanel = null; return; }
            ui.partPanelTrack = s.track;
        } else if (ui.partPanelTrack !== s.track) {
            ui.partPanel.setPart(s.track);
            ui.partPanelTrack = s.track;
        }
    }

    // Suono della traccia selezionata: dettagli sulla scheda Suono e, sopra, il menu dei suoni.
    // Griglia degli strumenti (instrument_picker.js, regole di Suona) per la traccia `t`, vicino a `anchor`.
    function pickInstrument(t, anchor) {
        var IP = MS.instrumentPicker;
        if (!IP || !MS.partPanel || model.isAudio(t)) return;
        IP.open({ t: t, anchor: anchor, api: api, state: state, pp: MS.partPanel, say: toast });
    }

    function openSounds() {
        if (model.isAudio(sel().track)) { showReason(tx('audio.solo_per_le_note')); return; }
        setTab('sound');
        if (!ui.inspector) setInspector(true);
        mountSound();
        if (ui.partPanel) ui.partPanel.openSearch();
    }

    function partVolume(t) {
        var p = state.getPart ? state.getPart(t) : null;
        var v = p && p.cc ? p.cc[7] : undefined;
        return v === undefined || v === null ? 100 : Number(v);
    }

    function renderAll() {
        if (!el.root) return;
        var sl = sel();
        if (sl.kind !== 'none' && Number.isInteger(sl.track) && !trackActive(sl.track)) state.clearSelection();   // traccia tolta (anche da Annulla/altro tablet)
        ui.totalBeats = model.timelineBeats(daw(), ui.cursorBeat || 0);
        renderTracks();
        renderTransport();
        renderCommands();
        renderInspector();
        renderEmpty();
        scheduleCanvas();
        if (lanes) lanes.refresh();
        if (tempo) tempo.sync();
    }

    /* ── Traccia Tempo (studio_tempo.js) ─────────────────────────────── */
    var tempo = null;
    function initTempo() {
        if (tempo || !MS.studioTempo || !MS.autoLane || !MS.editorModel || !el.root) return;
        tempo = MS.studioTempo.mount({
            daw: daw, transport: transport, ppb: function () { return ui.ppb; }, scrollLeft: function () { return el.scroll.scrollLeft; },
            snap: function () { return ui.snap; }, fmtBeat: fmtBeat, posBeat: posBeat, cursorBeat: function () { return ui.cursorBeat; },
            beatsPerMeasure: function () { return daw().beats_per_measure || 4; }, busy: function () { return ui.busy; },
            beatUnit: function () { return meterAt(cursorOrPlayhead()).den; }, barBeats: function () { return meterAt(cursorOrPlayhead()).barBeats; },
            tempoFxBusy: function () { return ui.tempoFx; }, showReason: showReason,
            edit: function (req) { return edit(req, null, null); }, relayout: function () { ui.laneW = null; scheduleCanvas(); },
            rulerTicks: function (from, to) { return model.rulerTicks(from, to, ui.ppb, meterMapNow()); },
            meterMap: meterMapNow,
            seekPlay: function (beat) {
                return transportCmd('seek_beat', { beat: beat }).then(function (r) {
                    if (!r || !r.ok) return false;
                    return transportCmd('play_start').then(function () { return true; });
                });
            },
            stop: function () { transportCmd('play_stop'); }
        });
        if (tempo) tempo.sync();
    }
    // Il BPM nel chip: con la traccia Tempo quello in vigore alla testina.
    function chipBpm() {
        var d = daw();
        return Array.isArray(d.tempo) ? Math.round(MS.tempoMap.of(d).bpmAt(posBeat()) * 10) / 10 : Math.round(d.bpm || 120);
    }

    /* ── Lane delle automazioni (auto_lane.js) ────────────────────────── */
    var lanes = null;
    function isMugTrack(t) {
        var p = state.get('parts'), items = p && p.items ? p.items : [];
        for (var i = 0; i < items.length; i++) {
            if (items[i].part_id === t) { var dst = items[i].destination; return !!(dst && dst.kind === 'external' && dst.device_alias === 'mug73'); }
        }
        return false;
    }
    // Tracce MIDI con la riga (almeno in parte) dentro l'area visibile: solo per queste si cerca se hanno controlli registrati.
    function visibleTracks() {
        var out = [], box = el.scroll.getBoundingClientRect();
        for (var t = 0; t < 16; t++) {
            var row = el.rowEls[t];
            if (row.hidden) continue;
            var b = row.getBoundingClientRect();
            if (b.height > 0 && b.bottom > box.top && b.top < box.bottom) out.push(t);
        }
        return out;
    }
    function initLanes() {
        if (lanes || !MS.autoLane || !MS.editorModel || !el.rows) return;
        lanes = MS.autoLane.create({
            M: MS.editorModel, api: api, root: el.root, rows: el.rows,
            daw: daw, transport: transport, recording: function () { return !!transport().is_recording; },
            ppb: function () { return ui.ppb; }, scrollLeft: function () { return el.scroll.scrollLeft; }, snap: function () { return ui.snap; },
            clipsOf: function (t) { return model.clipsOf(daw(), t); }, isMug: isMugTrack, fmtBeat: fmtBeat, posBeat: posBeat,
            cursorBeat: function () { return ui.cursorBeat; }, color: function (t) { return trackColor(daw(), t); },
            hidden: isHidden, visible: visible, visibleTracks: visibleTracks,
            contentWidth: function () { return HEAD_W + Math.ceil(ui.totalBeats * ui.ppb); }, viewWidth: function () { return el.scroll.clientWidth - HEAD_W; },
            relayout: renderAll, busy: function () { return ui.busy; }, showReason: showReason,
            edit: function (req) { return edit(req, null, null); }, beatsPerMeasure: function () { return daw().beats_per_measure || 4; },
            barBeats: function () { return meterAt(cursorOrPlayhead()).barBeats; },
            seekPlay: function (beat) {
                return transportCmd('seek_beat', { beat: beat }).then(function (r) {
                    if (!r || !r.ok) return false;
                    return transportCmd('play_start').then(function () { return true; });
                });
            },
            stop: function () { transportCmd('play_stop'); }
        });
        for (var t = 0; t < model.ROWS; t++) {
            if (model.isAudio(t)) continue;
            var node = lanes.buildNode(t), row = el.rowEls[t];
            row.parentNode.insertBefore(node, row.nextSibling);
        }
        renderAll();
    }
    function onAutoClick(b) { if (lanes) lanes.toggle(Number(b.getAttribute('data-st-auto'))); }

    /* ── Canvas: righello e densita' (solo la parte visibile) ────────── */
    function scheduleCanvas() {
        if (ui.rafPending || !visible()) return;
        ui.rafPending = true;
        root.requestAnimationFrame(function () { ui.rafPending = false; drawCanvas(); });
    }

    function drawCanvas() {
        var d = daw();
        if (tempo) tempo.draw();                    // la traccia Tempo scorre con il righello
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
        var lr = shownLoop(), ls = lr.start, le = lr.end;
        if (le > ls) {
            var lx = model.beatToX(ls, ui.ppb) - sl, lw = model.beatToX(le - ls, ui.ppb);
            var on = ui.loopDrag || ui.loopPending || d.loop_enabled;
            g.fillStyle = on ? 'rgba(0,212,255,0.22)' : 'rgba(154,156,176,0.14)';
            g.fillRect(lx, 0, lw, 32);
            g.fillStyle = on ? '#00d4ff' : '#6a6c80';
            g.fillRect(lx, 0, lw, 4);
            g.fillRect(lx, 0, 2, 32);
            g.fillRect(lx + lw - 2, 0, 2, 32);
            g.fillRect(lx, 16, 8, 16);              // maniglie: i due margini si trascinano
            g.fillRect(lx + lw - 8, 16, 8, 16);
        }
        g.font = '11px system-ui, sans-serif';
        var mmap = meterMapNow(), flags = [];
        var ticks = model.rulerTicks(from, to + 1, ui.ppb, mmap);
        ticks.forEach(function (tk) {
            var x = Math.round(model.beatToX(tk.beat, ui.ppb) - sl) + 0.5;
            g.fillStyle = tk.change ? '#c9a2ff' : tk.major ? '#9a9cb0' : '#3a3a52';
            g.fillRect(x, tk.major ? 10 : 22, tk.change ? 2 : 1, tk.major ? 22 : 10);
            if (tk.label) { g.fillStyle = '#e6e6ee'; g.fillText(tk.label, x + 3, 21); }
        });
        // Cambi di metro: bandierina viola col nuovo metro all'inizio della battuta (tocco = la si cambia)
        g.font = 'bold 10px system-ui, sans-serif';
        ticks.forEach(function (tk) {
            if (!tk.change) return;
            var x = Math.round(model.beatToX(tk.beat, ui.ppb) - sl);
            var tw = Math.ceil(g.measureText(tk.change).width) + 10;
            g.save();
            g.shadowColor = 'rgba(179, 136, 255, 0.8)'; g.shadowBlur = 8;
            var grad = g.createLinearGradient(0, 0, 0, 12);
            grad.addColorStop(0, '#d1b3ff'); grad.addColorStop(1, '#8e5cf0');
            g.fillStyle = grad;
            g.beginPath();
            g.moveTo(x, 0); g.lineTo(x + tw, 0); g.lineTo(x + tw - 3, 6); g.lineTo(x + tw, 12); g.lineTo(x, 12); g.closePath();
            g.fill();
            g.restore();
            g.fillStyle = '#1a0b33';
            g.fillText(tk.change, x + 4, 10);
            flags.push({ x0: x - 4, x1: x + tw + 4, bar: Number(tk.label) });
        });
        ui.meterFlags = flags;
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
        if (!mmap.isConstant) {
            // Coi cambi di metro la griglia a ripetizione del CSS non basta: battute e pulsazioni si disegnano qui.
            ticks.forEach(function (tk) {
                var gx = Math.round(model.beatToX(tk.beat, ui.ppb) - sl);
                c.fillStyle = tk.change ? 'rgba(179, 136, 255, 0.45)' : tk.major ? 'rgba(255, 255, 255, 0.20)' : 'rgba(255, 255, 255, 0.11)';
                c.fillRect(gx, 0, tk.change ? 2 : 1, h);
            });
        }
        var nm = ui.noteMap && ui.noteMap.tracks;
        if (nm) {
            for (var t = 0; t < 16; t++) {
                if (isHidden(t)) continue;
                var tr = nm[t] || nm[String(t)];
                var rowHeight = geometry.heights[t];
                var y0 = geometry.tops[t];
                var clips = model.clipsOf(d, t);
                var notes = tr && tr.notes;
                if (notes && notes.length) {
                    c.fillStyle = trackColor(d, t);
                    // Ogni nota e' ritagliata sul rettangolo del proprio clip (bordo escluso), alla sua altezza (come nel
                    // Record): nessuna nota esce dal clip, nemmeno con clip sovrapposti su piu' corsie.
                    model.layoutClips(clips).forEach(function (it) {
                        var cl = it.clip;
                        if (cl.end_beat < from || cl.start_beat > to) return;
                        var r = clipRect(it, rowHeight);
                        var rx = r.x - sl + 2, ry = y0 + r.y + 2, rw = r.w - 4, rh = r.h - 4;
                        if (rw <= 0 || rh <= 0) return;
                        var top = rh > 30 ? ry + 16 : ry + 3;        // sopra le note resta il nome del clip
                        var hh = Math.max(4, ry + rh - 3 - top);
                        c.save();
                        c.beginPath(); c.rect(rx, ry, rw, rh); c.clip();
                        c.globalAlpha = 0.95;
                        var lo = Math.max(cl.start_beat, from - tr.maxLen), hi = Math.min(cl.end_beat, to);
                        for (var i = model.firstNoteFrom(notes, lo); i < notes.length && notes[i][1] <= hi; i++) {
                            var nt = notes[i];
                            if (nt[2] < from || nt[1] >= cl.end_beat) continue;
                            drawNoteBar(c, nt[1], nt[2], nt[0], top, hh, sl);
                        }
                        c.restore();
                    });
                }
                if (notes) {
                    // Note fuori da ogni clip (take in corso, dati vecchi; 6.4): barre tenui sul fondo della corsia.
                    c.fillStyle = trackColor(d, t);
                    c.globalAlpha = 0.4;
                    for (var j = model.firstNoteFrom(notes, from - tr.maxLen); j < notes.length && notes[j][1] <= to; j++) {
                        var nn = notes[j], covered = false;
                        for (var k = 0; k < clips.length; k++) if (nn[1] >= clips[k].start_beat && nn[1] < clips[k].end_beat) { covered = true; break; }
                        if (covered || nn[2] < from) continue;
                        drawNoteBar(c, nn[1], nn[2], nn[0], y0 + 6, Math.max(6, rowHeight - 12), sl);
                    }
                }
            }
            c.globalAlpha = 1;
        }
        drawRecNotes(c, d, geometry, from, to, sl);
        if (lanes) lanes.draw();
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
        for (var t = 0; t < model.ROWS; t++) {
            var show = on && (model.isAudio(t) ? trackFlag(d, 'arm', t) : recArmed(d, t)) && !isHidden(t);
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
    // Una nota come trattino all'altezza della sua nota (24-96): la stessa per il Record in corso e per i clip, cosi'
    // allo Stop il take non cambia aspetto.
    function drawNoteBar(c, a, b, note, top, h, sl) {
        var y = top + h - (Math.max(24, Math.min(96, note)) - 24) / 72 * h;
        c.fillRect(model.beatToX(a, ui.ppb) - sl, y - 1.5, Math.max(2, model.beatToX(b - a, ui.ppb)), 3);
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
        scoreNotesVersion++;
        syncScore();
    }
    function drawRecNotes(c, d, geometry, from, to, sl) {
        if (!ui.recNotes) return;
        var live = !!transport().is_recording, now = posBeat();
        for (var t = 0; t < 16; t++) {
            var arr = ui.recNotes[t];
            if (!arr || !arr.length || isHidden(t)) continue;
            var y0 = geometry.tops[t] + 6, hh = Math.max(6, geometry.heights[t] - 12);
            c.fillStyle = trackColor(d, t);
            c.globalAlpha = 0.95;
            for (var i = 0; i < arr.length; i++) {
                var a = arr[i][0], b = arr[i][1] === null ? (live ? now : a) : arr[i][1];
                if (b < from || a > to) continue;
                drawNoteBar(c, a, b, arr[i][2], y0, hh, sl);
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
        for (var t = 0; t < model.ROWS; t++) parts.push(isHidden(t) ? 'h' : JSON.stringify(model.clipsOf(d, t)) + trackColor(d, t));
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
        for (var k = 0; k < model.ROWS; k++) if (!isHidden(k)) shown.push(k);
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

    // Mappa delle note (versione `lean`: [nota, inizio, fine]) che disegna il contenuto dei clip.
    function scheduleNoteMap() {
        if (!visible()) return;
        var rev = daw().revision;
        if (ui.noteMapRev === rev && ui.noteMap && !transport().is_recording) return;
        clearTimeout(ui.noteMapTimer);
        ui.noteMapTimer = setTimeout(loadNoteMap, DENSITY_DEBOUNCE);
    }

    function loadNoteMap() {
        ui.noteMapTimer = null;
        if (ui.noteMapInFlight || !visible()) return;
        ui.noteMapInFlight = true;
        api.request('GET', '/api/daw/full_note_map?lean=1').then(function (r) {
            ui.noteMapInFlight = false;
            if (r.ok && r.body && r.body.map) {
                var tracks = r.body.map.tracks || {};
                Object.keys(tracks).forEach(function (k) {          // durata massima: serve a trovare le note in vista
                    var tr = tracks[k], m = 0;
                    for (var i = 0; i < tr.notes.length; i++) m = Math.max(m, tr.notes[i][2] - tr.notes[i][1]);
                    tr.maxLen = m;
                });
                ui.noteMap = r.body.map;
                ui.noteMapRev = r.body.revision;
                if (!transport().is_recording && ui.noteMapRev === daw().revision) ui.recNotes = {};   // la mappa vera prende il posto delle note in arrivo
                scoreNotesVersion++;
                syncScore();
                scheduleCanvas();
                refreshClipPreview();
                if (ui.noteMapRev !== daw().revision) scheduleNoteMap();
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
        if (model.selTracks(s).length > 1 && model.selTracks(s).indexOf(t) >= 0) return;   // resta la selezione di gruppo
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
    function stopInertia() { if (ui.inertia) { ui.inertia.stop(); ui.inertia = null; } }
    // Inerzia dopo uno scorrimento col dito (touch_gesture.js); un nuovo tocco la interrompe.
    function startInertia(samples, now) { stopInertia(); ui.inertia = MS.touchGesture.fling(el.scroll, samples, now); }

    function onPointerDown(e) {
        if (e.button !== undefined && e.button !== 0) return;
        if (e.target.closest && e.target.closest('input, select, textarea, .kr-chip')) return;   // volume (cursore) ed estensione tastiera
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
        // Spazio vuoto sotto le tracce: col dito scorre (il pizzico a due dita e' gia' partito sopra).
        var blank = !lane && ht === null;
        if (blank && (!isTouch(e) || (e.target.closest && e.target.closest('button, a')))) return;
        var t = lane ? Number(lane.getAttribute('data-st-lane')) : ht;
        var s = sel();
        var d0 = { x: e.clientX, y: e.clientY, t: t, lane: lane, pointerId: e.pointerId, moved: false, touch: isTouch(e),
                   startBeat: lane ? laneBeat(lane, e.clientX) : 0, sl: el.scroll.scrollLeft, st: el.scroll.scrollTop, samples: [] };
        if (blank) {
            d0.mode = 'pan';
            d0.blank = true;
        } else if (ht !== null) {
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
            d0.wasSelected = model.isClipSelected(s, t, id);
            var groupNow = d0.wasSelected && model.selItems(s).length > 1;
            if (!isActive() && !ui.multi) {
                // Maniglie (solo su una clip gia' selezionata, da sola): sinistra = inizio, destra = fine.
                var hk = d0.wasSelected && !groupNow && e.target.getAttribute ? e.target.getAttribute('data-st-handle') : null;
                d0.mode = hk === 'start' ? 'resize_start' : hk ? 'resize' : 'move';
                d0.clip = model.findClip(daw(), t, id);
                if (groupNow && d0.mode === 'move') d0.group = model.selectedItems(daw(), s);   // si trascina tutto il gruppo
                e.preventDefault();
            } else d0.mode = 'tap-clip';
        } else {
            d0.mode = d0.touch ? 'pan' : 'range';
        }
        try { (d0.lane || (blank ? el.scroll : el.rows)).setPointerCapture(e.pointerId); } catch (x) { /* ignore */ }
        if (d0.touch && !blank) d0.longTimer = setTimeout(function () { onLongPress(d0); }, LONG_MS);
        ui.drag = d0;
    }

    // Tieni premuto: menu della clip, dello spazio vuoto (poi trascinando: intervallo) o della traccia.
    function onLongPress(d) {
        d.longTimer = null;
        if (ui.drag !== d || d.moved) return;
        d.longFired = true;
        haptic(15);
        if (d.clipId !== undefined) {
            if (!model.isClipSelected(sel(), d.t, d.clipId)) state.setSelection({ kind: 'clip', track: d.t, clip_ids: [d.clipId] });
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

    // Due dita: scorrimento e pizzico, fermo il punto sotto le dita. Dita affiancate = zoom del tempo (livelli di
    // ZOOM_LEVELS), una sopra l'altra = altezza delle tracce, in diagonale = entrambi (touch_gesture.pinch).
    function touchPair() {
        var ids = Object.keys(ui.touches);
        return [ui.touches[ids[0]], ui.touches[ids[1]]];
    }
    function touchCentre() {
        var p = touchPair();
        return { x: (p[0].x + p[1].x) / 2, y: (p[0].y + p[1].y) / 2 };
    }
    // Riga sotto il punto y dello schermo e frazione della sua altezza (lane delle automazioni compresa).
    function rowAnchor(clientY) {
        var g = trackLayout(), extra = laneExtra(), y = clientY - el.rows.getBoundingClientRect().top, a = null;
        for (var t = 0; t < model.ROWS; t++) {
            if (isHidden(t)) continue;
            var h = g.heights[t] + (extra[t] > 0 ? extra[t] : 0);
            a = { t: t, f: Math.max(0, Math.min(1, (y - g.tops[t]) / h)) };
            if (y < g.tops[t] + h) break;
        }
        return a;
    }
    function rowAnchorY(a) {
        var g = trackLayout(), extra = laneExtra();
        return g.tops[a.t] + a.f * (g.heights[a.t] + (extra[a.t] > 0 ? extra[a.t] : 0));
    }
    function startGesture() {
        var d = ui.drag;
        if (d) {
            clearLong(d);
            if (d.clipEl) { d.clipEl.style.transform = ''; d.clipEl.classList.remove('is-dragging'); }
            if (d.group) { d.groupDelta = null; dropGroup(d); }
            if (d.lane && d.lane.firstChild) d.lane.firstChild.hidden = true;
            ui.drag = null;
            showReason('');
        }
        closeCtx();
        var p = touchPair(), c = touchCentre();
        var rect = el.scroll.getBoundingClientRect();
        ui.gest = { samples: [], a: p[0], b: p[1], ppb: ui.ppb, zoomY: ui.zoomY, row: rowAnchor(c.y),
                    beat: model.xToBeat(el.scroll.scrollLeft + c.x - rect.left - HEAD_W, ui.ppb) };
        ui.suppressClick = true;
    }
    function moveGesture(now) {
        var g = ui.gest, p = touchPair(), c = touchCentre();
        var k = MS.touchGesture.pinch(g.a, g.b, p[0], p[1]);
        var ppb = k.x === 1 ? ui.ppb : MS.touchGesture.nearest(model.ZOOM_LEVELS, g.ppb * k.x);
        var zoomY = k.y === 1 ? ui.zoomY : model.clampZoomY(g.zoomY * k.y);
        if (ppb !== ui.ppb || zoomY !== ui.zoomY) {
            if (ppb !== ui.ppb) state.setPref('studio.zoom', ppb);
            if (zoomY !== ui.zoomY) state.setPref('studio.zoomY', zoomY);
            ui.ppb = ppb;
            ui.zoomY = zoomY;
            renderAll();
            g.samples.length = 0;                                       // si e' zoomato: l'inerzia riparte da qui
        }
        MS.touchGesture.sample(g.samples, now, c.x, c.y);
        var rect = el.scroll.getBoundingClientRect();
        el.scroll.scrollLeft = Math.max(0, model.beatToX(g.beat, ui.ppb) - (c.x - rect.left - HEAD_W));
        if (g.row) el.scroll.scrollTop += el.rows.getBoundingClientRect().top + rowAnchorY(g.row) - c.y;
    }

    function onPointerMove(e) {
        if (ui.touches && ui.touches[e.pointerId]) ui.touches[e.pointerId] = { x: e.clientX, y: e.clientY };
        if (ui.gest) { moveGesture(e.timeStamp); e.preventDefault(); return; }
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
            MS.touchGesture.sample(d.samples, e.timeStamp, e.clientX, e.clientY);
            ui.suppressClick = true;
            e.preventDefault();
            return;
        }
        var delta = dx / ui.ppb;
        if (d.mode === 'move' && d.group && d.clip) {
            dragGroup(d, delta, e.clientY);
        } else if (d.mode === 'move' && d.clip) {
            if (!d.wasSelected && !d.selectedNow) {                     // trascinare una clip la seleziona
                d.selectedNow = true;
                state.setSelection({ kind: 'clip', track: d.t, clip_ids: [d.clipId] });
            }
            d.target = model.dragMove(d.clip, delta, ui.snap);
            // D36: la traccia di arrivo e' quella sotto il dito (righe visibili; le nascoste hanno altezza 0).
            var over = rowAt(e.clientY);
            d.targetTrack = over ? over.t : d.t;
            if (model.isAudio(d.targetTrack) !== model.isAudio(d.t)) { d.targetTrack = d.t; over = null; }   // MIDI e audio non si mescolano
            var oy = over ? over.top - d.lane.getBoundingClientRect().top : 0;
            d.clipEl.style.transform = 'translate(' + model.beatToX(d.target - d.clip.start_beat, ui.ppb) + 'px,' + oy + 'px)';
            d.clipEl.classList.add('is-dragging');
            var srcRow = el.rowEls[d.t];
            if (srcRow && !srcRow.classList.contains('is-drag-src')) srcRow.classList.add('is-drag-src');
            showReason(tx('studio.sposta_a') + fmtBeat(d.target) + (d.targetTrack !== d.t ? tx('studio.traccia_2') + (d.targetTrack + 1) + ' (' + model.trackLabel(daw(), d.targetTrack) + ')' : ''));
        } else if (d.mode === 'resize' && d.clip) {
            d.target = model.dragResize(d.clip, delta, ui.snap);
            d.clipEl.style.width = Math.max(6, model.beatToX(d.target - d.clip.start_beat, ui.ppb)) + 'px';
            d.clipEl.classList.add('is-dragging');
            showReason(tx('studio.fine_a') + fmtBeat(d.target));
        } else if (d.mode === 'resize_start' && d.clip) {
            d.target = model.dragResizeStart(d.clip, delta, ui.snap);
            var shift = model.beatToX(d.target - d.clip.start_beat, ui.ppb);
            if (d.left0 === undefined) { d.left0 = parseFloat(d.clipEl.style.left) || 0; d.width0 = parseFloat(d.clipEl.style.width) || 0; }
            d.clipEl.style.left = (d.left0 + shift) + 'px';
            d.clipEl.style.width = Math.max(6, d.width0 - shift) + 'px';
            d.clipEl.classList.add('is-dragging');
            showReason(tx('studio.inizio_a') + fmtBeat(d.target));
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

    /* Trascinamento di un gruppo di clip (anche su piu' tracce): tutte seguono il dito dello stesso numero di
     * battiti (agganciato alla griglia, mai prima dell'inizio) e di righe. Anteprima solo con `transform` sugli
     * elementi gia' disegnati, una volta per fotogramma; al rilascio UNA richiesta (un solo annulla). */
    function groupEls(d) {
        if (d.els) return d.els;
        d.els = d.group.map(function (it) {
            var row = el.rowEls[it.track];
            return row ? row.lastChild.querySelector('.st-clip[data-clip="' + it.clip.id + '"]') : null;
        });
        d.rowTop = {};
        d.rowBox = [];                                   // misurate una volta: niente layout a ogni movimento
        for (var t = 0; t < model.ROWS; t++) {
            var r = el.rowEls[t];
            if (!r) continue;
            var b = r.getBoundingClientRect();
            d.rowTop[t] = b.top;
            if (!r.hidden && b.height > 0) d.rowBox.push({ t: Number(r.getAttribute('data-track')), top: b.top, bottom: b.bottom });
        }
        d.minStart = Math.min.apply(null, d.group.map(function (it) { return it.clip.start_beat; }));
        return d.els;
    }
    function groupRowOk(src, dest) {
        if (model.isAudio(src)) return !!model.audioTrack(daw(), dest);
        return dest >= 0 && dest < model.AUDIO_BASE;
    }
    function dragGroup(d, delta, clientY) {
        var els = groupEls(d);
        var db = Math.max(-d.minStart, model.dragMove(d.clip, delta, ui.snap) - d.clip.start_beat);
        var over = null;
        for (var k = 0; k < d.rowBox.length; k++) if (clientY >= d.rowBox[k].top && clientY < d.rowBox[k].bottom) { over = d.rowBox[k]; break; }
        var dt = over ? over.t - d.t : 0;
        var bad = dt !== 0 && !d.group.every(function (it) { return groupRowOk(it.track, it.track + dt); });
        d.groupDelta = { beats: db, tracks: dt, bad: bad };
        if (d.raf) return;
        d.raf = root.requestAnimationFrame(function () {
            d.raf = 0;
            var g = d.groupDelta;
            if (!g || ui.drag !== d) return;
            var x = model.beatToX(g.beats, ui.ppb);
            d.group.forEach(function (it, i) {
                var node = els[i];
                if (!node) return;
                var to = it.track + g.tracks;
                var y = g.tracks && d.rowTop[to] !== undefined ? d.rowTop[to] - d.rowTop[it.track] : 0;
                node.style.transform = 'translate(' + x + 'px,' + y + 'px)';
                node.classList.add('is-dragging');
                node.classList.toggle('is-drop-bad', g.bad);
            });
        });
        showReason(bad ? tx('studio.gruppo_non_entra_qui')
            : tx('studio.sposta_gruppo', { n: d.group.length, beats: (db > 0 ? '+' : '') + fmtDelta(db) }) +
              (dt ? tx('studio.sposta_gruppo_righe', { n: (dt > 0 ? '+' : '') + dt }) : ''));
    }
    function fmtDelta(b) { return String(Math.round(b * 100) / 100); }
    function dropGroup(d) {
        if (d.raf && root.cancelAnimationFrame) root.cancelAnimationFrame(d.raf);
        d.raf = 0;
        var g = d.groupDelta;
        (d.els || []).forEach(function (node) {
            if (!node) return;
            node.style.transform = '';
            node.classList.remove('is-dragging', 'is-drop-bad');
        });
        showReason('');
        if (!g || g.bad || (g.beats === 0 && g.tracks === 0)) { if (g && g.bad) haptic(30); return; }
        var req = model.buildRequest('move_group', daw(), sel(), { deltaBeats: g.beats, deltaTracks: g.tracks });
        edit(req, tx('studio.gruppo_spostato', { n: d.group.length }), function (b) {
            var next = model.selectionAfter('move_group', sel(), b);
            if (next) state.setSelection(next);
        });
    }

    function onPointerUp(e) {
        if (ui.touches && ui.touches[e.pointerId]) {
            delete ui.touches[e.pointerId];
            if (ui.gest) {
                if (Object.keys(ui.touches).length < 2) {
                    if (e.type === 'pointerup') startInertia(ui.gest.samples, e.timeStamp);
                    ui.gest = null;
                    scheduleCanvas();
                }
                setTimeout(function () { ui.suppressClick = false; }, 0);
                return;
            }
        }
        var d = ui.drag;
        if (!d || e.pointerId !== d.pointerId) return;
        ui.drag = null;
        clearLong(d);
        setTimeout(function () { ui.suppressClick = false; }, 0);
        if (e.type === 'pointercancel') { if (d.group) { d.groupDelta = null; dropGroup(d); } renderAll(); return; }
        var s = sel();
        var srcRow = el.rowEls[d.t];
        if (srcRow) srcRow.classList.remove('is-drag-src');
        if (d.mode === 'cut') { if (!d.moved) cutAt(d.t, d.clipId, model.snapBeat(d.startBeat, ui.snap)); return; }
        if (d.mode === 'menu') return;
        if (d.mode === 'pan') {
            if (d.moved) { startInertia(d.samples, e.timeStamp); return; }
            if (d.head || d.blank) return;                              // tocco sull'intestazione (i suoi pulsanti) o sul vuoto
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
                if (ui.multi) haptic(10);
            } else {
                if (ui.multiTracks) {                                  // "seleziona altre tracce": il tocco sulla riga la prende o la toglie
                    state.setSelection(model.toggleTrackSelection(s, d.t, true));
                    haptic(10);
                    renderAll();
                    return;
                }
                if (ui.multi) setMulti(null);
                ui.cursorBeat = model.snapBeat(d.startBeat, ui.snap);
                // Fermo: la posizione di partenza di Play/Rec e' il punto toccato (come toccare il righello).
                if (!transport().is_playing && !transport().is_recording && !daw().is_counting_in) transportCmd('seek_beat', { beat: ui.cursorBeat });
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
        if (d.mode === 'move' && d.group) { dropGroup(d); return; }
        if ((d.mode === 'move' || d.mode === 'resize' || d.mode === 'resize_start') && d.clip && d.target !== undefined) {
            var across = d.mode === 'move' && d.targetTrack !== undefined && d.targetTrack !== d.t;
            var unchanged = d.mode === 'resize' ? d.target === d.clip.end_beat : d.target === d.clip.start_beat && !across;
            if (unchanged) { ui.rowSig[d.t] = null; renderAll(); return; }
            showReason('');
            var req = model.buildRequest(d.mode, daw(), sel(), { target: d.target, targetTrack: d.targetTrack });
            edit(req, d.mode === 'move' ? (across ? tx('studio.clip_spostato_sulla_traccia') + (d.targetTrack + 1) : tx('studio.clip_spostato')) : tx('studio.clip_ridimensionato'), function () {
                if (across) state.setSelection({ kind: 'clip', track: d.targetTrack, clip_ids: [d.clipId] });
            }).then(function (r) {
                if (r && r.ok) return;
                ui.rowSig[d.t] = null;          // annulla l'anteprima locale
                renderAll();
                if (r && r.error && r.error.code === 'CLIP_RESIZE_WOULD_EXCLUDE' && r.error.details) {
                    showReason(r.error.details.max_start_beat !== undefined
                        ? tx('studio.inizio_massimo') + fmtBeat(r.error.details.max_start_beat)
                        : tx('studio.fine_minima') + fmtBeat(r.error.details.min_end_beat));
                }
            });
        }
    }

    // Tasto destro (mouse) sulle tracce: stesso menu del "tieni premuto". Su Android il menu di Chrome non si apre mai.
    function onContextMenu(e) {
        e.preventDefault();
        if (e.target.closest('.kr-chip')) return;                      // l'etichetta non apre il menu della traccia
        if (ui.lastTouch && Date.now() - ui.lastTouch < 1500) return;  // col dito ci pensa il tieni premuto
        var clipEl = e.target.closest('.st-clip'), lane = e.target.closest('.st-lane');
        var ht = lane ? null : headTrack(e.target);
        if (!lane && ht === null) return;
        var t = lane ? Number(lane.getAttribute('data-st-lane')) : ht;
        if (clipEl) {
            var id = Number(clipEl.getAttribute('data-clip')), s = sel();
            if (!model.isClipSelected(s, t, id)) state.setSelection({ kind: 'clip', track: t, clip_ids: [id] });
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
        if (!model.splitPointOk(c, beat)) { showReason(tx('studio.tocca_dentro_il_clip_lontano')); return; }
        var s = { kind: 'clip', track: t, clip_ids: [id] };
        state.setSelection(s);
        var req = model.buildRequest('split', daw(), s, { cursorBeat: beat });
        edit(req, null, function (b) {
            var next = model.selectionAfter('split', s, b);
            if (next) state.setSelection(next);
            toast(tx('studio.clip_diviso_a') + fmtBeat(beat), 'ok');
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

    // Righello: trascinando un margine del loop si sposta solo quello; trascinando altrove si disegna un loop
    // nuovo. Sempre con lo snap; al rilascio si imposta la regione e si accende il Loop. Col dito il tocco lungo
    // (metro) vale solo nella meta' alta, dove ci sono numeri e bandierine: nella meta' bassa, se il dito resta
    // fermo un attimo prima di muoversi, si disegna comunque il loop. Vicino ai bordi la timeline scorre da sola.
    var LOOP_GRAB = { mouse: 8, touch: 22 };       // mezza larghezza della zona di presa di un margine (px)
    var RULER_HOLD_TOP = 16;                       // col dito il tocco lungo vale sopra questa riga (px)
    var EDGE_SCROLL_PX = 48;                       // zona vicino ai bordi del righello che fa scorrere la timeline
    function shownLoop() {
        var d = daw();
        return ui.loopDrag || ui.loopPending || { start: d.loop_start, end: d.loop_end };
    }
    function rulerX(clientX) { return clientX - el.ruler.getBoundingClientRect().left + el.scroll.scrollLeft; }
    function rulerBeat(clientX) { return model.snapBeat(model.xToBeat(rulerX(clientX), ui.ppb), ui.snap); }
    function loopEdge(e) {
        var lp = shownLoop();
        return model.loopEdgeAt(rulerX(e.clientX), lp.start, lp.end, ui.ppb, e.pointerType === 'mouse' ? LOOP_GRAB.mouse : LOOP_GRAB.touch);
    }
    function onRulerDown(e) {
        if (e.button !== undefined && e.button !== 0) return;
        var lp = shownLoop();
        var r = ui.rulerDown = { x: e.clientX, sx: el.scroll.scrollLeft, id: e.pointerId, beat: rulerBeat(e.clientX), edge: loopEdge(e),
            start: lp.start, end: lp.end, mouse: e.pointerType === 'mouse' };
        try { el.ruler.setPointerCapture(e.pointerId); } catch (x) { /* ignore */ }
        // Tocco lungo col dito: lo gestiamo noi, il `contextmenu` del browser col tocco non e' affidabile (o non arriva).
        clearTimeout(ui.rulerHold);
        if (!r.mouse && !r.edge && e.clientY - el.ruler.getBoundingClientRect().top <= RULER_HOLD_TOP) {
            var cx = e.clientX, cy = e.clientY;
            ui.rulerHold = setTimeout(function () {
                if (ui.rulerDown !== r || ui.loopDrag) return;
                ui.rulerDown = null;
                ui.rulerHeld = Date.now();
                if (root.navigator && root.navigator.vibrate) { try { root.navigator.vibrate(15); } catch (x) { /* ignore */ } }
                openMeterAt(meterFlagAt({ clientX: cx, clientY: cy }) || rulerBar(cx), { clientX: cx });
                scheduleCanvas();
            }, RULER_HOLD_MS);
        }
    }
    // Il loop disegnato col puntatore a `clientX` (tiene conto di quanto e' scorsa la timeline dal tocco).
    function updateLoopDrag(r, clientX) {
        if (r.edge) {
            ui.loopDrag = model.dragLoopEdge(r.edge, (clientX - r.x + el.scroll.scrollLeft - r.sx) / ui.ppb, r.start, r.end, ui.snap);
        } else {
            var rg = model.normalizeRange(r.beat, rulerBeat(clientX));
            ui.loopDrag = { start: rg.start_beat, end: rg.end_beat };
        }
        showReason('Loop ' + fmtBeat(ui.loopDrag.start) + ' – ' + fmtBeat(ui.loopDrag.end));
        scheduleCanvas();
    }
    // Scorrimento automatico mentre si trascina vicino a un bordo: piu' vicino = piu' veloce.
    function loopAutoScroll() {
        var r = ui.rulerDown;
        ui.loopScrollRaf = 0;
        if (!r || !ui.loopDrag || r.lastX == null) return;
        var rect = el.ruler.getBoundingClientRect(), v = 0;
        if (r.lastX > rect.right - EDGE_SCROLL_PX) v = (r.lastX - (rect.right - EDGE_SCROLL_PX)) / EDGE_SCROLL_PX;
        else if (r.lastX < rect.left + EDGE_SCROLL_PX) v = -((rect.left + EDGE_SCROLL_PX) - r.lastX) / EDGE_SCROLL_PX;
        if (!v) return;
        var before = el.scroll.scrollLeft;
        el.scroll.scrollLeft = Math.max(0, before + Math.max(-1, Math.min(1, v)) * 14);
        if (el.scroll.scrollLeft === before) return;           // arrivati in fondo (o all'inizio)
        updateLoopDrag(r, r.lastX);
        ui.loopScrollRaf = root.requestAnimationFrame(loopAutoScroll);
    }
    function onRulerMove(e) {
        var r = ui.rulerDown;
        if (!r) {
            if (e.pointerType === 'mouse') el.ruler.style.cursor = loopEdge(e) ? 'ew-resize' : '';
            return;
        }
        if (e.pointerId !== r.id) return;
        var thr = r.mouse ? DRAG_PX : RULER_HOLD_PX;
        if (Math.abs(e.clientX - r.x) >= thr) clearTimeout(ui.rulerHold);
        if (!ui.loopDrag && Math.abs(e.clientX - r.x) < thr) return;
        r.lastX = e.clientX;
        updateLoopDrag(r, e.clientX);
        if (!ui.loopScrollRaf && root.requestAnimationFrame) ui.loopScrollRaf = root.requestAnimationFrame(loopAutoScroll);
        e.preventDefault();
    }
    function onRulerUp(e) {
        clearTimeout(ui.rulerHold);
        var r = ui.rulerDown;
        if (!r || e.pointerId !== r.id) return;
        ui.rulerDown = null;
        var lp = ui.loopDrag;
        ui.loopDrag = null;
        // Un tocco si gestisce qui, non su `click`: col dito, dopo un trascinamento il click puo' non arrivare.
        if (!lp) { onRulerTap(e); return; }
        if (!(lp.end > lp.start) || (!r.edge && lp.end - lp.start < (ui.snap || 0.25))) { scheduleCanvas(); return; }
        if (r.edge && lp.start === r.start && lp.end === r.end) { scheduleCanvas(); return; }   // margine rimasto dov'era
        applyLoop(lp);
    }
    // Disegna subito il loop `lp` ({start, end} in beat) sul righello, senza ancora mandarlo al server.
    function previewLoop(lp) { ui.loopPending = lp; scheduleCanvas(); }
    // Imposta i punti di loop e accende il Loop se era spento. `quiet`: senza toast (i -/+ del popover).
    function applyLoop(lp, quiet) {
        ui.loopPending = lp;                               // resta disegnato il nuovo loop finche' il server risponde
        scheduleCanvas();
        return simple(null, api.request('POST', '/api/daw/loop_points', { start_beat: lp.start, end_beat: lp.end }), function () {
            // Lo stato aggiornato puo' arrivare dopo la risposta: per un attimo non si riaccende (lo spegnerebbe).
            if (!daw().loop_enabled && Date.now() > (ui.loopEnablingUntil || 0)) {
                ui.loopEnablingUntil = Date.now() + 2000;
                transportCmd('toggle_loop', null, el.loop).then(function (r) { if (!r || !r.ok) ui.loopEnablingUntil = 0; });
            }
            if (!quiet) toast('Loop ' + fmtBeat(lp.start) + ' – ' + fmtBeat(lp.end), 'ok');
            refreshIfNoUpdate();
        }).then(function () {
            if (ui.loopPending === lp) ui.loopPending = null;
            scheduleCanvas();
        });
    }

    // Cambi di metro dal righello: la battuta sotto il puntatore (da 1).
    function rulerBar(clientX) {
        return meterMapNow().barAt(model.xToBeat(rulerX(clientX), ui.ppb) + 1e-6).index + 1;
    }
    function openMeterAt(bar, e) {
        if (!ui.meterPop) return;
        closePops();
        ui.meterPop.open(bar, e.clientX, el.ruler.getBoundingClientRect().bottom);
    }
    function meterFlagAt(e) {
        var rect = el.ruler.getBoundingClientRect(), x = e.clientX - rect.left, y = e.clientY - rect.top;
        if (y > 16) return null;
        var hit = (ui.meterFlags || []).filter(function (f) { return x >= f.x0 && x <= f.x1; })[0];
        return hit ? hit.bar : null;
    }

    function onRulerTap(e) {
        var flag = meterFlagAt(e);
        if (flag) { openMeterAt(flag, e); return; }
        var rect = el.ruler.getBoundingClientRect();
        var beat = model.snapBeat(model.xToBeat(e.clientX - rect.left + el.scroll.scrollLeft, ui.ppb), ui.snap);
        seekBeat(beat);
    }
    function seekBeat(beat) {
        if (transport().is_recording) { showReason(tx('studio.spostare_la_posizione_durante_il')); return; }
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
        var nGroup = model.selItems(s).length > 1 ? model.selectedItems(d, s).length : 0;    // comandi di gruppo
        var groupLabel = { delete: 'studio.clip_eliminate', duplicate: 'studio.clip_duplicate', cut: 'studio.clip_tagliate', copy: 'studio.clip_copiate' }[op];
        switch (op) {
            case 'copy':
                req = model.buildRequest('copy', d, s);
                label = tx('studio.copiato_negli_appunti');
                if (!nGroup && !model.isAudio(s.track)) after = function (b) { label = (b.copied || 0) + tx('studio.eventi_copiati'); };
                break;
            case 'cut': req = model.buildRequest('cut', d, s); label = tx('studio.tagliato'); break;
            case 'paste': req = model.buildRequest('paste', d, s, { cursorBeat: cursor }); label = tx('studio.incollato_a') + fmtBeat(cursor); break;
            case 'duplicate': req = model.buildRequest('duplicate', d, s); label = tx('studio.clip_duplicato'); break;
            case 'split': req = model.buildRequest('split', d, s, { cursorBeat: cursor }); label = tx('studio.clip_diviso_a') + fmtBeat(cursor); break;
            case 'merge': req = model.buildRequest('merge', d, s); label = tx('studio.clip_uniti'); break;
            case 'delete': req = model.buildRequest('delete', d, s); label = tx('studio.clip_eliminato'); break;
            case 'transpose': {
                var st = Number(btn.getAttribute('data-semitones'));
                req = model.buildRequest('transpose', d, s, { semitones: st });
                label = tx('studio.trasposto') + (st > 0 ? '+' : '') + st;
                break;
            }
            case 'fx':
                ui.ctxOpen = false;
                renderCommands();
                MS.studioFx.open(s.track, model.selectedClips(d, s).map(function (c) { return c.id; }), function () { return daw().revision; });
                return;
            case 'create': req = model.buildRequest('create', d, s); label = tx('studio.clip_creato'); break;
            case 'clear_range':
                if (!root.confirm(tx('studio.cancellare_gli_eventi_dell_interva'))) return;
                req = model.buildRequest('clear_range', d, s); label = tx('studio.intervallo_cancellato');
                break;
            case 'loop_from_sel': req = model.buildRequest('loop_from_sel', d, s); label = tx('studio.punti_di_loop_impostati'); break;
            case 'move':
            case 'resize': {
                var v = Number(op === 'move' ? el.clipStart.value : el.clipEnd.value);
                if (!isFinite(v) || v < 0) { showReason(tx('studio.valore_non_valido')); return; }
                req = model.buildRequest(op, d, s, { target: v });
                label = op === 'move' ? tx('studio.clip_spostato') : tx('studio.clip_ridimensionato');
                break;
            }
            case 'rename': {
                var name = el.trackName.value.trim();
                if (!name) { showReason(tx('studio.scrivi_un_nome')); return; }
                req = model.isAudio(s.track) ? { method: 'PATCH', url: audioUrl(s.track), body: { name: name } }
                    : { method: 'POST', url: '/api/daw/track/' + s.track + '/rename', body: { name: name } };
                label = tx('studio.traccia_rinominata');
                break;
            }
            case 'duplicate_track': return duplicateTrack(false);
            case 'remove_track': return removeTrack(s.track);
            case 'clear_track':
                if (!root.confirm(tx('studio.svuotare_la_traccia') + (s.track + 1) + ' (' + model.trackLabel(d, s.track) + tx('studio.si_puo_annullare_con_annulla'))) return;
                req = model.buildRequest('clear_track', d, s); label = tx('studio.traccia_svuotata');
                break;
            case 'clear_tracks':
                if (!root.confirm(tx('studio.svuotare_le_tracce', { n: model.selTracks(s).length }))) return;
                req = model.buildRequest('clear_tracks', d, s); label = tx('studio.tracce_svuotate');
                break;
            case 'clear_all':
                if (!root.confirm(tx('studio.svuotare_tutte_le_tracce_si'))) return;
                req = { method: 'POST', url: '/api/daw/clear_all', body: {} }; label = tx('studio.tutte_le_tracce_svuotate');
                break;
            default: return;
        }
        if (nGroup && groupLabel) label = tx(groupLabel, { n: nGroup });
        edit(req, null, function (b) {
            if (after) after(b);
            if (op === 'paste' && b.new_items) label = tx('studio.clip_incollate', { n: b.new_items.length });
            var next = model.selectionAfter(op, s, b);
            if (next) state.setSelection(next);
            toast(label, 'ok');
        }).then(function (r) {
            if (r && !r.ok && r.error && r.error.code === 'CLIP_RESIZE_WOULD_EXCLUDE' && r.error.details) {
                showReason(tx('studio.fine_minima') + fmtBeat(r.error.details.min_end_beat));
            }
        });
    }

    // Aggiungi traccia: il primo slot libero, con ingresso/uscita dell'ultima traccia e canali incrementali (decide il
    // server, una sola operazione annullabile). Poi la traccia nuova si seleziona e si apre la scelta del suono,
    // come GarageBand dopo "+".
    // "+ Aggiungi traccia": prima si chiede se MIDI o audio.
    function askNewTrack() {
        var d = daw();
        MS.studioAudio.chooseKind(function (kind) {
            if (kind === 'audio') addAudioTrack();
            else if (kind === 'drums') addDrummer();
            else if (kind === 'tempo') { if (tempo) tempo.add(); }
            else addTrack();
        }, { midi: activeCount() < 16, audio: audioCount() < ((d.audio && d.audio.max) || 8), drums: d.drums_meter !== false,
             tempo: tempo ? !Array.isArray(d.tempo) : undefined,
             reasons: { drums: tx('drummer.metro_non_supportato', { meter: meterNow().text }) } });
    }

    // La traccia batterista con la sua prima clip di 8 battute, gia' selezionata con i comandi aperti.
    function addDrummer() {
        return edit({ method: 'POST', url: '/api/daw/drummer/track', body: { name: tx('drummer.titolo'), expected_revision: daw().revision } }, null, function (b) {
            ui.hiddenTracks[b.channel] = false;
            state.setSelection({ kind: 'clip', track: b.channel, clip_ids: [b.clip.id] });
            setInspector(true);
            setTab('clip');
            toast(tx('drummer.aggiunto'), 'ok');
        });
    }

    // `track`: la traccia del batterista, esclusa dalle tracce da seguire.
    function drumsOptions(track) {
        var tracks = [];
        for (var t = 0; t < 16; t++) if (t !== track && trackActive(t)) tracks.push([t, model.trackLabel(daw(), t)]);
        return {
            tracks: tracks,
            send: function (url, body) {
                body.expected_revision = daw().revision;
                edit({ method: 'POST', url: url, body: body }, null, null).then(renderInspector);
            },
            warn: showReason,
            meterNote: daw().drums_meter === false ? tx('drummer.metro_non_supportato', { meter: meterNow().text }) : '',
            // In Play i comandi del batterista restano attivi (la clip si adatta subito);
            // quelli che spostano o convertono la clip no.
            playing: !!transport().is_playing
        };
    }

    function addAudioTrack() {
        return edit({ method: 'POST', url: '/api/audio_tracks', body: {} }, null, function (b) {
            ui.hiddenTracks[b.channel] = false;
            state.setSelection({ kind: 'track', track: b.channel });
            toast(tx('audio.traccia_audio_aggiunta'), 'ok');
            root.setTimeout(function () { el.scroll.scrollTop = el.scroll.scrollHeight; }, 60);
        });
    }

    function loadAudioFile(t) {
        if (transport().is_playing || transport().is_recording) { showReason(tx('audio.ferma_per_caricare')); return; }
        MS.studioAudio.pickFile(audioId(t), Math.round(cursorOrPlayhead() * 1000) / 1000, function (text, kind) { toast(text, kind); });
    }

    function addTrack(done) {
        return edit({ method: 'POST', url: '/api/daw/track/add', body: {} }, null, function (b) {
            var p = b.part || {};
            var ch = b.channel;
            ui.hiddenTracks[ch] = false;
            state.setSelection({ kind: 'track', track: ch });
            var inCh = p.input && Number.isInteger(p.input.channel) ? String(p.input.channel + 1) : tx('studio.tutti');
            var outCh = p.destination ? String((p.destination.channel | 0) + 1) : '?';
            toast(tx('studio.traccia_aggiunta_canali', { n: ch + 1, i: inCh, o: outCh }), 'ok');
            if (done) { done(ch); return; }
            setInspector(true);
            setTab('sound');
            root.setTimeout(function () { el.scroll.scrollTop = el.scroll.scrollHeight; }, 60);
        });
    }

    function removeTrack(t) {
        if (model.isAudio(t)) {
            var a = model.audioTrack(daw(), t);
            if (!a || a.clips.length && !root.confirm(tx('audio.eliminare_la_traccia', { name: a.name }))) return;
            return edit({ method: 'DELETE', url: audioUrl(t), body: {} }, null, function () {
                state.clearSelection();
                ui.hiddenTracks[t] = false;
                toast(tx('studio.traccia_eliminata_annullabile'), 'ok');
            });
        }
        if (!Number.isInteger(t) || t < 0 || t > 15) return;
        var d = daw();
        if (flag(d, 'has_data', t) && !root.confirm(tx('studio.eliminare_la_traccia_n_e_le_sue', { n: t + 1, name: model.trackLabel(d, t) }))) return;
        return edit({ method: 'POST', url: '/api/daw/track/' + t + '/remove', body: {} }, null, function () {
            state.clearSelection();
            ui.hiddenTracks[t] = false;
            toast(tx('studio.traccia_eliminata_annullabile'), 'ok');
        });
    }

    function duplicateTrack(confirmOverwrite) {
        var d = daw(), s = sel();
        if (el.dupDest.value === 'new') {
            // Destinazione "Nuova traccia": prima la si aggiunge (canali incrementali), poi ci si copia sopra.
            return addTrack(function (ch) {
                el.dupDest.value = String(ch);
                refreshState().then(function () { duplicateTrack(true); });
            });
        }
        var dest = Number(el.dupDest.value);
        if (!(dest >= 0 && dest <= 15)) { showReason(tx('studio.scegli_la_traccia_di_destinazione')); return; }
        var req = model.buildRequest('duplicate_track', d, s, { dest: dest, includeConfig: el.dupConfig.checked, confirmOverwrite: confirmOverwrite });
        edit(req, null, function (b) {
            var msg = tx('studio.traccia_duplicata_su') + (dest + 1);
            if (el.dupConfig.checked && b.config_copied === false) msg += tx('studio.configurazione_non_copiata');
            toast(msg, b.config_copied === false && el.dupConfig.checked ? 'error' : 'ok');
        }).then(function (r) {
            if (r && !r.ok && r.error && r.error.code === 'DEST_NOT_EMPTY' && !confirmOverwrite) {
                if (root.confirm(tx('studio.la_traccia') + (dest + 1) + tx('studio.contiene_gia_dati_sostituirli'))) duplicateTrack(true);
            }
        });
    }

    function onFlag(btn) {
        var t = Number(btn.getAttribute('data-t'));
        var f = btn.getAttribute('data-st-flag');
        var on = btn.getAttribute('aria-pressed') !== 'true';
        if (f === 'arm' && transport().is_recording) { showReason(tx('studio.cambia_l_arm_prima_del')); }
        setTrackFlag(btn, f, t, on);
    }

    function refreshIfNoUpdate() {
        var seq = ui.lastDawSeq;
        setTimeout(function () { if (ui.lastDawSeq === seq) refreshState(); }, 250);
    }

    // Una richiesta alla volta per traccia: le risposte non si accavallano e l'ultimo valore vince.
    function sendAudioVolume(t, v) {
        ui.auVol = ui.auVol || {};
        if (ui.auVol[t]) { ui.auVol[t].next = v; return; }
        var q = ui.auVol[t] = { next: null };
        api.request('PATCH', audioUrl(t), { volume: v }).then(function () {
            delete ui.auVol[t];
            if (q.next !== null) sendAudioVolume(t, q.next);
        });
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
            if (model.isAudio(t)) { sendAudioVolume(t, Number(v)); return; }
            api.command('cc_update', { chan: t, cc: 7, val: v }, null);
            if (state.updatePartCC) state.updatePartCC(t, 7, v);
        }
        if (final) { clearTimeout(ui.ccTimers[key]); fire(); return; }
        if (!ui.ccTimers[key]) { fire(); ui.ccTimers[key] = setTimeout(fire, 40); }
    }

    function onTransport(cmd, btn) {
        var t = transport();
        switch (cmd) {
            case 'mute-live':       // il muto zittisce solo il brano: la tastiera suona ancora la traccia mutata
                var mode = daw().mute_live === 'song' ? 'all' : 'song';
                return api.request('POST', '/api/daw/mute_live', { mode: mode }).then(function (r) {
                    if (!r || !r.ok) { showReason(tx('studio.muto_tastiera_errore')); return; }
                    var now = r.body && r.body.mute_live || mode;
                    el.muteLive.setAttribute('aria-pressed', String(now === 'song'));
                    toast(tx(now === 'song' ? 'studio.muto_tastiera_on' : 'studio.muto_tastiera_off'));
                });
            case 'score': return showScore(!(ui.score && ui.score.isOpen()), true);
            case 'rewind':
                if (t.is_recording) { showReason(tx('studio.ferma_il_record_prima_di')); return; }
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
                return simple(btn, api.request('POST', model.isAudio(target) ? audioUrl(target) + '/arm' : '/api/daw/track/' + target + '/arm', { armed: true }), function (r) {
                    if (r && r.ok === false) { if (model.isAudio(target)) toast(errorText(r), 'error'); return; }   // si legge anche in Suona
                    ui.autoArmed = target;
                    refreshIfNoUpdate();
                    transportCmd('record_start', recordOpts(), btn);
                });
            }
            case 'stop': return transportCmd('stop_all', null, btn);
            case 'undo': return edit({ method: 'POST', url: '/api/daw/undo', body: {} }, tx('studio.annullato'));
            case 'redo': return edit({ method: 'POST', url: '/api/daw/redo', body: {} }, tx('studio.ripetuto'));
            case 'metronome': return simple(btn, api.request('POST', '/api/daw/metronome/toggle', {}), refreshIfNoUpdate);
            case 'loop': return transportCmd('toggle_loop', null, btn);
            case 'multi':
                // dal menu: i prossimi tocchi su altre clip (anche di altre tracce) le aggiungono o le tolgono;
                // finisce con Fine nel banner o con un tocco sul vuoto
                setMulti('clips');
                return;
            case 'multi-tracks':
                if (sel().kind !== 'track' && Number.isInteger(sel().track)) state.setSelection({ kind: 'track', track: sel().track });
                setMulti('tracks');
                return;
            case 'multi-done':
                setMulti(null);
                return;
            case 'tracks-flag':
                return setTracksFlag(btn, btn.getAttribute('data-flag'));
            case 'track-flag': {
                var tf = sel().track;
                if (!Number.isInteger(tf)) return;
                var fl = btn.getAttribute('data-flag');
                if (fl === 'arm' && transport().is_recording) { showReason(tx('studio.cambia_l_arm_prima_del')); return; }
                return setTrackFlag(btn, fl, tf, !trackFlag(daw(), fl, tf));
            }
            case 'track-sound':
                return openSounds();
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
            case 'add-track': return askNewTrack();
            case 'remove-track': return removeTrack(sel().track);
            case 'quantize': return toggleQuant();
            case 'tempo': return openPop('tempo');
            case 'click-opts': return openPop('clickpop');
            case 'loop-opts': return openPop('looppop');
            case 'more': $('st-countin').value = String(countIn()); return openPop('more');   // preferenza condivisa: riallinea
            case 'inspector': return setInspector(!ui.inspector);
            case 'deselect': state.clearSelection(); ui.cursorBeat = null; renderAll(); return;
            case 'quick-rec':
                // Stato vuoto: arma la prima traccia (se nessuna e' armata; se non ce n'e' nessuna la aggiunge) e avvia il Record.
                var armed = false;
                for (var a = 0; a < 16; a++) armed = armed || (trackActive(a) && flag(daw(), 'armed', a));
                var go = function () { transportCmd('record_start', recordOpts(), btn); };
                if (armed) return go();
                var armAndGo = function (ch) {
                    return simple(btn, api.request('POST', '/api/daw/track/' + ch + '/arm', { armed: true }), function () { refreshIfNoUpdate(); go(); });
                };
                if (activeCount() === 0) return addTrack(armAndGo);
                return armAndGo(firstActive());
            case 'editor': return openEditor();
        }
    }

    // Opzioni del Record: ritorno al punto di partenza (D6) e preconteggio (D38, preferenza condivisa con Suona).
    // In /2 e /4 in battiti (`rec.countIn`: 0, 2, 4, 8); in /8 e /16 in battute (`rec.countInBars`: 0, 1, 2),
    // perche' una battuta di 7/8 dura 3,5 quarti e il click conta gli ottavi.
    function countInByBars(m) { return (m || meterNow()).den >= 8; }
    function countIn() {
        if (countInByBars()) { var b = Number(state.getPref('rec.countInBars', 0)); return [0, 1, 2].indexOf(b) >= 0 ? b : 0; }
        var n = Number(state.getPref('rec.countIn', 0)); return [0, 2, 4, 8].indexOf(n) >= 0 ? n : 0;
    }
    // Le battute del preconteggio sono quelle del punto da cui parte il Record (coi cambi di metro).
    function countInBeats() { var m = meterAt(posBeat()); return countInByBars() ? countIn() * m.barBeats : countIn(); }
    function countInText() { return tx(countInByBars() ? 'studio.n_battute' : 'studio.n_battiti', { n: countIn() }); }
    // Le scelte del preconteggio seguono il metro (battiti o battute).
    function fillCountIn(m) {
        var sel = $('st-countin');
        ui.countInDen = m.den;
        if (!sel) return;
        var bars = countInByBars(m);
        var opts = bars ? [[0, 'studio.nessuno'], [1, 'studio.1_battuta'], [2, 'studio.2_battute']]
            : [[0, 'studio.nessuno'], [2, 'studio.2_battiti'], [4, 'studio.4_battiti'], [8, 'studio.8_battiti']];
        sel.textContent = '';
        opts.forEach(function (o) {
            var opt = doc.createElement('option');
            opt.value = String(o[0]); opt.textContent = tx(o[1]);
            sel.appendChild(opt);
        });
        sel.value = String(countIn());
    }
    // Selettore del metro: tempi comuni + "Altro..." (numeratore e denominatore liberi). Un metro fuori elenco
    // (es. 11/8, aperto da un progetto) compare come voce in piu'.
    function syncMeterSelect(m) {
        if (doc.activeElement === el.meter) return;
        var custom = el.meter.querySelector('option[data-custom]');
        var listed = Array.prototype.some.call(el.meter.options, function (o) { return o.value === m.text && !o.hasAttribute('data-custom'); });
        if (!listed) {
            if (!custom) {
                custom = doc.createElement('option');
                custom.setAttribute('data-custom', '');
                el.meter.insertBefore(custom, el.meter.querySelector('option[value="other"]'));
            }
            custom.value = m.text; custom.textContent = m.text;
        } else if (custom) custom.remove();
        var other = $('st-meter-other');
        if (!other || other.hidden) el.meter.value = m.text;
    }
    function sendMeter(num, den) {
        return simple(null, api.request('POST', '/api/daw/time_signature', { beats_per_measure: num, beat_unit: den }), refreshIfNoUpdate);
    }
    // Traccia da armare per il Rec se nessuna e' armata (null = ce n'e' gia' almeno una): in Studio la traccia
    // selezionata, altrimenti la parte selezionata in Suona.
    function recTarget() {
        for (var a = 0; a < 16; a++) if (flag(daw(), 'armed', a)) return null;
        var au = daw().audio;
        if (au && au.armed !== null && au.armed !== undefined) return null;      // registra la traccia audio armata
        var s = sel();
        var view = doc.body.getAttribute('data-view');
        if (view === 'studio' && s && s.kind !== 'none' && model.isAudio(s.track)) return s.track;
        if (view === 'live' && Number.isInteger(MS.liveAudioSelected)) return model.AUDIO_BASE + MS.liveAudioSelected;
        if (doc.body.getAttribute('data-view') === 'studio' && s && s.kind !== 'none' && Number.isInteger(s.track)) return s.track;
        var p = state.getPref('livePart', 0);
        return Number.isInteger(p) && p >= 0 && p <= 15 ? p : 0;
    }

    function recordOpts() {
        var o = { return_to_start: ui.returnToStart };
        if (countIn()) o.count_in_beats = countInBeats();
        return o;
    }

    // Editor note/eventi (midi_editor.js) sulla traccia/clip della selezione; senza selezione la traccia 1.
    function openEditor() {
        if (!MS.editor) return;
        var s = sel();
        var track = s.kind === 'none' ? 0 : s.track;
        if (model.isAudio(track)) { showReason(tx('audio.solo_per_le_note')); return; }
        var clipId = s.kind === 'clip' && s.clip_ids && s.clip_ids.length ? s.clip_ids[0] : null;
        var c = clipId !== null ? model.findClip(daw(), track, clipId) : null;
        MS.editor.open({ track: track, clipId: clipId, startBeat: c ? c.start_beat : null });
    }

    function setZoom(ppb) {
        if (ppb === ui.ppb) return;
        // Mantiene fermo il beat al centro della parte visibile (dettagli esclusi).
        var w = laneW();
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
        $('st-q-one').textContent = hasTrack ? tx('studio.traccia_3') + (s.track + 1) + ' (' + model.trackLabel(daw(), s.track) + ')' : tx('studio.nessuna_traccia_selezionata');
        $('st-q-one').setAttribute('aria-pressed', String(!quantAll));
        $('st-q-all').setAttribute('aria-pressed', String(quantAll));
        $('st-q-str-v').textContent = $('st-q-str').value + '%';
        var sw = Number($('st-q-sw').value);
        $('st-q-sw-v').textContent = sw + '%' + (sw === 50 ? tx('studio.dritto') : '');
    }
    function applyQuant() {
        var s = sel();
        var body = { grid: Number($('st-q-grid').value), strength: Number($('st-q-str').value), swing: Number($('st-q-sw').value),
            channels: quantAll || s.kind === 'none' ? [] : [s.track] };
        edit({ method: 'POST', url: '/api/daw/quantize', body: body }, null, function (b) {
            toast(b.events_modified ? b.events_modified + tx('studio.note_quantizzate') : tx('studio.nessuna_nota_da_quantizzare'), 'ok');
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
            if (ui.meterPop && ui.meterPop.isOpen()) { ui.meterPop.close(); return; }
            if (Object.keys(POPS).some(function (n) { return !el[n].hidden; })) { closePops(); return; }
            if (ui.multi || ui.multiTracks) { setMulti(null); return; }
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
            if (b.hasAttribute('data-st-auto')) return onAutoClick(b);
            if (b.hasAttribute('data-st-load')) {
                var lt = Number(b.getAttribute('data-st-load'));
                state.setSelection({ kind: 'track', track: lt });
                return loadAudioFile(lt);
            }
            if (b.hasAttribute('data-st-tool')) return setTool(b.getAttribute('data-st-tool'));
            if (b.hasAttribute('data-st-tab')) return setTab(b.getAttribute('data-st-tab'));
            if (b.hasAttribute('data-st-show-track')) return showTrack(Number(b.getAttribute('data-st-show-track')));
            if (b.hasAttribute('data-st-sound-track') && e.target.closest('.st-head-src')) {
                // Pillola dello strumento (Pi, Organo, DX7...): seleziona la traccia e apre la griglia degli strumenti.
                var it = Number(b.getAttribute('data-st-sound-track'));
                state.setSelection({ kind: 'track', track: it });
                return pickInstrument(it, e.target.closest('.st-head-src'));
            }
            if (b.hasAttribute('data-st-sound-track')) {
                // Riga "sorgente · suono" dell'intestazione: seleziona la traccia e apre il menu dei suoni.
                state.setSelection({ kind: 'track', track: Number(b.getAttribute('data-st-sound-track')) });
                openSounds();
                return;
            }
            if (b.hasAttribute('data-st-select-track')) {
                var t = Number(b.getAttribute('data-st-select-track'));
                var add = ui.multiTracks || e.shiftKey || e.ctrlKey || e.metaKey;
                state.setSelection(add ? model.toggleTrackSelection(sel(), t, true) : { kind: 'track', track: t });
                if (ui.multiTracks) haptic(10);
                return;
            }
            if (b.hasAttribute('data-st-color')) {
                var s = sel();
                if (s.kind === 'none') return;
                edit({ method: 'POST', url: '/api/daw/track/' + s.track + '/color', body: { color_index: Number(b.getAttribute('data-st-color')) } }, tx('studio.colore_impostato'));
            }
        });
        el.scroll.addEventListener('pointerdown', onPointerDown);
        el.scroll.addEventListener('pointermove', onPointerMove);
        el.scroll.addEventListener('pointerup', onPointerUp);
        el.scroll.addEventListener('pointercancel', onPointerUp);
        el.rows.addEventListener('contextmenu', onContextMenu);
        // dopo uno scorrimento o un gesto a due dita il "click" finale non deve premere pulsanti delle intestazioni
        el.scroll.addEventListener('click', function (e) { if (ui.suppressClick) { e.stopPropagation(); e.preventDefault(); } }, true);
        el.rows.addEventListener('pointermove', onCutHover);
        el.rows.addEventListener('pointerleave', function () { el.cutline.hidden = true; });
        el.rows.addEventListener('keydown', function (e) {
            var c = e.target.closest && e.target.closest('.st-clip');
            if (c && (e.key === 'Enter' || e.key === ' ')) {
                e.preventDefault();
                e.stopPropagation();
                state.setSelection(model.toggleClipSelection(sel(), Number(c.getAttribute('data-t')), Number(c.getAttribute('data-clip')), ui.multi || e.shiftKey || e.ctrlKey || e.metaKey));
            }
        });
        el.ruler.addEventListener('pointerdown', onRulerDown);
        el.ruler.addEventListener('pointermove', onRulerMove);
        el.ruler.addEventListener('pointerup', onRulerUp);
        el.ruler.addEventListener('pointercancel', function () { clearTimeout(ui.rulerHold); ui.rulerDown = null; ui.loopDrag = null; scheduleCanvas(); });
        el.ruler.addEventListener('lostpointercapture', function () { if (ui.loopScrollRaf && root.cancelAnimationFrame) root.cancelAnimationFrame(ui.loopScrollRaf); ui.loopScrollRaf = 0; });
        // Tocco lungo, tasto destro o doppio clic su una battuta: "Metro dalla battuta N"
        el.ruler.addEventListener('contextmenu', function (e) {
            e.preventDefault();
            clearTimeout(ui.rulerHold);
            if (ui.rulerHeld && Date.now() - ui.rulerHeld < 1500) return;      // gia' aperto dal nostro tocco lungo
            ui.rulerDown = null; ui.loopDrag = null; openMeterAt(rulerBar(e.clientX), e);
        });
        el.ruler.addEventListener('dblclick', function (e) { e.preventDefault(); openMeterAt(rulerBar(e.clientX), e); });
        var mlist = $('st-meter-changes');
        if (mlist) mlist.addEventListener('click', function (e) {
            var b = e.target.closest('[data-mt-bar]');
            if (!b || !ui.meterPop) return;
            var r = el.tempo.getBoundingClientRect();
            closePops();
            ui.meterPop.open(Number(b.getAttribute('data-mt-bar')), r.left + 24, r.top + 20);
        });
        el.scroll.addEventListener('scroll', scheduleCanvas, { passive: true });
        el.scroll.addEventListener('scroll', function () { if (lanes) lanes.refresh(); }, { passive: true });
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
            if (!(v >= 20 && v <= 300)) { showReason(tx('studio.bpm_tra_20_e_300')); renderTransport(); return; }
            var au = daw().audio, old = daw().bpm;
            var hasAudio = !!(au && au.tracks.some(function (x) { return x.clips.length > 0; }));
            if (!hasAudio || v === old) return simple(null, api.request('POST', '/api/daw/bpm', { bpm: v }), refreshIfNoUpdate);
            // Con clip audio si sceglie: adattarle al nuovo tempo (calcolo sul Pi, BPM e clip cambiano insieme alla
            // fine) o lasciarle in secondi (le tracce MIDI si spostano rispetto all'audio).
            MS.studioAudio.chooseTempo(Math.round(old), v, function (mode) {
                simple(null, api.request('POST', '/api/daw/bpm', { bpm: v, audio: mode }), refreshIfNoUpdate).then(function (r) {
                    if (!r.ok || mode === 'stretch') el.bpm.value = String(Math.round(daw().bpm));      // cambia a calcolo finito
                });
            }, function () { renderTransport(); el.bpm.value = String(Math.round(daw().bpm)); });
        });
        Array.prototype.forEach.call(doc.querySelectorAll('[data-bpm-step]'), bindBpmStep);
        var meterOther = $('st-meter-other'), meterNum = $('st-meter-num'), meterDen = $('st-meter-den');
        el.meter.addEventListener('change', function () {
            if (el.meter.value === 'other') {                     // "Altro...": numeratore e denominatore liberi
                var m = meterNow();
                meterNum.value = String(m.num); meterDen.value = String(m.den);
                meterOther.hidden = false;
                meterNum.focus();
                return;
            }
            meterOther.hidden = true;
            var p = el.meter.value.split('/');
            sendMeter(Number(p[0]), Number(p[1]));
        });
        function sendOther() {
            var n = Number(meterNum.value), d = Number(meterDen.value), m = meterNow();
            if (!(Number.isInteger(n) && n >= 1 && n <= 16) || units.METER_DENS.indexOf(d) < 0) {
                meterNum.value = String(m.num); meterDen.value = String(m.den);
                return;
            }
            if (n !== m.num || d !== m.den) sendMeter(n, d);         // la riga resta aperta: si cambia anche l'altro numero
        }
        meterNum.addEventListener('change', sendOther);
        meterDen.addEventListener('change', sendOther);
        el.snap.addEventListener('change', function () {
            ui.snap = Number(el.snap.value);
            state.setPref('studio.snap', ui.snap);
            renderTracks();
            renderInspector();
        });
        var ciSel = $('st-countin');
        ciSel.value = String(countIn());
        ciSel.addEventListener('change', function () {
            state.setPref(countInByBars() ? 'rec.countInBars' : 'rec.countIn', Number(ciSel.value));
            renderTransport();
        });
        el.returnStart.addEventListener('change', function () {
            ui.returnToStart = !!el.returnStart.checked;
            state.setPref('studio.returnToStart', ui.returnToStart);
        });
        ['input', 'change'].forEach(function (name) {
            el.inspVol.addEventListener(name, function () {
                var s = sel();
                setText(el.inspVolText, el.inspVol.value);
                MS.studioAudio.paintRange(el.inspVol);
                if (s.kind !== 'none') sendVolume(s.track, Number(el.inspVol.value), name === 'change');
            });
        });
        el.inputSel.addEventListener('change', function () {
            MS.studioAudio.saveInput(el.inputSel.value).then(function (r) {
                if (!r.ok) showReason(r.message);
                loadInput();
            });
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
            ui.laneW = null;
            applyPanelSizes();                      // il massimo dei dettagli dipende dalla larghezza
            var w = headWidth();
            if (w === HEAD_W) return;
            applyHeadW(w);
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
            scheduleNoteMap();
        });
        var wasRec = false;
        state.subscribe('transport', function (_v, _d, meta) {
            var rec = !!transport().is_recording;
            if (wasRec && !rec) {
                renderRecGrow();                                                // le note in arrivo restano finche' non arriva la mappa vera
                scheduleNoteMap(); scheduleCanvas();
                if (ui.autoArmed !== null && ui.autoArmed !== undefined) {      // armata dal Rec: si disarma
                    var aa = ui.autoArmed; ui.autoArmed = null;
                    if (trackFlag(daw(), 'arm', aa)) api.request('POST', model.isAudio(aa) ? audioUrl(aa) + '/arm' : '/api/daw/track/' + aa + '/arm', { armed: false });
                }
            }
            if (!wasRec && rec) { ui.recNotes = {}; scoreNotesVersion++; }
            var recChanged = wasRec !== rec;
            wasRec = rec;
            renderTransport();                                                  // barra in alto: in ogni vista
            if (!visible()) return;
            if (recChanged) renderEmpty();      // "Il brano è vuoto" si nasconde mentre si registra (lo stato daw arriva prima del trasporto)
            if (!(meta && meta.tick)) renderCommands();
            else if (recChanged) syncScore();
        });
        api.on('daw_tick', function (t) { if (t && t.rec && transport().is_recording) ingestRecNotes(t.rec); });
        api.on('audio_level', function (m) {
            var au = daw().audio;
            if (visible() && au && au.armed !== null && el.rowEls) MS.studioAudio.setLevel(el.rowEls[model.AUDIO_BASE + au.armed], m.level);
            if (visible() && !el.soundAudio.hidden) MS.studioAudio.setMeter($('st-au-level-insp'), m.level);
        });
        api.on('audio_import', function (s) { var m = MS.studioAudio.importMessage(s); if (m) toast(m.text, m.kind); });
        api.on('audio_fx', function (s) {                          // effetto su una clip audio
            ui.tempoFx = !!(s && s.effect === 'tempo' && s.state === 'working');   // la traccia Tempo aspetta il calcolo
            if (tempo) tempo.sync();
            MS.studioFx.update(s);
            var m = MS.studioFx.statusMessage(s);
            if (m) toast(m.text, m.kind);
        });
        api.on('audio_peaks', function (m) {                       // forma d'onda di una ripresa appena fatta
            MS.studioAudio.forgetPeaks(m.file);
            ui.rowSig = [];
            if (visible()) renderTracks();
        });
        // Audio che non va (JACK spento, matape mancante, file a un'altra frequenza, ripresa muta): si dice.
        var lastAudioError = null, lastNotice = 0;
        state.subscribe('daw', function () {
            var au = daw().audio;
            if (!au) return;
            if (au.error && au.error !== lastAudioError) toast(tx('audio.motore', { reason: au.error }), 'error');
            lastAudioError = au.error;
            if (au.notice && au.notice.n !== lastNotice) { lastNotice = au.notice.n; toast(au.notice.message, 'error'); }
        });
        // Trasporto in moto: a ogni fotogramma si spostano solo le barre (transform, nessun ricalcolo della pagina);
        // battuta e tempo 10 volte al secondo; la registrazione che cresce.
        var lastText = 0;
        if (state.onFrame) state.onFrame(function () {
            if (visible()) { renderPlayhead(); renderRecGrow(); if (lanes) lanes.frame(); if (tempo) tempo.frame(); followDrumClip(); }
            var now = Date.now();
            if (now - lastText >= 100) {                                        // battuta e tempo: barra in alto
                lastText = now;
                setText(el.bbt, fmtPos(posBeat()));
                setText(el.time, units.formatTime(posSec()));
                if (Array.isArray(daw().tempo) && ui.bpmPending == null) setText(el.tempoBpm, String(chipBpm()));
                beatLed();
            }
        });
        state.subscribe('selection', function () { if (visible()) { renderTracks(); renderCommands(); renderInspector(); } });
        state.subscribe('parts', function () {
            if (!visible()) return;
            for (var t = 0; t < 16; t++) renderHeadSound(el.rowEls[t].firstChild, t);
        });
        state.subscribe('drumkit', function () {          // nome del kit MatSynth sul canale 10
            if (!visible()) return;
            for (var t = 0; t < 16; t++) renderHeadSound(el.rowEls[t].firstChild, t);
        });
        doc.addEventListener('matsynth:viewchange', function (e) {
            if (e.detail && e.detail.view === 'studio') {
                root.requestAnimationFrame(function () {
                    renderAll(); scheduleNoteMap();
                    if (state.getPref('score.open', false)) showScore(true, false);
                    // Con la vista nascosta le misure erano 0: alla prima apparizione si ricalcolano le sfumature.
                    watched.forEach(function (n) { n.dispatchEvent(new root.Event('st:overflow')); });
                });
            } else if (ui.score && ui.score.isOpen()) showScore(false, false);
        });
    }

    function init() {
        el.root = $('st-root');
        if (!el.root) return;
        el.score = $('st-score'); el.scoreBtn = $('st-score-btn'); el.muteLive = $('st-mute-live');
        ['rows', 'scroll', 'content', 'playhead', 'cursor', 'density', 'ruler', 'bpm', 'meter', 'snap', 'play',
            'record', 'undo', 'redo', 'click', 'loop', 'bbt', 'time', 'reason', 'swatches', 'cutline', 'quant', 'selbar', 'multi', 'inspector', 'empty', 'tempo', 'more', 'clickpop', 'looppop'].forEach(function (k) { el[k] = $('st-' + k); });
        el.multiText = $('st-multi-text');
        el.inspector = $('st-inspector'); el.clipOps = $('st-clip-ops'); el.inspVol = $('st-insp-vol'); el.inspVolText = $('st-insp-voltext'); el.inspEq = $('st-insp-eq'); el.inspMix = $('st-insp-mix'); el.inspLoad = $('st-insp-load');
        el.soundAudio = $('st-sound-audio'); el.inputSel = $('st-au-input-insp'); el.inputNote = $('st-au-input-note');
        el.nav = $('st-nav'); el.navThumb = $('st-nav-thumb'); el.navCanvas = $('st-nav-canvas'); el.navPlayhead = $('st-nav-playhead');
        el.rulerCanvas = $('st-ruler-canvas');
        el.rulerPlayhead = $('st-ruler-playhead');
        el.selText = $('st-sel-text');
        el.cursorText = $('st-cursor-text');
        el.returnStart = $('st-return-start');
        el.clipEmpty = $('st-clip-empty'); el.clipForm = $('st-clip-form');
        el.clipName = $('st-clip-name'); el.clipId = $('st-clip-id'); el.clipTrack = $('st-clip-track');
        el.clipFrom = $('st-clip-from'); el.clipTo = $('st-clip-to'); el.clipLen = $('st-clip-len'); el.clipPreview = $('st-clip-preview');
        el.trackNum = $('st-track-num');
        // l'anteprima si ridisegna quando cambia misura (pannello ridimensionato) o compare (scheda aperta)
        if (root.ResizeObserver) new root.ResizeObserver(refreshClipPreview).observe(el.clipPreview);
        el.clipStart = $('st-clip-start'); el.clipEnd = $('st-clip-end');
        el.trackEmpty = $('st-track-empty'); el.trackForm = $('st-track-form'); el.trackName = $('st-track-name');
        el.addRow = $('st-add-row'); el.addBtn = $('st-add-btn');
        el.trackSize = $('st-track-size'); el.hiddenBar = $('st-hidden-bar'); el.hiddenTracks = $('st-hidden-tracks');
        el.dupDest = $('st-dup-dest'); el.dupConfig = $('st-dup-config');
        el.beatLed = $('st-beat-led');
        el.tempoBtn = $('st-tempo-btn'); el.tempoBpm = $('st-tempo-bpm'); el.tempoMeter = $('st-tempo-meter');
        el.drums = $('st-drums');
        // Dito o mouse sul pannello del batterista: la clip mostrata non cambia sotto la mano (followDrumClip).
        el.drums.addEventListener('pointerdown', function () { ui.drumsTouch = true; }, true);
        ['pointerup', 'pointercancel'].forEach(function (n) { doc.addEventListener(n, function () { ui.drumsTouch = false; }, true); });
        el.soundEmpty = $('st-sound-empty'); el.soundHost = $('st-sound-host'); el.soundBrowser = $('st-browser-host');
        el.work = el.root.querySelector('.st-work');
        applyHeadW(headWidth());
        applyPanelSizes();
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
        if (MS.studioClick) ui.clickPop = MS.studioClick.mount(el.clickpop, { api: api, daw: daw, toast: toast, refresh: refreshIfNoUpdate,
            playing: isActive, bpm: chipBpm, meter: function () { return units.meterOf(daw()); } });
        if (MS.studioLoop) ui.loopPop = MS.studioLoop.mount(el.looppop, { tx: tx, daw: daw, cursorBeat: cursorOrPlayhead,
            preview: previewLoop, apply: function (lp) { applyLoop(lp, true); },
            toggle: function () { transportCmd('toggle_loop', null, el.loop); },
            fromSel: function () { var s = sel(); return !!s && (s.kind === 'range' ? s.end_beat > s.start_beat : model.selectedClips(daw(), s).length === 1); },
            loopFromSel: function () {
                var req = model.buildRequest('loop_from_sel', daw(), sel());
                if (req.error) { showReason(req.error); return; }
                applyLoop({ start: req.body.start_beat, end: req.body.end_beat });
            } });
        if (MS.studioMeter) ui.meterPop = MS.studioMeter.mount({ api: api, daw: daw, tx: tx, toast: toast, errorText: errorText,
            busy: function () { return isActive() || daw().is_counting_in ? tx('metro.ferma') : ''; },
            done: function () { refreshIfNoUpdate(); renderAll(); } });
        buildSwatches();
        setTool('select');
        wire();
        wireQuant();
        wireResizers();
        // Popover: un tocco fuori li chiude (non i tocchi sul loro pulsante, che fa da interruttore).
        doc.addEventListener('pointerdown', function (e) {
            if (ui.ctxOpen && !el.selbar.contains(e.target)) closeCtx();
            if (!el.empty.hidden && doc.body.dataset.view === 'studio' && !el.empty.contains(e.target)) { ui.emptyDismissed = true; el.empty.hidden = true; }
            Object.keys(POPS).forEach(function (n) {
                if (el[n].hidden) return;
                if (el[n].contains(e.target) || $(POPS[n]).contains(e.target)) return;
                openPop(n, false);
            });
            if (ui.meterPop && ui.meterPop.isOpen() && !ui.meterPop.contains(e.target) && !el.ruler.contains(e.target)
                && !(e.target.closest && e.target.closest('#st-meter-changes'))) ui.meterPop.close();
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
        debug: function () { return { ppb: ui.ppb, busy: ui.busy, cursorBeat: ui.cursorBeat, noteMapRev: ui.noteMapRev }; }
    };

    init();
    // editor_model.js e auto_lane.js vengono caricati dopo questo file: le lane si montano a pagina caricata.
    if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', initLanes); else initLanes();
    if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', initTempo); else initTempo();
})(window);
