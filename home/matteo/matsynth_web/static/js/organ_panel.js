/* MatSynth - organ_panel.js
 * Comandi dell'organo (setBfree) dentro la scheda "Suono" di part_panel.js, quindi uguali in Suona e in Studio.
 * Lo stato e' uno solo (un solo organo) e sta sul server: GET/POST /api/organ, evento `organ_changed`.
 * Quali comandi si vedono dipende dal canale di destinazione della parte: 0 upper, 1 lower, 2 pedali
 * (stesse regole di organ_params.py). I drawbar si tirano verso il basso, come sull'Hammond. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.organPanel = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    var MANUALS = ['upper', 'lower', 'pedal'];
    // piede e colore del tasto di ogni drawbar: marrone, bianco, nero come sull'Hammond
    var FEET = ['16', '5⅓', '8', '4', '2⅔', '2', '1⅗', '1⅓', '1'];
    var TONES = ['brown', 'brown', 'white', 'white', 'black', 'white', 'black', 'black', 'white'];
    var VIB_LABELS = ['V1', 'C1', 'V2', 'C2', 'V3', 'C3'];
    var BAR_PX = 140;                          // corsa di trascinamento da 0 a 8

    function manualOf(channel) { return MANUALS[channel] || null; }

    // Gruppi visibili sul canale; null se il canale non e' un manuale dell'organo.
    function layout(channel) {
        var m = manualOf(channel);
        if (!m) return null;
        var bars = FEET.map(function (foot, i) { return { name: m + '.' + i, foot: foot, tone: TONES[i] }; });
        return { manual: m, drawbars: bars, full: channel === 0 };
    }

    // Nome mostrato di ogni funzione assegnabile.
    var TARGET_KEYS = { leslie: 'organ.leslie', expression: 'organ.espressione', od_on: 'organ.od_on', od_char: 'organ.od_char', reverb: 'organ.riverbero',
        perc_on: 'organ.perc_on', perc_soft: 'organ.perc_soft', perc_fast: 'organ.perc_fast', perc_third: 'organ.perc_third',
        vib_mode: 'organ.vib_mode', vib_upper: 'organ.vib_upper', vib_lower: 'organ.vib_lower' };
    function targetLabel(target) {
        var m = /^drawbar\.(\d)$/.exec(target);
        if (m) return tx('organ.drawbar_uno') + ' ' + FEET[+m[1]] + '′';
        return TARGET_KEYS[target] ? tx(TARGET_KEYS[target]) : target;
    }
    // Controller assegnato a una funzione: {cc, mode} o null.
    function assignedTo(map, target) {
        var found = null;
        Object.keys(map || {}).forEach(function (cc) { if (map[cc].target === target) found = { cc: +cc, mode: map[cc].mode }; });
        return found;
    }
    var MANUAL_KEYS = { upper: 'organ.upper', lower: 'organ.lower', pedal: 'organ.pedal' };

    // Elenco dei suoni dell'organo per il menu della parte: gruppi nell'ordine del server, ricerca a parole sul nome.
    var GROUP_KEYS = { famous: 'organ.gr_famous', voices: 'organ.gr_voices', accomp: 'organ.gr_accomp',
        pedals: 'organ.gr_pedals', mine: 'organ.gr_mine' };
    function groupLabel(g) { return GROUP_KEYS[g] ? tx(GROUP_KEYS[g]) : String(g || ''); }
    function presetGroups(list, order) {
        var count = {};
        (list || []).forEach(function (p) { count[p.group] = (count[p.group] || 0) + 1; });
        var ids = (order || []).filter(function (g) { return count[g]; });
        Object.keys(count).forEach(function (g) { if (ids.indexOf(g) < 0) ids.push(g); });
        return ids.map(function (g) { return { id: g, label: groupLabel(g), count: count[g] }; });
    }
    function fold(s) { return String(s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, ''); }
    function filterPresets(list, query, group) {
        var words = fold(query).split(/\s+/).filter(Boolean);
        return (list || []).filter(function (p) {
            if (group && p.group !== group) return false;
            var hay = fold(p.name) + ' ' + fold(groupLabel(p.group));
            return words.every(function (w) { return hay.indexOf(w) >= 0; });
        });
    }
    // Valore breve per le manopole piccole (il testo completo e' nelle regolazioni): guadagni in dB interi, percentuali,
    // secondi, kHz, tipo di filtro abbreviato.
    var FILTER_SHORT = ['LP', 'HP', 'BP', 'BP2', 'Notch', 'AP', 'Peak', 'LS', 'HS'];
    function knobText(p, v) {
        function n(x, d) { return Number(x).toFixed(d).replace('.', ','); }
        switch (p.unit) {
            case 'gain': var db = 20 * Math.log(v) / Math.LN10; return (db > 0.05 ? '+' : '') + Math.round(db);
            case 'db': return String(Math.round(v));
            case 'pct': return Math.round(v * 100) + '%';
            case 's': return n(v, v < 1 ? 2 : 1) + 's';
            case 'hz': return v >= 1000 ? n(v / 1000, 1) + 'k' : String(Math.round(v));
            case 'turn': return v <= 0 ? '—' : Math.round(v * 360) + '°';
            case 'ftype': return FILTER_SHORT[v] || String(v);
            default: return n(v, 1);
        }
    }

    // Tracce dell'organo per manuale: {0: [parti], 1: [...], 2: [...]}. `parts` = parti 0-15 (null ammesso),
    // `isActive(i)` = la traccia e' in uso (le parti delle tracce tolte restano nel router con l'ultima uscita).
    var ORGAN_ALIAS = 'organ';
    function isOrganPart(p) {
        var d = p && p.destination;
        return !!(d && d.kind === 'external' && d.device_alias === ORGAN_ALIAS);
    }
    function organTracks(parts, isActive) {
        var out = { 0: [], 1: [], 2: [] };
        (parts || []).forEach(function (p, i) {
            if (isOrganPart(p) && out[p.destination.channel] && (!isActive || isActive(i))) out[p.destination.channel].push(i);
        });
        return out;
    }
    // Manuali da aggiungere per una disposizione: 'one' (solo superiore), 'two' (+ inferiore), 'full' (+ pedaliera).
    var PLANS = { one: [0], two: [0, 1], full: [0, 1, 2] };
    function missingManuals(tracks, plan) {
        return (PLANS[plan] || []).filter(function (ch) { return !(tracks[ch] || []).length; });
    }

    function presetIndex(list, id) {
        for (var i = 0; i < (list || []).length; i++) if (list[i].id === id) return i;
        return -1;
    }

    // Disegno del manuale suonato dalla parte: rettangoli [classe, x, y, larghezza, altezza] in un riquadro
    // PIC_W x PIC_H. Tastiera: due ottave (chiara il superiore, nera l'inferiore, via CSS); pedaliera: un'ottava e mezza.
    var PIC_W = 280, PIC_H = 64;
    var SHARP_AFTER = [0, 1, 3, 4, 5];          // tasti bianchi (Do Re Fa Sol La) seguiti da un nero
    function manualShape(manual) {
        var pedals = manual === 'pedal';
        var naturals = pedals ? 11 : 14, w = PIC_W / naturals, out = [], i;
        for (i = 0; i < naturals; i++) {
            out.push(pedals ? ['og-pic-natural', i * w + w * 0.2, 4, w * 0.6, PIC_H - 8] : ['og-pic-natural', i * w, 0, w, PIC_H]);
        }
        for (i = 0; i < naturals - 1; i++) {
            if (SHARP_AFTER.indexOf(i % 7) < 0) continue;
            out.push(['og-pic-sharp', (i + 1) * w - w * 0.3, 0, w * 0.6, PIC_H * (pedals ? 0.5 : 0.62)]);
        }
        return out;
    }
    function picture(d, manual) {
        var probe = d.createElement('div');           // namespace SVG dal parser, come in routing_map.js
        probe.innerHTML = '<svg></svg>';
        var ns = probe.firstChild.namespaceURI;
        var svg = d.createElementNS(ns, 'svg');
        svg.setAttribute('viewBox', '-1 -1 ' + (PIC_W + 2) + ' ' + (PIC_H + 2));
        svg.setAttribute('class', 'og-pic og-pic-' + manual);
        svg.setAttribute('aria-hidden', 'true');           // il nome del manuale e' nel testo accanto
        manualShape(manual).forEach(function (r) {
            var n = d.createElementNS(ns, 'rect');
            ['x', 'y', 'width', 'height'].forEach(function (a, i) { n.setAttribute(a, String(r[i + 1])); });
            n.setAttribute('rx', '2');
            n.setAttribute('class', r[0]);
            svg.appendChild(n);
        });
        return svg;
    }

    function clampBar(v) { return Math.max(0, Math.min(8, Math.round(v))); }
    function barFromDrag(start, dy) { return clampBar(start + dy * 8 / BAR_PX); }
    // Tasti del drawbar: freccia giu' / destra lo tira fuori (piu' forte).
    function barFromKey(v, key) {
        if (key === 'ArrowDown' || key === 'ArrowRight') return clampBar(v + 1);
        if (key === 'ArrowUp' || key === 'ArrowLeft') return clampBar(v - 1);
        if (key === 'Home') return 0;
        if (key === 'End') return 8;
        return null;
    }

    /* ══════════════════ Stato condiviso tra i pannelli montati ══════════════════ */

    var values = null, listeners = [], midiListeners = [], subscribed = false, uid = 0;

    function publish(changes, origin) {
        if (!values) return;
        Object.keys(changes).forEach(function (k) { values[k] = changes[k]; });
        listeners.slice().forEach(function (fn) { fn(origin); });
    }

    // Regolazioni dal vivo (organ_setup.py, GET /api/organ/setup): catalogo letto una volta, valori seguiti con
    // l'evento `organ_setup`. Qui si mostrano solo quelle "dal vivo" (overdrive, rampe, freno e tromba del Leslie).
    var setup = { data: null, byKey: {}, values: null, loading: null };
    function loadSetup(api) {
        if (setup.data) return Promise.resolve(setup);
        if (setup.loading) return setup.loading;
        setup.loading = api.request('GET', '/api/organ/setup').then(function (r) {
            setup.loading = null;
            if (r.ok && r.body && Array.isArray(r.body.params)) {
                setup.data = r.body;
                setup.values = r.body.values;
                r.body.params.forEach(function (p) { setup.byKey[p.key] = p; });
            }
            return setup;
        });
        return setup.loading;
    }

    /* ══════════════════ Preset (GET /api/organ/presets) ══════════════════
     * Elenco per il menu dei suoni della parte (part_panel.js), preset in uso (`current`: {id, name, modified})
     * e overdrive pronto riconosciuto (`drive`). Eventi `organ_preset` e `organ_presets`. */
    var presets = {
        list: [], groups: [], drives: [], current: null, drive: null,
        loaded: false, loading: false, error: null, promise: null, listeners: [],
        take: function (b) {
            if (!b) return;
            if (Array.isArray(b.presets)) {
                this.list = b.presets;
                this.groups = Array.isArray(b.groups) ? b.groups : [];
                this.drives = Array.isArray(b.drives) ? b.drives : [];
                this.loaded = true;
                this.error = null;
            }
            if ('current' in b) this.current = b.current || null;
            if ('drive' in b) this.drive = b.drive || null;
            this.listeners.slice().forEach(function (fn) { try { fn(); } catch (e) { /* un pannello non blocca gli altri */ } });
        },
        load: function (api, force) {
            wire(api);
            if (this.loading) return this.promise;
            if (this.loaded && !force) return Promise.resolve(this.list);
            var self = this;
            this.loading = true;
            this.promise = api.request('GET', '/api/organ/presets').then(function (r) {
                self.loading = false;
                if (r.ok && r.body) self.take(r.body);
                else self.error = tx('organ.preset_non_letti');
                return self.list;
            });
            return this.promise;
        },
        on: function (fn) {
            var self = this;
            this.listeners.push(fn);
            return function () { self.listeners = self.listeners.filter(function (f) { return f !== fn; }); };
        },
        apply: function (api, partId, id, origin) {
            var self = this;
            return api.request('POST', '/api/organ/presets/apply', { part: partId, id: id, origin: origin || '' }).then(function (r) {
                if (r.ok && r.body) {
                    if (r.body.values) publish(r.body.values, origin);
                    if (r.body.setup && setup.values) mergeSetup(r.body.setup, origin);
                    self.take(r.body);
                }
                return r;
            });
        },
        save: function (api, name) {
            var self = this;
            return api.request('POST', '/api/organ/presets', { name: name }).then(function (r) { if (r.ok) self.take(r.body); return r; });
        },
        remove: function (api, id) {
            var self = this;
            return api.request('DELETE', '/api/organ/presets/' + encodeURIComponent(id)).then(function (r) { if (r.ok) self.take(r.body); return r; });
        },
        // Uno dei tuoi con quel nome (maiuscole a parte), o null: salvare con lo stesso nome lo sostituisce.
        userNamed: function (name) {
            var n = String(name || '').trim().toLowerCase();
            for (var i = 0; i < this.list.length; i++) if (this.list[i].user && this.list[i].name.toLowerCase() === n) return this.list[i];
            return null;
        }
    };
    var setupListeners = [];
    function mergeSetup(changes, origin) {
        if (!setup.values) return;
        Object.keys(changes).forEach(function (k) { setup.values[k] = changes[k]; });
        setupListeners.slice().forEach(function (fn) { fn(origin); });
    }
    var wired = false;
    function wire(api) {
        if (wired || !api || !api.on) return;
        wired = true;
        api.on('organ_preset', function (m) { presets.take(m); });
        api.on('organ_presets', function (m) { presets.take(m); });
        api.on('organ_setup', function (m) { if (m && m.values) mergeSetup(m.values, m.origin); });
    }

    /* ══════════════════ DOM ══════════════════ */

    // opts: {partId, channel, api, createKnob, createCoalescer, say, errorText} -> {destroy}
    function mount(host, opts) {
        var d = root.document;
        var api = opts.api, me = 'organ' + (++uid), dead = false, dragging = {}, painters = [];
        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        var box = el('div', 'og');
        host.appendChild(box);
        // Console (opts.console): le tre tastiere insieme; i comandi partono da una traccia dell'organo qualsiasi e il
        // server li manda al manuale giusto (POST /api/organ).
        var consoleMode = !!opts.console;
        var lay = consoleMode ? { manual: null, full: true, manuals: [0, 1, 2].map(layout) } : layout(opts.channel);
        function partFor() { return consoleMode && opts.partFor ? opts.partFor() : opts.partId; }
        if (!lay) {
            box.appendChild(el('p', 'pp-note pp-note-warn', tx('organ.canale_non_valido')));
            return { destroy: function () {} };
        }

        var coal = opts.createCoalescer(function (name, value) {
            var changes = {};
            changes[name] = value;
            api.request('POST', '/api/organ', { part: partFor(), changes: changes, origin: me }).then(function (r) {
                if (!r.ok && !dead) opts.say(opts.errorText(r), 'error');
            });
        }, 40);
        function set(name, value, final) {
            var changes = {};
            changes[name] = value;
            publish(changes, me);
            coal.push(name, value, null, !!final);
        }

        function group(title, cls, parent) {
            var g = el('div', 'og-group' + (cls ? ' ' + cls : ''));
            g.appendChild(el('span', 'pp-kg-title', title));
            var row = el('div', 'og-row');
            g.appendChild(row);
            (parent || box).appendChild(g);
            return row;
        }

        // Regolazioni dal vivo: una manopola sulla griglia del CC (posizioni di organ_setup.js), invio a gruppi.
        var OS = root.MatSynth && root.MatSynth.organSetup;
        var setupCoal = opts.createCoalescer(function (key, value) {
            var changes = {};
            changes[key] = value;
            api.request('POST', '/api/organ/setup', { changes: changes, origin: me }).then(function (r) {
                if (!r.ok && !dead) opts.say(opts.errorText(r), 'error');
            });
        }, 40);
        function setupKnob(row, key, label, hint) {
            var p = setup.byKey[key];
            if (!p || !OS) return;
            var drag = 's:' + key;
            var k = opts.createKnob({ label: label, ariaLabel: OS.labelOf(key), min: 0, max: OS.sliderMax(p), def: OS.toPos(p, p['default']),
                color: '#d99a4e', format: function (pos) { return knobText(p, OS.fromPos(p, pos)); },
                onChange: function (pos, final) {
                    var v = OS.fromPos(p, pos), c = {};
                    c[key] = v;
                    mergeSetup(c, me);
                    setupCoal.push(key, v, null, !!final);
                },
                onDrag: function (on) { dragging[drag] = on; } });
            if (hint) k.el.title = hint;
            row.appendChild(k.el);
            painters.push(function () { if (!dragging[drag] && setup.values) k.set(OS.toPos(p, setup.values[key])); });
        }

        function drawbar(row, def) {
            var wrap = el('div', 'og-bar og-bar-' + def.tone);
            wrap.appendChild(el('span', 'og-foot', def.foot));
            var track = el('div', 'og-track');
            track.setAttribute('role', 'slider');
            track.setAttribute('tabindex', '0');
            track.setAttribute('aria-orientation', 'vertical');
            track.setAttribute('aria-valuemin', '0');
            track.setAttribute('aria-valuemax', '8');
            track.setAttribute('aria-label', tx('organ.drawbar') + ' ' + def.foot + '′' + (consoleMode ? ' · ' + tx(MANUAL_KEYS[def.name.split('.')[0]]) : ''));
            var stem = el('div', 'og-stem');
            var cap = el('span', 'og-cap');
            stem.appendChild(cap);
            track.appendChild(stem);
            wrap.appendChild(track);
            row.appendChild(wrap);
            painters.push(function () {
                if (dragging[def.name]) return;
                paint(values[def.name]);
            });
            function paint(v) {
                stem.style.height = 'calc(var(--og-cap) + (100% - var(--og-cap)) * ' + (v / 8) + ')';
                cap.textContent = String(v);
                track.setAttribute('aria-valuenow', String(v));
            }
            var startY = 0, startV = 0, current = 0;
            track.addEventListener('pointerdown', function (e) {
                if (!values) return;
                e.preventDefault();
                dragging[def.name] = true;
                startY = e.clientY;
                startV = current = values[def.name];
                if (track.setPointerCapture) track.setPointerCapture(e.pointerId);
            });
            track.addEventListener('pointermove', function (e) {
                if (!dragging[def.name]) return;
                var v = barFromDrag(startV, e.clientY - startY);
                if (v === current) return;
                current = v;
                paint(v);
                set(def.name, v, false);
            });
            function end() {
                if (!dragging[def.name]) return;
                dragging[def.name] = false;
                coal.flush();
            }
            track.addEventListener('pointerup', end);
            track.addEventListener('pointercancel', end);
            track.addEventListener('keydown', function (e) {
                if (!values) return;
                var v = barFromKey(values[def.name], e.key);
                if (v === null) return;
                e.preventDefault();
                paint(v);
                set(def.name, v, true);
            });
        }

        function button(row, label, isOn, press) {
            var b = el('button', 'pp-btn og-btn');
            b.type = 'button';
            b.appendChild(el('span', 'og-led', ''));          // spia: si accende quando la funzione e' in uso
            b.appendChild(el('span', 'og-btn-label', label));
            row.appendChild(b);
            painters.push(function () { b.setAttribute('aria-pressed', isOn() ? 'true' : 'false'); });
            b.addEventListener('click', function () { if (values) press(); });
            return b;
        }
        function choice(row, name, labels) {
            labels.forEach(function (label, i) {
                button(row, label, function () { return values[name] === i; }, function () { set(name, i, true); });
            });
        }
        function toggle(row, name, label) {
            button(row, label, function () { return values[name] === 1; }, function () { set(name, values[name] ? 0 : 1, true); });
        }
        function knob(row, name, label, hint, def) {
            var k = opts.createKnob({ label: label, ariaLabel: label, min: 0, max: 127, def: def || 0, color: '#d99a4e',
                onChange: function (v, final) { set(name, v, final); },
                onDrag: function (on) { dragging[name] = on; } });
            if (hint) k.el.title = hint;
            row.appendChild(k.el);
            painters.push(function () { if (!dragging[name]) k.set(values[name]); });
        }

        box.classList.add('og-console');                    // legno, luce ambra e tacche: vedi live.css
        if (consoleMode) box.classList.add('og-full');
        function icon(name) { var i = el('i', 'fas ' + name); i.setAttribute('aria-hidden', 'true'); return i; }
        if (!consoleMode) {
            var fig = el('figure', 'og-figure');
            fig.appendChild(picture(d, lay.manual));
            fig.appendChild(el('figcaption', 'og-caption', tx(MANUAL_KEYS[lay.manual]) + ' · ' + tx('organ.canale') + ' ' + (opts.channel + 1)));
            box.appendChild(fig);
        }
        var actions = el('div', 'og-actions');
        box.appendChild(actions);
        // Dal pannello della traccia: la console con le tre tastiere e tutti i comandi.
        if (!consoleMode) {
            var consBtn = el('button', 'pp-btn og-setup-btn og-console-btn');
            consBtn.type = 'button';
            consBtn.appendChild(icon('fa-th-large'));
            var ctxt = el('span', 'og-setup-text');
            ctxt.appendChild(el('strong', '', tx('organ.console')));
            ctxt.appendChild(el('small', '', tx('organ.console_sotto')));
            consBtn.appendChild(ctxt);
            consBtn.addEventListener('click', function () { openConsole(opts); });
            actions.appendChild(consBtn);
        }
        // Regolazioni dello strumento (organ_setup.js): velocita' e rampe del Leslie, timbro, percussione...
        if (OS) {
            var open = el('button', 'pp-btn og-setup-btn');
            open.type = 'button';
            open.appendChild(icon('fa-sliders-h'));
            var txt = el('span', 'og-setup-text');
            txt.appendChild(el('strong', '', tx('organ_setup.titolo')));
            txt.appendChild(el('small', '', tx('organ_setup.apri_sotto')));
            open.appendChild(txt);
            open.addEventListener('click', function () {
                OS.open({ api: api, partId: partFor(), say: opts.say, errorText: opts.errorText });
            });
            actions.appendChild(open);
        }
        // Salva l'organo com'e' tra i tuoi preset: poi si sceglie dal menu dei suoni della parte.
        var saveBtn = el('button', 'pp-btn og-save-btn');
        saveBtn.type = 'button';
        saveBtn.appendChild(icon('fa-save'));
        saveBtn.appendChild(el('span', '', tx('organ.preset_salva')));
        saveBtn.addEventListener('click', savePreset);
        actions.appendChild(saveBtn);

        function savePreset() {
            var dlg = root.MatSynth && root.MatSynth.dialogs;
            var cur = presets.current;
            var start = cur && presets.userNamed(cur.name) ? cur.name : '';
            var ask = dlg ? dlg.prompt({ title: tx('organ.preset_salva'), label: tx('organ.preset_nome'), value: start, maxLength: 48,
                confirmLabel: tx('organ.preset_salva_ok') }) : Promise.resolve(root.prompt ? root.prompt(tx('organ.preset_nome'), start) : null);
            ask.then(function (name) {
                name = name ? String(name).trim() : '';
                if (!name || dead) return null;
                var same = presets.userNamed(name);
                if (!same || !dlg) return name;
                return dlg.choice({ title: tx('organ.preset_esiste', { name: same.name }), body: tx('organ.preset_sostituisci_aiuto'), dismissId: 'no',
                    actions: [{ id: 'ok', label: tx('organ.preset_sostituisci'), kind: 'primary' }, { id: 'no', label: tx('part_panel.annulla') }] })
                    .then(function (c) { return c === 'ok' ? name : null; });
            }).then(function (name) {
                if (!name) return;
                presets.save(api, name).then(function (r) {
                    if (dead) return;
                    if (!r.ok) { opts.say(opts.errorText(r), 'error'); return; }
                    opts.say(tx('organ.preset_salvato', { name: name }), 'ok');
                });
            });
        }

        var trackPainters = [];
        if (consoleMode) {
            // Tre file di drawbar, ognuna con le tracce che suonano quella tastiera (o "+ aggiungi").
            var manualsBox = el('div', 'og-manuals');
            box.appendChild(manualsBox);
            lay.manuals.forEach(function (ml, ch) {
                var row = group(tx(MANUAL_KEYS[ml.manual]), 'og-drawbars og-manual og-manual-' + ml.manual, manualsBox);
                var g = row.parentNode;
                var head = el('div', 'og-manual-head');
                head.appendChild(picture(d, ml.manual));
                var who = el('span', 'og-manual-who');
                head.appendChild(who);
                var add = el('button', 'pp-btn og-btn og-manual-add');
                add.type = 'button';
                add.appendChild(icon('fa-plus'));
                add.appendChild(el('span', '', ' ' + tx('organ.aggiungi_traccia')));
                head.appendChild(add);
                g.insertBefore(head, row);
                var busy = false;
                add.addEventListener('click', function () {
                    if (busy || !opts.addManuals) return;
                    busy = true;
                    add.disabled = true;
                    opts.addManuals([ch]).then(function () { busy = false; add.disabled = false; paintTracks(); });
                });
                ml.drawbars.forEach(function (def) { drawbar(row, def); });
                trackPainters.push(function (tracks) {
                    var list = tracks[ch] || [];
                    g.classList.toggle('is-unplayed', !list.length);
                    who.textContent = list.length ? tx('organ.suonata_da', { list: list.map(function (t) { return t + 1; }).join(', ') })
                        : tx('organ.nessuna_traccia');
                    add.hidden = list.length > 0 || !opts.addManuals;
                    add.title = list.length ? '' : tx('organ.nessuna_traccia');
                });
            });
            box.appendChild(el('span', 'pp-kg-title og-common-title', tx('organ.comandi_comuni')));
        } else {
            var bars = group(tx('organ.drawbar') + ' · ' + tx(MANUAL_KEYS[lay.manual]), 'og-drawbars');
            lay.drawbars.forEach(function (def) { drawbar(bars, def); });
        }
        function paintTracks() {
            if (dead || !opts.tracks) return;
            var tr = opts.tracks();
            trackPainters.forEach(function (p) { p(tr); });
        }
        paintTracks();
        choice(group('Leslie'), 'leslie', [tx('organ.lento'), tx('organ.fermo'), tx('organ.veloce')]);
        // Espressione (CC11, come il pedale): prima dell'overdrive, quindi cambia volume e distorsione insieme. Il
        // volume della traccia (fader, CC7) agisce invece dopo il Leslie.
        knob(group(tx('organ.espressione'), 'og-expr'), 'expression', tx('organ.espressione'), tx('organ.espressione_aiuto'), 127);
        var odGroup = null, odKnobs = null;
        var od = group('Overdrive', 'og-od');
        toggle(od, 'od_on', tx('organ.acceso'));
        if (lay.full) {
            odGroup = od.parentNode;
            // Tre overdrive pronti (organ_presets.py): accendono l'overdrive e ne impostano i parametri.
            [['light', 'organ.od_light', 'organ.od_light_aiuto'], ['medium', 'organ.od_medium', 'organ.od_medium_aiuto'],
                ['heavy', 'organ.od_heavy', 'organ.od_heavy_aiuto']].forEach(function (dv) {
                var b = button(od, tx(dv[1]), function () { return presets.drive === dv[0]; }, function () {
                    presets.apply(api, partFor(), 'drive:' + dv[0], me).then(function (r) {
                        if (!r.ok && !dead) opts.say(opts.errorText(r), 'error');
                    });
                });
                b.classList.add('og-drive');
                b.title = tx(dv[2]);
            });
            odKnobs = el('div', 'og-row og-row-knobs');
            odGroup.appendChild(odKnobs);
            knob(odKnobs, 'od_char', tx('organ.carattere'), tx('organ.carattere_aiuto'));
            var perc = group(tx('organ.percussione'));
            toggle(perc, 'perc_on', tx('organ.accesa'));
            toggle(perc, 'perc_soft', tx('organ.piano'));
            toggle(perc, 'perc_fast', tx('organ.breve'));
            choice(perc, 'perc_third', [tx('organ.seconda'), tx('organ.terza')]);
            var vib = group('Vibrato / Chorus');
            choice(vib, 'vib_mode', VIB_LABELS);
            toggle(vib, 'vib_upper', tx('organ.upper'));
            toggle(vib, 'vib_lower', tx('organ.lower'));
            knob(group(tx('organ.riverbero')), 'reverb', tx('organ.riverbero'));
        }

        // Leslie dal vivo: rampe e freno dei due rotori, i due filtri della tromba (manuale superiore).
        var leslieBox = null;
        if (lay.full) {
            leslieBox = el('details', 'og-more');
            leslieBox.appendChild(el('summary', 'og-learn-title', tx('organ.leslie_avanzato')));
            box.appendChild(leslieBox);
        }
        loadSetup(api).then(function () {
            if (dead || !setup.data) return;
            if (odKnobs) {
                setupKnob(odKnobs, 'overdrive.inputgain', tx('organ.k_in'), tx('organ.k_in_aiuto'));
                setupKnob(odKnobs, 'overdrive.outputgain', tx('organ.k_out'), tx('organ_setup.h_od_out'));
                setupKnob(odKnobs, 'xov.ctl_biased', tx('organ.k_bias'), tx('organ_setup.h_od_bias'));
                setupKnob(odKnobs, 'xov.ctl_biased_gfb', tx('organ.k_gfb'), tx('organ_setup.h_od_gfb'));
                setupKnob(odKnobs, 'xov.ctl_sagtobias', tx('organ.k_sag'), tx('organ_setup.h_od_sag'));
            }
            if (leslieBox) {
                [['horn', 'organ_setup.tromba'], ['drum', 'organ_setup.tamburo']].forEach(function (r) {
                    var row = group(tx(r[1]), 'og-sub', leslieBox);
                    setupKnob(row, 'whirl.' + r[0] + '.acceleration', tx('organ.k_up'));
                    setupKnob(row, 'whirl.' + r[0] + '.deceleration', tx('organ.k_down'));
                    setupKnob(row, 'whirl.' + r[0] + '.brakepos', tx('organ.k_brake'), tx('organ_setup.h_brake'));
                });
                ['a', 'b'].forEach(function (f, i) {
                    var row = group(tx('organ.tromba_filtro', { n: i + 1 }), 'og-sub', leslieBox);
                    var pre = 'whirl.horn.filter.' + f + '.';
                    setupKnob(row, pre + 'type', tx('organ.k_type'));
                    setupKnob(row, pre + 'hz', tx('organ.k_hz'));
                    setupKnob(row, pre + 'q', tx('organ.k_q'));
                    setupKnob(row, pre + 'gain', tx('organ.k_gain'));
                });
            }
            refresh();
        });

        /* ── MIDI learn ── */
        var learnBox = el('details', 'og-learn');
        learnBox.appendChild(el('summary', 'og-learn-title', tx('organ.assegna')));
        learnBox.appendChild(el('p', 'pp-note', tx('organ.assegna_aiuto')));
        var learnList = el('div', 'og-learn-list');
        learnBox.appendChild(learnList);
        var reset = el('button', 'pp-btn', tx('organ.ripristina'));
        reset.type = 'button';
        reset.addEventListener('click', function () { midi({ reset: true }); });
        learnBox.appendChild(reset);
        box.appendChild(learnBox);

        function midi(body) {
            api.request('POST', '/api/organ/midi', body).then(function (r) {
                if (dead) return;
                if (!r.ok) { opts.say(opts.errorText(r), 'error'); return; }
                drawMidi(r.body);
            });
        }
        var learnTimer = null;
        function drawMidi(m) {
            if (dead || !m || !m.targets) return;
            learnList.textContent = '';
            clearTimeout(learnTimer);
            // l'attesa scade sul server dopo 20 s: la lista si rilegge subito dopo
            if (m.learning) learnTimer = setTimeout(function () { if (!dead) load(); }, 21000);
            m.targets.forEach(function (target) {
                var a = assignedTo(m.midi_map, target);
                var row = el('div', 'og-learn-row');
                row.appendChild(el('span', 'og-learn-name', targetLabel(target)));
                row.appendChild(el('span', 'og-learn-cc', a ? 'CC' + a.cc : '—'));
                function act(label, pressed, fn) {
                    var b = el('button', 'pp-btn og-btn', label);
                    b.type = 'button';
                    if (pressed !== null) b.setAttribute('aria-pressed', pressed ? 'true' : 'false');
                    b.addEventListener('click', fn);
                    row.appendChild(b);
                }
                var waiting = m.learning === target;
                act(waiting ? tx('organ.muovi') : tx('organ.impara'), waiting, function () { midi({ learn: waiting ? null : target }); });
                if (a) {
                    if (target.indexOf('drawbar.') !== 0) {
                        act(a.mode === 'press' ? tx('organ.a_pressione') : tx('organ.segue_valore'), null, function () {
                            midi({ target: target, cc: a.cc, mode: a.mode === 'press' ? 'abs' : 'press' });
                        });
                    }
                    act('✕', null, function () { midi({ target: target, cc: null }); });
                }
                learnList.appendChild(row);
            });
        }
        midiListeners.push(drawMidi);

        function refresh() {
            if (dead || !values) return;           // le leve trascinate ora non si toccano (`dragging`)
            painters.forEach(function (p) { p(); });
        }
        listeners.push(refresh);
        setupListeners.push(refresh);
        var unsubPresets = presets.on(refresh);
        presets.load(api, false);

        if (!subscribed && api.on) {
            subscribed = true;
            api.on('organ_changed', function (m) { if (m && m.values) publish(m.values, m.origin); });
            api.on('organ_midi', function (m) { midiListeners.slice().forEach(function (fn) { fn(m); }); });
        }
        function load() {
            api.request('GET', '/api/organ').then(function (r) {
                if (dead) return;
                if (!r.ok || !r.body || !r.body.values) { opts.say(opts.errorText(r), 'error'); return; }
                values = r.body.values;
                publish({}, 'load');              // tutti i pannelli e chi segue i valori (watch)
                drawMidi(r.body);
                if (!r.body.enabled && !box.querySelector('.pp-note-warn')) box.insertBefore(el('p', 'pp-note pp-note-warn', tx('organ.spento')), box.firstChild);
            });
        }
        load();

        return {
            refreshTracks: paintTracks,
            destroy: function () {
                coal.flush();
                setupCoal.flush();
                dead = true;
                listeners = listeners.filter(function (f) { return f !== refresh; });
                setupListeners = setupListeners.filter(function (f) { return f !== refresh; });
                unsubPresets();
                midiListeners = midiListeners.filter(function (f) { return f !== drawMidi; });
                clearTimeout(learnTimer);
            }
        };
    }

    /* ══════════════════ Valori per chi non monta un pannello (il mobile dell'organo nel mixer di Suona) ══════════════════ */

    // fn(valori) a ogni cambio, dopo che un pannello o la console li ha letti. -> annulla
    function watch(fn) {
        function w() { if (values) fn(values); }
        listeners.push(w);
        setupListeners.push(w);
        w();
        return function () {
            listeners = listeners.filter(function (f) { return f !== w; });
            setupListeners = setupListeners.filter(function (f) { return f !== w; });
        };
    }
    function setupValues() { return setup.values; }

    /* ══════════════════ Console a tutto schermo (#ms-panel-organ-console) ══════════════════ */

    function stateParts(state) {
        var out = [];
        for (var i = 0; i < 16; i++) out.push(state && state.getPart ? state.getPart(i) : null);
        return out;
    }
    function activeFn(state) {
        var daw = state && state.get ? state.get('daw') : null;
        var a = daw && daw.track_active;
        return function (i) {
            if (!a) return true;
            var v = a[String(i)];
            if (v === undefined) v = a[i];
            return v === undefined ? true : !!v;
        };
    }
    function tracksNow(state) { return organTracks(stateParts(state), activeFn(state)); }

    // Aggiunge una traccia per ogni manuale in `channels` (le rotte di "+ Aggiungi traccia" e della sorgente), in fila.
    // -> {added: [{part, channel}], error: risposta fallita | null}
    function addManuals(api, state, channels) {
        var added = [];
        return (channels || []).reduce(function (prev, ch) {
            return prev.then(function (fail) {
                if (fail) return fail;
                return api.request('POST', '/api/daw/track/add', {}).then(function (r) {
                    if (!r.ok) return r;
                    var t = r.body.channel;
                    return api.request('PATCH', '/api/parts/' + t, { destination: { kind: 'external', device_alias: ORGAN_ALIAS, channel: ch }, monitor: true })
                        .then(function (r2) {
                            if (!r2.ok) return r2;
                            if (r2.body && r2.body.part && state && state.mergePartsUpdate) {
                                state.mergePartsUpdate({ parts: [r2.body.part], runtime: r2.body.runtime ? [r2.body.runtime] : undefined, conflicts: r2.body.conflicts });
                            }
                            added.push({ part: t, channel: ch });
                            return null;
                        });
                });
            });
        }, Promise.resolve(null)).then(function (fail) {
            return api.request('GET', '/api/daw/state').then(function (r) {
                if (r.ok && r.body && r.body.data && state && state.ingestDawState) state.ingestDawState(r.body.data);
                return { added: added, error: fail || null };
            });
        });
    }
    function reportAdded(opts, res) {
        if (res.error) { opts.say(tx('organ.aggiunta_fallita', { msg: opts.errorText(res.error) }), 'error'); return; }
        if (res.added.length) {
            opts.say(tx('organ.aggiunte', { list: res.added.map(function (a) { return (a.part + 1) + ' (' + tx(MANUAL_KEYS[MANUALS[a.channel]]) + ')'; }).join(', ') }), 'ok');
        }
    }

    // Console dentro `host` (pannello a tutto schermo o fascia di Suona). opts come mount (partId facoltativo, api,
    // createKnob, createCoalescer, say, errorText) + state facoltativo. -> {destroy, refreshTracks}
    function mountConsole(host, opts) {
        var state = opts.state || (root.MatSynth || {}).state;
        function partFor() {
            if (isOrganPart(state && state.getPart ? state.getPart(opts.partId) : null)) return opts.partId;
            var tr = tracksNow(state);
            var first = tr[0].concat(tr[1], tr[2])[0];
            return first === undefined ? opts.partId : first;
        }
        var ui = mount(host, Object.assign({}, opts, {
            console: true, partFor: partFor,
            tracks: function () { return tracksNow(state); },
            addManuals: function (channels) {
                return addManuals(opts.api, state, channels).then(function (res) { reportAdded(opts, res); return res; });
            }
        }));
        var unsub = state && state.subscribe ? [state.subscribe('parts', ui.refreshTracks), state.subscribe('daw', ui.refreshTracks)] : [];
        return { refreshTracks: ui.refreshTracks, destroy: function () { ui.destroy(); unsub.forEach(function (f) { f(); }); } };
    }

    var consoleInst = null;
    // Pulsante "Console organo" del pannello della traccia: se la vista ha la console in pagina (Suona) ci si
    // arriva, altrimenti si apre il pannello a tutto schermo.
    function openConsole(opts) {
        var d = root.document, MS = root.MatSynth || {};
        var inPage = d.getElementById('lv-organ');
        if (inPage && !inPage.hidden && inPage.offsetParent !== null) {
            if (inPage.scrollIntoView) inPage.scrollIntoView({ behavior: 'smooth', block: 'start' });
            return true;
        }
        var panel = d.getElementById('ms-panel-organ-console'), body = d.getElementById('oc-body');
        if (!panel || !body || !opts || !opts.api) return false;
        if (consoleInst) consoleInst.destroy();
        body.textContent = '';
        consoleInst = mountConsole(body, opts);
        if (MS.shell && MS.shell.openPanel) MS.shell.openPanel('organ-console');
        else panel.hidden = false;
        return true;
    }

    /* ══════════════════ Scelta della disposizione (prima volta che una traccia passa all'organo) ══════════════════ */

    // -> Promise<'one'|'two'|'full'|null>. Senza dialoghi in pagina: 'one' (com'era prima).
    function choosePlan() {
        var d = root.document, dlg = root.MatSynth && root.MatSynth.dialogs;
        if (!dlg || !dlg.custom) return Promise.resolve('one');
        return dlg.custom({
            title: tx('organ.scegli_titolo'), wide: true,
            build: function (done) {
                function el(tag, cls, text) {
                    var n = d.createElement(tag);
                    if (cls) n.className = cls;
                    if (text !== undefined) n.textContent = text;
                    return n;
                }
                var list = el('div', 'og-plans');
                var first = null;
                [['one', 'organ.scelta_una', 'organ.scelta_una_aiuto'], ['two', 'organ.scelta_due', 'organ.scelta_due_aiuto'],
                    ['full', 'organ.scelta_tutto', 'organ.scelta_tutto_aiuto']].forEach(function (o) {
                    var b = el('button', 'og-plan og-plan-' + o[0]);
                    b.type = 'button';
                    var pics = el('span', 'og-plan-pics');
                    PLANS[o[0]].forEach(function (ch) { pics.appendChild(picture(d, MANUALS[ch])); });
                    b.appendChild(pics);
                    b.appendChild(el('strong', 'og-plan-name', tx(o[1])));
                    b.appendChild(el('small', 'og-plan-help', tx(o[2])));
                    b.addEventListener('click', function () { done(o[0]); });
                    list.appendChild(b);
                    if (!first) first = b;
                });
                var cancel = el('button', 'lv-btn', tx('part_panel.annulla'));
                cancel.type = 'button';
                cancel.addEventListener('click', function () { done(null); });
                return { body: [el('p', '', tx('organ.scegli_aiuto')), list, el('p', 'lv-dlg-hint', tx('organ.scegli_dopo'))],
                    actions: [cancel], focus: first, dismiss: function () { done(null); } };
            }
        });
    }
    // Dopo che la parte `partId` e' passata all'organo: se e' l'unica traccia dell'organo propone la disposizione e
    // aggiunge le tracce mancanti. opts: {api, state, say, errorText}.
    function offerPlan(opts) {
        var tr = tracksNow(opts.state);
        if (tr[0].length + tr[1].length + tr[2].length > 1) return Promise.resolve(null);
        return choosePlan().then(function (plan) {
            var missing = plan ? missingManuals(tracksNow(opts.state), plan) : [];
            if (!missing.length) return null;
            return addManuals(opts.api, opts.state, missing).then(function (res) { reportAdded(opts, res); return res; });
        });
    }

    return { layout: layout, manualShape: manualShape, organTracks: organTracks, missingManuals: missingManuals,
        addManuals: addManuals, openConsole: openConsole, watch: watch, setupValues: setupValues, FEET: FEET, TONES: TONES, mountConsole: mountConsole, offerPlan: offerPlan, targetLabel: targetLabel, assignedTo: assignedTo, barFromDrag: barFromDrag, barFromKey: barFromKey,
        presets: presets, presetGroups: presetGroups, filterPresets: filterPresets, presetIndex: presetIndex, knobText: knobText, mount: mount };
});
