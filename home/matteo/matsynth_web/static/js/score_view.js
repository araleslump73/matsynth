/* MatSynth - score_view.js: il Leggio dello Studio. Spartito delle tracce selezionate che scorre col brano,
 * con l'accordo che suona in grande (notazione inglese).
 * Leggerezza (il browser a volte gira sul Pi):
 *  - lo spartito si calcola una volta, nel Web Worker (score_worker.js), non durante il Play;
 *  - le pagine si disegnano una volta in canvas fuori schermo (al massimo 3 in memoria) e si mostrano copiandole;
 *  - a ogni fotogramma si disegna solo il livello sopra (linea di lettura e bagliore delle note che suonano),
 *    e solo se qualcosa e' cambiato; i bagliori sono sprite gia' sfumati (niente shadowBlur);
 *  - l'effetto "wow" del contorno (cassetto, accordo, avanzamento della battuta) e' CSS su transform/opacity;
 *  - qualita' Leggera (automatica se serve): 30 fps, densita' 1, niente pulsazioni ne' dissolvenze.
 * Le funzioni pure (paginate, activeAt) girano anche sotto Node (tests/js). */
(function (root, factory) {
    'use strict';
    var node = typeof module === 'object' && module.exports;
    var sm = node ? require('./score_model.js') : root.MatSynth.scoreModel;
    var mod = factory(sm, root);
    if (node) module.exports = mod;
    else { root.MatSynth = root.MatSynth || {}; root.MatSynth.scoreView = mod; }
})(typeof window !== 'undefined' ? window : this, function (sm, root) {
    'use strict';

    var EPS = 1e-6;
    var SP = 8;                           // spazio del pentagramma (px)
    var CHORD_H = 30;                     // riga degli accordi
    var PX_PER_BEAT = 50;                 // densita' minima (leggibile col dito)
    var MAX_BARS = 4000;
    var PAGE_CACHE = 3;
    var LINE_C = 'rgba(205, 214, 245, 0.42)';
    var BAR_C = 'rgba(205, 214, 245, 0.62)';
    var REST_C = 'rgba(232, 236, 255, 0.78)';
    var CHORD_C = '#ffd36e';
    var ACCENT = '#b18cff';

    /* ── Pure: pagine e note accese ─────────────────────────────────── */

    // Battute per pagina: si riempie la larghezza disponibile (almeno una battuta), poi le battute si allargano.
    // -> [{from, to (esclusa), start, end}]
    function paginate(bars, avail, pxPerBeat) {
        var pages = [], i = 0, k = pxPerBeat || PX_PER_BEAT;
        while (i < bars.length) {
            var j = i, beats = 0;
            while (j < bars.length && (j === i || (beats + bars[j].length) * k <= avail)) { beats += bars[j].length; j++; }
            pages.push({ from: i, to: j, start: bars[i].start, end: bars[j - 1].start + bars[j - 1].length });
            i = j;
        }
        return pages;
    }

    function pageAt(pages, beat) {
        var lo = 0, hi = pages.length - 1, r = 0;
        while (lo <= hi) { var mid = (lo + hi) >> 1; if (pages[mid].start <= beat + EPS) { r = mid; lo = mid + 1; } else hi = mid - 1; }
        return r;
    }

    // Note accese: heads ordinate per inizio; cur = {ptr, last}: il puntatore avanza col tempo (O(1) in Play),
    // dopo un salto all'indietro riparte con una ricerca binaria. Scrive gli indici accesi in `out` (riusato).
    function activeAt(heads, maxDur, beat, cur, out) {
        if (beat < cur.last - EPS || beat - cur.last > maxDur) {
            out.length = 0;
            cur.ptr = firstAfter(heads, beat - maxDur - EPS);
        }
        var keep = 0;
        for (var i = 0; i < out.length; i++) if (heads[out[i]].end > beat + EPS) out[keep++] = out[i];
        out.length = keep;
        while (cur.ptr < heads.length && heads[cur.ptr].start <= beat + EPS) {
            if (heads[cur.ptr].end > beat + EPS) out.push(cur.ptr);
            cur.ptr++;
        }
        cur.last = beat;
        return out;
    }
    function firstAfter(list, beat) {                 // primo indice con start >= beat
        var lo = 0, hi = list.length;
        while (lo < hi) { var mid = (lo + hi) >> 1; if (list[mid].start < beat) lo = mid + 1; else hi = mid; }
        return lo;
    }

    /* ── Glifi vettoriali (niente font musicali: sul Pi possono mancare) ─ */

    function trebleClef(c, x, gY) {          // gY = riga del Sol
        c.save();
        c.translate(x, gY);
        c.scale(SP, SP);
        c.lineWidth = 0.2; c.lineCap = 'round'; c.lineJoin = 'round';
        c.beginPath();
        c.moveTo(0.15, 0.1);
        c.bezierCurveTo(0.95, 0.05, 0.9, -1.25, 0.05, -1.2);
        c.bezierCurveTo(-1.25, -1.05, -1.25, 1.0, 0.15, 1.1);
        c.bezierCurveTo(1.55, 1.15, 1.6, -0.95, 0.45, -2.3);
        c.bezierCurveTo(-0.3, -3.2, -0.05, -4.55, 0.45, -4.6);
        c.bezierCurveTo(0.95, -4.2, 0.7, -3.25, -0.05, -2.55);
        c.moveTo(0.25, -4.3);
        c.lineTo(0.62, 2.45);
        c.bezierCurveTo(0.68, 3.35, -0.35, 3.45, -0.5, 2.9);
        c.stroke();
        c.beginPath(); c.arc(-0.22, 2.85, 0.32, 0, Math.PI * 2); c.fill();
        c.restore();
    }
    function bassClef(c, x, fY) {            // fY = riga del Fa
        c.save();
        c.translate(x, fY);
        c.scale(SP, SP);
        c.beginPath(); c.arc(-0.35, 0, 0.42, 0, Math.PI * 2); c.fill();
        c.lineWidth = 0.26; c.lineCap = 'round';
        c.beginPath();
        c.moveTo(-0.6, -0.1);
        c.bezierCurveTo(-0.5, -1.35, 1.75, -1.45, 1.7, 0.25);
        c.bezierCurveTo(1.65, 1.6, 0.4, 2.55, -0.75, 3.0);
        c.stroke();
        c.beginPath(); c.arc(2.25, -0.5, 0.2, 0, Math.PI * 2); c.arc(2.25, 0.5, 0.2, 0, Math.PI * 2); c.fill();
        c.restore();
    }
    function accidental(c, kind, x, y) {     // kind: 1 diesis, -1 bemolle, 0 bequadro (2/-2 doppi: due segni)
        c.save();
        c.translate(x, y);
        c.scale(SP, SP);
        c.lineCap = 'butt';
        if (kind === 1 || kind === 2) {
            c.lineWidth = 0.13;
            c.beginPath(); c.moveTo(-0.28, -1.35); c.lineTo(-0.28, 1.45); c.moveTo(0.28, -1.5); c.lineTo(0.28, 1.3); c.stroke();
            c.lineWidth = 0.32;
            c.beginPath(); c.moveTo(-0.6, -0.3); c.lineTo(0.6, -0.6); c.moveTo(-0.6, 0.6); c.lineTo(0.6, 0.3); c.stroke();
        } else if (kind === -1 || kind === -2) {
            c.lineWidth = 0.14;
            c.beginPath(); c.moveTo(-0.4, -2.1); c.lineTo(-0.4, 0.55); c.stroke();
            c.lineWidth = 0.24;
            c.beginPath(); c.moveTo(-0.4, 0.5); c.bezierCurveTo(0.75, 0.0, 0.7, -1.0, -0.4, -0.3); c.stroke();
        } else {
            c.lineWidth = 0.13;
            c.beginPath(); c.moveTo(-0.3, -1.45); c.lineTo(-0.3, 0.6); c.moveTo(0.3, -0.6); c.lineTo(0.3, 1.45); c.stroke();
            c.lineWidth = 0.3;
            c.beginPath(); c.moveTo(-0.3, -0.4); c.lineTo(0.3, -0.58); c.moveTo(-0.3, 0.58); c.lineTo(0.3, 0.4); c.stroke();
        }
        c.restore();
    }
    function notehead(c, x, y, hollow, whole) {
        c.beginPath();
        c.ellipse(x, y, SP * (whole ? 0.72 : 0.62), SP * 0.46, whole ? 0 : -0.35, 0, Math.PI * 2);
        if (hollow) {
            c.save(); c.lineWidth = SP * 0.2; c.stroke(); c.restore();
        } else c.fill();
    }
    function rest(c, base, x, staffTop) {
        var mid = staffTop + 2 * SP;
        c.save();
        if (base >= 4) c.fillRect(x - SP * 0.6, staffTop + SP, SP * 1.2, SP * 0.55);
        else if (base >= 2) c.fillRect(x - SP * 0.6, mid - SP * 0.55, SP * 1.2, SP * 0.55);
        else if (base >= 1) {
            c.lineWidth = SP * 0.24; c.lineJoin = 'round';
            c.beginPath();
            c.moveTo(x - SP * 0.25, mid - SP * 1.5);
            c.lineTo(x + SP * 0.35, mid - SP * 0.75);
            c.lineTo(x - SP * 0.3, mid - SP * 0.05);
            c.lineTo(x + SP * 0.3, mid + SP * 0.65);
            c.quadraticCurveTo(x - SP * 0.6, mid + SP * 0.4, x - SP * 0.05, mid + SP * 1.35);
            c.stroke();
        } else {
            var n = base >= 0.5 ? 1 : base >= 0.25 ? 2 : 3;
            c.lineWidth = SP * 0.16;
            c.beginPath(); c.moveTo(x + SP * 0.5, mid - SP * 0.9); c.lineTo(x - SP * 0.15, mid + SP * (0.6 + 0.9 * (n - 1))); c.stroke();
            for (var i = 0; i < n; i++) {
                var yy = mid - SP * 0.6 + i * SP * 0.9;
                c.beginPath(); c.arc(x - SP * 0.25, yy, SP * 0.27, 0, Math.PI * 2); c.fill();
                c.beginPath(); c.moveTo(x - SP * 0.25, yy + SP * 0.15); c.quadraticCurveTo(x + SP * 0.15, yy + SP * 0.35, x + SP * 0.5 - i * SP * 0.2, yy - SP * 0.3); c.stroke();
            }
        }
        c.restore();
    }

    /* ── Geometria dei righi ────────────────────────────────────────── */

    var BOTTOM = { treble: 30, bass: 18 };            // gradino della riga piu' bassa: Mi4, Sol2
    var KEY_STEPS = {                                  // armatura in chiave di violino (basso: -14)
        sharp: [38, 35, 39, 36, 33, 37, 34], flat: [34, 37, 33, 36, 32, 35, 31]
    };

    // Fasce verticali: una per traccia (doppio rigo = due pentagrammi), batteria = una riga.
    function bandsFor(score, tracks) {
        var y = CHORD_H, out = [];
        tracks.forEach(function (t) {
            var tr = score.byId[t.id];
            if (!tr) return;
            if (tr.drums) { out.push({ t: t, tr: tr, drums: true, top: y, h: 46, lineY: y + 26 }); y += 46; return; }
            var staves = [];
            var top = y + 4 * SP;
            tr.staves.forEach(function (st, i) {
                staves.push({ st: st, clef: st.clef, top: top, bottomY: top + 4 * SP, bottomStep: BOTTOM[st.clef] });
                top += 4 * SP + (i === 0 && tr.staves.length > 1 ? 5.5 * SP : 0);
            });
            var h = top - y + 3.5 * SP;
            out.push({ t: t, tr: tr, staves: staves, top: y, h: h });
            y += h;
        });
        return { bands: out, height: Math.max(y + 6, CHORD_H + 40) };
    }
    function stepY(stv, step) { return stv.bottomY - (step - stv.bottomStep) * SP / 2; }

    /* ── Montaggio ──────────────────────────────────────────────────── */

    // env: tx, getPref, setPref, tracks() -> {list:[{id, name, color, drums, notes}], audioOnly, rev},
    //      bars(endBeat) -> [{start, length, num, den, groups}], meterKey(), posBeat(), playing(), seek(beat),
    //      togglePlay(), stop(), bbt(beat), visible()
    function mount(host, env) {
        var doc = host.ownerDocument, tx = env.tx, win = doc.defaultView || root;
        host.innerHTML =
            '<span class="sc-grip" role="separator" aria-orientation="horizontal" aria-label="' + tx('score.altezza') + '" title="' + tx('score.altezza') + '"></span>' +
            '<div class="sc-head">' +
            '<div class="sc-now" aria-live="polite"><span class="sc-now-lbl">' + tx('score.accordo') + '</span>' +
            '<b class="sc-chord">–</b><span class="sc-next"></span></div>' +
            '<div class="sc-info"><span class="sc-title"><i class="fas fa-music" aria-hidden="true"></i> ' + tx('score.leggio') + '</span>' +
            '<span class="sc-tracks"></span></div>' +
            '<div class="sc-mini" role="group" aria-label="' + tx('score.trasporto') + '">' +
            '<button type="button" class="sc-chip sc-play" data-sc="play" aria-label="' + tx('score.play_pausa') + '"><i class="fas fa-play" aria-hidden="true"></i></button>' +
            '<button type="button" class="sc-chip" data-sc="stop" aria-label="' + tx('score.stop') + '"><i class="fas fa-stop" aria-hidden="true"></i></button>' +
            '<span class="sc-pos">1.1.1</span></div>' +
            '<div class="sc-tools">' +
            '<button type="button" class="sc-chip sc-icon" data-sc="prev" aria-label="' + tx('score.pagina_prima') + '" title="' + tx('score.pagina_prima') + '"><i class="fas fa-chevron-left" aria-hidden="true"></i></button>' +
            '<button type="button" class="sc-chip sc-icon" data-sc="next" aria-label="' + tx('score.pagina_dopo') + '" title="' + tx('score.pagina_dopo') + '"><i class="fas fa-chevron-right" aria-hidden="true"></i></button>' +
            '<div class="sc-seg" role="radiogroup" aria-label="' + tx('score.griglia') + '" title="' + tx('score.griglia_aiuto') + '">' +
            '<button type="button" role="radio" data-sc-grid="auto">' + tx('score.auto') + '</button>' +
            '<button type="button" role="radio" data-sc-grid="8">1/8</button>' +
            '<button type="button" role="radio" data-sc-grid="16">1/16</button>' +
            '<button type="button" role="radio" data-sc-grid="tri" aria-label="' + tx('score.terzine') + '">3</button></div>' +
            '<label class="sc-sel" title="' + tx('score.tonalita') + '"><span class="sc-sel-lbl">' + tx('score.tonalita') + '</span><select data-sc="key" aria-label="' + tx('score.tonalita') + '"></select></label>' +
            '<label class="sc-sel" title="' + tx('score.qualita_aiuto') + '"><span class="sc-sel-lbl">' + tx('score.qualita') + '</span><select data-sc="quality" aria-label="' + tx('score.qualita') + '">' +
            '<option value="auto">' + tx('score.auto') + '</option><option value="full">' + tx('score.piena') + '</option><option value="lite">' + tx('score.leggera') + '</option></select></label>' +
            '<label class="sc-sel" title="' + tx('score.accordi_da_aiuto') + '"><span class="sc-sel-lbl">' + tx('score.accordi_da') + '</span><select data-sc="chordsrc" aria-label="' + tx('score.accordi_da') + '">' +
            '<option value="song">' + tx('score.da_brano') + '</option><option value="tracks">' + tx('score.da_tracce') + '</option></select></label>' +
            '<label class="sc-sel" title="' + tx('score.dettaglio_aiuto') + '"><span class="sc-sel-lbl">' + tx('score.dettaglio') + '</span><select data-sc="chorddetail" aria-label="' + tx('score.dettaglio') + '">' +
            '<option value="full">' + tx('score.dettagliati') + '</option><option value="main">' + tx('score.principali') + '</option></select></label>' +
            '<button type="button" class="sc-chip sc-icon" data-sc="full" aria-pressed="false" aria-label="' + tx('score.schermo_intero') + '" title="' + tx('score.schermo_intero') + '"><i class="fas fa-expand" aria-hidden="true"></i></button>' +
            '<button type="button" class="sc-chip sc-icon" data-sc="close" aria-label="' + tx('score.chiudi') + '" title="' + tx('score.chiudi') + '"><i class="fas fa-times" aria-hidden="true"></i></button>' +
            '</div></div>' +
            '<div class="sc-prog" aria-hidden="true"><i></i></div>' +
            '<div class="sc-body">' +
            '<div class="sc-stage"><canvas class="sc-page is-front" aria-hidden="true"></canvas><canvas class="sc-page" aria-hidden="true"></canvas>' +
            '<canvas class="sc-over" aria-hidden="true"></canvas></div>' +
            '<div class="sc-skel" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>' +
            '<p class="sc-empty" hidden></p>' +
            '</div>';

        var q = function (s) { return host.querySelector(s); };
        var el = {
            chord: q('.sc-chord'), next: q('.sc-next'), tracks: q('.sc-tracks'), pos: q('.sc-pos'), play: q('.sc-play'),
            prog: q('.sc-prog i'), body: q('.sc-body'), stage: q('.sc-stage'), over: q('.sc-over'),
            pages: host.querySelectorAll('.sc-page'), skel: q('.sc-skel'), empty: q('.sc-empty'),
            key: q('[data-sc="key"]'), chordsrc: q('[data-sc="chordsrc"]'), chorddetail: q('[data-sc="chorddetail"]'), quality: q('[data-sc="quality"]'), full: q('[data-sc="full"]'), grip: q('.sc-grip')
        };
        var octx = el.over.getContext('2d');

        var keys = sm.keyList();
        el.key.innerHTML = '<option value="auto">' + tx('score.auto') + '</option>' + keys.map(function (k) {
            return '<option value="' + k.name + '">' + k.name + '</option>';
        }).join('');

        var opts = {
            grid: env.getPref('score.grid', 'auto'), key: env.getPref('score.key', 'auto'),
            quality: env.getPref('score.quality', 'auto'), height: env.getPref('score.h', 0),
            chordSrc: env.getPref('score.chordSrc', 'song') === 'tracks' ? 'tracks' : 'song',
            chordDetail: env.getPref('score.chordDetail', 'full') === 'main' ? 'main' : 'full'
        };
        el.key.value = opts.key; if (el.key.value !== opts.key) { opts.key = 'auto'; el.key.value = 'auto'; }
        el.quality.value = opts.quality;
        el.chordsrc.value = opts.chordSrc; el.chorddetail.value = opts.chordDetail;

        var st = {
            open: false, full: false, score: null, req: 0, pending: false, timer: null, sig: '',
            bars: [], pages: [], layout: null, width: 0, dpr: 1, lite: false, slowFrames: 0, frames: 0,
            page: -1, viewPage: null, front: 0, cache: [], heads: [], maxDur: 0, cur: { ptr: 0, last: 0 }, act: [],
            lastX: -1, drawnAct: [], dirty: [], chordIdx: -1, chordPtr: 0, chordBeat: Infinity, sprites: {}, onScreen: true,
            progScale: -1, posText: '', worker: null, workerBroken: false, fallbackCache: {}, prevActive: false
        };
        var reduced = win.matchMedia && win.matchMedia('(prefers-reduced-motion: reduce)').matches;

        function autoLite() {
            var nav = win.navigator || {};
            return (nav.hardwareConcurrency || 8) <= 4 && (win.innerWidth <= 768 ||
                /arm|aarch64/i.test((nav.platform || '') + ' ' + (nav.userAgent || '')));
        }
        function applyQuality() {
            var lite = opts.quality === 'lite' || (opts.quality === 'auto' && (st.autoLite || autoLite()));
            if (lite !== st.lite || !st.dprSet) {
                st.lite = lite; st.dprSet = true;
                host.classList.toggle('is-lite', lite);
                st.dpr = lite ? 1 : Math.min(2, win.devicePixelRatio || 1);
                relayout();
            }
        }

        /* ── Calcolo (Worker) ── */
        function worker() {
            if (st.worker || st.workerBroken || typeof win.Worker !== 'function') return st.worker;
            try {
                st.worker = new win.Worker('/static/js/score_worker.js');
                st.worker.onmessage = function (e) {
                    if (!st.open || !e.data || e.data.id !== st.req) return;
                    if (e.data.preview) {
                        renderScore(e.data.preview.result, e.data.preview.bars);
                        return;
                    }
                    if (!e.data.ok) win.console.error('[score] Worker', e.data.error);
                    done(e.data.ok ? e.data.result : null, st.lastMsg);
                };
                st.worker.onerror = function (e) { workerFailed(e); };
            } catch (e) { workerFailed(e); }
            return st.worker;
        }
        function workerFailed(e) {
            win.console.warn('[score] Worker non disponibile', e);
            st.workerBroken = true;
            if (st.worker) st.worker.terminate();
            st.worker = null;
            if (st.pending) fallback();
        }
        function request() {
            clearTimeout(st.timer); st.timer = null;
            if (!st.open) return;
            st.req++;
            st.lastMsg = null; st.pending = false;
            var info = env.tracks({ chordSrc: opts.chordSrc });
            if (!info.list.length) { st.score = null; showEmpty(info.audioOnly ? tx('score.solo_midi') : tx('score.seleziona')); return; }
            var end = 0;
            info.list.concat(info.hidden || []).forEach(function (t) { var n = t.notes; for (var i = 0; i < n.length; i++) if (n[i][2] > end) end = n[i][2]; });
            if (!end) { st.score = null; showEmpty(tx('score.nessuna_nota')); return; }
            var bars = env.bars(Math.max(end, env.posBeat()) + 0.01, MAX_BARS);
            var msg = {
                id: st.req, bars: bars, mode: opts.grid, key: opts.key, chordDetail: opts.chordDetail,
                tracks: info.list.concat(info.hidden || []).map(function (t) { return { id: t.id, sig: t.sig, notes: t.notes, drums: t.drums, hidden: t.hidden }; })
            };
            if (!st.score && bars.length >= 64) {
                var pages = paginate(bars, Math.max(120, el.body.clientWidth - 100), PX_PER_BEAT);
                msg.preview = pages[pageAt(pages, env.posBeat())];
            }
            st.nextInfo = info;
            st.lastMsg = msg;
            st.pending = true;
            if (!st.score) { el.empty.hidden = true; host.classList.add('is-loading'); }
            var w = worker();
            if (w) {
                try { w.postMessage(msg); } catch (e) { workerFailed(e); }
            } else fallback();
        }
        function fallback() {
            var msg = st.lastMsg;
            if (!msg || st.fallbackId === msg.id) return;
            st.fallbackId = msg.id;
            var job;
            function step() {
                if (!st.open || st.req !== msg.id) return;
                try {
                    if (!job) {
                        var key = sm.chooseKey(msg);
                        job = sm.compileSteps(msg, st.fallbackCache, key);
                        if (msg.preview && !st.score) {
                            var first = sm.preview(msg, key);
                            renderScore(first.result, first.bars);
                            schedule();
                            return;
                        }
                    }
                    var next = job.next();
                    if (next.done) done(next.value, msg);
                    else schedule();
                } catch (e) { win.console.error('[score] compilazione', e); done(null, msg); }
            }
            function schedule() {
                if (win.requestIdleCallback) win.requestIdleCallback(step, { timeout: 250 });
                else win.setTimeout(step, 0);
            }
            schedule();
        }
        function done(result, msg) {
            st.pending = false;
            st.lastMsg = null;
            host.classList.remove('is-loading');
            if (!result) { st.score = null; showEmpty(tx('score.errore')); return; }
            renderScore(result, msg.bars);
            st.nextInfo = null;
        }
        function renderScore(result, bars) {
            host.classList.remove('is-loading');
            st.bars = bars;
            st.info = st.nextInfo;
            st.chordIdx = -2;
            renderTracksText(st.info);
            result.byId = {};
            result.tracks.forEach(function (t) { result.byId[t.id] = t; });
            st.score = result;
            el.empty.hidden = true;
            el.stage.hidden = false;
            relayout();
            host.classList.remove('is-in'); void host.offsetWidth; host.classList.add('is-in');
        }
        function showEmpty(text) {
            el.tracks.textContent = '';
            host.classList.remove('is-loading');
            el.empty.textContent = text; el.empty.hidden = false;
            el.stage.hidden = true;
            setChord('', '');
        }
        function renderTracksText(info) {
            el.tracks.innerHTML = '';
            info.list.forEach(function (t) {
                var s = doc.createElement('span');
                s.className = 'sc-tag';
                s.style.setProperty('--sc-c', t.color);
                s.textContent = t.name;
                el.tracks.appendChild(s);
            });
        }

        /* ── Impaginazione e pagine in cache ── */
        function relayout() {
            st.cache = []; st.page = -1; st.lastX = -1;
            if (!st.score || !st.open) return;
            var w = el.body.clientWidth;
            if (!w) return;
            st.width = w;
            st.layout = bandsFor(st.score, st.info.list);
            st.headW = Math.round(4.6 * SP + Math.abs(st.score.key.fifths) * SP * 1.05 + SP);
            st.pages = paginate(st.bars, Math.max(120, w - st.headW - 10), PX_PER_BEAT);
            var h = st.layout.height, d = st.dpr;
            [el.pages[0], el.pages[1], el.over].forEach(function (cv) {
                cv.width = Math.round(w * d); cv.height = Math.round(h * d);
                cv.style.width = w + 'px'; cv.style.height = h + 'px';
            });
            el.stage.style.height = h + 'px';
            st.sprites = {};
            show(targetPage(), true);
            frame(true);
        }

        // Geometria di una pagina: x di ogni battuta e funzione beat -> x.
        function pageGeom(p) {
            var pg = st.pages[p], bars = st.bars, beats = 0, pads = 0, i;
            var x0 = st.headW, avail = st.width - x0 - 10;
            var info = [];
            for (i = pg.from; i < pg.to; i++) {
                var b = bars[i], prev = i > 0 ? bars[i - 1] : null;
                var ts = !prev || prev.num !== b.num || prev.den !== b.den || String(prev.groups) !== String(b.groups);
                var padL = SP * 1.6 + (ts ? SP * 3 : 0), padR = SP;
                info.push({ bar: b, index: i, ts: ts, padL: padL, padR: padR });
                beats += b.length; pads += padL + padR;
            }
            var k = Math.max(4, (avail - pads) / beats), x = x0;
            info.forEach(function (it) {
                it.x = x; it.w = it.padL + it.padR + it.bar.length * k; it.k = k;
                x += it.w;
            });
            return {
                bars: info, start: pg.start, end: pg.end, right: x,
                x: function (beat) {
                    var lo = 0, hi = info.length - 1, r = 0;
                    while (lo <= hi) { var mid = (lo + hi) >> 1; if (info[mid].bar.start <= beat + EPS) { r = mid; lo = mid + 1; } else hi = mid - 1; }
                    var it = info[r];
                    return it.x + it.padL + (beat - it.bar.start) * it.k;
                }
            };
        }

        function pageCanvas(p) {
            for (var i = 0; i < st.cache.length; i++) if (st.cache[i].p === p) { var hit = st.cache.splice(i, 1)[0]; st.cache.unshift(hit); return hit; }
            var cv = doc.createElement('canvas');
            cv.width = el.over.width; cv.height = el.over.height;
            var entry = { p: p, cv: cv, heads: [], chords: [], geom: null };
            drawPage(cv.getContext('2d'), p, entry);
            st.cache.unshift(entry);
            if (st.cache.length > PAGE_CACHE) st.cache.length = PAGE_CACHE;
            return entry;
        }
        function prefetch(p) {
            if (p < 0 || p >= st.pages.length) return;
            var go = function () { if (st.open && st.score && p < st.pages.length && !st.cache.some(function (e) { return e.p === p; })) pageCanvas(p); };
            if (win.requestIdleCallback) win.requestIdleCallback(go, { timeout: 600 }); else setTimeout(go, 60);
        }

        function targetPage() {
            if (!st.pages.length) return 0;
            if (st.viewPage !== null && !env.playing()) return Math.max(0, Math.min(st.pages.length - 1, st.viewPage));
            return pageAt(st.pages, env.posBeat());
        }
        function show(p, force) {
            if (!st.pages.length) return;
            if (p === st.page && !force) return;
            var entry = pageCanvas(p), back = 1 - st.front, cv = el.pages[back], c = cv.getContext('2d');
            c.clearRect(0, 0, cv.width, cv.height);
            c.drawImage(entry.cv, 0, 0);
            var dir = p > st.page ? 1 : -1;
            el.pages[back].classList.toggle('from-left', dir < 0);
            el.pages[back].classList.add('is-front');
            el.pages[st.front].classList.remove('is-front');
            st.front = back;
            st.page = p; st.entry = entry;
            st.heads = entry.heads; st.maxDur = entry.maxDur; st.cur = { ptr: 0, last: Infinity };
            st.chordBeat = Infinity; st.lastX = -1; st.act.length = 0; st.drawnAct.length = 0;
            clearOverlay(true);
            prefetch(p + 1);
        }

        /* ── Disegno di una pagina (una volta) ── */
        function drawPage(c, p, entry) {
            var d = st.dpr, g = pageGeom(p), L = st.layout, score = st.score, fifths = score.key.fifths;
            entry.geom = g;
            c.setTransform(d, 0, 0, d, 0, 0);
            c.clearRect(0, 0, st.width, L.height);
            // accordi
            c.font = '700 15px system-ui, sans-serif';
            c.textBaseline = 'middle';
            var ch = score.chords, ci = firstChord(ch, g.start);
            for (; ci < ch.length && ch[ci].start < g.end - EPS; ci++) {
                var cs = Math.max(ch[ci].start, g.start), cx = g.x(cs) - 4, carry = ch[ci].start < g.start - EPS;
                var label = carry ? '(' + ch[ci].name + ')' : ch[ci].name;
                c.fillStyle = carry ? 'rgba(255, 211, 110, 0.5)' : CHORD_C;
                c.fillText(label, cx, CHORD_H / 2 + 1);
                entry.chords.push({ start: ch[ci].start, end: ch[ci].end, x: cx, w: c.measureText(label).width, idx: ci });
            }
            var heads = entry.heads;
            L.bands.forEach(function (band) {
                var color = band.t.color;
                // bordo nel colore della traccia e nome
                var grd = c.createLinearGradient(0, band.top, 0, band.top + band.h);
                grd.addColorStop(0, hexA(color, 0)); grd.addColorStop(0.5, hexA(color, 0.9)); grd.addColorStop(1, hexA(color, 0));
                c.fillStyle = grd; c.fillRect(0, band.top + 4, 3, band.h - 8);
                c.font = '600 11px system-ui, sans-serif'; c.textBaseline = 'top';
                c.fillStyle = hexA(color, 0.95);
                c.fillText(clip(c, band.t.name, st.headW - 10), 8, band.top + 4);
                if (band.drums) { drawDrums(c, band, g, heads, color); return; }
                band.staves.forEach(function (stv) { drawStaff(c, stv, g, fifths, color, heads, p); });
                if (band.staves.length > 1) {         // graffa del doppio rigo
                    var a = band.staves[0].top, b = band.staves[1].bottomY;
                    c.strokeStyle = BAR_C; c.lineWidth = 2;
                    c.beginPath(); c.moveTo(st.headW - 4, a); c.lineTo(st.headW - 4, b); c.stroke();
                }
            });
            heads.sort(function (a, b) { return a.start - b.start; });
            entry.maxDur = heads.reduce(function (m, h) { return Math.max(m, h.end - h.start); }, 0);
            // numeri di battuta
            c.font = '500 10px system-ui, sans-serif'; c.textBaseline = 'alphabetic'; c.fillStyle = 'rgba(200, 210, 240, 0.5)';
            g.bars.forEach(function (it) { c.fillText(String(it.bar.index + 1), it.x + 3, CHORD_H + 10); });
        }
        function firstChord(ch, beat) {           // primo accordo che finisce dopo `beat` (puo' essere iniziato prima)
            var lo = 0, hi = ch.length;
            while (lo < hi) { var mid = (lo + hi) >> 1; if (ch[mid].end <= beat + EPS) lo = mid + 1; else hi = mid; }
            return lo;
        }

        function drawStaff(c, stv, g, fifths, color, heads) {
            var top = stv.top, bottom = stv.bottomY, right = g.right;
            c.strokeStyle = LINE_C; c.lineWidth = 1;
            c.beginPath();
            for (var l = 0; l < 5; l++) { var y = Math.round(top + l * SP) + 0.5; c.moveTo(8, y); c.lineTo(right, y); }
            c.stroke();
            c.strokeStyle = BAR_C; c.lineWidth = 1.2;
            c.beginPath();
            g.bars.forEach(function (it) { var x = Math.round(it.x + it.w) + 0.5; c.moveTo(x, top); c.lineTo(x, bottom); });
            c.moveTo(st.headW - 0.5, top); c.lineTo(st.headW - 0.5, bottom);
            c.stroke();
            // chiave e armatura
            c.fillStyle = 'rgba(232, 236, 255, 0.9)'; c.strokeStyle = 'rgba(232, 236, 255, 0.9)';
            if (stv.clef === 'treble') trebleClef(c, 8 + 1.4 * SP, stepY(stv, 32)); else bassClef(c, 8 + 1.1 * SP, stepY(stv, 24));
            var n = Math.abs(fifths), list = fifths > 0 ? KEY_STEPS.sharp : KEY_STEPS.flat, shift = stv.clef === 'bass' ? -14 : 0;
            for (var i = 0; i < n; i++) accidental(c, fifths > 0 ? 1 : -1, 8 + 4.4 * SP + i * SP * 1.05, stepY(stv, list[i] + shift));
            // metro
            c.font = '800 ' + Math.round(SP * 2.3) + 'px system-ui, sans-serif'; c.textAlign = 'center'; c.textBaseline = 'middle';
            g.bars.forEach(function (it) {
                if (!it.ts) return;
                var x = it.x + SP * 1.9;
                c.fillText(String(it.bar.num), x, top + SP);
                c.fillText(String(it.bar.den), x, top + 3 * SP);
            });
            c.textAlign = 'start';
            // eventi
            var items = stv.st.items, from = firstAfter(items, g.start - EPS), to = firstAfter(items, g.end - EPS);
            var ev = [];
            for (var k = from; k < to; k++) ev.push(layoutItem(items[k], stv, g));
            beams(c, ev, stv, color);
            for (var m = 0; m < ev.length; m++) drawItem(c, ev[m], stv, color, heads, items, from + m, g);
        }

        // Posizioni di un evento: x della testa, gradini, gambo (direzione scelta dopo per i gruppi).
        function layoutItem(it, stv, g) {
            var x = g.x(it.start) + SP * 0.4;
            if (it.whole) x = g.x(it.start) + (g.x(it.start + it.dur - EPS) - g.x(it.start)) / 2;
            var lo = 99, hi = -99;
            it.heads.forEach(function (h) { lo = Math.min(lo, h.step); hi = Math.max(hi, h.step); });
            var mid = stv.bottomStep + 4;
            return { it: it, x: x, lo: lo, hi: hi, up: (lo + hi) / 2 < mid, beam: null, levels: levelsOf(it.base) };
        }
        function levelsOf(base) { return base <= 0.125 + EPS ? 3 : base <= 0.25 + EPS ? 2 : base <= 0.5 + EPS ? 1 : 0; }
        function stemX(e) { return e.up ? e.x + SP * 0.56 : e.x - SP * 0.56; }

        // Travature: eventi consecutivi della stessa battuta e dello stesso gruppo, ottavi o meno, senza pause.
        function beams(c, ev, stv, color) {
            var i = 0;
            while (i < ev.length) {
                var e = ev[i];
                if (e.it.rest || !e.levels) { i++; continue; }
                var j = i + 1;
                while (j < ev.length && !ev[j].it.rest && ev[j].levels && ev[j].it.bar === e.it.bar && ev[j].it.group === e.it.group && ev[j].it.tri === e.it.tri) j++;
                if (j - i >= 2) {
                    var grp = ev.slice(i, j), sum = 0;
                    grp.forEach(function (x) { sum += (x.lo + x.hi) / 2; });
                    var up = sum / grp.length < stv.bottomStep + 4;
                    grp.forEach(function (x) { x.up = up; });
                    var first = grp[0], last = grp[grp.length - 1];
                    var ideal = function (x) { return up ? stepY(stv, x.hi) - 3.5 * SP : stepY(stv, x.lo) + 3.5 * SP; };
                    var x0 = stemX(first), x1 = stemX(last);
                    var slope = x1 > x0 ? Math.max(-0.12, Math.min(0.12, (ideal(last) - ideal(first)) / (x1 - x0))) : 0;
                    var off = 0;
                    grp.forEach(function (x) {
                        var dy = ideal(x) - (ideal(first) + slope * (stemX(x) - x0));
                        off = up ? Math.min(off, dy) : Math.max(off, dy);
                    });
                    var line = function (x) { return ideal(first) + off + slope * (x - x0); };
                    grp.forEach(function (x) { x.beam = line; });
                    c.fillStyle = color;
                    var th = SP * 0.5, gap = SP * 0.75 * (up ? 1 : -1);
                    for (var lv = 1; lv <= 3; lv++) {
                        var k = 0;
                        while (k < grp.length) {
                            if (grp[k].levels < lv) { k++; continue; }
                            var m = k;
                            while (m + 1 < grp.length && grp[m + 1].levels >= lv) m++;
                            var xa = stemX(grp[k]), xb = stemX(grp[m]);
                            if (m === k) {                    // mezza trave verso il vicino
                                if (lv === 1) { k++; continue; }
                                var toPrev = k > 0;
                                xb = xa + (toPrev ? -1 : 1) * SP * 1.2;
                            }
                            var ya = line(xa) + (lv - 1) * gap, yb = line(xb) + (lv - 1) * gap;
                            c.beginPath();
                            c.moveTo(xa, ya - (up ? 0 : th)); c.lineTo(xb, yb - (up ? 0 : th));
                            c.lineTo(xb, yb + (up ? th : 0)); c.lineTo(xa, ya + (up ? th : 0)); c.closePath(); c.fill();
                            k = m + 1;
                        }
                    }
                    if (first.it.tri) tripletMark(c, grp, up, stv);
                } else if (e.it.tri) tripletMark(c, [e], e.up, stv);
                i = j;
            }
        }
        function tripletMark(c, grp, up, stv) {
            var a = grp[0].x, b = grp[grp.length - 1].x, y = up ? stv.top - SP * 1.4 : stv.bottomY + SP * 2.2;
            grp.forEach(function (x) { if (x.beam) y = up ? Math.min(y, x.beam(stemX(x)) - SP * 1.1) : Math.max(y, x.beam(stemX(x)) + SP * 1.6); });
            c.save(); c.font = 'italic 700 11px system-ui, sans-serif'; c.textAlign = 'center'; c.textBaseline = 'middle';
            c.fillStyle = 'rgba(232, 236, 255, 0.85)'; c.fillText('3', (a + b) / 2, y); c.restore();
        }

        function drawItem(c, e, stv, color, heads, items, idx, g) {
            var it = e.it;
            if (it.rest) {
                c.fillStyle = REST_C; c.strokeStyle = REST_C;
                rest(c, it.whole ? 4 : it.base, e.x, stv.top);
                if (it.dots) dot(c, e.x + SP * 1.1, stv.top + SP * 1.5);
                return;
            }
            c.fillStyle = color; c.strokeStyle = color;
            var hollow = it.base >= 2, whole = it.base >= 4;
            // teste: le seconde vicine si spostano dall'altra parte del gambo
            var hs = it.heads.slice().sort(function (a, b) { return e.up ? a.step - b.step : b.step - a.step; });
            var prevStep = null, prevShift = false;
            var accCol = 0, lastAccStep = null;
            hs.forEach(function (h) {
                var shift = prevStep !== null && Math.abs(h.step - prevStep) === 1 && !prevShift;
                prevShift = shift; prevStep = h.step;
                var hx = e.x + (shift ? (e.up ? 1 : -1) * SP * 1.12 : 0), y = stepY(stv, h.step);
                ledger(c, stv, hx, h.step);
                notehead(c, hx, y, hollow, whole);
                if (h.acc !== null && h.acc !== undefined) {
                    if (lastAccStep !== null && Math.abs(h.step - lastAccStep) < 6) accCol++; else accCol = 0;
                    lastAccStep = h.step;
                    var ax = e.x - SP * 1.5 - accCol * SP * 1.1 - (!e.up && shift ? SP * 1.1 : 0);
                    accidental(c, h.acc === 0 ? 0 : h.acc > 0 ? 1 : -1, ax, y);
                    if (Math.abs(h.acc) === 2) accidental(c, h.acc > 0 ? 1 : -1, ax - SP * 0.9, y);
                }
                if (it.dots) dot(c, e.x + SP * 1.25 + (shift && e.up ? SP * 1.1 : 0), (h.step - stv.bottomStep) % 2 === 0 ? y - SP / 2 : y);
                if (h.tieOut) {
                    var nx = idx + 1 < items.length && items[idx + 1].start < g.end - EPS ? g.x(items[idx + 1].start) + SP * 0.4 - SP * 0.7 : g.right - 2;
                    tie(c, hx + SP * 0.7, nx, y, !e.up);
                }
                heads.push({ x: hx, y: y, start: it.start, end: it.start + it.dur, color: color });
            });
            if (whole) return;
            // gambo
            var sx = stemX(e), yA = e.up ? stepY(stv, e.lo) : stepY(stv, e.hi);
            var yB = e.beam ? e.beam(sx) : e.up ? stepY(stv, e.hi) - 3.5 * SP : stepY(stv, e.lo) + 3.5 * SP;
            c.lineWidth = 1.3;
            c.beginPath(); c.moveTo(sx, yA); c.lineTo(sx, yB); c.stroke();
            if (!e.beam && e.levels) {                    // code
                c.lineWidth = SP * 0.26;
                for (var f = 0; f < e.levels; f++) {
                    var fy = yB + (e.up ? 1 : -1) * f * SP * 0.85;
                    c.beginPath();
                    c.moveTo(sx, fy);
                    c.bezierCurveTo(sx + SP * 0.2, fy + (e.up ? 1 : -1) * SP * 1.0, sx + SP * 1.4, fy + (e.up ? 1 : -1) * SP * 1.3, sx + SP * 0.9, fy + (e.up ? 1 : -1) * SP * 2.6);
                    c.stroke();
                }
            }
        }
        function ledger(c, stv, x, step) {
            var b = stv.bottomStep, t = b + 8;
            c.save(); c.strokeStyle = LINE_C; c.lineWidth = 1;
            c.beginPath();
            for (var s = b - 2; s >= step; s -= 2) { var y = Math.round(stepY(stv, s)) + 0.5; c.moveTo(x - SP * 1.05, y); c.lineTo(x + SP * 1.05, y); }
            for (var u = t + 2; u <= step; u += 2) { var y2 = Math.round(stepY(stv, u)) + 0.5; c.moveTo(x - SP * 1.05, y2); c.lineTo(x + SP * 1.05, y2); }
            c.stroke(); c.restore();
        }
        function dot(c, x, y) { c.beginPath(); c.arc(x, y, SP * 0.2, 0, Math.PI * 2); c.fill(); }
        function tie(c, x0, x1, y, below) {
            if (x1 <= x0 + 2) x1 = x0 + SP;
            var s = below ? 1 : -1, yy = y + s * SP * 0.6, h = Math.min(SP * 1.4, (x1 - x0) * 0.18 + SP * 0.4);
            c.beginPath();
            c.moveTo(x0, yy);
            c.quadraticCurveTo((x0 + x1) / 2, yy + s * h, x1, yy);
            c.quadraticCurveTo((x0 + x1) / 2, yy + s * (h - SP * 0.28), x0, yy);
            c.fill();
        }
        function drawDrums(c, band, g, heads, color) {
            c.strokeStyle = LINE_C; c.lineWidth = 1;
            c.beginPath(); c.moveTo(8, band.lineY + 0.5); c.lineTo(g.right, band.lineY + 0.5); c.stroke();
            c.fillStyle = color;
            var hits = band.tr.hits, i = firstAfter(hits, g.start - EPS);
            for (; i < hits.length && hits[i].start < g.end - EPS; i++) {
                var x = g.x(hits[i].start) + SP * 0.4, y = band.lineY;
                c.beginPath(); c.moveTo(x, y - SP * 0.6); c.lineTo(x + SP * 0.55, y); c.lineTo(x, y + SP * 0.6); c.lineTo(x - SP * 0.55, y); c.closePath(); c.fill();
                heads.push({ x: x, y: y, start: hits[i].start, end: hits[i].end, color: color });
            }
        }

        /* ── Livello sopra: a ogni fotogramma, il minimo ── */
        function sprite(color) {
            var s = st.sprites[color];
            if (s) return s;
            var d = st.dpr, r = 22, cv = doc.createElement('canvas');
            cv.width = cv.height = Math.ceil(r * 2 * d);
            var c = cv.getContext('2d'), gr = c.createRadialGradient(r * d, r * d, 0, r * d, r * d, r * d);
            gr.addColorStop(0, 'rgba(255, 255, 255, 0.95)'); gr.addColorStop(0.18, hexA(color, 0.95));
            gr.addColorStop(0.5, hexA(color, 0.35)); gr.addColorStop(1, hexA(color, 0));
            c.fillStyle = gr; c.fillRect(0, 0, cv.width, cv.height);
            st.sprites[color] = cv;
            return cv;
        }
        function lineSprite() {
            if (st.sprites._line) return st.sprites._line;
            var d = st.dpr, w = 28, cv = doc.createElement('canvas');
            cv.width = Math.ceil(w * d); cv.height = 4;
            var c = cv.getContext('2d'), gr = c.createLinearGradient(0, 0, cv.width, 0);
            gr.addColorStop(0, 'rgba(177, 140, 255, 0)'); gr.addColorStop(0.42, 'rgba(177, 140, 255, 0.28)');
            gr.addColorStop(0.5, 'rgba(240, 232, 255, 0.95)'); gr.addColorStop(0.58, 'rgba(177, 140, 255, 0.28)'); gr.addColorStop(1, 'rgba(177, 140, 255, 0)');
            c.fillStyle = gr; c.fillRect(0, 0, cv.width, cv.height);
            st.sprites._line = cv;
            return cv;
        }
        function clearOverlay(all) {
            var d = st.dpr;
            if (all || st.dirty.length > 24) { octx.setTransform(1, 0, 0, 1, 0, 0); octx.clearRect(0, 0, el.over.width, el.over.height); }
            else {
                octx.setTransform(1, 0, 0, 1, 0, 0);
                for (var i = 0; i < st.dirty.length; i++) { var r = st.dirty[i]; octx.clearRect(r[0] * d - 1, r[1] * d - 1, r[2] * d + 2, r[3] * d + 2); }
            }
            st.dirty.length = 0;
        }
        function mark(x, y, w, h) { st.dirty.push([x, y, w, h]); }

        // Un fotogramma: pagina giusta, linea di lettura, note accese, accordo attuale, avanzamento della battuta.
        function frame(force) {
            if (!st.open) return;
            if (!force && (!st.onScreen || doc.hidden || !env.visible())) return;
            var playing = env.playing();
            if (playing !== st.prevActive) {
                el.play.querySelector('i').className = playing ? 'fas fa-pause' : 'fas fa-play';
                if (playing) st.viewPage = null;
                st.prevActive = playing;
            }
            if (!st.score || !st.pages.length) return;
            var t0 = win.performance ? win.performance.now() : 0;
            if (st.lite && playing && !force && t0 < st.nextFrame) return;
            st.nextFrame = t0 + 1000 / 30;
            var beat = env.posBeat();
            var p = targetPage();
            if (p !== st.page) show(p);
            if (!st.entry) return;
            var g = st.entry.geom, inPage = beat >= g.start - EPS && beat < g.end + EPS;
            var x = inPage ? Math.round(g.x(beat)) : -1;
            var count = st.act.length;
            activeAt(st.heads, st.maxDur, beat, st.cur, st.act);
            var actChanged = count !== st.act.length;
            for (var j = 0; !actChanged && j < st.act.length; j++) actChanged = st.act[j] !== st.drawnAct[j];
            var pulse = playing && !st.lite && !reduced;
            if (force || pulse || x !== st.lastX || actChanged) {
                st.lastX = x;
                st.drawnAct.length = st.act.length;
                for (var j = 0; j < st.act.length; j++) st.drawnAct[j] = st.act[j];
                clearOverlay(force);
                var d = st.dpr, H = st.layout.height;
                octx.setTransform(d, 0, 0, d, 0, 0);
                // accordo attuale nella riga in alto
                var chs = st.entry.chords;
                for (var k = 0; k < chs.length; k++) {
                    if (beat >= chs[k].start - EPS && (k + 1 >= chs.length || beat < chs[k + 1].start - EPS)) {
                        octx.fillStyle = 'rgba(255, 211, 110, 0.16)';
                        roundRect(octx, chs[k].x - 6, 4, chs[k].w + 12, CHORD_H - 8, 7); octx.fill();
                        mark(chs[k].x - 6, 4, chs[k].w + 12, CHORD_H - 8);
                    }
                }
                if (x >= 0) {
                    octx.drawImage(lineSprite(), x - 14, 0, 28, H);
                    mark(x - 14, 0, 28, H);
                }
                if (st.act.length) {
                    var ph = pulse ? 0.78 + 0.22 * Math.cos(beatPhase(beat) * Math.PI * 2) : 1;
                    octx.globalCompositeOperation = 'lighter';
                    octx.globalAlpha = ph;
                    for (var i = 0; i < st.act.length; i++) {
                        var h = st.heads[st.act[i]];
                        octx.drawImage(sprite(h.color), h.x - 22, h.y - 22, 44, 44);
                        mark(h.x - 22, h.y - 22, 44, 44);
                    }
                    octx.globalAlpha = 1;
                    octx.globalCompositeOperation = 'source-over';
                }
            }
            updateChord(beat);
            updateProgress(beat);
            if (st.full) {
                var txt = env.bbt(beat);
                if (txt !== st.posText) { st.posText = txt; el.pos.textContent = txt; }
            }
            if (t0 && playing && opts.quality === 'auto' && !st.lite) {     // Auto: se fatica, passa a Leggera
                var dt = win.performance.now() - t0;
                st.frames++;
                if (dt > 8) st.slowFrames++;
                if (st.frames >= 90) {
                    if (st.slowFrames > 30) { st.autoLite = true; applyQuality(); }
                    st.frames = 0; st.slowFrames = 0;
                }
            }
        }
        function beatPhase(beat) { return beat - Math.floor(beat); }

        function updateChord(beat) {
            var ch = st.score.chords, i = st.chordPtr;
            if (beat < st.chordBeat - EPS) i = firstChord(ch, beat);
            while (i < ch.length && ch[i].end <= beat + EPS) i++;
            st.chordBeat = beat;
            st.chordPtr = i;
            var cur = i < ch.length && ch[i].start <= beat + EPS ? i : i - 1;     // nei buchi resta l'ultimo partito
            if (cur === st.chordIdx) return;
            st.chordIdx = cur;
            var nextI = cur >= 0 ? cur + 1 : i;
            setChord(cur >= 0 ? ch[cur].name : '', nextI < ch.length ? ch[nextI].name : '');
        }
        function setChord(name, next) {
            if (el.chord.textContent !== (name || '–')) {
                el.chord.textContent = name || '–';
                el.chord.classList.toggle('is-none', !name);
                if (name && !st.lite && !reduced && el.chord.animate) {
                    el.chord.animate([{ transform: 'scale(1.14)', opacity: 0.55 }, { transform: 'scale(1)', opacity: 1 }],
                        { duration: 260, easing: 'cubic-bezier(.2,.9,.3,1.3)' });
                }
            }
            var n = next ? '→ ' + next : '';
            if (el.next.textContent !== n) el.next.textContent = n;
        }
        function updateProgress(beat) {
            var bars = st.bars, b = bars[sm.barIndexAt(bars, beat)];
            var f = b ? Math.max(0, Math.min(1, (beat - b.start) / b.length)) : 0;
            if (Math.abs(f - st.progScale) < 0.004) return;
            st.progScale = f;
            el.prog.style.transform = 'scaleX(' + f.toFixed(3) + ')';
        }

        /* ── Gesti: tocco = vai li', trascina = sfoglia ── */
        var gesture = null;
        el.stage.addEventListener('pointerdown', function (e) {
            gesture = { x: e.clientX, y: e.clientY, id: e.pointerId };
        });
        el.stage.addEventListener('pointerup', function (e) {
            if (!gesture || gesture.id !== e.pointerId) return;
            var dx = e.clientX - gesture.x, dy = e.clientY - gesture.y;
            gesture = null;
            if (Math.abs(dx) > 48 && Math.abs(dx) > Math.abs(dy) * 1.5) { turn(dx < 0 ? 1 : -1); return; }
            if (Math.abs(dx) > 8 || Math.abs(dy) > 8 || !st.entry) return;
            var r = el.stage.getBoundingClientRect(), x = e.clientX - r.left, g = st.entry.geom;
            for (var i = 0; i < g.bars.length; i++) {
                var it = g.bars[i];
                if (x < it.x + it.w || i === g.bars.length - 1) {
                    var off = Math.max(0, Math.min(it.bar.length - EPS, (x - it.x - it.padL) / it.k));
                    var pulse = 4 / (it.bar.den || 4);
                    st.viewPage = null;
                    env.seek(it.bar.start + Math.min(it.bar.length - pulse, Math.floor(off / pulse + 0.25) * pulse));
                    return;
                }
            }
        });
        el.stage.addEventListener('pointercancel', function () { gesture = null; });

        function turn(dir) {
            if (!st.pages.length) return;
            var base = st.page < 0 ? 0 : st.page;
            st.viewPage = Math.max(0, Math.min(st.pages.length - 1, base + dir));
            if (env.playing()) {                                 // in Play si sfoglia saltando li'
                env.seek(st.pages[st.viewPage].start);
                st.viewPage = null;
                return;
            }
            frame(true);
        }

        host.addEventListener('click', function (e) {
            var g = e.target.closest('[data-sc-grid]');
            if (g) { setGrid(g.getAttribute('data-sc-grid')); return; }
            var b = e.target.closest('[data-sc]');
            if (!b || b.tagName === 'SELECT') return;
            switch (b.getAttribute('data-sc')) {
                case 'close': env.close(); break;
                case 'full': setFull(!st.full); break;
                case 'prev': turn(-1); break;
                case 'next': turn(1); break;
                case 'play': env.togglePlay(); break;
                case 'stop': env.stop(); break;
            }
        });
        el.key.addEventListener('change', function () { opts.key = el.key.value; env.setPref('score.key', opts.key); request(); });
        el.chordsrc.addEventListener('change', function () { opts.chordSrc = el.chordsrc.value; env.setPref('score.chordSrc', opts.chordSrc); request(); });
        el.chorddetail.addEventListener('change', function () { opts.chordDetail = el.chorddetail.value; env.setPref('score.chordDetail', opts.chordDetail); request(); });
        el.quality.addEventListener('change', function () {
            opts.quality = el.quality.value; env.setPref('score.quality', opts.quality);
            st.autoLite = false; st.dprSet = false; applyQuality();
        });
        function setGrid(mode) {
            opts.grid = mode; env.setPref('score.grid', mode);
            renderGrid();
            request();
        }
        function renderGrid() {
            Array.prototype.forEach.call(host.querySelectorAll('[data-sc-grid]'), function (b) {
                b.setAttribute('aria-checked', String(b.getAttribute('data-sc-grid') === opts.grid));
            });
        }
        function setFull(on) {
            st.full = on;
            host.classList.toggle('is-full', on);
            el.full.setAttribute('aria-pressed', String(on));
            el.full.querySelector('i').className = on ? 'fas fa-compress' : 'fas fa-expand';
            st.posText = '';
            if (st.score) relayoutSoon(0);
        }
        host.addEventListener('keydown', function (e) {
            if (st.full && e.key === 'Escape') { e.stopPropagation(); setFull(false); }
        });

        // Altezza del cassetto: la maniglia in alto (dito o mouse).
        el.grip.addEventListener('pointerdown', function (e) {
            if (st.full) return;
            e.preventDefault();
            var y0 = e.clientY, h0 = host.getBoundingClientRect().height;
            el.grip.setPointerCapture(e.pointerId);
            host.classList.add('is-sizing');
            function move(ev) { setHeight(h0 + (y0 - ev.clientY)); }
            function up() {
                el.grip.removeEventListener('pointermove', move);
                el.grip.removeEventListener('pointerup', up);
                el.grip.removeEventListener('pointercancel', up);
                host.classList.remove('is-sizing');
                env.setPref('score.h', opts.height);
            }
            el.grip.addEventListener('pointermove', move);
            el.grip.addEventListener('pointerup', up);
            el.grip.addEventListener('pointercancel', up);
        });
        function setHeight(h) {
            var max = Math.max(200, (win.innerHeight || 800) * 0.75);
            opts.height = Math.round(Math.max(150, Math.min(max, h)));
            host.style.setProperty('--sc-h', opts.height + 'px');
        }

        // Ridimensionamento: un solo ricalcolo a mano ferma (si rifanno solo le pagine in cache).
        var rsTimer = null;
        function relayoutSoon(ms) { clearTimeout(rsTimer); rsTimer = setTimeout(function () { if (el.body.clientWidth !== st.width) relayout(); else if (ms === 0) relayout(); }, ms === undefined ? 160 : ms); }
        if (win.ResizeObserver) new win.ResizeObserver(function () { if (st.open) relayoutSoon(); }).observe(el.body);
        if (win.IntersectionObserver) new win.IntersectionObserver(function (en) { st.onScreen = en[en.length - 1].isIntersecting; }).observe(host);

        /* ── API verso lo Studio ── */
        function open() {
            if (st.open) return;
            st.open = true;
            host.hidden = false;
            if (opts.height) setHeight(opts.height);
            renderGrid();
            st.dprSet = false;
            applyQuality();
            sync(true);
        }
        function close() {
            if (!st.open) return;
            st.open = false;
            clearTimeout(st.timer); st.timer = null;
            clearTimeout(rsTimer);
            st.req++; st.pending = false; st.lastMsg = null; st.nextInfo = null;
            if (st.full) setFull(false);
            host.hidden = true;
            el.stage.hidden = true;
            // spento non costa: niente canvas in memoria ne' Worker acceso
            st.cache = []; st.score = null; st.sprites = {}; st.sig = '';
            st.entry = null; st.heads = []; st.bars = []; st.pages = []; st.info = null; st.layout = null;
            st.act.length = 0; st.drawnAct.length = 0; st.viewPage = null;
            [el.pages[0], el.pages[1], el.over].forEach(function (cv) { cv.width = cv.height = 0; });
            if (st.worker) { st.worker.terminate(); st.worker = null; }
            st.fallbackCache = {};
        }
        // Chiamata dallo Studio quando cambia qualcosa (stato, selezione, note): ricalcola solo se serve.
        function sync(force) {
            if (!st.open) return;
            var sig = env.signature();
            if (force || sig !== st.sig) {
                st.sig = sig;
                if (st.timer === null) st.timer = setTimeout(request, force ? 0 : 120);
                return;
            }
            if (!env.playing()) frame();                    // da fermo: segue il cursore
        }

        return {
            open: open, close: close, isOpen: function () { return st.open; }, sync: sync,
            frame: function () { frame(false); }
        };
    }

    function roundRect(c, x, y, w, h, r) {
        c.beginPath();
        if (c.roundRect) { c.roundRect(x, y, w, h, r); return; }
        c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r);
        c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath();
    }
    function hexA(hex, a) {
        var m = /^#?([0-9a-f]{6})$/i.exec(String(hex || ''));
        if (!m) return 'rgba(177, 140, 255, ' + a + ')';
        var n = parseInt(m[1], 16);
        return 'rgba(' + (n >> 16) + ', ' + ((n >> 8) & 255) + ', ' + (n & 255) + ', ' + a + ')';
    }
    function clip(c, text, w) {
        var s = String(text || '');
        if (c.measureText(s).width <= w) return s;
        while (s.length > 1 && c.measureText(s + '…').width > w) s = s.slice(0, -1);
        return s + '…';
    }

    return { mount: mount, paginate: paginate, pageAt: pageAt, activeAt: activeAt, ACCENT: ACCENT };
});
