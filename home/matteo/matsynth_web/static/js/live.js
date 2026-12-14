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


    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n).t;    // testi: cartella static/lang

    // Arbitro del tocco per i fader verticali (touch_gesture.js); null fuori dal browser (test).
    function touchGate(el, onGrab) {
        var tg = root && root.MatSynth && root.MatSynth.touchGesture;
        return tg ? tg.gate(el, { axis: 'y', onGrab: onGrab }) : null;
    }
    /* ══════════════════ Parte pura ══════════════════ */

    var MASTER = [
        { key: 'gain', label: tx('live.volume_master'), min: 0, max: 3, step: 0.1, def: 1.0, digits: 1 },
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
        if (!part) dest = tx('live.non_letta');
        else if (!part.destination) dest = tx('live.interno');
        else if (part.destination.kind === 'external') dest = (part.destination.device_alias || tx('live.esterno')) + tx('live.ch') + ((part.destination.channel | 0) + 1);
        else dest = tx('live.interno_ch') + ((part.destination.channel | 0) + 1);
        var notes = part ? pp.describeNotes(id, conflicts || [], runtime, part).filter(function (n) { return n.level === 'warn'; }).length : 0;
        return { name: t.name, dest: dest, warn: notes, kit: t.kit || null };
    }

    // Tracce in uso (aggiungi/togli traccia): `daw.track_active`; senza il campo (server vecchio) sono tutte attive.
    function trackActive(daw, t) {
        var a = daw && daw.track_active;
        if (!a) return true;
        var v = a[String(t)];
        if (v === undefined) v = a[t];
        return v === undefined ? true : !!v;
    }
    function firstActive(daw) { for (var t = 0; t < 16; t++) if (trackActive(daw, t)) return t; return 0; }
    function activeCount(daw) { var n = 0; for (var t = 0; t < 16; t++) if (trackActive(daw, t)) n++; return n; }

    // Parte successiva/precedente (circolare); con `daw` salta le tracce non in uso.
    function nextPartId(id, dir, daw) {
        var n = id;
        for (var i = 0; i < 16; i++) {
            n = (n + (dir > 0 ? 1 : 15)) % 16;
            if (trackActive(daw, n)) return n;
        }
        return id;
    }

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
    var MUG73_ALIAS = 'mug73', ORGAN_ALIAS = 'organ', EPIANO_ALIAS = 'epiano', SOLINA_ALIAS = 'solina', DX7_ALIAS = 'dx7';
    var CGUITAR_ALIAS = 'cguitar';
    function sourceOf(part) {
        if (!part || !part.destination) return { kind: 'pi', label: 'Pi' };
        var d = part.destination;
        if (d.kind !== 'external') return { kind: 'pi', label: 'Pi' };
        if (d.device_alias === MUG73_ALIAS) return { kind: 'mug73', label: 'Mug-73' };
        if (d.device_alias === EPIANO_ALIAS) return { kind: 'epiano', label: tx('live.piano_elettrico') };
        if (d.device_alias === SOLINA_ALIAS) return { kind: 'solina', label: 'Solina' };
        if (d.device_alias === DX7_ALIAS) return { kind: 'dx7', label: 'DX7' };
        if (d.device_alias === CGUITAR_ALIAS) return { kind: 'cguitar', label: tx('guitar.classica_breve') };
        if (d.device_alias === ORGAN_ALIAS) {
            // un solo organo, tre tastiere: il nome dice quale (canali 1-3)
            var manual = ['live.organo_sup', 'live.organo_inf', 'live.organo_ped'][d.channel];
            return { kind: 'organ', label: tx(manual || 'live.organo') };
        }
        var inAlias = part.input ? part.input.device_alias : null;
        if (inAlias && d.device_alias === inAlias) return { kind: 'keyboard', label: tx('live.tastiera_2') };
        return { kind: 'external', label: d.device_alias || tx('live.esterno_2') };
    }

    // PATCH per passare la parte a "suona con la tastiera" o "suona con il Pi" (un tocco nella strip).
    //  - tastiera: destinazione = lo strumento d'ingresso della parte, monitor SPENTO. Il router non invia Local Control:
    //    con la tastiera in Local On il suono lo fa la tastiera stessa, il Pi registra e in riproduzione le rimanda le
    //    note. Con il monitor acceso ogni nota suonerebbe due volte.
    //  - Pi: destinazione interna, monitor acceso; `memory` ({sound, cc}) riporta l'ultimo suono interno usato,
    //    altrimenti il backend rimette il suono predefinito del canale (sez. 3.2).
    // `device` = voce del registro dispositivi per l'alias d'ingresso (serve sapere se ha un'uscita).
    //  - mug73: destinazione = il synth Mug-73, monitor acceso (la tastiera non suona da se': il router le passa le note).
    // La prima tastiera dell'organo (0 sup, 1 inf, 2 pedali) che nessuna di `others` (le altre tracce attive) suona;
    // null se sono tutte prese.
    function freeManual(others) {
        for (var c = 0; c < 3; c++) {
            if (!(others || []).some(function (p) {
                var d = p && p.destination;
                return d && d.kind === 'external' && d.device_alias === ORGAN_ALIAS && d.channel === c;
            })) return c;
        }
        return null;
    }
    // Canale FluidSynth per una parte che torna al Pi: il suo (numero di traccia) se libero, mai quello lasciato
    // dallo strumento di prima (due tracce sullo stesso canale cambiano suono insieme).
    function freePiChannel(own, others) {
        var used = {};
        (others || []).forEach(function (p) { if (p && p.destination && p.destination.kind === 'internal') used[p.destination.channel] = true; });
        if (!used[own]) return own;
        for (var c = 0; c < 16; c++) if (c !== 9 && !used[c]) return c;
        return own;
    }

    function sourcePatch(part, target, device, memory, others) {
        if (!part || !part.destination) return { error: tx('live.parte_non_ancora_letta_dal') };
        var ch = part.destination.channel | 0;
        var own = Number.isInteger(part.part_id) ? part.part_id : ch;
        // il canale dell'organo dice la tastiera: lasciandolo non vale per il nuovo strumento
        if (part.destination.device_alias === ORGAN_ALIAS) ch = own;
        if (target === 'mug73') return { patch: { destination: { kind: 'external', device_alias: MUG73_ALIAS, channel: ch }, monitor: true } };
        if (target === 'epiano') return { patch: { destination: { kind: 'external', device_alias: EPIANO_ALIAS, channel: ch }, monitor: true } };
        if (target === 'solina') return { patch: { destination: { kind: 'external', device_alias: SOLINA_ALIAS, channel: ch }, monitor: true } };
        if (target === 'dx7') return { patch: { destination: { kind: 'external', device_alias: DX7_ALIAS, channel: ch }, monitor: true } };
        if (target === 'cguitar') return { patch: { destination: { kind: 'external', device_alias: target, channel: ch }, monitor: true } };
        // l'organo ascolta solo i canali 1-3 (upper, lower, pedali): la parte va sulla prima tastiera libera
        if (target === 'organ') return { patch: { destination: { kind: 'external', device_alias: ORGAN_ALIAS, channel: freeManual(others) || 0 }, monitor: true } };
        if (target === 'keyboard') {
            var alias = part.input ? part.input.device_alias : null;
            if (!alias) return { error: tx('live.la_parte') + (part.part_id + 1) + tx('live.non_ha_uno_strumento_d') };
            if (device === null || device === undefined) return { error: tx('live.registro_dispositivi_non_ancora_le') };
            if (!device.output) return { error: tx('live.la_tastiera') + (device.label || alias) + tx('live.non_ha_un_uscita_midi') };
            var inCh = part.input.channel;
            return { patch: { destination: { kind: 'external', device_alias: alias, channel: Number.isInteger(inCh) ? inCh : ch }, monitor: false } };
        }
        var patch = { destination: { kind: 'internal', device_alias: null, channel: freePiChannel(own, others) }, monitor: true };
        if (memory && memory.sound && Number.isInteger(memory.sound.bank) && Number.isInteger(memory.sound.program)) {
            patch.sound = { bank: memory.sound.bank, program: memory.sound.program, name: memory.sound.name || null };
            if (memory.cc && typeof memory.cc === 'object') patch.cc = memory.cc;
        }
        return { patch: patch };
    }

    // Prossima sorgente al tocco: Pi -> Tastiera -> Mug-73 -> Pi, saltando quelle non disponibili. Se oltre al Pi non
    // c'e' nulla si propone la tastiera, cosi' sourcePatch spiega cosa manca.
    function nextSource(cur, ok) {
        var order = ['pi', 'keyboard', 'mug73', 'organ', 'epiano', 'solina', 'dx7', 'cguitar'];
        var i = order.indexOf(cur);
        if (i < 0) i = order.length - 1;       // da un altro strumento esterno si torna al Pi
        for (var k = 1; k <= order.length; k++) {
            var cand = order[(i + k) % order.length];
            if (cand === cur) break;
            if (cand === 'pi' || (ok && ok[cand])) return cand;
        }
        return cur === 'pi' ? 'keyboard' : 'pi';
    }

    // Pannello di Mug-73 in fondo a Suona. `kinds[k]` = sorgente della traccia k ('mug73', 'organ', 'pi', ... ; null se
    // spenta). mount: l'iframe resta caricato finche' c'e' una traccia Mug-73; show: si vede sulla traccia selezionata.
    var MUG73_TABS = ['osc', 'filter', 'fx', 'arp'];
    function mug73Section(kinds, selected, audioSelected) {
        var any = (kinds || []).some(function (k) { return k === 'mug73'; });
        return { mount: any, show: any && kinds[selected] === 'mug73' && !audioSelected };
    }
    function mug73Tab(t) { return MUG73_TABS.indexOf(t) >= 0 ? t : 'osc'; }

    // Tracce dell'organo una accanto all'altra nel mixer (il "mobile" di legno). `organ` = per ogni striscia visibile,
    // in ordine, true se suona l'organo. -> [{from, len}]
    function organRuns(organ) {
        var out = [], cur = null;
        (organ || []).forEach(function (on, i) {
            if (!on) { cur = null; return; }
            if (!cur) { cur = { from: i, len: 0 }; out.push(cur); }
            cur.len += 1;
        });
        return out;
    }

    // Ordine delle strisce nel mixer: le tracce dell'organo stanno sempre vicine, dove sta la prima, in ordine di
    // tastiera. `list` = [{t, manual}] delle tracce visibili in ordine di numero (manual null = non e' l'organo).
    // -> numeri di traccia nell'ordine di disegno.
    function stripOrder(list) {
        var organ = (list || []).filter(function (x) { return x.manual !== null; })
            .sort(function (a, b) { return a.manual - b.manual || a.t - b.t; }).map(function (x) { return x.t; });
        var out = [], put = false;
        (list || []).forEach(function (x) {
            if (x.manual === null) { out.push(x.t); return; }
            if (!put) { out = out.concat(organ); put = true; }
        });
        return out;
    }

    // Il Leslie della targhetta: stesse velocita' e rampe di setBfree (organ_setup.py), girato a 1/4 per l'occhio.
    var LESLIE_DEFAULTS = { 'whirl.horn.slowrpm': 40.32, 'whirl.horn.fastrpm': 423.36, 'whirl.drum.slowrpm': 36.0, 'whirl.drum.fastrpm': 357.3,
        'whirl.horn.acceleration': 0.161, 'whirl.horn.deceleration': 0.321, 'whirl.drum.acceleration': 4.127, 'whirl.drum.deceleration': 1.371 };
    var ROTOR_VIS = 0.25;
    // Un passo: rpm verso l'obiettivo del comando (0 lento, 1 fermo, 2 veloce), angoli in gradi; tromba e tamburo girano
    // in versi opposti come nel mobile vero. `still` = fermo e senza piu' nulla da animare.
    function rotorStep(r, leslie, setupValues, dt) {
        var v = Object.assign({}, LESLIE_DEFAULTS);
        Object.keys(LESLIE_DEFAULTS).forEach(function (k) { if (setupValues && typeof setupValues[k] === 'number') v[k] = setupValues[k]; });
        var fast = leslie === 2, stop = leslie === 1;
        var th = stop ? 0 : v[fast ? 'whirl.horn.fastrpm' : 'whirl.horn.slowrpm'];
        var td = stop ? 0 : v[fast ? 'whirl.drum.fastrpm' : 'whirl.drum.slowrpm'];
        function step(rpm, target, acc, dec) {
            var tau = Math.max(target > rpm ? acc : dec, 1e-6);
            var n = target + (rpm - target) * Math.exp(-dt / tau);
            return Math.abs(n - target) < 0.05 ? target : n;
        }
        var horn = step(r.horn, th, v['whirl.horn.acceleration'], v['whirl.horn.deceleration']);
        var drum = step(r.drum, td, v['whirl.drum.acceleration'], v['whirl.drum.deceleration']);
        return { horn: horn, drum: drum, ha: (r.ha + horn * 6 * dt * ROTOR_VIS) % 360, da: ((r.da - drum * 6 * dt * ROTOR_VIS) % 360 + 360) % 360,
            still: horn === 0 && drum === 0 };
    }

    // Traccia dell'oscilloscopio di Mug-73 (viewBox 64x24): un'onda a dente di sega addolcita dal filtro ladder
    // (prime armoniche), ampiezza `env` 0..1, che scorre con `phase` 0..1. A riposo: la linea piatta.
    function scopePath(env, phase) {
        if (!(env > 0.001)) return 'M0 12H64';
        var pts = [];
        for (var i = 0; i <= 32; i++) {
            var x = i * 2, a = (x / 64 * 2.5 + phase) * 2 * Math.PI;
            var y = Math.sin(a) + Math.sin(2 * a) / 2 * 0.8 + Math.sin(3 * a) / 3 * 0.55 + Math.sin(4 * a) / 4 * 0.3;
            pts.push((i ? 'L' : 'M') + x + ' ' + (12 - y * 6.2 * env).toFixed(2));
        }
        return pts.join('');
    }

    // Lo strumento c'e' e la sua uscita MIDI e' presente adesso? (voce di /api/midi/devices)
    function deviceReady(dev) {
        return !!(dev && dev.output && (!dev.status || dev.status.output === 'available' || dev.status.output === 'loading'));     // loading: parte quando lo si sceglie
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

    /* Volume generale (stadio Master di matfx, /api/master): fader in dB, meter dei picchi d'uscita in dBFS. */
    var OUT_DEF = { min: -40, max: 18, step: 0.5, def: 0, digits: 1 };
    var METER_FLOOR = -48;                    // dBFS in fondo al meter
    function outText(db) {
        var v = Number(db);
        if (!isFinite(v)) return '';
        if (v <= OUT_DEF.min) return '\u2212\u221e dB';
        var t = Math.abs(v).toFixed(OUT_DEF.digits);
        return (v > 0 ? '+' : v < 0 ? '\u2212' : '') + t + ' dB';
    }
    function meterFraction(db) {
        var v = Number(db);
        if (db === null || db === undefined || db === '' || !isFinite(v) || v <= METER_FLOOR) return 0;
        return Math.min(1, (v - METER_FLOOR) / -METER_FLOOR);
    }
    // Riduzione del limitatore da mostrare (dB, positivo) o '' se trascurabile.
    function grText(gr) {
        var v = Number(gr);
        return isFinite(v) && v < -0.3 ? '\u2212' + Math.min(99, -v).toFixed(1) : '';
    }

    /* Larghezza della strip Master Pi (si allarga trascinando il bordo sinistro verso sinistra).
     * min = la colonna stretta di sempre; wide = il secondo scatto del doppio tocco; oltre CARD_WIDE la scheda effetto
     * diventa quella grande (preset a chip), oltre RACK FluidSynth va di fianco agli effetti (solo CSS). */
    var MASTER_W = { min: 188, wide: 460, max: 820, cardWide: 330 };
    // Larghezza ammessa: dentro [min, max], dove max lascia almeno `room` px alle strip delle parti.
    function masterWidth(w, avail, room) {
        var max = Math.min(MASTER_W.max, Math.max(MASTER_W.min, (Number(avail) || 0) - (room === undefined ? 220 : room)));
        w = Number(w);
        if (!isFinite(w)) return MASTER_W.min;
        return Math.round(Math.max(MASTER_W.min, Math.min(max, w)));
    }
    // Tasti sulla maniglia: freccia a sinistra allarga (come il trascinamento), Home stretta, End larga al massimo.
    function masterWidthKey(w, key, shift) {
        var step = shift ? 80 : 20;
        switch (key) {
            case 'ArrowLeft': return w + step;
            case 'ArrowRight': return w - step;
            case 'Home': return MASTER_W.min;
            case 'End': return MASTER_W.max;
            default: return null;
        }
    }
    // Doppio tocco sulla maniglia: stretta <-> larga.
    function masterWidthToggle(w) { return w > (MASTER_W.min + MASTER_W.wide) / 2 ? MASTER_W.min : MASTER_W.wide; }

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
        for (var t = 0; t < 16; t++) if (trackActive(daw, t) && dawFlag(daw, 'armed', t)) armed.push(t);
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
        var popFolder = '';             // cartella aperta nel selettore rapido
        var ex = MS.explorer;
        var pickBtn = $('lv-scene-pick'), pop = $('lv-scenepop');
        function openPop(open) {
            pop.hidden = !open;
            pickBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
            if (open) {
                var sc = scenes.byId((state.get('scene') || {}).scene_id);      // si apre nella cartella della scena in uso
                popFolder = sc && sc.folder ? sc.folder : '';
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
                isCur ? h('small', { text: tx('live.attuale') }) : null])]);
        }

        function folderButton(path, label, iconName) {
            return h('li', null, [h('button', { type: 'button', class: 'lv-btn lv-scenebtn lv-scenefolder', 'data-folder': path }, [
                h('i', { class: 'fas fa-' + iconName, 'aria-hidden': 'true' }), h('span', { class: 'lv-scenebtn-name', text: label })])]);
        }

        function drawScenes() {
            var cur = state.get('scene') || {};
            var tr = state.get('transport');
            setText(els.name, cur.name ? cur.name : tx('live.nessuna_scena_caricata'));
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
            // Popover scene: senza ricerca mostra cartelle e scene della cartella aperta (al massimo POP_MAX scene),
            // con ricerca le corrispondenze in tutte le cartelle.
            var folders = scenes.folders();
            if (popFolder && folders.indexOf(popFolder) < 0 && scenes.isLoaded()) popFolder = '';
            var subfolders = q ? [] : ex.childFolders(folders, popFolder);
            var matches = q ? tools.filterScenes(list, q) : ex.itemsIn(list, popFolder);
            var shown = matches.slice(0, POP_MAX);
            var rk = q + '|' + popFolder + '|' + subfolders.join(',') + '|' + sceneKey(shown, cur.scene_id, false);
            if (rk !== keys.results) {
                keys.results = rk;
                els.results.textContent = '';
                if (!q && popFolder) els.results.appendChild(folderButton(ex.parentOf(popFolder), tx('explorer.su'), 'arrow-up'));
                subfolders.forEach(function (f) { els.results.appendChild(folderButton(f, ex.baseName(f), 'folder')); });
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
                !scenes.isLoaded() ? tx('live.lettura_delle_scene') :
                !list.length ? tx('live.nessuna_scena_salvata_premi_salva') :
                q ? (shown.length ? (matches.length > shown.length ? tx('live.prime') + shown.length + tx('live.corrispondenze_restringi_la_ricerc') : shown.length + (shown.length === 1 ? tx('live.scena_trovata') : tx('live.scene_trovate'))) : tx('live.nessuna_scena_corrisponde')) :
                matches.length > shown.length ? tx('live.prime') + shown.length + tx('live.di') + matches.length + tx('live.scene_cerca_per_trovare_le') :
                !favs.length ? tx('live.suggerimento_segna_le_scene_prefer') : '');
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
            if (t.hasAttribute('data-folder')) { popFolder = t.getAttribute('data-folder'); drawScenes(); return; }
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
        // Rec / Play / Stop stanno nella barra in alto (index.html, pilotati da studio.js) per Suona e Studio.
        var strips = [];
        var faderDrag = -1;                       // parte il cui fader e' sotto il dito (niente eco dal server)
        var flagBusy = {};                        // "t:flag" -> richiesta in corso
        var srcBusy = {};                         // parte -> cambio sorgente in corso
        var mixTimer = null;
        function mixSay(msg, kind) {
            mixStatus.setAttribute('data-kind', kind || 'info');
            mixStatus.textContent = msg ? (kind === 'error' ? tx('live.errore') : kind === 'warn' ? tx('live.attenzione') : '') + msg : '';
                mixStatus.title = mixStatus.textContent;   // su una riga sola: il testo intero resta consultabile
            root.clearTimeout(mixTimer);
            if (msg && kind !== 'error' && kind !== 'warn') mixTimer = root.setTimeout(function () { mixStatus.textContent = ''; }, 4000);
        }
        // Pan della parte (CC10): manopola nella strip, stesso invio coalescato del fader (ccCoal piu' sotto).
        var panDrag = {};                         // parte -> manopola sotto il dito (niente eco dal server)
        function makePanKnob(t) {
            return pp.createKnob({ label: 'PAN', ariaLabel: tx('live.pan_parte') + (t + 1), min: 0, max: 127, def: 64, bipolar: true, format: pp.panLabel,
                onChange: function (v, final) { ccCoal.push(t + ':10', v, { part: t, cc: 10 }, !!final); },
                onDrag: function (on) { panDrag[t] = on; },
                onBlocked: function () { mixSay(tx('live.questo_strumento_non_dichiara_il_2'), 'warn'); } });
        }
        var OG = MS.organPanel || {};
        var OG_TONES = OG.TONES || ['brown', 'brown', 'white', 'white', 'black', 'white', 'black', 'black', 'white'];
        // Leslie visto dall'alto: tamburo (rotore dei bassi, con la sua bocca) e sopra la tromba a due campane.
        var ROTOR_SVG = '<svg class="lv-rotor" viewBox="0 0 40 40" aria-hidden="true">' +
            '<circle cx="20" cy="20" r="18.5" class="lv-rotor-cab"/>' +
            '<g class="lv-rotor-drum"><circle cx="20" cy="20" r="14" class="lv-rotor-drum-body"/>' +
            '<path d="M20 20 L31 11 A14 14 0 0 1 34 20 Z" class="lv-rotor-drum-mouth"/></g>' +
            '<g class="lv-rotor-horn"><rect x="7" y="18.6" width="26" height="2.8" rx="1.4" class="lv-rotor-arm"/>' +
            '<path d="M33 20 L38 15.5 L38 24.5 Z" class="lv-rotor-bell"/><path d="M7 20 L2 15.5 L2 24.5 Z" class="lv-rotor-bell lv-rotor-dummy"/>' +
            '<circle cx="20" cy="20" r="3" class="lv-rotor-hub"/></g></svg>';
        var SCOPE_SVG = '<svg class="lv-mg-scope" viewBox="0 0 64 24" preserveAspectRatio="none" aria-hidden="true">' +
            '<path d="M0 12H64M16 0V24M32 0V24M48 0V24" class="lv-mg-grid"/><path d="M0 12H64" class="lv-mg-trace"/></svg>';
        for (var i = 0; i < 16; i++) {
            var sName = h('span', { class: 'lv-strip-name' });
            var sFlag = h('span', { class: 'lv-strip-flag', hidden: true, title: tx('live.avvisi_di_routing') }, [h('span', { 'aria-hidden': 'true', text: '⚠' }), h('span', { class: 'lv-sr', text: tx('live.avvisi') })]);
            var sLed = h('span', { class: 'lv-led', 'aria-hidden': 'true' });
            var sel = h('button', { type: 'button', class: 'lv-strip-sel', 'data-act': 'select', 'aria-pressed': 'false' }, [
                h('span', { class: 'lv-strip-top' }, [h('span', { class: 'lv-strip-n', text: String(i + 1) }), sLed, sFlag]), sName]);
            var src = h('button', { type: 'button', class: 'lv-strip-src', 'data-act': 'source', 'aria-haspopup': 'dialog' });
            var fill = h('span', { class: 'lv-fader-fill' });
            var fader = h('div', { class: 'lv-fader', role: 'slider', tabindex: '0', 'aria-valuemin': '0', 'aria-valuemax': '127',
                'aria-valuenow': '100', 'aria-orientation': 'vertical', 'aria-label': tx('live.volume_parte') + (i + 1) }, [
                h('span', { class: 'lv-fader-track' }, [fill]), h('span', { class: 'lv-fader-thumb' })]);
            var val = h('span', { class: 'lv-fader-val', 'aria-hidden': 'true', text: '100' });
            var mute = h('button', { type: 'button', class: 'lv-flag lv-flag-m', 'data-act': 'mute', 'aria-pressed': 'false', 'aria-label': tx('live.mute_parte') + (i + 1), title: tx('live.mute_vale_anche_per_quello'), text: 'M' });
            var solo = h('button', { type: 'button', class: 'lv-flag lv-flag-s', 'data-act': 'solo', 'aria-pressed': 'false', 'aria-label': tx('live.solo_parte') + (i + 1), title: tx('live.solo_2'), text: 'S' });
            var arm = h('button', { type: 'button', class: 'lv-flag lv-flag-arm', 'data-act': 'arm', 'aria-pressed': 'false', 'aria-label': tx('live.arma_la_parte') + (i + 1) + tx('live.per_la_registrazione'), title: tx('live.arma_per_la_registrazione') },
                [h('span', { class: 'lv-arm-dot', 'aria-hidden': 'true' }), ' REC']);
            var pan = makePanKnob(i);
            // organo: i drawbar della tastiera in miniatura e (sulla prima del mobile) la targhetta col Leslie
            var ogBars = OG_TONES.map(function (tone) { return h('span', { class: 'lv-og-bar lv-og-' + tone }); });
            var ogPlate = h('button', { type: 'button', class: 'lv-og-plate', 'data-act': 'organ', tabindex: '-1' });
            ogPlate.innerHTML = ROTOR_SVG;
            ogPlate.appendChild(h('span', { class: 'lv-og-plate-name', text: tx('live.organo') }));
            var ogState = h('span', { class: 'lv-og-plate-state' });
            ogPlate.appendChild(ogState);
            // Mug-73: targhetta col logo e l'oscilloscopio ambra del suo pannello, che si accende quando la traccia suona
            var mgPlate = h('button', { type: 'button', class: 'lv-mg-plate', 'data-act': 'mug73', tabindex: '-1', 'aria-label': tx('part_panel.pannello_di_mug_73') });
            mgPlate.innerHTML = SCOPE_SVG + '<span class="lv-mg-logo" aria-hidden="true">MUG<b>-73</b></span>';
            // piano elettrico: listello d'alluminio con la spia rossa (si accende quando la traccia suona), sopra il feltro
            var epPlate = h('button', { type: 'button', class: 'lv-ep-plate', 'data-act': 'epiano', tabindex: '-1', 'aria-label': tx('epiano.titolo') }, [
                h('span', { class: 'lv-ep-lamp', 'aria-hidden': 'true' }), h('span', { class: 'lv-ep-logo', 'aria-hidden': 'true', text: 'E-Piano' })]);
            // DX7: targhetta con il numero della voce a LED rossi (piu' acceso con le note), il marchio e l'LCD verde col nome
            var dxLed = h('span', { class: 'lv-dx-led', 'aria-hidden': 'true', text: '--' });
            var dxLcd = h('span', { class: 'lv-dx-lcd', 'aria-hidden': 'true' });
            var dxPlate = h('button', { type: 'button', class: 'lv-dx-plate', 'data-act': 'dx7', tabindex: '-1', 'aria-label': 'DX7' }, [
                dxLed, h('span', { class: 'lv-dx-mark', 'aria-hidden': 'true', text: 'DX7' }), dxLcd]);
            var li = h('li', { class: 'lv-strip', 'data-part': i }, [sel, src, pan.el, h('div', { class: 'lv-fader-wrap' }, [fader, val]),
                h('div', { class: 'lv-strip-ms' }, [mute, solo]), arm, h('div', { class: 'lv-og-bars', 'aria-hidden': 'true' }, ogBars), ogPlate, mgPlate, epPlate, dxPlate]);
            stripList.appendChild(li);
            strips.push({ li: li, sel: sel, name: sName, flag: sFlag, led: sLed, src: src, fader: fader, val: val, mute: mute, solo: solo, arm: arm, pan: pan,
                v: -1, srcKey: '', ledTimer: null, ogBars: ogBars, ogPlate: ogPlate, ogState: ogState,
                mgPlate: mgPlate, trace: mgPlate.querySelector('.lv-mg-trace'), env: 0, epPlate: epPlate, dxPlate: dxPlate, dxLed: dxLed, dxLcd: dxLcd,
                horn: ogPlate.querySelector('.lv-rotor-horn'), drum: ogPlate.querySelector('.lv-rotor-drum') });
        }

        // "+" in fondo alle strip (come GarageBand): aggiunge una traccia, con ingresso/uscita dell'ultima e canali incrementali.
        var addBtn = h('button', { type: 'button', class: 'lv-add', 'data-act': 'add', title: tx('live.aggiungi_traccia') },
            [h('i', { class: 'fas fa-plus', 'aria-hidden': 'true' }), h('span', { text: tx('live.aggiungi_traccia') })]);
        var addLi = h('li', { class: 'lv-addstrip' }, [addBtn]);
        stripList.appendChild(addLi);
        var addBusy = false;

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

        /* ── Il mobile dell'organo nel mixer: tracce vicine dell'organo in un unico mobile di noce, drawbar in
         *    miniatura e targhetta d'ottone con il Leslie che gira (e accelera) come quello vero. ── */
        var mgRuns = [], epRuns = [], dxRuns = [], dxVoice = null, dxWatching = false;
        var ogVals = null, ogRuns = [], ogRot = { horn: 0, drum: 0, ha: 0, da: 0, last: 0, raf: 0 };
        var ogStill = root.matchMedia ? root.matchMedia('(prefers-reduced-motion: reduce)') : null;
        var LESLIE_KEYS = ['organ.lento', 'organ.fermo', 'organ.veloce'];
        // Mobili delle sorgenti con un'identita' propria (organo: og-*, Mug-73: mg-*): tracce vicine della stessa
        // sorgente in un mobile solo. -> [{first, last}] (strisce estreme, per misurare la targhetta)
        function applyRuns(vis, kind, pre, plateOf, inset) {
            var runs = organRuns(vis.map(function (t) { return sourceOf(state.getPart(t)).kind === kind; }));
            var role = {};
            runs.forEach(function (r) {
                for (var j = 0; j < r.len; j++) role[vis[r.from + j]] = { first: j === 0, last: j === r.len - 1 };
            });
            for (var t = 0; t < 16; t++) {
                var li = strips[t].li, ro = role[t];
                li.classList.toggle(pre + '-run', !!ro);
                li.classList.toggle(pre + '-first', !!(ro && ro.first));
                li.classList.toggle(pre + '-last', !!(ro && ro.last));
                li.classList.toggle(pre + '-solo', !!(ro && ro.first && ro.last));
                plateOf(strips[t]).tabIndex = ro && ro.first ? 0 : -1;
            }
            return runs.map(function (r) { return { first: strips[vis[r.from]], last: strips[vis[r.from + r.len - 1]],
                members: vis.slice(r.from, r.from + r.len), plate: plateOf, inset: inset }; });
        }
        function drawOrganRuns() {
            var shown = [];
            for (var k = 0; k < 16; k++) {
                if (strips[k].li.hidden) continue;
                var pk = state.getPart(k);
                shown.push({ t: k, manual: sourceOf(pk).kind === 'organ' ? pk.destination.channel | 0 : null });
            }
            var vis = stripOrder(shown);
            // solo CSS `order`: i nodi non si spostano (un fader sotto il dito e il focus restano dove sono)
            vis.forEach(function (t, pos) {
                var o = String(pos + 1);
                if (strips[t].li.style.order !== o) strips[t].li.style.order = o;
            });
            addLi.style.order = '99';
            var wasOrgan = strips.map(function (r) { return r.li.classList.contains('og-run'); });
            ogRuns = applyRuns(vis, 'organ', 'og', function (r) { return r.ogPlate; }, 12);
            mgRuns = applyRuns(vis, 'mug73', 'mg', function (r) { return r.mgPlate; }, 24);   // dentro i due fianchi
            epRuns = applyRuns(vis, 'epiano', 'ep', function (r) { return r.epPlate; }, 12);
            dxRuns = applyRuns(vis, 'dx7', 'dx', function (r) { return r.dxPlate; }, 12);
            paintDx7();
            for (var t = 0; t < 16; t++) {
                var inRun = strips[t].li.classList.contains('og-run');
                if (wasOrgan[t] && !inRun) {                              // uscita dal mobile: torna il nome lungo
                    strips[t].srcKey = '';
                    setText(strips[t].src, sourceOf(state.getPart(t)).label);
                }
                // nel mobile la targhetta dice gia' "Organo": la sorgente nomina solo la tastiera
                if (inRun) {
                    var p = state.getPart(t);
                    var mk = ['live.organo_man_sup', 'live.organo_man_inf', 'live.organo_man_ped'][p && p.destination ? p.destination.channel : -1];
                    if (mk) setText(strips[t].src, tx(mk));
                }
            }
            sizePlates();
            paintOrgan();
            rotorKick();
        }
        // La targhetta va dalla prima all'ultima striscia del mobile (larghezze diverse secondo lo schermo).
        function sizePlates() {
            ogRuns.concat(mgRuns, epRuns, dxRuns).forEach(function (r) {
                var a = r.first.li.getBoundingClientRect(), b = r.last.li.getBoundingClientRect();
                if (!a.width) return;                       // vista nascosta: si misura quando torna
                var w = Math.round(b.right - a.left - r.inset) + 'px', pl = r.plate(r.first);
                if (pl.style.width !== w) pl.style.width = w;
            });
        }
        if (root.addEventListener) root.addEventListener('resize', function () { if (visible()) sizePlates(); });
        function paintOrgan() {
            if (!ogVals) return;
            for (var t = 0; t < 16; t++) {
                var r = strips[t];
                if (!r.li.classList.contains('og-run')) continue;
                var part = state.getPart(t), manual = ['upper', 'lower', 'pedal'][part && part.destination ? part.destination.channel : -1];
                r.ogBars.forEach(function (bar, i) {
                    var v = manual ? ogVals[manual + '.' + i] || 0 : 0;
                    var f = (v / 8).toFixed(3);
                    if (bar.style.getPropertyValue('--v') !== f) bar.style.setProperty('--v', f);
                });
                if (r.li.classList.contains('og-first')) {
                    setText(r.ogState, tx(LESLIE_KEYS[ogVals.leslie] || LESLIE_KEYS[0]));
                    r.ogPlate.setAttribute('data-leslie', String(ogVals.leslie));
                    r.ogPlate.setAttribute('aria-label', tx('organ.console') + ' · Leslie ' + r.ogState.textContent);
                }
            }
        }
        function rotorKick() {
            if (ogRot.raf || !ogRuns.length || !visible() || !root.requestAnimationFrame || (ogStill && ogStill.matches)) return;
            ogRot.raf = root.requestAnimationFrame(rotorFrame);
        }
        function rotorFrame(ts) {
            ogRot.raf = 0;
            if (!ogRuns.length || !visible()) { ogRot.last = 0; return; }
            var dt = ogRot.last ? Math.min(0.1, (ts - ogRot.last) / 1000) : 0;
            ogRot.last = ts;
            var n = rotorStep(ogRot, ogVals ? ogVals.leslie : 0, OG.setupValues ? OG.setupValues() : null, dt);
            ogRot.horn = n.horn; ogRot.drum = n.drum; ogRot.ha = n.ha; ogRot.da = n.da;
            var fast = n.horn > 200;
            ogRuns.forEach(function (r) {
                var s = r.first;
                if (s.horn) s.horn.setAttribute('transform', 'rotate(' + n.ha.toFixed(1) + ' 20 20)');
                if (s.drum) s.drum.setAttribute('transform', 'rotate(' + n.da.toFixed(1) + ' 20 20)');
                s.ogPlate.classList.toggle('is-whirl', fast);
            });
            if (n.still) { ogRot.last = 0; return; }          // fermo: riparte al prossimo cambio del Leslie
            rotorKick();
        }
        /* Oscilloscopio di Mug-73: ogni nota suonata nella traccia accende la traccia ambra, che si spegne in ~0,6 s.
         * Un mobile mostra la traccia piu' viva tra le sue. Fermo (e niente rAF) quando tutto tace. */
        var scope = { raf: 0, last: 0, phase: 0 };
        function scopeHit(t) {
            strips[t].env = 1;
            if (!scope.raf && root.requestAnimationFrame && !(ogStill && ogStill.matches)) scope.raf = root.requestAnimationFrame(scopeFrame);
            else if (ogStill && ogStill.matches) paintScopes(0);
        }
        function scopeFrame(ts) {
            scope.raf = 0;
            var dt = scope.last ? Math.min(0.1, (ts - scope.last) / 1000) : 0;
            scope.last = ts;
            scope.phase = (scope.phase + dt * 1.7) % 1;
            var alive = false;
            for (var t = 0; t < 16; t++) {
                var r = strips[t];
                if (r.env > 0) { r.env = r.env * Math.exp(-dt / 0.22); if (r.env < 0.02) r.env = 0; else alive = true; }
            }
            paintScopes(scope.phase);
            if (alive && visible()) scope.raf = root.requestAnimationFrame(scopeFrame);
            else scope.last = 0;
        }
        function paintScopes(phase) {
            mgRuns.forEach(function (run) {
                var env = 0;
                run.members.forEach(function (t) { if (strips[t].env > env) env = strips[t].env; });
                var tr = run.first.trace;
                if (tr) tr.setAttribute('d', scopePath(env, phase));
                run.first.mgPlate.classList.toggle('is-live', env > 0.05);
            });
            epRuns.forEach(function (run) {                       // spia del piano elettrico: piena con la nota, poi cala
                var env = 0;
                run.members.forEach(function (t) { if (strips[t].env > env) env = strips[t].env; });
                var pl = run.first.epPlate, g = env.toFixed(2);
                if (pl.style.getPropertyValue('--glow') !== g) pl.style.setProperty('--glow', g);
            });
            dxRuns.forEach(function (run) {                       // LED del DX7: piu' acceso con la nota, poi cala
                var env = 0;
                run.members.forEach(function (t) { if (strips[t].env > env) env = strips[t].env; });
                var pl = run.first.dxPlate, g = env.toFixed(2);
                if (pl.style.getPropertyValue('--glow') !== g) pl.style.setProperty('--glow', g);
            });
        }
        // Voce del DX7 (una sola per tutto il sistema) sulla targhetta: seguita da quando c'e' una traccia DX7.
        function paintDx7() {
            if (!dxRuns.length) return;
            var DX = MS.dx7Panel;
            if (!dxWatching && DX && DX.watchVoice) {
                dxWatching = true;
                DX.watchVoice(api, function (v) { dxVoice = v; paintDx7(); });
            }
            dxRuns.forEach(function (run) {
                var r = run.first, num = dxVoice ? dxVoice.num : '--', name = dxVoice ? dxVoice.name : '';
                setText(r.dxLed, num);
                setText(r.dxLcd, name);
                var lbl = 'DX7' + (dxVoice ? ' · ' + num + ' ' + name : '');
                if (r.dxPlate.getAttribute('aria-label') !== lbl) r.dxPlate.setAttribute('aria-label', lbl);
            });
        }

        if (OG.watch) OG.watch(function (v) { ogVals = v; if (visible()) { paintOrgan(); rotorKick(); } });

        // Console dell'organo in fondo alla vista: si vede quando la parte selezionata suona l'organo. Resta montata
        // finche' c'e' una traccia organo (e' lei a leggere i valori che il mobile nel mixer disegna).
        var organSec = $('lv-organ'), organHost = $('lv-organ-host'), organUi = null;
        function isOrganTrack(daw, k) { return trackActive(daw, k) && sourceOf(state.getPart(k)).kind === 'organ'; }
        function drawOrgan(daw) {
            var OP = MS.organPanel;
            if (!OP || !OP.mountConsole || !organSec || !organHost) return;
            var any = false;
            for (var k = 0; k < 16 && !any; k++) any = isOrganTrack(daw, k);
            var show = any && isOrganTrack(daw, selected) && !(audio && audio.selected() !== null);
            if (organSec.hidden === show) organSec.hidden = !show;
            if (any && !organUi) {
                organUi = OP.mountConsole(organHost, { api: api, state: state, createKnob: pp.createKnob, createCoalescer: pp.createCoalescer,
                    say: mixSay, errorText: pp.errorText });
            } else if (!any && organUi) {
                organUi.destroy();
                organUi = null;
                organHost.textContent = '';
            }
        }

        // Il pannello del piano elettrico (epiano_panel.js) sta solo nella scheda Sound del pannello della parte.
        function isEpianoTrack(daw, k) { return trackActive(daw, k) && sourceOf(state.getPart(k)).kind === 'epiano'; }
        function isDx7Track(daw, k) { return trackActive(daw, k) && sourceOf(state.getPart(k)).kind === 'dx7'; }
        // Pannello di Mug-73 in fondo alla vista (stessa pagina del pannello a tutto schermo, /mug73/panel?embed=1):
        // linguette qui, moduli e scala adatta al dito dentro (mug73_embed.js). L'iframe prende l'altezza del contenuto:
        // si scorre la vista, non il pannello.
        var mugSec = $('lv-mug73'), mugHost = $('lv-mug73-host'), mugFrame = null;
        var mugTab = mug73Tab(state.getPref('mug73Tab', 'osc'));
        function mugView() { return Math.max(400, (root.innerHeight || 800) - 140); }
        function mugPost(msg) {
            if (mugFrame && mugFrame.contentWindow) mugFrame.contentWindow.postMessage(msg, root.location.origin);
        }
        function paintMugTabs() {
            if (!mugSec) return;
            mugSec.querySelectorAll('.lv-mug73-tab').forEach(function (b) {
                var on = b.getAttribute('data-tab') === mugTab;
                b.setAttribute('aria-selected', on ? 'true' : 'false');
                b.tabIndex = on ? 0 : -1;
            });
        }
        function drawMug73(daw) {
            if (!mugSec || !mugHost) return;
            var kinds = [];
            for (var k = 0; k < 16; k++) kinds.push(trackActive(daw, k) ? sourceOf(state.getPart(k)).kind : null);
            var st = mug73Section(kinds, selected, !!(audio && audio.selected() !== null));
            if (mugSec.hidden === st.show) mugSec.hidden = !st.show;
            if (st.mount && !mugFrame) {
                mugFrame = root.document.createElement('iframe');
                mugFrame.className = 'lv-mug73-frame';
                mugFrame.title = tx('part_panel.pannello_di_mug_73');
                mugFrame.setAttribute('scrolling', 'no');
                mugFrame.src = '/mug73/panel?embed=1&tab=' + mugTab + '&vh=' + mugView();
                mugHost.appendChild(mugFrame);
            } else if (!st.mount && mugFrame) {          // niente socket e disegni inutili senza tracce Mug-73
                mugFrame.remove();
                mugFrame = null;
            }
        }
        if (mugSec) {
            paintMugTabs();
            mugSec.querySelector('.lv-mug73-tabs').addEventListener('click', function (e) {
                var b = e.target.closest ? e.target.closest('.lv-mug73-tab') : null;
                if (!b) return;
                mugTab = mug73Tab(b.getAttribute('data-tab'));
                state.setPref('mug73Tab', mugTab);
                paintMugTabs();
                mugPost({ mug73Tab: mugTab });
                if (mugSec.getBoundingClientRect().top < 0 && mugSec.scrollIntoView) mugSec.scrollIntoView({ block: 'start' });
            });
            mugSec.querySelector('.lv-mug73-tabs').addEventListener('keydown', function (e) {
                if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
                var i = MUG73_TABS.indexOf(mugTab) + (e.key === 'ArrowRight' ? 1 : -1);
                var b = mugSec.querySelector('.lv-mug73-tab[data-tab="' + MUG73_TABS[(i + 4) % 4] + '"]');
                e.preventDefault();
                if (b) { b.focus(); b.click(); }
            });
            $('lv-mug73-full').addEventListener('click', function () { if (pp.openMug73Panel) pp.openMug73Panel(null, { full: true }); });
            // MIDI learn (cc_learn.js): pulsanti e fumetto qui, i comandi dentro la pagina (mug73_embed.js li contorna
            // e dice quale si e' toccato). Le assegnazioni sono di MatSynth: la tastiera e' collegata al Pi.
            var mugNames = {}, mugSwitches = {}, mugLearnState = null;
            var mugLearn = MS.ccLearn ? MS.ccLearn.mount({ api: api, inst: 'mug73', host: mugSec.querySelector('.lv-mug73-card'),
                bar: mugSec.querySelector('.lv-mug73-head'), label: function (t) { return mugNames[t] || t; },
                switches: mugSwitches, say: mixSay, errorText: pp.errorText,
                onState: function (st) { mugLearnState = st; mugPost({ mug73Learn: st }); } }) : null;
            root.addEventListener('message', function (e) {
                if (!mugFrame || e.source !== mugFrame.contentWindow || e.origin !== root.location.origin) return;
                var d = e.data || {};
                if (d.mug73LearnHello && mugLearnState) mugPost({ mug73Learn: mugLearnState });
                if (mugLearn && typeof d.mug73LearnOn === 'boolean') mugLearn.setOn(d.mug73LearnOn);
                if (mugLearn && typeof d.mug73LearnSel === 'string') {
                    if (typeof d.name === 'string') mugNames[d.mug73LearnSel] = d.name;
                    if (d.sw) mugSwitches[d.mug73LearnSel] = true;
                    mugLearn.select(d.mug73LearnSel);
                }
                if (typeof d.mug73Height === 'number' && d.mug73Height > 0) mugFrame.style.height = Math.ceil(d.mug73Height) + 'px';
                if (d.mug73Saved && pp.mug73 && pp.mug73.load) pp.mug73.load(true);   // il preset salvato compare nell'elenco
            });
            var mugRz = 0;
            root.addEventListener('resize', function () {
                clearTimeout(mugRz);
                mugRz = setTimeout(function () { mugPost({ mug73View: mugView() }); }, 200);
            });
        }

        function drawParts() {
            var partsState = state.get('parts');
            var conflicts = partsState && partsState.conflicts ? partsState.conflicts : [];
            var inst = pp.instruments.loaded ? pp.instruments.list : null;
            var daw = state.get('daw');
            if (!trackActive(daw, selected)) { selected = firstActive(daw); state.setPref('livePart', selected); panel.setPart(selected); }   // la parte tolta non resta selezionata
            addLi.hidden = activeCount(daw) >= 16;
            addBtn.disabled = addBusy || !!(state.get('transport') || {}).is_recording;
            var audioSel = !!(audio && audio.selected() !== null);
            var none = activeCount(daw) === 0;
            if (removeBtn) removeBtn.disabled = removeBusy || !audioSel && none || !!(state.get('transport') || {}).is_recording;
            // Nessuna traccia MIDI (progetto nuovo): niente pannello di una parte che non c'e', solo l'invito ad aggiungerla.
            $('lv-part-panel').hidden = audioSel || none;
            $('lv-no-tracks').hidden = audioSel || !none;
            for (var k = 0; k < 16; k++) {
                var active = trackActive(daw, k);
                strips[k].li.hidden = !active;
                if (!active) continue;
                var part = state.getPart(k);
                var info = partRowInfo(part, k, pp, inst, pp.runtimeFor(k), conflicts);
                var r = strips[k];
                setText(r.name, info.name);
                r.flag.hidden = info.warn === 0;
                // batteria MatSynth: la striscia prende i colori del kit (live.css, come nel pannello di Suona)
                if (r.li.getAttribute('data-kit') !== info.kit) { if (info.kit) r.li.setAttribute('data-kit', info.kit); else r.li.removeAttribute('data-kit'); }
                var on = k === selected && !(audio && audio.selected() !== null);
                if (r.sel.getAttribute('aria-pressed') !== (on ? 'true' : 'false')) {
                    setPressed(r.sel, on);
                    r.li.classList.toggle('is-selected', on);
                    if (on) r.sel.setAttribute('aria-current', 'true'); else r.sel.removeAttribute('aria-current');
                }
                var so = sourceOf(part);
                var sk = so.kind + '|' + so.label + (r.li.classList.contains('og-run') ? '|og' : '');
                if (sk !== r.srcKey) {
                    r.srcKey = sk;
                    r.src.textContent = so.label;
                    r.src.setAttribute('data-src', so.kind);
                    r.src.setAttribute('aria-label', tx('live.parte') + (k + 1) + tx('live.suona_con') + so.label + '. ' + tx('ipk.tocca_per_scegliere'));
                    r.src.title = tx('live.suona_con_2') + (so.kind === 'pi' ? tx('live.il_pi_fluidsynth') : so.label) + '. ' + tx('ipk.tocca_per_scegliere');
                }
                r.src.disabled = !part || !!srcBusy[k];
                var dev = pp.isExternal(part) ? pp.devices.get(part.destination.device_alias) : null;
                var okCC = part ? pp.allowedControls(part, dev) : [];
                var allowed = okCC.indexOf(7) >= 0;
                var linked = so.kind === 'organ' && volumeSiblings(k).length > 0;
                if (r.li.classList.contains('is-vol-linked') !== linked) {
                    r.li.classList.toggle('is-vol-linked', linked);
                    r.val.title = linked ? tx('live.organo_volume_unico') : '';
                }
                // durante il trascinamento comanda il dito, anche sui fader collegati
                var dragging = faderDrag === k || (faderDrag >= 0 && linked && volumeSiblings(faderDrag).indexOf(k) >= 0);
                if (!dragging) showFader(r, part && part.cc && part.cc[7] !== undefined ? part.cc[7] : 100, allowed);
                r.pan.setEnabled(okCC.indexOf(10) >= 0);
                if (!panDrag[k]) r.pan.set(part && part.cc && part.cc[10] !== undefined ? part.cc[10] : 64);
                var muted = dawFlag(daw, 'muted', k);
                setPressed(r.mute, muted);
                setPressed(r.solo, dawFlag(daw, 'solo', k));
                setPressed(r.arm, dawFlag(daw, 'armed', k));
                if (r.li.classList.contains('is-muted') !== muted) r.li.classList.toggle('is-muted', muted);
            }
            drawOrgan(daw);
            drawMug73(daw);
            drawOrganRuns();
            if (audio) audio.draw();
            if (MS.studio && MS.studio.renderTransport) MS.studio.renderTransport();   // "Rec P#" della barra in alto
        }

        /* Volume dalle strip: stesso invio coalescato del pannello (max 1 ogni 40 ms + valore finale). */
        var ccCoal = pp.createCoalescer(function (key, v, meta) {
            state.updatePartCC(meta.part, meta.cc, v, { origin: 'lv-strip' });
            api.command('cc_update', { chan: meta.part, cc: meta.cc, val: v }, { method: 'GET', url: '/cc/' + meta.part + '/' + meta.cc + '/' + v }).then(function (res) {
                if (!res.ok) mixSay((meta.cc === 10 ? tx('live.pan_parte') : tx('live.volume_parte')) + (meta.part + 1) + ': ' + pp.errorText(res), 'error');
            });
        }, pp.THROTTLE_MS);
        // Parti che hanno lo stesso volume di `t`: l'organo ha un solo pedale d'espressione per le tre tastiere
        // (il server copia il valore anche su di loro, router.set_shared_cc).
        function volumeSiblings(t) {
            if (sourceOf(state.getPart(t)).kind !== 'organ') return [];
            var daw = state.get('daw'), out = [];
            for (var k = 0; k < 16; k++) if (k !== t && trackActive(daw, k) && sourceOf(state.getPart(k)).kind === 'organ') out.push(k);
            return out;
        }
        function setFader(t, v, final) {
            showFader(strips[t], v, true);
            volumeSiblings(t).forEach(function (k) { showFader(strips[k], v, true); });
            ccCoal.push(String(t), v, { part: t, cc: 7 }, !!final);
        }
        function faderEnabled(r) { return r.fader.getAttribute('aria-disabled') !== 'true'; }
        function stripOf(node) { var li = node.closest ? node.closest('.lv-strip') : null; return li ? parseInt(li.getAttribute('data-part'), 10) : -1; }
        function grabFader(pt) {
            var f = pt.target.closest('.lv-fader'), t = stripOf(f);
            faderDrag = t;
            if (f.setPointerCapture) { try { f.setPointerCapture(pt.pointerId); } catch (err) { /* puntatore gia' rilasciato */ } }
            setFader(t, faderValue(pt.clientY, f.getBoundingClientRect()), false);
        }
        // Al dito: in verticale il fader parte subito, in orizzontale scorrono le strisce (touch_gesture.js).
        var faderTouch = touchGate(stripList, grabFader);
        stripList.addEventListener('pointerdown', function (e) {
            var f = e.target.closest ? e.target.closest('.lv-fader') : null;
            if (!f || f.closest('.lv-strip-au')) return;
            var t = stripOf(f);
            if (!faderEnabled(strips[t])) { mixSay(tx('live.questo_strumento_non_dichiara_il'), 'warn'); return; }
            e.preventDefault();
            if (faderTouch && e.pointerType === 'touch') { faderTouch.down(e); return; }
            grabFader(e);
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
            if (!f || f.closest('.lv-strip-au')) return;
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

        /* Strumento della traccia: il tocco sulla pillola apre la griglia degli strumenti (instrument_picker.js). L'ultimo
         * suono interno si ricorda per parte (preferenze), cosi' tornando al Pi la parte riprende il suono che aveva. */

        function pickSource(t) {
            var IP = MS.instrumentPicker;
            if (!IP || !state.getPart(t) || IP.isBusy(t)) return;
            IP.open({ t: t, anchor: strips[t].src, api: api, state: state, pp: pp, say: mixSay,
                onBusy: function (k, on) { srcBusy[k] = on; if (strips[k]) strips[k].src.disabled = on; } });
        }


        /* Spia d'ingresso: `input_activity` (router, max ~10 Hz) accende la spia per 150 ms. Niente animazioni. */
        if (api.on) api.on('input_activity', function (d) {
            if (!visible() || !d || !Array.isArray(d.parts)) return;
            d.parts.forEach(function (t) {
                var r = strips[t];
                if (!r) return;
                if (r.li.classList.contains('mg-run') || r.li.classList.contains('ep-run') || r.li.classList.contains('dx-run')) scopeHit(t);
                r.led.classList.add('is-on');
                root.clearTimeout(r.ledTimer);
                r.ledTimer = root.setTimeout(function () { r.led.classList.remove('is-on'); }, 150);
            });
        });

        var panel = pp.mount($('lv-part-panel'), { partId: selected, browserHost: $('lv-browser-host') });

        // Tracce audio (live_audio.js): strisce dopo le parti MIDI e, quando una e' selezionata, il loro pannello al
        // posto di quello del suono. Il browser dei suoni si nasconde: non cambierebbe niente della traccia audio.
        var audio = root.MatSynth.liveAudio.mount({
            list: stripList, host: $('lv-audio-panel'), say: mixSay,
            beat: function () {
                var d = state.get('daw') || {}, sec = state.clockNow ? state.clockNow() : d.timeline_position || 0;
                return Math.round(root.MatSynth.tempoMap.of(d).s2b(sec) * 1000) / 1000;          // con la tempo map
            },
            onSelect: function (slot) {
                root.MatSynth.liveAudioSelected = slot;                 // il Rec della barra arma questa traccia
                $('lv-detail-title').textContent = slot !== null ? tx('audio.traccia_audio') : tx('live.parte_selezionata');
                $('lv-root').classList.toggle('is-audio-selected', slot !== null);
                drawParts();
            }
        });

        // Aggiungi / togli traccia (le stesse rotte di Studio: una sola operazione annullabile con Annulla).
        var removeBtn = $('lv-remove');
        var removeBusy = false;
        function addTrack() {
            if (addBusy) return;
            addBusy = true; drawParts();
            api.request('POST', '/api/daw/track/add', {}).then(function (r) {
                addBusy = false;
                if (!r.ok) { mixSay(r.error && r.error.code === 'TRACK_LIMIT' ? tx('live.al_massimo_16_tracce') : ((r.error && r.error.message) || tx('live.operazione_non_riuscita')), 'error'); drawParts(); return; }
                var ch = r.body.channel;
                var p = r.body.part || {};
                var inCh = p.input && Number.isInteger(p.input.channel) ? String(p.input.channel + 1) : tx('live.tutti');
                mixSay(tx('live.traccia_aggiunta_canali', { n: ch + 1, i: inCh, o: p.destination ? (p.destination.channel | 0) + 1 : '?' }));
                refreshDaw().then(function () { selectPart(ch); });     // prima lo stato con la traccia attiva, poi la selezione
                root.setTimeout(function () { try { stripList.lastElementChild.scrollIntoView({ inline: 'end', block: 'nearest' }); } catch (e) { /* ignore */ } }, 80);
            });
        }
        // "+ Aggiungi traccia": MIDI o audio. Le tracce audio vivono in Studio.
        function askNewTrack() {
            var daw = state.get('daw') || {};
            var au = daw.audio;
            root.MatSynth.studioAudio.chooseKind(function (kind) {
                if (kind === 'midi') { addTrack(); return; }
                api.request('POST', '/api/audio_tracks', {}).then(function (r) {
                    if (!r.ok) { mixSay((r.error && r.error.message) || tx('live.operazione_non_riuscita'), 'error'); return; }
                    refreshDaw().then(function () { audio.select(r.body.id); });
                });
            }, { midi: activeCount(daw) < 16, audio: !au || au.tracks.length < au.max });
        }
        function removeTrack() {
            if (audio.selected() !== null) { audio.remove(); return; }
            var daw = state.get('daw') || {};
            var t = selected;
            if (removeBusy || !trackActive(daw, t)) return;
            if (dawFlag(daw, 'has_data', t) && !root.confirm(tx('live.eliminare_la_traccia_n_e_le_sue', { n: t + 1, name: pp.soundTitle(state.getPart(t), pp.instruments.loaded ? pp.instruments.list : null).name }))) return;
            removeBusy = true; drawParts();
            api.request('POST', '/api/daw/track/' + t + '/remove', {}).then(function (r) {
                removeBusy = false;
                if (!r.ok) { mixSay((r.error && r.error.message) || tx('live.operazione_non_riuscita'), 'error'); drawParts(); return; }
                mixSay(tx('live.traccia_eliminata_annullabile'));
                refreshDaw();
            });
        }
        if (removeBtn) removeBtn.addEventListener('click', removeTrack);

        function selectPart(id) {
            if (!Number.isInteger(id) || id < 0 || id > 15) return;
            if (audio.selected() !== null) audio.select(null);
            selected = id;
            state.setPref('livePart', id);       // la selezione sopravvive a orientamento, cambio vista e ricarica
            panel.setPart(id);
            drawParts();
        }
        stripList.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('button[data-act]') : null;
            if (!b) return;
            var act = b.getAttribute('data-act');
            if (act === 'add') { askNewTrack(); return; }
            var t = stripOf(b);
            if (act === 'select') { selectPart(t); return; }
            if (act === 'source') { pickSource(t); return; }
            // la targhetta porta al pannello in fondo alla vista: prima si seleziona una traccia Mug-73
            if (act === 'mug73') {
                if (sourceOf(state.getPart(selected)).kind !== 'mug73' || (audio && audio.selected() !== null)) selectPart(t);
                if (pp.openMug73Panel) pp.openMug73Panel();
                return;
            }
            // il listello porta al pannello del piano elettrico, nella scheda Sound della parte
            if (act === 'epiano' || act === 'dx7') {                // anche il pannello del DX7 sta nella scheda Sound
                if (!(act === 'dx7' ? isDx7Track : isEpianoTrack)(state.get('daw'), selected) || (audio && audio.selected() !== null)) selectPart(t);
                var ppEl = $('lv-part-panel');
                if (ppEl && ppEl.scrollIntoView) ppEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
                return;
            }
            // la targhetta porta alla console: prima si seleziona una traccia dell'organo, cosi' la console e' in pagina
            if (act === 'organ' && !isOrganTrack(state.get('daw'), selected)) selectPart(t);
            if (act === 'organ') { if (MS.organPanel && MS.organPanel.openConsole) MS.organPanel.openConsole({ partId: t, api: api, state: state, createKnob: pp.createKnob, createCoalescer: pp.createCoalescer, say: mixSay, errorText: pp.errorText }); return; }
            if (act === 'mute' || act === 'solo' || act === 'arm') {
                var tr = state.get('transport') || {};
                if (act === 'arm' && tr.is_recording) { mixSay(tx('live.ferma_la_registrazione_prima_di'), 'warn'); return; }
                sendFlag(t, act, b.getAttribute('aria-pressed') !== 'true');
            }
        });

        /* ── Master interno (F5): strip con tre fader verticali (Volume, Reverb, Chorus) ──
         * Stesso componente fader delle parti, con scala propria (MASTER[].min/max/step); invio coalescato invariato. */
        var masterHost = $('lv-master-rows');
        var masterStatus = $('lv-master-status');
        var masterEls = {};
        var masterTimer = null;
        var masterDrag = null;                    // chiave dell'effetto sotto il dito
        function masterSay(msg, kind) {
            masterStatus.setAttribute('data-kind', kind || 'info');
            masterStatus.textContent = msg ? (kind === 'error' ? tx('live.errore') : kind === 'warn' ? tx('live.attenzione') : '') + msg : '';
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
                'aria-label': d.label + tx('live.fluidsynth') }, [h('span', { class: 'lv-fader-track' }, [fill]), h('span', { class: 'lv-fader-thumb' })]);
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
            m.val.title = known === false ? tx('live.valore_non_letto_dal_server') : '';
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
        function grabMaster(pt) {
            var f = pt.target.closest('.lv-fader'), key = f.getAttribute('data-eff');
            masterDrag = key;
            if (f.setPointerCapture) { try { f.setPointerCapture(pt.pointerId); } catch (err) { /* puntatore gia' rilasciato */ } }
            setMaster(key, masterFromFraction(masterEls[key].def, faderFraction(pt.clientY, f.getBoundingClientRect())), false);
        }
        var masterTouch = touchGate(masterHost, grabMaster);
        masterHost.addEventListener('pointerdown', function (e) {
            var f = e.target.closest ? e.target.closest('.lv-fader') : null;
            if (!f) return;
            e.preventDefault();
            if (masterTouch && e.pointerType === 'touch') { masterTouch.down(e); return; }
            grabMaster(e);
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

        /* ── Volume generale (stadio Master di matfx, master_link.py) ──
         * Tutto cio' che esce su 1-2 passa da qui: volume in dB e limitatore. Spento non costa nulla al Pi (le sorgenti vanno
         * dritte alle uscite). Il fader manda il valore mentre si trascina (save:false, solo un datagramma a matfx) e lo salva
         * al rilascio. I livelli si chiedono solo con la vista visibile, la pagina in primo piano e il Master acceso. */
        var outEl = $('lv-out');
        var out = { m: { on: false, db: 0, limit: true }, available: true, busy: false, drag: false, poll: null, asking: false,
                    hold: [{ v: METER_FLOOR, t: 0 }, { v: METER_FLOOR, t: 0 }], clipT: 0, lastTap: 0 };
        var outFader = $('lv-out-fader'), outVal = $('lv-out-val'), outPwr = $('lv-out-pwr'), outLim = $('lv-out-lim'), outGr = $('lv-out-gr');
        var outMeters = [$('lv-out-ml'), $('lv-out-mr')];
        var outCoal = pp.createCoalescer(function (_key, db, meta) {
            api.request('POST', '/api/master', { db: db, save: !!(meta && meta.final) }).then(function (r) {
                if (!r.ok) masterSay(pp.errorText(r), 'error');
            });
        }, pp.THROTTLE_MS);
        function drawOut() {
            if (!outEl) return;
            var m = out.m;
            outEl.setAttribute('data-on', m.on ? 'true' : 'false');
            outEl.classList.toggle('is-off-line', !out.available);
            outPwr.setAttribute('aria-pressed', m.on ? 'true' : 'false');
            outLim.setAttribute('aria-pressed', m.limit ? 'true' : 'false');
            outFader.setAttribute('aria-disabled', m.on ? 'false' : 'true');
            if (!out.drag) {
                outFader.style.setProperty('--v', masterFraction(OUT_DEF, m.db).toFixed(3));
                outFader.setAttribute('aria-valuenow', String(m.db));
                outFader.setAttribute('aria-valuetext', outText(m.db));
            }
            setText(outVal, outText(m.db));
            outEl.style.setProperty('--boost', Math.max(0, Math.min(1, m.db / OUT_DEF.max)).toFixed(3));   // bagliore col volume alto
            if (!m.on) { showMeter([METER_FLOOR, METER_FLOOR], 0); }
            outPoll();
        }
        function showMeter(peaks, gr) {
            var now = Date.now();
            peaks.forEach(function (db, i) {
                var el = outMeters[i];
                if (!el) return;
                var hd = out.hold[i];
                if (db >= hd.v || now - hd.t > 1500) { hd.v = db; hd.t = now; }
                el.style.setProperty('--m', meterFraction(db).toFixed(3));
                el.style.setProperty('--h', meterFraction(hd.v).toFixed(3));
                if (db > -0.3) out.clipT = now;
            });
            outEl.classList.toggle('is-clip', now - out.clipT < 1500);
            var g = grText(gr);
            setText(outGr, g);
            outLim.classList.toggle('is-working', !!g);
            outLim.style.setProperty('--gr', Math.max(0, Math.min(1, -(Number(gr) || 0) / 12)).toFixed(3));
        }
        // Una richiesta alla volta, la prossima 250 ms dopo la risposta: il Pi lento non accumula richieste.
        function outWanted() { return !!(outEl && out.m.on && out.available && visible() && !doc.hidden); }
        function outPoll() {
            if (outWanted()) { if (!out.poll && !out.asking) out.poll = root.setTimeout(askMeter, 0); }
            else if (out.poll) { root.clearTimeout(out.poll); out.poll = null; showMeter([METER_FLOOR, METER_FLOOR], 0); }
        }
        function askMeter() {
            out.poll = null;
            if (!outWanted()) return;
            out.asking = true;
            var next = function () { out.asking = false; if (outWanted() && !out.poll) out.poll = root.setTimeout(askMeter, 250); };
            api.request('GET', '/api/master/meter').then(function (r) {
                var mt = r.ok && r.body ? r.body.meter : null;
                if (mt && mt.on && Array.isArray(mt.peak)) showMeter(mt.peak, mt.gr);
                else showMeter([METER_FLOOR, METER_FLOOR], 0);
                next();
            }, next);
        }
        function outSend(body, undo) {
            if (out.busy) return;
            out.busy = true;
            outEl.classList.add('is-busy');
            api.request('POST', '/api/master', body).then(function (r) {
                out.busy = false;
                outEl.classList.remove('is-busy');
                if (!r.ok) { undo(); masterSay(pp.errorText(r), 'error'); drawOut(); return; }
                if (r.body && r.body.master) out.m = r.body.master;
                if (r.body && r.body.available === false) { out.available = false; masterSay(r.body.message || tx('live.out_non_disponibile'), 'warn'); }
                else if ('on' in body) masterSay(tx(out.m.on ? 'live.out_acceso' : 'live.out_spento_msg'));
                drawOut();
            });
        }
        function setOutDb(db, final) {
            out.m.db = db;
            outFader.style.setProperty('--v', masterFraction(OUT_DEF, db).toFixed(3));
            outFader.setAttribute('aria-valuenow', String(db));
            outFader.setAttribute('aria-valuetext', outText(db));
            setText(outVal, outText(db));
            outEl.style.setProperty('--boost', Math.max(0, Math.min(1, db / OUT_DEF.max)).toFixed(3));
            outCoal.push('db', db, { final: !!final }, !!final);
        }
        function outGrab(pt) {
            if (!out.m.on) { masterSay(tx('live.out_prima_accendi'), 'warn'); return; }
            out.drag = true;
            if (outFader.setPointerCapture) { try { outFader.setPointerCapture(pt.pointerId); } catch (err) { /* gia' rilasciato */ } }
            var now = Date.now();
            if (now - out.lastTap < 320) { out.lastTap = 0; out.drag = false; setOutDb(0, true); return; }   // doppio tocco: 0 dB
            out.lastTap = now;
            setOutDb(masterFromFraction(OUT_DEF, faderFraction(pt.clientY, outFader.getBoundingClientRect())), false);
        }
        if (outEl) {
            var outTouch = touchGate(outFader, outGrab);
            outFader.addEventListener('pointerdown', function (e) {
                e.preventDefault();
                if (outTouch && e.pointerType === 'touch') { outTouch.down(e); return; }
                outGrab(e);
            });
            outFader.addEventListener('pointermove', function (e) {
                if (!out.drag) return;
                setOutDb(masterFromFraction(OUT_DEF, faderFraction(e.clientY, outFader.getBoundingClientRect())), false);
            });
            var outEnd = function () { if (!out.drag) return; out.drag = false; setOutDb(out.m.db, true); };
            outFader.addEventListener('pointerup', outEnd);
            outFader.addEventListener('pointercancel', outEnd);
            outFader.addEventListener('lostpointercapture', outEnd);
            outFader.addEventListener('keydown', function (e) {
                if (!out.m.on) return;
                var nv = masterKey(OUT_DEF, out.m.db, e.key, e.shiftKey);
                if (nv === null) return;
                e.preventDefault();
                e.stopPropagation();
                setOutDb(nv, true);
            });
            outPwr.addEventListener('click', function () {
                var was = out.m.on;
                out.m.on = !was;
                out.available = true;
                drawOut();
                outSend({ on: !was }, function () { out.m.on = was; });
            });
            outLim.addEventListener('click', function () {
                var was = out.m.limit;
                out.m.limit = !was;
                drawOut();
                outSend({ limit: !was }, function () { out.m.limit = was; });
            });
            doc.addEventListener('visibilitychange', outPoll);
            if (api.on) api.on('master_changed', function (m) { if (m && typeof m === 'object' && !out.drag && !out.busy) { out.m = m; drawOut(); } });
        }
        function loadOut() {
            if (!outEl) return;
            api.request('GET', '/api/master').then(function (r) {
                if (!r.ok || !r.body || !r.body.master) return;
                out.m = r.body.master;
                out.available = r.body.available !== false;
                drawOut();
            });
        }

        /* ── Effetti (EQ e riverbero di matfx, istanze libere) ──
         * Una pastiglia per effetto: nome, chi ci entra, LED acceso. Un tocco apre la sua scheda sotto (una alla volta, per
         * non allargare la strip): manopole, accensione, livelli dei send e preset (fx_card.js). Si creano e collegano nella
         * patchbay (finestra Collegamenti). Senza matfx (JACK spento, non installato) le schede restano spente e dicono perche'. */
        var FX_COLORS = root.MatSynth.fxPedals.COLORS, FX_ICONS = root.MatSynth.fxPedals.ICONS;
        var fxListEl = $('lv-fx-list'), fxCardEl = $('lv-fx-card');
        var fx = { list: [], available: false, open: null, card: null, cardSig: null, labels: {}, active: [], wide: false };

        /* ── Larghezza della strip Master Pi ──
         * La maniglia sul bordo sinistro si trascina (verso sinistra = piu' larga); doppio tocco = stretta/larga; frecce da
         * tastiera. La larghezza resta nelle preferenze. Oltre MASTER_W.cardWide la scheda effetto e' quella grande
         * (manopole piu' grandi, preset a chip); il resto del layout lo fanno le container query di live.css. */
        var masterEl = $('lv-master'), grip = $('lv-master-grip'), wBadge = $('lv-master-wbadge');
        var mw = { w: MASTER_W.min, drag: null, lastTap: 0, badgeTimer: null };
        function masterAvail() { var r = masterEl && masterEl.parentNode; return (r && r.clientWidth) || 99999; }   // nascosta: nessun limite
        function applyMasterW(w, save) {
            if (!masterEl) return;
            mw.w = masterWidth(w, masterAvail());
            masterEl.style.setProperty('--lvm-w', mw.w + 'px');
            grip.setAttribute('aria-valuenow', String(mw.w));
            grip.setAttribute('aria-valuetext', mw.w + ' px');
            if (save) state.setPref('liveMasterW', mw.w);
            fxTier();
        }
        function flashBadge() {
            if (!wBadge) return;
            wBadge.textContent = mw.w + ' px';
            masterEl.classList.add('is-sizing');
            root.clearTimeout(mw.badgeTimer);
            if (!mw.drag) mw.badgeTimer = root.setTimeout(function () { masterEl.classList.remove('is-sizing'); }, 700);
        }
        if (masterEl && grip) {
            grip.setAttribute('aria-valuemin', String(MASTER_W.min));
            grip.setAttribute('aria-valuemax', String(MASTER_W.max));
            grip.addEventListener('pointerdown', function (e) {
                if (e.button !== undefined && e.button !== 0) return;
                e.preventDefault();
                mw.drag = { x: e.clientX, w: masterEl.getBoundingClientRect().width, moved: false };
                if (grip.setPointerCapture) { try { grip.setPointerCapture(e.pointerId); } catch (err) { /* gia' rilasciato */ } }
                masterEl.classList.add('is-resizing');
                flashBadge();
            });
            grip.addEventListener('pointermove', function (e) {
                if (!mw.drag) return;
                var dx = mw.drag.x - e.clientX;
                if (!mw.drag.moved && Math.abs(dx) < 3) return;
                mw.drag.moved = true;
                applyMasterW(mw.drag.w + dx, false);
                flashBadge();
            });
            var endGrip = function (e) {
                if (!mw.drag) return;
                var moved = mw.drag.moved;
                mw.drag = null;
                masterEl.classList.remove('is-resizing');
                if (moved) { applyMasterW(mw.w, true); mw.lastTap = 0; }
                else if (e && e.type === 'pointerup') {
                    var now = Date.now();
                    if (now - mw.lastTap < 350) { mw.lastTap = 0; applyMasterW(masterWidthToggle(mw.w), true); }
                    else mw.lastTap = now;
                }
                flashBadge();
            };
            grip.addEventListener('pointerup', endGrip);
            grip.addEventListener('pointercancel', endGrip);
            grip.addEventListener('lostpointercapture', endGrip);
            grip.addEventListener('keydown', function (e) {
                var nw = masterWidthKey(mw.w, e.key, e.shiftKey);
                if (nw === null) return;
                e.preventDefault();
                e.stopPropagation();
                applyMasterW(nw, true);
                flashBadge();
            });
            if (root.ResizeObserver) new root.ResizeObserver(function () { fxTier(); }).observe(masterEl);
            root.addEventListener('resize', function () { if (!mw.drag) applyMasterW(state.getPref('liveMasterW', MASTER_W.min), false); });
            applyMasterW(state.getPref('liveMasterW', MASTER_W.min), false);
        }
        // Scheda grande o compatta secondo la larghezza vera (sul telefono la strip e' larga quanto lo schermo).
        function fxTier() {
            if (!masterEl) return;
            var w = masterEl.clientWidth;
            if (!w) return;                                   // vista nascosta: si decide quando si vede
            var wide = w >= MASTER_W.cardWide;
            if (wide !== fx.wide) { fx.wide = wide; drawFx(); }
        }
        // Accensione dalla pastiglia, senza aprire la scheda. Se il server dice no si torna indietro.
        function fxPower(i) {
            if (!fx.available) { fxBlocked(); return; }
            var on = !i.on;
            i.on = on;
            drawFx();
            api.request('POST', '/api/fx/' + encodeURIComponent(i.id), { on: on }).then(function (r) {
                if (r.ok) return;
                i.on = !on;
                masterSay(fxName(i, fx.list) + ': ' + pp.errorText(r), 'error');
                drawFx();
            });
        }
        function fxName(inst, list) {
            if (inst.name) return inst.name;
            var same = list.filter(function (i) { return i.type === inst.type; });
            var base = inst.type === 'eq' ? 'EQ' : inst.type === 'rev' ? tx('live.rev_titolo') : root.MatSynth.fxPedals.baseName(inst.type, tx);
            return same.length > 1 ? base + ' ' + inst.id.replace(/^\D+/, '') : base;
        }
        function fxLabelOf(src) { return fx.labels[src] || src; }
        function fxSummary(i) {
            if (i.mode === 'send') {
                var s = Object.keys(i.sends || {}).filter(function (k) { return i.sends[k] > 0; });
                return s.length ? 'send · ' + s.map(function (k) { return fxLabelOf(k) + ' ' + Math.round(i.sends[k] * 100) + '%'; }).join(', ') : tx('live.fx_scollegato');
            }
            return (i.sources || []).length ? i.sources.map(fxLabelOf).join(', ') : tx('live.fx_scollegato');
        }
        function fxBlocked() { masterSay(tx('live.fx_non_disponibile'), 'warn'); }
        function drawFx() {
            if (!fxListEl) return;
            var list = fx.list;
            if (fx.open && !list.some(function (i) { return i.id === fx.open; })) fx.open = null;
            fxListEl.textContent = '';
            var focused = doc.activeElement && fxListEl.contains(doc.activeElement) ? doc.activeElement.getAttribute('data-fx-focus') : null;
            list.forEach(function (i) {
                var open = fx.open === i.id, name = fxName(i, list);
                // Pastiglia: un tocco apre/chiude la scheda; l'interruttore a destra accende/spegne senza aprirla.
                var b = h('button', { type: 'button', class: 'lv-fx-pill', 'aria-expanded': open ? 'true' : 'false', 'data-fx-focus': i.id + ':open',
                    title: name + ' · ' + fxSummary(i) }, [
                    h('span', { class: 'lv-fx-ico', 'aria-hidden': 'true' }, [h('i', { class: 'fas ' + (FX_ICONS[i.type] || 'fa-magic') })]),
                    h('span', { class: 'lv-fx-txt' }, [h('span', { class: 'lv-fx-name', text: name }), h('span', { class: 'lv-fx-sum', text: fxSummary(i) })]),
                    h('i', { class: 'fas fa-chevron-down lv-fx-chev', 'aria-hidden': 'true' })]);
                b.addEventListener('click', function () { fx.open = open ? null : i.id; drawFx(); });
                var pw = h('button', { type: 'button', class: 'lv-fx-pwr', 'aria-pressed': i.on ? 'true' : 'false', 'data-fx-focus': i.id + ':pwr',
                    'aria-label': tx('live.fx_accendi', { nome: name }), title: tx('live.fx_accendi', { nome: name }) },
                    [h('span', { class: 'lv-fx-led', 'aria-hidden': 'true' }), h('i', { class: 'fas fa-power-off', 'aria-hidden': 'true' })]);
                pw.addEventListener('click', function () { fxPower(i); });
                var unit = h('div', { class: 'lv-fx-unit' + (i.on ? ' is-on' : '') + (open ? ' is-open' : '') + (fx.available ? '' : ' is-off-line') }, [b, pw]);
                unit.style.setProperty('--fc', FX_COLORS[i.type] || '#8892a6');
                fxListEl.appendChild(unit);
            });
            var link = h('button', { type: 'button', class: 'lv-fx-link', 'data-fx-focus': 'link' }, [h('i', { class: 'fas fa-project-diagram', 'aria-hidden': 'true' }), ' ' + tx(list.length ? 'live.fx_collega' : 'live.fx_aggiungi')]);
            link.addEventListener('click', function () { if (MS.shell && MS.shell.openPanel) MS.shell.openPanel('routing'); });
            fxListEl.appendChild(link);
            if (focused) { var back = fxListEl.querySelector('[data-fx-focus="' + focused + '"]'); if (back) back.focus(); }   // il ridisegno non perde il fuoco

            var inst = list.filter(function (i) { return i.id === fx.open; })[0];
            fxCardEl.style.setProperty('--fc', inst ? FX_COLORS[inst.type] || '#8892a6' : 'transparent');
            var sig = inst ? inst.id + '|' + fxName(inst, list) + '|' + (fx.wide ? 'w' : 'c') : null;
            if (sig !== fx.cardSig) {
                if (fx.card && fx.card.destroy) fx.card.destroy();
                fx.card = null;
                fx.cardSig = null;
                fxCardEl.textContent = '';
                if (inst) {
                    fx.card = root.MatSynth.fxCard.create({ inst: inst, title: fxName(inst, list), api: api, say: masterSay, onBlocked: fxBlocked,
                        errorText: pp.errorText, presets: true, sourceLabel: fxLabelOf, compact: !fx.wide,
                        modeSwitch: true, sendSources: function () { return fx.active.slice(); },
                        onToggle: function (on) { inst.on = on; drawFx(); } });
                    fxCardEl.appendChild(fx.card.el);
                }
                fx.cardSig = sig;                          // solo a scheda creata: un errore non deve bloccare la riapertura
            }
            if (fx.card && inst) fx.card.update(inst, fx.available);
        }
        function loadFx() {
            api.request('GET', '/api/fx').then(function (r) {
                var b = r.ok && r.body && typeof r.body === 'object' && Array.isArray(r.body.instances) ? r.body : null;
                if (!b) return;
                fx.available = !!b.available;
                fx.list = b.instances;
                (b.sources || []).forEach(function (x) { fx.labels[x.id] = x.label; });
                fx.active = Array.isArray(b.active) ? b.active : (b.sources || []).map(function (x) { return x.id; });
                drawFx();
            });
        }

        function loadMaster() {
            loadFx();
            loadOut();
            api.request('GET', '/get_state').then(function (r) {
                if (!r.ok || !r.body || typeof r.body !== 'object') { masterSay(tx('live.valori_master_non_letti') + pp.errorText(r), 'warn'); return; }
                masterValues = masterFromState(r.body);
                drawMaster();
            });
        }

        /* ── Aggiornamenti ── */
        function redrawAll() {
            if (!visible()) { stale = true; return; }
            stale = false;
            drawScenes(); drawParts(); drawMaster();
            panel.refresh();
        }

        if (api.on) api.on('sound_applied', function () { loadMaster(); });
        doc.addEventListener('matsynth:fxchange', function () { loadFx(); });     // effetti cambiati nella patchbay
        if (api.on) api.on('fx_changed', function () { loadFx(); });              // ... o da un altro tablet

        // Iscrizioni: una sola volta, per tutta la vita della pagina (la vista Suona non viene mai distrutta).
        state.subscribe('scene', function () { if (visible()) drawScenes(); else stale = true; });
        state.subscribe('transport', function () { if (visible()) drawScenes(); else stale = true; });
        state.subscribe('parts', function () { if (visible()) drawParts(); else stale = true; });
        state.subscribe('drumkit', function () { if (visible()) drawParts(); else stale = true; });   // nome del kit sul canale 10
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
            if (e.detail && e.detail.view === 'live' && masterEl) applyMasterW(state.getPref('liveMasterW', MASTER_W.min), false);   // ora c'e' la larghezza vera
            if (e.detail && e.detail.view === 'live' && stale) redrawAll();
            outPoll();                            // i livelli del volume generale solo con Suona in vista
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
            if (a.type === 'part') { if (trackActive(state.get('daw'), a.id)) selectPart(a.id); }
            else if (a.type === 'scene') stepScene(a.dir);
            else if (a.type === 'sound') panel.step(a.dir);
            else if (a.type === 'mute') {
                if (audio.selected() !== null) audio.toggle(audio.selected(), 'mute');
                else sendFlag(selected, 'mute', !dawFlag(state.get('daw'), 'muted', selected));
            }
            else if (a.type === 'search') panel.openSearch();
        }, true);

        MS.live.selectPart = selectPart;
    }

    return {
        init: init, MASTER: MASTER, clampStep: clampStep, formatMaster: formatMaster, masterFromState: masterFromState,
        partRowInfo: partRowInfo, nextPartId: nextPartId, trackActive: trackActive, firstActive: firstActive, activeCount: activeCount, sceneKey: sceneKey,
        dawFlag: dawFlag, sourceOf: sourceOf, sourcePatch: sourcePatch, nextSource: nextSource, deviceReady: deviceReady, faderValue: faderValue, faderFraction: faderFraction,
        organRuns: organRuns, stripOrder: stripOrder, mug73Section: mug73Section, mug73Tab: mug73Tab, MUG73_TABS: MUG73_TABS, freeManual: freeManual, rotorStep: rotorStep, scopePath: scopePath,
        masterFraction: masterFraction, masterFromFraction: masterFromFraction, masterKey: masterKey,
        OUT_DEF: OUT_DEF, outText: outText, meterFraction: meterFraction, grText: grText,
        MASTER_W: MASTER_W, masterWidth: masterWidth, masterWidthKey: masterWidthKey, masterWidthToggle: masterWidthToggle, shortcutAction: shortcutAction, faderKey: faderKey, recordPlan: recordPlan
    };
});
