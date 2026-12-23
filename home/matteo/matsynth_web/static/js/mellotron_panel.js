/* MatSynth - mellotron_panel.js
 * Pannello del Mellotron (mellotrond, lettore di nastri) nella scheda Suono della parte: mobile avorio anni '70 sullo
 * scheletro del piano elettrico (live.css .ep, qui .mt). In alto la finestra dei nastri, poi i preset, la piastra in
 * alluminio col selettore di pista A / A+B / B / B+C / C (continuo), TONO e PITCH, le tre piste con il loro nastro e
 * sotto le manopole e gli interruttori. Il volume e' quello della parte.
 * Lo stato e' uno solo e sta sul server: GET/POST /api/mellotron, eventi `mellotron_changed` e `mellotron_presets`.
 * I comandi sono quelli di mellotron_params.py. Non ci sono eventi delle note suonate dal Mellotron, quindi i nastri
 * si muovono piano finche' il motore e' acceso (solo transform/opacity, fermi con prefers-reduced-motion). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.mellotronPanel = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    var TRACKS = ['tape_a', 'tape_b', 'tape_c'];
    var STOPS = [[0, 'A'], [32, 'A+B'], [64, 'B'], [96, 'B+C'], [127, 'C']];
    var GROUPS = [['nastro', ['tone', 'pitch']],
        ['meccanica', ['attack', 'release', 'wow', 'age', 'click']],
        ['modi', ['dyn', 'loop', 'half', 'extend']]];
    var SWITCHES = { dyn: true, loop: true, half: true, extend: true };
    var DEFAULTS = { tape_a: 0, tape_b: 2, tape_c: 3, mix: 0, tone: 100, pitch: 64, attack: 0, release: 20,
        wow: 40, age: 30, click: 30, dyn: 0, loop: 0, half: 0, extend: 127 };
    // Nomi dei nastri (numero = valore del CC), usati finche' il server non manda i suoi (`tapes`)
    var TAPES = ['3 Violins MkII', 'Strings M400', 'Flute MkII', 'Choir M400', 'Cello M400', 'Brass MkII', 'GC3 Brass',
        'Woodwind M400', 'Violins M300 A', 'Violin M300 B'];

    function pct(v) { return Math.round(v * 100 / 127) + '%'; }
    // 64 = esatto, agli estremi 3 semitoni
    function pitchText(v) {
        var st = (v - 64) * 3 / (v > 64 ? 63 : 64);
        var s = Math.abs(st).toFixed(2).replace(/0$/, '').replace('.', ',');
        if (v === 64) return '0 st';
        return (st > 0 ? '+' : '−') + s + ' st';
    }
    function knobText(name, v) {
        v = Number(v) || 0;
        if (name === 'pitch') return pitchText(v);
        if (SWITCHES[name]) return v >= 64 ? tx('mellotron.acceso') : tx('mellotron.spento');
        return pct(v);
    }
    // Guadagno delle tre piste (potenza costante): 0 = solo A, 64 = solo B, 127 = solo C
    function mixGains(m) {
        var g = [0, 0, 0], i = m <= 64 ? 0 : 1;
        var f = i ? (m - 64) / 63 : m / 64;
        g[i] = f >= 1 ? 0 : Math.cos(f * Math.PI / 2);
        g[i + 1] = f <= 0 ? 0 : Math.sin(f * Math.PI / 2);
        return g;
    }
    // Posizione del selettore: nome della tacca, o le due piste con la loro parte in percento
    function mixText(m) {
        for (var i = 0; i < STOPS.length; i++) if (STOPS[i][0] === m) return STOPS[i][1];
        var low = m < 64, f = low ? m / 64 : (m - 64) / 63, b = Math.round(f * 100);
        return (low ? 'A ' : 'B ') + (100 - b) + ' · ' + (low ? 'B ' : 'C ') + b;
    }
    // Il cursore nativo lascia mezzo pomello ai bordi: stessa posizione per le scritte delle tacche
    function stopLeft(v) { return 'calc(22px + (100% - 44px) * ' + (v / 127).toFixed(4) + ')'; }

    var PRESET_KEYS = { violins: 'mellotron.preset_violins', flute: 'mellotron.preset_flute', choir: 'mellotron.preset_choir',
        stchoir: 'mellotron.preset_stchoir', brass: 'mellotron.preset_brass', worn: 'mellotron.preset_worn' };
    var GROUP_KEYS = { nastro: 'mellotron.g_nastro', meccanica: 'mellotron.g_meccanica', modi: 'mellotron.g_modi' };
    var CONTROL_KEYS = { tape_a: 'mellotron.c_tape_a', tape_b: 'mellotron.c_tape_b', tape_c: 'mellotron.c_tape_c',
        mix: 'mellotron.c_mix', tone: 'mellotron.c_tone', pitch: 'mellotron.c_pitch', attack: 'mellotron.c_attack',
        release: 'mellotron.c_release', wow: 'mellotron.c_wow', age: 'mellotron.c_age', click: 'mellotron.c_click',
        dyn: 'mellotron.c_dyn', loop: 'mellotron.c_loop', half: 'mellotron.c_half', extend: 'mellotron.c_extend' };

    function presetLabel(p) { return PRESET_KEYS[p.id] ? tx(PRESET_KEYS[p.id]) : String(p.name || p.id); }

    /* ══════════════════ DOM ══════════════════ */

    var uid = 0;

    // opts: {api, createKnob, createCoalescer, say, errorText} -> {destroy}
    function mountConsole(host, opts) {
        var d = root.document, api = opts.api, me = 'mellotron' + (++uid), dead = false;
        var values = Object.assign({}, DEFAULTS), presets = [], current = null;
        var dragging = {}, knobs = {}, presetBtns = {}, switches = {}, selects = {}, tracks = [], stopBtns = [];
        var tapes = TAPES.map(function (n, i) { return { id: i, name: n }; });
        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        function hidden(n) { n.setAttribute('aria-hidden', 'true'); return n; }
        var box = el('div', 'ep mt');
        host.appendChild(box);
        // testata del mobile: nome in corsivo e spia rossa
        var rail = el('div', 'ep-rail');
        rail.appendChild(hidden(el('span', 'ep-logo', 'Mellotron')));
        rail.appendChild(hidden(el('span', 'ep-model', 'Tape Replay')));
        rail.appendChild(hidden(el('span', 'ep-lamp')));
        box.appendChild(rail);
        var face = el('div', 'ep-face');
        box.appendChild(face);

        // finestra dei nastri: uno strato solo che scorre, le feritoie sono disegnate sopra
        var win = hidden(el('div', 'mt-window'));
        win.appendChild(el('div', 'mt-flow'));
        win.appendChild(el('div', 'mt-slots'));
        face.appendChild(win);

        function changed(name, v, final) {
            values[name] = v;
            current = null;
            Object.keys(presetBtns).forEach(function (id) { presetBtns[id].setAttribute('aria-pressed', 'false'); });
            coal.push(name, v, null, !!final);
        }
        function paintMix() {
            var g = mixGains(values.mix), text = mixText(values.mix);
            if (!dragging.mix) slider.value = String(values.mix);
            slider.setAttribute('aria-valuetext', text);
            mixOut.textContent = text;
            stopBtns.forEach(function (b, i) { b.setAttribute('aria-pressed', STOPS[i][0] === values.mix ? 'true' : 'false'); });
            tracks.forEach(function (t, i) {
                t.style.setProperty('--lvl', g[i].toFixed(3));
                t.classList.toggle('is-on', g[i] > 0.01);
            });
        }
        function paint() {
            Object.keys(knobs).forEach(function (k) { if (!dragging[k]) knobs[k].set(values[k]); });
            Object.keys(presetBtns).forEach(function (id) { presetBtns[id].setAttribute('aria-pressed', id === current ? 'true' : 'false'); });
            Object.keys(switches).forEach(function (k) { switches[k].setAttribute('aria-pressed', values[k] >= 64 ? 'true' : 'false'); });
            TRACKS.forEach(function (k) { selects[k].value = String(values[k]); });
            paintMix();
        }
        function drawTapes() {
            TRACKS.forEach(function (k) {
                selects[k].textContent = '';
                tapes.forEach(function (t, i) {
                    var o = el('option', '', String(t.name));
                    o.value = String(i);                       // il numero del nastro e' la posizione (valore del CC)
                    selects[k].appendChild(o);
                });
            });
        }
        function take(body) {
            if (!body) return;
            if (body.tapes && body.tapes.length) { tapes = body.tapes; drawTapes(); }
            if (body.values) Object.keys(body.values).forEach(function (k) { if (k in values) values[k] = body.values[k]; });
            if ('preset' in body) current = body.preset;
            if (body.presets) { presets = body.presets; drawPresets(); }
            paint();
        }
        function fail(r) { if (!dead && opts.say) opts.say(opts.errorText(r), 'error'); }
        function power(on) { box.classList.toggle('mt-on', !!on); }

        var coal = opts.createCoalescer(function (name, value) {
            var changes = {};
            changes[name] = value;
            api.request('POST', '/api/mellotron', { changes: changes, origin: me }).then(function (r) {
                if (!r.ok) fail(r); else if (!dead && r.body) { current = r.body.preset; paint(); }
            });
        }, 40);

        var presetRow = el('div', 'ep-presets');
        presetRow.setAttribute('role', 'group');
        presetRow.setAttribute('aria-label', tx('mellotron.suono'));
        face.appendChild(presetRow);
        function drawPresets() {
            presetRow.textContent = '';
            presetBtns = {};
            presets.forEach(function (p) {
                var b = el('button', 'ep-preset', presetLabel(p));
                b.type = 'button';
                b.addEventListener('click', function () {
                    api.request('POST', '/api/mellotron', { preset: p.id, origin: me }).then(function (r) {
                        if (!r.ok) fail(r); else if (!dead) take(r.body);
                    });
                });
                presetBtns[p.id] = b;
                if (!p.user) { presetRow.appendChild(b); return; }
                // i tuoi: con la x per cancellarli (solo i tuoi, quelli di fabbrica restano)
                var wrap = el('div', 'ep-pwrap');
                wrap.appendChild(b);
                var x = el('button', 'ep-pdel', '×');
                x.type = 'button';
                x.setAttribute('aria-label', tx('mellotron.cancella') + ': ' + p.name);
                x.title = tx('mellotron.cancella');
                x.addEventListener('click', function () {
                    if (root.confirm && !root.confirm(tx('mellotron.confirm_del') + ' ' + p.name + '?')) return;
                    api.request('DELETE', '/api/mellotron/presets/' + encodeURIComponent(p.id)).then(function (r) {
                        if (!r.ok) fail(r); else if (!dead) take(r.body);
                    });
                });
                wrap.appendChild(x);
                presetRow.appendChild(wrap);
            });
        }

        // salva i comandi attuali come preset tuo, col nome scritto
        var saveRow = el('div', 'ep-save');
        var nameIn = el('input', 'ep-save-name');
        nameIn.type = 'text';
        nameIn.maxLength = 32;
        nameIn.placeholder = tx('mellotron.nome_preset');
        nameIn.setAttribute('aria-label', tx('mellotron.nome_preset'));
        var saveBtn = el('button', 'ep-save-btn', tx('mellotron.salva'));
        saveBtn.type = 'button';
        function save() {
            var name = nameIn.value.trim();
            if (!name) { nameIn.focus(); return; }
            api.request('POST', '/api/mellotron/presets', { name: name }).then(function (r) {
                if (!r.ok) { fail(r); return; }
                if (!dead) { nameIn.value = ''; take(r.body); }
            });
        }
        saveBtn.addEventListener('click', save);
        nameIn.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); save(); } });
        saveRow.appendChild(nameIn);
        saveRow.appendChild(saveBtn);
        face.appendChild(saveRow);

        function makeKnob(name, row) {
            var label = tx(CONTROL_KEYS[name]);
            var k = opts.createKnob({ label: label, ariaLabel: label, min: 0, max: 127, def: DEFAULTS[name],
                bipolar: name === 'pitch', color: '#c8402f', size: 'lg',
                format: function (v) { return knobText(name, v); },
                onChange: function (v, final) { changed(name, v, final); },
                onDrag: function (on) { dragging[name] = on; } });
            k.el.classList.add('mt-k-' + name);
            knobs[name] = k;
            row.appendChild(k.el);
        }
        function section(cls, title, parent) {
            var s = el('div', cls);
            s.appendChild(el('span', 'mt-cap', title));
            parent.appendChild(s);
            return s;
        }

        // piastra in alluminio: selettore di pista, TONO e PITCH, le tre piste
        var deck = el('div', 'mt-deck');
        face.appendChild(deck);
        var sel = section('mt-sel', tx('mellotron.c_mix'), deck);
        var mixOut = hidden(el('span', 'mt-mixval'));
        sel.appendChild(mixOut);
        var slider = el('input', 'mt-slider');
        slider.type = 'range';
        slider.min = '0';
        slider.max = '127';
        slider.step = '1';
        slider.setAttribute('aria-label', tx('mellotron.c_mix'));
        slider.addEventListener('input', function () { dragging.mix = true; changed('mix', Number(slider.value), false); paintMix(); });
        slider.addEventListener('change', function () { dragging.mix = false; changed('mix', Number(slider.value), true); paintMix(); });
        var slideWrap = el('div', 'mt-slide');
        slideWrap.appendChild(slider);
        sel.appendChild(slideWrap);
        var stops = el('div', 'mt-stops');
        stops.setAttribute('role', 'group');
        stops.setAttribute('aria-label', tx('mellotron.c_mix'));
        STOPS.forEach(function (s) {
            var b = el('button', 'mt-stop', s[1]);
            b.type = 'button';
            b.style.left = stopLeft(s[0]);
            b.addEventListener('click', function () { dragging.mix = false; changed('mix', s[0], true); paintMix(); });
            stopBtns.push(b);
            stops.appendChild(b);
        });
        sel.appendChild(stops);

        var main = section('mt-main', tx(GROUP_KEYS.nastro), deck);
        var mainRow = el('div', 'mt-krow');
        main.appendChild(mainRow);
        GROUPS[0][1].forEach(function (name) { makeKnob(name, mainRow); });

        var trackRow = el('div', 'mt-tracks');
        deck.appendChild(trackRow);
        TRACKS.forEach(function (name, i) {
            var t = el('label', 'mt-track');
            t.appendChild(hidden(el('span', 'mt-glow')));
            t.appendChild(hidden(el('span', 'mt-letter', 'ABC'.charAt(i))));
            var s = el('select', 'mt-tape');
            s.setAttribute('aria-label', tx(CONTROL_KEYS[name]));
            s.addEventListener('change', function () { changed(name, Number(s.value), true); });
            selects[name] = s;
            t.appendChild(s);
            tracks.push(t);
            trackRow.appendChild(t);
        });
        drawTapes();

        // piastra nera: meccanica del nastro e interruttori
        var lower = el('div', 'mt-lower');
        face.appendChild(lower);
        var mech = section('mt-sec', tx(GROUP_KEYS.meccanica), lower);
        var mechRow = el('div', 'mt-krow');
        mech.appendChild(mechRow);
        GROUPS[1][1].forEach(function (name) { makeKnob(name, mechRow); });
        var modes = section('mt-sec', tx(GROUP_KEYS.modi), lower);
        var swRow = el('div', 'mt-switches');
        modes.appendChild(swRow);
        GROUPS[2][1].forEach(function (name) {
            var sw = el('button', 'ep-preset ep-switch', tx(CONTROL_KEYS[name]));
            sw.type = 'button';
            sw.addEventListener('click', function () {
                changed(name, values[name] >= 64 ? 0 : 127, true);
                paint();
            });
            switches[name] = sw;
            swRow.appendChild(sw);
        });
        paint();

        // MIDI learn (cc_learn.js): quale controller della tastiera muove ogni comando
        var CL = root.MatSynth && root.MatSynth.ccLearn;
        var learn = CL ? CL.mount({ api: api, inst: 'mellotron', host: box, bar: rail, switches: SWITCHES,
            label: function (t) { return tx(CONTROL_KEYS[t]); }, say: opts.say, errorText: opts.errorText }) : null;
        if (learn) {
            learn.bind(slideWrap, 'mix');
            tracks.forEach(function (t, i) { learn.bind(t, TRACKS[i]); });
            Object.keys(knobs).forEach(function (k) { learn.bind(knobs[k].el, k); });
            Object.keys(switches).forEach(function (k) { learn.bind(switches[k], k); });
        }

        var unsub = api.on ? api.on('mellotron_changed', function (m) {
            if (!m || !m.values || m.origin === me) return;
            Object.keys(m.values).forEach(function (k) { if (k in values) values[k] = m.values[k]; });
            current = null;
            api.request('GET', '/api/mellotron').then(function (r) { if (r.ok && !dead) take(r.body); });
            paint();
        }) : function () {};
        // elenco dei preset cambiato (salvato o cancellato da un altro pannello, o da questo)
        var unsubPresets = api.on ? api.on('mellotron_presets', function (m) { if (!dead) take(m); }) : function () {};
        var unsubEngine = api.on ? api.on('engine_status', function (m) {
            if (!dead && m && m.engine === 'mellotron') power(m.phase === 'ready');
        }) : function () {};
        api.request('GET', '/api/mellotron').then(function (r) {
            if (!r.ok) { fail(r); return; }
            if (!dead) { power(r.body && r.body.enabled !== false); take(r.body); }
        });

        return { destroy: function () {
            if (learn) learn.destroy();
            dead = true;
            unsub(); unsubPresets(); unsubEngine();
            coal.flush();
            box.remove();
        } };
    }

    return { knobText: knobText, pitchText: pitchText, mixGains: mixGains, mixText: mixText, presetLabel: presetLabel,
        mountConsole: mountConsole, GROUPS: GROUPS, TRACKS: TRACKS, STOPS: STOPS, DEFAULTS: DEFAULTS, TAPES: TAPES };
});
