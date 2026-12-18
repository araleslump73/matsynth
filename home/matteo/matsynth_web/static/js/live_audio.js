/* MatSynth - live_audio.js
 * Le tracce audio in Suona: strisce nella stessa fila delle parti MIDI, dopo un separatore "Audio", in viola
 * (il colore dell'audio nella mappa Collegamenti), e il pannello della traccia selezionata.
 *  - Stesse rotte di Studio (/api/audio_tracks): nessuno stato proprio, tutto arriva con `daw.audio`.
 *  - Nessun timer periodico: il livello dell'ingresso arriva con l'evento `audio_level`.
 *  - Il volume parte una richiesta alla volta: l'ultimo valore vince. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.liveAudio = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;
    var api = {};
    var MAX = 8;

    /* ══════════════════ Parte pura ══════════════════ */

    function tracksOf(daw) { return daw && daw.audio && Array.isArray(daw.audio.tracks) ? daw.audio.tracks : []; }
    function trackOf(daw, slot) { return tracksOf(daw).filter(function (t) { return t.id === slot; })[0] || null; }
    // Cosa registra la traccia: l'ingresso scelto per l'impianto (1 = mono, 2 = stereo).
    function inputLabel(daw, t) {
        var n = t && t.input ? t.input.length : daw && daw.audio ? daw.audio.input : 0;
        return n === 2 ? tx('audio.stereo') : n === 1 ? tx('audio.mono') : tx('audio.senza_ingresso');
    }
    // Scelte d'uscita di una traccia: nel mix, oppure una coppia della scheda (n = uscite fisiche).
    function outputOptions(n) {
        var out = [{ value: '', label: tx('audio.uscita_mix') }];
        for (var a = 1; a < Math.max(2, n || 0); a += 2) out.push({ value: a + ',' + (a + 1), label: tx('audio.uscita_coppia', { a: a, b: a + 1 }) });
        return out;
    }
    // Volume dalla posizione del dito sul cursore verticale (8 px di margine sopra e sotto, come le parti).
    function faderValue(clientY, rect) {
        var span = Math.max(1, rect.height - 16);
        return Math.round(Math.max(0, Math.min(1, (rect.bottom - 8 - clientY) / span)) * 127);
    }

    api.tracksOf = tracksOf;
    api.trackOf = trackOf;
    api.inputLabel = inputLabel;
    api.outputOptions = outputOptions;
    api.faderValue = faderValue;

    /* ══════════════════ Parte DOM ══════════════════ */

    // opts: {list (ul delle strisce), host (contenitore del pannello), say(testo, tipo), onSelect(slot), beat() }
    api.mount = function (opts) {
        var MS = root.MatSynth, doc = root.document;
        var http = MS.api, state = MS.state;
        var selected = null, strips = [], drag = null, inputInfo = null;

        function h(tag, attrs, children) {
            var el = doc.createElement(tag);
            Object.keys(attrs || {}).forEach(function (k) {
                if (k === 'text') el.textContent = attrs[k];
                else if (attrs[k] !== null && attrs[k] !== undefined) el.setAttribute(k, attrs[k]);
            });
            (children || []).forEach(function (c) { if (c) el.appendChild(typeof c === 'string' ? doc.createTextNode(c) : c); });
            return el;
        }
        function icon(name) { return h('i', { class: 'fas fa-' + name, 'aria-hidden': 'true' }); }
        function daw() { return state.get('daw') || {}; }
        function transport() { return state.get('transport') || {}; }
        function url(slot) { return '/api/audio_tracks/' + slot; }
        function send(method, path, body) {
            return http.request(method, path, body).then(function (r) { if (!r.ok) opts.say(r.message, 'error'); return r; });
        }

        var busy = {};
        function sendVolume(slot, v) {
            if (busy[slot]) { busy[slot].next = v; return; }
            var q = busy[slot] = { next: null };
            send('PATCH', url(slot), { volume: v }).then(function () {
                delete busy[slot];
                if (q.next !== null) sendVolume(slot, q.next);
            });
        }
        function toggle(slot, flag) {
            var t = trackOf(daw(), slot);
            if (!t) return;
            if (flag === 'arm') {
                if (transport().is_recording) { opts.say(tx('live.ferma_la_registrazione_prima_di'), 'warn'); return; }
                send('POST', url(slot) + '/arm', { armed: daw().audio.armed !== slot });
                return;
            }
            var body = {};
            body[flag] = !t[flag];
            send('PATCH', url(slot), body);
        }
        function loadFile(slot) {
            if (transport().is_playing || transport().is_recording) { opts.say(tx('audio.ferma_per_caricare'), 'warn'); return; }
            MS.studioAudio.pickFile(slot, opts.beat(), opts.say);
        }

        /* ── Strisce ── */
        var separator = h('li', { class: 'lv-ausep', 'aria-hidden': 'true', hidden: '' }, [h('span', { text: tx('audio.sezione') })]);
        opts.list.appendChild(separator);
        for (var i = 0; i < MAX; i++) {
            var name = h('span', { class: 'lv-strip-name' });
            var count = h('span', { class: 'lv-strip-n' }, [icon('wave-square')]);
            var sel = h('button', { type: 'button', class: 'lv-strip-sel', 'data-au-act': 'select', 'aria-pressed': 'false' }, [
                h('span', { class: 'lv-strip-top' }, [count]), name]);
            var src = h('button', { type: 'button', class: 'lv-strip-src', 'data-au-act': 'input', title: tx('audio.ingresso_di_registrazione') });
            var level = h('span', { class: 'lv-au-level', 'aria-hidden': 'true' }, [h('span')]);
            var fill = h('span', { class: 'lv-fader-fill' });
            var fader = h('div', { class: 'lv-fader', role: 'slider', tabindex: '0', 'aria-valuemin': '0', 'aria-valuemax': '127',
                'aria-orientation': 'vertical', 'aria-label': tx('audio.volume_traccia_n', { n: i + 1 }) }, [
                h('span', { class: 'lv-fader-track' }, [fill]), h('span', { class: 'lv-fader-thumb' })]);
            var val = h('span', { class: 'lv-fader-val', 'aria-hidden': 'true' });
            var mute = h('button', { type: 'button', class: 'lv-flag lv-flag-m', 'data-au-act': 'mute', 'aria-pressed': 'false', 'aria-label': tx('audio.muto_traccia_n', { n: i + 1 }), text: 'M' });
            var solo = h('button', { type: 'button', class: 'lv-flag lv-flag-s', 'data-au-act': 'solo', 'aria-pressed': 'false', 'aria-label': tx('audio.solo_traccia_n', { n: i + 1 }), text: 'S' });
            var arm = h('button', { type: 'button', class: 'lv-flag lv-flag-arm', 'data-au-act': 'arm', 'aria-pressed': 'false', 'aria-label': tx('audio.arma_traccia_n', { n: i + 1 }) },
                [h('span', { class: 'lv-arm-dot', 'aria-hidden': 'true' }), ' REC']);
            var li = h('li', { class: 'lv-strip lv-strip-au', 'data-au': String(i), hidden: '' }, [sel, src,
                h('div', { class: 'lv-au-meter' }, [level]), h('div', { class: 'lv-fader-wrap' }, [fader, val]),
                h('div', { class: 'lv-strip-ms' }, [mute, solo]), arm]);
            opts.list.appendChild(li);
            strips.push({ li: li, sel: sel, name: name, src: src, level: level, fader: fader, val: val, mute: mute, solo: solo, arm: arm, v: -1 });
        }

        function showFader(r, v) {
            if (r.v === v) return;
            r.v = v;
            r.fader.style.setProperty('--v', (v / 127).toFixed(3));
            r.fader.setAttribute('aria-valuenow', String(v));
            r.val.textContent = String(v);
        }
        function slotOf(node) { var li = node.closest ? node.closest('.lv-strip-au') : null; return li ? +li.getAttribute('data-au') : -1; }
        function setPressed(b, on) { var s = on ? 'true' : 'false'; if (b.getAttribute('aria-pressed') !== s) b.setAttribute('aria-pressed', s); }
        function setText(el, text) { if (el.textContent !== text) el.textContent = text; }
        function setLevel(el, value) {
            el.firstChild.style.width = Math.round(Math.min(1, value) * 100) + '%';
            el.classList.toggle('is-clipping', value >= 0.98);
        }

        opts.list.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('button[data-au-act]') : null;
            if (!b) return;
            var slot = slotOf(b), act = b.getAttribute('data-au-act');
            if (act === 'select') select(slot);
            else if (act === 'input') MS.shell.openPanel('settings', 'audio');
            else toggle(slot, act);
        });
        function move(e) {
            var r = strips[drag];
            var v = faderValue(e.clientY, r.fader.getBoundingClientRect());
            if (v !== r.v) { showFader(r, v); sendVolume(drag, v); }
        }
        function grab(pt) {
            var f = pt.target.closest('.lv-strip-au .lv-fader');
            drag = slotOf(f);
            if (f.setPointerCapture) { try { f.setPointerCapture(pt.pointerId); } catch (err) { /* gia' rilasciato */ } }
            move(pt);
        }
        // Al dito: in verticale il fader parte subito, in orizzontale scorrono le strisce (touch_gesture.js).
        var touch = root.MatSynth && root.MatSynth.touchGesture ? root.MatSynth.touchGesture.gate(opts.list, { axis: 'y', onGrab: grab }) : null;
        opts.list.addEventListener('pointerdown', function (e) {
            var f = e.target.closest ? e.target.closest('.lv-strip-au .lv-fader') : null;
            if (!f) return;
            e.preventDefault();
            if (touch && e.pointerType === 'touch') { touch.down(e); return; }
            grab(e);
        });
        opts.list.addEventListener('pointermove', function (e) { if (drag !== null) move(e); });
        ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(function (n) { opts.list.addEventListener(n, function () { drag = null; }); });
        opts.list.addEventListener('keydown', function (e) {
            var f = e.target.closest ? e.target.closest('.lv-strip-au .lv-fader') : null;
            if (!f) return;
            var step = { ArrowUp: 1, ArrowDown: -1, ArrowRight: 1, ArrowLeft: -1, PageUp: 10, PageDown: -10 }[e.key];
            if (!step) return;
            e.preventDefault();
            e.stopPropagation();
            var slot = slotOf(f), r = strips[slot], v = Math.max(0, Math.min(127, r.v + step));
            showFader(r, v);
            sendVolume(slot, v);
        });

        /* ── Pannello della traccia selezionata ── */
        var pName = h('input', { type: 'text', class: 'ms-select lv-au-name', maxlength: '32', 'aria-label': tx('audio.nome_traccia_audio') });
        var pVol = h('input', { type: 'range', class: 'au-range lv-au-vol', min: '0', max: '127', step: '1', 'aria-label': tx('audio.volume') });
        var pVolText = h('output', { class: 'au-vol-val' });
        var pEqCard = MS.studioAudio.eqCard({ send: function (slot, body) { return send('PATCH', url(slot), body); } });
        var pInfo = h('p', { class: 'ms-note' });
        var pLoad = h('button', { type: 'button', class: 'lv-btn' }, [icon('file-import'), ' ' + tx('audio.carica_file')]);
        var pStudio = h('button', { type: 'button', class: 'lv-btn' }, [icon('sliders-h'), ' ' + tx('audio.apri_in_studio')]);
        var pInput = h('select', { class: 'ms-select', 'aria-label': tx('audio.ingresso') });
        var pInputNote = h('p', { class: 'ms-note' });
        var pOutput = h('select', { class: 'ms-select', 'aria-label': tx('audio.uscita') });
        var pLevel = h('span', { class: 'lv-au-level lv-au-level-wide', 'aria-hidden': 'true' }, [h('span')]);
        [
            h('label', { class: 'ms-field' }, [h('span', { text: tx('audio.nome_traccia_audio') }), pName]),
            h('label', { class: 'au-volrow' }, [h('span', { class: 'au-vol-label', text: tx('audio.volume') }), pVol, pVolText]),
            pEqCard.el,
            pInfo,
            h('div', { class: 'lv-au-actions' }, [pLoad, pStudio]),
            h('label', { class: 'ms-field' }, [h('span', { text: tx('audio.ingresso') }), pInput]),
            h('label', { class: 'ms-field' }, [h('span', { text: tx('audio.uscita') }), pOutput]),
            h('p', { class: 'ms-note', text: tx('audio.uscita_nota') }),
            h('div', { class: 'ms-field' }, [h('span', { text: tx('audio.livello_ingresso') }), pLevel]),
            pInputNote
        ].forEach(function (n) { opts.host.appendChild(n); });

        pName.addEventListener('change', function () { if (pName.value.trim()) send('PATCH', url(selected), { name: pName.value.trim() }); });
        pVol.addEventListener('input', function () { pVolText.textContent = pVol.value; MS.studioAudio.paintRange(pVol); sendVolume(selected, +pVol.value); });
        pLoad.addEventListener('click', function () { loadFile(selected); });
        pStudio.addEventListener('click', function () {
            MS.shell.showView('studio');
            state.setSelection({ kind: 'track', track: 16 + selected });
        });
        // Ingresso e uscita sono della traccia selezionata; "" = quello generale / il mix.
        function patchTrack(body) {
            return send('PATCH', url(selected), body).then(function () { loadInput(); });
        }
        pInput.addEventListener('change', function () { patchTrack({ input: pInput.value ? pInput.value.split(',').map(Number) : null }); });
        pOutput.addEventListener('change', function () { patchTrack({ output: pOutput.value || null }); });
        function fillTrackIo(b) {
            var t = selected === null ? null : trackOf(daw(), selected);
            var general = MS.studioAudio.inputOptions(b.captures, b.channels).filter(function (o) { return o.value; });
            var mine = t && t.input ? t.input.join(',') : '';
            var what = (b.channels || []).length === 2 ? tx('audio.stereo') : (b.channels || []).length === 1 ? tx('audio.mono') : tx('audio.senza_ingresso');
            fill(pInput, [{ value: '', label: tx('audio.ingresso_generale', { what: what }) }].concat(general), mine);
            fill(pOutput, outputOptions(b.outputs), t && t.output ? t.output : '');
        }
        function fill(sel, options, value) {
            sel.textContent = '';
            options.forEach(function (o) { sel.appendChild(h('option', { value: o.value, text: o.label })); });
            sel.value = value;
        }
        function loadInput() {
            return http.request('GET', '/api/audio_input').then(function (r) {
                if (!r.ok || !r.body) return;
                inputInfo = r.body;
                fillTrackIo(r.body);
                pInputNote.textContent = r.body.restart_needed ? tx('audio.ingresso_dopo_il_riavvio') : '';
            });
        }

        function drawPanel() {
            var t = selected === null ? null : trackOf(daw(), selected);
            opts.host.hidden = !t;
            if (!t) return;
            if (doc.activeElement !== pName && pName.value !== t.name) pName.value = t.name;
            if (doc.activeElement !== pVol) { pVol.value = String(t.volume); pVolText.textContent = String(t.volume); MS.studioAudio.paintRange(pVol); }
            pEqCard.update(t, false);
            var n = t.clips.length;
            setText(pInfo, n ? tx('audio.clip_sulla_traccia', { count: n }) : tx('audio.nessuna_clip'));
            pLoad.disabled = !!(transport().is_playing || transport().is_recording);
            pInput.disabled = !!transport().is_recording;
            if (inputInfo && doc.activeElement !== pInput && doc.activeElement !== pOutput) fillTrackIo(inputInfo);
        }

        function draw() {
            var d = daw(), any = tracksOf(d).length > 0;
            separator.hidden = !any;
            opts.list.classList.toggle('has-audio', any);
            for (var k = 0; k < MAX; k++) {
                var t = trackOf(d, k), r = strips[k];
                r.li.hidden = !t;
                if (!t) continue;
                setText(r.name, t.name);
                var on = k === selected;
                setPressed(r.sel, on);
                r.li.classList.toggle('is-selected', on);
                setText(r.src, inputLabel(d, t));
                if (drag !== k && !busy[k]) showFader(r, t.volume);
                setPressed(r.mute, t.mute);
                setPressed(r.solo, t.solo);
                setPressed(r.arm, d.audio.armed === k);
                r.li.classList.toggle('is-muted', t.mute);
                if (d.audio.armed !== k) setLevel(r.level, 0);
            }
            if (selected !== null && !trackOf(d, selected)) select(null);
            else drawPanel();
        }

        function select(slot) {
            if (slot === selected) { drawPanel(); return; }
            selected = slot;
            if (slot !== null) loadInput();
            opts.onSelect(slot);
            draw();
        }

        http.on('audio_level', function (m) {
            var d = daw();
            if (!d.audio || d.audio.armed === null || d.audio.armed === undefined) return;
            setLevel(strips[d.audio.armed].level, m.level);
            if (selected === d.audio.armed) setLevel(pLevel, m.level);
        });
        http.on('audio_import', function (s) { var m = MS.studioAudio.importMessage(s); if (m) opts.say(m.text, m.kind === 'error' ? 'error' : 'ok'); });

        return {
            draw: draw,
            select: select,
            selected: function () { return selected; },
            toggle: toggle,
            remove: function () {
                var t = selected === null ? null : trackOf(daw(), selected);
                if (!t || t.clips.length && !root.confirm(tx('audio.eliminare_la_traccia', { name: t.name }))) return;
                send('DELETE', url(selected), {}).then(function (r) { if (r.ok) { opts.say(tx('live.traccia_eliminata_annullabile'), 'ok'); select(null); } });
            }
        };
    };

    return api;
});
