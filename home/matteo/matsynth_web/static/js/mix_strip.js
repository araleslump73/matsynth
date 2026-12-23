/* MatSynth - mix_strip.js
 * Pezzi del Mixer condivisi con Suona e Studio:
 *  - knob(o): manopola ad arco (0..1) con trascinamento verticale (un rAF per fotogramma, gesto filtrato per il tocco),
 *    doppio clic = valore iniziale, tastiera. Le stesse classi mx-knob della Console.
 *  - sendsBlock(o): riga compatta "send" di una traccia: manopole Riverbero/Eco, effetti in serie (sola lettura) e il
 *    pulsante "Apri nel Mixer". Un solo stato condiviso (GET /api/mixer una volta + evento socket `mixer`).
 * La parte pura (valori, ritorni, catene, vista di una traccia) non tocca il DOM ed e' provata da tests/js/mix_strip.test.js. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.mixStrip = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var isNode = typeof module === 'object' && module.exports;
    var tx = (isNode ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    // Ritorni predefiniti (GarageBand: "Master Reverb / Master Echo"): tipo matfx, testo, colore (= fx_pedals.COLORS).
    var RETURNS = [{ type: 'rev', label: 'mixer.riverbero', color: '#b794ff', icon: 'fa-water' },
        { type: 'delay', label: 'mixer.eco', color: '#46e0a8', icon: 'fa-hourglass-half' }];
    var ARC = 270, R = 17;
    var DRAG_PX = 150, DRAG_PX_FINE = 600;

    function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }
    function clamp(v, a, b) { v = Number(v); return isFinite(v) ? Math.min(b, Math.max(a, v)) : a; }
    function pct(v) { return Math.round(clamp(v, 0, 1) * 100); }

    // Punto dell'arco a un certo angolo (gradi, 0 = in alto) nel riquadro 44x44 della manopola.
    function arcPoint(a) {
        var r = (a - 90) * Math.PI / 180;
        return { x: 22 + R * Math.cos(r), y: 22 + R * Math.sin(r) };
    }
    function arcPath(a0, a1) {
        function pt(a) { var p = arcPoint(a); return p.x.toFixed(2) + ' ' + p.y.toFixed(2); }
        var large = Math.abs(a1 - a0) > 180 ? 1 : 0;
        return 'M ' + pt(a0) + ' A ' + R + ' ' + R + ' 0 ' + large + ' ' + (a1 > a0 ? 1 : 0) + ' ' + pt(a1);
    }
    // Valore dal trascinamento verticale: verso l'alto sale; con Maiusc la corsa e' quattro volte piu' fine.
    function dragValue(v0, y0, y, fine) { return clamp(v0 + (y0 - y) / (fine ? DRAG_PX_FINE : DRAG_PX), 0, 1); }
    // Valore da un tasto (null se il tasto non conta).
    function keyValue(v, key, fine) {
        var step = fine ? 0.01 : 0.05;
        if (key === 'ArrowUp' || key === 'ArrowRight') return clamp(v + step, 0, 1);
        if (key === 'ArrowDown' || key === 'ArrowLeft') return clamp(v - step, 0, 1);
        if (key === 'Home') return 0;
        if (key === 'End') return 1;
        return null;
    }
    // Doppio clic: valore predefinito; se ci si e' gia' (e non e' zero) si azzera (o si centra se bipolare).
    function dblValue(v, def, bipolar) {
        return v > 0.001 && def !== undefined && Math.abs(v - def) < 0.01 ? (bipolar ? 0.5 : 0) : (def || 0);
    }

    function at(map, k) { if (!map) return undefined; var v = map[String(k)]; return v === undefined ? map[k] : v; }

    function engineOf(part) {
        var d = part && part.destination;
        if (!d || d.kind !== 'external') return 'pi';
        var known = ['mug73', 'organ', 'epiano', 'solina', 'mellotron', 'dx7', 'matdrum', 'amsynth', 'cguitar'];
        if (known.indexOf(d.device_alias) >= 0) return d.device_alias;
        var inAlias = part.input ? part.input.device_alias : null;
        return inAlias && d.device_alias === inAlias ? 'keyboard' : 'external';
    }
    // Sorgente JACK (chiave di jack_routes.SOURCES) di una traccia: le parti interne sono FluidSynth.
    function sourceKey(engine) { return engine === 'pi' ? 'fluidsynth' : (engine === 'audio' ? 'matape' : engine); }

    // Ritorni dalla risposta di /api/mixer: le istanze in modo send che esistono (si creano dal "+" Nuovo ritorno).
    // -> [{id, type, name, on, color, icon, params, exists}]
    function returnsOf(mixer) {
        var list = isObj(mixer) && Array.isArray(mixer.returns) ? mixer.returns : [];
        var out = list.map(function (r) {
            var def = RETURNS.filter(function (d) { return d.type === r.type; })[0];
            return { id: r.id, type: r.type, name: r.name || (def ? tx(def.label) : r.id), on: r.on !== false, exists: true,
                color: r.color || (def ? def.color : '#8892a6'), icon: def ? def.icon : 'fa-magic', params: r.params || {} };
        });
        return out;
    }

    // Effetti in serie di una sorgente: [{id, type, name, on, shared}] dalla risposta (mixer.chains[src] = {private:[id]}
    // o lista di istanze; mixer.instances o mixer.fx.instances per i dettagli).
    function chainOf(mixer, src) {
        if (!isObj(mixer)) return [];
        var all = Array.isArray(mixer.instances) ? mixer.instances : (isObj(mixer.fx) && Array.isArray(mixer.fx.instances) ? mixer.fx.instances : []);
        var by = {};
        all.forEach(function (i) { by[i.id] = i; });
        var c = isObj(mixer.chains) ? mixer.chains[src] : null;
        var ids = Array.isArray(c) ? c.map(function (x) { return isObj(x) ? x.id : x; })
            : isObj(c) ? (c.private || []).concat(c.shared || []) : [];
        var shared = isObj(c) && Array.isArray(c.shared) ? c.shared : [];
        return ids.map(function (id) {
            var i = by[id] || (Array.isArray(c) ? c.filter(function (x) { return isObj(x) && x.id === id; })[0] : null) || { id: id };
            return { id: id, type: i.type, name: i.name || '', on: i.on !== false, shared: shared.indexOf(id) >= 0 };
        });
    }

    function trackInfo(mixer, index) {
        var list = isObj(mixer) && Array.isArray(mixer.tracks) ? mixer.tracks : [];
        for (var i = 0; i < list.length; i++) if (list[i].index === index) return list[i];
        return null;
    }

    /* Risposta di GET /api/mixer -> forma usata qui: tracce con `index`, istanze e catene al primo livello,
     * `available` = matfx in funzione. */
    function normalize(body) {
        if (!isObj(body)) return { available: false };
        var out = Object.assign({}, body);
        out.tracks = (Array.isArray(body.tracks) ? body.tracks : []).map(function (t) {
            return Object.assign({}, t, { index: t.index !== undefined ? t.index : t.n });
        });
        var ins = isObj(body.inserts) ? body.inserts : {};
        var returns = Array.isArray(body.returns) ? body.returns : [];
        if (!out.instances) out.instances = (Array.isArray(ins.instances) ? ins.instances : []).concat(returns);
        if (!out.chains) out.chains = ins.chains || {};
        if (!Array.isArray(out.drawer)) out.drawer = Array.isArray(ins.drawer) ? ins.drawer : [];
        if (isObj(body.available)) out.available = body.available.matfx !== false && body.available.jack !== false;
        return out;
    }
    /* Delta (evento `mixer` con delta:true, risposta del PATCH): {tracks: {"<n>": {sends}}, returns?} sopra lo stato. */
    function mergeDelta(mixer, d) {
        var out = Object.assign({}, mixer);
        if (isObj(d.tracks)) {
            out.tracks = (mixer.tracks || []).map(function (t) {
                var ch = d.tracks[String(t.index)];
                return ch ? Object.assign({}, t, ch) : t;
            });
        }
        if (Array.isArray(d.returns)) {
            out.returns = d.returns;
            var ids = {};
            d.returns.forEach(function (r) { ids[r.id] = r; });
            out.instances = (mixer.instances || []).filter(function (i) { return !ids[i.id] && i.mode !== 'send'; }).concat(d.returns);
        }
        return out;
    }

    /* Livello di una traccia verso un ritorno. Parti FluidSynth (send_mode 'fluid'): il Riverbero e' il CC91 della parte
     * (riverbero interno di FluidSynth, `fluid_rev`: il ritorno "interno" qui sotto); i ritorni matfx (anche un Reverb)
     * sono send veri, con un livello comune a tutte le parti FluidSynth. */
    function levelOf(info, r) {
        if (r.internal) { var iv = r.cho ? info.fluid_cho : info.fluid_rev; return clamp(iv === null || iv === undefined ? 0 : iv, 0, 1); }
        var s = info && isObj(info.sends) ? info.sends : {};
        return r.id ? clamp(at(s, r.id) || 0, 0, 1) : 0;
    }
    // Corpo del PATCH /api/mixer/track/<n> per un send.
    function sendBody(mode, r, val, fin) {
        var body;
        if (r.internal) { body = {}; body[r.cho ? 'fluid_cho' : 'fluid_rev'] = val; }
        else if (r.id) { body = { sends: {} }; body.sends[r.id] = val; }
        else body = { return_type: r.type, level: val };
        body.save = !!fin;
        return body;
    }
    /* Invio di un send. I passi intermedi di un trascinamento (save:false, livello che resta > 0 come l'ultimo inviato)
     * vanno sul socket senza risposta (`mixer_send`, il percorso veloce del server); il primo passo da 0, il ritorno a 0
     * e il rilascio passano da PATCH, che cambia la struttura, salva e avvisa gli altri. -> Promise|null (null = spinta). */
    function sendStep(http, n, mode, r, val, fin, prev) {
        var body = sendBody(mode, r, val, fin);
        if (!fin && val > 0 && prev > 0 && http.push) {
            var msg = { n: n };
            if (body.fluid_rev !== undefined) msg.fluid_rev = body.fluid_rev;
            if (body.sends) msg.sends = body.sends;
            if (body.fluid_cho !== undefined) msg.fluid_cho = body.fluid_cho;
            if (msg.fluid_rev !== undefined || msg.fluid_cho !== undefined || msg.sends) { if (http.push('mixer_send', msg)) return null; }
        }
        return http.request('PATCH', '/api/mixer/track/' + n, body);
    }

    // Il valore segue le altre tracce solo se il livello e' davvero condiviso (non il CC91 delle parti FluidSynth).
    function sharedFor(mode, r) { return !r.internal; }

    // Vista di una traccia per la riga send: livelli per ritorno, modo, effetti in serie. Senza dati: tutto a zero.
    // Riverbero interno di FluidSynth: un ritorno "finto" per parte (CC91), solo sulle parti FluidSynth.
    var INTERNAL = { id: null, type: 'rev', internal: true, name: null, color: '#e0c46a', icon: 'fa-water', exists: true };
    function internalReturn() { return Object.assign({}, INTERNAL, { name: tx('mixer.rev_interno') }); }
    // Chorus interno di FluidSynth: lo stesso, sul CC93 della parte (`fluid_cho`).
    function internalChorus() { return { id: null, type: 'chorus', internal: true, cho: true, name: tx('mixer.cho_interno'), color: '#7fd1c7', icon: 'fa-wave-square', exists: true }; }
    function sendsView(mixer, index) {
        var info = trackInfo(mixer, index), s = info && isObj(info.sends) ? info.sends : {};
        var returns = returnsOf(mixer).map(function (r) {
            return { id: r.id, type: r.type, name: r.name, color: r.color, exists: r.exists, level: levelOf(info, r) };
        });
        var mode = info && info.send_mode || 'engine';
        if (mode === 'fluid') { var ir = internalReturn(); returns.unshift({ id: null, type: 'rev', internal: true, name: ir.name, color: ir.color, exists: true, level: levelOf(info, ir) });
            var ic = internalChorus(); returns.splice(1, 0, { id: null, type: 'chorus', internal: true, cho: true, name: ic.name, color: ic.color, exists: true, level: levelOf(info, ic) }); }
        var src = info && info.source || (index >= 16 ? 'matape' : 'fluidsynth');
        return { returns: returns, mode: mode, source: src, shared: info && Array.isArray(info.shared_with) ? info.shared_with : [],
            chain: mode === 'none' || mode === 'audio' ? [] : chainOf(mixer, src), known: !!info };
    }
    // Firma della riga: cambia solo se serve ridisegnare le pastiglie (i livelli si aggiornano senza ricostruire).
    function viewSig(v) {
        return JSON.stringify([v.mode, v.source, v.shared, v.chain, v.returns.map(function (r) { return [r.id, r.type, r.name, r.exists, !!r.internal, !!r.cho]; })]);
    }

    // Send trascinati: un invio ogni 80 ms (misurato sul Pi: ogni PATCH costa CPU all'app; l'orecchio non sente la differenza).
    var SEND_MS = 80;

    /* ══════════════════ Parte DOM ══════════════════ */

    var svgNs = null;
    function svgNamespace(doc) {
        if (!svgNs) { var p = doc.createElement('div'); p.innerHTML = '<svg></svg>'; svgNs = p.firstChild.namespaceURI; }   // niente URL scritto a mano
        return svgNs;
    }
    function h(doc, tag, attrs, kids) {
        var el = doc.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) {
            var v = attrs[k];
            if (v === null || v === undefined || v === false) return;
            if (k === 'text') el.textContent = v; else el.setAttribute(k, v === true ? '' : v);
        });
        (kids || []).forEach(function (c) { if (c) el.appendChild(typeof c === 'string' ? doc.createTextNode(c) : c); });
        return el;
    }

    /* Manopola ad arco. o: {label, short, color, value 0..1, def, bipolar, small, fmt(v), onChange(v, final)}
     * -> {el, v, set(v), dragging()}. onChange(v, true) al rilascio, tastiera e doppio clic; false per ogni fotogramma. */
    function knob(o) {
        var doc = root.document, MS = root.MatSynth || {};
        function sv(tag, attrs) {
            var el = doc.createElementNS(svgNamespace(doc), tag);
            Object.keys(attrs).forEach(function (k) { el.setAttribute(k, attrs[k]); });
            return el;
        }
        var svg = sv('svg', { viewBox: '0 0 44 44', class: 'mx-knob-svg', 'aria-hidden': 'true' });
        svg.appendChild(sv('path', { d: arcPath(-ARC / 2, ARC / 2), class: 'mx-knob-track' }));
        var fill = sv('path', { d: '', class: 'mx-knob-fill' });
        var dot = sv('circle', { r: '2.6', class: 'mx-knob-dot' });
        svg.appendChild(fill);
        svg.appendChild(sv('circle', { cx: 22, cy: 22, r: 11, class: 'mx-knob-cap' }));
        svg.appendChild(dot);
        var num = h(doc, 'span', { class: 'mx-knob-num' });
        var el = h(doc, 'div', { class: 'mx-knob' + (o.small ? ' is-small' : ''), role: 'slider', tabindex: '0', 'aria-label': o.label,
            'aria-valuemin': '0', 'aria-valuemax': '100', title: o.label }, [svg, h(doc, 'span', { class: 'mx-knob-lbl', text: o.short || o.label }), num]);
        el.style.setProperty('--kc', o.color || '#00d4ff');
        var k = { el: el, v: o.value || 0 };
        var drag = null, frame = 0;
        k.dragging = function () { return !!drag; };
        k.set = function (v) {
            k.v = clamp(v, 0, 1);
            var a = -ARC / 2 + ARC * k.v, from = o.bipolar ? 0 : -ARC / 2;
            fill.setAttribute('d', Math.abs(a - from) < 0.5 ? '' : arcPath(Math.min(from, a), Math.max(from, a)));
            var p = arcPoint(a);
            dot.setAttribute('cx', p.x.toFixed(2));
            dot.setAttribute('cy', p.y.toFixed(2));
            num.textContent = o.fmt ? o.fmt(k.v) : String(pct(k.v));
            el.setAttribute('aria-valuenow', String(Math.round(k.v * 100)));
            el.setAttribute('aria-valuetext', num.textContent);
            el.classList.toggle('is-zero', !o.bipolar && k.v <= 0.001);
        };
        k.set(k.v);
        function change(v, final) { k.set(v); o.onChange(k.v, final); }
        // Un solo rAF per fotogramma: il valore si applica una volta, non a ogni movimento del puntatore.
        function schedule() {
            if (frame) return;
            frame = root.requestAnimationFrame(function () {
                frame = 0;
                if (drag && drag.next !== undefined) change(drag.next, false);
            });
        }
        function grab(pt) {
            if (el.setPointerCapture) { try { el.setPointerCapture(pt.pointerId); } catch (e) { /* gia' rilasciato */ } }
            drag = { y0: pt.clientY, v0: k.v };
            el.classList.add('is-active');
        }
        var gate = MS.touchGesture ? MS.touchGesture.gate(el, { axis: 'y', onGrab: grab }) : null;
        el.addEventListener('pointerdown', function (e) {
            e.preventDefault();
            if (gate && e.pointerType === 'touch') gate.down(e); else grab(e);
        });
        el.addEventListener('pointermove', function (e) {
            if (!drag) return;
            drag.next = dragValue(drag.v0, drag.y0, e.clientY, e.shiftKey);
            schedule();
        });
        function end() {
            if (!drag) return;
            var v = drag.next === undefined ? k.v : drag.next;
            drag = null;
            el.classList.remove('is-active');
            change(v, true);
        }
        el.addEventListener('pointerup', end);
        el.addEventListener('pointercancel', end);
        el.addEventListener('lostpointercapture', end);
        el.addEventListener('dblclick', function () { change(dblValue(k.v, o.def, o.bipolar), true); });
        el.addEventListener('keydown', function (e) {
            var v = keyValue(k.v, e.key, e.shiftKey);
            if (v === null) return;
            e.preventDefault();
            e.stopPropagation();
            change(v, true);
        });
        return k;
    }

    /* ── Stato condiviso del Mixer per le righe send (una sola lettura, poi l'evento socket) ── */
    var store = { data: null, loading: false, subs: [], listening: false, MS: null };
    function notify() { store.subs.slice().forEach(function (fn) { fn(store.data); }); }
    function reload() {
        var MS = store.MS;
        if (store.loading || !MS || !MS.api) return;
        store.loading = true;
        MS.api.request('GET', '/api/mixer').then(function (r) {
            store.loading = false;
            if (r.ok && r.body) { store.data = normalize(r.body); notify(); }
        });
    }
    // Stato intero (GET) o delta (PATCH, evento): un delta strutturale o senza base rilegge tutto.
    function publish(data) {
        if (!isObj(data)) return;
        if (data.delta === false) { reload(); return; }
        if (isObj(data.tracks) && !Array.isArray(data.tracks)) {
            if (!store.data || !Array.isArray(store.data.tracks)) { reload(); return; }
            store.data = mergeDelta(store.data, data);
            if (data.structural || data.created) reload(); else notify();
            return;
        }
        store.data = normalize(data);
        notify();
    }
    function ensureStore(MS) {
        store.MS = MS;
        if (!store.listening && MS.api && MS.api.on) {
            store.listening = true;
            MS.api.on('mixer', function (d) { publish(d); });
        }
        if (!store.data) reload();
    }

    /* Riga send di una traccia. o: {index, api, say, getMixer(), onOpenMixer()}
     * -> {el, setIndex(i), update(mixer), destroy()}. Livelli coalescati (40 ms) come nella Console, salvati al rilascio. */
    function sendsBlock(o) {
        var doc = root.document, MS = root.MatSynth || {};
        var http = o.api || MS.api, pp = MS.partPanel, P = MS.fxPedals;
        var say = o.say || function () {};
        var index = o.index, view = null, sig = '', knobs = [], dead = false;
        // Il mixer e' in Suona: si porta in vista la striscia della traccia (mixer.js, evento matsynth:mixerfocus).
        var openMixer = o.onOpenMixer || function (fx) {
            doc.dispatchEvent(new root.CustomEvent('matsynth:mixerfocus', { detail: { index: index, fx: fx || null } }));
        };
        function errText(r) { return pp && pp.errorText ? pp.errorText(r) : tx('routing.errore'); }
        function fxBase(t) { return t === 'eq' ? 'EQ' : t === 'rev' ? tx('mixer.riverbero') : P.baseName(t, tx); }

        var knobRow = h(doc, 'div', { class: 'mxs-knobs', role: 'group', 'aria-label': tx('mixer.send') });
        var slotRow = h(doc, 'div', { class: 'mxs-slots', role: 'group', 'aria-label': tx('mixer.effetti') });
        var openBtn = h(doc, 'button', { type: 'button', class: 'mx-btn mxs-open' }, [tx('mix_strip.apri_nel_mixer'), ' ', h(doc, 'i', { class: 'fas fa-chevron-right', 'aria-hidden': 'true' })]);
        openBtn.addEventListener('click', function () { openMixer(null); });
        var top = h(doc, 'div', { class: 'mxs-top' }, [knobRow, openBtn]);
        var el = h(doc, 'div', { class: 'mxs' }, [top, slotRow]);

        // Estensione tastiera (keys_range.js): solo tracce MIDI, sopra "Apri nel Mixer". La chip e' legata a una traccia.
        var state = o.state || MS.state, chip = null, chipBox = null, unsubs = [];
        function chipUpdate() {
            if (dead || !chip || !state) return;
            var daw = state.get('daw') || {}, pal = MS.studioModel && MS.studioModel.TRACK_PALETTE;
            var idx = daw.track_colors && daw.track_colors[index] !== undefined ? daw.track_colors[index] : index;
            chip.update(state.getPart(index), pal ? pal[((idx % 16) + 16) % 16] : undefined);
        }
        function chipBuild() {
            if (!MS.keysRange || !state) return;
            if (chip) { chipBox.removeChild(chip.el); chip = null; }
            if (index >= 16) {                              // traccia audio: la riga torna com'era
                if (chipBox) { top.appendChild(openBtn); top.removeChild(chipBox); chipBox = null; }
                return;
            }
            chip = MS.keysRange.chip(index, { api: http, state: state, pp: pp, say: say });
            if (!chipBox) { chipBox = h(doc, 'div', { class: 'mxs-side' }, [openBtn]); top.appendChild(chipBox); }
            chipBox.insertBefore(chip.el, openBtn);
            chipUpdate();
        }
        chipBuild();
        if (MS.keysRange && state && state.subscribe) unsubs = [state.subscribe('parts', chipUpdate), state.subscribe('daw', chipUpdate)];

        var coal = pp.createCoalescer(function (key, v, meta) { meta.send(v, meta.final); }, SEND_MS);
        var sent = {};                                   // ultimo livello inviato per ritorno durante il trascinamento
        function setSend(r, v, final) {
            var idx = index;
            coal.push('send:' + idx + ':' + (r.id || r.type + (r.cho ? '-int' : '')), v, { final: final, send: function (val, fin) {
                var prev = sent[r.id || r.type + (r.cho ? '-int' : '')] === undefined ? r.level : sent[r.id || r.type + (r.cho ? '-int' : '')];
                sent[r.id || r.type + (r.cho ? '-int' : '')] = fin ? undefined : val;
                var req = sendStep(http, idx, view ? view.mode : 'engine', r, val, fin, prev);
                if (req) req.then(function (res) {
                    if (!res.ok) { say(errText(res), 'error'); return; }
                    if (fin && res.body) publish(res.body);
                });
            } }, !!final);
        }

        function pill(c) {
            var b = h(doc, 'button', { type: 'button', class: 'mx-slot' + (c.on ? ' is-on' : '') + (c.shared ? ' is-shared' : ''),
                title: (c.name || fxBase(c.type)) + (c.shared ? ' · ' + tx('mixer.condiviso') : '') }, [
                h(doc, 'span', { class: 'mx-slot-led', 'aria-hidden': 'true' }),
                h(doc, 'i', { class: 'fas ' + P.icon(c.type), 'aria-hidden': 'true' }),
                h(doc, 'span', { class: 'mx-slot-name', text: c.name || fxBase(c.type) })]);
            b.style.setProperty('--fc', P.color(c.type));
            b.addEventListener('click', function () { openMixer(c.id); });
            return b;
        }

        function draw(mixer) {
            if (dead) return;
            var next = sendsView(mixer, index), nextSig = viewSig(next);
            view = next;
            if (nextSig !== sig) {
                sig = nextSig;
                knobRow.textContent = '';
                knobs = next.returns.map(function (r, i) {
                    var kn = knob({ label: tx('mixer.send_a', { nome: r.name }), short: r.name.slice(0, 3).toUpperCase(), color: r.color, value: r.level, def: 0.25,
                        fmt: function (v) { return pct(v) + '%'; },
                        onChange: function (v, final) { setSend(view.returns[i], v, final); } });
                    kn.el.setAttribute('data-ret', r.type);
                    if (next.mode === 'none') kn.el.classList.add('is-disabled');
                    knobRow.appendChild(kn.el);
                    return kn;
                });
                knobRow.title = next.mode === 'fluid' ? tx('mixer.send_fluid_aiuto') : '';
                slotRow.textContent = '';
                if (next.mode === 'none') slotRow.appendChild(h(doc, 'span', { class: 'mxs-note', text: tx('mixer.esterno') }));
                else if (!next.chain.length) slotRow.appendChild(h(doc, 'span', { class: 'mxs-note', text: tx('mix_strip.nessun_effetto') }));
                else next.chain.forEach(function (c) { slotRow.appendChild(pill(c)); });
            }
            knobs.forEach(function (kn, i) { if (!kn.dragging()) kn.set(next.returns[i].level); });
        }

        function onData(mixer) { draw((o.getMixer && o.getMixer()) || mixer); }
        store.subs.push(onData);
        ensureStore(MS);
        draw((o.getMixer && o.getMixer()) || store.data);
        return {
            el: el,
            setIndex: function (i) { if (i === index) return; coal.flush(); index = i; sig = ''; chipBuild(); draw((o.getMixer && o.getMixer()) || store.data); },
            update: function (mixer) { draw(mixer); },
            destroy: function () { dead = true; coal.flush(); unsubs.forEach(function (f) { if (f) f(); }); unsubs = []; store.subs = store.subs.filter(function (f) { return f !== onData; }); }
        };
    }

    return { internalReturn: internalReturn, internalChorus: internalChorus, sendStep: sendStep, SEND_MS: SEND_MS, RETURNS: RETURNS, levelOf: levelOf, sendBody: sendBody, sharedFor: sharedFor, clamp: clamp, pct: pct, arcPath: arcPath, arcPoint: arcPoint, dragValue: dragValue, keyValue: keyValue,
        dblValue: dblValue, engineOf: engineOf, sourceKey: sourceKey, returnsOf: returnsOf, chainOf: chainOf, trackInfo: trackInfo,
        normalize: normalize, mergeDelta: mergeDelta, sendsView: sendsView, viewSig: viewSig, knob: knob, sendsBlock: sendsBlock, _store: store };
});
