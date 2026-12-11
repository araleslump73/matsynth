/* MatSynth - epiano_panel.js
 * Pannello del piano elettrico (epianod, mda ePiano) in fondo a Suona, come la console dell'organo, con l'aspetto
 * dei piani elettrici da palco anni '70 (live.css .ep).
 * Lo stato e' uno solo (un solo strumento) e sta sul server: GET/POST /api/epiano, evento `epiano_changed`.
 * I comandi sono quelli di epiano_params.py: nove manopole 0..127 e i cinque preset di mda ePiano. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.epianoPanel = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    var DEFAULT_MID = 64;                          // tremolo: 64 = nessuna modulazione
    // gruppi di manopole: [nome comando, ...]
    var GROUPS = [['tono', ['decay', 'release', 'hardness', 'treble']],
        ['mod', ['tremolo', 'rate']],
        ['carattere', ['touch', 'width', 'drive']]];
    var DEFAULTS = { decay: 64, release: 64, hardness: 64, treble: 64, tremolo: 64, rate: 83, touch: 32, width: 64, drive: 0 };

    function pct(v) { return Math.round(v * 100 / 127) + '%'; }

    // Testo sotto la manopola. Il tremolo e' bipolare: a sinistra l'autopan, a destra il tremolo.
    function knobText(name, v) {
        v = Number(v) || 0;
        if (name === 'tremolo') {
            var d = Math.round((v - DEFAULT_MID) * 100 / 63);
            if (d === 0) return tx('epiano.spento');
            return (d < 0 ? tx('epiano.autopan') + ' ' + (-d) : tx('epiano.tremolo') + ' ' + d) + '%';
        }
        if (name === 'rate') {
            var hz = Math.exp(6.22 * v / 127 - 2.61);       // come mdaEPiano::update
            return (hz < 10 ? hz.toFixed(1) : String(Math.round(hz))).replace('.', ',') + ' Hz';
        }
        return pct(v);
    }

    var PRESET_KEYS = { 'default': 'epiano.preset_default', bright: 'epiano.preset_bright', mellow: 'epiano.preset_mellow',
        autopan: 'epiano.preset_autopan', tremolo: 'epiano.preset_tremolo' };
    var GROUP_KEYS = { tono: 'epiano.g_tono', mod: 'epiano.g_mod', carattere: 'epiano.g_carattere' };
    var CONTROL_KEYS = { decay: 'epiano.c_decay', release: 'epiano.c_release', hardness: 'epiano.c_hardness', treble: 'epiano.c_treble',
        tremolo: 'epiano.c_tremolo', rate: 'epiano.c_rate', touch: 'epiano.c_touch', width: 'epiano.c_width', drive: 'epiano.c_drive' };

    function presetLabel(p) { return PRESET_KEYS[p.id] ? tx(PRESET_KEYS[p.id]) : String(p.name || p.id); }

    /* ══════════════════ DOM ══════════════════ */

    var uid = 0;

    // opts: {api, createKnob, createCoalescer, say, errorText} -> {destroy}
    function mountConsole(host, opts) {
        var d = root.document, api = opts.api, me = 'epiano' + (++uid), dead = false;
        var values = Object.assign({}, DEFAULTS), presets = [], current = null;
        var dragging = {}, knobs = {}, presetBtns = {};
        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        var box = el('div', 'ep');
        host.appendChild(box);
        // listello col nome e spia, poi il pannello serigrafato, sotto il feltro: come i piani elettrici anni '70
        var rail = el('div', 'ep-rail');
        rail.appendChild(el('span', 'ep-logo', 'MatSynth'));
        rail.appendChild(el('span', 'ep-model', 'Electric Piano'));
        rail.appendChild(el('span', 'ep-lamp'));
        Array.prototype.forEach.call(rail.children, function (c) { c.setAttribute('aria-hidden', 'true'); });
        box.appendChild(rail);
        var face = el('div', 'ep-face');
        box.appendChild(face);

        function paint() {
            Object.keys(knobs).forEach(function (k) { if (!dragging[k]) knobs[k].set(values[k]); });
            Object.keys(presetBtns).forEach(function (id) { presetBtns[id].setAttribute('aria-pressed', id === current ? 'true' : 'false'); });
        }
        function take(body) {
            if (!body) return;
            if (body.values) Object.keys(body.values).forEach(function (k) { if (k in values) values[k] = body.values[k]; });
            if ('preset' in body) current = body.preset;
            if (body.presets) { presets = body.presets; drawPresets(); }
            paint();
        }
        function fail(r) { if (!dead && opts.say) opts.say(opts.errorText(r), 'error'); }

        var coal = opts.createCoalescer(function (name, value) {
            var changes = {};
            changes[name] = value;
            api.request('POST', '/api/epiano', { changes: changes, origin: me }).then(function (r) {
                if (!r.ok) fail(r); else if (!dead && r.body) { current = r.body.preset; paint(); }
            });
        }, 40);

        var presetRow = el('div', 'ep-presets');
        presetRow.setAttribute('role', 'group');
        presetRow.setAttribute('aria-label', tx('epiano.suono'));
        face.appendChild(presetRow);
        function drawPresets() {
            presetRow.textContent = '';
            presetBtns = {};
            presets.forEach(function (p) {
                var b = el('button', 'ep-preset', presetLabel(p));
                b.type = 'button';
                b.addEventListener('click', function () {
                    api.request('POST', '/api/epiano', { preset: p.id, origin: me }).then(function (r) {
                        if (!r.ok) fail(r); else take(r.body);
                    });
                });
                presetBtns[p.id] = b;
                if (!p.user) { presetRow.appendChild(b); return; }
                // i tuoi: con la x per cancellarli (solo i tuoi, quelli di fabbrica restano)
                var wrap = el('div', 'ep-pwrap');
                wrap.appendChild(b);
                var x = el('button', 'ep-pdel', '×');
                x.type = 'button';
                x.setAttribute('aria-label', tx('epiano.cancella') + ': ' + p.name);
                x.title = tx('epiano.cancella');
                x.addEventListener('click', function () {
                    if (root.confirm && !root.confirm(tx('epiano.confirm_del') + ' ' + p.name + '?')) return;
                    api.request('DELETE', '/api/epiano/presets/' + encodeURIComponent(p.id)).then(function (r) {
                        if (!r.ok) fail(r); else take(r.body);
                    });
                });
                wrap.appendChild(x);
                presetRow.appendChild(wrap);
            });
        }

        // salva le manopole attuali come preset tuo, col nome scritto
        var saveRow = el('div', 'ep-save');
        var nameIn = el('input', 'ep-save-name');
        nameIn.type = 'text';
        nameIn.maxLength = 32;
        nameIn.placeholder = tx('epiano.nome_preset');
        nameIn.setAttribute('aria-label', tx('epiano.nome_preset'));
        var saveBtn = el('button', 'ep-save-btn', tx('epiano.salva'));
        saveBtn.type = 'button';
        function save() {
            var name = nameIn.value.trim();
            if (!name) { nameIn.focus(); return; }
            api.request('POST', '/api/epiano/presets', { name: name }).then(function (r) {
                if (!r.ok) { fail(r); return; }
                if (!dead) { nameIn.value = ''; take(r.body); }
            });
        }
        saveBtn.addEventListener('click', save);
        nameIn.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); save(); } });
        saveRow.appendChild(nameIn);
        saveRow.appendChild(saveBtn);
        face.appendChild(saveRow);

        var groupsEl = el('div', 'ep-groups');
        face.appendChild(groupsEl);
        GROUPS.forEach(function (g) {
            var grp = el('div', 'og-group ep-group');
            grp.appendChild(el('span', 'pp-kg-title', tx(GROUP_KEYS[g[0]])));
            var row = el('div', 'og-row og-row-knobs');
            grp.appendChild(row);
            g[1].forEach(function (name) {
                var label = tx(CONTROL_KEYS[name]);
                var k = opts.createKnob({ label: label, ariaLabel: label, min: 0, max: 127, def: DEFAULTS[name],
                    bipolar: name === 'tremolo', color: '#5fc4b8', size: 'lg',
                    format: function (v) { return knobText(name, v); },
                    onChange: function (v, final) {
                        values[name] = v;
                        current = null;
                        Object.keys(presetBtns).forEach(function (id) { presetBtns[id].setAttribute('aria-pressed', 'false'); });
                        coal.push(name, v, null, !!final);
                    },
                    onDrag: function (on) { dragging[name] = on; } });
                knobs[name] = k;
                row.appendChild(k.el);
            });
            groupsEl.appendChild(grp);
        });
        var felt = el('div', 'ep-felt');
        felt.setAttribute('aria-hidden', 'true');
        box.appendChild(felt);
        paint();

        // MIDI learn (cc_learn.js): quale controller della tastiera muove ogni comando
        var CL = root.MatSynth && root.MatSynth.ccLearn;
        var learn = CL ? CL.mount({ api: api, inst: 'epiano', host: box, bar: rail, switches: {},
            label: function (t) { return tx(CONTROL_KEYS[t]); }, say: opts.say, errorText: opts.errorText }) : null;
        if (learn) {
            Object.keys(knobs).forEach(function (k) { learn.bind(knobs[k].el, k); });
        }

        var unsub = api.on ? api.on('epiano_changed', function (m) {
            if (!m || !m.values || m.origin === me) return;
            Object.keys(m.values).forEach(function (k) { if (k in values) values[k] = m.values[k]; });
            current = null;
            api.request('GET', '/api/epiano').then(function (r) { if (r.ok && !dead) take(r.body); });
            paint();
        }) : function () {};
        // elenco dei preset cambiato (salvato o cancellato da un altro pannello, o da questo)
        var unsubPresets = api.on ? api.on('epiano_presets', function (m) { if (!dead) take(m); }) : function () {};
        api.request('GET', '/api/epiano').then(function (r) {
            if (!r.ok) { fail(r); return; }
            if (!dead) take(r.body);
        });

        return { destroy: function () { if (learn) learn.destroy(); dead = true; unsub(); unsubPresets(); coal.flush(); box.remove(); } };
    }

    return { knobText: knobText, presetLabel: presetLabel, mountConsole: mountConsole, GROUPS: GROUPS, DEFAULTS: DEFAULTS };
});
