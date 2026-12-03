/* MatSynth - audio_panel.js
 * Pannello "Tracce audio": aggiungi/togli tracce, carica un file WAV o MP3, muto, volume, posizione.
 *
 * Regole:
 *  - Lo stato delle tracce arriva con quello del DAW (`daw.audio`); il pannello non ne tiene una copia.
 *  - Nessun timer periodico: lo stato del caricamento arriva con l'evento `audio_import`.
 *  - Le schede si ricostruiscono solo se cambia l'elenco delle tracce; altrimenti si aggiornano i valori, senza
 *    toccare il campo che si sta usando. Gli avvisi hanno una riga fissa: non spostano i comandi.
 *  - Con tracce audio presenti, cambiare il BPM chiede conferma (l'audio non segue il tempo).
 *  - La parte pura non tocca DOM/rete ed e' provata con `node --test tests/js`. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.audioPanel = mod;
        mod.init();
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;
    var api = {};

    /* ══════════════════ Parte pura ══════════════════ */

    // Battito assoluto (da 0) <-> battuta e battito come si leggono (da 1).
    function toBarBeat(startBeat, beatsPerBar) {
        var bpb = beatsPerBar || 4, b = Math.max(0, +startBeat || 0);
        var bar = Math.floor(b / bpb + 1e-9);
        return { bar: bar + 1, beat: Math.round((b - bar * bpb + 1) * 1000) / 1000 };
    }
    function fromBarBeat(bar, beat, beatsPerBar) {
        var bpb = beatsPerBar || 4;
        var v = (Math.max(1, Math.floor(+bar || 1)) - 1) * bpb + Math.max(1, +beat || 1) - 1;
        return Math.round(v * 1000) / 1000;
    }
    function duration(seconds) {
        var s = Math.max(0, Math.round(+seconds || 0));
        return Math.floor(s / 60) + ':' + ('0' + (s % 60)).slice(-2);
    }
    function tracksOf(daw) { return daw && daw.audio && Array.isArray(daw.audio.tracks) ? daw.audio.tracks : []; }
    function hasAudio(daw) { return tracksOf(daw).some(function (t) { return !!t.file; }); }
    function describe(track) {
        if (!track.file) return tx('audio.nessun_file');
        var kind = track.channels === 1 ? tx('audio.mono') : tx('audio.stereo');
        var text = (track.source || track.file) + ' · ' + duration(track.seconds) + ' · ' + kind;
        return track.missing ? text + ' · ' + tx('audio.file_mancante') : text;
    }
    function uploadText(upload) {
        if (!upload) return '';
        if (upload.state === 'converting') return tx('audio.conversione_di', { name: upload.name });
        if (upload.state === 'error') return tx('audio.caricamento_non_riuscito', { reason: (upload.error && upload.error.message) || '' });
        if (upload.state === 'done') return tx('audio.file_caricato');
        return '';
    }

    api.toBarBeat = toBarBeat;
    api.fromBarBeat = fromBarBeat;
    api.duration = duration;
    api.hasAudio = hasAudio;
    api.describe = describe;
    api.uploadText = uploadText;

    /* ══════════════════ Parte DOM (solo in pagina) ══════════════════ */

    api.init = function init() {
        var MS = root.MatSynth, doc = root.document;
        var http = MS.api, state = MS.state;
        var panel = doc.getElementById('ms-panel-audio');
        var body = doc.getElementById('au-body');
        var status = doc.getElementById('au-status');
        if (!panel || !body || !status) return;

        var cards = {}, builtFor = null, upload = null, sending = null, notice = '';
        var list = h('div', { class: 'au-list' });
        var add = h('button', { type: 'button', class: 'st-btn au-add' }, tx('audio.aggiungi_traccia'));
        body.appendChild(list);
        body.appendChild(add);

        function h(tag, attrs, text) {
            var el = doc.createElement(tag);
            Object.keys(attrs || {}).forEach(function (k) { if (attrs[k] !== null && attrs[k] !== undefined) el.setAttribute(k, attrs[k]); });
            if (text !== undefined) el.textContent = text;
            return el;
        }
        function daw() { return state.get('daw') || {}; }
        function busy() { var d = daw(); return !!(d.is_playing || d.is_recording || d.is_counting_in); }
        function say(text) { notice = text || ''; drawStatus(); }
        function drawStatus() {
            var d = daw();
            var text = sending !== null ? tx('audio.invio_di', { name: sending }) : notice || uploadText(upload) ||
                (d.audio && d.audio.error ? tx('audio.motore', { reason: d.audio.error }) : '') ||
                (busy() ? tx('audio.ferma_per_modificare') : '');
            if (status.textContent !== text) status.textContent = text;
        }
        function send(method, url, payload, opts) {
            return http.request(method, url, payload, opts).then(function (r) {
                say(r.ok ? '' : r.message);
                if (!r.ok) update();                       // il valore rifiutato torna quello vero
                return r;
            });
        }
        function patch(id, changes) { return send('PATCH', '/api/audio_tracks/' + id, changes); }

        function field(label, input) {
            var l = h('label', { class: 'au-field' });
            l.appendChild(h('span', {}, label));
            l.appendChild(input);
            return l;
        }
        function number(min, step) { return h('input', { type: 'number', class: 'ms-select au-num', min: min, step: step, inputmode: 'decimal' }); }

        function makeCard(id) {
            var c = { id: id };
            c.el = h('section', { class: 'au-card' });
            var head = h('div', { class: 'au-row' });
            c.name = h('input', { type: 'text', class: 'ms-select au-name', maxlength: '32', 'aria-label': tx('audio.nome_traccia') });
            c.mute = h('button', { type: 'button', class: 'st-btn au-mute', 'aria-pressed': 'false' }, tx('audio.muto'));
            c.remove = h('button', { type: 'button', class: 'st-btn au-remove' }, tx('audio.elimina_traccia'));
            head.appendChild(c.name); head.appendChild(c.mute); head.appendChild(c.remove);

            var fileRow = h('div', { class: 'au-row' });
            c.info = h('span', { class: 'au-info' });
            c.input = h('input', { type: 'file', accept: '.wav,.mp3,audio/wav,audio/mpeg', hidden: '' });
            c.load = h('button', { type: 'button', class: 'st-btn au-load' }, tx('audio.carica_file'));
            c.clear = h('button', { type: 'button', class: 'st-btn au-clear' }, tx('audio.togli_file'));
            fileRow.appendChild(c.info); fileRow.appendChild(c.input); fileRow.appendChild(c.load); fileRow.appendChild(c.clear);

            var mixRow = h('div', { class: 'au-row' });
            c.volume = h('input', { type: 'range', class: 'au-volume', min: '0', max: '127', step: '1' });
            c.volumeText = h('output', { class: 'au-volume-text' });
            mixRow.appendChild(field(tx('audio.volume'), c.volume)); mixRow.appendChild(c.volumeText);

            var posRow = h('div', { class: 'au-row' });
            c.bar = number('1', '1'); c.beat = number('1', 'any'); c.offset = number('-60000', '1');
            posRow.appendChild(field(tx('audio.battuta'), c.bar));
            posRow.appendChild(field(tx('audio.battito'), c.beat));
            posRow.appendChild(field(tx('audio.spostamento_ms'), c.offset));

            [head, fileRow, mixRow, posRow].forEach(function (row) { c.el.appendChild(row); });

            c.name.addEventListener('change', function () { if (c.name.value.trim()) patch(id, { name: c.name.value.trim() }); else update(); });
            c.mute.addEventListener('click', function () { patch(id, { mute: c.mute.getAttribute('aria-pressed') !== 'true' }); });
            c.remove.addEventListener('click', function () {
                if (root.confirm(tx('audio.eliminare_la_traccia', { name: c.name.value }))) send('DELETE', '/api/audio_tracks/' + id, {});
            });
            c.load.addEventListener('click', function () { c.input.value = ''; c.input.click(); });
            c.input.addEventListener('change', function () { var f = c.input.files && c.input.files[0]; if (f) uploadFile(id, f); });
            c.clear.addEventListener('click', function () { send('DELETE', '/api/audio_tracks/' + id + '/file', {}); });
            c.volume.addEventListener('input', function () {
                c.volumeText.textContent = c.volume.value;
                if (c.pending) return;                     // al massimo una richiesta in volo mentre si trascina
                c.pending = c.volume.value;
                patch(id, { volume: +c.pending }).then(function () {
                    var last = c.pending;
                    c.pending = null;
                    if (c.volume.value !== last) patch(id, { volume: +c.volume.value });
                });
            });
            function position() { patch(id, { start_beat: fromBarBeat(c.bar.value, c.beat.value, daw().beats_per_measure) }); }
            c.bar.addEventListener('change', position);
            c.beat.addEventListener('change', position);
            c.offset.addEventListener('change', function () { patch(id, { offset_ms: Math.round(+c.offset.value || 0) }); });
            return c;
        }

        function uploadFile(id, file) {
            sending = file.name;
            notice = '';
            upload = null;
            update();
            http.request('PUT', '/api/audio_tracks/' + id + '/file?name=' + encodeURIComponent(file.name), file,
                { raw: true, timeout: 600000 }).then(function (r) {
                sending = null;
                if (!r.ok) notice = tx('audio.caricamento_non_riuscito', { reason: r.message });
                else if (!upload) upload = r.body.upload;
                update();
            });
        }

        function setValue(input, value) { if (doc.activeElement !== input && input.value !== String(value)) input.value = value; }

        function update() {
            if (panel.hidden) return;
            var d = daw(), tracks = tracksOf(d), stopped = !busy();
            var key = tracks.map(function (t) { return t.id; }).join(',');
            if (key !== builtFor) {
                builtFor = key;
                list.textContent = '';
                cards = {};
                tracks.forEach(function (t) { cards[t.id] = makeCard(t.id); list.appendChild(cards[t.id].el); });
                if (!tracks.length) list.appendChild(h('p', { class: 'ms-note' }, tx('audio.nessuna_traccia')));
            }
            var uploading = sending !== null || !!(upload && upload.state === 'converting');
            tracks.forEach(function (t) {
                var c = cards[t.id], at = toBarBeat(t.start_beat, d.beats_per_measure);
                setValue(c.name, t.name);
                c.mute.setAttribute('aria-pressed', t.mute ? 'true' : 'false');
                if (c.info.textContent !== describe(t)) c.info.textContent = describe(t);
                setValue(c.volume, t.volume);
                c.volumeText.textContent = c.volume.value;
                setValue(c.bar, at.bar);
                setValue(c.beat, at.beat);
                setValue(c.offset, t.offset_ms);
                c.load.disabled = !stopped || uploading;
                c.clear.disabled = !stopped || !t.file;
                c.remove.disabled = !stopped;
                c.bar.disabled = c.beat.disabled = c.offset.disabled = !stopped;
            });
            add.disabled = !stopped || tracks.length >= ((d.audio && d.audio.max) || 8);
            drawStatus();
        }

        add.addEventListener('click', function () { send('POST', '/api/audio_tracks', {}); });
        panel.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('[data-au-transport]') : null;
            if (b) send('POST', b.getAttribute('data-au-transport') === 'play' ? '/api/daw/play/start' : '/api/daw/stop_all', {});
        });

        // Cambiare il BPM con dell'audio sulla timeline: le tracce MIDI si spostano rispetto all'audio.
        doc.addEventListener('change', function (e) {
            if (!e.target || e.target.id !== 'st-bpm' || !hasAudio(daw())) return;
            if (!root.confirm(tx('audio.confermi_il_cambio_di_bpm'))) {
                e.stopImmediatePropagation();
                e.target.value = daw().bpm;
            }
        }, true);

        state.subscribe('daw', update);
        http.on('audio_import', function (s) { upload = s; notice = ''; update(); });

        var wasVisible = !panel.hidden;
        new root.MutationObserver(function () {
            var visible = !panel.hidden;
            if (visible === wasVisible) return;
            wasVisible = visible;
            if (!visible) return;
            notice = '';
            builtFor = null;
            update();
            http.request('GET', '/api/audio_tracks').then(function (r) {
                if (!r.ok || !r.body) return;
                upload = r.body.upload && r.body.upload.state === 'converting' ? r.body.upload : null;
                update();
            });
        }).observe(panel, { attributes: true, attributeFilter: ['hidden'] });
    };

    return api;
});
