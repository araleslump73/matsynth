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

    /* ══════════════════ Parte pura ══════════════════ */

    var AUDIO_BASE = 16;
    var PALETTE = ['#00d4ff', '#ff4444', '#44ff44', '#ffcc00', '#ff66ff', '#ff8844', '#44ffff', '#88ff44',
        '#ff4488', '#4488ff', '#ffff44', '#aa44ff', '#44ffaa', '#ff8888', '#88ccff', '#cccccc'];
    var RETURNS = S.RETURNS;
    var ENGINE_ICON = { pi: 'fa-music', mug73: 'fa-wave-square', organ: 'fa-church', epiano: 'fa-keyboard', solina: 'fa-stream',
        dx7: 'fa-atom', amsynth: 'fa-chart-line', cguitar: 'fa-guitar', keyboard: 'fa-keyboard', external: 'fa-plug', audio: 'fa-microphone-alt' };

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
                eq: a.eq || null, csrc: 'matape_t' + a.id, chain: chainOf(mixer, 'matape_t' + a.id), external: false
            });
        });
        return { strips: strips, returns: returns, available: mixer.available !== false };
    }

    var normalize = S.normalize, mergeDelta = S.mergeDelta;

    // Firma di una striscia: si ridisegna solo se cambia (le altre restano, anche col dito sopra).
    function stripSig(s) {
        return JSON.stringify([s.name, s.sound, s.color, s.engine, s.mute, s.solo, s.sendMode, s.shared, s.chain, s.eq, s.external]);
    }

    var api = { model: model, normalize: normalize, mergeDelta: mergeDelta, returnsOf: returnsOf, chainOf: chainOf, engineOf: engineOf, sourceKey: sourceKey, ccDb: ccDb,
        dbText: dbText, panText: panText, pct: pct, stripSig: stripSig, RETURNS: RETURNS, AUDIO_BASE: AUDIO_BASE };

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
            var px = Math.max(460, Math.round(view.clientHeight - above - 18)) + 'px';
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
        function liOf(s) {
            return stripsHost.querySelector(s.audio ? 'li[data-au="' + s.audioId + '"]' : 'li[data-part="' + s.index + '"]');
        }

        function buildExt(s) {
            var slots = h('div', { class: 'mx-slots', role: 'group', 'aria-label': tx('mixer.effetti') });
            if (s.audio) {
                var flat = !s.eq || (!s.eq.low && !s.eq.mid && !s.eq.high);
                var eqb = h('button', { type: 'button', class: 'mx-slot' + (flat ? '' : ' is-on') }, [
                    h('span', { class: 'mx-slot-led', 'aria-hidden': 'true' }), h('i', { class: 'fas fa-sliders-h', 'aria-hidden': 'true' }),
                    h('span', { class: 'mx-slot-name', text: 'EQ' })]);
                eqb.style.setProperty('--fc', P.color('eq'));
                eqb.addEventListener('click', function () { openSheet({ kind: 'eq', strip: s }); });
                slots.appendChild(eqb);
                // Gli effetti di una traccia audio sono solo suoi: matape la fa uscire da una porta sua (matape:t<n>).
                s.chain.forEach(function (c) { slots.appendChild(slotPill(s, c)); });
                var addA = h('button', { type: 'button', class: 'mx-slot-add', 'aria-label': tx('mixer.aggiungi_effetto'), title: tx('mixer.aggiungi_effetto') },
                    [h('i', { class: 'fas fa-plus', 'aria-hidden': 'true' })]);
                addA.addEventListener('click', function () { openSheet({ kind: 'add', strip: s }); });
                slots.appendChild(addA);
            } else if (s.external) {
                slots.appendChild(h('span', { class: 'mx-slot-note', text: tx('mixer.esterno') }));
            } else {
                s.chain.forEach(function (c) { slots.appendChild(slotPill(s, c)); });
                var add = h('button', { type: 'button', class: 'mx-slot-add', 'aria-label': tx('mixer.aggiungi_effetto'), title: tx('mixer.aggiungi_effetto') },
                    [h('i', { class: 'fas fa-plus', 'aria-hidden': 'true' })]);
                add.addEventListener('click', function () { openSheet({ kind: 'add', strip: s }); });
                slots.appendChild(add);
            }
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
            var ext = h('div', { class: 'mx-ext' }, [slots, sends]);
            ext.style.setProperty('--tc', s.color);
            var out = h('button', { type: 'button', class: 'mx-out', title: tx('mixer.uscita') }, [h('i', { class: 'fas fa-sign-out-alt', 'aria-hidden': 'true' }), h('span', { text: outText(s) })]);
            out.addEventListener('click', function () { openSheet({ kind: 'out', strip: s }); });
            return { ext: ext, out: out, s: s, sig: stripSig(s), sends: sendKnobs, intKnob: intKnob, choKnob: choKnob, li: null };
        }
        function mount(rec, li) {
            var src = li.querySelector('.lv-strip-src');
            li.insertBefore(rec.ext, src ? src.nextSibling : li.firstChild);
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
        function refreshSheet(force) {
            if (!sheet || !sheetBody) return;
            var o = sheet;
            if (o.kind === 'fx') {
                var inst = instOf(o.id);
                if (!inst) { closeSheet(); return; }
                var title = inst.name || (o.ret ? o.ret.name : fxBase(inst.type));
                sheetTitle.textContent = title;
                sheetEl.style.setProperty('--fc', o.ret ? o.ret.color : P.color(inst.type));
                if (o.card && !force) { o.card.update(inst, m.available); return; }
                sheetBody.textContent = '';
                o.card = MS.fxCard.create({ inst: inst, title: title, api: http, say: say, errorText: errText, compact: false, presets: true,
                    sourceLabel: function (src) { return src; },
                    onToggle: function () { load(); } });
                o.card.update(inst, m.available);
                sheetBody.appendChild(modeToggle(inst, o));
                sheetBody.appendChild(o.card.el);
                if (o.strip && !o.ret) {
                    var rm = h('button', { type: 'button', class: 'mx-btn mx-btn-quiet' }, [h('i', { class: 'fas fa-trash-alt', 'aria-hidden': 'true' }), ' ' + tx('mixer.togli_dalla_catena')]);
                    rm.addEventListener('click', function () { chainEdit(o.strip, chainIds(o.strip).filter(function (x) { return x !== inst.id; })); closeSheet(); });
                    sheetBody.appendChild(h('div', { class: 'mx-sheet-actions' }, [moveBtn(o.strip, inst.id, -1), moveBtn(o.strip, inst.id, 1), rm]));
                }
            } else if (o.kind === 'add' && force) {
                var sendOnly = !o.strip;
                if (sendOnly) o.mode = 'send'; else if (!o.mode) o.mode = 'insert';
                sheetTitle.textContent = sendOnly ? tx('mixer.nuovo_ritorno') : tx('mixer.aggiungi_a', { nome: o.strip.name });
                sheetEl.style.setProperty('--fc', o.strip ? o.strip.color : '#b794ff');
                sheetBody.textContent = '';
                if (!sendOnly) {
                    var seg = h('div', { class: 'fx-mode mx-addmode', role: 'group', 'aria-label': tx('patch.modo') });
                    [['insert', 'mixer.modo_insert', 'mixer.modo_insert_aiuto'], ['send', 'mixer.modo_send', 'mixer.modo_send_aiuto']].forEach(function (md) {
                        var sb = h('button', { type: 'button', class: 'fx-mode-b', 'aria-pressed': String(o.mode === md[0]), title: tx(md[2]) }, [
                            h('strong', { text: tx(md[1]) }), h('small', { text: tx(md[2]) })]);
                        sb.addEventListener('click', function () { o.mode = md[0]; refreshSheet(true); });
                        seg.appendChild(sb);
                    });
                    sheetBody.appendChild(seg);
                }
                var grid = h('div', { class: 'mx-addgrid' });
                P.ORDER.forEach(function (t) {
                    var okHere = o.mode !== 'send' || SEND_TYPES.indexOf(t) >= 0;
                    var b = h('button', { type: 'button', class: 'mx-addfx' + (okHere ? '' : ' is-off'), disabled: !okHere, title: okHere ? '' : tx('mixer.solo_in_serie') }, [
                        h('i', { class: 'fas ' + P.icon(t), 'aria-hidden': 'true' }), h('span', { text: fxBase(t) })]);
                    b.style.setProperty('--fc', P.color(t));
                    b.addEventListener('click', function () {
                        if (!okHere) return;
                        if (o.mode === 'send') { addReturn(t); return; }
                        var ids = chainIds(o.strip);
                        chainEdit(o.strip, ids, { type: t, at: ids.length }, function (added) { if (added) openSheet({ kind: 'fx', id: added, strip: o.strip }); else closeSheet(); });
                    });
                    grid.appendChild(b);
                });
                // Effetti gia' esistenti, da riusare senza crearne uno nuovo: in Send i ritorni (alza la mandata di questa traccia),
                // in Insert quelli liberi (nel "cassetto") o gia' usati da un'altra sorgente (diventano condivisi).
                var existing = existingFx(o.strip, o.mode);
                sheetBody.appendChild(h('h4', { class: 'mx-addh', text: tx('mixer.esistenti') }));
                if (existing.length) {
                    var old = h('div', { class: 'mx-addgrid mx-addold' });
                    existing.forEach(function (e) {
                        var eb = h('button', { type: 'button', class: 'mx-addfx mx-addfx-old' + (e.note ? ' has-note' : ''), disabled: !!e.here, title: e.title || '' }, [
                            h('i', { class: 'fas ' + P.icon(e.type), 'aria-hidden': 'true' }), h('span', { text: e.name }),
                            e.note ? h('small', { class: 'mx-addfx-note', text: e.note }) : null]);
                        eb.style.setProperty('--fc', e.color);
                        eb.addEventListener('click', e.pick);
                        old.appendChild(eb);
                    });
                    sheetBody.appendChild(old);
                } else sheetBody.appendChild(h('p', { class: 'mx-hint', text: tx(o.mode === 'send' ? 'mixer.nessun_ritorno' : 'mixer.nessun_esistente') }));
                sheetBody.appendChild(h('h4', { class: 'mx-addh', text: tx('mixer.nuovo_effetto') }));
                sheetBody.appendChild(grid);
                sheetBody.appendChild(h('p', { class: 'mx-hint', text: tx(o.mode === 'send' ? 'mixer.aggiungi_aiuto_send' : o.strip && o.strip.audio ? 'mixer.aggiungi_aiuto_audio' : 'mixer.aggiungi_aiuto') }));
            } else if (o.kind === 'eq' && force) {
                sheetTitle.textContent = 'EQ · ' + o.strip.name;
                sheetEl.style.setProperty('--fc', P.color('eq'));
                sheetBody.textContent = '';
                if (MS.studioAudio && MS.studioAudio.eqCard) {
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
            var all = mixer && Array.isArray(mixer.instances) ? mixer.instances : [];
            var retIds = {};
            (m.returns || []).forEach(function (r) { if (r.id) retIds[r.id] = true; });
            all.forEach(function (inst) {
                if (retIds[inst.id] || inst.mode === 'send' || mine[inst.id]) return;
                var shared = !free[inst.id];
                out.push({ type: inst.type, name: inst.name || fxBase(inst.type), color: P.color(inst.type), note: shared ? tx('mixer.in_uso_altrove') : '',
                    title: tx(shared ? 'mixer.esistente_condiviso_aiuto' : 'mixer.esistente_aiuto'),
                    pick: function () {
                        if (!shared) { chainEdit(strip, chainIds(strip).concat([inst.id]), null, function () { openSheet({ kind: 'fx', id: inst.id, strip: strip }); }); return; }
                        if (chainIds(strip).length) { say(tx('mixer.condividi_serve_vuota'), 'info'); return; }
                        http.request('POST', '/api/audio_graph', { op: 'connect', from: 'src:' + (strip.csrc || strip.src), to: 'fx:' + inst.id }).then(function (r) {
                            if (!r.ok) { say(errText(r), 'error'); return; }
                            doc.dispatchEvent(new root.CustomEvent('matsynth:fxchange'));
                            load();
                            openSheet({ kind: 'fx', id: inst.id, strip: strip });
                        });
                    } });
            });
            return out;
        }
        function chainIds(s) { return s.chain.filter(function (c) { return !c.shared; }).map(function (c) { return c.id; }); }
        function moveBtn(s, id, dir) {
            var ids = chainIds(s), i = ids.indexOf(id), j = i + dir;
            var b = h('button', { type: 'button', class: 'mx-btn mx-btn-quiet', disabled: i < 0 || j < 0 || j >= ids.length, 'aria-label': tx(dir < 0 ? 'mixer.sposta_prima' : 'mixer.sposta_dopo') },
                [h('i', { class: 'fas fa-chevron-' + (dir < 0 ? 'up' : 'down'), 'aria-hidden': 'true' })]);
            b.addEventListener('click', function () {
                var next = ids.slice();
                next.splice(i, 1);
                next.splice(j, 0, id);
                chainEdit(s, next);
            });
            return b;
        }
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
                if (!r.ok) { say(errText(r), 'error'); if (then) then(null); return; }
                doc.dispatchEvent(new root.CustomEvent('matsynth:fxchange'));
                load();
                if (then) then(r.body ? r.body.added : null);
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
