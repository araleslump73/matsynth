/* MatSynth - fx_card.js
 * Scheda di un effetto di matfx (EQ a 3 bande, riverbero o pedale da chitarra: fx_pedals.js), la stessa in Suona (pannello Effetti) e nella patchbay della
 * finestra Collegamenti. Le manopole mandano POST /api/fx/<id>: una richiesta alla volta per scheda (l'ultimo valore
 * vince), su disco solo a manopola rilasciata (`save`).
 *
 * create({ inst, title, api, say(msg, kind), onBlocked(), errorText(r), onToggle(on), onParams(params), compact (predefinito
 *          vero), presets (mostra i preset: chip + Salva, o un menu se compatta), sourceLabel(id), modeSwitch (riverbero:
 *          selettore Insert/Send nella scheda), sendSources() (in send: un cursore 0-100 per ognuna di queste sorgenti, anche
 *          a zero, invece che solo per quelle gia' mandate) }) -> { el, id, type, update(inst, enabled) }
 * `enabled` = manopole usabili (matfx presente). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.fxCard = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var isNode = typeof module === 'object' && module.exports;
    var tx = (isNode ? require('./i18n.js') : root.MatSynth.i18n).t;
    var P = isNode ? require('./fx_pedals.js') : root.MatSynth.fxPedals;

    // Parametri del riverbero (0..1 sul server, 0..100 sulla manopola): chiave, testo, colore.
    var REV = [['mix', 'live.rev_mix', '#6fb6ff'], ['decay', 'live.rev_durata', '#b794ff'], ['damp', 'live.rev_scuro', '#ff9f43'],
        ['pre', 'live.rev_pre', '#4cd99a'], ['lowcut', 'live.rev_lowcut', '#ff6b9d']];

    // 0..1 -> 0..100 della manopola (knobClamp di part_panel arrotonda a intero: qui non va bene).
    function unit100(v) { v = Number(v); return isFinite(v) ? Math.round(Math.max(0, Math.min(1, v)) * 100) : 0; }

    function revFormat(key, v) {
        if (key === 'pre') return Math.round(v) + ' ms';
        if (key === 'lowcut') return Math.round(20 * Math.pow(25, v / 100)) + ' Hz';
        return Math.round(v) + '%';
    }

    // Due corpi di POST /api/fx/<id> in coda diventano uno: l'ultimo valore vince, `save` resta se uno lo chiedeva.
    function merge(a, b) {
        var out = Object.assign({}, a, b);
        if (a.params || b.params) out.params = Object.assign({}, a.params, b.params);
        out.save = !!(a.save || b.save);
        return out;
    }

    function create(opts) {
        var doc = root.document, pp = root.MatSynth.partPanel;
        var inst = opts.inst, title = opts.title;
        var card = { id: inst.id, type: inst.type, busy: false, pending: null, enabled: false };
        var say = opts.say || function () {};
        var errText = opts.errorText || function () { return tx('routing.errore'); };
        function push(body) {
            if (card.busy) { card.pending = card.pending ? merge(card.pending, body) : body; return; }
            card.busy = true;
            opts.api.request('POST', '/api/fx/' + card.id, body).then(function (r) {
                card.busy = false;
                if (!r.ok) say(title + ': ' + errText(r), 'error');
                var next = card.pending;
                card.pending = null;
                if (next) push(next);
            });
        }
        card.push = push;
        card.on = inst.on === true;
        // Tasto di accensione nell'intestazione (uguale per EQ e riverbero): spento = l'effetto si salta (bypass).
        function power(head) {
            var b = doc.createElement('button');
            b.type = 'button';
            b.className = 'fx-power';
            b.setAttribute('aria-label', tx('routing.fx_acceso') + ' / ' + tx('routing.fx_spento') + ': ' + title);
            b.innerHTML = '<i class="fas fa-power-off" aria-hidden="true"></i>';
            b.addEventListener('click', function (e) {
                e.stopPropagation();
                if (!card.enabled) { if (opts.onBlocked) opts.onBlocked(); return; }
                card.on = !card.on;
                paintPower();
                push({ on: card.on });
                if (opts.onToggle) opts.onToggle(card.on);
            });
            head.insertBefore(b, head.firstChild);
            card.powerBtn = b;
        }
        function paintPower() {
            if (!card.powerBtn) return;
            card.powerBtn.setAttribute('aria-pressed', card.on ? 'true' : 'false');
            card.el.classList.toggle('is-bypassed', !card.on);
        }

        function h(tag, cls, text) { var n = doc.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text; return n; }
        var coreUpdate;
        if (inst.type === 'eq') {
            var ui = root.MatSynth.studioAudio.eqCard({ compact: opts.compact !== false, title: title, help: tx('live.eq_aiuto'), onBlocked: opts.onBlocked,
                send: function (slot, body, final) {          // eqCard ha gia' la sua coda per banda
                    return opts.api.request('POST', '/api/fx/' + slot, { params: body.eq, save: !!final }).then(function (r) {
                        if (!r.ok) say(title + ': ' + errText(r), 'error');
                        return r;
                    });
                } });
            card.el = ui.el;
            power(card.el.querySelector('.au-eq-head'));
            coreUpdate = function (i, enabled) {
                var eq = {};
                ['low', 'mid', 'high'].forEach(function (k) { eq[k] = Math.max(-12, Math.min(12, Number(i.params[k]) || 0)); });
                ui.update({ id: i.id, eq: eq }, !enabled);
            };
        } else if (P.isPedal(inst.type)) buildPedal();
        else buildRev();
        return finish();

        /* Pedale da chitarra (comp, drive, cab, chorus, phaser, trem, delay): custodia colorata con LED, visualizzazione
         * viva (SVG di fx_pedals.js, animata solo da CSS), scelte a bottoni, manopole e pedale a pestone per accendere. */
        function buildPedal() {
            var type = inst.type, color = P.color(type), specs = P.PARAMS[type];
            var el = h('div', 'au-eq fx-pedal fx-pedal-' + type + (opts.compact !== false ? ' fx-pedal-compact' : ' fx-wide'));
            el.style.setProperty('--pc', color);
            el.setAttribute('role', 'group');
            el.setAttribute('aria-label', title);
            el.title = tx(P.helpKey(type));
            var head = h('div', 'au-eq-head fx-pedal-head');
            var icon = h('span', 'au-eq-icon fx-pedal-ico');
            icon.setAttribute('aria-hidden', 'true');
            icon.appendChild(h('i', 'fas ' + P.icon(type)));
            head.appendChild(icon);
            head.appendChild(h('span', 'au-eq-title', title));
            var badge = h('span', 'au-eq-badge', '');
            head.appendChild(badge);
            head.appendChild(h('span', 'fx-led'));
            el.appendChild(head);
            card.el = el;
            power(head);
            card.foot = h('div', 'fx-foot');                // il tasto di accensione diventa il pedale a pestone, in fondo
            card.foot.appendChild(card.powerBtn);
            var vizBox = h('div', 'fxv-box');
            el.appendChild(vizBox);
            var grText = null;
            if (type === 'comp') {
                grText = h('span', 'fxv-grtxt', '');
                grText.title = tx('fxp.gr');
                vizBox.appendChild(grText);
            }
            var optRow = h('div', 'fx-opts');
            var knobRow = h('div', 'au-eq-knobs fx-pedal-knobs');
            var knobs = {}, segs = {}, vizSig = null;
            specs.forEach(function (d) {
                if (d.choice) {
                    var seg = h('div', 'fx-seg');
                    seg.setAttribute('role', 'group');
                    seg.setAttribute('aria-label', tx(d.label));
                    var bs = d.choice.map(function (c) {
                        var b = h('button', 'fx-seg-b', tx(c[1]));
                        b.type = 'button';
                        b.addEventListener('click', function () {
                            if (!card.enabled) { if (opts.onBlocked) opts.onBlocked(); return; }
                            var p = {};
                            p[d.key] = c[0] / 100;
                            card.inst = Object.assign({}, card.inst, { params: Object.assign({}, card.inst.params, p) });
                            push({ params: p, save: true });
                            card.update(card.inst, card.enabled);
                            if (opts.onParams) opts.onParams(card.inst.params);
                        });
                        seg.appendChild(b);
                        return b;
                    });
                    optRow.appendChild(seg);
                    segs[d.key] = { buttons: bs, choice: d.choice };
                    return;
                }
                var k = pp.createKnob({ label: tx(d.label), ariaLabel: title + ' ' + tx(d.label), min: 0, max: 100,
                    def: unit100(inst.params[d.key]), color: d.color, format: d.fmt,
                    onChange: function (v, final) {
                        var p = {};
                        p[d.key] = v / 100;
                        push({ params: p, save: !!final });
                        card.inst.params[d.key] = v / 100;
                        paintViz();                           // la visualizzazione segue la manopola mentre la trascini
                    },
                    onBlocked: opts.onBlocked });
                var wrap = h('div', 'au-eq-band');
                wrap.appendChild(k.el);
                knobRow.appendChild(wrap);
                knobs[d.key] = k;
            });
            if (optRow.childNodes.length) el.appendChild(optRow);
            el.appendChild(knobRow);
            function paintViz() {
                var p = card.inst ? card.inst.params : inst.params;
                var sig = specs.map(function (d) { return Math.round((Number(p[d.key]) || 0) * 100); }).join(',');
                if (sig === vizSig) return;
                vizSig = sig;
                var old = vizBox.querySelector('svg');
                var tmp = h('div');
                tmp.innerHTML = P.viz(type, p);                // solo numeri e classi nostre: niente testo dell'utente
                var svg = tmp.firstChild;
                if (!svg) return;
                if (old) vizBox.replaceChild(svg, old); else vizBox.insertBefore(svg, vizBox.firstChild);
                if (type === 'comp') paintGr(card.gr || 0);
            }
            function paintGr(db) {                            // barra a destra: 0 dB = vuota, -24 dB = piena
                card.gr = db;
                var bar = vizBox.querySelector('.fxv-gr');
                if (bar) {
                    var hh = Math.min(1, Math.max(0, -db / 24)) * 44;
                    bar.setAttribute('height', String(Math.round(hh * 10) / 10));
                }
                if (grText) grText.textContent = db < -0.4 ? Math.round(db * 10) / 10 + ' dB' : '';
            }
            // Meter del compressore: una richiesta ogni 160 ms solo mentre la scheda e' in pagina, accesa e visibile.
            // Come il Master di Live: la richiesta successiva parte solo a risposta arrivata (mai due insieme).
            var meterTimer = null, meterOn = false;
            function meterWanted() { return type === 'comp' && card.on && card.enabled && card.el.isConnected && !doc.hidden; }
            function meterTick() {
                meterTimer = null;
                if (!meterOn) return;
                if (!meterWanted()) { meterTimer = root.setTimeout(meterTick, 400); return; }     // in pausa: ricontrolla piano
                opts.api.request('GET', '/api/fx/' + card.id + '/meter').then(function (r) {
                    if (!meterOn) return;
                    paintGr(r.ok && r.body && typeof r.body.gr === 'number' ? r.body.gr : 0);
                    meterTimer = root.setTimeout(meterTick, 160);
                });
            }
            function meterSync() {
                var want = type === 'comp' && card.on && card.enabled;
                if (want && !meterOn) { meterOn = true; meterTimer = root.setTimeout(meterTick, 0); }
                else if (!want && meterOn) { meterOn = false; if (meterTimer) root.clearTimeout(meterTimer); meterTimer = null; paintGr(0); }
            }
            card.stopPedal = function () { meterOn = false; if (meterTimer) root.clearTimeout(meterTimer); meterTimer = null; };
            coreUpdate = function (i, enabled) {
                specs.forEach(function (d) {
                    if (d.choice) {
                        var sg = segs[d.key], v = (Number(i.params[d.key]) || 0) * 100, best = 0, bd = 1e9;
                        sg.choice.forEach(function (c, n) { var dd = Math.abs(c[0] - v); if (dd < bd) { bd = dd; best = n; } });
                        sg.buttons.forEach(function (b, n) { b.setAttribute('aria-pressed', n === best ? 'true' : 'false'); b.disabled = !enabled; });
                        return;
                    }
                    if (!knobs[d.key].dragging()) knobs[d.key].set(unit100(i.params[d.key]));
                    knobs[d.key].setEnabled(enabled);
                });
                el.classList.toggle('is-on', i.on === true);
                el.classList.toggle('is-disabled', !enabled);
                var t = (i.mode === 'send' ? tx('live.fx_send') + ' \u00b7 ' : '') + (i.on ? tx('live.rev_on') : tx('live.rev_off'));
                if (badge.textContent !== t) badge.textContent = t;
                paintViz();
                meterSync();
            };
        }

        function buildRev() {
            var el = h('div', 'au-eq lv-rev' + (opts.compact !== false ? ' au-eq-compact' : ' fx-wide'));
            el.setAttribute('role', 'group');
            el.setAttribute('aria-label', title);
            el.title = tx('live.rev_aiuto');
            var head = h('div', 'au-eq-head lv-rev-head');
            var icon = h('span', 'au-eq-icon');
            icon.setAttribute('aria-hidden', 'true');
            icon.appendChild(h('i', 'fas fa-water'));
            head.appendChild(icon);
            head.appendChild(h('span', 'au-eq-title', title));
            var badge = h('span', 'au-eq-badge', '');
            head.appendChild(badge);
            el.appendChild(head);
            card.el = el;
            power(head);
            var row = h('div', 'au-eq-knobs lv-rev-knobs');
            el.appendChild(row);
            var knobs = {};
            REV.forEach(function (d) {
                var k = pp.createKnob({ label: tx(d[1]), ariaLabel: title + ' ' + tx(d[1]), min: 0, max: 100,
                    def: unit100(inst.params[d[0]]), color: d[2],
                    format: function (v) { return revFormat(d[0], v); },
                    onChange: function (v, final) {
                        var p = {};
                        p[d[0]] = v / 100;
                        push({ params: p, save: !!final });
                    },
                    onBlocked: opts.onBlocked });
                var wrap = h('div', 'au-eq-band');
                wrap.appendChild(k.el);
                row.appendChild(wrap);
                knobs[d[0]] = k;
            });
            coreUpdate = function (i, enabled) {
                Object.keys(knobs).forEach(function (k) {
                    if (!knobs[k].dragging()) knobs[k].set(unit100(i.params[k]));
                    knobs[k].setEnabled(enabled);
                });
                el.classList.toggle('is-on', i.on === true);
                el.classList.toggle('is-disabled', !enabled);
                var t = (i.mode === 'send' ? tx('live.fx_send') + ' · ' : '') + (i.on ? tx('live.rev_on') : tx('live.rev_off'));
                if (badge.textContent !== t) badge.textContent = t;
            };
        }

        /* ── Parti comuni: livelli dei send (in modo send) e preset ── */
        function finish() {
            card.inst = inst;                              // prima di tutto: i preset gia' in memoria si disegnano subito
            var extras = h('div', 'fx-extras');
            card.el.appendChild(extras);
            if (card.foot) card.el.appendChild(card.foot);       // il pedale a pestone sta in fondo, sotto preset e send
            var modeSeg = null, modeBtns = {};
            if (opts.modeSwitch && P.sendOk(card.type)) {      // Insert (in serie) / Send (in parallelo, livello per sorgente)
                modeSeg = h('div', 'fx-mode');
                modeSeg.setAttribute('role', 'group');
                modeSeg.setAttribute('aria-label', tx('patch.modo'));
                [['insert', 'patch.insert', 'fxc.modo_insert'], ['send', 'patch.send', 'fxc.modo_send']].forEach(function (m) {
                    var b = h('button', 'fx-mode-b', tx(m[1]));
                    b.type = 'button';
                    b.title = tx(m[2]);
                    b.addEventListener('click', function () {
                        if (!card.enabled) { if (opts.onBlocked) opts.onBlocked(); return; }
                        if (card.inst.mode === m[0]) return;
                        card.inst = Object.assign({}, card.inst, { mode: m[0] });
                        push({ mode: m[0] });
                        card.update(card.inst, card.enabled);
                    });
                    modeSeg.appendChild(b);
                    modeBtns[m[0]] = b;
                });
                extras.appendChild(modeSeg);
            }
            function drawMode(i) {
                Object.keys(modeBtns).forEach(function (k) {
                    modeBtns[k].setAttribute('aria-pressed', i.mode === k ? 'true' : 'false');
                    modeBtns[k].disabled = !card.enabled;
                });
            }
            var sendBox = h('div', 'fx-sends'), sendSig = null, sliders = {};
            sendBox.setAttribute('role', 'group');
            sendBox.setAttribute('aria-label', tx('fxc.livelli_send'));
            extras.appendChild(sendBox);
            function drawSends(i) {
                var all = i.mode === 'send' && opts.sendSources ? opts.sendSources() || [] : null;
                var srcs = i.mode !== 'send' ? [] : all ? all.slice() : Object.keys(i.sends || {}).filter(function (k) { return i.sends[k] > 0; });
                if (all) Object.keys(i.sends || {}).forEach(function (k) { if (i.sends[k] > 0 && srcs.indexOf(k) < 0) srcs.push(k); });
                sendBox.hidden = !srcs.length;
                var sig = srcs.join(',');
                if (sig !== sendSig) {
                    sendSig = sig;
                    sendBox.textContent = '';
                    sliders = {};
                    if (srcs.length) sendBox.appendChild(h('div', 'fx-sends-t', tx('fxc.livelli_send')));
                    srcs.forEach(function (src) {
                        var row = h('label', 'fx-send');
                        row.appendChild(h('span', 'fx-send-l', opts.sourceLabel ? opts.sourceLabel(src) : src));
                        var sl = doc.createElement('input');
                        sl.type = 'range';
                        sl.min = all ? '0' : '1';                  // a zero la sorgente non entra nel riverbero
                        sl.max = '100';
                        sl.setAttribute('aria-label', tx('fxc.livello_di', { nome: opts.sourceLabel ? opts.sourceLabel(src) : src }));
                        var v = h('output', 'fx-send-v', '');
                        function send(final) {
                            if (!card.enabled) { if (opts.onBlocked) opts.onBlocked(); return; }
                            var sends = Object.assign({}, card.inst.sends);
                            sends[src] = +sl.value / 100;
                            card.inst.sends = sends;
                            v.textContent = sl.value + '%';
                            row.classList.toggle('is-zero', +sl.value === 0);
                            push({ sends: sends, save: !!final });
                        }
                        sl.addEventListener('input', function () { sl.dragging = true; send(false); });
                        sl.addEventListener('change', function () { sl.dragging = false; send(true); });
                        row.appendChild(sl);
                        row.appendChild(v);
                        sendBox.appendChild(row);
                        sliders[src] = { sl: sl, v: v };
                    });
                }
                srcs.forEach(function (src) {
                    var s2 = sliders[src];
                    if (!s2 || s2.sl.dragging) return;
                    s2.sl.value = String(Math.round((i.sends[src] || 0) * 100));
                    s2.v.textContent = s2.sl.value + '%';
                    s2.sl.parentNode.classList.toggle('is-zero', !(i.sends[src] > 0));
                    s2.sl.disabled = !card.enabled;
                });
            }

            var store = opts.presets ? presetStore(opts.api) : null, presetBox = null, unsub = null;
            function samePreset(p) {
                return Object.keys(p.params).every(function (k) { return Math.abs((Number(card.inst.params[k]) || 0) - p.params[k]) < 0.0051; });
            }
            function applyPreset(p) {
                if (!card.enabled) { if (opts.onBlocked) opts.onBlocked(); return; }
                card.inst = Object.assign({}, card.inst, { params: Object.assign({}, card.inst.params, p.params) });
                push({ params: p.params, save: true });
                card.update(card.inst, card.enabled);
                if (opts.onParams) opts.onParams(card.inst.params);
            }
            function drawPresets() {
                if (!presetBox) return;
                var list = store.get(card.type);
                presetBox.textContent = '';
                if (opts.compact !== false) {                     // in Suona: un menu, per non allargare la strip
                    var sel = doc.createElement('select');
                    sel.className = 'fx-preset-sel';
                    sel.setAttribute('aria-label', tx('fxc.preset'));
                    var none = doc.createElement('option');
                    none.value = '';
                    none.textContent = tx('fxc.preset') + '…';
                    sel.appendChild(none);
                    list.forEach(function (p) {
                        var o = doc.createElement('option');
                        o.value = p.id;
                        o.textContent = (p.user ? '★ ' : '') + presetName(p, card.type);
                        if (samePreset(p)) o.selected = true;
                        sel.appendChild(o);
                    });
                    sel.disabled = !card.enabled;
                    sel.addEventListener('change', function () {
                        var p = list.filter(function (x) { return x.id === sel.value; })[0];
                        if (p) applyPreset(p);
                    });
                    presetBox.appendChild(sel);
                    return;
                }
                var chips = h('div', 'fx-chips');
                chips.setAttribute('role', 'group');
                chips.setAttribute('aria-label', tx('fxc.preset'));
                list.forEach(function (p) {
                    var wrap = h('span', 'fx-chip-wrap' + (p.user ? ' is-user' : ''));
                    var b = h('button', 'fx-chip', presetName(p, card.type));
                    b.type = 'button';
                    b.setAttribute('aria-pressed', samePreset(p) ? 'true' : 'false');
                    b.addEventListener('click', function () { applyPreset(p); });
                    wrap.appendChild(b);
                    if (p.user) {
                        var x = h('button', 'fx-chip-x');
                        x.type = 'button';
                        x.setAttribute('aria-label', tx('fxc.cancella_preset', { nome: p.name }));
                        x.innerHTML = '<i class="fas fa-times" aria-hidden="true"></i>';
                        x.addEventListener('click', function () { store.remove(p.id).then(function (r) { if (!r.ok) say(errText(r), 'error'); }); });
                        wrap.appendChild(x);
                    }
                    chips.appendChild(wrap);
                });
                presetBox.appendChild(chips);
                var form = h('form', 'fx-save');
                var name = doc.createElement('input');
                name.type = 'text';
                name.maxLength = 32;
                name.placeholder = tx('fxc.nome_preset');
                name.setAttribute('aria-label', tx('fxc.nome_preset'));
                var save = h('button', 'fx-save-b', tx('fxc.salva_preset'));
                save.type = 'submit';
                form.appendChild(name);
                form.appendChild(save);
                form.addEventListener('submit', function (e) {
                    e.preventDefault();
                    if (!name.value.trim()) { name.focus(); return; }
                    store.save(card.id, name.value).then(function (r) {
                        if (!r.ok) say(errText(r), 'error'); else { name.value = ''; say(tx('fxc.preset_salvato'), 'info'); }
                    });
                });
                presetBox.appendChild(form);
            }
            if (store) {
                presetBox = h('div', 'fx-presets');
                extras.appendChild(presetBox);
                unsub = store.subscribe(drawPresets);
                store.load();
            }
            card.destroy = function () { if (unsub) unsub(); if (card.stopPedal) card.stopPedal(); };
            card.update = function (i, enabled) {
                card.inst = Object.assign({}, i, { params: Object.assign({}, i.params), sends: Object.assign({}, i.sends) });
                card.enabled = enabled;
                card.on = i.on === true;
                paintPower();
                coreUpdate(i, enabled);
                drawMode(card.inst);
                drawSends(card.inst);
                if (store && store.ready()) drawPresets();
            };
            return card;
        }
    }

    // Nome di un preset di fabbrica nella lingua scelta, i tuoi col nome salvato (stessi id di fx_presets.FACTORY).
    var PRESET_KEYS_OLD = { flat: 'fxc.p_flat', warm: 'fxc.p_warm', bright: 'fxc.p_bright', presence: 'fxc.p_presence', smile: 'fxc.p_smile',
        thin: 'fxc.p_thin', room: 'fxc.p_room', plate: 'fxc.p_plate', hall: 'fxc.p_hall', church: 'fxc.p_church', ambient: 'fxc.p_ambient' };
    function presetName(p, type) {
        var k = p.user ? null : type && P.presetKey(type, p.id) || PRESET_KEYS_OLD[p.id];
        return k ? tx(k) : String(p.name || p.id);
    }

    // Elenco dei preset, uno per pagina: letto una volta, aggiornato con l'evento `fx_presets` (salvati altrove).
    var shared = null;
    function presetStore(api) {
        if (shared) return shared;
        var list = null, subs = [], loading = false;
        function set(p) { list = p; subs.slice().forEach(function (f) { f(); }); }
        if (api.on) api.on('fx_presets', function (m) { if (m && m.presets) set(m.presets); });
        shared = {
            ready: function () { return !!list; },
            get: function (type) { return list && Array.isArray(list[type]) ? list[type] : []; },
            load: function () {
                if (list || loading) { if (list) subs.forEach(function (f) { f(); }); return; }
                loading = true;
                api.request('GET', '/api/fx/presets').then(function (r) { loading = false; if (r.ok && r.body && r.body.presets) set(r.body.presets); });
            },
            subscribe: function (f) { subs.push(f); return function () { subs = subs.filter(function (g) { return g !== f; }); }; },
            save: function (fxId, name) {
                return api.request('POST', '/api/fx/presets', { fx_id: fxId, name: name }).then(function (r) { if (r.ok && r.body && r.body.presets) set(r.body.presets); return r; });
            },
            remove: function (pid) {
                return api.request('DELETE', '/api/fx/presets/' + encodeURIComponent(pid)).then(function (r) { if (r.ok && r.body && r.body.presets) set(r.body.presets); return r; });
            }
        };
        return shared;
    }

    return { create: create, merge: merge, revFormat: revFormat, unit100: unit100, presetName: presetName, REV: REV };
});
