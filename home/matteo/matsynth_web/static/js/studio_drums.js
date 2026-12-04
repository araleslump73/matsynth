/* MatSynth - studio_drums.js
 * I comandi del batterista nella scheda Clip di Studio (drummer.py, drummer_clips.py). Ogni modifica va subito al Pi,
 * che riscrive le note della clip. Il pannello si costruisce una volta e si aggiorna senza spostare i comandi. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.studioDrums = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    // Stessi nomi di drummer.py / drum_patterns.py, nell'ordine del menu.
    var STYLES = [['rock', 'drummer.stile_rock'], ['hardrock', 'drummer.stile_hardrock'],
        ['metal', 'drummer.stile_metal'], ['punk', 'drummer.stile_punk'], ['pop', 'drummer.stile_pop'],
        ['ballad', 'drummer.stile_ballad'], ['dance', 'drummer.stile_dance'], ['funk', 'drummer.stile_funk'],
        ['soul', 'drummer.stile_soul'], ['rnb', 'drummer.stile_rnb'], ['hiphop', 'drummer.stile_hiphop'],
        ['gospel', 'drummer.stile_gospel'], ['blues', 'drummer.stile_blues'], ['jazz', 'drummer.stile_jazz'],
        ['country', 'drummer.stile_country'], ['neworleans', 'drummer.stile_neworleans'],
        ['reggae', 'drummer.stile_reggae'], ['bossa', 'drummer.stile_bossa'], ['samba', 'drummer.stile_samba'],
        ['afrocuban', 'drummer.stile_afrocuban'], ['afrobeat', 'drummer.stile_afrobeat'],
        ['middleeastern', 'drummer.stile_middleeastern']];
    var CHARACTERS = [['marco', 'drummer.carattere_preciso'], ['sara', 'drummer.carattere_energico'],
        ['luca', 'drummer.carattere_funky'], ['anna', 'drummer.carattere_delicato']];
    var INTROS = [['auto', 'drummer.automatica'], ['none', 'drummer.nessuna'], ['always', 'drummer.sempre_intro']];
    var ENDINGS = [['auto', 'drummer.automatico'], ['none', 'drummer.nessuno'], ['always', 'drummer.sempre_finale']];
    var SLIDERS = [['complexity', 'drummer.complessita'], ['loudness', 'drummer.forza'], ['fill', 'drummer.fill'], ['swing', 'drummer.swing']];
    var KIT = [['kick_snare', 'drummer.cassa_rullante'], ['toms', 'drummer.tom'], ['hats_ride', 'drummer.piatti'], ['percussion', 'drummer.percussioni']];
    var PICKUPS = [0, 0.5, 1, 1.5, 2, 3];
    var EPS = 1e-6;

    function barLength(beatsPerMeasure) { return beatsPerMeasure === 3 ? 3 : 4; }

    // Primo battere pieno della clip.
    function downbeat(clip, bar) { return Math.ceil(clip.start_beat / bar - EPS) * bar; }

    // Di quanti movimenti la clip entra prima del battere.
    function pickupOf(clip, beatsPerMeasure) {
        var bar = barLength(beatsPerMeasure);
        return Math.round((downbeat(clip, bar) - clip.start_beat) * 1000) / 1000;
    }

    // Nuovo inizio per entrare `pickup` movimenti prima; null se non si puo' (prima del brano o oltre la fine).
    function pickupStart(clip, beatsPerMeasure, pickup) {
        var start = downbeat(clip, barLength(beatsPerMeasure)) - pickup;
        return start < -EPS || start >= clip.end_beat - 0.125 ? null : Math.max(0, start);
    }

    function percent(v) { return Math.round((Number(v) || 0) * 100); }

        // Valore del menu "Segui" <-> impostazione: 'auto', 'none' o il numero della traccia.
    function followValue(v) { return v === undefined || v === null ? 'auto' : String(v); }
    function followSetting(value) { return value === 'auto' || value === 'none' ? value : Number(value); }

    var api = { STYLES: STYLES, CHARACTERS: CHARACTERS, PICKUPS: PICKUPS, pickupOf: pickupOf, pickupStart: pickupStart,
        followValue: followValue, followSetting: followSetting };

    /* ══════════════════ Parte DOM ══════════════════ */

    var doc = root.document;
    var ui = null;

    function el(tag, attrs, text) {
        var node = doc.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) { node.setAttribute(k, attrs[k]); });
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function field(parent, label, control) {
        var wrap = el('label', { class: 'ms-field' });
        wrap.appendChild(el('span', {}, label));
        wrap.appendChild(control);
        parent.appendChild(wrap);
        return control;
    }

    function select(parent, label, options) {
        var s = el('select', { class: 'ms-select' });
        options.forEach(function (o) { s.appendChild(el('option', { value: String(o[0]) }, o[1])); });
        return field(parent, label, s);
    }

    function translated(list) { return list.map(function (o) { return [o[0], tx(o[1])]; }); }

    function pickupLabel(p) { return p === 0 ? tx('drummer.sul_battere') : tx('drummer.movimenti_prima', { n: p }); }

    // Manda al Pi: impostazioni cambiate di questa clip (o altro comando sulla clip).
    function send(url, extra) {
        var body = { channel: ui.channel, clip_id: ui.clip.id };
        Object.keys(extra || {}).forEach(function (k) { body[k] = extra[k]; });
        ui.opts.send(url, body);
    }

    function change(drums) { send('/api/daw/drummer/clip', { drums: drums }); }

    function mount(host, opts) {
        var box = el('div', { class: 'st-drums' });
        ui = { host: host, opts: opts, box: box, sliders: {}, kit: {}, controls: [], clip: null, channel: null };
        box.appendChild(el('h3', { class: 'ms-card-title' }, tx('drummer.titolo')));
        ui.style = select(box, tx('drummer.stile'), translated(STYLES));
        ui.character = select(box, tx('drummer.carattere'), translated(CHARACTERS));
        SLIDERS.forEach(function (s) {
            var input = el('input', { type: 'range', class: 'pp-range', min: '0', max: '100', step: '5' });
            field(box, tx(s[1]), input);
            input.addEventListener('change', function () {
                var d = {};
                d[s[0]] = Number(input.value) / 100;
                change(d);
            });
            ui.sliders[s[0]] = input;
        });
        ui.pickup = select(box, tx('drummer.entrata'), PICKUPS.map(function (p) { return [p, pickupLabel(p)]; }));
        ui.intro = select(box, tx('drummer.intro'), translated(INTROS));
        ui.ending = select(box, tx('drummer.finale'), translated(ENDINGS));
        ui.follow = select(box, tx('drummer.segui'), [['auto', tx('drummer.segui_tutte')], ['none', tx('drummer.segui_nessuna')]]);
        ui.followKey = '';
        var kit = el('div', { class: 'st-drums-kit', role: 'group', 'aria-label': tx('drummer.pezzi') });
        KIT.forEach(function (k) {
            var wrap = el('label', { class: 'st-check' });
            var check = el('input', { type: 'checkbox' });
            wrap.appendChild(check);
            wrap.appendChild(doc.createTextNode(' ' + tx(k[1])));
            kit.appendChild(wrap);
            check.addEventListener('change', function () {
                var d = {};
                d[k[0]] = check.checked;
                change({ kit: d });
            });
            ui.kit[k[0]] = check;
        });
        box.appendChild(kit);
        var actions = el('div', { class: 'ms-actions' });
        var again = el('button', { type: 'button', class: 'ms-btn ms-btn-secondary' });
        again.appendChild(el('i', { class: 'fas fa-dice', 'aria-hidden': 'true' }));
        again.appendChild(doc.createTextNode(' ' + tx('drummer.variante')));
        again.addEventListener('click', function () { send('/api/daw/drummer/clip', { reroll: true }); });
        var convert = el('button', { type: 'button', class: 'ms-btn ms-btn-secondary' }, tx('drummer.converti'));
        convert.addEventListener('click', function () { send('/api/daw/drummer/convert'); });
        ui.convert = convert;
        actions.appendChild(again);
        actions.appendChild(convert);
        box.appendChild(actions);
        box.appendChild(el('p', { class: 'ms-note' }, tx('drummer.spiega_segui')));

        ui.follow.addEventListener('change', function () { change({ follow: followSetting(ui.follow.value) }); });
        ui.style.addEventListener('change', function () { change({ style: ui.style.value }); });
        ui.character.addEventListener('change', function () { change({ drummer: ui.character.value }); });
        ui.intro.addEventListener('change', function () { change({ intro: ui.intro.value }); });
        ui.ending.addEventListener('change', function () { change({ ending: ui.ending.value }); });
        ui.pickup.addEventListener('change', function () {
            var start = pickupStart(ui.clip, ui.bpb, Number(ui.pickup.value));
            if (start === null) {
                ui.opts.warn(tx('drummer.non_si_puo_anticipare'));
                ui.pickup.value = String(pickupOf(ui.clip, ui.bpb));
                return;
            }
            send('/api/daw/clip/resize_start', { new_start_beat: start });
        });
        ui.controls = Array.prototype.slice.call(box.querySelectorAll('select, input, button'));
        host.appendChild(box);
    }

    function setValue(control, value) {
        if (doc.activeElement !== control && control.value !== String(value)) control.value = String(value);
    }

    // `clip` null o senza `drums`: il pannello sparisce.
    function update(host, clip, channel, beatsPerMeasure, busy, opts) {
        var d = clip && clip.drums;
        host.hidden = !d;
        if (!d) return;
        if (!ui || ui.host !== host) mount(host, opts);
        ui.clip = clip;
        ui.channel = channel;
        ui.bpb = beatsPerMeasure;
        setValue(ui.style, d.style);
        // Le tracce da seguire: quelle MIDI attive tranne questa. Il menu si rifa' solo se cambiano.
        var tracks = (opts && opts.tracks) || [];
        var key = JSON.stringify(tracks);
        if (ui.followKey !== key) {
            ui.followKey = key;
            while (ui.follow.options.length > 2) ui.follow.remove(2);
            tracks.forEach(function (tr) { ui.follow.appendChild(el('option', { value: String(tr[0]) }, tr[1])); });
        }
        var follow = followValue(d.follow);
        if (!ui.follow.querySelector('option[value="' + follow + '"]')) {
            ui.follow.appendChild(el('option', { value: follow }, tx('drummer.traccia_n', { n: Number(follow) + 1 })));
            ui.followKey = '';
        }
        setValue(ui.follow, follow);
        setValue(ui.character, d.drummer);
        setValue(ui.intro, d.intro);
        setValue(ui.ending, d.ending);
        SLIDERS.forEach(function (s) { setValue(ui.sliders[s[0]], percent(d[s[0]])); });
        KIT.forEach(function (k) { ui.kit[k[0]].checked = !!d.kit[k[0]]; });
        var pickup = pickupOf(clip, beatsPerMeasure);
        if (!ui.pickup.querySelector('option[value="' + pickup + '"]')) ui.pickup.appendChild(el('option', { value: String(pickup) }, pickupLabel(pickup)));
        setValue(ui.pickup, pickup);
        ui.controls.forEach(function (c) { c.disabled = !!busy; });
        // In Play si sentono subito le impostazioni; entrata e conversione cambiano la clip, quindi no.
        var playing = !!(opts && opts.playing), hint = playing ? tx('drummer.ferma_il_play') : '';
        ui.pickup.disabled = !!busy || playing;
        ui.convert.disabled = !!busy || playing;
        ui.pickup.title = hint;
        ui.convert.title = hint;
    }

    api.update = update;
    return api;
});
