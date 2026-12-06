/* MatSynth - studio_fx.js
 * Il pannello "Effetti" delle clip audio (audio_fx.py): scelta dell'effetto, pochi controlli, Applica.
 * Il calcolo e' sul Pi; lo stato arriva con l'evento `audio_fx`, senza timer. Righe e pulsanti hanno un posto
 * fisso: avvisi e avanzamento non spostano i comandi. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.studioFx = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    function num(name, label, min, max, step, value) { return { name: name, label: label, min: min, max: max, step: step, value: value }; }
    function pick(name, label, options, value) { return { name: name, label: label, options: options, value: value }; }
    var FADE = [num('seconds', 'fx.durata_s', 0.05, 30, 0.05, 2), pick('curve', 'fx.curva', [['t', 'fx.curva_lineare'], ['l', 'fx.curva_log'], ['h', 'fx.curva_s']], 't')];

    // Stessi nomi, limiti e predefiniti di EFFECTS in audio_fx.py.
    var GROUPS = [
        ['fx.gruppo_base', ['amplify', 'normalize', 'fade_in', 'fade_out', 'reverse']],
        ['fx.gruppo_pulizia', ['noise', 'lowcut', 'dc']],
        ['fx.gruppo_dinamica', ['compressor', 'pitch', 'speed']],
        ['fx.gruppo_spazio', ['reverb', 'chorus']]
    ];
    var PARAMS = {
        amplify: [num('db', 'fx.guadagno_db', -24, 24, 0.1, 3)],
        normalize: [num('db', 'fx.picco_db', -12, 0, 0.1, -1)],
        fade_in: FADE,
        fade_out: FADE,
        reverse: [],
        noise: [num('amount', 'fx.intensita', 0.05, 0.5, 0.01, 0.21)],
        lowcut: [pick('freq', 'fx.sotto', [[40, '40 Hz'], [80, '80 Hz'], [120, '120 Hz']], 80)],
        dc: [],
        compressor: [pick('preset', 'fx.tipo', [['light', 'fx.leggero'], ['voice', 'fx.voce'], ['strong', 'fx.forte']], 'light')],
        pitch: [num('semitones', 'fx.semitoni', -12, 12, 1, 1)],
        speed: [num('percent', 'fx.velocita_pc', 50, 200, 1, 90)],
        reverb: [num('amount', 'fx.quantita', 5, 90, 1, 35),
                 pick('room', 'fx.stanza', [['small', 'fx.piccola'], ['medium', 'fx.media'], ['large', 'fx.grande']], 'medium'),
                 pick('tail', 'fx.coda', [[false, 'fx.coda_no'], [true, 'fx.coda_si']], false)],
        chorus: [pick('preset', 'fx.tipo', [['light', 'fx.leggero'], ['wide', 'fx.ampio']], 'light')]
    };

    var NAMES = {
        amplify: 'fx.nome_amplify',
        normalize: 'fx.nome_normalize',
        fade_in: 'fx.nome_fade_in',
        fade_out: 'fx.nome_fade_out',
        reverse: 'fx.nome_reverse',
        noise: 'fx.nome_noise',
        lowcut: 'fx.nome_lowcut',
        dc: 'fx.nome_dc',
        compressor: 'fx.nome_compressor',
        pitch: 'fx.nome_pitch',
        speed: 'fx.nome_speed',
        reverb: 'fx.nome_reverb',
        chorus: 'fx.nome_chorus'
    };

    // Valori scritti (stringhe) -> {params} oppure {error: etichetta del campo sbagliato}.
    function readParams(effect, values) {
        var out = {}, list = PARAMS[effect] || [];
        for (var i = 0; i < list.length; i++) {
            var p = list[i], raw = values[p.name];
            if (p.options) {
                var found = p.options.filter(function (o) { return String(o[0]) === String(raw); })[0];
                if (!found) return { error: p.label };
                out[p.name] = found[0];
            } else {
                var v = Number(String(raw === undefined ? '' : raw).replace(',', '.'));
                if (String(raw).trim() === '' || !isFinite(v) || v < p.min || v > p.max) return { error: p.label };
                out[p.name] = v;
            }
        }
        return { params: out };
    }

    // Velocita' e coda del riverbero cambiano la durata: una clip per volta.
    function singleOnly(effect, params) { return effect === 'speed' || effect === 'reverb' && params.tail === true; }

    function statusMessage(s) {
        if (!s) return null;
        if (s.effect === 'tempo') {                      // cambio di tempo con l'audio adattato (BPM o traccia Tempo)
            if (s.state === 'working') return { text: tx(s.map ? 'fx.tempo_map_calcolo' : 'fx.tempo_calcolo', { bpm: s.bpm, n: Math.min(s.done_n + 1, s.total_n), tot: s.total_n }), kind: 'ok' };
            if (s.state === 'done') return { text: tx(s.map ? 'fx.tempo_map_fatto' : 'fx.tempo_fatto', { bpm: s.bpm }), kind: 'ok' };
            if (s.state === 'cancelled') return { text: tx('fx.tempo_annullato'), kind: 'ok' };
            if (s.state === 'error') return { text: tx('fx.tempo_non_riuscito', { reason: (s.error && s.error.message) || '' }), kind: 'error' };
            return null;
        }
        if (s.state === 'done') return { text: tx('fx.applicato'), kind: 'ok' };
        if (s.state === 'cancelled') return { text: tx('fx.annullato'), kind: 'ok' };
        if (s.state === 'error') return { text: tx('fx.non_riuscito', { reason: (s.error && s.error.message) || '' }), kind: 'error' };
        return null;
    }

    var api = { GROUPS: GROUPS, PARAMS: PARAMS, readParams: readParams, singleOnly: singleOnly, statusMessage: statusMessage };

    /* ══════════════════ Parte DOM ══════════════════ */

    var doc = root.document;
    var ui = null;                 // pannello aperto, o null
    var status = { state: 'idle' };
    var chosen = 'normalize';      // l'ultimo effetto usato si ripropone

    function el(tag, attrs, text) {
        var node = doc.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) { node.setAttribute(k, attrs[k]); });
        if (text !== undefined) node.textContent = text;
        return node;
    }
    function label(key) { return /^fx\./.test(key) ? tx(key) : key; }

    function values() {
        var out = {};
        Array.prototype.forEach.call(ui.fields.querySelectorAll('[data-fx-param]'), function (f) { out[f.getAttribute('data-fx-param')] = f.value; });
        return out;
    }

    function note(text, bad) {
        ui.note.textContent = text || '';
        ui.note.classList.toggle('is-bad', !!bad);
    }

    function renderBusy() {
        if (!ui) return;
        var working = status.state === 'working';
        ui.apply.hidden = working;
        ui.stop.hidden = !working;
        ui.select.disabled = working;
        Array.prototype.forEach.call(ui.fields.querySelectorAll('[data-fx-param]'), function (f) { f.disabled = working; });
        if (working) note(tx('fx.calcolo', { n: Math.min(status.done_n + 1, status.total_n), tot: status.total_n }));
    }

    // Amplifica: quanto si puo' alzare senza distorcere. Rumore: se c'e' un tratto da cui imparare il rumore.
    function measure() {
        var effect = ui.select.value, panel = ui, token = ++ui.token;
        if (status.state === 'working') return;
        if (effect !== 'amplify' && effect !== 'noise') { note(effect === 'speed' || effect === 'reverb' ? tx('fx.una_per_volta') : ''); return; }
        note(tx('fx.misuro'));
        var results = [];
        var ids = panel.ids.slice();
        (function next() {
            if (ui !== panel || panel.token !== token) return;
            if (!ids.length) return show();
            root.MatSynth.api.request('GET', '/api/audio_fx/info?channel=' + panel.channel + '&clip_id=' + ids.shift() + '&effect=' + effect,
                null, { timeout: 130000 }).then(function (r) {
                if (ui !== panel || panel.token !== token) return;
                if (!r.ok) return note(r.message, true);
                results.push(r.body || {});
                next();
            });
        })();
        function show() {
            if (effect === 'noise') {
                var without = results.filter(function (b) { return b.noise_at === null; }).length;
                if (without) note(tx('fx.rumore_non_trovato', { n: without }), true);
                else note(results.length === 1 ? tx('fx.rumore_a', { s: results[0].noise_at }) : tx('fx.rumore_trovato'));
                return;
            }
            var gains = results.map(function (b) { return b.max_gain_db; }).filter(function (v) { return typeof v === 'number'; });
            panel.maxGain = gains.length ? Math.min.apply(null, gains) : null;
            showHeadroom();
        }
    }

    function showHeadroom() {
        if (ui.select.value !== 'amplify' || status.state === 'working') return;
        if (ui.maxGain === null) return note('');
        var field = ui.fields.querySelector('[data-fx-param="db"]');
        var over = Number(field.value) > ui.maxGain + 1e-6;
        note(tx(over ? 'fx.distorce' : 'fx.massimo', { db: ui.maxGain }), over);
    }

    function renderFields() {
        var effect = ui.select.value;
        chosen = effect;
        ui.fields.textContent = '';
        ui.maxGain = null;
        PARAMS[effect].forEach(function (p) {
            var wrap = el('label', { class: 'st-fx-field' });
            wrap.appendChild(el('span', {}, label(p.label)));
            var field;
            if (p.options) {
                field = el('select', { class: 'ms-select', 'data-fx-param': p.name });
                p.options.forEach(function (o) { field.appendChild(el('option', { value: String(o[0]) }, label(o[1]))); });
            } else {
                field = el('input', { type: 'number', class: 'ms-select', 'data-fx-param': p.name, min: p.min, max: p.max, step: p.step, inputmode: 'decimal' });
            }
            field.value = String(p.value);
            field.addEventListener('input', function () { if (effect === 'amplify') showHeadroom(); });
            wrap.appendChild(field);
            ui.fields.appendChild(wrap);
        });
        measure();
    }

    function close() {
        if (!ui) return;
        doc.removeEventListener('keydown', ui.onKey, true);
        if (ui.overlay.parentNode) ui.overlay.parentNode.removeChild(ui.overlay);
        ui = null;
    }

    function apply() {
        var panel = ui, effect = ui.select.value;
        var read = readParams(effect, values());
        if (read.error) return note(tx('fx.valore_non_valido', { campo: label(read.error) }), true);
        if (singleOnly(effect, read.params) && panel.ids.length > 1) return note(tx('fx.una_per_volta'), true);
        panel.token++;                                   // una misura in corso non deve coprire l'avanzamento
        panel.apply.disabled = true;
        var body = { channel: panel.channel, clip_ids: panel.ids, effect: effect, params: read.params };
        if (panel.revision() !== undefined) body.expected_revision = panel.revision();
        root.MatSynth.api.request('POST', '/api/audio_fx', body).then(function (r) {
            if (ui !== panel) return;
            panel.apply.disabled = false;
            if (!r.ok) return note(r.message, true);
            // se il calcolo e' gia' finito l'evento e' arrivato prima di questa risposta
            if (status.state !== 'done' && status.state !== 'error') { status = r.body.fx; renderBusy(); }
        });
    }

    // `revision()`: la revisione del brano al momento di Applica.
    api.open = function (channel, ids, revision) {
        close();
        var overlay = el('div', { class: 'st-au-chooser' });
        var box = el('div', { class: 'st-fx-box', role: 'dialog', 'aria-modal': 'true', 'aria-label': tx('fx.effetti') });
        box.appendChild(el('h3', {}, ids.length > 1 ? tx('fx.effetti_su', { n: ids.length }) : tx('fx.effetti')));
        var select = el('select', { class: 'ms-select', 'aria-label': tx('fx.effetto') });
        GROUPS.forEach(function (g) {
            var group = el('optgroup', { label: tx(g[0]) });
            g[1].forEach(function (name) { group.appendChild(el('option', { value: name }, tx(NAMES[name]))); });
            select.appendChild(group);
        });
        box.appendChild(select);
        var fields = el('div', { class: 'st-fx-fields' });
        box.appendChild(fields);
        var noteBox = el('p', { class: 'st-fx-note', role: 'status', 'aria-live': 'polite' });
        box.appendChild(noteBox);
        var actions = el('div', { class: 'st-fx-actions' });
        var applyBtn = el('button', { type: 'button', class: 'ms-btn' }, tx('fx.applica'));
        var stop = el('button', { type: 'button', class: 'ms-btn ms-btn-secondary' }, tx('fx.annulla_calcolo'));
        var shut = el('button', { type: 'button', class: 'ms-btn ms-btn-secondary' }, tx('fx.chiudi'));
        actions.appendChild(applyBtn);
        actions.appendChild(stop);
        actions.appendChild(shut);
        box.appendChild(actions);
        box.appendChild(el('small', { class: 'st-fx-help' }, tx('fx.aiuto')));
        overlay.appendChild(box);
        ui = { overlay: overlay, select: select, fields: fields, note: noteBox, apply: applyBtn, stop: stop,
               channel: channel, ids: ids.slice(), revision: revision, token: 0, maxGain: null,
               onKey: function (e) { if (e.key === 'Escape') { e.preventDefault(); close(); } e.stopPropagation(); } };
        select.value = chosen;
        select.addEventListener('change', renderFields);
        applyBtn.addEventListener('click', apply);
        stop.addEventListener('click', function () { root.MatSynth.api.request('POST', '/api/audio_fx/cancel', {}); });
        shut.addEventListener('click', close);
        overlay.addEventListener('click', function (e) { if (e.target === overlay) close(); });
        doc.addEventListener('keydown', ui.onKey, true);          // le scorciatoie di Studio non passano
        doc.body.appendChild(overlay);
        if (status.state !== 'working') status = { state: 'idle' };
        renderFields();
        renderBusy();
        var panel = ui;
        root.MatSynth.api.request('GET', '/api/audio_fx').then(function (r) {      // pagina ricaricata a calcolo in corso
            if (ui === panel && r.ok && r.body.fx.state === 'working') { status = r.body.fx; renderBusy(); }
        });
        select.focus();
    };

    // Evento `audio_fx`: avanzamento nel pannello; a effetto riuscito il pannello si chiude.
    api.update = function (s) {
        status = s || { state: 'idle' };
        if (!ui) return;
        if (status.state === 'done' && status.effect !== 'tempo') return close();
        renderBusy();
        if (status.state === 'error') note(statusMessage(status).text, true);
        if (status.state === 'cancelled') note(statusMessage(status).text);
    };
    api.close = close;

    return api;
});
