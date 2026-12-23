/* MatSynth - mixer.js
 * Il Mixer dentro Suona (Suona e Mixer sono una scheda sola dal 2026-12-15). Le strisce delle tracce sono quelle di
 * live.js / live_audio.js (selezione, sorgente, pan, fader, M/S, REC): qui si aggiungono a ognuna gli effetti in serie,
 * le mandate ai ritorni e l'uscita; accanto al Master Pi le strisce dei Ritorni (Riverbero, Eco: matfx in modo send) e
 * nel Master il riquadro del motore FluidSynth. La seconda vista e' la Patchbay di routing_map.js (#ms-panel-routing),
 * nello stesso riquadro, scelta dal selettore Console | Patchbay della testata.
 *
 * Dati: GET /api/mixer (una sola risposta) + stato condiviso (state.daw, state.parts) per nomi, colori e motori. Le
 * modifiche: send PATCH /api/mixer/track/<n> (save:false trascinando, save:true al rilascio), effetti /api/fx/<id> e
 * /api/fx/chain/<src>, uscite /api/audio_routes. Evento socket `mixer`: nuovo stato, nessun polling. Ridisegno a firma:
 * si rifa' solo la parte di striscia cambiata.
 *
 * Prestazioni (Pi Zero 2 W lato server, tablet lato client): niente lavoro a vista nascosta o in Patchbay, un solo rAF
 * per i valori durante il trascinamento, invii coalescati. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.mixer = mod;
        mod.init();
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var isNode = typeof module === 'object' && module.exports;
    var tx = (isNode ? require('./i18n.js') : root.MatSynth.i18n).t;
    var S = isNode ? require('./mix_strip.js') : root.MatSynth.mixStrip;
    var PC = isNode ? require('./peq_curve.js') : root.MatSynth.peqCurve;

    /* ══════════════════ Parte pura ══════════════════ */

    var AUDIO_BASE = 16;
    var PALETTE = ['#00d4ff', '#ff4444', '#44ff44', '#ffcc00', '#ff66ff', '#ff8844', '#44ffff', '#88ff44',
        '#ff4488', '#4488ff', '#ffff44', '#aa44ff', '#44ffaa', '#ff8888', '#88ccff', '#cccccc'];
    var RETURNS = S.RETURNS;
    var ENGINE_ICON = { pi: 'fa-music', mug73: 'fa-wave-square', organ: 'fa-church', epiano: 'fa-keyboard', solina: 'fa-stream', mellotron: 'fa-tape',
        dx7: 'fa-atom', amsynth: 'fa-chart-line', matdrum: 'fa-drum', cguitar: 'fa-guitar', keyboard: 'fa-keyboard', external: 'fa-plug', audio: 'fa-microphone-alt' };

    // EQ della traccia audio piatto? Vale l'EQ parametrico (peq) se c'e', altrimenti le tre bande in dB.
    function eqFlat(s) {
        if (s.peq) return PC.isFlat(s.peq);
        return !s.eq || (!s.eq.low && !s.eq.mid && !s.eq.high);
    }

    function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }
    function at(map, k) { if (!map) return undefined; var v = map[String(k)]; return v === undefined ? map[k] : v; }
    function clamp(v, a, b) { v = Number(v); return isFinite(v) ? Math.min(b, Math.max(a, v)) : a; }

    // CC7 (0..127) -> dB come i synth GM (40·log10(v/127)); 0 = -inf.
    function ccDb(v) { v = clamp(v, 0, 127); return v <= 0 ? -Infinity : 40 * Math.log10(v / 127); }
    function dbText(db) { return db === -Infinity ? '−∞' : (db > -0.05 ? '0.0' : db.toFixed(1).replace('-', '−')); }
    function panText(v) {
        v = Math.round(clamp(v, 0, 127)) - 64;
        return v === 0 ? 'C' : (v < 0 ? 'L' + Math.round(-v * 100 / 64) : 'R' + Math.round(v * 100 / 63));
    }
    var pct = S.pct;

    // Tracce attive (daw.track_active) e tracce audio (daw.audio.tracks) -> righe della Console, nell'ordine di Studio.
    function trackActive(daw, t) {
        var a = daw && daw.track_active;
        if (!a) return true;
        var v = at(a, t);
        return v === undefined ? true : !!v;
    }

    var engineOf = S.engineOf, sourceKey = S.sourceKey, returnsOf = S.returnsOf, chainOf = S.chainOf, trackInfo = S.trackInfo;

    /* Modello della Console. inp: {daw, parts (state.parts), mixer (GET /api/mixer), nameOf(part)}
     * -> {strips: [...], returns: [...], available} */
    function model(inp) {
        var daw = inp.daw || {}, items = inp.parts && Array.isArray(inp.parts.items) ? inp.parts.items : [];
        var mixer = inp.mixer || {};
        var returns = returnsOf(mixer);
        var strips = [];
        function partOf(t) { for (var i = 0; i < items.length; i++) if (items[i].part_id === t) return items[i]; return null; }
        function sendsOf(info) { return returns.map(function (r) { return S.levelOf(info, r); }); }
        for (var t = 0; t < 16; t++) {
            if (!trackActive(daw, t)) continue;
            var part = partOf(t), engine = engineOf(part), info = trackInfo(mixer, t);
            var colorIdx = at(daw.track_colors, t);
            var cc = part && part.cc ? part.cc : {};
            var named = daw.track_names ? at(daw.track_names, t) : '';
            strips.push({
                key: 'm' + t, index: t, audio: false, engine: engine, src: sourceKey(engine),
                name: named || tx('mixer.traccia_n', { n: t + 1 }),
                sound: inp.nameOf ? inp.nameOf(part) : '',
                color: PALETTE[(colorIdx === undefined || colorIdx === null ? t : colorIdx) % 16] || PALETTE[0],
                icon: ENGINE_ICON[engine] || 'fa-music',
                volume: at(cc, 7) === undefined ? 100 : at(cc, 7), pan: at(cc, 10) === undefined ? 64 : at(cc, 10),
                mute: !!at(daw.muted, t), solo: !!at(daw.solo, t),
                sends: sendsOf(info), sendMode: info && info.send_mode || (engine === 'pi' ? 'fluid' : 'engine'),
                shared: info && Array.isArray(info.shared_with) ? info.shared_with : [],
                internal: (info && info.send_mode || (engine === 'pi' ? 'fluid' : 'engine')) === 'fluid' ? S.clamp(info && info.fluid_rev || 0, 0, 1) : null,
                internalCho: (info && info.send_mode || (engine === 'pi' ? 'fluid' : 'engine')) === 'fluid' ? S.clamp(info && info.fluid_cho || 0, 0, 1) : null,
                csrc: sourceKey(engine), chain: chainOf(mixer, sourceKey(engine)), external: engine === 'keyboard' || engine === 'external'
            });
        }
        var audio = daw.audio && Array.isArray(daw.audio.tracks) ? daw.audio.tracks : [];
        audio.slice().sort(function (a, b) { return a.id - b.id; }).forEach(function (a) {
            var idx = AUDIO_BASE + a.id, info = trackInfo(mixer, idx);
            strips.push({
                key: 'a' + a.id, index: idx, audioId: a.id, audio: true, engine: 'audio', src: 'matape',
                name: a.name || tx('mixer.audio_n', { n: a.id + 1 }), sound: tx('mixer.traccia_audio'),
                color: '#ff9f43', icon: 'fa-microphone-alt', volume: a.volume, pan: null, mute: !!a.mute, solo: !!a.solo,
                sends: sendsOf(info), sendMode: info && info.send_mode || 'audio', shared: [],
                eq: a.eq || null, peq: Array.isArray(a.peq) ? a.peq : null, csrc: 'matape_t' + a.id, chain: chainOf(mixer, 'matape_t' + a.id), external: false
            });
        });
        return { strips: strips, returns: returns, available: mixer.available !== false };
    }

    var normalize = S.normalize, mergeDelta = S.mergeDelta;

    // Firma di una striscia: si ridisegna solo se cambia (le altre restano, anche col dito sopra).
    function stripSig(s) {
        return JSON.stringify([s.name, s.sound, s.color, s.engine, s.mute, s.solo, s.sendMode, s.shared, s.chain, s.eq, s.peq, s.external]);
    }

    // Lista Effetti: `id` in posizione `to` della fila (gli altri scorrono).
    function moveId(order, id, to) {
        var out = order.filter(function (x) { return x !== id; });
        if (out.length === order.length) return order.slice();
        to = Math.max(0, Math.min(out.length, to | 0));
        out.splice(to, 0, id);
        return out;
    }
    // Trascinamento: posto d'arrivo della riga `from` = quante altre righe hanno il centro sopra `y`.
    function dropIndex(mids, from, y) {
        var n = 0;
        for (var i = 0; i < mids.length; i++) if (i !== from && mids[i] < y) n++;
        return n;
    }
    /* Annulla: dall'istantanea presa prima della modifica {order, on: {id: bool}, added: [id]} e dallo stato di adesso
     * (instances: [{id, on}]) -> {order, remove, toggles}. Si rimette la fila (gli effetti tolti stanno nel cassetto con le
     * loro manopole), si eliminano quelli creati dalla modifica e si riaccendono/spengono quelli cambiati. */
    function undoPlan(entry, instances) {
        var by = {};
        (instances || []).forEach(function (i) { if (i && i.id) by[i.id] = i; });
        var added = entry.added || [];
        var order = (entry.order || []).filter(function (id) { return by[id] && added.indexOf(id) < 0; });
        var remove = added.filter(function (id) { return !!by[id]; });
        var toggles = [];
        Object.keys(entry.on || {}).forEach(function (id) {
            if (by[id] && added.indexOf(id) < 0 && (by[id].on !== false) !== !!entry.on[id]) toggles.push({ id: id, on: !!entry.on[id] });
        });
        return { order: order, remove: remove, toggles: toggles };
    }

    var api = { model: model, normalize: normalize, mergeDelta: mergeDelta, returnsOf: returnsOf, chainOf: chainOf, engineOf: engineOf, sourceKey: sourceKey, ccDb: ccDb,
        dbText: dbText, panText: panText, pct: pct, stripSig: stripSig, moveId: moveId, dropIndex: dropIndex, undoPlan: undoPlan,
        RETURNS: RETURNS, AUDIO_BASE: AUDIO_BASE };

    /* ══════════════════ Parte DOM ══════════════════ */

    /* Il Mixer vive dentro Suona (dal 2026-12-15 una scheda sola): le strisce sono quelle di live.js / live_audio.js
     * (selezione, sorgente, pan, fader, M/S, REC); qui si aggiungono a ognuna gli effetti in serie, le mandate ai ritorni
     * e l'uscita, e accanto al Master Pi le strisce dei ritorni. Il selettore Console | Patchbay e' nella testata. */
    api.init = function init() {
        var MS = root.MatSynth, doc = root.document;
        var http = MS.api, state = MS.state, pp = MS.partPanel, P = MS.fxPedals;
        var view = doc.getElementById('view-live');
        var stripsHost = doc.getElementById('lv-strips');
        var rets = doc.getElementById('lv-returns');
        var patchHost = doc.getElementById('ms-panel-routing');
        var offline = doc.getElementById('mx-offline');
        if (!view || !stripsHost || !rets) return;
        var mixrow = stripsHost.parentNode;

        var mixer = null, m = null, gen = 0, stale = true, sheet = null, mode = 'console';
        var stripEls = {}, retsSig = '';

        function h(tag, attrs, kids) {
            var el = doc.createElement(tag);
            Object.keys(attrs || {}).forEach(function (k) {
                var v = attrs[k];
                if (v === null || v === undefined || v === false) return;
                if (k === 'text') el.textContent = v; else el.setAttribute(k, v === true ? '' : v);
            });
            (kids || []).forEach(function (c) { if (c) el.appendChild(typeof c === 'string' ? doc.createTextNode(c) : c); });
            return el;
        }
        function say(msg, kind) { if (MS.shell && MS.shell.toast) MS.shell.toast(msg, kind); }
        function errText(r) { return pp && pp.errorText ? pp.errorText(r) : tx('routing.errore'); }
        function fxBase(t) { return t === 'eq' ? 'EQ' : t === 'rev' ? tx('mixer.riverbero') : P.baseName(t, tx); }
        function page() { return doc.body.getAttribute('data-page') || 'suona'; }
        function visible() { return !view.hidden && mode === 'console'; }

        /* ── Vista: Console | Patchbay ── */
        var segBtns = view.querySelectorAll('[data-mx-view]');
        try { mode = root.localStorage.getItem('matsynth.mixer.view') === 'patch' ? 'patch' : 'console'; } catch (e) { /* niente */ }
        // Patchbay: alta quanto lo spazio visibile di Suona sotto la testata del mixer (il grafo e il suo foglio di
        // dettaglio stanno tutti in vista); toccando il selettore la testata sale in cima.
        var card = mixrow.parentNode;
        function fitPatch(scroll) {
            if (!patchHost || patchHost.hidden || view.hidden) return;
            if (scroll) view.scrollTop += card.getBoundingClientRect().top - view.getBoundingClientRect().top - 6;
            var above = patchHost.getBoundingClientRect().top - card.getBoundingClientRect().top;
            var px = Math.max(320, Math.round(view.clientHeight - above - 18)) + 'px';
            if (patchHost.style.height !== px) patchHost.style.height = px;
        }
        var fitTimer = 0;
        root.addEventListener('resize', function () { root.clearTimeout(fitTimer); fitTimer = root.setTimeout(function () { fitPatch(false); }, 120); });
        function setMode(next, user) {
            mode = next;
            try { root.localStorage.setItem('matsynth.mixer.view', mode); } catch (e) { /* niente */ }
            for (var i = 0; i < segBtns.length; i++) segBtns[i].setAttribute('aria-selected', segBtns[i].getAttribute('data-mx-view') === mode ? 'true' : 'false');
            view.setAttribute('data-mx-view', mode);
            mixrow.hidden = mode !== 'console';
            if (patchHost) patchHost.hidden = view.hidden || mode !== 'patch';   // routing_map.js si accende vedendolo
            if (mode !== 'console') closeSheet();
            if (mode === 'patch') fitPatch(!!user);
            if (visible() && stale) load();
        }
        for (var si = 0; si < segBtns.length; si++) {
            segBtns[si].addEventListener('click', function (e) { setMode(e.currentTarget.getAttribute('data-mx-view'), true); });
        }

        var knob = S.knob;

        /* ── Invii ── */
        var coalSend = pp.createCoalescer(function (key, v, meta) { meta.send(v, meta.final); }, S.SEND_MS);   // send: piu' radi
        var sentLevel = {};                              // ultimo livello inviato per striscia+ritorno (trascinamento)
        function setSend(s, r, v, final) {
            var rk = r.internal ? (r.cho ? 'intc' : 'int') : (r.id || r.type);
            coalSend.push('send:' + s.key + ':' + rk, v, { final: final, send: function (val, fin) {
                var key = s.key + ':' + rk;
                var prev = sentLevel[key] === undefined ? (r.internal ? (r.cho ? s.internalCho : s.internal) : s.sends[returnIndex(r)]) || 0 : sentLevel[key];
                sentLevel[key] = fin ? undefined : val;
                var req = S.sendStep(http, s.index, s.sendMode, r, val, fin, prev);
                if (req) req.then(function (res) {
                    if (!res.ok) { say(s.name + ': ' + errText(res), 'error'); return; }
                    if (fin && res.body) absorb(res.body.data || res.body);
                });
            } }, !!final);
            // I motori condivisi seguono subito (il server scrive lo stesso valore sulle altre tracce)
            if (!r.internal && S.sharedFor(s.sendMode, r)) s.shared.forEach(function (i) {
                var other = stripEls[i >= AUDIO_BASE ? 'a' + (i - AUDIO_BASE) : 'm' + i];
                var k = other && other.sends[returnIndex(r)];
                if (k) k.set(v);
            });
            wireGlow();
        }
        function returnIndex(r) { for (var i = 0; i < m.returns.length; i++) if (r.id ? m.returns[i].id === r.id : m.returns[i].type === r.type) return i; return -1; }

        /* ── Aggiunte alla striscia di Suona: effetti in serie + mandate (sotto la sorgente), uscita (in fondo) ── */
        function slotPill(s, c) {
            var b = h('button', { type: 'button', class: 'mx-slot' + (c.on ? ' is-on' : '') + (c.shared ? ' is-shared' : ''),
                title: (c.name || fxBase(c.type)) + (c.shared ? ' · ' + tx('mixer.condiviso') : '') }, [
                h('span', { class: 'mx-slot-led', 'aria-hidden': 'true' }),
                h('i', { class: 'fas ' + P.icon(c.type), 'aria-hidden': 'true' }),
                h('span', { class: 'mx-slot-name', text: c.name || fxBase(c.type) })]);
            b.style.setProperty('--fc', P.color(c.type));
            b.addEventListener('click', function () { openSheet({ kind: 'fx', id: c.id, strip: s }); });
            return b;
        }
        // In fondo alle pastiglie: "Effetti" (la lista della traccia) e "+" (aggiungi, un tocco).
        function slotTools(s) {
            var list = h('button', { type: 'button', class: 'mx-slot-add mx-slot-list', 'aria-label': tx('mixer.gestisci'), title: tx('mixer.gestisci') },
                [h('i', { class: 'fas fa-list-ul', 'aria-hidden': 'true' })]);
            list.addEventListener('click', function () { openSheet({ kind: 'chain', strip: s }); });
            var add = h('button', { type: 'button', class: 'mx-slot-add', 'aria-label': tx('mixer.aggiungi_effetto'), title: tx('mixer.aggiungi_effetto') },
                [h('i', { class: 'fas fa-plus', 'aria-hidden': 'true' })]);
            add.addEventListener('click', function () { openSheet({ kind: 'add', strip: s, back: 'chain' }); });
            return h('div', { class: 'mx-slot-tools' }, [list, add]);
        }
        function liOf(s) {
            return stripsHost.querySelector(s.audio ? 'li[data-au="' + s.audioId + '"]' : 'li[data-part="' + s.index + '"]');
        }

        function buildExt(s) {
            var slots = h('div', { class: 'mx-slots', role: 'group', 'aria-label': tx('mixer.effetti') });
            if (s.audio) {
                var flat = eqFlat(s);
                var eqb = h('button', { type: 'button', class: 'mx-slot' + (flat ? '' : ' is-on') }, [
                    h('span', { class: 'mx-slot-led', 'aria-hidden': 'true' }), h('i', { class: 'fas fa-sliders-h', 'aria-hidden': 'true' }),
                    h('span', { class: 'mx-slot-name', text: 'EQ' })]);
                eqb.style.setProperty('--fc', P.color('eq'));
                eqb.addEventListener('click', function () { openSheet({ kind: 'eq', strip: s }); });
                slots.appendChild(eqb);
                // Gli effetti di una traccia audio sono solo suoi: matape la fa uscire da una porta sua (matape:t<n>).
                s.chain.forEach(function (c) { slots.appendChild(slotPill(s, c)); });
            } else if (s.external) {
                slots.appendChild(h('span', { class: 'mx-slot-note', text: tx('mixer.esterno') }));
            } else {
                s.chain.forEach(function (c) { slots.appendChild(slotPill(s, c)); });
            }
            // Tocco sul fondo del riquadro (fuori dalle pastiglie) = lista Effetti
            if (!s.external) slots.addEventListener('click', function (e) { if (e.target === slots) openSheet({ kind: 'chain', strip: s }); });
            if (s.shared.length) {
                slots.appendChild(h('span', { class: 'mx-link', title: tx('mixer.condiviso_aiuto') }, [h('i', { class: 'fas fa-link', 'aria-hidden': 'true' }),
                    ' ' + s.shared.map(function (i) { return i >= AUDIO_BASE ? 'A' + (i - AUDIO_BASE + 1) : String(i + 1); }).join(', ')]));
            }
            var sends = h('div', { class: 'mx-sends', role: 'group', 'aria-label': tx('mixer.send') });
            var sendKnobs = m.returns.map(function (r, i) {
                var k = knob({ label: tx('mixer.send_a', { nome: r.name }), short: r.name.slice(0, 3).toUpperCase(), color: r.color, value: s.sends[i] || 0, def: 0.25,
                    small: true, fmt: function (v) { return pct(v) + '%'; },
                    onChange: function (v, final) { setSend(s, m.returns[i], v, final); } });
                k.el.setAttribute('data-ret', r.type);
                if (s.external) k.el.classList.add('is-disabled');
                sends.appendChild(k.el);
                return k;
            });
            var intKnob = null, choKnob = null;
            if (s.sendMode === 'fluid') {
                var ir = S.internalReturn();
                intKnob = knob({ label: tx('mixer.send_a', { nome: ir.name }), short: 'INT', color: ir.color, value: s.internal || 0, def: 0.25,
                    small: true, fmt: function (v) { return pct(v) + '%'; }, onChange: function (v, final) { setSend(s, ir, v, final); } });
                intKnob.el.setAttribute('data-ret', 'internal');
                intKnob.el.title = tx('mixer.rev_interno_aiuto');
                sends.insertBefore(intKnob.el, sends.firstChild);
                var ic = S.internalChorus();
                choKnob = knob({ label: tx('mixer.send_a', { nome: ic.name }), short: 'CHO', color: ic.color, value: s.internalCho || 0, def: 0.25,
                    small: true, fmt: function (v) { return pct(v) + '%'; }, onChange: function (v, final) { setSend(s, ic, v, final); } });
                choKnob.el.setAttribute('data-ret', 'internal-chorus');
                choKnob.el.title = tx('mixer.cho_interno_aiuto');
                sends.insertBefore(choKnob.el, intKnob.el.nextSibling);
                sends.title = tx('mixer.send_fluid_aiuto');
            }
            // ≡ e + fuori dal riquadro che scorre: sempre in vista anche con molti effetti
            var ext = h('div', { class: 'mx-ext' }, [slots, s.external ? null : slotTools(s), sends]);
            ext.style.setProperty('--tc', s.color);
            var out = h('button', { type: 'button', class: 'mx-out', title: tx('mixer.uscita') }, [h('i', { class: 'fas fa-sign-out-alt', 'aria-hidden': 'true' }), h('span', { text: outText(s) })]);
            out.addEventListener('click', function () { openSheet({ kind: 'out', strip: s }); });
            return { ext: ext, out: out, s: s, sig: stripSig(s), sends: sendKnobs, intKnob: intKnob, choKnob: choKnob, li: null };
        }
        function mount(rec, li) {
            var src = li.querySelector('.lv-strip-src');
            var chip = li.querySelector('.kr-chip');          // l'etichetta dell'estensione tastiera resta sotto la sorgente
            var after = chip || src;
            li.insertBefore(rec.ext, after ? after.nextSibling : li.firstChild);
            var arm = li.querySelector('.lv-flag-arm');
            li.insertBefore(rec.out, arm ? arm.nextSibling : null);
            rec.li = li;
        }
        function unmount(rec) {
            if (rec.ext.parentNode) rec.ext.parentNode.removeChild(rec.ext);
            if (rec.out.parentNode) rec.out.parentNode.removeChild(rec.out);
            if (rec.li) rec.li.classList.remove('has-send');
            rec.li = null;
        }
        function outText(s) {
            var routes = mixer && isObj(mixer.outputs) && isObj(mixer.outputs.routes) ? mixer.outputs.routes[s.src] : null;
            if (!Array.isArray(routes) || !routes.length) return tx('mixer.uscita_auto');
            return routes.map(function (p) { return String(p).replace(',', '-'); }).join(' ');
        }

        /* ── Ritorni ── */
        function buildReturn(r, i) {
            var el = h('li', { class: 'mx-strip mx-return' + (r.on ? ' is-on' : '') + (r.exists ? '' : ' is-ghost'), 'data-ret': r.type });
            el.style.setProperty('--tc', r.color);
            el.appendChild(h('span', { class: 'mx-ret-tag', 'aria-hidden': 'true' }, [h('i', { class: 'fas fa-share' }), ' ' + tx('mixer.tag_send')]));
            var head = h('button', { type: 'button', class: 'mx-head' }, [
                h('span', { class: 'mx-head-ico', 'aria-hidden': 'true' }, [h('i', { class: 'fas ' + r.icon })]),
                h('span', { class: 'mx-head-name', text: r.name }),
                h('span', { class: 'mx-head-sound', text: tx(r.exists ? (r.on ? 'mixer.ritorno' : 'mixer.spento') : 'mixer.pronto') })]);
            head.addEventListener('click', function () { if (r.exists) openSheet({ kind: 'fx', id: r.id, ret: r }); else say(tx('mixer.ritorno_vuoto'), 'info'); });
            el.appendChild(head);
            // Chi manda qui: un puntino colorato per traccia con send > 0 (si accende con il filo)
            var who = h('div', { class: 'mx-who' });
            m.strips.forEach(function (s) {
                if ((s.sends[i] || 0) > 0.001) {
                    var d = h('span', { class: 'mx-who-dot', title: s.name + ' ' + pct(s.sends[i]) + '%' });
                    d.style.setProperty('--dc', s.color);
                    d.style.setProperty('--lv', s.sends[i].toFixed(3));
                    who.appendChild(d);
                }
            });
            if (!who.childNodes.length) who.appendChild(h('span', { class: 'mx-who-none', text: tx('mixer.nessun_send') }));
            el.appendChild(who);
            var open = h('button', { type: 'button', class: 'mx-ret-open', disabled: !r.exists }, [h('i', { class: 'fas fa-sliders-h', 'aria-hidden': 'true' }), ' ' + tx('mixer.regola')]);
            open.addEventListener('click', function () { openSheet({ kind: 'fx', id: r.id, ret: r }); });
            el.appendChild(open);
            el.appendChild(h('div', { class: 'mx-ret-glow', 'aria-hidden': 'true' }));
            return el;
        }

        // Filo luminoso striscia -> ritorni: acceso se un send della striscia e' > 0 (solo CSS).
        function wireGlow() {
            Object.keys(stripEls).forEach(function (k) {
                var rec = stripEls[k];
                if (rec.li) rec.li.classList.toggle('has-send', rec.sends.concat(rec.intKnob ? [rec.intKnob, rec.choKnob] : []).some(function (kn) { return kn.v > 0.001; }));
            });
        }

        /* ── Motore FluidSynth (volume generale, reverb e chorus interni): riquadro richiudibile sotto la Console ──
         * Le stesse tre voci e la stessa chiamata di prima in Suona (effect_update / GET /set_effect); le scale, i passi e
         * i valori da /get_state sono quelli di live.js (MS.live.MASTER ...). Valori non letti dal server: predefiniti con "?". */
        var fsOpen = false, fsKnobs = {}, fsValues = null, fsBody = null;
        function buildFs() {
            var L = MS.live;
            if (!L || !L.MASTER) return null;
            fsValues = L.masterFromState(null);
            var coalFs = pp.createCoalescer(function (key, val) {
                http.command('effect_update', { type: key, val: val }, { method: 'GET', url: '/set_effect/' + encodeURIComponent(key) + '/' + val }).then(function (r) {
                    if (!r.ok) say(errText(r), 'error');
                });
            }, pp.THROTTLE_MS);
            var SHORT = { gain: 'VOL', 'reverb.level': 'REV', 'chorus.level': 'CHO', 'reverb.room-size': 'ROOM', 'reverb.damp': 'DAMP',
                'reverb.width': 'WID', 'chorus.nr': 'VOC', 'chorus.speed': 'SPD', 'chorus.depth': 'DEP' };
            var row = h('div', { class: 'mx-fs-knobs' });
            // Parametri fini: una riga per gruppo (riverbero, chorus) sotto le tre manopole principali.
            var fineRows = { rev: h('div', { class: 'mx-fs-knobs mx-fs-fine' }), cho: h('div', { class: 'mx-fs-knobs mx-fs-fine' }) };
            L.MASTER.forEach(function (d) {
                var kn = S.knob({ label: d.label + tx('live.fluidsynth'), short: SHORT[d.key] || d.label, color: d.key.indexOf('chorus') === 0 ? '#7fd1c7' : '#e0c46a', value: L.masterFraction(d, fsValues[d.key].value),
                    def: L.masterFraction(d, d.def),
                    fmt: function (f) { return L.formatMaster(d, L.masterFromFraction(d, f)) + (fsValues[d.key].known === false ? '?' : ''); },
                    onChange: function (f, final) {
                        var v = L.masterFromFraction(d, f);
                        fsValues[d.key] = { value: v, known: true };
                        coalFs.push(d.key, v, null, !!final);
                    } });
                fsKnobs[d.key] = { k: kn, d: d };
                (d.fine ? fineRows[d.fine] : row).appendChild(kn.el);
            });
            fsBody = h('div', { class: 'mx-fs-body', hidden: true }, [row,
                h('p', { class: 'mx-fs-sub', text: tx('mixer.fs_param_rev') }), fineRows.rev,
                h('p', { class: 'mx-fs-sub', text: tx('mixer.fs_param_cho') }), fineRows.cho, h('p', { class: 'mx-hint', text: tx('live.vale_solo_per_fluidsynth_non') })]);
            var head = h('button', { type: 'button', class: 'mx-fs-head', 'aria-expanded': 'false' }, [
                h('i', { class: 'fas fa-microchip', 'aria-hidden': 'true' }), h('span', { text: tx('mixer.motore_fluidsynth') }),
                h('i', { class: 'fas fa-chevron-down mx-fs-chev', 'aria-hidden': 'true' })]);
            head.addEventListener('click', function () {
                fsOpen = !fsOpen;
                head.setAttribute('aria-expanded', String(fsOpen));
                fsBody.hidden = !fsOpen;
                box.classList.toggle('is-open', fsOpen);
                if (fsOpen) loadFs();
            });
            var box = h('section', { class: 'mx-fs' }, [head, fsBody]);
            return box;
        }
        function drawFs() {
            Object.keys(fsKnobs).forEach(function (key) {
                var f = fsKnobs[key];
                if (!f.k.dragging()) f.k.set(MS.live.masterFraction(f.d, fsValues[key].value));
            });
        }
        function loadFs() {
            if (!fsValues) return;
            http.request('GET', '/get_state').then(function (r) {
                if (!r.ok || !r.body || typeof r.body !== 'object') { say(tx('live.valori_master_non_letti') + errText(r), 'warn'); return; }
                fsValues = MS.live.masterFromState(r.body);
                drawFs();
            });
        }
        var fsBox = buildFs(), fsHost = doc.getElementById('lv-fs-host');
        if (fsBox && fsHost) fsHost.appendChild(fsBox);
        if (http.on) http.on('sound_applied', function () { if (fsOpen && !view.hidden) loadFs(); });
        // Fuori dal riquadro aperto un tocco lo chiude (e' un fumetto sopra il master).
        doc.addEventListener('pointerdown', function (e) {
            if (fsOpen && fsBox && !fsBox.contains(e.target)) fsBox.querySelector('.mx-fs-head').click();
        });

        function nameOf(part) {
            if (!pp || !pp.soundTitle) return '';
            return pp.soundTitle(part, pp.instruments && pp.instruments.loaded ? pp.instruments.list : null).name || '';
        }
        function draw() {
            if (!visible()) { stale = true; return; }
            stale = false;
            m = model({ daw: state.get('daw'), parts: state.get('parts'), mixer: mixer, nameOf: nameOf });
            if (offline) {
                offline.hidden = m.available;
                offline.textContent = m.available ? '' : tx('mixer.non_disponibile');
            }
            // Aggiunte alle strisce: riuso quelle uguali, ricostruisco solo le cambiate (e se cambiano i ritorni)
            var retSig = JSON.stringify(m.returns.map(function (r) { return [r.id, r.type, r.name, r.on, r.exists]; }));
            var keep = {};
            m.strips.forEach(function (s) {
                var li = liOf(s);
                if (!li) return;
                var rec = stripEls[s.key];
                if (!rec || rec.sig !== stripSig(s) || rec.retSig !== retSig) {
                    if (rec) unmount(rec);
                    rec = buildExt(s);
                    rec.retSig = retSig;
                }
                if (rec.li !== li) { unmount(rec); mount(rec, li); }
                rec.s = s;
                rec.sends.forEach(function (k, i) { if (!k.dragging()) k.set(s.sends[i] || 0); });
                if (rec.intKnob && !rec.intKnob.dragging()) rec.intKnob.set(s.internal || 0);
                if (rec.choKnob && !rec.choKnob.dragging()) rec.choKnob.set(s.internalCho || 0);
                keep[s.key] = rec;
            });
            Object.keys(stripEls).forEach(function (k) { if (!keep[k]) unmount(stripEls[k]); });
            stripEls = keep;
            // Ritorni: si rifanno solo se cambiano (anche i puntini di chi manda); parts_update arriva fino a 10 volte al secondo
            var rsig = retSig + JSON.stringify(m.strips.map(function (s) { return [s.color, s.sends.map(function (v) { return Math.round((v || 0) * 50); })]; }));
            if (rsig !== retsSig) {
                retsSig = rsig;
                rets.textContent = '';
                rets.setAttribute('data-tag', tx('mixer.effetti_send'));
                m.returns.forEach(function (r, i) { rets.appendChild(buildReturn(r, i)); });
                var addRet = h('li', { class: 'mx-ret-add-li' }, [h('button', { type: 'button', class: 'mx-ret-add', 'aria-label': tx('mixer.nuovo_ritorno'), title: tx('mixer.nuovo_ritorno') }, [
                    h('i', { class: 'fas fa-plus', 'aria-hidden': 'true' }), h('span', { text: tx('mixer.nuovo_ritorno') })])]);
                addRet.firstChild.addEventListener('click', function () { openSheet({ kind: 'add', strip: null }); });
                rets.appendChild(addRet);
            }
            wireGlow();
            if (sheet) refreshSheet();
        }

        // Stato intero (GET) o delta (PATCH, evento): un delta che cambia la struttura dei ritorni rilegge tutto.
        function absorb(data) {
            if (!isObj(data)) return;
            if (data.delta === false) { load(); return; }
            if (isObj(data.tracks) && !Array.isArray(data.tracks)) {
                if (!mixer || !Array.isArray(mixer.tracks)) { load(); return; }
                mixer = mergeDelta(mixer, data);
                if (data.structural || data.created) load(); else draw();
                return;
            }
            mixer = normalize(data);
            draw();
        }
        function load() {
            var my = ++gen;
            http.request('GET', '/api/mixer').then(function (r) {
                if (my !== gen) return;
                if (r.ok && r.body) absorb(r.body.data || r.body);
                else { mixer = { available: false }; draw(); }
            });
        }

        /* ── Foglio di dettaglio (effetto, nuovo effetto, EQ traccia audio, uscita) ── */
        var sheetEl = doc.getElementById('mx-sheet'), sheetBody = doc.getElementById('mx-sheet-body'), sheetTitle = doc.getElementById('mx-sheet-title');
        function closeSheet() {
            sheet = null;
            if (sheetEl) { sheetEl.classList.remove('is-open'); sheetEl.setAttribute('aria-hidden', 'true'); }
            view.classList.remove('has-sheet');
        }
        if (sheetEl) {
            sheetEl.querySelector('[data-mx-close]').addEventListener('click', closeSheet);
            doc.addEventListener('keydown', function (e) { if (e.key === 'Escape' && sheet && !view.hidden) closeSheet(); });
        }
        function instOf(id) {
            var all = mixer && Array.isArray(mixer.instances) ? mixer.instances : (mixer && isObj(mixer.fx) && Array.isArray(mixer.fx.instances) ? mixer.fx.instances : []);
            var ret = mixer && Array.isArray(mixer.returns) ? mixer.returns : [];
            return all.concat(ret).filter(function (i) { return i.id === id; })[0] || null;
        }
        function openSheet(o) {
            sheet = o;
            if (!sheetEl) return;
            sheetEl.classList.add('is-open');
            sheetEl.setAttribute('aria-hidden', 'false');
            view.classList.add('has-sheet');
            sheet.card = null;
            refreshSheet(true);
        }
        function stripByKey(k) {
            if (!m) return null;
            for (var i = 0; i < m.strips.length; i++) if (m.strips[i].key === k) return m.strips[i];
            return null;
        }
        function stripBySrc(src) {
            if (!m) return null;
            for (var i = 0; i < m.strips.length; i++) if ((m.strips[i].csrc || m.strips[i].src) === src) return m.strips[i];
            return null;
        }
        function allInstances() {
            return mixer && Array.isArray(mixer.instances) ? mixer.instances : (mixer && isObj(mixer.fx) && Array.isArray(mixer.fx.instances) ? mixer.fx.instances : []);
        }
        function fxLabel(c) { return c.name || fxBase(c.type); }
        // "Indietro" alla lista Effetti della traccia (dal dettaglio, dall'aggiunta, dall'EQ).
        function backRow(o) {
            if (!o.strip || o.ret || o.strip.external) return null;
            var b = h('button', { type: 'button', class: 'mx-back' }, [h('i', { class: 'fas fa-chevron-left', 'aria-hidden': 'true' }), h('span', { text: tx('mixer.indietro') })]);
            b.addEventListener('click', function () { openSheet({ kind: 'chain', strip: o.strip }); });
            return b;
        }
        function refreshSheet(force) {
            if (!sheet || !sheetBody) return;
            var o = sheet;
            if (o.strip) { var cur = stripByKey(o.strip.key); if (cur) o.strip = cur; }
            if (o.kind === 'chain') {
                if (dragging) return;
                var csig = JSON.stringify([stripSig(o.strip), history.length, o.menu, chainsList, mixer && mixer.drawer, armed]);
                if (!force && csig === o.sig) return;
                o.sig = csig;
                var keepScroll = sheetBody.scrollTop;
                chainSheet(o);
                sheetBody.scrollTop = keepScroll;
            } else if (o.kind === 'fx') {
                var inst = instOf(o.id);
                if (!inst) { if (o.strip && !o.ret) openSheet({ kind: 'chain', strip: o.strip }); else closeSheet(); return; }
                var title = inst.name || (o.ret ? o.ret.name : fxBase(inst.type));
                sheetTitle.textContent = title;
                sheetEl.style.setProperty('--fc', o.ret ? o.ret.color : P.color(inst.type));
                if (o.card && !force) { o.card.update(inst, m.available); return; }
                sheetBody.textContent = '';
                var back = backRow(o);
                if (back) sheetBody.appendChild(back);
                o.card = MS.fxCard.create({ inst: inst, title: title, api: http, say: say, errorText: errText, compact: false, presets: true,
                    sourceLabel: function (src) { return src; },
                    onToggle: function () { load(); } });
                o.card.update(inst, m.available);
                var mine = o.strip && !o.ret && chainIds(o.strip).indexOf(inst.id) >= 0;
                if (o.ret || inst.mode === 'send') sheetBody.appendChild(modeToggle(inst, o));
                sheetBody.appendChild(o.card.el);
                if (mine) {
                    var rm = h('button', { type: 'button', class: 'mx-btn mx-btn-quiet' }, [h('i', { class: 'fas fa-trash-alt', 'aria-hidden': 'true' }), ' ' + tx('mixer.togli_dalla_catena')]);
                    rm.addEventListener('click', function () {
                        var s = o.strip;
                        chainOp(s, chainIds(s).filter(function (x) { return x !== inst.id; }), null, tx('mixer.fatto_tolto', { nome: title, traccia: s.name }));
                        openSheet({ kind: 'chain', strip: s });
                    });
                    sheetBody.appendChild(h('div', { class: 'mx-sheet-actions' }, [rm]));
                }
                // Insert <-> Send: scelta rara, sotto "Avanzate" (solo per riverbero, eco, chorus)
                if (!o.ret && inst.mode !== 'send' && SEND_TYPES.indexOf(inst.type) >= 0) {
                    var adv = h('details', { class: 'mx-adv' }, [h('summary', { text: tx('mixer.avanzate') })]);
                    adv.appendChild(modeToggle(inst, o));
                    sheetBody.appendChild(adv);
                }
            } else if (o.kind === 'add' && force) {
                var sendOnly = !o.strip;
                sheetTitle.textContent = sendOnly ? tx('mixer.nuovo_ritorno') : tx('mixer.aggiungi_a', { nome: o.strip.name });
                sheetEl.style.setProperty('--fc', o.strip ? o.strip.color : '#b794ff');
                sheetBody.textContent = '';
                var backA = backRow(o);
                if (backA) sheetBody.appendChild(backA);
                // Un tocco: l'effetto entra in fondo alla catena della traccia (in serie). Riverbero/Eco condivisi = manopole
                // di mandata sulla striscia; il nuovo ritorno si crea dal "+" dei Ritorni (sendOnly).
                var grid = h('div', { class: 'mx-addgrid' });
                P.ORDER.forEach(function (t) {
                    var okHere = !sendOnly || SEND_TYPES.indexOf(t) >= 0;
                    if (!okHere) return;
                    var b = h('button', { type: 'button', class: 'mx-addfx' }, [
                        h('i', { class: 'fas ' + P.icon(t), 'aria-hidden': 'true' }), h('span', { text: fxBase(t) })]);
                    b.style.setProperty('--fc', P.color(t));
                    b.addEventListener('click', function () {
                        if (sendOnly) { addReturn(t); return; }
                        var s = o.strip, ids = chainIds(s);
                        b.disabled = true;
                        chainOp(s, ids, { type: t, at: ids.length }, tx('mixer.fatto_aggiunto', { nome: fxBase(t), traccia: s.name }), function (added) {
                            if (added) openSheet({ kind: 'fx', id: added, strip: s }); else b.disabled = false;
                        });
                    });
                    grid.appendChild(b);
                });
                sheetBody.appendChild(grid);
                sheetBody.appendChild(h('p', { class: 'mx-hint', text: tx(sendOnly ? 'mixer.aggiungi_aiuto_send' : o.strip.audio ? 'mixer.aggiungi_aiuto_audio' : 'mixer.aggiungi_aiuto') }));
                var existing = sendOnly ? existingFx(o.strip, 'send') : existingFx(o.strip, 'insert').concat(existingFx(o.strip, 'send'));
                if (existing.length) {
                    var more = h('details', { class: 'mx-adv' }, [h('summary', { text: tx(sendOnly ? 'mixer.esistenti' : 'mixer.usa_esistente') })]);
                    var old = h('div', { class: 'mx-addgrid mx-addold' });
                    existing.forEach(function (e) {
                        var eb = h('button', { type: 'button', class: 'mx-addfx mx-addfx-old' + (e.note ? ' has-note' : ''), disabled: !!e.here, title: e.title || '' }, [
                            h('i', { class: 'fas ' + P.icon(e.type), 'aria-hidden': 'true' }), h('span', { text: e.name }),
                            e.note ? h('small', { class: 'mx-addfx-note', text: e.note }) : null]);
                        eb.style.setProperty('--fc', e.color);
                        eb.addEventListener('click', e.pick);
                        old.appendChild(eb);
                    });
                    more.appendChild(old);
                    sheetBody.appendChild(more);
                }
            } else if (o.kind === 'eq' && force) {
                sheetTitle.textContent = 'EQ · ' + o.strip.name;
                sheetEl.style.setProperty('--fc', P.color('eq'));
                sheetBody.textContent = '';
                var backE = backRow(o);
                if (backE) sheetBody.appendChild(backE);
                if (MS.peqEditor) {
                    sheetEl.style.setProperty('--fc', P.color('peq'));
                    var st = o.strip, start = st.peq ? PC.fromList(st.peq) : st.eq ? PC.fromLegacy(st.eq.low || 0, st.eq.mid || 0, st.eq.high || 0) : PC.defaults();
                    var busyP = false, nextP = null;
                    var sendPeq = function (vals) {                  // una richiesta alla volta, l'ultimo valore vince
                        if (busyP) { nextP = vals; return; }
                        busyP = true;
                        http.request('PATCH', '/api/audio_tracks/' + st.audioId, { peq: vals.map(function (v) { return Math.round(v * 10000) / 10000; }) }).then(function (r) {
                            busyP = false;
                            if (!r.ok) say(errText(r), 'error');
                            var n = nextP;
                            nextP = null;
                            if (n) sendPeq(n);
                        });
                    };
                    var ed = MS.peqEditor.create({ color: P.color('peq'), label: tx('peq.curva'), onChange: function (vals) { st.peq = vals; sendPeq(vals); } });
                    ed.set(start, true);
                    sheetBody.appendChild(ed.el);
                } else if (MS.studioAudio && MS.studioAudio.eqCard) {
                    var card = MS.studioAudio.eqCard({ send: function (slot, body) { return http.request('PATCH', '/api/audio_tracks/' + slot, body).then(function (r) { if (!r.ok) say(errText(r), 'error'); return r; }); } });
                    card.update({ id: o.strip.audioId, eq: o.strip.eq }, false);
                    sheetBody.appendChild(card.el);
                }
            } else if (o.kind === 'out' && force) {
                sheetTitle.textContent = tx('mixer.uscita_di', { nome: o.strip.name });
                sheetEl.style.setProperty('--fc', o.strip.color);
                sheetBody.textContent = '';
                sheetBody.appendChild(outPicker(o.strip));
            }
        }

        /* ── Lista Effetti della traccia (stile GarageBand): una riga per effetto con maniglia, interruttore, cestino;
         * "+ Aggiungi" in fondo; menu ⋯ (catene pronte/tue, salva, copia su un'altra traccia, svuota, cassetto); Annulla.
         * Trascinando si muove solo la riga (transform, un rAF), una richiesta sola al rilascio. ── */
        var CHAIN_NAMES = { clean: 'fxp.chain_clean', crunch: 'fxp.chain_crunch', lead: 'fxp.chain_lead', ambient: 'fxp.chain_ambient' };
        var history = [], HISTORY_MAX = 10, chainsList = null, chainsLoading = false, dragging = false, armed = null, armTimer = 0;
        function fxChanged() { doc.dispatchEvent(new root.CustomEvent('matsynth:fxchange')); load(); }
        function snapshot(s) {
            var on = {};
            s.chain.forEach(function (c) { if (!c.shared) on[c.id] = c.on; });
            return { src: s.csrc || s.src, order: chainIds(s), on: on, added: [] };
        }
        // Ogni modifica finisce nella pila (ultime 10); l'avviso ha "Annulla" per 6 s (quiet: solo pila, es. interruttore).
        function remember(entry, msg, quiet) {
            entry.msg = msg;
            history.push(entry);
            if (history.length > HISTORY_MAX) history.shift();
            if (!quiet && MS.shell && MS.shell.toast) {
                MS.shell.toast(msg, 'info', 6000, { action: { label: tx('mixer.annulla'), fn: function () { undo(entry); } } });
            }
            if (sheet && sheet.kind === 'chain') refreshSheet(true);
        }
        function undo(entry) {
            if (!entry) entry = history[history.length - 1];
            var i = history.indexOf(entry);
            if (i < 0) return;                            // gia' annullato
            history.splice(i, 1);
            var plan = undoPlan(entry, allInstances());
            http.request('POST', '/api/fx/chain/' + encodeURIComponent(entry.src), { order: plan.order }).then(function (r) {
                if (!r.ok) { say(errText(r), 'error'); fxChanged(); return; }
                var jobs = plan.remove.map(function (id) { return http.request('DELETE', '/api/fx/' + encodeURIComponent(id)); })
                    .concat(plan.toggles.map(function (t) { return http.request('POST', '/api/fx/' + encodeURIComponent(t.id), { on: t.on }); }));
                Promise.all(jobs).then(function () {
                    fxChanged();
                    say(tx('mixer.annullato', { cosa: entry.msg }), 'info');
                    if (sheet && sheet.kind === 'chain') refreshSheet(true);
                });
            });
        }
        // Modifica della fila con istantanea per Annulla.
        function chainOp(s, order, insert, msg, then) {
            var e = snapshot(s);
            chainEdit(s, order, insert, function (added, ok) {
                if (ok) { if (added) e.added = [added]; remember(e, msg); }
                if (then) then(added, ok);
            });
        }
        function toggleFx(s, c, li, sw) {
            var e = snapshot(s), next = !c.on, nm = fxLabel(c);
            c.on = next;                                   // subito a vista; lo stato vero arriva con load()
            li.classList.toggle('is-on', next);
            sw.setAttribute('aria-checked', String(next));
            http.request('POST', '/api/fx/' + encodeURIComponent(c.id), { on: next }).then(function (r) {
                if (!r.ok) { say(errText(r), 'error'); fxChanged(); return; }
                fxChanged();
                remember(e, tx(next ? 'mixer.fatto_acceso' : 'mixer.fatto_spento', { nome: nm }), true);
            });
        }
        function needChains() {
            if (chainsList || chainsLoading) return;
            chainsLoading = true;
            http.request('GET', '/api/fx/chains').then(function (r) {
                chainsLoading = false;
                if (r.ok && r.body && Array.isArray(r.body.chains)) { chainsList = r.body.chains; refreshSheet(); }
            });
        }
        function chainName(c) {
            if (c.user) return c.name;
            return CHAIN_NAMES[c.id] ? tx(CHAIN_NAMES[c.id]) : c.id;
        }
        // Carica una catena pronta/tua ({chain}) o copia quella di un'altra traccia ({copy_from}) su `s`; si annulla.
        function chainLoad(s, body, msg) {
            var e = snapshot(s);
            body.src = s.csrc || s.src;
            http.request('POST', '/api/fx/chain', body).then(function (r) {
                if (!r.ok) { say(errText(r), 'error'); return; }
                e.added = r.body && Array.isArray(r.body.added) ? r.body.added : [];
                fxChanged();
                remember(e, msg);
            });
        }
        // Pulsante "pericoloso": il primo tocco lo arma (3 s), il secondo esegue.
        function twoTap(key, b, fn) {
            if (armed === key) b.classList.add('is-armed');
            b.addEventListener('click', function () {
                if (armed === key) { armed = null; root.clearTimeout(armTimer); fn(); return; }
                armed = key;
                root.clearTimeout(armTimer);
                armTimer = root.setTimeout(function () { armed = null; refreshSheet(); }, 3000);
                refreshSheet(true);
                say(tx('mixer.conferma_tocca'), 'info');
            });
            return b;
        }
        function icon(cls) { return h('i', { class: 'fas ' + cls, 'aria-hidden': 'true' }); }
        function fxRow(s, c, movable) {
            var nm = fxLabel(c);
            var li = h('li', { class: 'mx-crow' + (c.on ? ' is-on' : '') + (movable ? '' : ' is-shared'), 'data-id': c.id });
            li.style.setProperty('--fc', P.color(c.type));
            if (movable) li.appendChild(h('button', { type: 'button', class: 'mx-grip', 'aria-label': tx('mixer.trascina', { nome: nm }), title: tx('mixer.trascina', { nome: nm }) }, [icon('fa-grip-lines')]));
            else li.appendChild(h('span', { class: 'mx-grip is-fixed', title: tx('mixer.condiviso_aiuto') }, [icon('fa-link')]));
            var open = h('button', { type: 'button', class: 'mx-crow-open', 'aria-label': tx('mixer.apri', { nome: nm }) }, [
                h('span', { class: 'mx-crow-ico' }, [icon(P.icon(c.type))]),
                h('span', { class: 'mx-crow-name', text: nm }),
                c.shared ? h('small', { class: 'mx-crow-tag', text: tx('mixer.condiviso_breve') }) : null,
                h('i', { class: 'fas fa-chevron-right mx-crow-chev', 'aria-hidden': 'true' })]);
            open.addEventListener('click', function () { openSheet({ kind: 'fx', id: c.id, strip: s }); });
            var sw = h('button', { type: 'button', class: 'mx-switch', role: 'switch', 'aria-checked': String(!!c.on), 'aria-label': tx('mixer.accendi', { nome: nm }) },
                [h('span', { class: 'mx-switch-knob', 'aria-hidden': 'true' })]);
            sw.addEventListener('click', function () { toggleFx(s, c, li, sw); });
            li.appendChild(open);
            li.appendChild(sw);
            if (movable) {
                var rm = h('button', { type: 'button', class: 'mx-crow-rm', 'aria-label': tx('mixer.togli_nome', { nome: nm }), title: tx('mixer.togli_nome', { nome: nm }) }, [icon('fa-trash-alt')]);
                rm.addEventListener('click', function () {
                    li.classList.add('is-leaving');
                    chainOp(s, chainIds(s).filter(function (x) { return x !== c.id; }), null, tx('mixer.fatto_tolto', { nome: nm, traccia: s.name }));
                });
                li.appendChild(rm);
            } else li.appendChild(h('span', { class: 'mx-crow-rm is-empty', 'aria-hidden': 'true' }));
            return li;
        }
        function eqRow(s) {
            var flat = eqFlat(s);
            var li = h('li', { class: 'mx-crow is-fixed' + (flat ? '' : ' is-on') });
            li.style.setProperty('--fc', P.color('eq'));
            li.appendChild(h('span', { class: 'mx-grip is-fixed', 'aria-hidden': 'true' }, [icon('fa-thumbtack')]));
            var open = h('button', { type: 'button', class: 'mx-crow-open', 'aria-label': tx('mixer.apri', { nome: 'EQ' }) }, [
                h('span', { class: 'mx-crow-ico' }, [icon('fa-sliders-h')]), h('span', { class: 'mx-crow-name', text: 'EQ' }),
                h('small', { class: 'mx-crow-tag', text: tx(flat ? 'mixer.eq_piatto' : 'mixer.eq_attivo') }),
                h('i', { class: 'fas fa-chevron-right mx-crow-chev', 'aria-hidden': 'true' })]);
            open.addEventListener('click', function () { openSheet({ kind: 'eq', strip: s }); });
            li.appendChild(open);
            return li;
        }
        function chainSheet(o) {
            var s = o.strip, priv = s.chain.filter(function (c) { return !c.shared; }), shr = s.chain.filter(function (c) { return c.shared; });
            sheetTitle.textContent = tx('mixer.effetti_di', { nome: s.name });
            sheetEl.style.setProperty('--fc', s.color);
            sheetBody.textContent = '';
            var last = history[history.length - 1];
            var undoB = h('button', { type: 'button', class: 'mx-tool', disabled: !last, title: last ? tx('mixer.annulla_cosa', { cosa: last.msg }) : tx('mixer.niente_da_annullare') },
                [icon('fa-undo'), h('span', { text: tx('mixer.annulla') })]);
            undoB.addEventListener('click', function () { undo(); });
            var menuB = h('button', { type: 'button', class: 'mx-tool' + (o.menu ? ' is-open' : ''), 'aria-expanded': String(!!o.menu) },
                [icon('fa-ellipsis-h'), h('span', { text: tx('mixer.menu_catena') })]);
            menuB.addEventListener('click', function () { o.menu = !o.menu; if (o.menu) needChains(); refreshSheet(true); });
            sheetBody.appendChild(h('div', { class: 'mx-chain-bar' }, [undoB, menuB]));
            if (o.menu) sheetBody.appendChild(chainMenu(s, o, priv));
            var list = h('ol', { class: 'mx-chain', 'aria-label': tx('mixer.effetti') });
            list.appendChild(h('li', { class: 'mx-chain-io', 'aria-hidden': 'true' }, [icon(s.icon), h('span', { text: s.sound || s.name })]));
            if (s.audio) list.appendChild(eqRow(s));
            priv.forEach(function (c) { list.appendChild(fxRow(s, c, true)); });
            shr.forEach(function (c) { list.appendChild(fxRow(s, c, false)); });
            if (!s.chain.length) list.appendChild(h('li', { class: 'mx-chain-empty', text: tx('mixer.catena_vuota') }));
            var add = h('button', { type: 'button', class: 'mx-chain-add' }, [icon('fa-plus'), h('span', { text: tx('mixer.aggiungi_effetto') })]);
            add.addEventListener('click', function () { openSheet({ kind: 'add', strip: s, back: 'chain' }); });
            list.appendChild(h('li', { class: 'mx-chain-addli' }, [add]));
            list.appendChild(h('li', { class: 'mx-chain-io is-out', 'aria-hidden': 'true' }, [icon('fa-sign-out-alt'), h('span', { text: tx('mixer.uscita') + ' ' + outText(s) })]));
            sheetBody.appendChild(list);
            if (priv.length > 1) sheetBody.appendChild(h('p', { class: 'mx-hint', text: tx('mixer.trascina_aiuto') }));
            wireDrag(list, s, o);
            if (o.focusId) {
                var g = list.querySelector('.mx-crow[data-id="' + o.focusId + '"] .mx-grip');
                o.focusId = null;
                if (g) g.focus();
            }
        }
        function chainMenu(s, o, priv) {
            var box = h('div', { class: 'mx-cmenu' });
            function chips(arr) {
                var row = h('div', { class: 'mx-cchips' });
                arr.forEach(function (c) {
                    var nm = chainName(c);
                    var dots = h('span', { class: 'mx-cdots', 'aria-hidden': 'true' });
                    (c.types || []).forEach(function (t) {
                        var d = h('span', { class: 'mx-cdot' + ((c.on || []).indexOf(t) >= 0 ? ' is-on' : '') });
                        d.style.setProperty('--fc', P.color(t));
                        dots.appendChild(d);
                    });
                    var b = h('button', { type: 'button', class: 'mx-cchip' }, [h('span', { text: nm }), dots]);
                    b.addEventListener('click', function () { o.menu = false; chainLoad(s, { chain: c.id }, tx('mixer.fatto_caricata', { nome: nm, traccia: s.name })); });
                    var wrap = h('span', { class: 'mx-cchip-w' }, [b]);
                    if (c.user) {
                        wrap.appendChild(twoTap('delc:' + c.id, h('button', { type: 'button', class: 'mx-cchip-x', 'aria-label': tx('mixer.elimina_catena', { nome: nm }), title: tx('mixer.elimina_catena', { nome: nm }) }, [icon('fa-times')]), function () {
                            http.request('DELETE', '/api/fx/chains/' + encodeURIComponent(c.id)).then(function (r) {
                                if (!r.ok) { say(errText(r), 'error'); return; }
                                chainsList = r.body.chains;
                                refreshSheet(true);
                            });
                        }));
                    }
                    row.appendChild(wrap);
                });
                return row;
            }
            box.appendChild(h('h4', { class: 'mx-addh', text: tx('mixer.catene_pronte') }));
            if (!chainsList) box.appendChild(h('p', { class: 'mx-hint', text: tx('mixer.caricamento') }));
            else {
                box.appendChild(chips(chainsList.filter(function (c) { return !c.user; })));
                var mine = chainsList.filter(function (c) { return c.user; });
                if (mine.length) {
                    box.appendChild(h('h4', { class: 'mx-addh', text: tx('mixer.catene_mie') }));
                    box.appendChild(chips(mine));
                }
                box.appendChild(h('p', { class: 'mx-hint', text: tx('mixer.carica_aiuto') }));
            }
            // Salva
            box.appendChild(h('h4', { class: 'mx-addh', text: tx('mixer.salva_catena') }));
            var inp = h('input', { type: 'text', class: 'mx-cname', maxlength: '40', placeholder: tx('mixer.nome_catena'), 'aria-label': tx('mixer.nome_catena'), disabled: !priv.length });
            var sv = h('button', { type: 'button', class: 'mx-btn', disabled: !priv.length }, [icon('fa-save'), ' ' + tx('mixer.salva')]);
            function save() {
                var v = (inp.value || '').trim();
                if (!v) { inp.focus(); return; }
                http.request('POST', '/api/fx/chains', { src: s.csrc || s.src, name: v }).then(function (r) {
                    if (!r.ok) { say(errText(r), 'error'); return; }
                    chainsList = r.body.chains;
                    say(tx('mixer.catena_salvata', { nome: v }), 'ok');
                    refreshSheet(true);
                });
            }
            sv.addEventListener('click', save);
            inp.addEventListener('keydown', function (e) { if (e.key === 'Enter') save(); });
            box.appendChild(h('div', { class: 'mx-csave' }, [inp, sv]));
            if (!priv.length) box.appendChild(h('p', { class: 'mx-hint', text: tx('mixer.niente_da_salvare') }));
            // Copia su un'altra traccia
            box.appendChild(h('h4', { class: 'mx-addh', text: tx('mixer.copia_su') }));
            var others = (m ? m.strips : []).filter(function (d) { return d.key !== s.key && !d.external; });
            if (!priv.length || !others.length) box.appendChild(h('p', { class: 'mx-hint', text: tx(!priv.length ? 'mixer.niente_da_copiare' : 'mixer.nessuna_traccia') }));
            else {
                var row = h('div', { class: 'mx-cchips' });
                others.forEach(function (d) {
                    var b = h('button', { type: 'button', class: 'mx-cchip mx-ctrack' }, [icon(d.icon), h('span', { text: d.name })]);
                    b.style.setProperty('--fc', d.color);
                    b.addEventListener('click', function () {
                        o.menu = false;
                        chainLoad(d, { copy_from: s.csrc || s.src }, tx('mixer.fatto_copiata', { da: s.name, traccia: d.name }));
                    });
                    row.appendChild(b);
                });
                box.appendChild(row);
                box.appendChild(h('p', { class: 'mx-hint', text: tx('mixer.copia_aiuto') }));
            }
            // Svuota
            if (priv.length) {
                box.appendChild(h('div', { class: 'mx-sheet-actions' }, [twoTap('clear:' + s.key, h('button', { type: 'button', class: 'mx-btn mx-btn-quiet mx-btn-danger' }, [icon('fa-eraser'), ' ' + tx('mixer.svuota')]), function () {
                    o.menu = false;
                    chainOp(s, [], null, tx('mixer.fatto_svuotata', { traccia: s.name }));
                })]));
            }
            // Cassetto: effetti tolti (con le loro manopole); da qui si eliminano per sempre
            var drawer = (mixer && Array.isArray(mixer.drawer) ? mixer.drawer : []).map(instOf).filter(Boolean);
            if (drawer.length) {
                box.appendChild(h('h4', { class: 'mx-addh', text: tx('mixer.cassetto') }));
                var dl = h('div', { class: 'mx-cdrawer' });
                drawer.forEach(function (inst) {
                    var nm = inst.name || fxBase(inst.type);
                    var it = h('div', { class: 'mx-cdrawer-it' }, [icon(P.icon(inst.type)), h('span', { text: nm })]);
                    it.style.setProperty('--fc', P.color(inst.type));
                    it.appendChild(twoTap('del:' + inst.id, h('button', { type: 'button', class: 'mx-cchip-x', 'aria-label': tx('mixer.elimina_def', { nome: nm }), title: tx('mixer.elimina_def', { nome: nm }) }, [icon('fa-trash-alt')]), function () {
                        http.request('DELETE', '/api/fx/' + encodeURIComponent(inst.id)).then(function (r) {
                            if (!r.ok) { say(errText(r), 'error'); return; }
                            say(tx('mixer.eliminato', { nome: nm }), 'info');
                            fxChanged();
                        });
                    }));
                    dl.appendChild(it);
                });
                box.appendChild(dl);
                box.appendChild(h('p', { class: 'mx-hint', text: tx('mixer.cassetto_aiuto') }));
            }
            return box;
        }
        // Trascinamento dalla maniglia (dito e mouse insieme: la maniglia ha touch-action none, quindi parte subito);
        // frecce su/giu' dalla tastiera.
        function wireDrag(list, s, o) {
            function rows() { return Array.prototype.slice.call(list.querySelectorAll('.mx-crow[data-id]:not(.is-shared)')); }
            list.addEventListener('pointerdown', function (e) {
                var grip = e.target.closest ? e.target.closest('.mx-grip') : null;
                if (!grip || grip.classList.contains('is-fixed') || (e.pointerType === 'mouse' && e.button !== 0)) return;
                var li = grip.parentNode, all = rows(), from = all.indexOf(li);
                if (from < 0 || all.length < 2) return;
                e.preventDefault();
                var rects = all.map(function (r) { return r.getBoundingClientRect(); });
                var mids = rects.map(function (r) { return r.top + r.height / 2; });
                var step = rects[1].top - rects[0].top;
                var y0 = e.clientY, lastY = y0, to = from, raf = 0;
                var lo = rects[0].top - rects[from].top, hi = rects[all.length - 1].top - rects[from].top;
                dragging = true;
                try { grip.setPointerCapture(e.pointerId); } catch (err) { /* niente */ }
                list.classList.add('is-dragging');
                li.classList.add('is-drag');
                function paint() {
                    raf = 0;
                    var dy = clamp(lastY - y0, lo, hi);
                    li.style.transform = 'translateY(' + dy + 'px)';
                    to = dropIndex(mids, from, mids[from] + dy);
                    all.forEach(function (r, i) {
                        if (i === from) return;
                        var sh = from < to && i > from && i <= to ? -step : from > to && i >= to && i < from ? step : 0;
                        r.style.transform = sh ? 'translateY(' + sh + 'px)' : '';
                    });
                }
                function move(ev) { lastY = ev.clientY; if (!raf) raf = root.requestAnimationFrame(paint); }
                function up() {
                    grip.removeEventListener('pointermove', move);
                    grip.removeEventListener('pointerup', up);
                    grip.removeEventListener('pointercancel', up);
                    if (raf) { root.cancelAnimationFrame(raf); paint(); }
                    list.classList.remove('is-dragging');
                    li.classList.remove('is-drag');
                    all.forEach(function (r) { r.style.transform = ''; });
                    dragging = false;
                    if (to === from) return;
                    list.insertBefore(li, from < to ? all[to].nextSibling : all[to]);   // gia' al suo posto: niente salto
                    chainOp(s, moveId(chainIds(s), li.getAttribute('data-id'), to), null, tx('mixer.fatto_spostato', { nome: li.querySelector('.mx-crow-name').textContent, traccia: s.name }));
                }
                grip.addEventListener('pointermove', move);
                grip.addEventListener('pointerup', up);
                grip.addEventListener('pointercancel', up);
            });
            list.addEventListener('keydown', function (e) {
                var grip = e.target.closest ? e.target.closest('.mx-grip') : null;
                if (!grip || grip.classList.contains('is-fixed') || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return;
                e.preventDefault();
                var id = grip.parentNode.getAttribute('data-id'), ids = chainIds(s), i = ids.indexOf(id), j = i + (e.key === 'ArrowUp' ? -1 : 1);
                if (i < 0 || j < 0 || j >= ids.length) return;
                o.focusId = id;
                chainOp(s, moveId(ids, id, j), null, tx('mixer.fatto_spostato', { nome: grip.parentNode.querySelector('.mx-crow-name').textContent, traccia: s.name }));
            });
        }

        // Effetti che esistono gia' e che questa traccia puo' usare: [{type, name, color, note, here, title, pick}].
        function existingFx(strip, mode) {
            var out = [];
            if (mode === 'send') {
                if (strip.sendMode === 'fluid') {
                    var ir = S.internalReturn(), il = strip.internal || 0;
                    out.push({ type: 'rev', name: ir.name, color: ir.color, here: il > 0.001, title: tx('mixer.rev_interno_aiuto'),
                        note: il > 0.001 ? tx('mixer.gia_attivo', { pct: pct(il) }) : tx('mixer.alza_mandata'),
                        pick: function () { setSend(strip, ir, 0.5, true); closeSheet(); say(tx('mixer.mandata_attiva', { nome: ir.name, traccia: strip.name }), 'info'); } });
                    var ic = S.internalChorus(), cl = strip.internalCho || 0;
                    out.push({ type: 'chorus', name: ic.name, color: ic.color, here: cl > 0.001, title: tx('mixer.cho_interno_aiuto'),
                        note: cl > 0.001 ? tx('mixer.gia_attivo', { pct: pct(cl) }) : tx('mixer.alza_mandata'),
                        pick: function () { setSend(strip, ic, 0.5, true); closeSheet(); say(tx('mixer.mandata_attiva', { nome: ic.name, traccia: strip.name }), 'info'); } });
                }
                (m.returns || []).forEach(function (r, ri) {
                    if (!r.exists || !r.id) return;
                    var lv = strip.sends[ri] || 0;
                    out.push({ type: r.type, name: r.name, color: r.color, here: lv > 0.001, note: lv > 0.001 ? tx('mixer.gia_attivo', { pct: pct(lv) }) : tx('mixer.alza_mandata'),
                        pick: function () { setSend(strip, r, 0.5, true); closeSheet(); say(tx('mixer.mandata_attiva', { nome: r.name, traccia: strip.name }), 'info'); } });
                });
                return out;
            }
            var mine = {}, free = {};
            strip.chain.forEach(function (c) { mine[c.id] = true; });
            (mixer && Array.isArray(mixer.drawer) ? mixer.drawer : []).forEach(function (id) { free[id] = true; });
            var all = allInstances();
            var retIds = {};
            (m.returns || []).forEach(function (r) { if (r.id) retIds[r.id] = true; });
            all.forEach(function (inst) {
                if (retIds[inst.id] || inst.mode === 'send' || mine[inst.id]) return;
                var shared = !free[inst.id], nm = inst.name || fxBase(inst.type);
                out.push({ type: inst.type, name: nm, color: P.color(inst.type), note: shared ? tx('mixer.in_uso_altrove') : tx('mixer.nel_cassetto'),
                    title: tx(shared ? 'mixer.esistente_condiviso_aiuto' : 'mixer.esistente_aiuto'),
                    pick: function () {
                        if (!shared) {
                            chainOp(strip, chainIds(strip).concat([inst.id]), null, tx('mixer.fatto_aggiunto', { nome: nm, traccia: strip.name }), function (x, ok) {
                                if (ok) openSheet({ kind: 'fx', id: inst.id, strip: strip });
                            });
                            return;
                        }
                        if (chainIds(strip).length) { say(tx('mixer.condividi_serve_vuota'), 'info'); return; }
                        http.request('POST', '/api/audio_graph', { op: 'connect', from: 'src:' + (strip.csrc || strip.src), to: 'fx:' + inst.id }).then(function (r) {
                            if (!r.ok) { say(errText(r), 'error'); return; }
                            fxChanged();
                            openSheet({ kind: 'fx', id: inst.id, strip: strip });
                        });
                    } });
            });
            return out;
        }
        function chainIds(s) { return s.chain.filter(function (c) { return !c.shared; }).map(function (c) { return c.id; }); }
        var SEND_TYPES = ['rev', 'chorus', 'delay'];      // fx_types.FX_TYPES[..]['send']
        // Nuovo ritorno: istanza in modo send; ogni striscia ne ha la manopola e il foglio si apre sull'effetto.
        function addReturn(type) {
            http.request('POST', '/api/fx', { type: type, mode: 'send' }).then(function (r) {
                if (!r.ok) { say(errText(r), 'error'); return; }
                doc.dispatchEvent(new root.CustomEvent('matsynth:fxchange'));
                load();
                var id = r.body ? r.body.added : null;
                if (id) openSheet({ kind: 'fx', id: id, ret: { name: fxBase(type), color: P.color(type) } }); else closeSheet();
            });
        }
        // Insert / Send di un effetto che lo ammette. Send -> Insert: entra nella catena delle sorgenti che gli mandavano
        // (o della striscia da cui e' aperto); il backend toglie i send delle tracce. Insert -> Send: esce dalle catene.
        function modeToggle(inst, o) {
            var wrap = h('div', { class: 'fx-mode mx-addmode', role: 'group', 'aria-label': tx('patch.modo') });
            var can = SEND_TYPES.indexOf(inst.type) >= 0;
            var cur = inst.mode === 'send' || o.ret ? 'send' : 'insert';
            [['insert', 'mixer.modo_insert', 'mixer.modo_insert_aiuto'], ['send', 'mixer.modo_send', 'mixer.modo_send_aiuto']].forEach(function (md) {
                var off = !can && md[0] === 'send';
                var b = h('button', { type: 'button', class: 'fx-mode-b', 'aria-pressed': String(cur === md[0]), disabled: off,
                    title: off ? tx('mixer.solo_in_serie') : tx(md[2]) }, [h('strong', { text: tx(md[1]) }), h('small', { text: tx(md[2]) })]);
                b.addEventListener('click', function () {
                    if (cur === md[0]) return;
                    var body = { mode: md[0] };
                    if (md[0] === 'insert') {
                        var srcs = [];
                        (m.returns || []).forEach(function (r, ri) {
                            if (r.id !== inst.id) return;
                            m.strips.forEach(function (s) { if ((s.sends[ri] || 0) > 0.001 && !s.audio && srcs.indexOf(s.src) < 0) srcs.push(s.src); });
                        });
                        if (!srcs.length && o.strip) srcs.push(o.strip.csrc || o.strip.src);
                        if (!srcs.length) { say(tx('mixer.scegli_traccia_insert'), 'info'); return; }
                        body.sources = srcs;
                    }
                    http.request('POST', '/api/fx/' + encodeURIComponent(inst.id), body).then(function (r) {
                        if (!r.ok) { say(errText(r), 'error'); return; }
                        doc.dispatchEvent(new root.CustomEvent('matsynth:fxchange'));
                        load();
                        closeSheet();
                    });
                });
                wrap.appendChild(b);
            });
            return wrap;
        }
        function chainEdit(s, order, insert, then) {
            var body = { order: order };
            if (insert) body.insert = insert;
            http.request('POST', '/api/fx/chain/' + encodeURIComponent(s.csrc || s.src), body).then(function (r) {
                if (!r.ok) { say(errText(r), 'error'); if (then) then(null, false); return; }
                doc.dispatchEvent(new root.CustomEvent('matsynth:fxchange'));
                load();
                if (then) then(r.body ? r.body.added : null, true);
            });
        }
        function outPicker(s) {
            var outs = mixer && isObj(mixer.outputs) ? mixer.outputs : {};
            var pairs = Array.isArray(outs.pairs) ? outs.pairs : ['1,2'];
            var cur = isObj(outs.routes) && Array.isArray(outs.routes[s.src]) ? outs.routes[s.src] : [];
            var wrap = h('div', { class: 'mx-outgrid', role: 'group' });
            pairs.forEach(function (p) {
                var on = cur.indexOf(p) >= 0;
                var b = h('button', { type: 'button', class: 'mx-outpair', 'aria-pressed': String(on) }, [h('strong', { text: String(p).replace(',', '–') }), h('small', { text: tx('mixer.uscite') })]);
                b.addEventListener('click', function () {
                    var next = on ? cur.filter(function (x) { return x !== p; }) : cur.concat([p]);
                    var routes = {};
                    routes[s.src] = next;
                    http.request('POST', '/api/audio_routes', { routes: routes }).then(function (r) {
                        if (!r.ok) { say(errText(r), 'error'); return; }
                        load();
                        root.setTimeout(function () { if (sheet && sheet.kind === 'out') refreshSheet(true); }, 300);
                    });
                });
                wrap.appendChild(b);
            });
            var box = h('div', {}, [wrap]);
            if (s.engine === 'pi' || s.audio) box.appendChild(h('p', { class: 'mx-hint', text: tx(s.audio ? 'mixer.uscita_audio_condivisa' : 'mixer.uscita_fluid_condivisa') }));
            return box;
        }

        /* ── Eventi ── */
        state.subscribe('daw', function () { if (visible()) draw(); else stale = true; });
        state.subscribe('parts', function () { if (visible()) draw(); else stale = true; });
        if (MS.api && MS.api.on) MS.api.on('mixer', function (data) { if (!view.hidden) absorb(data); });
        doc.addEventListener('matsynth:fxchange', function () { if (visible()) load(); });
        doc.addEventListener('matsynth:viewchange', function (e) {
            if (e.detail.view === 'live') { if (patchHost) patchHost.hidden = mode !== 'patch'; fitPatch(false); if (visible()) load(); }
            else { gen += 1; stale = true; closeSheet(); if (patchHost) patchHost.hidden = true; }
        });
        doc.addEventListener('matsynth:mixermode', function (e) { setMode(e.detail && e.detail.mode === 'patch' ? 'patch' : 'console', true); });
        // Navigazione a pagine: Suona ha la Console del mixer, Patchbay e Mappa sono pagine a parte.
        doc.addEventListener('matsynth:pagechange', function (e) {
            var pg = e.detail && e.detail.page;
            if (pg === 'suona') setMode('console');
            else if (pg === 'patch' || pg === 'map') setMode('patch');
            else { if (patchHost) patchHost.hidden = true; closeSheet(); }
        });
        // Da Studio o dal pannello della parte ("Apri nel mixer", una pastiglia d'effetto): Suona, Console, la striscia
        // della traccia in vista e, se c'e', il dettaglio dell'effetto.
        doc.addEventListener('matsynth:mixerfocus', function (e) {
            var d = e.detail || {};
            if (MS.shell && MS.shell.showPage) MS.shell.showPage('suona');
            if (mode !== 'console') setMode('console');
            var key = d.index >= AUDIO_BASE ? 'a' + (d.index - AUDIO_BASE) : 'm' + d.index;
            function go() {
                var rec = stripEls[key];
                if (!rec || !rec.li) return false;
                if (rec.li.scrollIntoView) rec.li.scrollIntoView({ block: 'nearest', inline: 'center', behavior: 'smooth' });
                rec.li.classList.remove('mx-flash');
                void rec.li.offsetWidth;                  // riparte l'animazione
                rec.li.classList.add('mx-flash');
                if (d.fx) openSheet({ kind: 'fx', id: d.fx, strip: rec.s });
                return true;
            }
            if (!go()) { stale = true; load(); root.setTimeout(go, 600); }
        });
        setMode(mode);
        if (stale && visible()) load();
    };

    return api;
});
