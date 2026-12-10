/* MatSynth - export_dialog.js
 * Menu ☰ > Esporta… e Importa…, e la barra di avanzamento delle esportazioni audio (in basso, in ogni vista).
 *
 * Esporta: una finestra sola con nome e formato. MIDI (.mid: solo le note), audio WAV o MP3 (il brano suonato e
 * registrato in tempo reale sul Pi; per l'MP3 il WAV si converte da solo a fine registrazione) e progetto
 * (.matsynth.json da scaricare: tutto il brano, per un altro MatSynth). Le richieste sono di MS.songs
 * (library_midi.js, caricato prima).
 * Importa: un solo selettore di file; il tipo decide dove va (.mid/.json = brano, .sf2/.sf3 = SoundFont,
 * .wav/.mp3 = cartella Audio).
 * La parte pura (formati, scelta per estensione, testo dell'avanzamento) e' provata con `node --test tests/js`. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        mod.init(root.MatSynth);
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n).t;    // testi: cartella static/lang

    /* ══════════════════ Parte pura ══════════════════ */

    var FORMATS = ['wav', 'mp3', 'midi', 'project'];
    var CLICKS = ['none', 'mix', 'left', 'right'];
    // Testi per formato: [nome, descrizione, nota sotto la scelta].
    function formatText(f) {
        return {
            wav: [tx('export.f_wav'), tx('export.f_wav_desc'), tx('export.nota_wav')],
            mp3: [tx('export.f_mp3'), tx('export.f_mp3_desc'), tx('export.nota_mp3')],
            midi: [tx('export.f_midi'), tx('export.f_midi_desc'), tx('export.nota_midi')],
            project: [tx('export.f_project'), tx('export.f_project_desc'), tx('export.nota_project')]
        }[f];
    }
    function clickText(c) {
        return { none: tx('export.click_none'), mix: tx('export.click_mix'), left: tx('export.click_left'), right: tx('export.click_right') }[c];
    }

    // Dove va un file importato, dal nome: 'song' (.mid, .matsynth.json), 'soundfont', 'audio' o null.
    function importKind(name) {
        var n = String(name || '').toLowerCase();
        if (/\.(mid|midi|json)$/.test(n)) return 'song';
        if (/\.sf[23]$/.test(n)) return 'soundfont';
        if (/\.(wav|mp3)$/.test(n)) return 'audio';
        return null;
    }
    function needsClick(format) { return format === 'wav' || format === 'mp3'; }
    function timeText(seconds) {
        var s = Math.max(0, Math.round(Number(seconds) || 0));
        return Math.floor(s / 60) + ':' + (s % 60 < 10 ? '0' : '') + (s % 60);
    }
    function isBusy(job) { return !!job && (job.state === 'recording' || job.state === 'converting'); }
    // Testo della barra di avanzamento; '' se non c'e' niente in corso.
    function progressText(job) {
        if (!isBusy(job)) return '';
        if (job.state === 'converting') return tx('export.mp3_in_corso', { name: job.filename || '' });
        var pct = job.duration ? Math.min(100, Math.floor((Number(job.elapsed) || 0) * 100 / job.duration)) : 0;
        return tx('export.registrazione_in_corso', { name: job.filename || '', time: timeText(job.elapsed), total: timeText(job.duration), pct: pct });
    }

    /* ══════════════════ DOM ══════════════════ */
    function init(MS) {
        var doc = root.document;
        if (!doc || !MS.songs || !MS.dialogs) return;
        var songs = MS.songs, dialogs = MS.dialogs;

        function toast(m, kind) { if (MS.shell && MS.shell.toast) MS.shell.toast(m, kind); }
        function h(tag, attrs, kids) {
            var n = doc.createElement(tag);
            if (attrs) Object.keys(attrs).forEach(function (k) {
                var v = attrs[k];
                if (v === null || v === undefined || v === false) return;
                if (k === 'class') n.className = v; else if (k === 'text') n.textContent = v; else n.setAttribute(k, v === true ? '' : String(v));
            });
            (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === 'string' ? doc.createTextNode(c) : c); });
            return n;
        }
        function icon(name) { return h('i', { class: 'fas fa-' + name, 'aria-hidden': 'true' }); }
        function download(url, filename) {
            var a = h('a', { href: url, download: filename });
            doc.body.appendChild(a); a.click(); doc.body.removeChild(a);
        }

        /* ── Esporta ── */
        var lastFormat = 'wav', lastClick = 'none';
        function open() {
            var project = songs.project ? songs.project() : {};
            var startName = project && project.name && project.name !== 'Senza titolo' ? project.name : '';
            return dialogs.custom({
                title: tx('export.titolo'),
                build: function (done) {
                    var nameIn = h('input', { type: 'text', class: 'lv-input', id: 'ex-name', maxlength: 60, value: startName, autocomplete: 'off' });
                    var formats = h('div', { class: 'ex-formats', role: 'radiogroup', 'aria-label': tx('export.formato') },
                        FORMATS.map(function (f) {
                            var input = h('input', { type: 'radio', name: 'ex-format', value: f, checked: f === lastFormat });
                            return h('label', { class: 'ex-format' }, [input, h('span', { class: 'ex-format-text' }, [
                                h('strong', { text: formatText(f)[0] }), h('small', { text: formatText(f)[1] })])]);
                        }));
                    var clickSel = h('select', { class: 'lv-input', id: 'ex-click' }, CLICKS.map(function (c) {
                        return h('option', { value: c, text: clickText(c), selected: c === lastClick });
                    }));
                    var clickRow = h('div', { class: 'ex-row' }, [h('label', { for: 'ex-click', class: 'lv-label', text: tx('export.click') }), clickSel]);
                    var note = h('p', { class: 'lv-dlg-hint' });
                    var err = h('p', { class: 'lv-dlg-error', role: 'alert' });
                    function format() { var c = formats.querySelector('input:checked'); return c ? c.value : 'wav'; }
                    function sync() {
                        var f = format();
                        clickRow.hidden = !needsClick(f);
                        nameIn.disabled = f === 'project';
                        note.textContent = formatText(f)[2];
                    }
                    formats.addEventListener('change', sync);
                    var ok = h('button', { type: 'button', class: 'lv-btn lv-btn-primary', text: tx('export.esporta') });
                    var cancel = h('button', { type: 'button', class: 'lv-btn', text: tx('export.annulla') });
                    function submit() {
                        var f = format(), name = nameIn.value.trim();
                        if (f !== 'project' && !name) { err.textContent = tx('export.serve_un_nome'); nameIn.focus(); return; }
                        if (needsClick(f) && isBusy(songs.audioJob())) { err.textContent = tx('export.gia_in_corso'); return; }
                        lastFormat = f;
                        lastClick = clickSel.value;
                        done({ format: f, name: name, click: clickSel.value });
                    }
                    ok.addEventListener('click', submit);
                    cancel.addEventListener('click', function () { done(null); });
                    nameIn.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); submit(); } });
                    sync();
                    return { body: [h('label', { for: 'ex-name', class: 'lv-label', text: tx('export.nome_file') }), nameIn, formats, clickRow, note, err],
                        actions: [ok, cancel], focus: ok, dismiss: function () { done(null); } };
                }
            }).then(function (o) {
                if (!o) return { ok: false, cancelled: true };
                if (o.format === 'midi') return songs.exportMidi({ name: o.name });
                if (o.format === 'project') return exportProject();
                return songs.exportAudio({ name: o.name, click: o.click, mp3: o.format === 'mp3' });
            });
        }

        // Progetto: si scarica l'ultima versione salvata; se non c'e' o ci sono modifiche, prima si salva.
        function exportProject() {
            var p = songs.project ? songs.project() : {};
            function get(cur) {
                if (!cur || !cur.id) return { ok: false };
                download('/api/projects/' + encodeURIComponent(cur.id) + '/download', (cur.name || 'brano') + '.matsynth.json');
                return { ok: true };
            }
            if (p && p.id && !p.dirty) return Promise.resolve(get(p));
            return dialogs.choice({ title: tx('export.salvare_prima'), body: [tx(p && p.id ? 'export.salvare_prima_modifiche' : 'export.salvare_prima_nuovo')],
                dismissId: 'no', actions: [{ id: 'save', label: tx('export.salva_e_scarica'), kind: 'primary' }]
                    .concat(p && p.id ? [{ id: 'old', label: tx('export.scarica_ultima') }] : []).concat([{ id: 'no', label: tx('export.annulla') }]) })
                .then(function (id) {
                    if (id === 'old') return get(p);
                    if (id !== 'save') return { ok: false, cancelled: true };
                    return Promise.resolve(songs.save()).then(function (r) { return r && r.ok ? get(songs.project()) : { ok: false }; });
                });
        }

        /* ── Importa: il tipo del file decide dove va ── */
        var picker = h('input', { type: 'file', hidden: true, accept: '.mid,.midi,.json,.sf2,.sf3,.wav,.mp3' });
        doc.body.appendChild(picker);
        picker.addEventListener('change', function () {
            var file = picker.files && picker.files[0];
            picker.value = '';
            if (file) importFile(file);
        });
        function importFile(file) {
            var kind = importKind(file.name);
            if (kind === 'song') return songs.importFile(file);
            if (kind === 'audio') return songs.uploadAudio('', file);
            if (kind === 'soundfont' && MS.scenes && MS.scenes.uploadSoundfont) return MS.scenes.uploadSoundfont(file);
            toast(tx('export.tipo_non_supportato', { name: file.name }), 'error');
            return Promise.resolve({ ok: false });
        }
        function importAny() { picker.click(); }

        /* ── Barra di avanzamento: registrazione o conversione in corso, con Annulla ── */
        var barText = h('span', { class: 'ms-job-text', role: 'status', 'aria-live': 'polite' });
        var barFill = h('span', { class: 'ms-job-fill' });
        var barCancel = h('button', { type: 'button', class: 'lv-btn', title: tx('export.annulla') }, [icon('times'), h('span', { text: tx('export.annulla') })]);
        var bar = h('div', { id: 'ms-job', class: 'ms-job', hidden: true }, [
            h('span', { class: 'ms-job-ico' }, [icon('wave-square')]), h('span', { class: 'ms-job-main' }, [barText, h('span', { class: 'ms-job-track' }, [barFill])]), barCancel]);
        doc.body.appendChild(bar);
        barCancel.addEventListener('click', function () { songs.cancelAudio(); });
        function drawBar() {
            var job = songs.audioJob();
            var text = progressText(job);
            bar.hidden = !text;
            if (!text) return;
            if (barText.textContent !== text) barText.textContent = text;
            var pct = job.state === 'recording' && job.duration ? Math.min(100, (Number(job.elapsed) || 0) * 100 / job.duration) : 100;
            barFill.style.width = pct + '%';
            bar.setAttribute('data-state', job.state);
        }
        songs.subscribe(drawBar);
        // Stato di un'esportazione gia' avviata (da un'altra pagina o prima del ricaricamento).
        if (MS.api && songs.audioStatus) MS.api.request('GET', '/api/audio_export').then(function (r) { if (r.ok && r.body) songs.audioStatus(r.body.export); });
        drawBar();

        MS.exporter = { open: open, importAny: importAny, importFile: importFile };
    }

    return { init: init, importKind: importKind, needsClick: needsClick, progressText: progressText, timeText: timeText, FORMATS: FORMATS };
});
