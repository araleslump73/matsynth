/* MatSynth - studio_tempo.js (traccia Tempo, docs/proposte/traccia-tempo.md)
 * La riga Tempo di Studio, fissa sotto il righello: curva a gradini dei BPM lungo il brano. Si aggiunge da "+ Traccia",
 * si toglie dalla sua intestazione. Chiusa mostra la curva; aperta ha gli strumenti della lane delle automazioni
 * (auto_lane.js in modalita' "attaccata": Seleziona, Matita, Linea a gradini per accelerando/rallentando, Cancella,
 * Valore fisso, barra di conferma, Ascolta). Il tempo disegnato resta fino al gradino successivo.
 * Confermando una modifica, se tocca clip audio, si sceglie cosa farne (studio_audio.chooseTempo): adattarle (sox sul Pi,
 * un calcolo solo, a trasporto fermo), agganciarle alla battuta o lasciarle nei secondi.
 * I punti vengono dallo stato DAW (`tempo`): nessuna richiesta in piu'. Parte pura testabile sotto Node. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.studioTempo = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var node = typeof module === 'object' && module.exports;
    var tx = (node ? require('./i18n.js') : root.MatSynth.i18n).t;
    var tempoMap = node ? require('./tempo_map.js') : root.MatSynth.tempoMap;
    var units = node ? require('./units.js') : root.MatSynth.units;
    var api = {};
    var END_BEAT = 100000;          // la pseudo-clip della lane: tutto il brano (come MAX_BEAT)
    var AUDIO_BASE = 16;

    /* ══════════════════ Parte pura ══════════════════ */

    // Primo battito in cui le due map danno tempi diversi e se da li' in poi c'e' audio (clip in battiti, come Studio).
    function audioImpact(daw, next) {
        var cur = tempoMap.of(daw), first = tempoMap.firstDifference(cur, next);
        if (first === null) return { first: null, audio: false };
        var clips = (daw && daw.clips) || {}, audio = false;
        Object.keys(clips).forEach(function (t) {
            if (Number(t) < AUDIO_BASE) return;
            (clips[t] || []).forEach(function (c) { if (Number(c.end_beat) > first + 1e-6) audio = true; });
        });
        return { first: first, audio: audio };
    }
    api.audioImpact = audioImpact;

    // I gradini dopo una modifica della lane ({from, to, points:[{beat, value}]}) -> [{beat, bpm}] per la PUT.
    function pointsAfter(daw, req) {
        return tempoMap.fromLane(tempoMap.replaceRange(tempoMap.of(daw).lanePoints(), req));
    }
    api.pointsAfter = pointsAfter;

    function r2(v) { return Math.round(v * 100) / 100; }
    function r6(v) { return Math.round(v * 1e6) / 1e6; }

    // "17", "17.3", "17.3.2" (battuta.pulsazione.sedicesimo, da 1, anche con la virgola) -> battito dall'inizio, o null.
    // Metro N/D (units.js): in /4 la pulsazione e' il quarto (4 sedicesimi), in /8 l'ottavo (2 sedicesimi).
    // Con una mappa del metro (meter_map.js) al posto di `bpmeas` vale il metro della battuta scritta (cambi di metro).
    function parsePos(text, bpmeas, beatUnit) {
        var m = String(text === undefined || text === null ? '' : text).trim().match(/^(\d+)(?:[.,:](\d+))?(?:[.,:](\d+))?$/);
        if (!m) return null;
        var bar = Number(m[1]), beat = m[2] ? Number(m[2]) : 1, six = m[3] ? Number(m[3]) : 1, start = null;
        if (bpmeas && typeof bpmeas.barToBeat === 'function') {
            if (bar < 1) return null;
            start = bpmeas.barToBeat(bar - 1);
            var mt = bpmeas.meterAt(start);
            bpmeas = mt.num; beatUnit = mt.den;
        }
        var bm = bpmeas > 0 ? bpmeas : 4, pulse = units.pulseBeats(beatUnit), sixMax = Math.max(1, Math.round(pulse * 4));
        if (bar < 1 || beat < 1 || beat > bm || six < 1 || six > sixMax) return null;
        return (start !== null ? start : (bar - 1) * bm * pulse) + (beat - 1) * pulse + (six - 1) * 0.25;
    }
    api.parsePos = parsePos;

    // Il modulo dei valori precisi -> gradini nuovi della lane ({beat, value}) o {error: chiave del testo}.
    // f = {at, to, from, bars, step, bpmeas, origin} (`bpmeas` = durata della battuta in quarti): `bars` = 0 cambio netto da `at` a `to` BPM (resta fino al gradino
    // dopo); `bars` > 0 rampa a gradini ogni `step` battiti da `from` a `to`, che arriva a `to` dopo `bars` battute.
    // `origin` = battito del gradino che si sta modificando: se `at` e' diverso, il gradino si sposta.
    function formPoints(points, f) {
        if (f.at === null || !(f.at >= 0) || f.at > END_BEAT) return { error: 'studio.tf_pos_non_valida' };
        var ok = function (v) { return isFinite(v) && v >= tempoMap.BPM_MIN && v <= tempoMap.BPM_MAX; };
        if (!ok(f.to)) return { error: 'studio.tf_bpm_non_valido' };
        var bars = Number(f.bars) || 0;
        if (bars < 0 || (f.ramp && !(bars > 0))) return { error: 'studio.tf_durata_non_valida' };
        var pts = points || [];
        if (f.origin !== null && f.origin !== undefined && f.origin > 0 && Math.abs(f.origin - f.at) > 1e-9)
            pts = pts.filter(function (p) { return Math.abs(p.beat - f.origin) > 1e-9; });     // spostato: via dal posto di prima
        var out;
        if (bars === 0) {
            out = tempoMap.replaceRange(pts, { from: f.at, to: f.at, points: [{ beat: r6(f.at), value: r2(f.to) }] });
        } else {
            if (!ok(f.from)) return { error: 'studio.tf_bpm_non_valido' };
            var len = bars * (f.bpmeas > 0 ? f.bpmeas : 4), step = f.step > 0 ? f.step : 0.25;
            var n = Math.max(1, Math.round(len / step));
            if (n > 512) return { error: 'studio.tf_troppi' };
            var add = [];
            for (var i = 0; i <= n; i++) add.push({ beat: r6(f.at + i * len / n), value: r2(f.from + (f.to - f.from) * i / n) });
            out = tempoMap.replaceRange(pts, { from: f.at, to: r6(f.at + len) + 1e-6, points: add });
        }
        if (out.length > tempoMap.MAX_POINTS) return { error: 'studio.tf_troppi' };
        return { points: out };
    }
    api.formPoints = formPoints;

    // Elimina il gradino a `beat` (non quello a 0): il tempo di prima continua.
    function withoutStep(points, beat) {
        if (!(beat > 0)) return points;
        return tempoMap.replaceRange(points.filter(function (p) { return Math.abs(p.beat - beat) > 1e-9; }), { from: 0, to: 0, points: [] });
    }
    api.withoutStep = withoutStep;

    function putRequest(daw, points, mode) {
        return { method: 'PUT', url: '/api/daw/tempo', body: { points: points, audio: mode, expected_revision: daw.revision } };
    }
    function trackRequest(daw, on, mode) {
        var body = { on: on, expected_revision: daw.revision };
        if (mode) body.audio = mode;
        return { method: 'POST', url: '/api/daw/tempo/track', body: body };
    }
    api.putRequest = putRequest;
    api.trackRequest = trackRequest;

    /* ══════════════════ DOM ══════════════════ */

    // host: daw, transport, ppb, scrollLeft, snap, fmtBeat, posBeat, cursorBeat, beatsPerMeasure, beatUnit?, barBeats?, busy, showReason,
    // edit(req) -> Promise(risposta), seekPlay(beat), stop(), relayout(), rulerTicks(from, to) -> [{beat, major}].
    api.mount = function (h) {
        var MS = root.MatSynth, doc = root.document;
        var row = doc.getElementById('st-tempo-row');
        if (!row || !MS.autoLane || !MS.editorModel) return null;
        function $(id) { return doc.getElementById(id); }
        var curve = $('st-tempo-curve'), now = $('st-tempo-now'), openBtn = $('st-tempo-open');
        var isOpen = false, synced, lastNow = '';
        var M = MS.editorModel;
        function barBeats() { return h.barBeats ? h.barBeats() : (h.beatsPerMeasure() || 4); }     // battuta in quarti (7/8 = 3.5)

        function fxBusy() { return !!(h.tempoFxBusy && h.tempoFxBusy()); }
        var ctl = MS.autoLane.create({
            M: M, api: MS.api, daw: h.daw, transport: h.transport, recording: function () { return !!h.transport().is_recording; },
            ppb: h.ppb, scrollLeft: h.scrollLeft, snap: h.snap,
            clipsOf: function () { return [{ id: 0, start_beat: 0, end_beat: END_BEAT }]; },
            revision: function () { return h.daw().revision; }, busy: function () { return h.busy() || fxBusy(); },
            fmtBeat: h.fmtBeat, posBeat: h.posBeat, cursorBeat: h.cursorBeat, beatsPerMeasure: h.beatsPerMeasure, barBeats: barBeats,
            color: function () { return '#ffab40'; }, showReason: h.showReason,
            ctrlName: function () { return tx('studio.tempo_nome'); },
            replace: function (points, req) { return tempoMap.replaceRange(points, req); },
            send: send, seekPlay: h.seekPlay, stop: h.stop
        });
        var lane = ctl.attach({
            curve: curve, canvas: $('st-tempo-canvas'), bar: $('st-tempo-bar'), barText: $('st-tempo-bar-text'),
            toolsWrap: $('st-tempo-tools'), readout: null,
            bFixed: row.querySelector('[data-st-tbar="fixed"]'), bCancel: row.querySelector('[data-st-tbar="cancel"]'),
            bOk: row.querySelector('[data-st-tbar="ok"]'), bListen: row.querySelector('[data-st-tbar="listen"]'),
            tools: row.querySelectorAll('[data-st-atool]'), emptyKey: 'studio.tempo_vuota',
            drawBack: drawBack, drawFront: drawFront
        });
        lane.setCtrl('tempo');

        // Battute in trasparenza (stessa griglia del righello) ed etichette dei BPM sui cambi, dove c'e' posto.
        function drawBack(ctx, v, w, hh) {
            var from = M.xToBeat(v, 0), to = M.xToBeat(v, w);
            (h.rulerTicks ? h.rulerTicks(from, to + 1) : []).forEach(function (tk) {
                if (!tk.major) return;
                ctx.fillStyle = '#1b1b29';
                ctx.fillRect(Math.round(M.beatToX(v, tk.beat)), 0, 1, hh);
            });
        }
        function drawFront(ctx, v, w, hh) {
            var d = h.daw();
            if (!Array.isArray(d.tempo)) return;
            var tm = tempoMap.of(d), range = tempoMap.laneRange(d.tempo), meta = { min: range[0], max: range[1], integer: true };
            var lastX = -1e9;
            ctx.font = '600 10px sans-serif'; ctx.textBaseline = 'bottom'; ctx.fillStyle = '#ffcf8a';
            tm.points.forEach(function (p) {
                var x = M.beatToX(v, p.beat);
                if (x < -40 || x > w || x - lastX < 34) return;
                lastX = x;
                var y = Math.max(14, M.valueToY(p.bpm, meta, hh, 4) - 3);
                ctx.fillText(String(Math.round(p.bpm * 10) / 10), Math.max(2, x + 3), y);
            });
        }

        // Il cambio richiesto: se tocca clip audio, prima la scelta (null = annullato).
        function chooseMode(next, title) {
            var d = h.daw(), imp = audioImpact(d, next);
            if (!imp.audio) return Promise.resolve('keep');
            return new Promise(function (resolve) {
                MS.studioAudio.chooseTempo(null, null, resolve, function () { resolve(null); },
                    title || tx('audio.tempo_traccia_titolo', { at: h.fmtBeat(imp.first) }));
            });
        }
        // Dopo una richiesta i punti tornano quelli dello stato (con l'audio da adattare la map cambia a calcolo finito).
        function resync() { synced = undefined; sync(); }
        function send(req) {
            var d = h.daw(), points = pointsAfter(d, req);
            return chooseMode(tempoMap.create(points)).then(function (mode) {
                if (!mode) return null;
                return h.edit(putRequest(d, points, mode));
            }).then(function (res) { root.setTimeout(resync, 0); return res; });
        }

        // Manda tutti i gradini (dal modulo o da Elimina), con la scelta per l'audio se serve.
        function sendPoints(points) {
            var d = h.daw();
            if (h.transport().is_playing || h.transport().is_recording) { h.showReason(tx('editor.ae_fermo_play')); return Promise.resolve(null); }
            if (h.busy() || fxBusy()) { h.showReason(tx('editor.ae_attendi')); return Promise.resolve(null); }
            return chooseMode(tempoMap.create(points)).then(function (mode) {
                if (!mode) return null;
                return h.edit(putRequest(d, points, mode));
            }).then(function (res) { root.setTimeout(resync, 0); return res; });
        }

        /* ── Valori precisi: pannello flottante (#st-tempo-dlg) ───────── */
        var dlg = $('st-tempo-dlg'), form = $('st-tempo-form'), fAt = $('st-tf-at'), fBars = $('st-tf-bars');
        var fFrom = $('st-tf-from'), fTo = $('st-tf-to'), fStep = $('st-tf-step'), fWhat = $('st-tf-what'), fSum = $('st-tf-sum');
        var valuesBtn = row.querySelector('[data-st-tempo="values"]'), hereBtn = dlg.querySelector('[data-st-tf="here"]');
        var applyBtn = dlg.querySelector('[data-st-tf="apply"]');
        // origin: battito del gradino in modifica (null = cambio nuovo). follow: la posizione segue la testina finche'
        // non si scrive una battuta o si tocca un gradino; toDirty: "A BPM" scritto a mano non si sovrascrive.
        var origin = null, follow = true, toDirty = false, mode = 'step', lastFollow = null;
        function bpmeas() { return h.beatsPerMeasure() || 4; }
        function beatUnit() { return h.beatUnit ? h.beatUnit() : 4; }
        function numVal(inp) { var v = String(inp.value).replace(',', '.').trim(); return v === '' ? NaN : Number(v); }
        function fmtBpm(v) { return isFinite(v) ? String(Math.round(v * 100) / 100) : '–'; }
        function isShown() { return !dlg.hidden; }
        function formAt() {             // la posizione scritta; quella del gradino scelto se non e' cambiata (anche fuori griglia)
            return origin !== null && fAt.value.trim() === h.fmtBeat(origin) ? origin : parsePos(fAt.value, h.meterMap ? h.meterMap() : bpmeas(), beatUnit());
        }
        function formSpec() {
            return { at: formAt(), to: numVal(fTo), from: numVal(fFrom), bars: mode === 'ramp' ? numVal(fBars) || 0 : 0, ramp: mode === 'ramp',
                step: Number(fStep.value), bpmeas: barBeats(), origin: origin };
        }
        function setMode(m) {
            mode = m === 'ramp' ? 'ramp' : 'step';
            dlg.querySelectorAll('[data-st-tf-mode]').forEach(function (b) { b.setAttribute('aria-checked', String(b.getAttribute('data-st-tf-mode') === mode)); });
            dlg.querySelectorAll('[data-st-tf-ramp]').forEach(function (n) { n.hidden = mode !== 'ramp'; });
            $('st-tf-to-label').textContent = tx(mode === 'ramp' ? 'studio.tf_a' : 'studio.tf_tempo');
            renderForm();
        }
        // Riepilogo in tempo reale (o il motivo per cui non si puo' applicare).
        function renderForm() {
            fWhat.textContent = origin !== null ? tx('studio.tf_modifica', { pos: h.fmtBeat(origin) })
                : tx(follow ? 'studio.tf_segue' : 'studio.tf_nuovo_testo');
            fWhat.classList.toggle('is-step', origin !== null);
            hereBtn.classList.toggle('is-on', follow && origin === null);
            dlg.querySelector('[data-st-tf="delete"]').hidden = !(origin > 0);
            var f = formSpec(), res = formPoints(tempoMap.of(h.daw()).lanePoints(), f), text;
            if (res.error) text = tx(res.error);
            else if (mode === 'ramp') {
                var len = f.bars * f.bpmeas, n = Math.max(1, Math.round(len / (f.step > 0 ? f.step : 0.25)));
                text = tx('studio.tf_sum_rampa', { a: h.fmtBeat(f.at), b: h.fmtBeat(f.at + len), from: fmtBpm(f.from), to: fmtBpm(f.to), n: n });
            } else text = tx('studio.tf_sum_netto', { a: h.fmtBeat(f.at), from: fmtBpm(tempoMap.of(h.daw()).bpmAt(f.at - 1e-6)), to: fmtBpm(f.to) });
            fSum.textContent = text;
            fSum.classList.toggle('is-error', !!res.error);
            applyBtn.disabled = !!res.error;
        }
        // Posizione -> campi: battuta, il tempo che c'e' prima (Da) e quello in vigore (A, se non scritto a mano).
        function fillAt(beat) {
            var tm = tempoMap.of(h.daw());
            fAt.value = h.fmtBeat(beat);
            fFrom.value = fmtBpm(tm.bpmAt(beat - 1e-6));
            if (!toDirty) fTo.value = fmtBpm(tm.bpmAt(beat));
        }
        function playheadBeat() { return Math.max(0, Math.round(h.posBeat() / 0.25) * 0.25); }
        function fillNew() {
            origin = null; follow = true; toDirty = false; lastFollow = playheadBeat();
            fillAt(lastFollow);
            renderForm();
        }
        function fillStep(beat) {
            origin = beat; follow = false; toDirty = false;
            setMode('step');
            fillAt(beat);
            showDialog(true);
            renderForm();
        }
        // Accanto alla riga Tempo, a destra della vista; resta dentro lo schermo.
        function place() {
            var r = row.getBoundingClientRect(), vw = root.innerWidth || 1024, vh = root.innerHeight || 768;
            var w = dlg.offsetWidth || 380, hh = dlg.offsetHeight || 420;
            var left = Math.max(8, Math.min(vw - w - 8, r.right - w - 12));
            var top = r.bottom + 8;
            if (top + hh > vh - 8) top = Math.max(8, vh - hh - 8);
            dlg.style.left = left + 'px'; dlg.style.top = top + 'px';
        }
        function showDialog(on) {
            dlg.hidden = !on;
            valuesBtn.setAttribute('aria-expanded', String(on));
            if (on) { place(); root.requestAnimationFrame(place); }
        }
        function openValues() {
            if (isShown()) return showDialog(false);
            if (!isOpen) setOpen(true);
            fillNew();
            showDialog(true);
            try { fTo.focus({ preventScroll: true }); fTo.select(); } catch (e) { /* ignorato */ }
        }
        function applyForm() {
            var f = formSpec(), res = formPoints(tempoMap.of(h.daw()).lanePoints(), f);
            if (res.error) { h.showReason(tx(res.error)); return; }
            sendPoints(tempoMap.fromLane(res.points)).then(function (r) {
                if (r && r.ok && mode === 'step') { origin = f.at; follow = false; toDirty = false; }
                renderForm();
            });
        }
        form.addEventListener('submit', function (e) { e.preventDefault(); applyForm(); });
        form.addEventListener('input', function (e) {
            if (e.target === fAt) follow = false;
            if (e.target === fTo) toDirty = true;
            renderForm();
        });
        form.addEventListener('change', renderForm);
        root.addEventListener('resize', function () { if (isShown()) place(); });
        dlg.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.preventDefault(); showDialog(false); } });
        dlg.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('button') : null;
            if (!b || b.disabled) return;
            if (b.hasAttribute('data-st-tf-mode')) return setMode(b.getAttribute('data-st-tf-mode'));
            var act = b.getAttribute('data-st-tf');
            if (act === 'close') return showDialog(false);
            if (act === 'here') { fillNew(); return; }
            if (act === 'minus' || act === 'plus') {
                var v = numVal(fTo);
                if (!isFinite(v)) v = tempoMap.of(h.daw()).bpmAt(formAt() || 0);
                fTo.value = fmtBpm(Math.max(tempoMap.BPM_MIN, Math.min(tempoMap.BPM_MAX, Math.round(v + (act === 'plus' ? 1 : -1)))));
                toDirty = true;
                return renderForm();
            }
            if (act === 'delete' && origin > 0) {
                var pts = withoutStep(tempoMap.of(h.daw()).lanePoints(), origin);
                sendPoints(tempoMap.fromLane(pts)).then(function (r) { if (r && r.ok) fillNew(); });
            }
        });
        // Tocco (senza trascinare) con Seleziona: il gradino sotto il dito va nel pannello.
        var tap = null;
        curve.addEventListener('pointerdown', function (e) { tap = isOpen ? { x: e.clientX, y: e.clientY } : null; }, true);
        curve.addEventListener('pointerup', function (e) {
            var t = tap; tap = null;
            if (!t || Math.abs(e.clientX - t.x) > 6 || Math.abs(e.clientY - t.y) > 6) return;
            var sel = row.querySelector('[data-st-atool="select"]');
            if (!sel || sel.getAttribute('aria-pressed') !== 'true') return;
            var rect = curve.getBoundingClientRect(), beat = (e.clientX - rect.left + h.scrollLeft()) / h.ppb();
            var pts = tempoMap.of(h.daw()).points, i = M.stepIndexAt(pts, beat);
            if (i >= 0) fillStep(pts[i].beat);
        });
        // A ogni fotogramma: testina sulla curva e, nel cambio nuovo, i campi che la seguono.
        var playhead = $('st-tempo-playhead');
        function framePanel() {
            playhead.style.transform = 'translateX(' + (h.posBeat() * h.ppb() - h.scrollLeft()) + 'px)';
            if (!isShown() || !follow || origin !== null || doc.activeElement === fAt) return;
            var b = playheadBeat();
            if (b === lastFollow) return;
            lastFollow = b;
            fillAt(b);
            renderForm();
        }

        function setOpen(on) {
            isOpen = !!on;
            row.classList.toggle('is-open', isOpen);
            openBtn.setAttribute('aria-expanded', String(isOpen));
            if (!isOpen) { lane.reset(); showDialog(false); }
            lane.render();
            if (h.relayout) h.relayout();
            root.requestAnimationFrame(function () { lane.draw(); });
        }

        function remove() {
            var d = h.daw(), tm = tempoMap.of(d);
            if (h.transport().is_playing || h.transport().is_recording) return h.showReason(tx('editor.ae_fermo_play'));
            chooseMode(tempoMap.create([{ beat: 0, bpm: tm.bpm }]), tx('audio.tempo_togli_titolo', { bpm: Math.round(tm.bpm * 10) / 10 }))
                .then(function (mode) { if (mode) return h.edit(trackRequest(h.daw(), false, mode)); });
        }

        row.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('button') : null;
            if (!b || b.disabled) return;
            if (b === openBtn) return setOpen(!isOpen);
            if (b.getAttribute('data-st-tempo') === 'remove') return remove();
            if (b.getAttribute('data-st-tempo') === 'values') return openValues();
            if (b.hasAttribute('data-st-atool')) return lane.tool(b.getAttribute('data-st-atool'));
            if (b.hasAttribute('data-st-tbar')) return lane.action(b.getAttribute('data-st-tbar'));
        });
        curve.addEventListener('pointerdown', function (e) { if (!isOpen) { e.preventDefault(); setOpen(true); return; } lane.down(e); });
        curve.addEventListener('pointermove', function (e) { if (isOpen) lane.move(e); });
        curve.addEventListener('pointerup', function (e) { if (isOpen) lane.up(e); });
        curve.addEventListener('pointercancel', function (e) { if (isOpen) lane.up(e); });

        // Stato DAW -> riga visibile o no, punti, scala.
        function sync() {
            var d = h.daw(), on = Array.isArray(d.tempo);
            if (row.hidden === on) { row.hidden = !on; if (h.relayout) h.relayout(); }
            if (!on) { if (isOpen) { isOpen = false; row.classList.remove('is-open'); } showDialog(false); synced = null; return; }
            if (d.tempo !== synced) {
                synced = d.tempo;
                lane.setPoints(tempoMap.of(d).lanePoints(), tempoMap.laneRange(d.tempo), true);
                if (isShown()) { if (origin === null && follow) { lastFollow = null; framePanel(); } else renderForm(); }
            } else lane.render();
        }
        function frame() {
            if (row.hidden) return;
            var d = h.daw(), text = String(Math.round(tempoMap.of(d).bpmAt(h.posBeat()) * 10) / 10);
            if (text !== lastNow) { lastNow = text; now.textContent = text; }
            framePanel();
            lane.frame();
        }

        return {
            sync: sync, frame: frame, setOpen: setOpen,
            draw: function () { if (!row.hidden) { lane.draw(); framePanel(); } },
            isOn: function () { return Array.isArray(h.daw().tempo); },
            add: function () {
                return h.edit(trackRequest(h.daw(), true)).then(function (r) { if (r && r.ok) { sync(); setOpen(true); } return r; });
            },
            lane: lane
        };
    };

    return api;
});
