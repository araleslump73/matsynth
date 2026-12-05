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
    var STYLES = [['rock', 'drummer.stile_rock', 'sara'], ['hardrock', 'drummer.stile_hardrock', 'sara'],
        ['metal', 'drummer.stile_metal', 'sara'], ['punk', 'drummer.stile_punk', 'sara'], ['pop', 'drummer.stile_pop', 'marco'],
        ['ballad', 'drummer.stile_ballad', 'anna'], ['dance', 'drummer.stile_dance', 'marco'], ['funk', 'drummer.stile_funk', 'luca'],
        ['soul', 'drummer.stile_soul', 'marco'], ['rnb', 'drummer.stile_rnb', 'luca'], ['hiphop', 'drummer.stile_hiphop', 'luca'],
        ['gospel', 'drummer.stile_gospel', 'luca'], ['blues', 'drummer.stile_blues', 'luca'], ['jazz', 'drummer.stile_jazz', 'anna'],
        ['country', 'drummer.stile_country', 'marco'], ['neworleans', 'drummer.stile_neworleans', 'luca'],
        ['reggae', 'drummer.stile_reggae', 'anna'], ['bossa', 'drummer.stile_bossa', 'anna'], ['samba', 'drummer.stile_samba', 'marco'],
        ['afrocuban', 'drummer.stile_afrocuban', 'marco'], ['afrobeat', 'drummer.stile_afrobeat', 'luca'],
        ['middleeastern', 'drummer.stile_middleeastern', 'anna']];
    // I batteristi: nome (non si traduce), carattere, e gli stili di cui sono il batterista di base.
    var CHARACTERS = [['marco', 'drummer.carattere_preciso', 'Marco'], ['sara', 'drummer.carattere_energico', 'Sara'],
        ['luca', 'drummer.carattere_funky', 'Luca'], ['anna', 'drummer.carattere_delicato', 'Anna']];
    var INTROS = [['auto', 'drummer.automatica'], ['none', 'drummer.nessuna'], ['always', 'drummer.sempre_intro']];
    var ENDINGS = [['auto', 'drummer.automatico'], ['none', 'drummer.nessuno'], ['always', 'drummer.sempre_finale']];
    // Il pad: orizzontale semplice -> complesso, verticale piano (in basso) -> forte (in alto).
    var PAD = { x: 'complexity', y: 'loudness' };
    // Slider sotto il pad, e quello che vale per tutta la traccia.
    var SLIDERS = [['fill', 'drummer.fill'], ['ghosts', 'drummer.ghost'], ['swing', 'drummer.swing'], ['humanizer', 'drummer.umanizza']];
    var TRACK_SLIDERS = [['cymbals', 'drummer.crash_splash']];
    var KIT = [['kick_snare', 'drummer.cassa_rullante'], ['toms', 'drummer.tom'], ['hats_ride', 'drummer.piatti'], ['percussion', 'drummer.percussioni']];
    // Stili gia' in terzine: lo swing non cambia nulla (drum_db: swing_unit None).
    var NO_SWING = ['blues', 'jazz', 'gospel'];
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

    // Nome breve di uno stile per l'elenco: senza la parte fra parentesi.
    function shortStyle(label) { return String(label).replace(/\s*\(.*\)\s*$/, ''); }

    // Voci del menu "Batterista" per lo stile `style`: [valore, testo]. Prima chi ha quello stile come
    // stile di base, poi gli altri; ognuno con carattere e fino a 3 stili suoi. `t` traduce le chiavi.
    function characterOptions(style, t) {
        var own = CHARACTERS.filter(function (c) {
            return STYLES.some(function (st) { return st[0] === style && st[2] === c[0]; });
        });
        var rest = CHARACTERS.filter(function (c) { return own.indexOf(c) < 0; });
        return own.concat(rest).map(function (c) {
            var styles = STYLES.filter(function (st) { return st[2] === c[0]; }).slice(0, 3)
                .map(function (st) { return shortStyle(t(st[1])); });
            return [c[0], t('drummer.chi', { nome: c[2], carattere: t(c[1]), stili: styles.join(', ') })];
        });
    }

    function percent(v) { return Math.round((Number(v) || 0) * 100); }

    function clamp01(v) { return v < 0 ? 0 : (v > 1 ? 1 : v); }

    // Punto del pad (coordinate dentro un riquadro w x h) -> {complexity, loudness}, a passi di 0.01.
    function padValue(x, y, w, h) {
        var out = {};
        out[PAD.x] = Math.round(clamp01(w > 0 ? x / w : 0.5) * 100) / 100;
        out[PAD.y] = Math.round(clamp01(h > 0 ? 1 - y / h : 0.5) * 100) / 100;
        return out;
    }

    function swingAvailable(style) { return NO_SWING.indexOf(style) < 0; }

        // Valore del menu "Segui" <-> impostazione: 'auto', 'none' o il numero della traccia.
    function followValue(v) { return v === undefined || v === null ? 'auto' : String(v); }
    function followSetting(value) { return value === 'auto' || value === 'none' ? value : Number(value); }

    var api = { STYLES: STYLES, CHARACTERS: CHARACTERS, PICKUPS: PICKUPS, SLIDERS: SLIDERS, TRACK_SLIDERS: TRACK_SLIDERS,
        characterOptions: characterOptions, pickupOf: pickupOf, pickupStart: pickupStart,
        followValue: followValue, followSetting: followSetting, padValue: padValue, swingAvailable: swingAvailable };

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

    // Riga di uno slider: nome a sinistra, valore a destra (doppio tocco = valore di base), barra sotto.
    // Il valore si vede mentre si trascina; al Pi va una sola modifica, al rilascio.
    function sliderRow(parent, key, label) {
        var id = 'st-dr-' + key;
        var row = el('div', { class: 'st-dr-row' });
        row.appendChild(el('label', { class: 'st-dr-label', for: id }, label));
        var val = el('button', { type: 'button', class: 'st-dr-val', title: tx('drummer.reset') }, '');
        row.appendChild(val);
        var input = el('input', { type: 'range', class: 'st-dr-range', id: id, min: '0', max: '100', step: '1' });
        row.appendChild(input);
        parent.appendChild(row);
        input.addEventListener('input', function () { showSlider(key, Number(input.value) / 100); });
        input.addEventListener('change', function () {
            var d = {};
            d[key] = Number(input.value) / 100;
            change(d);
        });
        val.addEventListener('dblclick', function () {
            var d = {};
            d[key] = null;                       // il Pi rimette il valore di base (anche lo swing dello stile)
            change(d);
        });
        ui.sliders[key] = { input: input, val: val, row: row };
    }

    function showSlider(key, v) {
        var s = ui.sliders[key];
        s.input.style.setProperty('--p', percent(v) + '%');
        if (!s.off) s.val.textContent = percent(v) + '%';
    }

    function section(parent, title) {
        var box = el('div', { class: 'st-dr-sec' });
        if (title) box.appendChild(el('h4', { class: 'st-dr-sec-title' }, title));
        parent.appendChild(box);
        return box;
    }

    // ── pad semplice/complesso x piano/forte ──
    function buildPad(parent) {
        var wrap = el('div', { class: 'st-dr-padwrap' });
        var pad = el('div', { class: 'st-dr-pad', role: 'slider', tabindex: '0', 'aria-label': tx('drummer.pad') });
        [['top', 'drummer.forte'], ['bottom', 'drummer.piano'], ['left', 'drummer.semplice'], ['right', 'drummer.complesso']].forEach(function (a) {
            pad.appendChild(el('span', { class: 'st-dr-axis st-dr-axis-' + a[0], 'aria-hidden': 'true' }, tx(a[1])));
        });
        var puck = el('span', { class: 'st-dr-puck', 'aria-hidden': 'true' });
        pad.appendChild(puck);
        wrap.appendChild(pad);
        var read = el('button', { type: 'button', class: 'st-dr-padread', title: tx('drummer.reset') }, '');
        wrap.appendChild(read);
        parent.appendChild(wrap);
        ui.pad = { el: pad, puck: puck, read: read, drag: null, value: null };

        function at(e) {
            var r = pad.getBoundingClientRect();
            return padValue(e.clientX - r.left, e.clientY - r.top, r.width, r.height);
        }
        function commit(v) {
            var cur = ui.clip && ui.clip.drums;
            if (!cur || (cur[PAD.x] === v[PAD.x] && cur[PAD.y] === v[PAD.y])) return;
            change(v);
        }
        pad.addEventListener('pointerdown', function (e) {
            if (ui.pad.disabled || e.button > 0) return;
            e.preventDefault();
            pad.focus({ preventScroll: true });
            pad.setPointerCapture(e.pointerId);
            ui.pad.drag = e.pointerId;
            showPad(at(e));
        });
        pad.addEventListener('pointermove', function (e) { if (ui.pad.drag === e.pointerId) showPad(at(e)); });
        pad.addEventListener('pointerup', function (e) {
            if (ui.pad.drag !== e.pointerId) return;
            ui.pad.drag = null;
            commit(at(e));
        });
        pad.addEventListener('pointercancel', function (e) {
            if (ui.pad.drag !== e.pointerId) return;
            ui.pad.drag = null;
            if (ui.clip) showPad(ui.clip.drums);                // gesto annullato: si torna dov'era, nessuna modifica
        });
        // Tastiera: frecce a passi del 5%, una modifica per tasto. Le frecce non vanno alla timeline.
        pad.addEventListener('keydown', function (e) {
            var dx = { ArrowLeft: -0.05, ArrowRight: 0.05 }[e.key] || 0, dy = { ArrowDown: -0.05, ArrowUp: 0.05 }[e.key] || 0;
            if (!dx && !dy) return;
            e.preventDefault();
            e.stopPropagation();
            if (ui.pad.disabled || !ui.pad.value) return;
            var v = {};
            v[PAD.x] = Math.round(clamp01(ui.pad.value[PAD.x] + dx) * 100) / 100;
            v[PAD.y] = Math.round(clamp01(ui.pad.value[PAD.y] + dy) * 100) / 100;
            showPad(v);
            commit(v);
        });
        read.addEventListener('dblclick', function () {
            var v = {};
            v[PAD.x] = null;
            v[PAD.y] = null;
            change(v);
        });
    }

    function showPad(v) {
        var p = ui.pad, x = percent(v[PAD.x]), y = percent(v[PAD.y]);
        p.value = {};
        p.value[PAD.x] = v[PAD.x];
        p.value[PAD.y] = v[PAD.y];
        p.puck.style.left = x + '%';
        p.puck.style.top = (100 - y) + '%';
        var text = tx('drummer.pad_valori', { complessita: x, forza: y });
        p.read.textContent = text;
        p.el.setAttribute('aria-valuetext', text);
    }

    function mount(host, opts) {
        var box = el('div', { class: 'st-drums' });
        ui = { host: host, opts: opts, box: box, sliders: {}, kit: {}, controls: [], clip: null, channel: null };
        box.appendChild(el('h3', { class: 'ms-card-title' }, tx('drummer.titolo')));

        var who = el('div', { class: 'st-dr-who' });
        ui.style = select(who, tx('drummer.stile'), translated(STYLES));
        ui.character = select(who, tx('drummer.carattere'), []);
        ui.characterKey = '';
        box.appendChild(who);

        buildPad(box);
        var feel = section(box, '');
        SLIDERS.forEach(function (s) { sliderRow(feel, s[0], tx(s[1])); });

        var kitSec = section(box, tx('drummer.pezzi'));
        var kit = el('div', { class: 'st-dr-kit', role: 'group', 'aria-label': tx('drummer.pezzi') });
        KIT.forEach(function (k) {
            var chip = el('button', { type: 'button', class: 'st-dr-chip', 'aria-pressed': 'true' });
            chip.appendChild(el('i', { class: 'fas fa-check', 'aria-hidden': 'true' }));
            chip.appendChild(el('span', {}, tx(k[1])));
            chip.addEventListener('click', function () {
                var d = {};
                d[k[0]] = chip.getAttribute('aria-pressed') !== 'true';
                change({ kit: d });
            });
            kit.appendChild(chip);
            ui.kit[k[0]] = chip;
        });
        kitSec.appendChild(kit);

        var trackSec = section(box, tx('drummer.tutta_traccia'));
        TRACK_SLIDERS.forEach(function (s) { sliderRow(trackSec, s[0], tx(s[1])); });

        // Le scelte che si toccano di rado: chiuse, si aprono a richiesta.
        var more = el('details', { class: 'st-dr-more' });
        more.appendChild(el('summary', {}, tx('drummer.altro')));
        var moreBody = el('div', { class: 'st-dr-more-body' });
        ui.pickup = select(moreBody, tx('drummer.entrata'), PICKUPS.map(function (p) { return [p, pickupLabel(p)]; }));
        ui.intro = select(moreBody, tx('drummer.intro'), translated(INTROS));
        ui.ending = select(moreBody, tx('drummer.finale'), translated(ENDINGS));
        ui.follow = select(moreBody, tx('drummer.segui'), [['auto', tx('drummer.segui_tutte')], ['none', tx('drummer.segui_nessuna')]]);
        ui.followKey = '';
        moreBody.appendChild(el('p', { class: 'ms-note' }, tx('drummer.spiega_segui')));
        more.appendChild(moreBody);
        box.appendChild(more);

        var actions = el('div', { class: 'ms-actions st-dr-actions' });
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
        ui.opts = opts || ui.opts;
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
        // Il menu dei batteristi si riordina quando cambia lo stile.
        if (ui.characterKey !== d.style) {
            ui.characterKey = d.style;
            while (ui.character.options.length) ui.character.remove(0);
            characterOptions(d.style, tx).forEach(function (o) {
                ui.character.appendChild(el('option', { value: o[0] }, o[1]));
            });
            ui.character.value = String(d.drummer);
        }
        setValue(ui.character, d.drummer);
        setValue(ui.intro, d.intro);
        setValue(ui.ending, d.ending);
        if (ui.pad.drag === null) showPad(d);                 // durante il trascinamento comanda il dito
        ui.pad.disabled = !!busy;
        ui.pad.el.setAttribute('aria-disabled', String(!!busy));
        ui.pad.el.tabIndex = busy ? -1 : 0;
        var noSwing = !swingAvailable(d.style);
        SLIDERS.concat(TRACK_SLIDERS).forEach(function (s) {
            var sl = ui.sliders[s[0]];
            sl.off = s[0] === 'swing' && noSwing;
            if (doc.activeElement !== sl.input) {
                setValue(sl.input, percent(d[s[0]]));
                showSlider(s[0], d[s[0]]);
            }
            if (sl.off) sl.val.textContent = '—';
            sl.row.classList.toggle('is-off', sl.off);
            sl.row.title = sl.off ? tx('drummer.swing_terzine') : '';
        });
        KIT.forEach(function (k) {
            var on = !!d.kit[k[0]];
            ui.kit[k[0]].setAttribute('aria-pressed', String(on));
            ui.kit[k[0]].firstChild.className = on ? 'fas fa-check' : 'fas fa-xmark';
        });
        var pickup = pickupOf(clip, beatsPerMeasure);
        if (!ui.pickup.querySelector('option[value="' + pickup + '"]')) ui.pickup.appendChild(el('option', { value: String(pickup) }, pickupLabel(pickup)));
        setValue(ui.pickup, pickup);
        ui.controls.forEach(function (c) { c.disabled = !!busy; });
        ui.sliders.swing.input.disabled = !!busy || noSwing;
        ui.sliders.swing.val.disabled = !!busy || noSwing;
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
