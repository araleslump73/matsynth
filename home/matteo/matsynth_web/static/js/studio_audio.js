/* MatSynth - studio_audio.js
 * Quello che in Studio riguarda solo le tracce audio: intestazione, forma d'onda delle clip, caricamento di un
 * file, scelta "MIDI o audio" quando si aggiunge una traccia, livello dell'ingresso. Il resto (righe, clip,
 * selezione, trascinamento, strumenti) e' quello delle tracce MIDI, in studio.js e studio_model.js.
 *  - Nessun timer periodico: livello e conversione arrivano con gli eventi `audio_level` e `audio_import`.
 *  - La forma d'onda si scarica una volta per file (un byte per centesimo di secondo) e si disegna sulla clip. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.studioAudio = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;
    var api = {};
    var BUCKETS_PER_S = 100;
    var MAX_CANVAS = 4000;

    /* ══════════════════ Parte pura ══════════════════ */

    // Massimo dei picchi (0..255) fra i secondi `from` e `to` del file.
    function peakBetween(peaks, from, to) {
        var a = Math.max(0, Math.floor(from * BUCKETS_PER_S));
        var b = Math.min(peaks.length, Math.max(a + 1, Math.ceil(to * BUCKETS_PER_S)));
        var m = 0;
        for (var i = a; i < b; i++) if (peaks[i] > m) m = peaks[i];
        return m;
    }

    // La clip `id` dello stato audio (con file e punto di partenza), o null.
    function findClip(daw, id) {
        var tracks = daw && daw.audio ? daw.audio.tracks : [];
        for (var i = 0; i < (tracks || []).length; i++) {
            var clips = tracks[i].clips || [];
            for (var j = 0; j < clips.length; j++) if (clips[j].id === id) return clips[j];
        }
        return null;
    }

    // Scelte dell'ingresso di registrazione: nessuno, ogni canale (mono), ogni coppia (stereo). `captures`: ingressi
    // che JACK ha aperto (0 = non ancora: si propongono i primi due, che valgono dopo il riavvio).
    function inputOptions(captures, current) {
        var n = Math.max(2, captures || 0, current && current.length ? current[current.length - 1] : 0);
        var out = [{ value: '', label: tx('audio.nessun_ingresso') }];
        for (var i = 1; i <= n; i++) out.push({ value: String(i), label: tx('audio.ingresso_mono', { n: i }) });
        for (var j = 1; j < n; j += 2) out.push({ value: j + ',' + (j + 1), label: tx('audio.ingresso_stereo', { a: j, b: j + 1 }) });
        return out;
    }

    /* EQ di una traccia: le stesse bande e formule di mateq/eq.h (RBJ, shelf 100 Hz, campana 1 kHz Q 0,7, shelf 8 kHz),
     * per disegnare la curva che si sente davvero. */
    var EQ_BANDS = [{ key: 'low', hz: 100 }, { key: 'mid', hz: 1000 }, { key: 'high', hz: 8000 }];
    var EQ_FS = 48000, EQ_MAX = 12;

    function eqOf(t) {
        var out = {};
        EQ_BANDS.forEach(function (b) { out[b.key] = t && t.eq && t.eq[b.key] ? t.eq[b.key] : 0; });
        return out;
    }
    function eqFlat(eq) { return EQ_BANDS.every(function (b) { return !eq[b.key]; }); }
    function eqDb(v) { return (v > 0 ? '+' : '') + v; }

    // Coefficienti normalizzati [b0, b1, b2, a1, a2] di una banda (0 = bassi, 1 = medi, 2 = alti).
    function eqCoefs(band, db) {
        if (Math.abs(db) < 0.05) return [1, 0, 0, 0, 0];
        var A = Math.pow(10, db / 40), w0 = 2 * Math.PI * EQ_BANDS[band].hz / EQ_FS, cs = Math.cos(w0), sn = Math.sin(w0);
        var b0, b1, b2, a0, a1, a2;
        if (band === 1) {
            var al = sn / (2 * 0.7);
            b0 = 1 + al * A; b1 = -2 * cs; b2 = 1 - al * A; a0 = 1 + al / A; a1 = -2 * cs; a2 = 1 - al / A;
        } else {
            var beta = 2 * Math.sqrt(A) * (sn / 2 * Math.SQRT2), s = band === 0 ? 1 : -1;
            b0 = A * ((A + 1) - s * (A - 1) * cs + beta);
            b1 = s * 2 * A * ((A - 1) - s * (A + 1) * cs);
            b2 = A * ((A + 1) - s * (A - 1) * cs - beta);
            a0 = (A + 1) + s * (A - 1) * cs + beta;
            a1 = -s * 2 * ((A - 1) + s * (A + 1) * cs);
            a2 = (A + 1) + s * (A - 1) * cs - beta;
        }
        return [b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0];
    }
    // Guadagno in dB delle tre bande insieme alla frequenza `hz`.
    function eqGainAt(coefs, hz) {
        var w = 2 * Math.PI * hz / EQ_FS, c1 = Math.cos(w), s1 = Math.sin(w), c2 = Math.cos(2 * w), s2 = Math.sin(2 * w), db = 0;
        coefs.forEach(function (c) {
            var nr = c[0] + c[1] * c1 + c[2] * c2, ni = -(c[1] * s1 + c[2] * s2);
            var dr = 1 + c[3] * c1 + c[4] * c2, di = -(c[3] * s1 + c[4] * s2);
            db += 10 * Math.log10((nr * nr + ni * ni) / (dr * dr + di * di));
        });
        return db;
    }
    function eqResponse(eq, freqs) {
        var coefs = EQ_BANDS.map(function (b, i) { return eqCoefs(i, eq[b.key] || 0); });
        return freqs.map(function (hz) { return eqGainAt(coefs, hz); });
    }
    // Asse orizzontale logaritmico da 20 Hz a 20 kHz, verticale da +15 a -15 dB, in un riquadro w x h.
    function eqX(hz, w) { return Math.log(hz / 20) / Math.log(1000) * w; }
    function eqY(db, h) { return h / 2 - Math.max(-15, Math.min(15, db)) / 15 * (h / 2 - 4); }
    function eqPath(eq, w, h, n) {
        var freqs = [];
        for (var i = 0; i <= n; i++) freqs.push(20 * Math.pow(1000, i / n));
        return eqResponse(eq, freqs).map(function (db, i) {
            return (i ? 'L' : 'M') + eqX(freqs[i], w).toFixed(1) + ' ' + eqY(db, h).toFixed(1);
        }).join(' ');
    }

    api.EQ_BANDS = EQ_BANDS;
    api.eqOf = eqOf;
    api.eqFlat = eqFlat;
    api.eqDb = eqDb;
    api.eqResponse = eqResponse;
    api.eqPath = eqPath;
    api.inputOptions = inputOptions;
    api.peakBetween = peakBetween;
    api.findClip = findClip;

    /* ══════════════════ Parte DOM ══════════════════ */

    var doc = root.document;
    var cache = {};                       // file -> Uint8Array | 'loading' | 'missing'

    function el(tag, attrs, text) {
        var node = doc.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) { if (attrs[k] !== null && attrs[k] !== undefined) node.setAttribute(k, attrs[k]); });
        if (text !== undefined) node.textContent = text;
        return node;
    }

    // Intestazione di una traccia audio: stesse classi di quella MIDI; al posto del suono "Carica file".
    api.headHtml = function (t, n) {
        return '<span class="st-head-color"></span>' +
            '<div class="st-head-main">' +
            '<button type="button" class="st-head-name" data-st-select-track="' + t + '"><span class="st-head-num"><i class="fas fa-wave-square" aria-hidden="true"></i></span><span class="st-led" aria-hidden="true"></span><span class="st-head-label"></span></button>' +
            '<div class="st-au-line">' +
            '<button type="button" class="st-head-sound st-au-load" data-st-load="' + t + '" title="' + tx('audio.carica_file') + '" aria-label="' + tx('audio.carica_file') + '"><i class="fas fa-file-import" aria-hidden="true"></i></button>' +
            '<input type="range" class="st-head-vol pp-range" min="0" max="127" value="100" data-st-vol="' + t + '" aria-label="' + tx('audio.volume_traccia_n', { n: n }) + '">' +
            '</div>' +
            '<span class="st-au-level" aria-hidden="true"><span></span></span>' +
            '</div>' +
            '<div class="st-head-btns">' +
            '<button type="button" class="st-mini st-arm" data-st-flag="arm" data-t="' + t + '" aria-pressed="false" aria-label="' + tx('audio.arma_traccia_n', { n: n }) + '">R</button>' +
            '<button type="button" class="st-mini st-mute" data-st-flag="mute" data-t="' + t + '" aria-pressed="false" aria-label="' + tx('audio.muto_traccia_n', { n: n }) + '">M</button>' +
            '<button type="button" class="st-mini st-solo" data-st-flag="solo" data-t="' + t + '" aria-pressed="false" aria-label="' + tx('audio.solo_traccia_n', { n: n }) + '">S</button>' +
            '</div>';
    };

    function loadPeaks(file, done) {
        cache[file] = 'loading';
        root.fetch('/api/audio_peaks/' + file).then(function (r) { return r.ok ? r.arrayBuffer() : null; }).then(function (buf) {
            cache[file] = buf ? new Uint8Array(buf) : 'missing';
            if (buf) done();
        }, function () { cache[file] = 'missing'; });
    }

    // Secondi nel file a una frazione `f` (0..1) della larghezza della clip. La clip e' larga in BATTITI: con un cambio di
    // tempo dentro la clip (traccia Tempo, audio non adattato) i secondi non sono lineari sulla larghezza.
    function fileTimeAt(clip, tm, f) {
        if (!tm || tm.isConstant) return clip.offset_s + f * clip.dur_s;
        var b0 = tm.s2b(clip.start_s), b1 = tm.s2b(clip.start_s + clip.dur_s);
        return clip.offset_s + tm.b2s(b0 + f * (b1 - b0)) - clip.start_s;
    }
    api.fileTimeAt = fileTimeAt;

    function draw(canvas, peaks, clip, color, tm) {
        var g = canvas.getContext('2d');
        var w = canvas.width, h = canvas.height, mid = h / 2;
        g.clearRect(0, 0, w, h);
        g.fillStyle = color;
        var t0 = fileTimeAt(clip, tm, 0);
        for (var x = 0; x < w; x++) {
            var t1 = fileTimeAt(clip, tm, (x + 1) / w);
            var v = peakBetween(peaks, t0, t1) / 255;
            t0 = t1;
            var len = Math.max(1, v * (h - 2));
            g.fillRect(x, mid - len / 2, 1, len);
        }
    }

    // Forma d'onda dentro il <div> di una clip larga `width` px. `again()` ridisegna quando arrivano i picchi.
    api.paintClip = function (div, daw, id, width, height, color, again) {
        var clip = findClip(daw, id);
        if (!clip) return;
        if (clip.missing) { div.classList.add('is-missing'); return; }
        var peaks = cache[clip.file];
        if (peaks === undefined || peaks === 'missing' && !div.getAttribute('data-retried')) {
            div.setAttribute('data-retried', '1');
            loadPeaks(clip.file, again);
            return;
        }
        if (typeof peaks !== 'object') return;
        var canvas = el('canvas', { class: 'st-au-wave', 'aria-hidden': 'true' });
        canvas.width = Math.max(1, Math.min(MAX_CANVAS, Math.round(width)));
        canvas.height = Math.max(8, Math.round(height - 4));
        draw(canvas, peaks, clip, color, root.MatSynth && root.MatSynth.tempoMap ? root.MatSynth.tempoMap.of(daw) : null);
        div.insertBefore(canvas, div.firstChild);
    };

    api.forgetPeaks = function (file) { delete cache[file]; };

    api.setMeter = function (meter, level) {
        if (!meter) return;
        meter.firstElementChild.style.width = Math.round(Math.min(1, level) * 100) + '%';
        meter.classList.toggle('is-clipping', level >= 0.98);
    };

    // La scelta dell'ingresso (stessa di Impostazioni > Audio) in un <select>; `body` = risposta di /api/audio_input.
    api.fillInputSelect = function (select, body) {
        select.textContent = '';
        inputOptions(body.captures, body.channels).forEach(function (o) { select.appendChild(el('option', { value: o.value }, o.label)); });
        select.value = (body.channels || []).join(',');
    };
    api.saveInput = function (value) {
        return root.MatSynth.api.request('POST', '/api/audio_input', { channels: value ? value.split(',').map(Number) : [] });
    };

    api.setLevel = function (row, level) {
        var bar = row ? row.querySelector('.st-au-level > span') : null;
        if (!bar) return;
        bar.style.width = Math.round(Math.min(1, level) * 100) + '%';
        bar.parentNode.classList.toggle('is-clipping', level >= 0.98);
    };

    // Scelta del file per la traccia `trackId`, alla posizione `beat`: dal dispositivo (invio) o fra quelli gia' sul Pi
    // (/api/audio_files, la cartella "File audio"). `report(testo, tipo)`.
    api.pickFile = function (trackId, beat, report) {
        var overlay = el('div', { class: 'st-au-chooser' });
        var box = el('div', { class: 'st-au-chooser-box', role: 'dialog', 'aria-modal': 'true', 'aria-label': tx('audio.carica_file') });
        box.appendChild(el('h3', {}, tx('audio.carica_file')));
        function close() {
            doc.removeEventListener('keydown', onKey, true);
            if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
        }
        function onKey(e) { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); } }
        var local = el('button', { type: 'button', class: 'st-au-kind', 'data-source': 'device' });
        local.appendChild(el('i', { class: 'fas fa-upload', 'aria-hidden': 'true' }));
        local.appendChild(el('strong', {}, tx('audio.dal_dispositivo')));
        local.appendChild(el('small', {}, tx('audio.dal_dispositivo_desc')));
        local.addEventListener('click', function () { close(); pickFromDevice(trackId, beat, report); });
        box.appendChild(local);
        var list = el('div', { class: 'st-au-pi-files', 'data-source': 'pi' });
        list.appendChild(el('p', { class: 'st-au-note' }, tx('audio.file_sul_pi_caricamento')));
        box.appendChild(list);
        overlay.appendChild(box);
        overlay.addEventListener('click', function (e) { if (e.target === overlay) close(); });
        doc.addEventListener('keydown', onKey, true);
        doc.body.appendChild(overlay);
        local.focus();
        root.MatSynth.api.request('GET', '/api/audio_files').then(function (r) {
            var files = r.ok && r.body && Array.isArray(r.body.files) ? r.body.files : [];
            list.textContent = '';
            list.appendChild(el('h4', {}, tx('audio.file_sul_pi')));
            if (!files.length) { list.appendChild(el('p', { class: 'st-au-note' }, tx('audio.nessun_file_sul_pi'))); return; }
            files.forEach(function (f) {
                var b = el('button', { type: 'button', class: 'st-au-pi-file', 'data-file': f.filename, title: f.filename });
                b.appendChild(el('span', {}, f.name || f.filename));
                b.appendChild(el('small', {}, [f.folder, f.modified].filter(Boolean).join(' · ')));     // anche nelle cartelle di File › Audio
                b.addEventListener('click', function () {
                    close();
                    report(tx('audio.invio_di', { name: f.filename }), 'ok');
                    root.MatSynth.api.request('POST', '/api/audio_tracks/' + trackId + '/file/from_pi',
                        { filename: f.filename, beat: beat }).then(function (res) {
                        if (!res.ok) report(tx('audio.caricamento_non_riuscito', { reason: res.message }), 'error');
                    });
                });
                list.appendChild(b);
            });
        });
    };

    function pickFromDevice(trackId, beat, report) {
        var input = el('input', { type: 'file', accept: '.wav,.mp3,audio/wav,audio/mpeg' });
        input.addEventListener('change', function () {
            var file = input.files && input.files[0];
            if (!file) return;
            report(tx('audio.invio_di', { name: file.name }), 'ok');
            root.MatSynth.api.request('PUT', '/api/audio_tracks/' + trackId + '/file?name=' + encodeURIComponent(file.name) +
                '&beat=' + encodeURIComponent(beat), file, { raw: true, timeout: 600000 }).then(function (r) {
                if (!r.ok) report(tx('audio.caricamento_non_riuscito', { reason: r.message }), 'error');
            });
        });
        input.click();
    }

    api.importMessage = function (s) {
        if (!s) return null;
        if (s.state === 'converting') return { text: tx('audio.conversione_di', { name: s.name }), kind: 'ok' };
        if (s.state === 'done') return { text: tx('audio.file_caricato'), kind: 'ok' };
        if (s.state === 'error') return { text: tx('audio.caricamento_non_riuscito', { reason: (s.error && s.error.message) || '' }), kind: 'error' };
        return null;
    };

    // "+ Aggiungi traccia": MIDI o audio. `pick(kind)` con 'midi' | 'audio'; tocco fuori o Esc = niente.
    api.chooseKind = function (pick, allow) {
        var overlay = el('div', { class: 'st-au-chooser' });
        var box = el('div', { class: 'st-au-chooser-box', role: 'dialog', 'aria-modal': 'true', 'aria-label': tx('audio.che_traccia_aggiungere') });
        box.appendChild(el('h3', {}, tx('audio.che_traccia_aggiungere')));
        function close() {
            doc.removeEventListener('keydown', onKey, true);
            if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
        }
        function onKey(e) { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); } }
        [['midi', 'fa-music', tx('audio.traccia_midi'), tx('audio.strumenti_e_note')],
         ['audio', 'fa-wave-square', tx('audio.traccia_audio'), tx('audio.file_e_registrazioni')],
         ['drums', 'fa-drum', tx('drummer.titolo'), tx('drummer.descrizione')],
         ['tempo', 'fa-tachometer-alt', tx('audio.traccia_tempo'), tx('audio.cambi_di_tempo')]].forEach(function (k) {
            if ((k[0] === 'drums' || k[0] === 'tempo') && (!allow || allow[k[0]] === undefined)) return;     // solo dove si puo' (Studio)
            var b = el('button', { type: 'button', class: 'st-au-kind', 'data-kind': k[0] });
            b.appendChild(el('i', { class: 'fas ' + k[1], 'aria-hidden': 'true' }));
            b.appendChild(el('strong', {}, k[2]));
            b.disabled = !!(allow && allow[k[0]] === false);
            var why = b.disabled && allow.reasons && allow.reasons[k[0]];          // perche' non si puo' (es. il metro)
            b.appendChild(el('small', {}, why || k[3]));
            if (why) b.title = why;
            b.addEventListener('click', function () { close(); pick(k[0]); });
            box.appendChild(b);
        });
        overlay.appendChild(box);
        overlay.addEventListener('click', function (e) { if (e.target === overlay) close(); });
        doc.addEventListener('keydown', onKey, true);
        doc.body.appendChild(overlay);
        var first = box.querySelector('button:not([disabled])');
        if (first) first.focus();
    };

    // Cambio di tempo con clip audio: `pick('stretch' | 'anchor' | 'keep')` adatta l'audio, lo aggancia alla battuta o lo
    // lascia nei secondi; `cancel()` con Annulla, tocco fuori o Esc (il tempo resta quello di prima). `title`: il titolo
    // (predefinito "Tempo da X a Y BPM: e l'audio?").
    api.chooseTempo = function (from, to, pick, cancel, title) {
        var overlay = el('div', { class: 'st-au-chooser' });
        title = title || tx('audio.tempo_titolo', { from: from, to: to });
        var box = el('div', { class: 'st-au-chooser-box', role: 'dialog', 'aria-modal': 'true', 'aria-label': title });
        box.appendChild(el('h3', {}, title));
        var done = false;
        function close(choice) {
            if (done) return;
            done = true;
            doc.removeEventListener('keydown', onKey, true);
            if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
            if (choice) pick(choice);
            else if (cancel) cancel();
        }
        function onKey(e) { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(null); } }
        [['stretch', 'fa-wave-square', tx('audio.tempo_adatta'), tx('audio.tempo_adatta_desc')],
         ['anchor', 'fa-thumbtack', tx('audio.tempo_aggancia'), tx('audio.tempo_aggancia_desc')],
         ['keep', 'fa-lock', tx('audio.tempo_lascia'), tx('audio.tempo_lascia_desc')]].forEach(function (k) {
            var b = el('button', { type: 'button', class: 'st-au-kind', 'data-tempo': k[0] });
            b.appendChild(el('i', { class: 'fas ' + k[1], 'aria-hidden': 'true' }));
            b.appendChild(el('strong', {}, k[2]));
            b.appendChild(el('small', {}, k[3]));
            b.addEventListener('click', function () { close(k[0]); });
            box.appendChild(b);
        });
        box.appendChild(el('p', { class: 'st-au-note' }, tx('audio.tempo_nota')));
        var no = el('button', { type: 'button', class: 'ms-btn ms-btn-secondary', 'data-tempo': 'cancel' }, tx('audio.tempo_annulla'));
        no.addEventListener('click', function () { close(null); });
        box.appendChild(no);
        overlay.appendChild(box);
        overlay.addEventListener('click', function (e) { if (e.target === overlay) close(null); });
        doc.addEventListener('keydown', onKey, true);
        doc.body.appendChild(overlay);
        box.querySelector('button').focus();
    };

    /* ── Volume come gli slider del batterista: nome | barra con riempimento | valore ── */
    api.paintRange = function (input) {
        var min = Number(input.min) || 0, max = Number(input.max) || 100;
        input.style.setProperty('--p', ((Number(input.value) - min) / (max - min) * 100).toFixed(1) + '%');
    };

    /* ── Riquadro EQ di una traccia audio (Suona e Studio) ──
     * opts: {send(slot, body, final) -> Promise, title, help, compact (strip master: curva bassa, manopole piccole),
     * onBlocked()}. update(track, disabled) lo allinea allo stato ({id, eq}); mentre una manopola si muove (o un invio e'
     * in volo) vince il dito. Una richiesta per banda alla volta, l'ultimo valore vince; il finale arriva sempre. */
    var SVGNS = null;                         // dal parser HTML, come in routing_map.js (niente URL scritto a mano)
    function svgNs() {
        if (!SVGNS) { var probe = doc.createElement('div'); probe.innerHTML = '<svg></svg>'; SVGNS = probe.firstChild.namespaceURI; }
        return SVGNS;
    }
    var EQ_COLORS = { low: '#ff9f43', mid: '#4cd99a', high: '#29b6f6' };
    var EQ_W = 300, EQ_H = 96;
    api.eqCard = function (opts) {
        var compact = !!opts.compact, title = opts.title || tx('audio.eq');
        var pp = root.MatSynth.partPanel;
        var slot = null, values = { low: 0, mid: 0, high: 0 }, busy = {}, drag = {}, knobs = {};
        function svg(tag, attrs) {
            var n = doc.createElementNS(svgNs(), tag);
            Object.keys(attrs).forEach(function (k) { n.setAttribute(k, attrs[k]); });
            return n;
        }
        var card = el('div', { class: 'au-eq' + (compact ? ' au-eq-compact' : ''), role: 'group', 'aria-label': title });
        var head = el('div', { class: 'au-eq-head', title: opts.help || tx('audio.eq_aiuto') });
        var icon = el('span', { class: 'au-eq-icon', 'aria-hidden': 'true' });
        icon.appendChild(el('i', { class: 'fas fa-sliders-h' }));
        head.appendChild(icon);
        head.appendChild(el('span', { class: 'au-eq-title' }, title));
        var badge = el('span', { class: 'au-eq-badge' }, '');
        head.appendChild(badge);
        var flat = el('button', { type: 'button', class: 'au-eq-flat', title: tx('audio.eq_piatto'), 'aria-label': tx('audio.eq_piatto') }, compact ? '' : tx('audio.eq_piatto'));
        if (compact) flat.appendChild(el('i', { class: 'fas fa-undo', 'aria-hidden': 'true' }));
        head.appendChild(flat);
        card.appendChild(head);

        var graph = svg('svg', { class: 'au-eq-graph', viewBox: '0 0 ' + EQ_W + ' ' + EQ_H, preserveAspectRatio: 'none', 'aria-hidden': 'true' });
        var defs = svg('defs', {}), grad = svg('linearGradient', { id: 'au-eq-grad-' + Math.random().toString(36).slice(2), x1: '0', x2: '1', y1: '0', y2: '0' });
        [['0', EQ_COLORS.low], ['0.5', EQ_COLORS.mid], ['1', EQ_COLORS.high]].forEach(function (s) { grad.appendChild(svg('stop', { offset: s[0], 'stop-color': s[1] })); });
        defs.appendChild(grad);
        graph.appendChild(defs);
        [-12, -6, 6, 12].forEach(function (db) { graph.appendChild(svg('line', { class: 'au-eq-grid', x1: 0, x2: EQ_W, y1: eqY(db, EQ_H), y2: eqY(db, EQ_H) })); });
        [100, 1000, 10000].forEach(function (hz) { graph.appendChild(svg('line', { class: 'au-eq-grid', x1: eqX(hz, EQ_W), x2: eqX(hz, EQ_W), y1: 0, y2: EQ_H })); });
        graph.appendChild(svg('line', { class: 'au-eq-zero', x1: 0, x2: EQ_W, y1: EQ_H / 2, y2: EQ_H / 2 }));
        var area = svg('path', { class: 'au-eq-area', fill: 'url(#' + grad.id + ')' });
        var line = svg('path', { class: 'au-eq-line', stroke: 'url(#' + grad.id + ')' });
        graph.appendChild(area);
        graph.appendChild(line);
        var dots = {};
        EQ_BANDS.forEach(function (b) {
            dots[b.key] = svg('circle', { class: 'au-eq-dot', r: '4.5', cx: eqX(b.hz, EQ_W).toFixed(1), cy: EQ_H / 2, fill: EQ_COLORS[b.key] });
            graph.appendChild(dots[b.key]);
        });
        var graphBox = el('div', { class: 'au-eq-graphbox' });
        graphBox.appendChild(graph);
        ['100', '1k', '10k'].forEach(function (t, i) {
            var lab = el('span', { class: 'au-eq-hz' }, t);
            lab.style.left = (eqX([100, 1000, 10000][i], EQ_W) / EQ_W * 100).toFixed(1) + '%';
            graphBox.appendChild(lab);
        });
        card.appendChild(graphBox);

        var row = el('div', { class: 'au-eq-knobs' });
        var labels = { low: tx('live.eq_bassi'), mid: tx('live.eq_medi'), high: tx('live.eq_alti') };
        var hzText = { low: '100 Hz', mid: '1 kHz', high: '8 kHz' };
        EQ_BANDS.forEach(function (b) {
            var k = pp.createKnob({ label: labels[b.key], ariaLabel: title + ' ' + labels[b.key], min: -EQ_MAX, max: EQ_MAX, def: 0,
                bipolar: true, color: EQ_COLORS[b.key], format: eqDb,
                onChange: function (v, final) { values[b.key] = v; paint(); push(b.key, v, !!final); },
                onDrag: function (on) { drag[b.key] = on; },
                onBlocked: opts.onBlocked });
            var wrap = el('div', { class: 'au-eq-band au-eq-' + b.key });
            wrap.appendChild(k.el);
            if (!compact) wrap.appendChild(el('span', { class: 'au-eq-bandhz' }, hzText[b.key]));
            row.appendChild(wrap);
            knobs[b.key] = k;
        });
        card.appendChild(row);

        function paint() {
            var d = eqPath(values, EQ_W, EQ_H, 90);
            line.setAttribute('d', d);
            area.setAttribute('d', d + ' L' + EQ_W + ' ' + EQ_H / 2 + ' L0 ' + EQ_H / 2 + ' Z');
            var at = eqResponse(values, EQ_BANDS.map(function (b) { return b.hz; }));
            EQ_BANDS.forEach(function (b, i) { dots[b.key].setAttribute('cy', eqY(at[i], EQ_H).toFixed(1)); });
            var on = !eqFlat(values);
            card.classList.toggle('is-on', on);
            badge.textContent = on ? tx('audio.eq_attivo') : tx('audio.eq_spento');
            flat.disabled = !on || card.classList.contains('is-disabled');
        }
        function push(band, v, final) {
            if (slot === null) return;
            var key = slot + band;
            if (busy[key]) { busy[key].next = v; busy[key].final = busy[key].final || final; return; }
            var q = busy[key] = { next: null, final: false, slot: slot }, body = { eq: {} };
            body.eq[band] = v;
            opts.send(q.slot, body, final).then(function () {
                delete busy[key];
                if (q.next !== null && slot === q.slot) push(band, q.next, q.final);
            });
        }
        flat.addEventListener('click', function () {
            if (slot === null) return;
            EQ_BANDS.forEach(function (b) { values[b.key] = 0; knobs[b.key].set(0); });
            paint();
            opts.send(slot, { eq: { low: 0, mid: 0, high: 0 } }, true);
        });
        paint();
        return {
            el: card,
            update: function (track, disabled) {
                var changed = !track || track.id !== slot;
                slot = track ? track.id : null;
                var eq = eqOf(track);
                EQ_BANDS.forEach(function (b) {
                    if (!changed && (drag[b.key] || busy[slot + b.key])) return;
                    values[b.key] = eq[b.key];
                    knobs[b.key].set(eq[b.key]);
                    knobs[b.key].setEnabled(!disabled);
                });
                card.classList.toggle('is-disabled', !!disabled);
                paint();
            }
        };
    };

    return api;
});
