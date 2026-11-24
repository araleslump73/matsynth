/* MatSynth - live.js (fase ui-live)
 * Vista Suona: scena attuale (Salva / Salva come, indicatore "modificata"), preferite, ricerca, precedente/successiva,
 * selettore delle 16 parti, pannello sonoro unico (part_panel.js) e master interno (gain, reverb, chorus).
 * Smartphone in verticale per primo; tablet = stessa implementazione con tre colonne via CSS.
 *
 * Regole (piano sez. 4, 5, 10; contracts.md 9, 11.2):
 *  - Tutte le letture di rete (scene, strumenti, master) partono all'avvio e alla riconnessione, MAI in un
 *    gestore di cambio vista: showView non genera richieste. Un solo listener per evento, registrato una volta.
 *  - Con la vista nascosta (Studio) gli aggiornamenti di stato non toccano il DOM: si segnano "da aggiornare" e si
 *    ridisegna al ritorno (nessun lavoro inutile sul Pi, nessun reflow di elementi invisibili).
 *  - Gli elenchi si ridisegnano solo se la loro "chiave" cambia; il resto aggiorna solo testi che sono cambiati.
 *  - Slider master: valori coalescati (max 1 invio ogni 40 ms + valore finale), come gli slider delle parti.
 *  - Nessuna azione dipende da hover, tasto destro o pressione lunga; i bersagli toccabili sono >= 44 px (CSS).
 * Funzioni pure in testa (provate con node --test tests/js). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.live = mod;
        mod.init(root.MatSynth);
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    /* ══════════════════ Parte pura ══════════════════ */

    var MASTER = [
        { key: 'gain', label: 'Volume master', min: 0, max: 3, step: 0.1, def: 1.0, digits: 1 },
        { key: 'reverb.level', label: 'Reverb', min: 0, max: 1, step: 0.05, def: 0.4, digits: 2 },
        { key: 'chorus.level', label: 'Chorus', min: 0, max: 1, step: 0.05, def: 0.4, digits: 2 }
    ];

    function clampStep(def, v) {
        var n = Number(v);
        if (!isFinite(n)) return def.def;
        n = Math.max(def.min, Math.min(def.max, n));
        // arrotonda al passo per evitare 0.30000000000000004 nei valori inviati
        var steps = Math.round((n - def.min) / def.step);
        return Number((def.min + steps * def.step).toFixed(4));
    }

    function formatMaster(def, v) { return Number(v).toFixed(def.digits); }

    // Valori master da `/get_state` (chiavi di last_state.json). Chiave assente = valore predefinito + `known:false`.
    function masterFromState(st) {
        var out = {};
        MASTER.forEach(function (d) {
            var raw = st && st[d.key] !== undefined ? parseFloat(st[d.key]) : NaN;
            out[d.key] = isFinite(raw) ? { value: clampStep(d, raw), known: true } : { value: d.def, known: false };
        });
        return out;
    }

    // Riga dell'elenco parti: testo breve, mai nomi FluidSynth per una parte esterna (soundTitle lo garantisce).
    function partRowInfo(part, id, pp, instruments, runtime, conflicts) {
        var t = pp.soundTitle(part, instruments);
        var dest;
        if (!part) dest = 'non letta';
        else if (!part.destination) dest = 'Interno';
        else if (part.destination.kind === 'external') dest = (part.destination.device_alias || 'esterno') + ' · ch ' + ((part.destination.channel | 0) + 1);
        else dest = 'Interno · ch ' + ((part.destination.channel | 0) + 1);
        var notes = part ? pp.describeNotes(id, conflicts || [], runtime, part).filter(function (n) { return n.level === 'warn'; }).length : 0;
        return { name: t.name, dest: dest, warn: notes };
    }

    function nextPartId(id, dir) { return (id + (dir > 0 ? 1 : 15)) % 16; }

    /* ── Channel strip (redesign Suona, F2) ── */

    // Flag per traccia dallo stato DAW (`armed`/`muted`/`solo`): chiavi "0".."15" in JSON (contracts 2), int nei test.
    function dawFlag(daw, key, t) {
        var m = daw && daw[key];
        if (!m) return false;
        var v = m[String(t)];
        if (v === undefined) v = m[t];
        return !!v;
    }

    // Sorgente del suono di una parte: 'pi' (FluidSynth), 'keyboard' (la stessa tastiera da cui suona: destinazione =
    // alias d'ingresso), 'mug73' (il synth Mug-73 sul Pi, alias MUG73_ALIAS), 'external' (altro strumento esterno).
    // `label` e' il testo breve della strip.
    var MUG73_ALIAS = 'mug73';
    function sourceOf(part) {
        if (!part || !part.destination) return { kind: 'pi', label: 'Pi' };
        var d = part.destination;
        if (d.kind !== 'external') return { kind: 'pi', label: 'Pi' };
        if (d.device_alias === MUG73_ALIAS) return { kind: 'mug73', label: 'Mug-73' };
        var inAlias = part.input ? part.input.device_alias : null;
        if (inAlias && d.device_alias === inAlias) return { kind: 'keyboard', label: 'Tastiera' };
        return { kind: 'external', label: d.device_alias || 'Esterno' };
    }

    // PATCH per passare la parte a "suona con la tastiera" o "suona con il Pi" (un tocco nella strip).
    //  - tastiera: destinazione = lo strumento d'ingresso della parte, monitor SPENTO. Il router non invia Local Control:
    //    con la tastiera in Local On il suono lo fa la tastiera stessa, il Pi registra e in riproduzione le rimanda le
    //    note. Con il monitor acceso ogni nota suonerebbe due volte.
    //  - Pi: destinazione interna, monitor acceso; `memory` ({sound, cc}) riporta l'ultimo suono interno usato,
    //    altrimenti il backend rimette il suono predefinito del canale (sez. 3.2).
    // `device` = voce del registro dispositivi per l'alias d'ingresso (serve sapere se ha un'uscita).
    //  - mug73: destinazione = il synth Mug-73, monitor acceso (la tastiera non suona da se': il router le passa le note).
    function sourcePatch(part, target, device, memory) {
        if (!part || !part.destination) return { error: 'Parte non ancora letta dal server.' };
        var ch = part.destination.channel | 0;
        if (target === 'mug73') return { patch: { destination: { kind: 'external', device_alias: MUG73_ALIAS, channel: ch }, monitor: true } };
        if (target === 'keyboard') {
            var alias = part.input ? part.input.device_alias : null;
            if (!alias) return { error: 'La parte ' + (part.part_id + 1) + ' non ha uno strumento d\'ingresso: sceglilo in Avanzate › Routing.' };
            if (device === null || device === undefined) return { error: 'Registro dispositivi non ancora letto: riprova tra un attimo.' };
            if (!device.output) return { error: 'La tastiera «' + (device.label || alias) + '» non ha un\'uscita MIDI registrata: aggiungila in Impostazioni › Dispositivi MIDI.' };
            var inCh = part.input.channel;
            return { patch: { destination: { kind: 'external', device_alias: alias, channel: Number.isInteger(inCh) ? inCh : ch }, monitor: false } };
        }
        var patch = { destination: { kind: 'internal', device_alias: null, channel: ch }, monitor: true };
        if (memory && memory.sound && Number.isInteger(memory.sound.bank) && Number.isInteger(memory.sound.program)) {
            patch.sound = { bank: memory.sound.bank, program: memory.sound.program, name: memory.sound.name || null };
            if (memory.cc && typeof memory.cc === 'object') patch.cc = memory.cc;
        }
        return { patch: patch };
    }

    // Prossima sorgente al tocco: Pi -> Tastiera -> Mug-73 -> Pi, saltando quelle non disponibili. Se oltre al Pi non
    // c'e' nulla si propone la tastiera, cosi' sourcePatch spiega cosa manca.
    function nextSource(cur, ok) {
        var order = ['pi', 'keyboard', 'mug73'];
        var i = order.indexOf(cur);
        if (i < 0) i = order.length - 1;       // da un altro strumento esterno si torna al Pi
        for (var k = 1; k <= order.length; k++) {
            var cand = order[(i + k) % order.length];
            if (cand === cur) break;
            if (cand === 'pi' || (ok && ok[cand])) return cand;
        }
        return cur === 'pi' ? 'keyboard' : 'pi';
    }

    // Lo strumento c'e' e la sua uscita MIDI e' presente adesso? (voce di /api/midi/devices)
    function deviceReady(dev) {
        return !!(dev && dev.output && (!dev.status || dev.status.output === 'available'));
    }

    // Frazione 0-1 di un fader verticale da una posizione: in alto = 1. `rect` = {top, height}.
    function faderFraction(clientY, rect) {
        if (!rect || !(rect.height > 0)) return 0;
        return Math.max(0, Math.min(1, 1 - (clientY - rect.top) / rect.height));
    }
    // Valore CC (0-127) del fader delle parti.
    function faderValue(clientY, rect) { return Math.round(faderFraction(clientY, rect) * 127); }

    // Fader master: scala propria di ogni effetto (MASTER[].min/max/step).
    function masterFraction(def, v) { return def.max > def.min ? Math.max(0, Math.min(1, (v - def.min) / (def.max - def.min))) : 0; }
    function masterFromFraction(def, f) { return clampStep(def, def.min + f * (def.max - def.min)); }
    function masterKey(def, value, key, shift) {
        var step = def.step * (shift ? 10 : 1);
        switch (key) {
            case 'ArrowUp': case 'ArrowRight': return clampStep(def, value + step);
            case 'ArrowDown': case 'ArrowLeft': return clampStep(def, value - step);
            case 'PageUp': return clampStep(def, value + def.step * 10);
            case 'PageDown': return clampStep(def, value - def.step * 10);
            case 'Home': return def.min;
            case 'End': return def.max;
            default: return null;
        }
    }

    // Tasti del fader (ruolo slider ARIA). Ritorna il nuovo valore o null se il tasto non e' gestito.
    function faderKey(value, key, shift) {
        var step = shift ? 10 : 1;
        switch (key) {
            case 'ArrowUp': case 'ArrowRight': return Math.min(127, value + step);
            case 'ArrowDown': case 'ArrowLeft': return Math.max(0, value - step);
            case 'PageUp': return Math.min(127, value + 10);
            case 'PageDown': return Math.max(0, value - 10);
            case 'Home': return 0;
            case 'End': return 127;
            default: return null;
        }
    }

    // Scorciatoie della vista Suona (F6). `e` = {key, code, shiftKey, ctrlKey, altKey, metaKey}.
    //  1..9, 0 = parti 1-10; Maiusc+1..6 = parti 11-16; PagSu/PagGiu = scena precedente/successiva;
    //  [ ] = suono precedente/successivo della parte; M = mute della parte; / = cerca suono.
    function shortcutAction(e) {
        if (!e || e.ctrlKey || e.altKey || e.metaKey) return null;
        var m = /^Digit(\d)$/.exec(e.code || '');
        if (m) {
            var d = parseInt(m[1], 10);
            if (e.shiftKey) return d >= 1 && d <= 6 ? { type: 'part', id: 9 + d } : null;
            return { type: 'part', id: d === 0 ? 9 : d - 1 };
        }
        switch (e.key) {
            case 'PageUp': return { type: 'scene', dir: -1 };
            case 'PageDown': return { type: 'scene', dir: 1 };
            case '[': return { type: 'sound', dir: -1 };
            case ']': return { type: 'sound', dir: 1 };
            case 'm': case 'M': return { type: 'mute' };
            case '/': return { type: 'search' };
            default: return null;
        }
    }

    // Rec dalla vista Suona: registra le tracce armate; se nessuna lo e', arma prima la parte selezionata.
    function recordPlan(daw, selected) {
        var armed = [];
        for (var t = 0; t < 16; t++) if (dawFlag(daw, 'armed', t)) armed.push(t);
        return armed.length ? { arm: null, tracks: armed } : { arm: selected, tracks: [selected] };
    }

    function sceneKey(list, curId, favOnly) {
        return list.filter(function (s) { return !favOnly || s.favorite; })
            .map(function (s) { return s.id + '\u0001' + s.name + '\u0001' + (s.favorite ? 1 : 0) + (s.valid === false ? 'x' : '') + (s.id === curId ? 'c' : ''); }).join('\u0002');
    }

    /* ══════════════════ DOM ══════════════════ */
    function init(MS) {
        var doc = root.document;
        var api = MS.api, state = MS.state, pp = MS.partPanel;
        if (!doc || !api || !state || !pp) return;
        var view = doc.getElementById('view-live');
        var rootEl = doc.getElementById('lv-root');
        if (!view || !rootEl) return;
        var scenes = MS.scenes;          // library_scenes.js (stesso partial, caricato prima)
        var tools = MS.sceneTools;
        if (!scenes || !tools) { if (typeof console !== 'undefined') console.error('[live] servizio scene mancante'); return; }

        function $(id) { return doc.getElementById(id); }
        function setText(n, t) { if (n && n.textContent !== t) n.textContent = t; }
        function h(tag, attrs, kids) {
            var n = doc.createElement(tag);
            if (attrs) Object.keys(attrs).forEach(function (k) {
                var v = attrs[k];
                if (v === null || v === undefined || v === false) return;
                if (k === 'class') n.className = v; else if (k === 'text') n.textContent = v; else n.setAttribute(k, v === true ? '' : String(v));
            });
            (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === 'string' ? doc.createTextNode(c) : c); });
            return n;
        }
        function visible() { return !view.hidden; }

        var selected = (function () {
            var p = state.getPref('livePart', 0);
            return Number.isInteger(p) && p >= 0 && p <= 15 ? p : 0;
        })();
        var stale = true;                 // ridisegno necessario al prossimo mostrarsi della vista

        /* ── Scena ── */
        var els = {
            name: $('lv-scene-name'), dirty: $('lv-scene-dirty'), save: $('lv-save'), saveAs: $('lv-saveas'),
            note: $('lv-transport-note'), stop: $('lv-stop'), prev: $('lv-prev'), next: $('lv-next'),
            search: $('lv-scene-search'), info: $('lv-scene-info'), results: $('lv-scene-results'), favs: $('lv-favs')
        };
        var keys = { results: '', favs: '' };
        var POP_MAX = 30;
        var pickBtn = $('lv-scene-pick'), pop = $('lv-scenepop');
        function openPop(open) {
            pop.hidden = !open;
            pickBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
            if (open) {
                drawScenes();
                // Su tablet/telefono la tastiera a schermo coprirebbe l'elenco: la ricerca prende il fuoco solo col mouse.
                if (!(root.matchMedia && root.matchMedia('(pointer: coarse)').matches)) els.search.focus();
            }
        }
        pickBtn.addEventListener('click', function () { openPop(pop.hidden); });
        $('lv-scenepop-close').addEventListener('click', function () { openPop(false); pickBtn.focus(); });
        pop.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.stopPropagation(); openPop(false); pickBtn.focus(); } });
        doc.addEventListener('pointerdown', function (e) {
            if (!pop.hidden && !pop.contains(e.target) && !pickBtn.contains(e.target)) openPop(false);
        });

        function sceneButton(sc, cur) {
            var isCur = cur && cur.scene_id === sc.id;
            return h('li', null, [h('button', { type: 'button', class: 'lv-btn lv-scenebtn' + (isCur ? ' is-current' : ''), 'data-scene': sc.id,
                'aria-current': isCur ? 'true' : null, disabled: sc.valid === false }, [
                isCur ? h('span', { class: 'lv-mark', 'aria-hidden': 'true', text: '▶' }) : null,
                h('span', { class: 'lv-scenebtn-name', text: sc.name }),
                isCur ? h('small', { text: 'attuale' }) : null])]);
        }

        function drawScenes() {
            var cur = state.get('scene') || {};
            var tr = state.get('transport');
            setText(els.name, cur.name ? cur.name : 'Nessuna scena caricata');
            els.dirty.hidden = !cur.dirty;
            var busy = scenes.isBusy();
            els.save.disabled = busy; els.saveAs.disabled = busy;
            els.save.hidden = !cur.scene_id;      // senza scena corrente c'e' solo "Salva come…"
            els.note.hidden = !tools.transportBusy(tr);
            var list = scenes.list();
            var prev = tools.neighborScene(list, cur.scene_id, -1), next = tools.neighborScene(list, cur.scene_id, 1);
            els.prev.disabled = busy || !prev;
            els.next.disabled = busy || !next;
            var q = els.search.value.trim();
            // Popover scene: senza ricerca mostra le prime POP_MAX scene (2 tocchi per richiamarne una), con ricerca le corrispondenze.
            var matches = q ? tools.filterScenes(list, q) : list;
            var shown = matches.slice(0, POP_MAX);
            var rk = q + '|' + sceneKey(shown, cur.scene_id, false);
            if (rk !== keys.results) {
                keys.results = rk;
                els.results.textContent = '';
                shown.forEach(function (s) { els.results.appendChild(sceneButton(s, cur)); });
            }
            var favs = tools.favoriteScenes(list);
            var fk = sceneKey(favs, cur.scene_id, true);
            if (fk !== keys.favs) {
                keys.favs = fk;
                els.favs.textContent = '';
                favs.forEach(function (s) { els.favs.appendChild(sceneButton(s, cur)); });
            }
            setText(els.info, scenes.loadError() ? scenes.loadError() :
                !scenes.isLoaded() ? 'Lettura delle scene…' :
                !list.length ? 'Nessuna scena salvata: premi «Salva come…» per creare la prima.' :
                q ? (shown.length ? (matches.length > shown.length ? 'Prime ' + shown.length + ' corrispondenze: restringi la ricerca o apri la Libreria.' : shown.length + (shown.length === 1 ? ' scena trovata' : ' scene trovate')) : 'Nessuna scena corrisponde.') :
                matches.length > shown.length ? 'Prime ' + shown.length + ' di ' + matches.length + ' scene: cerca per trovare le altre.' :
                !favs.length ? 'Suggerimento: segna le scene preferite in Libreria e le avrai sempre nella barra.' : '');
            els.favs.hidden = !favs.length;
            pickBtn.classList.toggle('has-favs', favs.length > 0);
        }

        function recallScene(id) { return scenes.recall(id); }
        function stepScene(dir) {
            var cur = state.get('scene') || {};
            var sc = tools.neighborScene(scenes.list(), cur.scene_id, dir);
            if (sc) recallScene(sc.id);
        }

        rootEl.addEventListener('click', function (e) {
            var t = e.target.closest ? e.target.closest('button') : null;
            if (!t) return;
            if (t.hasAttribute('data-scene')) { recallScene(t.getAttribute('data-scene')); openPop(false); return; }
            if (t === els.save) { scenes.saveCurrent(); return; }
            if (t === els.saveAs) { scenes.saveAs(''); return; }
            if (t === els.stop) { scenes.stopTransport(); return; }
            if (t === els.prev) { stepScene(-1); return; }
            if (t === els.next) { stepScene(1); return; }
        });
        els.search.addEventListener('input', function () { if (visible()) drawScenes(); });
        pop.addEventListener('click', function (e) { if (e.target.closest && e.target.closest('[data-open-panel]')) openPop(false); });

        /* ── Parti: channel strip (redesign Suona, F2) ──
         * Una strip per parte: selezione (numero + nome + spia ingresso), sorgente Pi/Tastiera, fader volume (CC7),
         * Mute/Solo (lo stesso mute di Studio, vale anche dal vivo: D35), ARM. La struttura si crea una volta; gli
         * aggiornamenti (parts_update fino a 10 Hz, daw_state_update) cambiano solo testi, attributi e una variabile CSS. */
        var stripList = $('lv-strips');
        var mixStatus = $('lv-mix-status');
        var recBtn = $('lv-rec'), playBtn = $('lv-play'), tstopBtn = $('lv-tstop'), recLabel = $('lv-rec-label');
        var modeNote = $('lv-mode-note');
        var midiMode = null;                      // modalita' MIDI effettiva da /get_state (legacy | managed)
        var strips = [];
        var faderDrag = -1;                       // parte il cui fader e' sotto il dito (niente eco dal server)
        var flagBusy = {};                        // "t:flag" -> richiesta in corso
        var srcBusy = {};                         // parte -> cambio sorgente in corso
        var mixTimer = null;
        function mixSay(msg, kind) {
            mixStatus.setAttribute('data-kind', kind || 'info');
            mixStatus.textContent = msg ? (kind === 'error' ? 'Errore: ' : kind === 'warn' ? 'Attenzione: ' : '') + msg : '';
            root.clearTimeout(mixTimer);
            if (msg && kind !== 'error' && kind !== 'warn') mixTimer = root.setTimeout(function () { mixStatus.textContent = ''; }, 4000);
        }
        for (var i = 0; i < 16; i++) {
            var sName = h('span', { class: 'lv-strip-name' });
            var sFlag = h('span', { class: 'lv-strip-flag', hidden: true, title: 'Avvisi di routing' }, [h('span', { 'aria-hidden': 'true', text: '⚠' }), h('span', { class: 'lv-sr', text: ' avvisi' })]);
            var sLed = h('span', { class: 'lv-led', 'aria-hidden': 'true' });
            var sel = h('button', { type: 'button', class: 'lv-strip-sel', 'data-act': 'select', 'aria-pressed': 'false' }, [
                h('span', { class: 'lv-strip-top' }, [h('span', { class: 'lv-strip-n', text: String(i + 1) }), sLed, sFlag]), sName]);
            var src = h('button', { type: 'button', class: 'lv-strip-src', 'data-act': 'source' });
            var fill = h('span', { class: 'lv-fader-fill' });
            var fader = h('div', { class: 'lv-fader', role: 'slider', tabindex: '0', 'aria-valuemin': '0', 'aria-valuemax': '127',
                'aria-valuenow': '100', 'aria-orientation': 'vertical', 'aria-label': 'Volume parte ' + (i + 1) }, [
                h('span', { class: 'lv-fader-track' }, [fill]), h('span', { class: 'lv-fader-thumb' })]);
            var val = h('span', { class: 'lv-fader-val', 'aria-hidden': 'true', text: '100' });
            var mute = h('button', { type: 'button', class: 'lv-flag lv-flag-m', 'data-act': 'mute', 'aria-pressed': 'false', 'aria-label': 'Mute parte ' + (i + 1), title: 'Mute (vale anche per quello che suoni)', text: 'M' });
            var solo = h('button', { type: 'button', class: 'lv-flag lv-flag-s', 'data-act': 'solo', 'aria-pressed': 'false', 'aria-label': 'Solo parte ' + (i + 1), title: 'Solo', text: 'S' });
            var arm = h('button', { type: 'button', class: 'lv-flag lv-flag-arm', 'data-act': 'arm', 'aria-pressed': 'false', 'aria-label': 'Arma la parte ' + (i + 1) + ' per la registrazione', title: 'Arma per la registrazione' },
                [h('span', { class: 'lv-arm-dot', 'aria-hidden': 'true' }), ' REC']);
            var li = h('li', { class: 'lv-strip', 'data-part': i }, [sel, src, h('div', { class: 'lv-fader-wrap' }, [fader, val]),
                h('div', { class: 'lv-strip-ms' }, [mute, solo]), arm]);
            stripList.appendChild(li);
            strips.push({ li: li, sel: sel, name: sName, flag: sFlag, led: sLed, src: src, fader: fader, val: val, mute: mute, solo: solo, arm: arm,
                v: -1, srcKey: '', ledTimer: null });
        }

        function setPressed(b, on) { var s = on ? 'true' : 'false'; if (b.getAttribute('aria-pressed') !== s) b.setAttribute('aria-pressed', s); }

        function showFader(r, v, enabled) {
            if (r.v !== v) {
                r.v = v;
                r.fader.style.setProperty('--v', (v / 127).toFixed(3));   // frazione 0-1: il CSS la usa per riempimento e cursore
                r.fader.setAttribute('aria-valuenow', String(v));
                r.val.textContent = String(v);
            }
            var dis = enabled ? null : 'true';
            if (r.fader.getAttribute('aria-disabled') !== dis) {
                if (dis) r.fader.setAttribute('aria-disabled', 'true'); else r.fader.removeAttribute('aria-disabled');
                r.fader.tabIndex = enabled ? 0 : -1;
            }
        }

        function drawParts() {
            var partsState = state.get('parts');
            var conflicts = partsState && partsState.conflicts ? partsState.conflicts : [];
            var inst = pp.instruments.loaded ? pp.instruments.list : null;
            var daw = state.get('daw');
            for (var k = 0; k < 16; k++) {
                var part = state.getPart(k);
                var info = partRowInfo(part, k, pp, inst, pp.runtimeFor(k), conflicts);
                var r = strips[k];
                setText(r.name, info.name);
                r.flag.hidden = info.warn === 0;
                var on = k === selected;
                if (r.sel.getAttribute('aria-pressed') !== (on ? 'true' : 'false')) {
                    setPressed(r.sel, on);
                    r.li.classList.toggle('is-selected', on);
                    if (on) r.sel.setAttribute('aria-current', 'true'); else r.sel.removeAttribute('aria-current');
                }
                var so = sourceOf(part);
                var sk = so.kind + '|' + so.label;
                if (sk !== r.srcKey) {
                    r.srcKey = sk;
                    r.src.textContent = so.label;
                    r.src.setAttribute('data-src', so.kind);
                    r.src.setAttribute('aria-label', 'Parte ' + (k + 1) + ', suona con: ' + so.label + '. Tocca per cambiare sorgente');
                    r.src.title = 'Suona con ' + (so.kind === 'pi' ? 'il Pi (FluidSynth)' : so.label) + ': tocca per cambiare (Pi, Tastiera, Mug-73)';
                }
                r.src.disabled = !part || !!srcBusy[k];
                var dev = pp.isExternal(part) ? pp.devices.get(part.destination.device_alias) : null;
                var allowed = part ? pp.allowedControls(part, dev).indexOf(7) >= 0 : false;
                if (faderDrag !== k) showFader(r, part && part.cc && part.cc[7] !== undefined ? part.cc[7] : 100, allowed);
                var muted = dawFlag(daw, 'muted', k);
                setPressed(r.mute, muted);
                setPressed(r.solo, dawFlag(daw, 'solo', k));
                setPressed(r.arm, dawFlag(daw, 'armed', k));
                if (r.li.classList.contains('is-muted') !== muted) r.li.classList.toggle('is-muted', muted);
            }
            var tr = state.get('transport') || {};
            setPressed(recBtn, !!tr.is_recording);
            setPressed(playBtn, !!tr.is_playing);
            drawRecLabel();
        }

        // "Rec P2": la parte (o le parti) che il prossimo Rec registrera', cosi' non ci sono sorprese.
        function drawRecLabel() {
            var tr = state.get('transport') || {};
            var plan = recordPlan(state.get('daw'), selected);
            var dw = state.get('daw') || {};
            var txt = dw.is_counting_in ? 'Preconteggio…' : tr.is_recording ? 'Stop Rec' :
                'Rec P' + plan.tracks.map(function (x) { return x + 1; }).join(',') + (countIn() ? ' · ' + countIn() : '');
            recBtn.classList.toggle('is-counting', !!dw.is_counting_in);
            setText(recLabel, txt);
            recBtn.setAttribute('aria-label', tr.is_recording ? 'Ferma la registrazione' : 'Registra ' + (plan.tracks.length === 1 ? 'la parte ' : 'le parti ') + plan.tracks.map(function (x) { return x + 1; }).join(', '));
        }

        /* Volume dalle strip: stesso invio coalescato del pannello (max 1 ogni 40 ms + valore finale). */
        var faderCoal = pp.createCoalescer(function (key, v, meta) {
            state.updatePartCC(meta.part, 7, v, { origin: 'lv-strip' });
            api.command('cc_update', { chan: meta.part, cc: 7, val: v }, { method: 'GET', url: '/cc/' + meta.part + '/7/' + v }).then(function (res) {
                if (!res.ok) mixSay('Volume parte ' + (meta.part + 1) + ': ' + pp.errorText(res), 'error');
            });
        }, pp.THROTTLE_MS);
        function setFader(t, v, final) {
            showFader(strips[t], v, true);
            faderCoal.push(String(t), v, { part: t }, !!final);
        }
        function faderEnabled(r) { return r.fader.getAttribute('aria-disabled') !== 'true'; }
        function stripOf(node) { var li = node.closest ? node.closest('.lv-strip') : null; return li ? parseInt(li.getAttribute('data-part'), 10) : -1; }
        stripList.addEventListener('pointerdown', function (e) {
            var f = e.target.closest ? e.target.closest('.lv-fader') : null;
            if (!f) return;
            var t = stripOf(f);
            if (!faderEnabled(strips[t])) { mixSay('Questo strumento non dichiara il volume (CC7).', 'warn'); return; }
            faderDrag = t;
            if (f.setPointerCapture) { try { f.setPointerCapture(e.pointerId); } catch (err) { /* puntatore gia' rilasciato */ } }
            setFader(t, faderValue(e.clientY, f.getBoundingClientRect()), false);
            e.preventDefault();
        });
        stripList.addEventListener('pointermove', function (e) {
            if (faderDrag < 0) return;
            setFader(faderDrag, faderValue(e.clientY, strips[faderDrag].fader.getBoundingClientRect()), false);
        });
        function endFader() {
            if (faderDrag < 0) return;
            var t = faderDrag;
            faderDrag = -1;
            setFader(t, strips[t].v, true);       // valore finale garantito
        }
        stripList.addEventListener('pointerup', endFader);
        stripList.addEventListener('pointercancel', endFader);
        stripList.addEventListener('lostpointercapture', endFader);
        stripList.addEventListener('keydown', function (e) {
            var f = e.target.classList && e.target.classList.contains('lv-fader') ? e.target : null;
            if (!f) return;
            var t = stripOf(f);
            if (!faderEnabled(strips[t])) return;
            var nv = faderKey(strips[t].v < 0 ? 100 : strips[t].v, e.key, e.shiftKey);
            if (nv === null) return;
            e.preventDefault();
            e.stopPropagation();                  // le frecce sul fader non arrivano alle scorciatoie globali
            setFader(t, nv, true);
        });

        /* Mute / Solo / ARM: stessi endpoint di Studio; lo stato torna da daw_state_update (rilettura se manca). */
        var dawSeq = 0;
        state.subscribe('daw', function () { dawSeq += 1; if (visible()) drawParts(); else stale = true; });
        function refreshDaw() {
            return api.request('GET', '/api/daw/state').then(function (r) {
                if (r.ok && r.body && r.body.data) state.ingestDawState(r.body.data);
                return r;
            });
        }
        function sendFlag(t, flag, on) {
            var key = { arm: 'armed', mute: 'muted', solo: 'solo' }[flag];
            var id = t + ':' + flag;
            if (flagBusy[id]) return Promise.resolve(null);
            flagBusy[id] = true;
            var body = {};
            body[key] = on;
            var seq = dawSeq;
            return api.request('POST', '/api/daw/track/' + t + '/' + flag, body).then(function (r) {
                flagBusy[id] = false;
                if (!r.ok) { mixSay(pp.errorText(r), 'error'); return r; }
                root.setTimeout(function () { if (dawSeq === seq) refreshDaw(); }, 250);
                return r;
            });
        }

        /* Sorgente Pi / Tastiera: un tocco. L'ultimo suono interno si ricorda per parte (preferenze), cosi' tornando
         * al Pi la parte riprende il suono che aveva invece del predefinito del canale. */

        function toggleSource(t) {
            var part = state.getPart(t);
            if (!part || srcBusy[t]) return;
            var cur = sourceOf(part).kind;
            var mem = state.getPref('livePiSound', {}) || {};
            var inAlias = part.input ? part.input.device_alias : null;
            var target;
            function go() {
                var kbDev = inAlias ? pp.devices.get(inAlias) : null;
                target = nextSource(cur, { keyboard: deviceReady(kbDev), mug73: deviceReady(pp.devices.get(MUG73_ALIAS)) });
                var plan = sourcePatch(part, target, inAlias && pp.devices.loaded ? kbDev : undefined, mem[t]);
                if (plan.error) { mixSay(plan.error, 'warn'); return; }
                if (cur === 'pi' && part.sound) {
                    var next = Object.assign({}, mem);
                    next[t] = { sound: part.sound, cc: part.cc || {} };
                    state.setPref('livePiSound', next);
                }
                srcBusy[t] = true;
                strips[t].src.disabled = true;
                api.request('PATCH', '/api/parts/' + t, plan.patch).then(function (r) {
                    srcBusy[t] = false;
                    strips[t].src.disabled = false;
                    if (!r.ok) { mixSay('Parte ' + (t + 1) + ': ' + pp.errorText(r), 'error'); return; }
                    if (r.body && r.body.part) state.mergePartsUpdate({ parts: [r.body.part], runtime: r.body.runtime ? [r.body.runtime] : undefined, conflicts: r.body.conflicts });
                    var dch = plan.patch.destination.channel + 1;
                    var legacy = midiMode === 'legacy' && target !== 'pi';
                    mixSay(target === 'keyboard' ? 'Parte ' + (t + 1) + ': suona con la tastiera (canale ' + dch + '). Il Pi registra e in riproduzione le rimanda le note.' +
                        (legacy ? ' In modalità legacy, dal vivo suona anche FluidSynth.' : '')
                        : target === 'mug73' ? 'Parte ' + (t + 1) + ': suona con Mug-73 (canale ' + dch + ').' +
                        (legacy ? ' In modalità legacy dal vivo suona solo FluidSynth: Mug-73 suona in riproduzione.' : '')
                        : 'Parte ' + (t + 1) + ': suona con il Pi.', legacy ? 'warn' : 'ok');
                });
            }
            if (!pp.devices.loaded) pp.devices.load(false).then(go); else go();
        }

        /* Trasporto essenziale in Suona: Rec (arma la parte selezionata se nessuna traccia e' armata), Play, Stop. */
        function transportCmd(cmd, extra) {
            var payload = Object.assign({ cmd: cmd }, extra || {});
            var url = { play_start: '/api/daw/play/start', play_stop: '/api/daw/play/stop', record_start: '/api/daw/record/start',
                record_stop: '/api/daw/record/stop', stop_all: '/api/daw/stop_all' }[cmd];
            return api.command('transport_cmd', payload, { method: 'POST', url: url, body: extra || {} }).then(function (r) {
                if (!r.ok) mixSay(pp.errorText(r), 'error');
                return r;
            });
        }
        // La parte armata da Rec (non dall'utente) si disarma allo stop: la presa successiva va sulla parte selezionata
        // allora, non di nuovo su questa (flusso "una traccia con la tastiera, un'altra con il Pi").
        var autoArmed = null;
        var wasRecording = false;
        state.subscribe('transport', function (tr) {
            var rec = !!(tr && tr.is_recording);
            if (wasRecording && !rec && autoArmed !== null) {
                var t = autoArmed;
                autoArmed = null;
                if (dawFlag(state.get('daw'), 'armed', t)) sendFlag(t, 'arm', false);
            }
            wasRecording = rec;
        });
        // Preconteggio (D38): stessa preferenza di Studio (menu Altre opzioni › Registrazione).
        function countIn() { var n = Number(state.getPref('rec.countIn', 0)); return [0, 2, 4, 8].indexOf(n) >= 0 ? n : 0; }
        recBtn.addEventListener('click', function () {
            var tr = state.get('transport') || {};
            var dw = state.get('daw') || {};
            if (dw.is_counting_in) { transportCmd('stop_all'); return; }           // secondo tocco: annulla il preconteggio
            if (tr.is_recording) { transportCmd('record_stop'); return; }
            var plan = recordPlan(state.get('daw'), selected);
            var ready = plan.arm === null ? Promise.resolve({ ok: true }) : sendFlag(plan.arm, 'arm', true);
            ready.then(function (r) {
                if (!r || !r.ok) return;
                if (plan.arm !== null) autoArmed = plan.arm;
                transportCmd('record_start', countIn() ? { count_in_beats: countIn() } : null).then(function (res) {
                    if (res.ok) mixSay('Registrazione su ' + (plan.tracks.length === 1 ? 'parte ' + (plan.tracks[0] + 1) : 'parti ' + plan.tracks.map(function (x) { return x + 1; }).join(', ')) + '.', 'ok');
                });
            });
        });
        playBtn.addEventListener('click', function () { var tr = state.get('transport') || {}; transportCmd(tr.is_playing ? 'play_stop' : 'play_start'); });
        tstopBtn.addEventListener('click', function () { transportCmd('stop_all'); });

        /* Spia d'ingresso: `input_activity` (router, max ~10 Hz) accende la spia per 150 ms. Niente animazioni. */
        if (api.on) api.on('input_activity', function (d) {
            if (!visible() || !d || !Array.isArray(d.parts)) return;
            d.parts.forEach(function (t) {
                var r = strips[t];
                if (!r) return;
                r.led.classList.add('is-on');
                root.clearTimeout(r.ledTimer);
                r.ledTimer = root.setTimeout(function () { r.led.classList.remove('is-on'); }, 150);
            });
        });

        var panel = pp.mount($('lv-part-panel'), { partId: selected, browserHost: $('lv-browser-host') });

        function selectPart(id) {
            if (!Number.isInteger(id) || id < 0 || id > 15) return;
            selected = id;
            state.setPref('livePart', id);       // la selezione sopravvive a orientamento, cambio vista e ricarica
            panel.setPart(id);
            drawParts();
        }
        stripList.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('button[data-act]') : null;
            if (!b) return;
            var t = stripOf(b);
            var act = b.getAttribute('data-act');
            if (act === 'select') { selectPart(t); return; }
            if (act === 'source') { toggleSource(t); return; }
            if (act === 'mute' || act === 'solo' || act === 'arm') {
                var tr = state.get('transport') || {};
                if (act === 'arm' && tr.is_recording) { mixSay('Ferma la registrazione prima di cambiare l\'arm.', 'warn'); return; }
                sendFlag(t, act, b.getAttribute('aria-pressed') !== 'true');
            }
        });
        state.subscribe('transport', function () { if (visible()) { var tr = state.get('transport') || {}; setPressed(recBtn, !!tr.is_recording); setPressed(playBtn, !!tr.is_playing); drawRecLabel(); } });

        /* ── Master interno (F5): strip con tre fader verticali (Volume, Reverb, Chorus) ──
         * Stesso componente fader delle parti, con scala propria (MASTER[].min/max/step); invio coalescato invariato. */
        var masterHost = $('lv-master-rows');
        var masterStatus = $('lv-master-status');
        var masterEls = {};
        var masterTimer = null;
        var masterDrag = null;                    // chiave dell'effetto sotto il dito
        function masterSay(msg, kind) {
            masterStatus.setAttribute('data-kind', kind || 'info');
            masterStatus.textContent = msg ? (kind === 'error' ? 'Errore: ' : kind === 'warn' ? 'Attenzione: ' : '') + msg : '';
            root.clearTimeout(masterTimer);
            if (msg && kind !== 'error' && kind !== 'warn') masterTimer = root.setTimeout(function () { masterStatus.textContent = ''; }, 4000);
        }
        var masterValues = masterFromState(null);
        var coal = pp.createCoalescer(function (key, val) {
            api.command('effect_update', { type: key, val: val }, { method: 'GET', url: '/set_effect/' + encodeURIComponent(key) + '/' + val }).then(function (r) {
                if (!r.ok) masterSay(pp.errorText(r), 'error');
            });
        }, pp.THROTTLE_MS);

        var MASTER_SHORT = { gain: 'Vol', 'reverb.level': 'Rev', 'chorus.level': 'Cho' };
        MASTER.forEach(function (d) {
            var fill = h('span', { class: 'lv-fader-fill' });
            var fader = h('div', { class: 'lv-fader lv-fader-master', role: 'slider', tabindex: '0', 'data-eff': d.key,
                'aria-valuemin': String(d.min), 'aria-valuemax': String(d.max), 'aria-valuenow': String(d.def), 'aria-orientation': 'vertical',
                'aria-label': d.label + ' (FluidSynth)' }, [h('span', { class: 'lv-fader-track' }, [fill]), h('span', { class: 'lv-fader-thumb' })]);
            var val = h('span', { class: 'lv-fader-val', text: formatMaster(d, d.def) });
            masterHost.appendChild(h('div', { class: 'lv-master-ch' }, [h('span', { class: 'lv-master-lbl', 'aria-hidden': 'true', text: MASTER_SHORT[d.key] || d.label }), fader, val]));
            masterEls[d.key] = { fader: fader, val: val, def: d, v: null };
        });
        function showMaster(key, value, known) {
            var m = masterEls[key];
            if (m.v !== value) {
                m.v = value;
                m.fader.style.setProperty('--v', masterFraction(m.def, value).toFixed(3));
                m.fader.setAttribute('aria-valuenow', String(value));
            }
            var t = formatMaster(m.def, value) + (known === false ? '?' : '');
            setText(m.val, t);
            m.val.title = known === false ? 'Valore non letto dal server: è quello predefinito' : '';
        }
        function drawMaster() {
            MASTER.forEach(function (d) {
                if (masterDrag === d.key) return;
                var v = masterValues[d.key];
                showMaster(d.key, v.value, v.known);
            });
        }
        function setMaster(key, v, final) {
            masterValues[key] = { value: v, known: true };
            showMaster(key, v, true);
            coal.push(key, v, null, !!final);
        }
        masterHost.addEventListener('pointerdown', function (e) {
            var f = e.target.closest ? e.target.closest('.lv-fader') : null;
            if (!f) return;
            var key = f.getAttribute('data-eff');
            masterDrag = key;
            if (f.setPointerCapture) { try { f.setPointerCapture(e.pointerId); } catch (err) { /* puntatore gia' rilasciato */ } }
            setMaster(key, masterFromFraction(masterEls[key].def, faderFraction(e.clientY, f.getBoundingClientRect())), false);
            e.preventDefault();
        });
        masterHost.addEventListener('pointermove', function (e) {
            if (!masterDrag) return;
            var m = masterEls[masterDrag];
            setMaster(masterDrag, masterFromFraction(m.def, faderFraction(e.clientY, m.fader.getBoundingClientRect())), false);
        });
        function endDrag() {
            if (!masterDrag) return;
            var key = masterDrag;
            masterDrag = null;
            setMaster(key, masterValues[key].value, true);     // valore finale garantito
        }
        masterHost.addEventListener('pointerup', endDrag);
        masterHost.addEventListener('pointercancel', endDrag);
        masterHost.addEventListener('lostpointercapture', endDrag);
        masterHost.addEventListener('keydown', function (e) {
            var key = e.target.getAttribute ? e.target.getAttribute('data-eff') : null;
            if (!key) return;
            var m = masterEls[key];
            var nv = masterKey(m.def, masterValues[key].value, e.key, e.shiftKey);
            if (nv === null) return;
            e.preventDefault();
            e.stopPropagation();
            setMaster(key, nv, true);
        });

        function loadMaster() {
            api.request('GET', '/get_state').then(function (r) {
                if (!r.ok || !r.body || typeof r.body !== 'object') { masterSay('Valori master non letti: ' + pp.errorText(r), 'warn'); return; }
                masterValues = masterFromState(r.body);
                drawMaster();
                var mm = r.body.midi_mode;
                midiMode = mm && typeof mm === 'object' ? mm.effective : (typeof mm === 'string' ? mm : null);
                modeNote.hidden = midiMode !== 'legacy';
            });
        }

        /* ── Aggiornamenti ── */
        function redrawAll() {
            if (!visible()) { stale = true; return; }
            stale = false;
            drawScenes(); drawParts(); drawMaster();
            panel.refresh();
        }

        // Iscrizioni: una sola volta, per tutta la vita della pagina (la vista Suona non viene mai distrutta).
        state.subscribe('scene', function () { if (visible()) drawScenes(); else stale = true; });
        state.subscribe('transport', function () { if (visible()) drawScenes(); else stale = true; });
        state.subscribe('parts', function () { if (visible()) drawParts(); else stale = true; });
        scenes.subscribe(function () { if (visible()) drawScenes(); else stale = true; });
        pp.onStore('instruments', function () { if (visible()) drawParts(); else stale = true; });
        pp.onStore('devices', function () { if (visible()) drawParts(); else stale = true; });   // CC7 dichiarato, Pi/Tastiera
        pp.instruments.load(false);
        // Gli elenchi strumenti cambiano solo dopo un caricamento SoundFont: si ridisegna il nome dei suoni.
        var lastConnected = state.get('connection').connected;
        state.subscribe('connection', function (c) {
            if (c.connected && !lastConnected) {
                // Riconnessione (anche primo collegamento): si rileggono i dati propri della vista, una volta.
                scenes.refresh(); loadMaster(); pp.instruments.load(true); pp.devices.load(true);
                if (!state.get('daw')) refreshDaw();
            }
            lastConnected = c.connected;
        });
        doc.addEventListener('matsynth:viewchange', function (e) {
            // Solo ridisegno locale dai dati gia' in memoria: nessuna richiesta al cambio vista.
            if (e.detail && e.detail.view === 'live' && stale) redrawAll();
        });

        scenes.refresh();
        loadMaster();
        pp.devices.load(false);                   // serve per Pi/Tastiera e per il CC7 delle parti esterne
        if (!state.get('daw')) refreshDaw();
        redrawAll();

        /* ── Scorciatoie (F6) ──
         * In cattura su document: la guardia delle scorciatoie legacy della shell (bubble) fermerebbe un listener
         * registrato dopo di lei. Attive solo con Suona visibile, nessun pannello/dialogo aperto e il fuoco fuori dai
         * campi di testo; i fader gestiscono da se' le frecce (qui non ci sono frecce). */
        doc.addEventListener('keydown', function (e) {
            if (!visible() || e.defaultPrevented) return;
            var t = e.target;
            if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
            if (doc.querySelector('.ms-panel:not([hidden]), .lv-dlg-overlay')) return;
            var a = shortcutAction(e);
            if (!a) return;
            e.preventDefault();
            if (a.type === 'part') selectPart(a.id);
            else if (a.type === 'scene') stepScene(a.dir);
            else if (a.type === 'sound') panel.step(a.dir);
            else if (a.type === 'mute') sendFlag(selected, 'mute', !dawFlag(state.get('daw'), 'muted', selected));
            else if (a.type === 'search') panel.openSearch();
        }, true);

        MS.live.selectPart = selectPart;
    }

    return {
        init: init, MASTER: MASTER, clampStep: clampStep, formatMaster: formatMaster, masterFromState: masterFromState,
        partRowInfo: partRowInfo, nextPartId: nextPartId, sceneKey: sceneKey,
        dawFlag: dawFlag, sourceOf: sourceOf, sourcePatch: sourcePatch, nextSource: nextSource, deviceReady: deviceReady, faderValue: faderValue, faderFraction: faderFraction,
        masterFraction: masterFraction, masterFromFraction: masterFromFraction, masterKey: masterKey, shortcutAction: shortcutAction, faderKey: faderKey, recordPlan: recordPlan
    };
});
