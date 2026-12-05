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

    function draw(canvas, peaks, clip, color) {
        var g = canvas.getContext('2d');
        var w = canvas.width, h = canvas.height, mid = h / 2;
        g.clearRect(0, 0, w, h);
        g.fillStyle = color;
        for (var x = 0; x < w; x++) {
            var v = peakBetween(peaks, clip.offset_s + x / w * clip.dur_s, clip.offset_s + (x + 1) / w * clip.dur_s) / 255;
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
        draw(canvas, peaks, clip, color);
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

    // Scelta del file e invio alla traccia `trackId`, alla posizione `beat`. `report(testo, tipo)`.
    api.pickFile = function (trackId, beat, report) {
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
    };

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
         ['drums', 'fa-drum', tx('drummer.titolo'), tx('drummer.descrizione')]].forEach(function (k) {
            if (k[0] === 'drums' && (!allow || allow.drums === undefined)) return;     // solo dove si puo' (Studio)
            var b = el('button', { type: 'button', class: 'st-au-kind', 'data-kind': k[0] });
            b.appendChild(el('i', { class: 'fas ' + k[1], 'aria-hidden': 'true' }));
            b.appendChild(el('strong', {}, k[2]));
            b.appendChild(el('small', {}, k[3]));
            b.disabled = !!(allow && allow[k[0]] === false);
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

    // Cambio di BPM con clip audio: `pick('stretch' | 'keep')` adatta l'audio o lo lascia com'e'; `cancel()` con
    // Annulla, tocco fuori o Esc (il BPM resta quello di prima).
    api.chooseTempo = function (from, to, pick, cancel) {
        var overlay = el('div', { class: 'st-au-chooser' });
        var title = tx('audio.tempo_titolo', { from: from, to: to });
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
         ['keep', 'fa-lock', tx('audio.tempo_lascia'), tx('audio.tempo_lascia_desc')]].forEach(function (k) {
            var b = el('button', { type: 'button', class: 'st-au-kind', 'data-tempo': k[0] });
            b.appendChild(el('i', { class: 'fas ' + k[1], 'aria-hidden': 'true' }));
            b.appendChild(el('strong', {}, k[2]));
            b.appendChild(el('small', {}, k[3]));
            b.addEventListener('click', function () { close(k[0]); });
            box.appendChild(b);
        });
        var no = el('button', { type: 'button', class: 'ms-btn ms-btn-secondary', 'data-tempo': 'cancel' }, tx('audio.tempo_annulla'));
        no.addEventListener('click', function () { close(null); });
        box.appendChild(no);
        overlay.appendChild(box);
        overlay.addEventListener('click', function (e) { if (e.target === overlay) close(null); });
        doc.addEventListener('keydown', onKey, true);
        doc.body.appendChild(overlay);
        box.querySelector('button').focus();
    };

    return api;
});
