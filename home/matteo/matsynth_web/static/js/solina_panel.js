/* MatSynth - solina_panel.js
 * Pannello della Solina (solinad, string machine) nella scheda Suono della parte, con lo stesso aspetto del piano
 * elettrico (live.css .ep) e i colori della Solina (.sl).
 * Lo stato e' uno solo e sta sul server: GET/POST /api/solina, eventi `solina_changed` e `solina_presets`.
 * I comandi sono quelli di solina_params.py: nove manopole 0..127 e i cinque preset di fabbrica. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.solinaPanel = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    var GROUPS = [['registri', ['violin', 'viola', 'cello', 'bass']],
        ['inviluppo', ['attack', 'release']],
        ['ensemble', ['ensemble', 'rate', 'depth']]];
    var DEFAULTS = { violin: 100, viola: 0, cello: 60, bass: 0, attack: 40, release: 50, ensemble: 127, rate: 64, depth: 80 };

    function pct(v) { return Math.round(v * 100 / 127) + '%'; }
    function secs(t) { return (t < 1 ? Math.round(t * 1000) + ' ms' : t.toFixed(1).replace('.', ',') + ' s'); }

    // Testo sotto la manopola: tempi veri per attacco e rilascio (come solinad), acceso/spento per l'ensemble.
    function knobText(name, v) {
        v = Number(v) || 0;
        if (name === 'attack') return secs(0.005 * Math.pow(300, v / 127));
        if (name === 'release') return secs(0.03 * Math.pow(100, v / 127));
        if (name === 'ensemble') return v >= 64 ? tx('solina.acceso') : tx('solina.spento');
        return pct(v);
    }

    var PRESET_KEYS = { strings: 'solina.preset_strings', violin: 'solina.preset_violin', viola: 'solina.preset_viola',
        cello: 'solina.preset_cello', full: 'solina.preset_full' };
    var GROUP_KEYS = { registri: 'solina.g_registri', inviluppo: 'solina.g_inviluppo', ensemble: 'solina.g_ensemble' };
    var CONTROL_KEYS = { violin: 'solina.c_violin', viola: 'solina.c_viola', cello: 'solina.c_cello', bass: 'solina.c_bass',
        attack: 'solina.c_attack', release: 'solina.c_release', ensemble: 'solina.c_ensemble', rate: 'solina.c_rate', depth: 'solina.c_depth' };

    function presetLabel(p) { return PRESET_KEYS[p.id] ? tx(PRESET_KEYS[p.id]) : String(p.name || p.id); }

    /* ══════════════════ DOM ══════════════════ */

    var uid = 0;

    // opts: {api, createKnob, createCoalescer, say, errorText} -> {destroy}
    function mountConsole(host, opts) {
        var d = root.document, api = opts.api, me = 'solina' + (++uid), dead = false;
        var values = Object.assign({}, DEFAULTS), presets = [], current = null;
        var dragging = {}, knobs = {}, presetBtns = {}, switches = {};
        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        var box = el('div', 'ep sl');
        host.appendChild(box);
        // listello col nome e spia, poi il pannello serigrafato, sotto il feltro: come i piani elettrici anni '70
        var rail = el('div', 'ep-rail');
        rail.appendChild(el('span', 'ep-logo', 'MatSynth'));
        rail.appendChild(el('span', 'ep-model', 'String Machine'));
        rail.appendChild(el('span', 'ep-lamp'));
        Array.prototype.forEach.call(rail.children, function (c) { c.setAttribute('aria-hidden', 'true'); });
        box.appendChild(rail);
        var face = el('div', 'ep-face');
        box.appendChild(face);

        function paint() {
            Object.keys(knobs).forEach(function (k) { if (!dragging[k]) knobs[k].set(values[k]); });
            Object.keys(presetBtns).forEach(function (id) { presetBtns[id].setAttribute('aria-pressed', id === current ? 'true' : 'false'); });
            Object.keys(switches).forEach(function (k) { switches[k].setAttribute('aria-pressed', values[k] >= 64 ? 'true' : 'false'); });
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
            api.request('POST', '/api/solina', { changes: changes, origin: me }).then(function (r) {
                if (!r.ok) fail(r); else if (!dead && r.body) { current = r.body.preset; paint(); }
            });
        }, 40);

        var presetRow = el('div', 'ep-presets');
        presetRow.setAttribute('role', 'group');
        presetRow.setAttribute('aria-label', tx('solina.suono'));
        face.appendChild(presetRow);
        function drawPresets() {
            presetRow.textContent = '';
            presetBtns = {};
            presets.forEach(function (p) {
                var b = el('button', 'ep-preset', presetLabel(p));
                b.type = 'button';
                b.addEventListener('click', function () {
                    api.request('POST', '/api/solina', { preset: p.id, origin: me }).then(function (r) {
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
                x.setAttribute('aria-label', tx('solina.cancella') + ': ' + p.name);
                x.title = tx('solina.cancella');
                x.addEventListener('click', function () {
                    if (root.confirm && !root.confirm(tx('solina.confirm_del') + ' ' + p.name + '?')) return;
                    api.request('DELETE', '/api/solina/presets/' + encodeURIComponent(p.id)).then(function (r) {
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
        nameIn.placeholder = tx('solina.nome_preset');
        nameIn.setAttribute('aria-label', tx('solina.nome_preset'));
        var saveBtn = el('button', 'ep-save-btn', tx('solina.salva'));
        saveBtn.type = 'button';
        function save() {
            var name = nameIn.value.trim();
            if (!name) { nameIn.focus(); return; }
            api.request('POST', '/api/solina/presets', { name: name }).then(function (r) {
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
                if (name === 'ensemble') {           // acceso/spento: un tasto con la spia, non una manopola
                    var sw = el('button', 'ep-preset ep-switch', label);
                    sw.type = 'button';
                    sw.addEventListener('click', function () {
                        values[name] = values[name] >= 64 ? 0 : 127;
                        current = null;
                        paint();
                        coal.push(name, values[name], null, true);
                    });
                    switches[name] = sw;
                    row.appendChild(sw);
                    return;
                }
                var k = opts.createKnob({ label: label, ariaLabel: label, min: 0, max: 127, def: DEFAULTS[name],
                    bipolar: false, color: '#5fc4b8', size: 'lg',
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
        var learn = CL ? CL.mount({ api: api, inst: 'solina', host: box, bar: rail, switches: { ensemble: true },
            label: function (t) { return tx(CONTROL_KEYS[t]); }, say: opts.say, errorText: opts.errorText }) : null;
        if (learn) {
            Object.keys(knobs).forEach(function (k) { learn.bind(knobs[k].el, k); });
            Object.keys(switches).forEach(function (k) { learn.bind(switches[k], k); });
        }

        var unsub = api.on ? api.on('solina_changed', function (m) {
            if (!m || !m.values || m.origin === me) return;
            Object.keys(m.values).forEach(function (k) { if (k in values) values[k] = m.values[k]; });
            current = null;
            api.request('GET', '/api/solina').then(function (r) { if (r.ok && !dead) take(r.body); });
            paint();
        }) : function () {};
        // elenco dei preset cambiato (salvato o cancellato da un altro pannello, o da questo)
        var unsubPresets = api.on ? api.on('solina_presets', function (m) { if (!dead) take(m); }) : function () {};
        api.request('GET', '/api/solina').then(function (r) {
            if (!r.ok) { fail(r); return; }
            if (!dead) take(r.body);
        });

        return { destroy: function () { if (learn) learn.destroy(); dead = true; unsub(); unsubPresets(); coal.flush(); box.remove(); } };
    }

    return { knobText: knobText, presetLabel: presetLabel, mountConsole: mountConsole, GROUPS: GROUPS, DEFAULTS: DEFAULTS };
});
