/* MatSynth - matdrum_panel.js
 * "Console batteria" della Matdrum (matdrumd, batteria a campioni) nella scheda Suono della parte: una scheda per pezzo
 * (cassa, rullante, charlie, tom, piatti, percussioni) piu' il bus; per ogni pezzo la catena EQ -> gate -> transient ->
 * compressore -> saturazione con interruttore, spia di attivita' e (gate, compressore) il misuratore di riduzione, piu'
 * volume, pan, riverbero, intonazione, muto e solo. In alto: kit, preset (tuoi e di fabbrica) e l'interruttore
 * Live / Statica con Applica e Annulla.
 * Lo stato e' uno solo e sta sul server: GET/POST /api/matdrum (albero parziale, liste `p` sempre intere), POST
 * /api/matdrum/mode, eventi `matdrum_changed` e `matdrum_presets`; i meter (`api.meter('matdrum')`, ~5 al secondo)
 * danno attivita', riduzione di guadagno e avanzamento di "Applica". Tutti i valori sono 0..1 come nel contratto
 * (docs/contracts.md, matdrum_params.py); le manopole lavorano in interi 0..1000 (SCALE). La curva dell'EQ e le
 * maniglie sono peq_editor.js (le stesse del Mixer). Parte pura in cima, esportata per i test in node. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.matdrumPanel = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    var IDENT = '#ff5a36';                                    // colore d'identita': pannello, tessera, icona, mappa
    var SCALE = 1000;                                         // manopola 0..1000 = valore 0..1
    var PIECES = ['kick', 'snare', 'hihat', 'toms', 'cymbals', 'perc'];
    var BUS = 'bus';
    var TARGETS = PIECES.concat([BUS]);
    var STAGE_ORDER = ['eq', 'gate', 'trans', 'comp', 'drive'];
    var STAGE_LEN = { eq: 18, gate: 5, trans: 2, comp: 6, drive: 6 };
    var BUS_STAGES = ['comp'];
    var BAKED = ['eq'];                                       // stadi che toccano i campioni (Statica): toccarli riporta in Live
    var DRIVE_TYPE = 3;                                       // posizione di `type` nei 6 valori del drive
    var DRIVE_MODELS = [['od', 0], ['ts', 0.25]];             // solo i modelli morbidi: overdrive e Tube Screamer
    var VOL_ZERO = 60 / 66;                                   // 0 dB (matdrum_params.VOL_ZERO_DB)
    var GR_FULL_DB = 24;                                      // riduzione che riempie il misuratore

    // Manopole di ogni stadio: [nome, indice nei `p`]. Ordine = quello visivo.
    var KNOBS = {
        gate: [['thresh', 0], ['attack', 1], ['hold', 2], ['release', 3], ['range', 4]],
        trans: [['attack', 0], ['sustain', 1]],
        comp: [['thresh', 0], ['ratio', 1], ['attack', 2], ['release', 3], ['makeup', 4], ['blend', 5]],
        drive: [['gain', 0], ['tone', 1], ['level', 2], ['bass', 4], ['mid', 5]]
    };
    var GROUPS = [['eq', ['eq']], ['dynamics', ['gate', 'trans', 'comp']], ['color', ['drive']]];

    function c01(v) { v = Number(v); return v !== v ? 0 : Math.max(0, Math.min(1, v)); }
    function num(x, d) {
        var f = Math.pow(10, d), r = Math.round(x * f) / f;
        return (r === 0 ? 0 : r).toFixed(d).replace('.', ',');
    }
    function signed(x, d) { var s = num(x, d); return (x > 0 && s !== num(0, d) ? '+' : '') + s; }
    function pct(v) { return Math.round(c01(v) * 100) + '%'; }
    function ms(x) { return x >= 1000 ? num(x / 1000, 1) + ' s' : x < 10 ? num(x, 1) + ' ms' : Math.round(x) + ' ms'; }
    function hz(x) { return x >= 1000 ? num(x / 1000, 1) + ' kHz' : Math.round(x) + ' Hz'; }
    function lg(v, lo, hi) { return lo * Math.pow(hi / lo, v); }

    // Parametri in unita' vere (stesse formule di matdrum_params.py e di i file .h di mateq)
    function dbOfVol(v) { return v <= 0 ? null : v * 66 - 60; }

    // Testo sotto la manopola. `stage` = gate|trans|comp|drive|mix; `name` = nome del comando; v = 0..1.
    function knobText(stage, name, v) {
        v = c01(v);
        var key = stage + '.' + name;
        switch (key) {
            case 'gate.thresh': return num(-80 + 60 * v, 0) + ' dB';
            case 'gate.attack': return ms(lg(v, 0.1, 20));
            case 'gate.hold': return ms(300 * v);
            case 'gate.release': return ms(lg(v, 5, 800));
            case 'gate.range': return num(80 * v, 0) + ' dB';
            case 'trans.attack': case 'trans.sustain': return signed((v - 0.5) * 30, 1) + ' dB';
            case 'comp.thresh': return num(-50 + 50 * v, 0) + ' dB';
            case 'comp.ratio': return num(1 + 19 * v * v, 1) + ':1';
            case 'comp.attack': return ms(Math.pow(80, v));
            case 'comp.release': return ms(lg(v, 30, 800));
            case 'comp.makeup': return signed(24 * v, 1) + ' dB';
            case 'comp.blend': return pct(v);
            case 'drive.gain': case 'drive.level': return pct(v);
            case 'drive.tone': return hz(lg(v, 1200, 8000));
            case 'drive.bass': return signed((v - 0.5) * 200, 0) + '%';
            case 'drive.mid': return signed((v - 0.5) * 16, 1) + ' dB';
            case 'mix.vol': { var db = dbOfVol(v); return db === null ? '-inf dB' : signed(db, 1) + ' dB'; }
            case 'mix.pan': return Math.abs(v - 0.5) < 0.01 ? 'C' : (v < 0.5 ? 'L' : 'R') + Math.round(Math.abs(v - 0.5) * 200);
            case 'mix.send': return pct(v);
            case 'mix.tune': return signed((v - 0.5) * 24, 1) + ' st';
            default: return pct(v);
        }
    }

    // Valori iniziali dei parametri (come matdrum_params.STAGE_DEFAULTS), per il doppio tocco e per i test.
    var EQ_FLAT = [0, 0.4628, 0.25, 0.2311, 0.5, 0.3333, 0.5, 0.4659, 0.5, 0.4, 0.5, 0.699, 0.5, 0.4, 0.75, 0.8004, 0.5, 0.3333];
    var STAGE_DEFAULTS = {
        eq: EQ_FLAT,
        gate: [0.5, 0.3, 50 / 300, 0.4, 0.5],
        trans: [0.5, 0.5],
        comp: [32 / 50, Math.sqrt(2 / 19), Math.log(15) / Math.log(80), Math.log(200 / 30) / Math.log(800 / 30), 0, 1],
        drive: [0.4, 0.5, 0.5, 0, 0.5, 0.5]
    };
    var MIX_DEFAULTS = { vol: VOL_ZERO, pan: 0.5, send: 0, tune: 0.5 };

    function stageDefault(stage) { return { on: false, p: STAGE_DEFAULTS[stage].slice() }; }
    function pieceDefaults() {
        var o = {};
        STAGE_ORDER.forEach(function (s) { o[s] = stageDefault(s); });
        o.vol = MIX_DEFAULTS.vol; o.pan = MIX_DEFAULTS.pan; o.send = MIX_DEFAULTS.send; o.tune = MIX_DEFAULTS.tune;
        o.mute = false; o.solo = false;
        return o;
    }
    function defaults() {
        var pieces = {};
        PIECES.forEach(function (n) { pieces[n] = pieceDefaults(); });
        return { kit: 0, mode: 'live', pieces: pieces, bus: { comp: stageDefault('comp') } };
    }
    function defaultOf(stage, idx) { return STAGE_DEFAULTS[stage][idx]; }

    function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }
    // Unisce `src` dentro `dst` (alberi con la stessa forma): le liste si sostituiscono intere, come vuole il server.
    function mergeTree(dst, src) {
        if (!isObj(src)) return dst;
        Object.keys(src).forEach(function (k) {
            var v = src[k];
            if (isObj(v)) { if (!isObj(dst[k])) dst[k] = {}; mergeTree(dst[k], v); }
            else dst[k] = Array.isArray(v) ? v.slice() : v;
        });
        return dst;
    }

    // Albero parziale per un cambio: target = pezzo o 'bus'; `node` = {on?, p?} per uno stadio, o valori del mixer.
    function stageChange(target, stage, node) {
        var leaf = {};
        leaf[stage] = node;
        return target === BUS ? { bus: leaf } : { pieces: pieceTree(target, leaf) };
    }
    function pieceTree(target, node) { var o = {}; o[target] = node; return o; }
    function mixChange(target, key, value) {
        var leaf = {};
        leaf[key] = value;
        return { pieces: pieceTree(target, leaf) };
    }
    // Il daemon torna in Live se si tocca EQ o intonazione di un pezzo: l'interfaccia lo rispecchia subito.
    function touchesBaked(changes) {
        var pcs = changes && changes.pieces;
        if (!isObj(pcs)) return false;
        return Object.keys(pcs).some(function (n) {
            var node = pcs[n];
            return isObj(node) && ('tune' in node || BAKED.some(function (s) { return s in node; }));
        });
    }
    // Stato locale dopo un cambio (stessa regola del server: la Statica chiesta insieme resta, altrimenti Live).
    function applyLocal(state, changes) {
        var before = state.mode;
        mergeTree(state, changes);
        if (touchesBaked(changes) && !('mode' in changes)) state.mode = 'live';
        return before !== state.mode;
    }

    // Meter del daemon -> forma sicura per il disegno, o null se spento/non valido.
    function meterView(m) {
        if (!isObj(m) || !Array.isArray(m.pieces)) return null;
        var pcs = PIECES.map(function (_n, i) {
            var p = isObj(m.pieces[i]) ? m.pieces[i] : {};
            return { act: c01(p.act), gate: Math.min(0, Number(p.gate) || 0), comp: Math.min(0, Number(p.comp) || 0) };
        });
        var bus = isObj(m.bus) ? m.bus.comp : m.bus;
        return { mode: m.mode === 'static' ? 'static' : 'live', progress: c01(m.progress === undefined ? 1 : m.progress),
            kit: m.kit, pieces: pcs, bus: Math.min(0, Number(bus) || 0) };
    }
    function grFill(db) { return Math.max(0, Math.min(1, -(Number(db) || 0) / GR_FULL_DB)); }
    function driveModelOf(v) { return Number(v) >= 0.125 ? 'ts' : 'od'; }

    var PRESET_KEYS = { naturale: 'matdrum.preset_naturale', rock: 'matdrum.preset_rock', jazz: 'matdrum.preset_jazz',
        pop_secco: 'matdrum.preset_pop_secco', parallela_ny: 'matdrum.preset_parallela_ny' };
    function presetLabel(p) { return PRESET_KEYS[p.id] ? tx(PRESET_KEYS[p.id]) : String(p.name || p.id); }
    function isUserPreset(p) { return !!(p && (p.user || /^u:/.test(String(p.id)))); }

    var PIECE_KEYS = { kick: 'matdrum.p_kick', snare: 'matdrum.p_snare', hihat: 'matdrum.p_hihat', toms: 'matdrum.p_toms',
        cymbals: 'matdrum.p_cymbals', perc: 'matdrum.p_perc', bus: 'matdrum.p_bus' };
    var PIECE_ICON = { kick: 'fa-drum', snare: 'fa-drum-steelpan', hihat: 'fa-compact-disc', toms: 'fa-dot-circle',
        cymbals: 'fa-sun', perc: 'fa-bell', bus: 'fa-layer-group' };
    var STAGE_KEYS = { eq: 'matdrum.s_eq', gate: 'matdrum.s_gate', trans: 'matdrum.s_trans', comp: 'matdrum.s_comp', drive: 'matdrum.s_drive' };
    var CONTROL_KEYS = {
        'gate.thresh': 'matdrum.c_g_thresh', 'gate.attack': 'matdrum.c_g_attack', 'gate.hold': 'matdrum.c_g_hold',
        'gate.release': 'matdrum.c_g_release', 'gate.range': 'matdrum.c_g_range',
        'trans.attack': 'matdrum.c_t_attack', 'trans.sustain': 'matdrum.c_t_sustain',
        'comp.thresh': 'matdrum.c_c_thresh', 'comp.ratio': 'matdrum.c_c_ratio', 'comp.attack': 'matdrum.c_c_attack',
        'comp.release': 'matdrum.c_c_release', 'comp.makeup': 'matdrum.c_c_makeup', 'comp.blend': 'matdrum.c_c_blend',
        'drive.gain': 'matdrum.c_d_gain', 'drive.tone': 'matdrum.c_d_tone', 'drive.level': 'matdrum.c_d_level',
        'drive.bass': 'matdrum.c_d_bass', 'drive.mid': 'matdrum.c_d_mid',
        'mix.vol': 'matdrum.c_vol', 'mix.pan': 'matdrum.c_pan', 'mix.send': 'matdrum.c_send', 'mix.tune': 'matdrum.c_tune'
    };
    var MODEL_KEYS = { od: 'matdrum.m_od', ts: 'matdrum.m_ts' };

    /* ══════════════════ DOM ══════════════════ */

    var uid = 0;

    // opts: {api, createKnob, createCoalescer, say, errorText} -> {destroy}
    function mountConsole(host, opts) {
        var d = root.document, api = opts.api, me = 'matdrum' + (++uid), dead = false;
        var st = defaults(), kits = [], presets = [], current = null;
        var meters = null, applying = false, applyT0 = 0, curTab = PIECES[0];
        var views = {}, tabBtns = {}, dragging = {}, pend = {}, hasPend = false, postSeq = 0;
        var actQ = {};                                         // ultima attivita' disegnata (quantizzata) per elemento

        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        function icon(name) { var i = el('i', 'fas ' + name); i.setAttribute('aria-hidden', 'true'); return i; }
        function button(cls, label, text) {
            var b = el('button', cls, text);
            b.type = 'button';
            if (label) { b.setAttribute('aria-label', label); b.title = label; }
            return b;
        }
        function fail(r) { if (!dead && opts.say) opts.say(opts.errorText(r), 'error'); }

        var box = el('div', 'ep md');
        box.style.setProperty('--md', IDENT);
        host.appendChild(box);
        var rail = el('div', 'ep-rail');
        rail.appendChild(el('span', 'ep-logo', 'MatSynth'));
        rail.appendChild(el('span', 'ep-model', 'Matdrum'));
        rail.appendChild(el('span', 'ep-lamp'));
        Array.prototype.forEach.call(rail.children, function (c) { c.setAttribute('aria-hidden', 'true'); });
        box.appendChild(rail);
        var face = el('div', 'ep-face md-face');
        box.appendChild(face);

        /* ── Invio: un POST per gruppo di cambi (coalescer 40 ms, un solo albero accumulato) ── */
        function send(tree, now) {
            applyLocal(st, tree);
            mergeTree(pend, tree);
            hasPend = true;
            paintMode();
            coal.push('tree', 1, null, !!now);
        }
        var coal = opts.createCoalescer(function () {
            if (!hasPend) return;
            var changes = pend;
            pend = {};
            hasPend = false;
            var seq = ++postSeq;
            api.request('POST', '/api/matdrum', { changes: changes, origin: me }).then(function (r) {
                if (!r.ok) { fail(r); resync(); return; }
                // Solo la risposta dell'ultimo invio: quelle vecchie, arrivate in ritardo dopo il rilascio,
                // riporterebbero la manopola indietro e le farebbero ripercorrere tutto il giro.
                if (!dead && !hasPend && seq === postSeq && r.body) take(r.body);
            });
        }, 40);

        function resync() {
            var seq = postSeq;                                  // se nel frattempo e' partito un invio, questa lettura e' vecchia
            api.request('GET', '/api/matdrum').then(function (r) { if (r.ok && !dead && !hasPend && seq === postSeq) take(r.body); });
        }
        function take(body) {
            if (!body) return;
            if (body.values) mergeTree(st, body.values);
            if ('preset' in body) current = body.preset;
            if (Array.isArray(body.kits)) { kits = body.kits; drawKits(); }
            if (Array.isArray(body.presets)) { presets = body.presets; drawPresets(); }
            if (st.mode !== 'static') applying = false;
            paintAll();
        }

        /* ── Barra in alto: kit, preset, Live/Statica ── */
        var top = el('div', 'md-top');
        face.appendChild(top);

        var kitWrap = el('label', 'md-field');
        kitWrap.appendChild(el('span', 'md-field-lbl', tx('matdrum.kit')));
        var kitSel = el('select', 'md-select');
        kitSel.setAttribute('aria-label', tx('matdrum.kit'));
        kitSel.addEventListener('change', function () { send({ kit: Number(kitSel.value) }, true); });
        var kitRow = el('div', 'md-row');
        kitRow.appendChild(kitSel);
        // Costruttore di kit (matdrum_builder.js): un kit con i pezzi presi da kit diversi
        var buildBtn = button('md-btn md-build', tx('matdrum.costruisci_tip'), '');
        buildBtn.appendChild(icon('fa-drum'));
        buildBtn.appendChild(el('span', 'md-build-txt', tx('matdrum.costruisci')));
        buildBtn.addEventListener('click', function () {
            var B = root.MatSynth && root.MatSynth.matdrumBuilder;
            if (B) B.open({ api: api, say: opts.say, errorText: opts.errorText, onClose: resync });
        });
        kitRow.appendChild(buildBtn);
        kitWrap.appendChild(kitRow);
        top.appendChild(kitWrap);
        function drawKits() {
            kitSel.textContent = '';
            if (!kits.length) { var none = el('option', '', tx('matdrum.nessun_kit')); none.value = ''; kitSel.appendChild(none); kitSel.disabled = true; return; }
            kitSel.disabled = false;
            kits.forEach(function (k) {
                var o = el('option', '', (k.composed ? '★ ' : '') + String(k.name || k.id));
                o.value = String(k.index);
                if (k.license) o.title = k.license;
                kitSel.appendChild(o);
            });
            kitSel.value = String(st.kit);
        }

        var preWrap = el('div', 'md-field md-presets');
        preWrap.appendChild(el('span', 'md-field-lbl', tx('matdrum.preset')));
        var preRow = el('div', 'md-row');
        var preSel = el('select', 'md-select');
        preSel.setAttribute('aria-label', tx('matdrum.preset'));
        preSel.addEventListener('change', function () {
            if (!preSel.value) return;
            api.request('POST', '/api/matdrum', { preset: preSel.value, origin: me }).then(function (r) {
                if (!r.ok) { fail(r); drawPresets(); return; }
                if (!dead) take(r.body);
            });
        });
        var delBtn = button('md-btn md-del', tx('matdrum.cancella'), '');
        delBtn.appendChild(icon('fa-trash'));
        delBtn.addEventListener('click', function () {
            var p = presets.filter(function (x) { return x.id === current; })[0];
            if (!p || !isUserPreset(p)) return;
            if (root.confirm && !root.confirm(tx('matdrum.confirm_del') + ' ' + p.name + '?')) return;
            api.request('DELETE', '/api/matdrum/presets/' + encodeURIComponent(p.id)).then(function (r) {
                if (!r.ok) fail(r); else take(r.body);
            });
        });
        preRow.appendChild(preSel);
        preRow.appendChild(delBtn);
        preWrap.appendChild(preRow);
        top.appendChild(preWrap);
        function drawPresets() {
            preSel.textContent = '';
            var custom = el('option', '', tx('matdrum.personalizzato'));
            custom.value = '';
            preSel.appendChild(custom);
            presets.forEach(function (p) {
                var o = el('option', '', presetLabel(p));
                o.value = p.id;
                preSel.appendChild(o);
            });
            paintPresets();
        }
        function paintPresets() {
            preSel.value = current && presets.some(function (p) { return p.id === current; }) ? current : '';
            var p = presets.filter(function (x) { return x.id === current; })[0];
            delBtn.hidden = !isUserPreset(p);
        }

        var saveWrap = el('div', 'md-field md-save');
        var nameIn = el('input', 'md-name');
        nameIn.type = 'text';
        nameIn.maxLength = 32;
        nameIn.placeholder = tx('matdrum.nome_preset');
        nameIn.setAttribute('aria-label', tx('matdrum.nome_preset'));
        var saveBtn = button('md-btn md-savebtn', null, tx('matdrum.salva'));
        function save() {
            var name = nameIn.value.trim();
            if (!name) { nameIn.focus(); return; }
            api.request('POST', '/api/matdrum/presets', { name: name }).then(function (r) {
                if (!r.ok) { fail(r); return; }
                if (!dead) { nameIn.value = ''; take(r.body); }
            });
        }
        saveBtn.addEventListener('click', save);
        nameIn.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); save(); } });
        saveWrap.appendChild(nameIn);
        saveWrap.appendChild(saveBtn);
        top.appendChild(saveWrap);

        // Live / Statica: l'interruttore dice la modalita' del server; Applica ricalcola EQ e intonazione sui campioni
        var modeBox = el('div', 'md-mode');
        modeBox.setAttribute('role', 'group');
        modeBox.setAttribute('aria-label', tx('matdrum.modo'));
        var seg = el('div', 'md-seg');
        var liveBtn = button('md-segbtn md-seg-live', null, tx('matdrum.live'));
        var statBtn = button('md-segbtn md-seg-static', null, tx('matdrum.statica'));
        liveBtn.insertBefore(el('span', 'md-segled'), liveBtn.firstChild);
        statBtn.insertBefore(el('span', 'md-segled'), statBtn.firstChild);
        seg.appendChild(liveBtn);
        seg.appendChild(statBtn);
        var applyBtn = button('md-btn md-apply', null, tx('matdrum.applica'));
        var cancelBtn = button('md-btn md-cancel', null, tx('matdrum.annulla'));
        var prog = el('div', 'md-prog');
        prog.setAttribute('role', 'progressbar');
        prog.setAttribute('aria-valuemin', '0');
        prog.setAttribute('aria-valuemax', '100');
        var progBar = el('i', 'md-prog-bar');
        var progTxt = el('span', 'md-prog-txt');
        prog.appendChild(progBar);
        prog.appendChild(progTxt);
        modeBox.appendChild(seg);
        modeBox.appendChild(applyBtn);
        modeBox.appendChild(cancelBtn);
        modeBox.appendChild(prog);
        top.appendChild(modeBox);

        function doApply() {
            applying = true;
            applyT0 = Date.now();
            st.mode = 'static';
            paintMode();
            api.request('POST', '/api/matdrum/mode', { mode: 'static', origin: me }).then(function (r) {
                if (!r.ok) { applying = false; fail(r); resync(); return; }
                if (!dead) take(r.body);
            });
        }
        function doCancel() {
            applying = false;
            st.mode = 'live';
            paintMode();
            api.request('POST', '/api/matdrum/mode', { mode: 'live', origin: me }).then(function (r) {
                if (!r.ok) { fail(r); resync(); return; }
                if (!dead) take(r.body);
            });
        }
        applyBtn.addEventListener('click', doApply);
        statBtn.addEventListener('click', doApply);
        cancelBtn.addEventListener('click', doCancel);
        liveBtn.addEventListener('click', doCancel);

        function paintMode() {
            var stat = st.mode === 'static';
            seg.setAttribute('data-mode', stat ? 'static' : 'live');
            liveBtn.setAttribute('aria-pressed', stat ? 'false' : 'true');
            statBtn.setAttribute('aria-pressed', stat ? 'true' : 'false');
            applyBtn.disabled = applying;
            cancelBtn.disabled = !stat && !applying;
            var p = applying ? (meters && meters.mode === 'static' ? meters.progress : 0) : 1;
            prog.hidden = !applying;
            prog.setAttribute('aria-valuenow', String(Math.round(p * 100)));
            progBar.style.transform = 'scaleX(' + p.toFixed(3) + ')';
            progTxt.textContent = tx('matdrum.applicando') + ' ' + Math.round(p * 100) + '%';
            box.classList.toggle('is-static', stat);
            Object.keys(views).forEach(function (n) {
                views[n].baked.forEach(function (b) { b.hidden = !(stat && !applying); });
            });
        }

        /* ── Schede dei pezzi ── */
        var tabs = el('div', 'md-tabs');
        tabs.setAttribute('role', 'tablist');
        tabs.setAttribute('aria-label', tx('matdrum.pezzi'));
        face.appendChild(tabs);
        var stageBox = el('div', 'md-stage-host');
        face.appendChild(stageBox);

        TARGETS.forEach(function (n) {
            var b = button('md-tab' + (n === BUS ? ' md-tab-bus' : ''), null, '');
            b.setAttribute('role', 'tab');
            b.setAttribute('data-piece', n);
            b.appendChild(el('span', 'md-tab-led'));
            b.appendChild(icon(PIECE_ICON[n]));
            b.appendChild(el('span', 'md-tab-name', tx(PIECE_KEYS[n])));
            b.addEventListener('click', function () { selectTab(n); });
            b.addEventListener('keydown', function (e) {
                var i = TARGETS.indexOf(n), j = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : -1;
                if (j < 0 || j >= TARGETS.length) return;
                e.preventDefault();
                selectTab(TARGETS[j]);
                tabBtns[TARGETS[j]].focus();
            });
            tabBtns[n] = b;
            tabs.appendChild(b);
        });

        function selectTab(n) {
            curTab = n;
            if (!views[n]) buildView(n);
            TARGETS.forEach(function (t) {
                var on = t === n;
                tabBtns[t].setAttribute('aria-selected', on ? 'true' : 'false');
                tabBtns[t].tabIndex = on ? 0 : -1;
                if (views[t]) views[t].el.hidden = !on;
            });
            paintView(n);
        }

        function node(target) { return target === BUS ? st.bus : st.pieces[target]; }
        function knobFor(stage, name, idx, target, view) {
            var key = stage + '.' + name, label = tx(CONTROL_KEYS[key]);
            var k = opts.createKnob({ label: label, ariaLabel: tx(PIECE_KEYS[target]) + ' ' + label, min: 0, max: SCALE,
                def: Math.round(defaultOf(stage, idx) * SCALE), bipolar: false, color: IDENT, size: 'lg',
                format: function (v) { return knobText(stage, name, v / SCALE); },
                onChange: function (v, final) {
                    var p = node(target)[stage].p.slice();
                    p[idx] = v / SCALE;
                    send(stageChange(target, stage, { p: p }), !!final);
                    current = null;
                    paintPresets();
                },
                onBlocked: function () {                           // toccare una manopola di uno stadio spento lo accende
                    send(stageChange(target, stage, { on: true }), true);
                    paintView(target);
                },
                onDrag: function (on) { dragging[target + '.' + key] = on; } });
            view.knobs.push({ k: k, stage: stage, idx: idx, key: target + '.' + key });
            return k.el;
        }
        function mixKnob(name, target, view, bipolar) {
            var key = 'mix.' + name, label = tx(CONTROL_KEYS[key]);
            var k = opts.createKnob({ label: label, ariaLabel: tx(PIECE_KEYS[target]) + ' ' + label, min: 0, max: SCALE,
                def: Math.round(MIX_DEFAULTS[name] * SCALE), bipolar: !!bipolar, color: IDENT, size: 'lg',
                format: function (v) { return knobText('mix', name, v / SCALE); },
                onChange: function (v, final) {
                    send(mixChange(target, name, v / SCALE), !!final);
                    current = null;
                    paintPresets();
                },
                onDrag: function (on) { dragging[target + '.' + key] = on; } });
            view.mix.push({ k: k, name: name, key: target + '.' + key });
            return k.el;
        }
        function flag(target, key, label, title, view, iconName) {
            var b = button('md-flag md-flag-' + key, title || label, '');
            if (iconName) b.appendChild(icon(iconName));
            b.appendChild(el('span', '', label));
            b.setAttribute('aria-pressed', 'false');
            b.addEventListener('click', function () {
                send(mixChange(target, key, node(target)[key] !== true), true);
                current = null;
                paintPresets();
                paintView(target);
            });
            view.flags[key] = b;
            return b;
        }

        function buildStage(target, stage, view) {
            var card = el('section', 'md-card md-s-' + stage);
            var head = el('header', 'md-card-head');
            var sw = button('md-sw', tx(STAGE_KEYS[stage]) + ': ' + tx('matdrum.attiva'), '');
            sw.setAttribute('aria-pressed', 'false');
            sw.appendChild(el('span', 'md-sw-led'));
            sw.appendChild(el('span', 'md-sw-name', tx(STAGE_KEYS[stage])));
            sw.addEventListener('click', function () {
                send(stageChange(target, stage, { on: node(target)[stage].on !== true }), true);
                current = null;
                paintPresets();
                paintView(target);
            });
            head.appendChild(sw);
            var rec = { card: card, sw: sw, gr: null, grBar: null, grTxt: null };
            if (stage === 'gate' || stage === 'comp') {
                var gr = el('div', 'md-gr');
                gr.setAttribute('role', 'meter');
                gr.setAttribute('aria-label', tx('matdrum.riduzione') + ' ' + tx(STAGE_KEYS[stage]));
                gr.setAttribute('aria-valuemin', '0');
                gr.setAttribute('aria-valuemax', String(GR_FULL_DB));
                gr.setAttribute('aria-valuenow', '0');
                rec.grBar = el('i', 'md-gr-bar');
                rec.grTxt = el('span', 'md-gr-txt', '0 dB');
                gr.appendChild(rec.grBar);
                gr.appendChild(rec.grTxt);
                head.appendChild(gr);
                rec.gr = gr;
            }
            if (stage === 'eq') {
                var badge = el('span', 'md-baked', tx('matdrum.applicato'));
                badge.hidden = true;
                head.appendChild(badge);
                view.baked.push(badge);
            }
            card.appendChild(head);
            var body = el('div', 'md-card-body');
            if (stage === 'eq') {
                var PE = root.MatSynth && root.MatSynth.peqEditor;
                if (PE) {
                    var ed = PE.create({ color: IDENT, label: tx('matdrum.curva_eq'),
                        onChange: function (values, final) {
                            send(stageChange(target, 'eq', { p: values.map(function (x) { return Math.round(x * 10000) / 10000; }) }), !!final);
                            current = null;
                            paintPresets();
                        },
                        onBlocked: function () {                       // toccare la curva spenta accende lo stadio
                            send(stageChange(target, 'eq', { on: true }), true);
                            paintView(target);
                        } });
                    rec.ed = ed;
                    var wrap = el('div', 'md-eq');
                    wrap.appendChild(ed.el);
                    body.appendChild(wrap);
                    rec.glow = wrap;
                }
            } else {
                var row = el('div', 'md-knobs');
                if (stage === 'drive') {
                    var sel = el('div', 'md-models');
                    sel.setAttribute('role', 'group');
                    sel.setAttribute('aria-label', tx('matdrum.modello'));
                    rec.models = {};
                    DRIVE_MODELS.forEach(function (m) {
                        var mb = button('md-model', null, tx(MODEL_KEYS[m[0]]));
                        mb.setAttribute('aria-pressed', 'false');
                        mb.addEventListener('click', function () {
                            var p = node(target).drive.p.slice();
                            p[DRIVE_TYPE] = m[1];
                            send(stageChange(target, 'drive', { p: p }), true);
                            current = null;
                            paintPresets();
                            paintView(target);
                        });
                        rec.models[m[0]] = mb;
                        sel.appendChild(mb);
                    });
                    body.appendChild(sel);
                }
                KNOBS[stage].forEach(function (kn) { row.appendChild(knobFor(stage, kn[0], kn[1], target, view)); });
                body.appendChild(row);
            }
            card.appendChild(body);
            view.stages[stage] = rec;
            return card;
        }

        function buildView(target) {
            var view = { el: el('div', 'md-view'), stages: {}, knobs: [], mix: [], flags: {}, baked: [], target: target };
            view.el.setAttribute('role', 'tabpanel');
            view.el.hidden = true;
            if (target !== BUS) {
                var strip = el('div', 'md-strip');
                var knobsRow = el('div', 'md-knobs md-mixknobs');
                knobsRow.appendChild(mixKnob('vol', target, view, false));
                knobsRow.appendChild(mixKnob('pan', target, view, true));
                knobsRow.appendChild(mixKnob('send', target, view, false));
                var tuneCell = el('div', 'md-tunecell');
                tuneCell.appendChild(mixKnob('tune', target, view, true));
                var tb = el('span', 'md-baked', tx('matdrum.applicato'));
                tb.hidden = true;
                tuneCell.appendChild(tb);
                view.baked.push(tb);
                knobsRow.appendChild(tuneCell);
                strip.appendChild(knobsRow);
                var flags = el('div', 'md-flags');
                flags.appendChild(flag(target, 'mute', tx('matdrum.muto'), tx('matdrum.muto'), view, 'fa-volume-mute'));
                flags.appendChild(flag(target, 'solo', tx('matdrum.solo'), tx('matdrum.solo_questo'), view, 'fa-headphones'));
                strip.appendChild(flags);
                view.el.appendChild(strip);
            }
            var list = target === BUS ? BUS_STAGES : STAGE_ORDER;
            var cards = el('div', 'md-cards' + (target === BUS ? ' md-cards-bus' : ''));
            list.forEach(function (s) { cards.appendChild(buildStage(target, s, view)); });
            view.el.appendChild(cards);
            views[target] = view;
            stageBox.appendChild(view.el);
        }

        function paintView(target) {
            var v = views[target];
            if (!v) return;
            var nd = node(target);
            Object.keys(v.stages).forEach(function (s) {
                var rec = v.stages[s], sn = nd[s];
                rec.sw.setAttribute('aria-pressed', sn.on ? 'true' : 'false');
                rec.card.classList.toggle('is-off', !sn.on);
                if (rec.ed) rec.ed.set(sn.p, sn.on);
                if (rec.models) {
                    var cur = driveModelOf(sn.p[DRIVE_TYPE]);
                    Object.keys(rec.models).forEach(function (m) { rec.models[m].setAttribute('aria-pressed', m === cur ? 'true' : 'false'); });
                }
            });
            v.knobs.forEach(function (kn) {
                if (!dragging[kn.key]) kn.k.set(Math.round(nd[kn.stage].p[kn.idx] * SCALE));
                kn.k.setEnabled(nd[kn.stage].on);
            });
            v.mix.forEach(function (kn) { if (!dragging[kn.key]) kn.k.set(Math.round(nd[kn.name] * SCALE)); });
            Object.keys(v.flags).forEach(function (f) { v.flags[f].setAttribute('aria-pressed', nd[f] === true ? 'true' : 'false'); });
            TARGETS.forEach(function (t) {
                if (t === BUS) return;
                var n2 = st.pieces[t];
                tabBtns[t].classList.toggle('is-muted', n2.mute === true);
                tabBtns[t].classList.toggle('is-solo', n2.solo === true);
            });
        }
        function paintAll() {
            if (kitSel.options.length && kits.length) kitSel.value = String(st.kit);
            paintPresets();
            paintMode();
            Object.keys(views).forEach(paintView);
        }

        /* ── Meter: attivita' dei pezzi (LED, riquadro, glow dell'EQ) e riduzione di guadagno ── */
        function setAct(node2, key, v) {
            var q = Math.round(v * 20) / 20;
            if (actQ[key] === q) return;
            actQ[key] = q;
            node2.style.setProperty('--act', q.toFixed(2));
        }
        function paintMeters(m) {
            meters = m;
            if (m && applying && m.mode === 'static' && m.progress >= 0.999) { applying = false; paintMode(); }
            else if (applying && (Date.now() - applyT0 > 90000 || (m && m.mode !== 'static' && Date.now() - applyT0 > 3000))) { applying = false; paintMode(); }
            else if (applying) paintMode();
            if (m && st.mode !== m.mode && !hasPend && !applying) { st.mode = m.mode; paintAll(); }
            TARGETS.forEach(function (t, i) {
                var a = !m ? 0 : t === BUS ? 0 : m.pieces[i].act;
                setAct(tabBtns[t], 't' + t, a);
                var v = views[t];
                if (!v || t !== curTab) return;
                setAct(v.el, 'v' + t, a);
                Object.keys(v.stages).forEach(function (s) {
                    var rec = v.stages[s];
                    if (!rec.gr) return;
                    var db = !m ? 0 : t === BUS ? (s === 'comp' ? m.bus : 0) : m.pieces[i][s];
                    var on = node(t)[s].on;
                    var fill = on ? grFill(db) : 0;
                    var q = Math.round(fill * 50) / 50;
                    if (actQ['g' + t + s] === q) return;
                    actQ['g' + t + s] = q;
                    rec.grBar.style.transform = 'scaleX(' + q.toFixed(2) + ')';
                    rec.grTxt.textContent = (on ? num(Math.min(0, db), 1) : '0') + ' dB';
                    rec.gr.setAttribute('aria-valuenow', num(-Math.min(0, db), 1).replace(',', '.'));
                });
            });
        }

        var timer = 0;
        function loop() {
            if (dead) return;
            if (!api.meter || !box.isConnected || (d.hidden === true)) { timer = root.setTimeout(loop, 1000); return; }
            api.meter('matdrum').then(function (m) {
                if (dead) return;
                paintMeters(meterView(m));
                timer = root.setTimeout(loop, m ? 20 : 600);
            });
        }

        var felt = el('div', 'ep-felt');
        felt.setAttribute('aria-hidden', 'true');
        box.appendChild(felt);

        drawKits();
        drawPresets();
        selectTab(curTab);
        paintAll();

        var unsub = api.on ? api.on('matdrum_changed', function (m) {
            if (!m || !m.values || m.origin === me || dead) return;
            if (!hasPend) { mergeTree(st, m.values); paintAll(); }
            resync();
        }) : function () {};
        var unsubPresets = api.on ? api.on('matdrum_presets', function (m) { if (!dead) take(m); }) : function () {};
        var unsubKits = api.on ? api.on('matdrum_kits', function (m) { if (!dead && m) { take(m); resync(); } }) : function () {};
        api.request('GET', '/api/matdrum').then(function (r) {
            if (!r.ok) { fail(r); return; }
            if (!dead) take(r.body);
        });
        loop();

        return {
            destroy: function () {
                dead = true;
                root.clearTimeout(timer);
                unsub();
                unsubPresets();
                unsubKits();
                coal.flush();
                Object.keys(views).forEach(function (n) {
                    Object.keys(views[n].stages).forEach(function (s) { if (views[n].stages[s].ed && views[n].stages[s].ed.destroy) views[n].stages[s].ed.destroy(); });
                });
                box.remove();
            }
        };
    }

    return {
        mountConsole: mountConsole, knobText: knobText, presetLabel: presetLabel, isUserPreset: isUserPreset,
        defaults: defaults, defaultOf: defaultOf, stageChange: stageChange, mixChange: mixChange, mergeTree: mergeTree,
        touchesBaked: touchesBaked, applyLocal: applyLocal, meterView: meterView, grFill: grFill, driveModelOf: driveModelOf,
        PIECES: PIECES, TARGETS: TARGETS, STAGE_ORDER: STAGE_ORDER, STAGE_LEN: STAGE_LEN, KNOBS: KNOBS, GROUPS: GROUPS,
        DRIVE_MODELS: DRIVE_MODELS, IDENT: IDENT, SCALE: SCALE, VOL_ZERO: VOL_ZERO
    };
});
