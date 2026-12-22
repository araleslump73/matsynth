/* MatSynth - studio_drums.js
 * I comandi del batterista (drummer.py, drummer_clips.py): nella scheda Clip di Studio e, montati una seconda volta,
 * nel foglio "Batterista" della pagina Band (mountShared, band.js). Stessi pezzi, ognuno con il suo stato: ogni
 * funzione riceve il pannello `ui` ({change(patch), settings(), bpb, sliders, kit, cards, paces, idPrefix, pad}).
 * Il pannello si costruisce una volta e si aggiorna senza spostare i comandi. */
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
    var STYLES = [['rock', 'drummer.stile_rock', 'marco'], ['hardrock', 'drummer.stile_hardrock', 'sara'],
        ['metal', 'drummer.stile_metal', 'sara'], ['punk', 'drummer.stile_punk', 'marco'],
        ['prog', 'drummer.stile_prog', 'luca'], ['slowrock', 'drummer.stile_slowrock', 'nico'],
        ['pop', 'drummer.stile_pop', 'marco'], ['ballad', 'drummer.stile_ballad', 'nico'],
        ['dance', 'drummer.stile_dance', 'marco'], ['funk', 'drummer.stile_funk', 'anna'],
        ['soul', 'drummer.stile_soul', 'marco'], ['rnb', 'drummer.stile_rnb', 'anna'],
        ['hiphop', 'drummer.stile_hiphop', 'marco'], ['gospel', 'drummer.stile_gospel', 'luca'],
        ['blues', 'drummer.stile_blues', 'anna'], ['jazz', 'drummer.stile_jazz', 'anna'],
        ['country', 'drummer.stile_country', 'marco'], ['neworleans', 'drummer.stile_neworleans', 'anna'],
        ['reggae', 'drummer.stile_reggae', 'nico'], ['bossa', 'drummer.stile_bossa', 'anna'],
        ['samba', 'drummer.stile_samba', 'luca'], ['afrocuban', 'drummer.stile_afrocuban', 'anna'],
        ['afrobeat', 'drummer.stile_afrobeat', 'luca'], ['middleeastern', 'drummer.stile_middleeastern', 'luca'],
        ['shuffle', 'drummer.stile_shuffle', 'marco'], ['halftime', 'drummer.stile_halftime', 'anna'],
        ['disco', 'drummer.stile_disco', 'marco'], ['motown', 'drummer.stile_motown', 'marco'],
        ['trap', 'drummer.stile_trap', 'marco'], ['dnb', 'drummer.stile_dnb', 'sara'],
        ['reggaeton', 'drummer.stile_reggaeton', 'marco'], ['tarantella', 'drummer.stile_tarantella', 'luca'],
        ['cumbia', 'drummer.stile_cumbia', 'luca'], ['tango', 'drummer.stile_tango', 'nico']];
    // I batteristi: nome (non si traduce), carattere, e gli stili di cui sono il batterista di base.
    var CHARACTERS = [['marco', 'drummer.carattere_essenziale', 'Marco'], ['nico', 'drummer.carattere_spazioso', 'Nico'],
        ['luca', 'drummer.carattere_prog', 'Luca'], ['sara', 'drummer.carattere_virtuoso', 'Sara'],
        ['anna', 'drummer.carattere_jazzista', 'Anna']];
    var INTROS = [['auto', 'drummer.automatica'], ['none', 'drummer.nessuna'], ['always', 'drummer.sempre_intro']];
    var ENDINGS = [['auto', 'drummer.automatico'], ['none', 'drummer.nessuno'], ['always', 'drummer.sempre_finale']];
    // L'andatura del groove rispetto al tempo del brano: valore, scritta sul tasto, spiegazione.
    var PACES = [['half', '½', 'drummer.andatura_meta'], ['normal', '1×', 'drummer.andatura_normale'],
        ['double', '2×', 'drummer.andatura_doppia']];
    // Il pad: orizzontale semplice -> complesso, verticale piano (in basso) -> forte (in alto).
    var PAD = { x: 'complexity', y: 'loudness' };
    // Slider sotto il pad, e quello che vale per tutta la traccia.
    var SLIDERS = [['fill', 'drummer.fill'], ['ghosts', 'drummer.ghost'], ['rolls', 'drummer.rullatine'], ['swing', 'drummer.swing'], ['humanizer', 'drummer.umanizza']];
    var TRACK_SLIDERS = [['dynamics', 'drummer.dinamica']];
    // Volume di ogni pezzo del kit, anche questi per tutta la traccia (in un riquadro che si apre a richiesta).
    var VOLUME_SLIDERS = [['vol_kick', 'drummer.vol_cassa'], ['vol_snare', 'drummer.vol_rullante'],
        ['vol_hihat', 'drummer.vol_hihat'], ['vol_ride', 'drummer.vol_ride'], ['vol_toms', 'drummer.tom'],
        ['cymbals', 'drummer.crash_splash'], ['vol_perc', 'drummer.percussioni']];
    // Pezzi del kit: impostazione, nome, icona.
    var KIT = [['kick_snare', 'drummer.cassa_rullante', 'fa-drum'], ['toms', 'drummer.tom', 'fa-drum-steelpan'],
        ['hats_ride', 'drummer.piatti', 'fa-compact-disc'], ['percussion', 'drummer.percussioni', 'fa-bell']];
    // Stili gia' in terzine: lo swing non cambia nulla (drum_db: swing_unit None).
    var NO_SWING = ['blues', 'jazz', 'gospel'];
    var PICKUPS = [0, 0.5, 1, 1.5, 2, 3];
    var EPS = 1e-6;

    // Battuta in quarti (la passa studio.js dal metro del brano: 4/4 -> 4, 6/8 -> 3, 7/8 -> 3.5).
    function barLength(barBeats) { return barBeats > 0 ? barBeats : 4; }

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

    // Il batterista di base di uno stile (quello che il motore sceglie da solo).
    function baseDrummer(style) {
        for (var i = 0; i < STYLES.length; i++) if (STYLES[i][0] === style) return STYLES[i][2];
        return null;
    }

    // Scheda di un batterista: nome, carattere e fino a 3 stili suoi (nomi brevi). `t` traduce le chiavi.
    function characterInfo(c, t) {
        return { id: c[0], name: c[2], character: t(c[1]),
            styles: STYLES.filter(function (st) { return st[2] === c[0]; }).slice(0, 3).map(function (st) { return shortStyle(t(st[1])); }) };
    }

    // Voci del menu "Batterista" per lo stile `style`: [valore, testo]. Prima chi ha quello stile come
    // stile di base, poi gli altri; ognuno con carattere e fino a 3 stili suoi. `t` traduce le chiavi.
    function characterOptions(style, t) {
        var own = CHARACTERS.filter(function (c) {
            return STYLES.some(function (st) { return st[0] === style && st[2] === c[0]; });
        });
        var rest = CHARACTERS.filter(function (c) { return own.indexOf(c) < 0; });
        return own.concat(rest).map(function (c) {
            var info = characterInfo(c, t);
            return [c[0], t('drummer.chi', { nome: info.name, carattere: info.character, stili: info.styles.join(', ') })];
        });
    }

    function percent(v) { return Math.round((Number(v) || 0) * 100); }

    function clamp01(v) { return v < 0 ? 0 : (v > 1 ? 1 : v); }

    // Il pad ha punti, non valori continui: un punto per gradino della scala di complessita' (drum_patterns: ladder)
    // e uno per livello di forza (pp, p, mf, f, ff). Ogni punto e' un groove o un'orchestrazione diversa davvero.
    var RUNGS = 6, LOUD_STEPS = 5;
    var LOUD_NAMES = ['pp', 'p', 'mf', 'f', 'ff'];

    function snapTo(value, steps) { return Math.round(clamp01(value) * (steps - 1)) / (steps - 1); }
    function snapComplexity(value) { return snapTo(value, RUNGS); }
    function snapLoudness(value) { return snapTo(value, LOUD_STEPS); }
    function stepOf(value, steps) { return Math.round(clamp01(value) * (steps - 1)); }

    // Punto del pad (coordinate dentro un riquadro w x h) -> {complexity, loudness}: ogni punto ha la sua casella,
    // larga 1/6 e alta 1/5 del pad (il dito non deve centrare il punto).
    function padValue(x, y, w, h) {
        var out = {};
        var cx = w > 0 ? Math.min(RUNGS - 1, Math.max(0, Math.floor(x / w * RUNGS))) : 2;                         // 0.4, come normalize_settings
        var ly = h > 0 ? Math.min(LOUD_STEPS - 1, Math.max(0, Math.floor((1 - y / h) * LOUD_STEPS))) : Math.round((LOUD_STEPS - 1) / 2);
        out[PAD.x] = Math.round(cx / (RUNGS - 1) * 10000) / 10000;
        out[PAD.y] = Math.round(ly / (LOUD_STEPS - 1) * 10000) / 10000;
        return out;
    }

    // Le scritte di un punto del pad: cosa suona a quel gradino (dallo stile, `info` = drummer.pad_info del Pi) e
    // chi suona a quella forza (pezzo che tiene il tempo, crash, cross-stick). `t` traduce, `has` dice se c'e' la chiave.
    function padLabels(info, style, drummer, barBeats, value, t, has) {
        var rung = stepOf(value[PAD.x], RUNGS), level = stepOf(value[PAD.y], LOUD_STEPS);
        var names = info && ((barBeats === 3 ? info.rungs3 : info.rungs) || {})[style];
        var raw = names && names[rung];
        var cx = raw ? (has && has('drummer.lab.' + raw) ? t('drummer.lab.' + raw) : raw)
            : t('drummer.gradino', { n: rung + 1, tot: RUNGS });
        var parts = [LOUD_NAMES[level]];
        var loud = info && info.loud && info.loud[drummer] && info.loud[drummer][level];
        if (loud) {
            var soft = (info.soft && info.soft[style]) || 'x';
            if (loud.xstick && soft !== 's') parts.push(t('drummer.backbeat_' + soft));
            parts.push(t('drummer.pezzo_' + loud.time));
            if (loud.crash) parts.push(loud.crash === 1 ? t('drummer.crash_sempre') : t('drummer.crash_ogni', { n: loud.crash }));
        }
        return { complexity: cx, loudness: parts.join(' · '), rung: rung, level: level };
    }

    function swingAvailable(style) { return NO_SWING.indexOf(style) < 0; }

        // Valore del menu "Segui" <-> impostazione: 'auto', 'none' o il numero della traccia.
    function followValue(v) { return v === undefined || v === null ? 'auto' : String(v); }
    function followSetting(value) { return value === 'auto' || value === 'none' ? value : Number(value); }

    // Cosa si puo' toccare nel pannello. `busy`: Record, o un metro che il batterista non suona (il Pi rifiuta);
    // `playing`: Play. Una clip bloccata tiene le sue note (drummer_clips): restano solo Sblocca e Converti in MIDI.
    // Bloccare e sbloccare si puo' anche in Play, come le altre impostazioni; l'entrata no (cambia la clip).
    function controlState(drums, busy, playing) {
        var locked = !!(drums && drums.locked);
        return { locked: locked, settings: !busy && !locked, lock: !busy, pickup: !busy && !locked && !playing };
    }

    var api = { PACES: PACES, STYLES: STYLES, CHARACTERS: CHARACTERS, PICKUPS: PICKUPS, SLIDERS: SLIDERS, TRACK_SLIDERS: TRACK_SLIDERS,
        VOLUME_SLIDERS: VOLUME_SLIDERS,
        characterOptions: characterOptions, characterInfo: characterInfo, baseDrummer: baseDrummer, pickupOf: pickupOf, pickupStart: pickupStart,
        followValue: followValue, followSetting: followSetting, padValue: padValue, padLabels: padLabels,
        snapComplexity: snapComplexity, snapLoudness: snapLoudness, RUNGS: RUNGS, LOUD_STEPS: LOUD_STEPS,
        swingAvailable: swingAvailable, controlState: controlState };

    /* ══════════════════ Parte DOM ══════════════════ */

    var doc = root.document;
    var studio = null;       // il pannello di Studio
    var panels = [];         // tutti i pannelli montati (le scritte del pad arrivano dopo)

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

    // Manda al Pi (Studio): impostazioni cambiate di questa clip, o altro comando sulla clip.
    function send(url, extra) {
        var body = { channel: studio.channel, clip_id: studio.clip.id };
        Object.keys(extra || {}).forEach(function (k) { body[k] = extra[k]; });
        studio.opts.send(url, body);
    }

    // Riga di uno slider: nome, barra, valore (doppio tocco = valore di base), tutto su una riga alta fissa.
    // Il valore si vede mentre si trascina; al Pi va una sola modifica, al rilascio.
    function sliderRow(ui, parent, key, label) {
        var id = ui.idPrefix + key;
        var row = el('div', { class: 'st-dr-row' });
        row.appendChild(el('label', { class: 'st-dr-label', for: id }, label));
        var input = el('input', { type: 'range', class: 'st-dr-range', id: id, min: '0', max: '100', step: '1' });
        row.appendChild(input);
        var val = el('button', { type: 'button', class: 'st-dr-val', title: tx('drummer.reset') }, '');
        row.appendChild(val);
        parent.appendChild(row);
        input.addEventListener('input', function () { showSlider(ui, key, Number(input.value) / 100); });
        input.addEventListener('change', function () {
            var d = {};
            d[key] = Number(input.value) / 100;
            ui.change(d);
        });
        val.addEventListener('dblclick', function () {
            var d = {};
            d[key] = null;                       // il Pi rimette il valore di base (anche lo swing dello stile)
            ui.change(d);
        });
        ui.sliders[key] = { input: input, val: val, row: row };
    }

    function showSlider(ui, key, v) {
        var s = ui.sliders[key];
        s.input.style.setProperty('--p', percent(v) + '%');
        if (!s.off) s.val.textContent = percent(v) + '%';
    }

    // Titolo piccolo con icona; `cls` aggiunge la classe del riquadro.
    function heading(parent, icon, title) {
        var h = el('h4', { class: 'st-dr-sec-title' });
        h.appendChild(el('i', { class: 'fas ' + icon, 'aria-hidden': 'true' }));
        h.appendChild(doc.createTextNode(' ' + title));
        parent.appendChild(h);
        return h;
    }

    function section(parent, icon, title, cls) {
        var box = el('div', { class: 'st-dr-sec' + (cls ? ' ' + cls : '') });
        if (title) heading(box, icon, title);
        parent.appendChild(box);
        return box;
    }

    // ── chi suona: quattro schede fisse (l'ordine non cambia con lo stile: niente si sposta), stella sul batterista di base ──
    function buildCards(ui, parent) {
        var grid = el('div', { class: 'st-dr-cards', role: 'group', 'aria-label': tx('drummer.carattere') });
        CHARACTERS.forEach(function (c) {
            var info = characterInfo(c, tx);
            var card = el('button', { type: 'button', class: 'st-dr-card st-dr-card-' + c[0], 'aria-pressed': 'false' });
            card.appendChild(el('span', { class: 'st-dr-avatar', 'aria-hidden': 'true' }, info.name.charAt(0)));
            var text = el('span', { class: 'st-dr-card-text' });
            text.appendChild(el('span', { class: 'st-dr-card-name' }, info.name));
            text.appendChild(el('span', { class: 'st-dr-card-char' }, info.character));
            card.appendChild(text);
            // Un nome di stile non va a capo a meta' (Hip hop): spazi non separabili dentro i nomi.
            card.appendChild(el('span', { class: 'st-dr-card-styles' }, info.styles.map(function (n) { return n.replace(/ /g, ' '); }).join(' · ')));
            var star = el('i', { class: 'fas fa-star st-dr-card-base', title: tx('drummer.di_base') });
            card.appendChild(star);
            card.addEventListener('click', function () {
                if (card.getAttribute('aria-pressed') !== 'true') ui.change({ drummer: c[0] });
            });
            grid.appendChild(card);
            ui.cards[c[0]] = { card: card, star: star, info: info };
        });
        parent.appendChild(grid);
    }

    // ── andatura: metà, al tempo, doppio ──
    function buildPace(ui, parent) {
        heading(parent, 'fa-gauge-high', tx('drummer.andatura'));
        var group = el('div', { class: 'st-dr-pace', role: 'group', 'aria-label': tx('drummer.andatura') });
        PACES.forEach(function (p) {
            var btn = el('button', { type: 'button', class: 'st-dr-pace-btn', 'aria-pressed': 'false',
                title: tx(p[2]), 'aria-label': tx(p[2]) }, p[1]);
            btn.addEventListener('click', function () {
                if (btn.getAttribute('aria-pressed') !== 'true') ui.change({ pace: p[0] });
            });
            group.appendChild(btn);
            ui.paces[p[0]] = btn;
        });
        parent.appendChild(group);
    }

    // Segui: quale traccia ascolta il batterista (solo Studio). Sta col pad perche' cambia cosa suona quanto il pad stesso.
    function buildFollow(ui, wrap) {
        var follow = el('label', { class: 'st-dr-follow', title: tx('drummer.spiega_segui') });
        var followName = el('span', { class: 'st-dr-follow-name' });
        followName.appendChild(el('i', { class: 'fas fa-route', 'aria-hidden': 'true' }));
        followName.appendChild(el('span', {}, tx('drummer.segui')));
        follow.appendChild(followName);
        ui.follow = el('select', { class: 'ms-select' });
        [['auto', tx('drummer.segui_tutte')], ['none', tx('drummer.segui_nessuna')]].forEach(function (o) {
            ui.follow.appendChild(el('option', { value: o[0] }, o[1]));
        });
        ui.followKey = '';
        follow.appendChild(ui.follow);
        wrap.appendChild(follow);
    }

    // ── pad semplice/complesso x piano/forte ──
    function buildPad(ui, parent, withFollow) {
        var wrap = el('div', { class: 'st-dr-padwrap' });
        var pad = el('div', { class: 'st-dr-pad', role: 'slider', tabindex: '0', 'aria-label': tx('drummer.pad') });
        [['top', 'drummer.forte'], ['bottom', 'drummer.piano'], ['left', 'drummer.semplice'], ['right', 'drummer.complesso']].forEach(function (a) {
            pad.appendChild(el('span', { class: 'st-dr-axis st-dr-axis-' + a[0], 'aria-hidden': 'true' }, tx(a[1])));
        });
        var gx = el('span', { class: 'st-dr-guide st-dr-guide-x', 'aria-hidden': 'true' });
        var gy = el('span', { class: 'st-dr-guide st-dr-guide-y', 'aria-hidden': 'true' });
        var puck = el('span', { class: 'st-dr-puck', 'aria-hidden': 'true' });
        // I punti: una griglia RUNGS x LOUD_STEPS, ognuno al centro della sua casella.
        var stops = [];
        for (var j = 0; j < LOUD_STEPS; j++) {
            for (var i = 0; i < RUNGS; i++) {
                var stop = el('span', { class: 'st-dr-stop', 'aria-hidden': 'true' });
                stop.style.left = ((i + 0.5) / RUNGS * 100) + '%';
                stop.style.top = ((1 - (j + 0.5) / LOUD_STEPS) * 100) + '%';
                stop.dataset.x = String(i);
                stop.dataset.y = String(j);
                pad.appendChild(stop);
                stops.push(stop);
            }
        }
        pad.appendChild(gx);
        pad.appendChild(gy);
        pad.appendChild(puck);
        wrap.appendChild(pad);
        // Cosa suona il punto scelto, in parole: si accende quando cambia.
        var caption = el('div', { class: 'st-dr-caption', role: 'status', 'aria-live': 'polite' });
        var capCx = el('span', { class: 'st-dr-cap-cx' }), capLd = el('span', { class: 'st-dr-cap-ld' });
        caption.appendChild(capCx);
        caption.appendChild(capLd);
        wrap.appendChild(caption);
        // Lettura: due riquadri numerici; doppio tocco = valori di base.
        var read = el('button', { type: 'button', class: 'st-dr-padread', title: tx('drummer.reset') });
        var nums = {};
        [['x', 'drummer.complessita'], ['y', 'drummer.forza']].forEach(function (a) {
            var stat = el('span', { class: 'st-dr-stat' });
            stat.appendChild(el('span', { class: 'st-dr-stat-name' }, tx(a[1])));
            nums[a[0]] = el('span', { class: 'st-dr-stat-num' }, '');
            stat.appendChild(nums[a[0]]);
            read.appendChild(stat);
        });
        wrap.appendChild(read);
        if (withFollow) buildFollow(ui, wrap);
        parent.appendChild(wrap);
        ui.pad = { el: pad, puck: puck, gx: gx, gy: gy, stops: stops, read: read, nums: nums, drag: null, value: null,
            caption: caption, capCx: capCx, capLd: capLd, key: null };
        loadPadInfo();

        function at(e) {
            var r = pad.getBoundingClientRect();
            return padValue(e.clientX - r.left, e.clientY - r.top, r.width, r.height);
        }
        function commit(v) {
            var cur = ui.settings();
            if (!cur || (cur[PAD.x] === v[PAD.x] && cur[PAD.y] === v[PAD.y])) return;
            ui.change(v);
        }
        function grab(pt) {
            pad.focus({ preventScroll: true });
            try { pad.setPointerCapture(pt.pointerId); } catch (_e) { /* tocco secco: puntatore gia' rilasciato */ }
            ui.pad.drag = pt.pointerId;
            showPad(ui, at(pt));
        }
        // Al dito il pad non decide subito (touch_gesture.js): trascinare in orizzontale o tenere fermo un attimo lo
        // prende, partire in verticale fa scorrere il pannello senza toccare il valore.
        var touch = root.MatSynth && root.MatSynth.touchGesture ? root.MatSynth.touchGesture.gate(pad, { axis: 'x', onGrab: grab }) : null;
        pad.addEventListener('pointerdown', function (e) {
            if (ui.pad.disabled || e.button > 0) return;
            if (touch && e.pointerType === 'touch') { touch.down(e); return; }
            e.preventDefault();
            grab(e);
        });
        pad.addEventListener('pointermove', function (e) { if (ui.pad.drag === e.pointerId) showPad(ui, at(e)); });
        pad.addEventListener('pointerup', function (e) {
            if (ui.pad.drag !== e.pointerId) return;
            ui.pad.drag = null;
            commit(at(e));
        });
        pad.addEventListener('pointercancel', function (e) {
            if (ui.pad.drag !== e.pointerId) return;
            ui.pad.drag = null;
            if (ui.settings()) showPad(ui, ui.settings());        // gesto annullato: si torna dov'era, nessuna modifica
        });
        // Tastiera: un punto alla volta. Le frecce non vanno alla timeline.
        pad.addEventListener('keydown', function (e) {
            var dx = { ArrowLeft: -1, ArrowRight: 1 }[e.key] || 0, dy = { ArrowDown: -1, ArrowUp: 1 }[e.key] || 0;
            if (!dx && !dy) return;
            e.preventDefault();
            e.stopPropagation();
            if (ui.pad.disabled || !ui.pad.value) return;
            var v = {};
            v[PAD.x] = snapComplexity(ui.pad.value[PAD.x] + dx / (RUNGS - 1));
            v[PAD.y] = snapLoudness(ui.pad.value[PAD.y] + dy / (LOUD_STEPS - 1));
            showPad(ui, v);
            commit(v);
        });
        read.addEventListener('dblclick', function () {
            var v = {};
            v[PAD.x] = null;
            v[PAD.y] = null;
            ui.change(v);
        });
    }

    // Le scritte dei punti vengono dal Pi (drummer.pad_info), una volta sola; fino ad allora 'gradino n di 6'.
    var padInfo = null, padInfoAsked = false;
    function loadPadInfo() {
        var api = root.MatSynth && root.MatSynth.api;
        if (padInfoAsked || !api || !api.request) return;
        padInfoAsked = true;
        api.request('GET', '/api/daw/drummer/options').then(function (r) {
            if (r && r.ok && r.body && r.body.pad) {
                padInfo = r.body.pad;
                panels.forEach(function (ui) { if (ui.settings() && ui.pad.drag === null) showPad(ui, ui.settings()); });
            } else {
                padInfoAsked = false;                       // si riprova alla prossima apertura
            }
        });
    }

    function showPad(ui, v) {
        var p = ui.pad;
        var value = {};
        value[PAD.x] = snapComplexity(Number(v[PAD.x]) || 0);
        value[PAD.y] = snapLoudness(v[PAD.y] === undefined || v[PAD.y] === null ? 0.5 : Number(v[PAD.y]));
        p.value = value;
        var d = ui.settings() || {};
        var i18n = root.MatSynth && root.MatSynth.i18n;
        var lab = padLabels(padInfo, d.style, d.drummer, ui.bpb, value, tx, i18n && i18n.has);
        var left = (lab.rung + 0.5) / RUNGS * 100, top = (1 - (lab.level + 0.5) / LOUD_STEPS) * 100;
        p.puck.style.left = left + '%';
        p.puck.style.top = top + '%';
        p.gx.style.left = left + '%';
        p.gy.style.top = top + '%';
        p.stops.forEach(function (item) {
            var x = Number(item.dataset.x), y = Number(item.dataset.y);
            item.classList.toggle('is-active', x === lab.rung && y === lab.level);
            item.classList.toggle('is-line', (x === lab.rung) !== (y === lab.level));
        });
        p.nums.x.textContent = (lab.rung + 1) + '/' + RUNGS;
        p.nums.y.textContent = LOUD_NAMES[lab.level];
        p.capCx.textContent = lab.complexity;
        p.capLd.textContent = lab.loudness;
        // Cambio di punto (o di stile e batterista): il pad e la scritta si accendono, cosi' si vede che e' cambiato.
        var key = [d.style, d.drummer, lab.rung, lab.level].join('|');
        if (p.key !== null && p.key !== key) {
            [p.el, p.caption].forEach(function (node) {
                node.classList.remove('is-changed');
                void node.offsetWidth;                      // riparte l'animazione anche se era gia' accesa
                node.classList.add('is-changed');
            });
        }
        p.key = key;
        var text = tx('drummer.punto', { complessita: lab.complexity, forza: lab.loudness });
        p.read.setAttribute('aria-label', text);
        p.el.setAttribute('aria-valuetext', text);
    }

    // ── pezzi del kit: tasselli con spia ──
    function buildKit(ui, parent) {
        var kitSec = section(parent, 'fa-drum', tx('drummer.pezzi'));
        var kit = el('div', { class: 'st-dr-kit', role: 'group', 'aria-label': tx('drummer.pezzi') });
        KIT.forEach(function (k) {
            var chip = el('button', { type: 'button', class: 'st-dr-chip', 'aria-pressed': 'true' });
            chip.appendChild(el('i', { class: 'fas ' + k[2], 'aria-hidden': 'true' }));
            chip.appendChild(el('span', { class: 'st-dr-chip-name' }, tx(k[1])));
            chip.appendChild(el('span', { class: 'st-dr-led', 'aria-hidden': 'true' }));
            chip.addEventListener('click', function () {
                var d = {};
                d[k[0]] = chip.getAttribute('aria-pressed') !== 'true';
                ui.change({ kit: d });
            });
            kit.appendChild(chip);
            ui.kit[k[0]] = chip;
        });
        kitSec.appendChild(kit);
    }

    // ── dinamica e, in un riquadro che si apre, i volumi dei pezzi ──
    function buildMix(ui, parent, title) {
        var sec = section(parent, 'fa-layer-group', title, 'st-dr-panel');
        TRACK_SLIDERS.forEach(function (s) { sliderRow(ui, sec, s[0], tx(s[1])); });
        var volumes = el('details', { class: 'st-dr-more st-dr-volumes' });
        var volSum = el('summary', {});
        volSum.appendChild(el('i', { class: 'fas fa-sliders-h', 'aria-hidden': 'true' }));
        volSum.appendChild(el('span', {}, tx('drummer.volumi_kit')));
        volumes.appendChild(volSum);
        var volBody = el('div', { class: 'st-dr-more-body' });
        VOLUME_SLIDERS.forEach(function (s) { sliderRow(ui, volBody, s[0], tx(s[1])); });
        volumes.appendChild(volBody);
        sec.appendChild(volumes);
    }

    function buildFeel(ui, parent) {
        var feel = section(parent, 'fa-sliders', tx('drummer.tocco'), 'st-dr-panel');
        SLIDERS.forEach(function (s) { sliderRow(ui, feel, s[0], tx(s[1])); });
    }

    // Mostra le impostazioni `d` sui comandi comuni (andatura, schede, pad, slider, kit).
    function paint(ui, d) {
        PACES.forEach(function (p) { ui.paces[p[0]].setAttribute('aria-pressed', String((d.pace || 'normal') === p[0])); });
        // Chi suona: scheda scelta accesa, stella sul batterista di base dello stile (spazio sempre riservato).
        var base = baseDrummer(d.style);
        CHARACTERS.forEach(function (c) {
            var card = ui.cards[c[0]];
            card.card.setAttribute('aria-pressed', String(d.drummer === c[0]));
            card.card.classList.toggle('is-base', base === c[0]);
            card.card.setAttribute('aria-label', card.info.name + ', ' + card.info.character + (base === c[0] ? ' — ' + tx('drummer.di_base') : ''));
        });
        if (ui.pad.drag === null) showPad(ui, d);             // durante il trascinamento comanda il dito
        var noSwing = !swingAvailable(d.style);
        SLIDERS.concat(TRACK_SLIDERS, VOLUME_SLIDERS).forEach(function (s) {
            var sl = ui.sliders[s[0]];
            sl.off = s[0] === 'swing' && noSwing;
            if (doc.activeElement !== sl.input) {
                setValue(sl.input, percent(d[s[0]]));
                showSlider(ui, s[0], d[s[0]]);
            }
            if (sl.off) sl.val.textContent = '—';
            sl.row.classList.toggle('is-off', sl.off);
            sl.row.title = sl.off ? tx('drummer.swing_terzine') : '';
        });
        KIT.forEach(function (k) {
            ui.kit[k[0]].setAttribute('aria-pressed', String(!d.kit || d.kit[k[0]] !== false));
        });
    }

    // Lo stesso pannello fuori da una clip (pagina Band): andatura, batteristi, pad, tocco, kit, dinamica e volumi.
    // opts: {onChange(patch), idPrefix, mixTitle}. Una chiave a null = torna al valore di base.
    function mountShared(host, opts) {
        var box = el('div', { class: 'st-drums st-drums-shared' });
        var ui = { box: box, sliders: {}, kit: {}, cards: {}, paces: {}, data: null, bpb: 4,
            idPrefix: opts.idPrefix || 'sh-dr-', change: opts.onChange,
            settings: function () { return ui.data; } };
        var colA = el('div', { class: 'st-dr-col' }), colB = el('div', { class: 'st-dr-col' });
        var who = el('div', { class: 'st-dr-who' });
        buildPace(ui, who);
        heading(who, 'fa-user', tx('drummer.carattere'));
        buildCards(ui, who);
        colA.appendChild(who);
        buildPad(ui, colA, false);
        buildFeel(ui, colB);
        buildKit(ui, colB);
        buildMix(ui, colB, opts.mixTitle || tx('drummer.volumi_kit'));
        box.appendChild(colA);
        box.appendChild(colB);
        host.appendChild(box);
        panels.push(ui);
        return {
            el: box,
            update: function (settings, barBeats) {
                if (!settings) return;
                ui.data = settings;
                ui.bpb = barBeats;
                paint(ui, settings);
            }
        };
    }

    function mount(host, opts) {
        var box = el('div', { class: 'st-drums' });
        var ui = { host: host, opts: opts, box: box, sliders: {}, kit: {}, cards: {}, paces: {}, controls: [], clip: null, channel: null,
            idPrefix: 'st-dr-',
            change: function (drums) { send('/api/daw/drummer/clip', { drums: drums }); },
            settings: function () { return ui.clip && ui.clip.drums; } };
        if (studio) panels.splice(panels.indexOf(studio), 1);
        studio = ui;
        panels.push(ui);
        var head = el('div', { class: 'st-dr-head' });
        head.appendChild(el('span', { class: 'st-dr-head-icon', 'aria-hidden': 'true' })).appendChild(el('i', { class: 'fas fa-drum' }));
        head.appendChild(el('h3', { class: 'ms-card-title' }, tx('drummer.titolo')));
        // Blocca: le note della clip restano queste qualunque cosa cambi nel brano. In testata: decide cosa si puo' toccare sotto.
        var lock = el('button', { type: 'button', class: 'st-dr-lock', 'aria-pressed': 'false' });
        var lockIcon = el('i', { class: 'fas fa-lock-open', 'aria-hidden': 'true' });
        var lockText = el('span', { class: 'st-dr-lock-text' }, tx('drummer.blocca'));
        lock.appendChild(lockIcon);
        lock.appendChild(lockText);
        lock.addEventListener('click', function () { ui.change({ locked: lock.getAttribute('aria-pressed') !== 'true' }); });
        head.appendChild(lock);
        ui.lock = { btn: lock, icon: lockIcon, text: lockText };
        box.appendChild(head);
        // Metro che il batterista non sa suonare (drummer.drum_meter): le note restano, i comandi si fermano.
        ui.meterNote = el('p', { class: 'st-dr-meter-note', role: 'status' });
        ui.meterNote.hidden = true;
        box.appendChild(ui.meterNote);
        ui.lockNote = el('p', { class: 'st-dr-lock-note', role: 'status' }, tx('drummer.nota_bloccata'));
        ui.lockNote.hidden = true;
        box.appendChild(ui.lockNote);

        var who = el('div', { class: 'st-dr-who' });
        ui.style = select(who, tx('drummer.stile'), translated(STYLES));
        buildPace(ui, who);
        heading(who, 'fa-user', tx('drummer.carattere'));
        buildCards(ui, who);
        box.appendChild(who);

        buildPad(ui, box, true);
        buildFeel(ui, box);
        buildKit(ui, box);
        buildMix(ui, box, tx('drummer.tutta_traccia'));

        // Le scelte che si toccano di rado: chiuse, si aprono a richiesta.
        var more = el('details', { class: 'st-dr-more' });
        var sum = el('summary', {});
        sum.appendChild(el('i', { class: 'fas fa-route', 'aria-hidden': 'true' }));
        sum.appendChild(el('span', {}, tx('drummer.altro')));
        more.appendChild(sum);
        var moreBody = el('div', { class: 'st-dr-more-body' });
        ui.pickup = select(moreBody, tx('drummer.entrata'), PICKUPS.map(function (p) { return [p, pickupLabel(p)]; }));
        ui.intro = select(moreBody, tx('drummer.intro'), translated(INTROS));
        ui.ending = select(moreBody, tx('drummer.finale'), translated(ENDINGS));
        more.appendChild(moreBody);
        box.appendChild(more);

        var actions = el('div', { class: 'ms-actions st-dr-actions' });
        var again = el('button', { type: 'button', class: 'ms-btn st-dr-again' });
        again.appendChild(el('i', { class: 'fas fa-dice', 'aria-hidden': 'true' }));
        again.appendChild(doc.createTextNode(' ' + tx('drummer.variante')));
        again.addEventListener('click', function () { send('/api/daw/drummer/clip', { reroll: true }); });
        var convert = el('button', { type: 'button', class: 'ms-btn ms-btn-secondary' });
        convert.appendChild(el('i', { class: 'fas fa-music', 'aria-hidden': 'true' }));
        convert.appendChild(doc.createTextNode(' ' + tx('drummer.converti')));
        convert.addEventListener('click', function () { send('/api/daw/drummer/convert'); });
        ui.convert = convert;
        actions.appendChild(again);
        actions.appendChild(convert);
        box.appendChild(actions);

        ui.follow.addEventListener('change', function () { ui.change({ follow: followSetting(ui.follow.value) }); });
        ui.style.addEventListener('change', function () { ui.change({ style: ui.style.value }); });
        ui.intro.addEventListener('change', function () { ui.change({ intro: ui.intro.value }); });
        ui.ending.addEventListener('change', function () { ui.change({ ending: ui.ending.value }); });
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

    // `clip` null o senza `drums`: il pannello sparisce. `beatsPerMeasure` = battuta in quarti; `opts.meterNote`:
    // il metro del brano che il batterista non suona (testo da mostrare, comandi disattivati).
    function update(host, clip, channel, beatsPerMeasure, busy, opts) {
        var d = clip && clip.drums;
        host.hidden = !d;
        if (!d) return;
        if (!studio || studio.host !== host) mount(host, opts);
        var ui = studio;
        ui.clip = clip;
        ui.channel = channel;
        ui.bpb = beatsPerMeasure;
        ui.opts = opts || ui.opts;
        var meterNote = (opts && opts.meterNote) || '';
        ui.meterNote.hidden = !meterNote;
        ui.meterNote.textContent = meterNote;
        var canConvert = !busy;                               // Converti in MIDI resta possibile in ogni metro
        busy = busy || !!meterNote;
        var playing = !!(opts && opts.playing);
        var can = controlState(d, busy, playing);
        ui.lock.btn.setAttribute('aria-pressed', String(can.locked));
        ui.lock.icon.className = 'fas ' + (can.locked ? 'fa-lock' : 'fa-lock-open');
        ui.lock.text.textContent = tx(can.locked ? 'drummer.bloccata' : 'drummer.blocca');
        ui.lock.btn.title = tx(can.locked ? 'drummer.spiega_sblocca' : 'drummer.spiega_blocca');
        ui.lockNote.hidden = !can.locked || !!meterNote;
        ui.box.classList.toggle('is-locked', can.locked);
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
        setValue(ui.intro, d.intro);
        setValue(ui.ending, d.ending);
        ui.pad.disabled = !can.settings;
        ui.pad.el.setAttribute('aria-disabled', String(!can.settings));
        ui.pad.el.tabIndex = can.settings ? 0 : -1;
        paint(ui, d);
        var noSwing = !swingAvailable(d.style);
        var pickup = pickupOf(clip, beatsPerMeasure);
        if (!ui.pickup.querySelector('option[value="' + pickup + '"]')) ui.pickup.appendChild(el('option', { value: String(pickup) }, pickupLabel(pickup)));
        setValue(ui.pickup, pickup);
        ui.controls.forEach(function (c) { c.disabled = !can.settings; });
        ui.lock.btn.disabled = !can.lock;
        ui.sliders.swing.input.disabled = !can.settings || noSwing;
        ui.sliders.swing.val.disabled = !can.settings || noSwing;
        // In Play si sentono subito le impostazioni; entrata e conversione cambiano la clip, quindi no.
        var hint = playing ? tx('drummer.ferma_il_play') : '';
        ui.pickup.disabled = !can.pickup;
        ui.convert.disabled = !canConvert || playing;
        ui.pickup.title = hint;
        ui.convert.title = hint;
    }

    api.update = update;
    api.mountShared = mountShared;
    return api;
});
