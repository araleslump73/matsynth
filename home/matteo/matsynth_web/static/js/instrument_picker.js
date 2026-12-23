/* MatSynth - instrument_picker.js
 * Selettore dello strumento di una traccia MIDI: un tocco apre la griglia (Pi, Tastiera, Mug-73, Organo, Piano
 * elettrico, Solina, Mellotron, DX7, Chitarra), un secondo tocco sceglie. Lo usano Suona (pillola della strip), Studio (pillola
 * nell'intestazione) e il pannello traccia (pulsante "Strumento").
 *  - Le regole del cambio sono quelle di live.js (sourcePatch, freeManual, deviceReady): qui non si duplicano.
 *  - Le caselle non disponibili restano visibili, spente, con il motivo scritto sotto.
 *  - Schermo largo: riquadro vicino al pulsante che lo apre; schermo stretto: foglio dal basso (CSS).
 *  - La Chitarra e' una casella sola per tutti i modelli (guitar_models.js): Classica di MatSynth o chitarre del
 *    SoundFont. Al tocco riprende l'ultimo modello della traccia, se no la Classica (se libera), se no la Nylon.
 * Parte pura in testa (provata con node --test tests/js). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.instrumentPicker = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var NODE = typeof module === 'object' && module.exports;
    var tx = (NODE ? require('./i18n.js') : window.MatSynth.i18n).t;
    // live.js e' caricato dopo (defer): si legge al momento dell'uso.
    function L() { return NODE ? require('./live.js') : root.MatSynth.live; }
    function GM() { return NODE ? require('./guitar_models.js') : root.MatSynth.guitarModels; }

    /* ══════════════════ Parte pura ══════════════════ */

    var ORDER = ['pi', 'keyboard', 'mug73', 'organ', 'epiano', 'solina', 'mellotron', 'dx7', 'matdrum', 'amsynth', 'guitar'];
    var ALIAS = { mug73: 'mug73', organ: 'organ', epiano: 'epiano', solina: 'solina', mellotron: 'mellotron', dx7: 'dx7', matdrum: 'matdrum', amsynth: 'amsynth' };
    var ICON = { pi: 'fa-microchip', keyboard: 'fa-keyboard', mug73: 'fa-sliders-h', organ: 'fa-grip-lines-vertical',
        epiano: 'fa-music', solina: 'fa-water', mellotron: 'fa-tape', dx7: 'fa-wave-square', matdrum: 'fa-drum', amsynth: 'fa-chart-line', guitar: 'fa-guitar' };

    function label(id) {
        return id === 'pi' ? 'Pi' : id === 'keyboard' ? tx('live.tastiera_2') : id === 'mug73' ? 'Mug-73'
            : id === 'organ' ? tx('live.organo') : id === 'epiano' ? tx('live.piano_elettrico') : id === 'solina' ? 'Solina' : id === 'mellotron' ? 'Mellotron'
            : id === 'guitar' ? tx('guitar.chitarra') : id === 'amsynth' ? 'Amsynth' : id === 'matdrum' ? 'Matdrum' : 'DX7';
    }

    // Casella in uso per la parte: 'guitar' per ogni modello di chitarra, se no la sorgente di live.js.
    function tileOf(part) {
        return GM().modelOf(part) ? 'guitar' : L().sourceOf(part).kind;
    }

    // Modello che la casella Chitarra applica: l'ultimo della traccia (memoria), se no la Classica se accesa e
    // libera, se no la Nylon del SoundFont (sempre disponibile).
    function guitarTarget(memory, classicalOk) {
        var m = memory && memory.model && GM().model(memory.model) ? memory.model : null;
        if (m && (m !== 'classical' || classicalOk)) return m;
        return classicalOk ? 'classical' : 'nylon';
    }

    // Caselle per la parte: [{id, label, sub, icon, current, ok, reason}].
    // ctx: { device(alias) -> voce del registro o null, loaded (registro letto), others (parti delle altre tracce attive),
    //        memory ({sound} ultimo suono del Pi ricordato per la traccia) }.
    function choices(part, ctx) {
        ctx = ctx || {};
        var live = L();
        var dev = ctx.device || function () { return null; };
        var cur = tileOf(part);
        var inAlias = part && part.input ? part.input.device_alias : null;
        return ORDER.map(function (id) {
            var c = { id: id, label: label(id), sub: '', icon: ICON[id], current: id === cur, ok: true, reason: '' };
            if (id === 'pi') {
                var snd = cur === 'pi' && part && part.sound ? part.sound : ctx.memory && ctx.memory.sound;
                c.sub = snd && snd.name ? snd.name : 'FluidSynth';
            } else if (id === 'keyboard') {
                var kb = inAlias ? dev(inAlias) : null;
                c.sub = kb ? (kb.label || inAlias) : (inAlias || '');
                if (!inAlias) { c.ok = false; c.reason = tx('ipk.nessuna_tastiera'); }
                else if (!ctx.loaded) { c.ok = false; c.reason = tx('ipk.lettura'); }
                else if (kb && !kb.output) { c.ok = false; c.reason = tx('ipk.tastiera_senza_uscita'); }
                else if (!live.deviceReady(kb)) { c.ok = false; c.reason = tx('ipk.non_collegato'); }
            } else if (id === 'guitar') {
                var gm = GM().modelOf(part);
                c.sub = gm ? GM().label(gm) : tx('ipk.sub_guitar');   // le chitarre del SoundFont ci sono sempre
            } else {
                c.sub = id === 'mug73' ? tx('ipk.sub_mug73') : id === 'organ' ? tx('ipk.sub_organ') : id === 'epiano' ? tx('ipk.sub_epiano')
                    : id === 'solina' ? tx('ipk.sub_solina') : id === 'mellotron' ? tx('ipk.sub_mellotron') : id === 'amsynth' ? tx('ipk.sub_amsynth') : id === 'matdrum' ? tx('ipk.sub_matdrum') : tx('ipk.sub_dx7');
                if (!ctx.loaded) { c.ok = false; c.reason = tx('ipk.lettura'); }
                else if (!live.deviceReady(dev(ALIAS[id]))) { c.ok = false; c.reason = tx('ipk.non_disponibile'); }
                else if (id === 'organ' && cur !== 'organ' && live.freeManual(ctx.others) === null) { c.ok = false; c.reason = tx('ipk.organo_pieno'); }
            }
            if (c.current) { c.ok = true; c.reason = ''; }      // lo strumento in uso resta sempre toccabile (chiude e basta)
            return c;
        });
    }

    // Prossima casella attiva nella direzione `step` (con salto `step` di una riga), senza uscire dalla griglia.
    function moveFocus(n, from, step) {
        var to = from + step;
        return to < 0 || to >= n ? from : to;
    }

    // Messaggio dopo il cambio (stessi testi di Suona).
    function doneText(t, target, ch, model) {
        var p = tx('live.parte') + (t + 1);
        return target === 'keyboard' ? p + tx('live.suona_con_la_tastiera_canale') + ch + tx('live.il_pi_registra_e_in')
            : target === 'organ' ? p + tx('live.suona_con_l_organo') + ch + ').'
            : target === 'epiano' ? p + tx('live.suona_con_il_piano_elettrico') + ch + ').'
            : target === 'solina' ? p + tx('live.suona_con_la_solina') + ch + ').'
            : target === 'mellotron' ? p + tx('live.suona_con_il_mellotron') + ch + ').'
            : target === 'dx7' ? p + tx('live.suona_con_il_dx7') + ch + ').'
            : target === 'matdrum' ? p + tx('live.suona_con_la_matdrum') + ch + ').'
            : target === 'amsynth' ? p + tx('live.suona_con_l_amsynth') + ch + ').'
            : target === 'guitar' ? p + tx('live.suona_con_la_chitarra', { m: GM().label(model || 'classical') }) + ch + ').'
            : target === 'mug73' ? p + tx('live.suona_con_mug_73_canale') + ch + ').'
            : p + tx('live.suona_con_il_pi');
    }

    /* ══════════════════ Applicazione (rete) ══════════════════ */

    function othersOf(state, t) {
        var live = L(), daw = state.get('daw'), out = [];
        for (var k = 0; k < 16; k++) if (k !== t && live.trackActive(daw, k)) out.push(state.getPart(k));
        return out;
    }

    // Porta la traccia `t` sullo strumento `target`. ctx: {api, state, pp, say(msg, kind), onBusy(t, on)}.
    // Ricorda l'ultimo suono del Pi (preferenza livePiSound), cosi' tornando al Pi la traccia lo riprende.
    var busy = {};
    function apply(t, target, ctx) {
        var live = L(), state = ctx.state, pp = ctx.pp, say = ctx.say || function () {};
        var part = state.getPart(t);
        if (!part || busy[t]) return Promise.resolve(null);
        var gm = GM(), gCur = gm.modelOf(part);
        var cur = tileOf(part);
        if (target === cur) return Promise.resolve(null);
        var others = othersOf(state, t);
        if (target === 'guitar') return applyGuitar(t, ctx, others);
        if (gCur) {                     // lasciando la chitarra: se ne ricorda il modello (casella Chitarra)
            var gms = Object.assign({}, state.getPref('liveGuitarModel', {}) || {});
            gms[t] = gm.memoryOf(part);
            state.setPref('liveGuitarModel', gms);
        }
        var mem = state.getPref('livePiSound', {}) || {};
        var inAlias = part.input ? part.input.device_alias : null;
        var kbDev = inAlias ? pp.devices.get(inAlias) : null;
        // da una chitarra del SoundFont al Pi: stesso canale, ma torna il suono del Pi ricordato (o il pianoforte)
        var piMem = mem[t] || (gCur && gCur !== 'classical' ? { sound: { bank: 0, program: 0, name: null }, cc: {} } : undefined);
        var plan = live.sourcePatch(part, target, inAlias && pp.devices.loaded ? kbDev : undefined, piMem, others);
        if (plan.error) { say(plan.error, 'warn'); return Promise.resolve(null); }
        if (cur === 'pi' && part.sound) {
            var next = Object.assign({}, mem);
            next[t] = { sound: part.sound, cc: part.cc || {} };
            state.setPref('livePiSound', next);
        }
        busy[t] = true;
        if (ctx.onBusy) ctx.onBusy(t, true);
        return ctx.api.request('PATCH', '/api/parts/' + t, plan.patch).then(function (r) {
            busy[t] = false;
            if (ctx.onBusy) ctx.onBusy(t, false);
            if (!r.ok) { say(tx('live.parte') + (t + 1) + ': ' + pp.errorText(r), 'error'); return r; }
            if (r.body && r.body.part) state.mergePartsUpdate({ parts: [r.body.part], runtime: r.body.runtime ? [r.body.runtime] : undefined, conflicts: r.body.conflicts });
            say(doneText(t, target, plan.patch.destination.channel + 1), 'ok');
            // prima traccia dell'organo: una, due tastiere o l'organo completo (organ_panel.js)
            var OP = root.MatSynth && root.MatSynth.organPanel;
            if (target === 'organ' && OP && OP.offerPlan) OP.offerPlan({ api: ctx.api, state: state, say: say, errorText: pp.errorText });
            return r;
        });
    }
    function applyGuitar(t, ctx, others) {
        var live = L(), gm = GM(), state = ctx.state, pp = ctx.pp, say = ctx.say || function () {};
        var part = state.getPart(t);
        var classicalOk = pp.devices.loaded && live.deviceReady(pp.devices.get(gm.CLASSICAL_ALIAS)) && gm.classicalTakenBy(others) === null;
        var mems = state.getPref('liveGuitarModel', {}) || {};
        var model = guitarTarget(mems[t], classicalOk);
        if (live.sourceOf(part).kind === 'pi' && part.sound) {     // il suono del Pi si ritrova tornando al Pi
            var pm = Object.assign({}, state.getPref('livePiSound', {}) || {});
            pm[t] = { sound: part.sound, cc: part.cc || {} };
            state.setPref('livePiSound', pm);
        }
        busy[t] = true;
        if (ctx.onBusy) ctx.onBusy(t, true);
        function done() { busy[t] = false; if (ctx.onBusy) ctx.onBusy(t, false); }
        return gm.apply(t, model, { api: ctx.api, state: state, others: others, say: say,
            errorText: function (r) { return tx('live.parte') + (t + 1) + ': ' + pp.errorText(r); } }).then(function (r) {
            done();
            if (r && r.ok) {
                var np = state.getPart(t);
                say(doneText(t, 'guitar', ((np && np.destination ? np.destination.channel : 0) | 0) + 1, model), 'ok');
            }
            return r;
        }, function (e) { done(); throw e; });
    }
    function isBusy(t) { return !!busy[t]; }

    /* ══════════════════ Griglia (DOM) ══════════════════ */

    var cur = null;     // {box, back, anchor, cleanup}

    function close(refocus) {
        if (!cur) return;
        var c = cur;
        cur = null;
        c.cleanup();
        if (c.box.parentNode) c.box.parentNode.removeChild(c.box);
        if (c.back.parentNode) c.back.parentNode.removeChild(c.back);
        if (refocus && c.anchor && c.anchor.focus) c.anchor.focus();
    }
    function isOpen() { return !!cur; }

    function mk(d, tag, cls, text) { var n = d.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text; return n; }

    // opts: {t, anchor, api, state, pp, say, onBusy, onDone(target)}
    function open(opts) {
        var d = root.document, t = opts.t, state = opts.state, pp = opts.pp;
        var same = cur && cur.t === t && cur.anchor === opts.anchor;
        close(false);
        if (same) return;               // secondo tocco sullo stesso pulsante: chiude
        var back = mk(d, 'div', 'ipk-back');
        var box = mk(d, 'div', 'ipk');
        box.setAttribute('role', 'dialog');
        box.setAttribute('aria-label', tx('ipk.titolo_n', { n: t + 1 }));
        var head = mk(d, 'div', 'ipk-head');
        head.appendChild(mk(d, 'span', 'ipk-title', tx('ipk.titolo_n', { n: t + 1 })));
        var x = mk(d, 'button', 'ipk-close');
        x.type = 'button';
        x.setAttribute('aria-label', tx('ipk.chiudi'));
        x.innerHTML = '<i class="fas fa-times" aria-hidden="true"></i>';
        head.appendChild(x);
        var grid = mk(d, 'div', 'ipk-grid');
        box.appendChild(head);
        box.appendChild(grid);
        d.body.appendChild(back);
        d.body.appendChild(box);

        var drawn = null;
        function draw() {
            var mem = state.getPref('livePiSound', {}) || {};
            var list = choices(state.getPart(t), { device: pp.devices.get.bind(pp.devices), loaded: pp.devices.loaded,
                others: othersOf(state, t), memory: mem[t] });
            var key = JSON.stringify(list);
            if (key === drawn) return;          // aggiornamenti delle parti (fader, CC) che non cambiano la griglia
            drawn = key;
            var focusId = d.activeElement && grid.contains(d.activeElement) ? d.activeElement.getAttribute('data-ipk') : null;
            grid.textContent = '';
            list.forEach(function (c) {
                var b = mk(d, 'button', 'ipk-tile');
                b.type = 'button';
                b.setAttribute('data-ipk', c.id);
                b.setAttribute('aria-pressed', c.current ? 'true' : 'false');
                if (!c.ok) b.setAttribute('aria-disabled', 'true');
                var ic = mk(d, 'i', 'fas ' + c.icon + ' ipk-icon');
                ic.setAttribute('aria-hidden', 'true');
                b.appendChild(ic);
                b.appendChild(mk(d, 'span', 'ipk-plate', c.label));
                if (c.sub) b.appendChild(mk(d, 'span', 'ipk-sub', c.sub));
                if (c.reason) b.appendChild(mk(d, 'span', 'ipk-why', c.reason));
                if (c.current) { var ck = mk(d, 'i', 'fas fa-check ipk-on'); ck.setAttribute('aria-hidden', 'true'); b.appendChild(ck); }
                b.setAttribute('aria-label', c.label + (c.sub ? ', ' + c.sub : '') + (c.reason ? '. ' + c.reason : '') + (c.current ? '. ' + tx('ipk.in_uso') : ''));
                grid.appendChild(b);
            });
            var f = grid.querySelector('[data-ipk="' + (focusId || '') + '"]') || grid.querySelector('[aria-pressed="true"]') || grid.firstChild;
            if (f) f.focus();
        }

        function place() {
            var a = opts.anchor;
            if (root.matchMedia && root.matchMedia('(max-width: 600px)').matches) { box.classList.add('is-sheet'); box.style.left = box.style.top = ''; return; }
            box.classList.remove('is-sheet');
            if (!a || !a.getBoundingClientRect) return;
            var r = a.getBoundingClientRect(), bw = box.offsetWidth, bh = box.offsetHeight;
            var vw = root.innerWidth, vh = root.innerHeight, m = 8;
            var left = Math.max(m, Math.min(r.left, vw - bw - m));
            var top = r.bottom + 6;
            if (top + bh > vh - m) top = r.top - bh - 6 >= m ? r.top - bh - 6 : Math.max(m, vh - bh - m);
            box.style.left = left + 'px';
            box.style.top = top + 'px';
        }

        function pick(id) {
            var c = grid.querySelector('[data-ipk="' + id + '"]');
            if (!c || c.getAttribute('aria-disabled') === 'true') return;
            close(true);
            if (c.getAttribute('aria-pressed') === 'true') return;
            apply(t, id, opts).then(function (r) { if (r && r.ok && opts.onDone) opts.onDone(id); });
        }

        grid.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('[data-ipk]') : null;
            if (b) pick(b.getAttribute('data-ipk'));
        });
        x.addEventListener('click', function () { close(true); });
        back.addEventListener('click', function () { close(true); });
        box.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true); return; }
            var tiles = Array.prototype.slice.call(grid.children);
            var i = tiles.indexOf(d.activeElement);
            if (i < 0) return;
            var cols = tiles.filter(function (n) { return n.offsetTop === tiles[0].offsetTop; }).length || 1;
            var step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -cols, ArrowDown: cols }[e.key];
            if (!step) return;
            e.preventDefault();
            tiles[moveFocus(tiles.length, i, step)].focus();
        });
        function onDocDown(e) {
            if (!cur || box.contains(e.target) || (opts.anchor && opts.anchor.contains(e.target))) return;
            if (!back.contains(e.target)) close(false);
        }
        function onResize() { place(); }
        d.addEventListener('pointerdown', onDocDown, true);
        root.addEventListener('resize', onResize);
        var offParts = state.subscribe ? state.subscribe('parts', function () { if (cur) draw(); }) : null;

        cur = { t: t, box: box, back: back, anchor: opts.anchor, cleanup: function () {
            d.removeEventListener('pointerdown', onDocDown, true);
            root.removeEventListener('resize', onResize);
            if (typeof offParts === 'function') offParts();
        } };
        draw();
        place();
        root.requestAnimationFrame(function () { box.classList.add('is-in'); back.classList.add('is-in'); });
        if (!pp.devices.loaded) pp.devices.load(false).then(function () { if (cur && cur.box === box) { draw(); place(); } });
    }

    return { ORDER: ORDER, tileOf: tileOf, guitarTarget: guitarTarget, choices: choices, moveFocus: moveFocus, doneText: doneText, apply: apply, isBusy: isBusy, open: open, close: close, isOpen: isOpen };
});
