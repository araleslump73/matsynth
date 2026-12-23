/* MatSynth - part_panel.js
 * Pannello sonoro UNICO per una parte, estratto da #panel-mixer di index.html (ui-shell) ed esteso da ui-live.
 *   partPanel.mount(container, {partId, legacy?}) -> {setPart(id), refresh(), destroy()}
 *  - legacy:true  -> stesso markup/ID/handler inline della pagina originale (usato da #panel-mixer-body di
 *    Studio: legacy_daw.js lo pilota con activeControlChannel/channelCC, comportamento invariato).
 *  - default      -> versione moderna per Suona/inspector: ID con prefisso univoco (nessun duplicato nel DOM),
 *    testata (nome, destinazione, suono, volume grande), schede Suono | Mix | Routing, valori numerici
 *    editabili oltre agli slider, invio coalescato (max 1 ogni 40 ms per CC + valore finale al rilascio)
 *    come da contracts.md 9.1. `chan` di cc_update = ID PARTE (0-15).
 *  - Parte esterna: nome utente + Bank MSB/LSB/Program (vuoto = non inviato), e SOLO i CC dichiarati in
 *    `controls` del dispositivo (3.4); nessun nome FluidSynth mostrato come se fosse dello strumento.
 *  - Avvisi: conflitti (3.6), stato porte.
 * Perche' la struttura (righe di slider) si ridisegna SOLO quando cambia la "firma" (tipo di destinazione,
 * alias, controlli dichiarati, parte): `parts_update` arriva fino a 10 Hz e ricostruire il DOM a ogni evento
 * sarebbe reflow continuo; di norma si aggiornano solo testi/valori che sono davvero cambiati. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.partPanel = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';


    var i18n = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n);
    var tx = i18n.t;    // testi: cartella static/lang
    var THROTTLE_MS = 40;
    var uidCounter = 0;

    // CC sonori e relativi nomi (unico mapping, contracts.md 3.1). Il CC "sustain dell'inviluppo" non esiste.
    var MIX_CONTROLS = [
        { cc: 7, label: tx('part_panel.volume'), def: 100 },
        { cc: 10, label: 'Pan', def: 64 }
    ];
    var SOUND_CONTROLS = [
        { cc: 73, label: tx('part_panel.attacco'), short: 'ATK', icon: 'fa-arrow-up', def: 64 },
        { cc: 75, label: tx('part_panel.decadimento'), short: 'DEC', icon: 'fa-hourglass-half', def: 64 },
        { cc: 72, label: tx('part_panel.rilascio'), short: 'REL', icon: 'fa-arrow-down', def: 64 },
        { cc: 74, label: 'Cutoff', short: 'CUT', icon: 'fa-filter', def: 64 },
        { cc: 71, label: tx('part_panel.risonanza'), short: 'RES', icon: 'fa-wave-square', def: 64 },
        // mandate d'effetto per parte (GM: reverb 40, chorus 0 di default); opzionali, come ogni altro CC si registrano
        { cc: 91, label: 'Reverb', short: 'REV', icon: 'fa-water', def: 40 },
        { cc: 93, label: 'Chorus', short: 'CHO', icon: 'fa-clone', def: 0 }
    ];
    var ALL_CC = MIX_CONTROLS.concat(SOUND_CONTROLS);
    var CC_DEF = {};
    ALL_CC.forEach(function (c) { CC_DEF[c.cc] = c; });

    function clampCC(v) {
        var n = Math.round(Number(v));
        if (!isFinite(n)) return 0;
        return Math.max(0, Math.min(127, n));
    }

    // Stessa logica del pannello legacy (updatePanLabel).
    function panLabel(val) {
        var v = parseInt(val, 10);
        if (v < 60) return 'L' + (64 - v);
        if (v > 68) return 'R' + (v - 64);
        return 'C';
    }

    /* ══════════════════ Parte pura (provata con node --test) ══════════════════ */

    function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }

    function norm(s) {
        var t = String(s === undefined || s === null ? '' : s).toLowerCase();
        return typeof t.normalize === 'function' ? t.normalize('NFD').replace(/[̀-ͯ]/g, '') : t;
    }

    // `/get_instruments` risponde con righe "000-005 Nome" (bank-program Nome). Le righe non conformi si scartano.
    function parseInstruments(lines) {
        var out = [];
        (Array.isArray(lines) ? lines : []).forEach(function (s) {
            var m = /^\s*(\d+)\s*-\s*(\d+)\s+(.+?)\s*$/.exec(String(s));
            if (m) out.push({ bank: parseInt(m[1], 10), program: parseInt(m[2], 10), name: m[3] });
        });
        return out;
    }

    // Famiglie General MIDI (program / 8). Sui SoundFont non GM sono solo indicative; bank >= 120 = batterie.
    var CATEGORIES = [
        { id: 'piano', label: tx('part_panel.piano') }, { id: 'chrom', label: tx('part_panel.percussioni_cromatiche') }, { id: 'organ', label: tx('part_panel.organi') },
        { id: 'guitar', label: tx('part_panel.chitarre') }, { id: 'bass', label: tx('part_panel.bassi') }, { id: 'strings', label: tx('part_panel.archi') },
        { id: 'ensemble', label: tx('part_panel.ensemble_e_cori') }, { id: 'brass', label: tx('part_panel.ottoni') }, { id: 'reed', label: tx('part_panel.ance') },
        { id: 'pipe', label: tx('part_panel.flauti') }, { id: 'lead', label: tx('part_panel.synth_lead') }, { id: 'pad', label: tx('part_panel.synth_pad') },
        { id: 'sfx', label: tx('part_panel.synth_fx') }, { id: 'ethnic', label: tx('part_panel.etnici') }, { id: 'perc', label: tx('part_panel.percussivi') },
        { id: 'effects', label: tx('part_panel.effetti_sonori') }, { id: 'drums', label: tx('part_panel.batterie') }
    ];
    function instrumentCategory(it) {
        if (!it || !Number.isInteger(it.program)) return null;
        if (it.bank >= 120) return 'drums';
        var f = Math.floor(it.program / 8);
        return f >= 0 && f < 16 ? CATEGORIES[f].id : null;
    }
    // Categorie presenti nell'elenco, nell'ordine GM, con il numero di strumenti.
    function instrumentCategories(list) {
        var n = {};
        (list || []).forEach(function (it) { var c = instrumentCategory(it); if (c) n[c] = (n[c] || 0) + 1; });
        return CATEGORIES.filter(function (c) { return n[c.id]; }).map(function (c) { return { id: c.id, label: c.label, count: n[c.id] }; });
    }

    function instrumentBanks(list) {
        var counts = {};
        (list || []).forEach(function (it) { counts[it.bank] = (counts[it.bank] || 0) + 1; });
        return Object.keys(counts).map(Number).sort(function (a, b) { return a - b; })
            .map(function (bank) { return { bank: bank, count: counts[bank] }; });
    }

    // Ricerca per parole, anche su "bank-program"; categoria e banco opzionali (null = tutti).
    function filterInstruments(list, query, limit, category, bank) {
        var words = norm(query).split(/\s+/).filter(Boolean);
        var out = [], total = 0;
        for (var i = 0; i < list.length; i++) {
            var it = list[i];
            if (Number.isInteger(bank) && it.bank !== bank) continue;
            if (category && instrumentCategory(it) !== category) continue;
            var hay = norm(it.name) + ' ' + it.bank + '-' + it.program + ' ' + it.bank + ' ' + it.program;
            var ok = true;
            for (var w = 0; w < words.length; w++) if (hay.indexOf(words[w]) < 0) { ok = false; break; }
            if (!ok) continue;
            total += 1;
            if (!limit || out.length < limit) out.push(it);
        }
        return { items: out, total: total };
    }

    function findInstrument(list, bank, program) {
        for (var i = 0; i < list.length; i++) if (list[i].bank === bank && list[i].program === program) return list[i];
        return null;
    }

    // Preferiti e recenti dei suoni: chiavi "bank-program" salvate nelle preferenze del browser (nessun backend).
    // Valgono per qualunque SoundFont: con un SF diverso si mostrano solo le chiavi presenti nel suo elenco.
    var RECENT_MAX = 12;
    function soundKeyOf(bank, program) { return bank + '-' + program; }
    function cleanKeys(list) {
        return (Array.isArray(list) ? list : []).filter(function (k) { return typeof k === 'string' && /^\d+-\d+$/.test(k); });
    }
    function toggleKey(list, key) {
        var l = cleanKeys(list);
        var i = l.indexOf(key);
        if (i >= 0) l.splice(i, 1); else l.push(key);
        return l;
    }
    function pushRecent(list, key, max) {
        var l = cleanKeys(list).filter(function (k) { return k !== key; });
        l.unshift(key);
        return l.slice(0, max || RECENT_MAX);
    }
    // Strumenti nell'ordine delle chiavi; le chiavi senza strumento nel SF attivo si saltano.
    function pickByKeys(instruments, keys) {
        var byKey = {};
        (instruments || []).forEach(function (it) { byKey[soundKeyOf(it.bank, it.program)] = it; });
        return cleanKeys(keys).map(function (k) { return byKey[k]; }).filter(Boolean);
    }

    // Posizione di (bank, program) nell'elenco, -1 se assente.
    function indexOfInstrument(list, bank, program) {
        for (var i = 0; i < list.length; i++) if (list[i].bank === bank && list[i].program === program) return i;
        return -1;
    }

    // Suono successivo (+1) o precedente (-1) nell'ordine dell'elenco, con giro completo ai due estremi.
    // `from` = indice di partenza (o -1 se il suono attuale non e' in elenco: si parte dal primo/ultimo).
    function stepIndex(length, from, dir) {
        if (!length) return -1;
        if (from < 0 || from >= length) return dir > 0 ? 0 : length - 1;
        return (from + (dir > 0 ? 1 : -1) + length) % length;
    }

    // Finestra di al piu' `limit` voci che contiene l'indice `anchor` (se c'e'): l'elenco filtrato puo' essere piu' lungo
    // del limite e il suono attuale non deve restare fuori dalla parte disegnata.
    function windowAround(total, anchor, limit) {
        if (!limit || total <= limit) return { start: 0, end: total };
        var start = anchor >= limit ? Math.min(total - limit, Math.max(0, anchor - Math.floor(limit / 2))) : 0;
        return { start: start, end: start + limit };
    }

    // Campo MIDI 0..127 oppure vuoto (= null = "non inviare quel messaggio", 3.1).
    function parseMidiField(text) {
        var t = String(text === undefined || text === null ? '' : text).trim();
        if (t === '') return { value: null, error: null };
        if (!/^\d{1,3}$/.test(t) || parseInt(t, 10) > 127) return { value: null, error: tx('part_panel.inserisci_un_numero_da_0') };
        return { value: parseInt(t, 10), error: null };
    }

    function isExternal(part) { return !!(part && part.destination && part.destination.kind === 'external'); }

    /* ── Mug-73 (synth sul Pi): i suoni sono i suoi preset, scelti con Bank Select + Program Change ──
     * Stessa numerazione di mug73d e di GET /api/mug73/sounds: MSB 0 = fabbrica, MSB 1 = i tuoi; LSB*128 + PC. */
    var MUG73_ALIAS = 'mug73';
    function isMug73(part) { return isExternal(part) && part.destination.device_alias === MUG73_ALIAS; }
    var ORGAN_ALIAS = 'organ';
    function isOrgan(part) { return isExternal(part) && part.destination.device_alias === ORGAN_ALIAS; }
    var EPIANO_ALIAS = 'epiano';
    function isEpiano(part) { return isExternal(part) && part.destination.device_alias === EPIANO_ALIAS; }
    var MATDRUM_ALIAS = 'matdrum';
    function isMatdrum(part) { return isExternal(part) && part.destination.device_alias === MATDRUM_ALIAS; }
    var SOLINA_ALIAS = 'solina';
    function isSolina(part) { return isExternal(part) && part.destination.device_alias === SOLINA_ALIAS; }
    var MELLOTRON_ALIAS = 'mellotron';
    function isMellotron(part) { return isExternal(part) && part.destination.device_alias === MELLOTRON_ALIAS; }
    var AMSYNTH_ALIAS = 'amsynth';
    function isAmsynth(part) { return isExternal(part) && part.destination.device_alias === AMSYNTH_ALIAS; }
    // Chitarra (guitar_panel.js): la Classica (cguitar) o una chitarra del SoundFont (Pi, GM 24-31). -> id del modello o null
    function guitarOf(part) {
        var gm = root.MatSynth && root.MatSynth.guitarModels;
        if (gm) return gm.modelOf(part);
        return isExternal(part) && part.destination.device_alias === 'cguitar' ? 'classical' : null;
    }
    var DX7_ALIAS = 'dx7';
    function isDX7(part) { return isExternal(part) && part.destination.device_alias === DX7_ALIAS; }
    // Parti con un elenco di suoni (frecce e menu): FluidSynth, Mug-73 (suoi preset), organo (preset di organ_panel.js).
    function hasSoundList(part) { return !isExternal(part) || isMug73(part) || isOrgan(part); }
    // Archivio dei preset dell'organo (organ_panel.js), se caricato.
    function organPresets() { var o = root.MatSynth && root.MatSynth.organPanel; return o && o.presets ? o.presets : null; }
    function mug73Key(s) { return s ? s.bank_msb + '-' + s.bank_lsb + '-' + s.program : ''; }
    function mug73Index(list, s) {
        if (!s || s.program === null || s.program === undefined) return -1;
        var k = mug73Key(s);
        for (var i = 0; i < list.length; i++) if (mug73Key(list[i]) === k) return i;
        return -1;
    }
    // Gruppi per i pulsanti di categoria: la parte prima di "/" ("Bassi/Acidi" -> "Bassi"), nell'ordine del file.
    function mug73Groups(list) {
        var seen = {}, out = [];
        (list || []).forEach(function (it) {
            var g = String(it.category || '').split('/')[0] || tx('part_panel.altri');
            if (!seen[g]) { seen[g] = { id: g, label: i18n.mugCategory(g), count: 0 }; out.push(seen[g]); }
            seen[g].count += 1;
        });
        return out;
    }
    // Ricerca per parole su nome e categoria, con il gruppo facoltativo.
    function filterMug73(list, query, group) {
        var words = norm(query).split(/\s+/).filter(Boolean);
        return (list || []).filter(function (it) {
            if (group && (String(it.category || '').split('/')[0] || tx('part_panel.altri')) !== group) return false;
            var hay = norm(it.name) + ' ' + norm(it.category) + ' ' + norm(i18n.mugName(it.name)) + ' ' + norm(i18n.mugCategory(it.category));
            for (var w = 0; w < words.length; w++) if (hay.indexOf(words[w]) < 0) return false;
            return true;
        });
    }
    function mug73Body(it) { return { bank_msb: it.bank_msb, bank_lsb: it.bank_lsb, program: it.program, name: String(it.name || '').slice(0, 64) }; }

    // CC mostrabili: interna = tutti; esterna = solo quelli dichiarati dal dispositivo (nessuno se non dichiara nulla).
    function allowedControls(part, device) {
        if (!isExternal(part)) return ALL_CC.map(function (c) { return c.cc; });
        var declared = device && Array.isArray(device.controls) ? device.controls : [];
        var out = [];
        ALL_CC.forEach(function (c) { if (declared.indexOf(String(c.cc)) >= 0) out.push(c.cc); });
        return out;
    }

    function destinationLabel(part, device) {
        if (!part) return tx('part_panel.destinazione_sconosciuta');
        if (!part.destination) return tx('part_panel.interno_fluidsynth');
        var ch = (part.destination.channel | 0) + 1;
        if (part.destination.kind === 'external') {
            var alias = part.destination.device_alias;
            var name = device && device.label ? device.label : alias;
            return tx('part_panel.esterno') + (name || tx('part_panel.nessuno_strumento')) + tx('part_panel.canale') + ch;
        }
        return tx('part_panel.interno_fluidsynth_canale') + ch;
    }

    // Nome del suono per titolo: esterna = solo nome utente (mai nomi FluidSynth); interna = nome da elenco o bank/programma.
    // Organo: il preset in uso (`organ` = {id, name, modified}; assente = quello dell'archivio di organ_panel.js).
    // ── Batterie MatSynth (drum_kits): kit acustici AVL che suonano al posto del SoundFont sul canale 10 ──
    var DRUM_CHANNEL = 9;
    var KIT_DESC = { pearl: 'part_panel.kit_desc_pearl', zeppelin: 'part_panel.kit_desc_zeppelin', drs: 'part_panel.kit_desc_drs' };
    function kitDesc(id) { return KIT_DESC[id] ? tx(KIT_DESC[id]) : ''; }
    function drumKitState() {
        var ms = root.MatSynth || {};
        try { return ms.state && ms.state.get ? ms.state.get('drumkit') : null; } catch (e) { return null; }
    }
    // Parte FluidSynth sul canale 10: il suo menu offre anche i kit MatSynth.
    function isDrumChannel(part) {
        return !!(part && part.destination && part.destination.kind === 'internal' && part.destination.channel === DRUM_CHANNEL);
    }
    // Kit attivo che suona questa parte ({id, name}) o null.
    function activeKit(part) {
        if (!isDrumChannel(part)) return null;
        var dk = drumKitState();
        if (!dk || !dk.kit) return null;
        var k = (dk.kits || []).filter(function (x) { return x.id === dk.kit; })[0];
        return { id: dk.kit, name: k ? k.name : dk.kit };
    }

    function soundTitle(part, instruments, organ) {
        if (!part || !part.sound) return { name: tx('part_panel.suono_non_letto'), detail: '' };
        var s = part.sound;
        if (isOrgan(part)) {
            var manual = ['organ.upper', 'organ.lower', 'organ.pedal'][part.destination.channel | 0];
            if (organ === undefined) { var op = organPresets(); organ = op ? op.current : null; }
            var where = tx('live.organo') + ' · ' + (manual ? tx(manual) : tx('organ.canale_non_valido'));
            if (!organ || !organ.name) return { name: tx('live.organo'), detail: manual ? tx(manual) : tx('organ.canale_non_valido') };
            return { name: organ.name + (organ.modified ? ' *' : ''), detail: where + (organ.modified ? ' · ' + tx('organ.preset_modificato') : '') };
        }
        if (isMug73(part)) {
            if (s.program === null || s.program === undefined) return { name: s.name ? i18n.mugName(s.name) : tx('part_panel.nessun_preset_scelto'), detail: tx('part_panel.mug_73_scegli_un_suono') };
            var n = (s.bank_lsb || 0) * 128 + s.program + 1;
            return { name: s.name ? i18n.mugName(s.name) : tx('part_panel.preset') + n, detail: tx('part_panel.mug_73') + (s.bank_msb === 1 ? tx('part_panel.i_miei') : tx('part_panel.fabbrica')) + n };
        }
        if (part.destination && part.destination.device_alias === 'matdrum') {     // il suono lo fa il kit, nella console
            return { name: 'Matdrum', detail: tx('matdrum.sottotitolo') };
        }
        if (isExternal(part)) {
            var bits = [];
            if (s.bank_msb !== null && s.bank_msb !== undefined) bits.push('MSB ' + s.bank_msb);
            if (s.bank_lsb !== null && s.bank_lsb !== undefined) bits.push('LSB ' + s.bank_lsb);
            if (s.program !== null && s.program !== undefined) bits.push(tx('part_panel.programma') + s.program);
            return { name: s.name || tx('part_panel.suono_non_impostato'), detail: bits.length ? bits.join(' · ') : tx('part_panel.nessun_bank_programma_da_inviare') };
        }
        var kit = activeKit(part);
        if (kit) return { name: kit.name, detail: tx('part_panel.kit_dettaglio'), kit: kit.id };
        var inst = instruments ? findInstrument(instruments, s.bank, s.program) : null;
        var name = s.name || (inst ? inst.name : null) || ('Bank ' + s.bank + tx('part_panel.programma_2') + s.program);
        return { name: name, detail: 'Bank ' + s.bank + tx('part_panel.programma_2') + s.program };
    }

    var STATUS_TEXT = { available: tx('part_panel.disponibile'), missing: tx('part_panel.assente'), ambiguous: tx('part_panel.ambigua'), unbound: tx('part_panel.non_associato'), offline: tx('part_panel.errore'), loading: tx('part_panel.in_caricamento') };
    function statusText(st) { return STATUS_TEXT[st] || (st ? String(st) : tx('part_panel.sconosciuto')); }

    function partNames(ids, except) {
        return ids.filter(function (i) { return i !== except; }).map(function (i) { return 'parte ' + (i + 1); }).join(', ');
    }

    // Avvisi per una parte da `conflicts` (3.6) e `runtime` (3.5). Livello 'warn' = serve attenzione.
    function describeNotes(partId, conflicts, runtime, part) {
        var notes = [];
        (Array.isArray(conflicts) ? conflicts : []).forEach(function (c) {
            if (!c || !Array.isArray(c.parts) || c.parts.indexOf(partId) < 0) return;
            var others = partNames(c.parts, partId);
            if (c.type === 'shared_destination') notes.push({ level: 'warn', code: 'shared_destination', text: tx('part_panel.destinazione_condivisa_con') + others + tx('part_panel.cambiare_suono_o_controlli_dell') });
            else if (c.type === 'shared_input') notes.push({ level: 'warn', code: 'shared_input', text: tx('part_panel.lo_stesso_ingresso_arriva_anche') + others + tx('part_panel.se_le_tracce_sono_armate') });
            else if (c.type === 'double_monitor') notes.push({ level: 'warn', code: 'double_monitor', text: tx('part_panel.monitor_doppio_con') + others + tx('part_panel.ogni_nota_suona_due_volte') });
        });
        if (runtime) {
            if (runtime.destination_status && runtime.destination_status !== 'available' && runtime.destination_status !== 'loading') {
                notes.push({ level: 'warn', code: 'destination_status', text: tx('part_panel.destinazione') + statusText(runtime.destination_status) + tx('part_panel.le_modifiche_vengono_salvate_ma') });
            }
            if (part && part.input && part.input.device_alias && runtime.input_status && runtime.input_status !== 'available') {
                notes.push({ level: 'warn', code: 'input_status', text: tx('part_panel.ingresso') + statusText(runtime.input_status) + tx('part_panel.questa_parte_non_riceve_eventi') });
            }
            (Array.isArray(runtime.warnings) ? runtime.warnings : []).forEach(function (w) {
                if (!w) return;
                if (w.message) {
                    notes.push({ level: 'info', code: w.code || 'warning', text: w.message });
                }
            });
        }
        return notes;
    }

    // Bozza del routing -> PATCH con soli gruppi cambiati (input/destination sostituiscono l'intero sotto-oggetto).
    function buildRoutingPatch(part, draft) {
        var patch = {};
        var cur = part || {};
        var curIn = cur.input || { device_alias: null, channel: null };
        if (draft.inAlias !== curIn.device_alias || draft.inChannel !== curIn.channel) {
            patch.input = { device_alias: draft.inAlias, channel: draft.inChannel };
        }
        var curDest = cur.destination || { kind: 'internal', device_alias: null, channel: 0 };
        var alias = draft.kind === 'external' ? draft.destAlias : null;
        if (draft.kind !== curDest.kind || alias !== curDest.device_alias || draft.destChannel !== curDest.channel) {
            patch.destination = { kind: draft.kind, device_alias: alias, channel: draft.destChannel };
        }
        if (draft.monitor !== !!cur.monitor) patch.monitor = draft.monitor;
        return patch;
    }

    function draftFromPart(part) {
        var inp = part && part.input ? part.input : { device_alias: null, channel: null };
        var dest = part && part.destination ? part.destination : { kind: 'internal', device_alias: null, channel: 0 };
        return { inAlias: inp.device_alias, inChannel: inp.channel, kind: dest.kind, destAlias: dest.device_alias,
                 destChannel: dest.channel, monitor: !!(part && part.monitor) };
    }

    // Messaggi d'errore in italiano per codice (2.3). `extra` = mappa codice -> testo specifica del chiamante.
    var ERROR_TEXT = {
        BAD_REQUEST: tx('part_panel.richiesta_non_valida'),
        VALIDATION_FAILED: tx('part_panel.valore_non_valido'),
        NOT_FOUND: tx('part_panel.elemento_non_trovato'),
        NAME_EXISTS: tx('part_panel.esiste_gia_un_elemento_con'),
        TRANSPORT_ACTIVE: tx('part_panel.play_o_record_sono_attivi'),
        RECORDING_ACTIVE: tx('part_panel.operazione_non_consentita_durante'),
        SYNTH_UNAVAILABLE: tx('part_panel.fluidsynth_non_raggiungibile'),
        PORT_UNAVAILABLE: tx('part_panel.porta_midi_non_disponibile'),
        NOT_INTERNAL_PART: tx('part_panel.comando_valido_solo_per_le'),
        SOUNDFONT_LOADING: tx('part_panel.un_soundfont_e_in_caricamento'),
        UNSAVED_CHANGES: tx('part_panel.ci_sono_modifiche_non_salvate'),
        OPERATION_IN_PROGRESS: tx('part_panel.un_altra_operazione_su_progetto'),
        DISK_FULL: tx('part_panel.disco_pieno'),
        DISK_ERROR: tx('part_panel.errore_di_scrittura_su_disco'),
        INTERNAL: tx('part_panel.errore_interno_del_server')
    };
    function errorText(r, extra) {
        if (!r) return tx('part_panel.errore_sconosciuto');
        if (r.unknown_outcome) return tx('part_panel.esito_non_confermato') + (r.error && r.error.message ? r.error.message : tx('part_panel.nessuna_risposta')) + '. Controlla lo stato prima di riprovare.';
        var e = r.error || {};
        var base = (extra && extra[e.code]) || ERROR_TEXT[e.code];
        var msg = e.message || '';
        if (e.code === 'VALIDATION_FAILED' && e.details && e.details.path) msg = (msg ? msg + ' ' : '') + '(' + e.details.path + ')';
        if (base && msg && msg !== base) return base + ' ' + msg;
        return base || msg || tx('part_panel.errore_2');
    }

    /* Coalescer: per ogni chiave tiene solo l'ultimo valore e lo invia al massimo ogni `wait` ms; `flush`
     * invia subito il valore finale. Perche': uno slider produce un evento per pixel, il server ne vuole uno
     * ogni tanto + quello finale (niente scritture a ogni movimento, piano sez. 10). Una sola leva temporale
     * per chiave, nessun timer periodico. */
    function createCoalescer(send, wait, now, setT, clearT) {
        now = now || function () { return Date.now(); };
        setT = setT || function (fn, ms) { return setTimeout(fn, ms); };
        clearT = clearT || function (t) { clearTimeout(t); };
        var last = {}, pending = {}, timers = {};
        function fire(key) {
            if (!pending[key]) return;
            var p = pending[key];
            delete pending[key];
            last[key] = now();
            send(key, p.value, p.meta);
        }
        return {
            push: function (key, value, meta, flushNow) {
                pending[key] = { value: value, meta: meta };
                if (flushNow) { clearT(timers[key]); timers[key] = null; fire(key); return; }
                var w = wait - (now() - (last[key] || 0));
                if (w <= 0) fire(key);
                else if (!timers[key]) timers[key] = setT(function () { timers[key] = null; fire(key); }, w);
            },
            flush: function () {
                Object.keys(pending).forEach(function (k) { clearT(timers[k]); timers[k] = null; fire(k); });
            },
            hasPending: function () { return Object.keys(pending).length > 0; }
        };
    }

    /* ── Manopola (come quelle di GarageBand: si trascina in verticale, doppio tocco = valore iniziale) ──
     * Parte pura: valore dal trascinamento, tasti e angoli dell'arco. Il componente (createKnob) la usa e tocca il DOM
     * solo quando un valore cambia davvero: niente rifacimento della strip a ogni movimento. */
    var KNOB_DRAG_PX = 160;                    // altezza di trascinamento per l'intera corsa
    var KNOB_SWEEP = 270;                      // gradi dell'arco (da -135 a +135)

    function knobClamp(v, min, max) {
        var n = Math.round(Number(v));
        if (!isFinite(n)) return min;
        return Math.max(min, Math.min(max, n));
    }
    // dy > 0 = dito sceso. Sempre dal valore di partenza: nessuna deriva da arrotondamenti ripetuti.
    function knobFromDrag(startValue, dy, min, max, fine) {
        return knobClamp(startValue - dy * (max - min) / (KNOB_DRAG_PX * (fine ? 4 : 1)), min, max);
    }
    function knobKey(value, key, shift, min, max, def) {
        var step = shift ? 10 : 1;
        switch (key) {
            case 'ArrowUp': case 'ArrowRight': return knobClamp(value + step, min, max);
            case 'ArrowDown': case 'ArrowLeft': return knobClamp(value - step, min, max);
            case 'PageUp': return knobClamp(value + 10, min, max);
            case 'PageDown': return knobClamp(value - 10, min, max);
            case 'Home': return min;
            case 'End': return max;
            case 'Delete': case 'Backspace': return def;
            default: return null;
        }
    }
    // Arco colorato (gradi dall'inizio della corsa) e posizione dell'indice. Bipolare = parte dal valore centrale.
    function knobArc(value, min, max, bipolar, def) {
        var span = max - min;
        var f = span > 0 ? Math.max(0, Math.min(1, (value - min) / span)) : 0;
        var d = bipolar && span > 0 ? Math.max(0, Math.min(1, (def - min) / span)) : 0;
        return { from: Math.min(f, d) * KNOB_SWEEP, to: Math.max(f, d) * KNOB_SWEEP, angle: f * KNOB_SWEEP - KNOB_SWEEP / 2 };
    }

    // opts: {label, ariaLabel, min, max, def, bipolar, size ('sm'|'lg'), color, format(v), onChange(v, final), onDrag(on), onBlocked()}
    function createKnob(opts) {
        var d = root.document;
        function mk(tag, cls, text) { var n = d.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text; return n; }
        var min = opts.min, max = opts.max, def = opts.def;
        var fmt = opts.format || String;
        var cur = null, enabled = true, drag = null, lastTap = 0;
        var lbl = mk('span', 'kb-lbl', opts.label);
        lbl.setAttribute('aria-hidden', 'true');
        var val = mk('span', 'kb-val');
        var dial = mk('div', 'kb-dial' + (opts.size === 'lg' ? ' kb-lg' : ''));
        dial.setAttribute('role', 'slider');
        dial.tabIndex = 0;
        dial.setAttribute('aria-valuemin', String(min));
        dial.setAttribute('aria-valuemax', String(max));
        dial.setAttribute('aria-label', opts.ariaLabel || opts.label);
        if (opts.color) dial.style.setProperty('--kc', opts.color);
        dial.appendChild(val);
        var wrap = mk('div', 'kb');
        wrap.appendChild(lbl);
        wrap.appendChild(dial);

        function paint(v) {
            if (v === cur) return;
            cur = v;
            var a = knobArc(v, min, max, !!opts.bipolar, def);
            dial.style.setProperty('--ka', a.from.toFixed(1) + 'deg');
            dial.style.setProperty('--kb', a.to.toFixed(1) + 'deg');
            dial.style.setProperty('--kr', a.angle.toFixed(1) + 'deg');            // angolo dell'indice (manopole disegnate con la tacca)
            dial.setAttribute('aria-valuenow', String(v));
            var t = fmt(v);
            dial.setAttribute('aria-valuetext', t);
            if (val.textContent !== t) val.textContent = t;
        }
        function setEnabled(on) {
            if (on === enabled) return;
            enabled = on;
            if (on) dial.removeAttribute('aria-disabled'); else dial.setAttribute('aria-disabled', 'true');
            dial.tabIndex = on ? 0 : -1;
        }
        function change(v, final) { paint(v); if (opts.onChange) opts.onChange(v, final); }
        function endDrag(e) {
            if (!drag) return;
            var moved = drag.moved;
            drag = null;
            if (opts.onDrag) opts.onDrag(false);
            if (moved) { change(cur, true); lastTap = 0; return; }       // valore finale garantito
            var now = Date.now();
            if (e && e.type === 'pointerup' && now - lastTap < 350) { lastTap = 0; change(def, true); return; }   // doppio tocco: valore iniziale
            lastTap = now;
        }
        function grab(pt) {
            drag = { y: pt.clientY, v: cur === null ? def : cur, moved: false };
            if (dial.setPointerCapture) { try { dial.setPointerCapture(pt.pointerId); } catch (err) { /* puntatore gia' rilasciato */ } }
            if (opts.onDrag) opts.onDrag(true);
        }
        // Al dito: in verticale la manopola gira subito, in orizzontale scorre il contenitore (touch_gesture.js).
        var tg = root && root.MatSynth && root.MatSynth.touchGesture;
        var touch = tg ? tg.gate(dial, { axis: 'y', onGrab: grab }) : null;
        dial.addEventListener('pointerdown', function (e) {
            if (!enabled) { if (opts.onBlocked) opts.onBlocked(); return; }
            e.preventDefault();
            if (touch && e.pointerType === 'touch') { touch.down(e); return; }
            grab(e);
        });
        dial.addEventListener('pointermove', function (e) {
            if (!drag) return;
            var dy = e.clientY - drag.y;
            if (!drag.moved && Math.abs(dy) < 4) return;                  // sotto soglia e' ancora un tocco
            drag.moved = true;
            var v = knobFromDrag(drag.v, dy, min, max, e.shiftKey);
            if (v !== cur) change(v, false);
        });
        dial.addEventListener('pointerup', endDrag);
        dial.addEventListener('pointercancel', endDrag);
        dial.addEventListener('lostpointercapture', endDrag);
        dial.addEventListener('keydown', function (e) {
            if (!enabled) return;
            var nv = knobKey(cur === null ? def : cur, e.key, e.shiftKey, min, max, def);
            if (nv === null) return;
            e.preventDefault();
            e.stopPropagation();                                          // le frecce sulla manopola non arrivano alle scorciatoie globali
            change(nv, true);
        });
        paint(def);
        return { el: wrap, dial: dial, set: paint, setEnabled: setEnabled, value: function () { return cur; }, dragging: function () { return !!drag; }, labelEl: lbl };
    }

    /* ── Markup legacy: identico a index.html originale (ID, classi, handler inline) ── */
    var listeners = { instruments: [], devices: [], mug73: [] };
    function emit(kind) { listeners[kind].slice().forEach(function (fn) { try { fn(); } catch (e) { /* un pannello non blocca gli altri */ } }); }
    function onStore(kind, fn) {
        listeners[kind].push(fn);
        return function () { var i = listeners[kind].indexOf(fn); if (i >= 0) listeners[kind].splice(i, 1); };
    }

    // Elenco dei suoni di Mug-73 (GET /api/mug73/sounds), letto alla prima parte che suona con Mug-73.
    var mug73Store = {
        list: [], categories: [], loaded: false, loading: false, error: null, promise: null,
        load: function (force) {
            var ms = root.MatSynth || {};
            if (!ms.api) return Promise.resolve([]);
            if (this.loading) return this.promise;
            if (this.loaded && !force) return Promise.resolve(this.list);
            var self = this;
            this.loading = true;
            this.promise = ms.api.request('GET', '/api/mug73/sounds').then(function (r) {
                self.loading = false;
                if (r.ok && r.body && Array.isArray(r.body.sounds)) {
                    self.list = r.body.sounds.filter(isObj);
                    self.loaded = true;
                    self.error = null;
                } else {
                    self.loaded = false;
                    self.error = tx('part_panel.suoni_di_mug_73_non') + errorText(r);
                }
                if (force) emit('mug73');        // riletto apposta (preset salvato): i browser aperti si ridisegnano
                return self.list;
            });
            return this.promise;
        }
    };

    // Pannello di Mug-73 (la sua pagina web in modalita' remota, servita da MatSynth su /mug73/panel) a tutto
    // schermo sopra la vista. Alla chiusura l'elenco dei suoni si rilegge: i tuoi preset salvati compaiono subito.
    // Se la vista ha il pannello in pagina (Suona, sezione #lv-mug73 visibile) ci si arriva e basta, salvo opts.full.
    function openMug73Panel(onClose, opts) {
        var doc = root.document;
        if (!doc || doc.getElementById('pp-m73')) return;
        var inPage = doc.getElementById('lv-mug73');
        if (!(opts && opts.full) && inPage && !inPage.hidden && inPage.offsetParent !== null) {
            if (inPage.scrollIntoView) inPage.scrollIntoView({ behavior: 'smooth', block: 'start' });
            return;
        }
        var back = doc.activeElement;
        var box = doc.createElement('div');
        box.id = 'pp-m73';
        box.className = 'pp-m73';
        box.setAttribute('role', 'dialog');
        box.setAttribute('aria-modal', 'true');
        box.setAttribute('aria-label', tx('part_panel.pannello_di_mug_73'));
        var head = doc.createElement('div');
        head.className = 'pp-m73-head';
        var title = doc.createElement('strong');
        title.textContent = tx('part_panel.mug_73_modifica_il_suono');
        var close = doc.createElement('button');
        close.type = 'button';
        close.className = 'pp-btn pp-btn-primary';
        close.textContent = tx('part_panel.chiudi');
        head.appendChild(title);
        head.appendChild(close);
        var frame = doc.createElement('iframe');
        frame.className = 'pp-m73-frame';
        frame.title = tx('part_panel.pannello_di_mug_73');
        frame.src = '/mug73/panel';
        box.appendChild(head);
        box.appendChild(frame);
        doc.body.appendChild(box);
        function done() {
            doc.removeEventListener('keydown', onKey, true);
            box.remove();
            mug73Store.load(true).then(function () { if (onClose) onClose(); });
            if (back && back.focus) back.focus();
        }
        function onKey(e) { if (e.key === 'Escape') { e.preventDefault(); done(); } }
        close.addEventListener('click', done);
        doc.addEventListener('keydown', onKey, true);
        close.focus();
    }

    var sfLoadSeq = 0;               // cresce a ogni stato 'loading' del SoundFont visto dal client
    var instrumentsStore = {
        list: [], loaded: false, loading: false, error: null, forFile: null, promise: null,
        load: function (force) {
            var ms = root.MatSynth || {};
            if (!ms.api) return Promise.resolve([]);
            if (this.loading) return this.promise;
            if (this.loaded && !force) return Promise.resolve(this.list);
            var self = this;
            this.loading = true;
            var sf0 = ms.state ? ms.state.get('soundfont') : null;
            var file0 = sf0 && sf0.state === 'loaded' ? sf0.file : null;
            var seq0 = sfLoadSeq;
            this.promise = ms.api.request('GET', '/get_instruments').then(function (r) {
                self.loading = false;
                var sf = ms.state ? ms.state.get('soundfont') : null;
                if (seq0 !== sfLoadSeq || (sf && sf.state === 'loading')) {
                    self.invalidate();
                } else if (r.ok && Array.isArray(r.body)) {
                    self.list = parseInstruments(r.body);
                    // Elenco vuoto (synth occupato, SoundFont in caricamento): non conta come letto, si riprova
                    // alla prossima apertura del browser o quando il SoundFont risulta caricato.
                    self.loaded = self.list.length > 0;
                    self.error = self.list.length ? null : tx('part_panel.nessuno_strumento_ricevuto_soundfo');
                    // L'elenco e' legato al file solo se nessun caricamento SoundFont e' iniziato durante la richiesta.
                    var same = seq0 === sfLoadSeq && (!file0 || (sf && sf.file === file0));
                    self.forFile = self.loaded && same && sf && sf.state === 'loaded' && sf.file ? sf.file : null;
                } else {
                    self.loaded = false;
                    self.error = tx('part_panel.elenco_strumenti_non_letto') + errorText(r);
                }
                emit('instruments');
                return self.list;
            });
            return this.promise;
        },
        invalidate: function () { this.loaded = false; this.list = []; this.forFile = null; }
    };

    var devicesStore = {
        list: [], loaded: false, loading: false, error: null, timer: null,
        get: function (alias) {
            for (var i = 0; i < this.list.length; i++) if (this.list[i].alias === alias) return this.list[i];
            return null;
        },
        load: function (force) {
            var ms = root.MatSynth || {};
            if (!ms.api) return Promise.resolve([]);
            if (this.loading) return Promise.resolve(this.list);
            if (this.loaded && !force) return Promise.resolve(this.list);
            var self = this;
            this.loading = true;
            return ms.api.request('GET', '/api/midi/devices').then(function (r) {
                self.loading = false;
                if (r.ok && r.body && Array.isArray(r.body.devices)) { self.list = r.body.devices; self.loaded = true; self.error = null; }
                else { self.error = tx('part_panel.dispositivi_midi_non_letti') + errorText(r); }
                emit('devices');
                return self.list;
            });
        },
        // Le porte cambiano (cavo USB): si rilegge dopo una breve pausa, un solo timer.
        scheduleReload: function () {
            var self = this;
            if (this.timer) return;
            this.timer = setTimeout(function () { self.timer = null; self.load(true); }, 400);
        }
    };

    // Cache dell'ultimo `runtime` per parte: `parts_update` porta solo le parti cambiate e state.mergePartsUpdate
    // sostituisce `runtime` per intero, quindi le altre parti andrebbero perse.
    var runtimeCache = {};
    function readRuntime(partsDomain) {
        if (partsDomain && Array.isArray(partsDomain.runtime)) {
            partsDomain.runtime.forEach(function (r) { if (r && Number.isInteger(r.part_id)) runtimeCache[r.part_id] = r; });
        }
    }

    var wired = false;
    var mountedCount = 0;
    function wireStores() {
        if (wired) return;
        var ms = root.MatSynth || {};
        if (!ms.state) return;
        wired = true;
        // Una sola iscrizione per pagina (non per pannello): si legge `runtime`, si invalidano gli strumenti al
        // cambio SoundFont e si rileggono i dispositivi se cambiano le porte.
        ms.state.subscribe('parts', function (value) { readRuntime(value); });
        readRuntime(ms.state.get('parts'));
        ms.state.subscribe('soundfont', function (sf) {
            if (sf && sf.state === 'loading') {
                sfLoadSeq += 1;
                instrumentsStore.invalidate();
                emit('instruments');
                return;
            }
            if (!(sf && sf.state === 'loaded' && sf.file)) return;
            if (sf.file !== instrumentsStore.forFile) {
                // Cambio file (o primo stato "loaded" dopo un elenco non legato a un file): si rilegge. Se una
                // lettura e' in corso, se ne fa una nuova al termine (quella in corso potrebbe essere del vecchio SF).
                var pending = instrumentsStore.loading ? instrumentsStore.promise : null;
                instrumentsStore.invalidate();
                if (mountedCount > 0) {
                    if (pending) pending.then(function () {
                        var current = ms.state.get('soundfont');
                        if (current && current.state === 'loaded' && current.file === sf.file && instrumentsStore.forFile !== sf.file) {
                            instrumentsStore.invalidate();
                            instrumentsStore.load(true);
                        }
                    });
                    else instrumentsStore.load(true);
                }
            }
        });
        ms.state.subscribe('ports', function () { if (mountedCount > 0) devicesStore.scheduleReload(); });
    }

    /* ── DOM ── */
    function el(tag, attrs, kids) {
        var d = root.document;
        var n = d.createElement(tag);
        if (attrs) Object.keys(attrs).forEach(function (k) {
            var v = attrs[k];
            if (v === null || v === undefined || v === false) return;
            if (k === 'class') n.className = v;
            else if (k === 'text') n.textContent = v;
            else if (k === 'html') n.innerHTML = v;
            else n.setAttribute(k, v === true ? '' : String(v));
        });
        (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === 'string' ? d.createTextNode(c) : c); });
        return n;
    }
    function setText(n, t) { if (n && n.textContent !== t) n.textContent = t; }

    var TABS = [
        // Redesign F4: Volume e Pan stanno nella testata (sempre visibili); routing e reset canale sono configurazione,
        // non esecuzione, e finiscono in "Avanzate". L'id resta 'routing' (avvisi e test lo usano).
        { id: 'sound', label: tx('part_panel.suono'), icon: 'fa-wave-square' },
        { id: 'routing', label: tx('part_panel.avanzate'), icon: 'fa-cog' }
    ];

    function mountModern(container, opts) {
        var ms = root.MatSynth || {};
        var api = ms.api, state = ms.state;
        wireStores();
        mountedCount += 1;
        var u = 'pp' + (++uidCounter);
        var partId = Number.isInteger(opts.partId) ? opts.partId : 0;
        container.classList.add('pp');
        container.textContent = '';

        var activeTab = 'sound';
        var browserOpen = false;
        var browserDraw = null;
        var browserSoundKey = null;         // suono marcato nell'elenco aperto: se cambia (frecce, scena) l'elenco si riallinea
        var pendingIdx = null;              // suono scelto con le frecce e non ancora confermato dal server
        var stepInFlight = false;
        var stepToken = 0;                  // cambia con la parte: scarta le risposte di una parte lasciata
        var busy = false;
        var sig = null;                     // firma della struttura corrente
        var controls = {};                  // cc -> {range, num, hint, unsent}
        var dragging = {};                  // cc -> true mentre il dito/mouse e' sullo slider (niente eco dal server)
        var routingDraft = null;
        var routingTouched = false;
        var routingKey = '';
        var statusTimer = null;
        var dead = false;
        var organUi = null;                 // pannello dell'organo montato nella scheda Suono
        var epUi = null;                    // pannello del piano elettrico montato nella scheda Suono

        /* ── scheletro fisso ── */
        var titleEl = el('span', { class: 'pp-title' });
        var destEl = el('span', { class: 'pp-dest' });
        var alertBtn = el('button', { type: 'button', class: 'pp-alert', hidden: true });
        // Strumento della parte (Pi, Tastiera, Organo, DX7...): la griglia di instrument_picker.js, regole di Suona.
        var instBtn = el('button', { type: 'button', class: 'pp-btn pp-inst', 'aria-haspopup': 'dialog', title: tx('ipk.tocca_per_scegliere') },
            [el('i', { class: 'fas fa-exchange-alt', 'aria-hidden': 'true' }), ' ' + tx('ipk.strumento')]);
        instBtn.addEventListener('click', function () {
            var IP = root.MatSynth && root.MatSynth.instrumentPicker;
            if (IP) IP.open({ t: partId, anchor: instBtn, api: api, state: state, pp: root.MatSynth.partPanel, say: say });
        });
        var soundName = el('strong', { class: 'pp-soundname' });
        var soundDetail = el('small', { class: 'pp-sounddetail' });
        var soundIcon = el('i', { class: 'fas fa-chevron-down pp-soundcaret', 'aria-hidden': 'true' });
        // Un unico controllo "display": [<] nome del suono (apre l'elenco) [>]. Le frecce scorrono l'elenco degli strumenti.
        var changeBtn = el('button', { type: 'button', class: 'pp-soundbtn pp-change', 'aria-haspopup': 'true', 'aria-expanded': 'false' },
            [el('span', { class: 'pp-soundtext' }, [soundName, soundDetail]), soundIcon]);
        var prevBtn = el('button', { type: 'button', class: 'pp-btn pp-step pp-step-prev', 'aria-label': tx('part_panel.suono_precedente'), title: tx('part_panel.suono_precedente') },
            [el('i', { class: 'fas fa-chevron-left', 'aria-hidden': 'true' })]);
        var nextBtn = el('button', { type: 'button', class: 'pp-btn pp-step pp-step-next', 'aria-label': tx('part_panel.suono_successivo'), title: tx('part_panel.suono_successivo') },
            [el('i', { class: 'fas fa-chevron-right', 'aria-hidden': 'true' })]);
        // Solo per le parti che suonano con Mug-73: porta al suo pannello (in Suona sta in fondo alla vista, altrove si apre
        // a tutto schermo). Sta nella testata (sempre visibile, anche con "Avanzate" aperta); alla chiusura del pannello a
        // tutto schermo l'elenco dei preset si ridisegna con i tuoi suoni.
        var editBtn = el('button', { type: 'button', class: 'pp-btn pp-m73-edit', hidden: true,
            'aria-label': tx('part_panel.mug_73_modifica_il_suono'), title: tx('part_panel.mug_73_modifica_il_suono') },
            [el('i', { class: 'fas fa-sliders-h', 'aria-hidden': 'true' })]);
        editBtn.addEventListener('click', function () {
            openMug73Panel(function () { if (!dead && browserOpen && browserDraw) browserDraw(true); });
        });
        var volHost = el('div', { class: 'pp-volhost' });
        var tabsEl = el('div', { class: 'pp-tabs', role: 'tablist', 'aria-label': tx('part_panel.controlli_della_parte') });
        var panes = {};
        TABS.forEach(function (t) {
            tabsEl.appendChild(el('button', { type: 'button', class: 'pp-tab', role: 'tab', id: u + '-tab-' + t.id,
                'aria-controls': u + '-pane-' + t.id, 'aria-selected': t.id === activeTab ? 'true' : 'false',
                tabindex: t.id === activeTab ? '0' : '-1', 'data-tab': t.id }, [el('i', { class: 'fas ' + t.icon, 'aria-hidden': 'true' }), ' ' + t.label]));
            panes[t.id] = el('div', { class: 'pp-pane', role: 'tabpanel', id: u + '-pane-' + t.id, 'aria-labelledby': u + '-tab-' + t.id, hidden: t.id !== activeTab });
        });
        var browserEl = el('div', { class: 'pp-browser', hidden: true });
        var statusEl = el('p', { class: 'pp-status', role: 'status', 'aria-live': 'polite' });

        container.appendChild(el('div', { class: 'pp-head' }, [
            el('div', { class: 'pp-titlerow' }, [titleEl, destEl, alertBtn, instBtn]),
            el('div', { class: 'pp-soundrow' }, [prevBtn, changeBtn, nextBtn, editBtn]),
            volHost
        ]));
        // `browserHost` (vista Suona): il browser vive in un contenitore proprio e resta sempre aperto. Su schermo largo
        // e' una colonna fissa, su schermo stretto un foglio che il CSS mostra con la classe `is-open` sull'host.
        // Scegliere un suono NON lo chiude: si provano piu' suoni di fila. Senza host (Studio) resta il comportamento
        // a scomparsa: il browser prende il posto delle schede e si chiude dopo la scelta.
        var dockHost = opts.browserHost || null;
        var docked = !!dockHost;
        if (docked) { dockHost.textContent = ''; dockHost.appendChild(browserEl); } else container.appendChild(browserEl);
        var catByPart = {};                 // ultima categoria scelta per ogni parte
        panes.sound.classList.add('pp-pane-sound');
        var mainEl = el('div', { class: 'pp-main' }, [tabsEl, panes.sound, panes.routing]);
        container.appendChild(mainEl);
        container.appendChild(statusEl);

        function say(msg, kind) {
            statusEl.setAttribute('data-kind', kind || 'info');
            // Prefisso testuale: lo stato non dipende dal solo colore.
            var prefix = kind === 'error' ? tx('part_panel.errore_3') : kind === 'warn' ? tx('part_panel.attenzione') : '';
            statusEl.textContent = msg ? prefix + msg : '';
            clearTimeout(statusTimer);
            if (msg && kind !== 'error' && kind !== 'warn') statusTimer = setTimeout(function () { statusEl.textContent = ''; }, 4000);
        }

        function routingKeyOf(part) { return part ? JSON.stringify([part.input, part.destination, !!part.monitor]) : ''; }
        function curPart() { return state ? state.getPart(partId) : null; }
        function curDevice(part) {
            return part && isExternal(part) ? devicesStore.get(part.destination.device_alias) : null;
        }

        /* ── invio CC (coalescato) ── */
        var coal = createCoalescer(function (cc, val, meta) {
            if (state) state.updatePartCC(meta.part, Number(cc), val, { origin: u });
            if (!api) return;
            // Socket connesso -> solo ack; altrimenti solo HTTP: mai entrambi (contracts 2.5).
            api.command('cc_update', { chan: meta.part, cc: Number(cc), val: val },
                { method: 'GET', url: '/cc/' + meta.part + '/' + cc + '/' + val }).then(function (r) {
                if (!r.ok && !dead) say('CC' + cc + ' parte ' + (meta.part + 1) + ': ' + errorText(r), 'error');
            });
        }, THROTTLE_MS);

        /* ── manopole ──
         * Tutti i controlli sonori sono manopole (come GarageBand), raggruppate per funzione. Volume e Pan stanno nella
         * testata (sempre visibili, anche con "Avanzate" aperta); inviluppo, filtro ed effetti nella scheda Suono. */
        var KNOB_GROUPS = [
            { id: 'mix', title: 'part_panel.gruppo_mix', ccs: [7, 10] },
            { id: 'env', title: 'part_panel.gruppo_inviluppo', ccs: [73, 75, 72], color: '#5fd3a0' },
            { id: 'filter', title: 'part_panel.gruppo_filtro', ccs: [74, 71], color: '#ffb454' },
            { id: 'fx', title: 'part_panel.effetti', help: 'part_panel.mandate_effetti_aiuto', ccs: [91, 93], colors: { 91: '#7c9cff', 93: '#b388ff' } }
        ];
        function groupById(id) { return KNOB_GROUPS.filter(function (g) { return g.id === id; })[0]; }

        function addKnob(host, cc, group) {
            var c = CC_DEF[cc];
            var isPan = cc === 10;
            var knob = createKnob({ label: c.label, ariaLabel: c.label + ' ' + tx('part_panel.della_parte') + ' (CC' + cc + ')', min: 0, max: 127, def: c.def,
                size: 'lg', bipolar: isPan, format: isPan ? panLabel : undefined,
                color: (group.colors && group.colors[cc]) || group.color,
                onChange: function (v, final) { coal.push(String(cc), v, { part: partId }, !!final); },
                onDrag: function (on) { dragging[cc] = on; } });
            var unsent = el('span', { class: 'pp-unsent kb-unsent', hidden: true, text: tx('part_panel.non_inviato') });
            knob.el.appendChild(unsent);
            knob.el.setAttribute('data-cc', cc);
            host.appendChild(knob.el);
            controls[cc] = { range: knob.dial, num: null, hint: null, unsent: unsent, def: c.def, knob: knob };
        }
        // Scheda di un gruppo con le sole manopole consentite; false se non ne resta nessuna.
        function buildGroup(host, group, allowed) {
            var list = group.ccs.filter(function (cc) { return allowed.indexOf(cc) >= 0; });
            if (!list.length) return false;
            var head = [el('span', { class: 'pp-kg-title', text: tx(group.title) })];
            if (group.help) head.push(el('small', { class: 'pp-kg-help', text: tx(group.help) }));
            var knobs = el('div', { class: 'pp-kg-knobs' });
            list.forEach(function (cc) { addKnob(knobs, cc, group); });
            host.appendChild(el('div', { class: 'pp-kg pp-kg-' + group.id }, [el('div', { class: 'pp-kg-head' }, head), knobs]));
            return true;
        }
        // Inviluppo, filtro, effetti: nell'ordine, solo quelli con almeno una manopola.
        function buildSoundKnobs(host, allowed) {
            var wrap = el('div', { class: 'pp-kgroups' });
            var any = false;
            // Reverb/Chorus CC91/93 restano solo per lo strumento hardware: i suoni del Pi hanno i send del Mixer (sezione Send).
            ['env', 'filter', 'fx'].forEach(function (id) { if (id === 'fx' && !hardwareFx(curPart())) return; if (buildGroup(wrap, groupById(id), allowed)) any = true; });
            if (any) host.appendChild(wrap);
            return any;
        }

        function show(cc, val) {
            var c = controls[cc];
            if (c && c.knob) c.knob.set(val);
        }

        /* ── struttura (si ricostruisce solo se cambia la firma) ── */
        function signature(part) {
            var dev = curDevice(part);
            return [partId, isExternal(part) ? 'e' : 'i', part && part.destination ? part.destination.device_alias : '',
                    allowedControls(part, dev).join(','), isOrgan(part) ? part.destination.channel : '', part ? 'p' : 'n', devicesStore.loaded ? 'd' : '-',
                    guitarOf(part) || ''].join('|');
        }

        function note(text, cls) { return el('p', { class: 'pp-note' + (cls ? ' ' + cls : ''), text: text }); }

        function field(label, input, id, help) {
            return el('div', { class: 'pp-field' }, [el('label', { for: id, text: label }), input, help ? el('small', { text: help }) : null]);
        }

        function hardwareFx(part) {
            var ms = root.MatSynth && root.MatSynth.mixStrip;
            if (!ms) return true;
            var eng = ms.engineOf(part);
            return eng === 'keyboard' || eng === 'external';
        }
        function destroySends() { if (sendUi) { sendUi.destroy(); sendUi = null; } }
        // Sezione Send: manopole Riverbero/Eco della traccia e effetti in serie (stesso componente della Console del Mixer).
        function appendSends(host, part) {
            var ms = root.MatSynth && root.MatSynth.mixStrip;
            if (!part || !ms || hardwareFx(part)) return;
            sendUi = ms.sendsBlock({ index: partId, api: api, say: say });
            var wrap = host.querySelector('.pp-kgroups');             // accanto a inviluppo e filtro, se ci sono
            if (!wrap) { wrap = el('div', { class: 'pp-kgroups' }); host.appendChild(wrap); }
            wrap.appendChild(el('div', { class: 'pp-kg pp-kg-send' }, [
                el('div', { class: 'pp-kg-head' }, [el('span', { class: 'pp-kg-title', text: tx('part_panel.send') }), el('small', { class: 'pp-kg-help', text: tx('part_panel.send_aiuto') })]),
                sendUi.el]));
        }
        var sendUi = null;
        function buildSoundPane(part, allowed) {
            destroySends();
            buildSoundPane0(part, allowed);
            appendSends(panes.sound, part);
        }

        function buildSoundPane0(part, allowed) {
            var host = panes.sound;
            if (organUi) { organUi.destroy(); organUi = null; }
            if (epUi) { epUi.destroy(); epUi = null; }
            host.textContent = '';
            if (!part) { host.appendChild(note(tx('part_panel.parti_non_ancora_lette_dal'))); return; }
            if (isMug73(part)) {
                host.appendChild(note(tx('part_panel.i_suoni_di_mug_73')));
                return;
            }
            if (isEpiano(part)) {                                    // il suo pannello (epiano_panel.js), come la console dell'organo
                var ep = root.MatSynth && root.MatSynth.epianoPanel;
                if (ep && ep.mountConsole && api) epUi = ep.mountConsole(host, { api: api, createKnob: createKnob, createCoalescer: createCoalescer,
                    say: say, errorText: errorText });
                else host.appendChild(note(tx('part_panel.il_suono_del_piano_elettrico')));
                return;
            }
            if (isSolina(part)) {                                    // il suo pannello (solina_panel.js), come il piano elettrico
                var sl = root.MatSynth && root.MatSynth.solinaPanel;
                if (sl && sl.mountConsole && api) epUi = sl.mountConsole(host, { api: api, createKnob: createKnob, createCoalescer: createCoalescer,
                    say: say, errorText: errorText });
                else host.appendChild(note(tx('part_panel.il_suono_della_solina')));
                return;
            }
            if (isMellotron(part)) {                                 // il suo pannello (mellotron_panel.js), come la Solina
                var ml = root.MatSynth && root.MatSynth.mellotronPanel;
                if (ml && ml.mountConsole && api) epUi = ml.mountConsole(host, { api: api, createKnob: createKnob, createCoalescer: createCoalescer,
                    say: say, errorText: errorText });
                else host.appendChild(note(tx('part_panel.il_suono_del_mellotron')));
                return;
            }
            if (isMatdrum(part)) {                                   // la console batteria (matdrum_panel.js)
                var md = root.MatSynth && root.MatSynth.matdrumPanel;
                if (md && md.mountConsole && api) epUi = md.mountConsole(host, { api: api, createKnob: createKnob, createCoalescer: createCoalescer,
                    say: say, errorText: errorText });
                else host.appendChild(note(tx('part_panel.il_suono_della_matdrum')));
                return;
            }
            if (isAmsynth(part)) {                                   // il suo pannello (amsynth_panel.js), come la Solina
                var am = root.MatSynth && root.MatSynth.amsynthPanel;
                if (am && am.mountConsole && api) epUi = am.mountConsole(host, { api: api, createKnob: createKnob, createCoalescer: createCoalescer,
                    say: say, errorText: errorText });
                else host.appendChild(note(tx('part_panel.il_suono_dell_amsynth')));
                return;
            }
            if (guitarOf(part)) {                                    // il suo pannello (guitar_panel.js), come la Solina
                var gt = root.MatSynth && root.MatSynth.guitarPanel;
                if (gt && gt.mountConsole && api) epUi = gt.mountConsole(host, { api: api, state: state, partId: partId, model: guitarOf(part),
                    getPart: curPart, sendCC: function (cc, v, final) { coal.push(String(cc), v, { part: partId }, !!final); },
                    createKnob: createKnob, createCoalescer: createCoalescer, say: say, errorText: errorText });
                else host.appendChild(note(tx('part_panel.il_suono_della_chitarra')));
                return;
            }
            if (isDX7(part)) {                                       // il suo pannello (dx7_panel.js): banchi, voci, filtro
                var dx = root.MatSynth && root.MatSynth.dx7Panel;
                if (dx && dx.mountConsole && api) epUi = dx.mountConsole(host, { api: api, createKnob: createKnob, createCoalescer: createCoalescer,
                    say: say, errorText: errorText });
                else host.appendChild(note(tx('part_panel.il_suono_del_dx7')));
                return;
            }
            if (isOrgan(part)) {
                var organ = root.MatSynth && root.MatSynth.organPanel;
                if (organ && api) organUi = organ.mount(host, { partId: partId, channel: part.destination.channel | 0, api: api,
                    createKnob: createKnob, createCoalescer: createCoalescer, say: say, errorText: errorText });
                return;
            }
            if (isExternal(part)) {
                var s = part.sound || {};
                var nameIn = el('input', { type: 'text', class: 'pp-text', id: u + '-xname', maxlength: '64', value: s.name || '', autocomplete: 'off' });
                function numIn(id, v) { return el('input', { type: 'text', class: 'pp-num pp-num-wide', id: id, inputmode: 'numeric', maxlength: '3', value: v === null || v === undefined ? '' : String(v), autocomplete: 'off' }); }
                var msb = numIn(u + '-xmsb', s.bank_msb), lsb = numIn(u + '-xlsb', s.bank_lsb), pc = numIn(u + '-xpc', s.program);
                var send = el('button', { type: 'button', class: 'pp-btn pp-btn-primary', id: u + '-xsend', text: tx('part_panel.invia_suono') });
                host.appendChild(note(tx('part_panel.il_nome_e_solo_un')));
                host.appendChild(field(tx('part_panel.nome_del_suono'), nameIn, u + '-xname'));
                host.appendChild(el('div', { class: 'pp-grid3' }, [
                    field(tx('part_panel.bank_msb_cc0'), msb, u + '-xmsb'), field(tx('part_panel.bank_lsb_cc32'), lsb, u + '-xlsb'), field(tx('part_panel.programma_pc'), pc, u + '-xpc')]));
                host.appendChild(el('div', { class: 'pp-actions' }, [send]));
                send.addEventListener('click', function () {
                    var a = parseMidiField(msb.value), b = parseMidiField(lsb.value), c = parseMidiField(pc.value);
                    var bad = a.error || b.error || c.error;
                    if (bad) { say(bad, 'error'); return; }
                    var nm = nameIn.value.trim();
                    patchPart({ sound: { bank_msb: a.value, bank_lsb: b.value, program: c.value, name: nm ? nm.slice(0, 64) : null } }, tx('part_panel.suono_inviato'));
                });
                if (!buildSoundKnobs(host, allowed)) host.appendChild(note(tx('part_panel.questo_strumento_non_dichiara_cont')));
            } else {
                buildSoundKnobs(host, allowed);
            }
        }

        // Dopo un richiamo scena o un cambio da un altro client i campi del suono seguono lo stato, tranne quello in uso.
        var soundKey = null;
        function refreshSoundFields(part) {
            var s = part && part.sound ? part.sound : {};
            var key = JSON.stringify(s);
            if (key === soundKey) return;
            soundKey = key;
            [['xname', s.name], ['xmsb', s.bank_msb], ['xlsb', s.bank_lsb], ['xpc', s.program]].forEach(function (f) {
                var inp = container.querySelector('#' + u + '-' + f[0]);
                if (inp && root.document.activeElement !== inp) inp.value = f[1] === null || f[1] === undefined ? '' : String(f[1]);
            });
        }

        // Fondo di "Avanzate": legame con Studio e reset del canale FluidSynth (con conferma).
        function buildPartExtras(host, part) {
            if (!part) return;
            host.appendChild(note(tx('part_panel.questa_parte_e_anche_la') + (partId + 1) + tx('part_panel.di_studio_cambiare_suono_o')));
            if (!isExternal(part)) {
                var reset = el('button', { type: 'button', class: 'pp-btn', id: u + '-reset', text: tx('part_panel.reset_canale') });
                var confirmBox = el('div', { class: 'pp-confirm', hidden: true }, [
                    el('p', { text: tx('part_panel.invia_il_comando_di_reset') + (partId + 1) + '. I controller del synth tornano ai valori iniziali; i valori salvati nella parte restano quelli mostrati qui.' }),
                    el('div', { class: 'pp-actions' }, [
                        el('button', { type: 'button', class: 'pp-btn pp-btn-danger', 'data-act': 'reset-ok', text: tx('part_panel.conferma_reset') }),
                        el('button', { type: 'button', class: 'pp-btn', 'data-act': 'reset-cancel', text: tx('part_panel.annulla') })])
                ]);
                host.appendChild(el('h4', { class: 'pp-subhead', text: tx('part_panel.canale_fluidsynth') }));
                host.appendChild(el('div', { class: 'pp-actions' }, [reset]));
                host.appendChild(confirmBox);
                reset.addEventListener('click', function () { confirmBox.hidden = false; reset.disabled = true; });
                confirmBox.addEventListener('click', function (e) {
                    var b = e.target.closest ? e.target.closest('[data-act]') : null;
                    if (!b) return;
                    confirmBox.hidden = true; reset.disabled = false;
                    if (b.getAttribute('data-act') !== 'reset-ok') return;
                    var pid = partId;
                    say(tx('part_panel.reset_in_corso'), 'info');
                    api.request('GET', '/reset_channel/' + pid).then(function (r) {
                        if (!r.ok) { say(errorText(r, { NOT_INTERNAL_PART: tx('part_panel.il_reset_vale_solo_per') }), 'error'); return; }
                        say(tx('part_panel.reset_inviato_a_fluidsynth_esito'), 'ok');
                    });
                });
            }
        }

        function buildVolume(part, allowed) {
            volHost.textContent = '';
            delete controls[7];
            delete controls[10];
            if (!part) return;
            buildGroup(volHost, groupById('mix'), allowed);
            if (isExternal(part) && !isOrgan(part)) {
                if (allowed.indexOf(7) < 0) volHost.appendChild(note(tx('part_panel.volume_cc7_non_dichiarato_da'), 'pp-note-small'));
                if (allowed.indexOf(10) < 0) volHost.appendChild(note(tx('part_panel.pan_cc10_non_dichiarato_da'), 'pp-note-small'));
            }
        }

        function buildStructure(part) {
            controls = {};
            var allowed = allowedControls(part, curDevice(part));
            buildVolume(part, allowed);
            buildSoundPane(part, allowed);
            buildRoutingPane(part);
            updateChangeButton(part);
        }

        function updateChangeButton(part) {
            // Mug-73 ha il suo elenco di suoni: come FluidSynth (frecce ed elenco), non come uno strumento esterno.
            var ext = !hasSoundList(part);
            soundIcon.className = 'fas pp-soundcaret ' + (ext ? 'fa-pen' : 'fa-chevron-down');
            changeBtn.setAttribute('aria-label', ext ? tx('part_panel.modifica_il_suono_della_parte') : tx('part_panel.scegli_il_suono_della_parte'));
            changeBtn.disabled = !part;
            // Le frecce scorrono l'elenco dei suoni (FluidSynth o Mug-73): per un altro strumento esterno non c'e' un elenco.
            prevBtn.hidden = nextBtn.hidden = ext;
            prevBtn.disabled = nextBtn.disabled = !part;
            editBtn.hidden = !isMug73(part);
            container.classList.toggle('pp-ext', ext);
            // Piano elettrico: niente scelta del suono dalla testata, i suoi preset sono i pulsanti del pannello (scheda Suono).
            container.classList.toggle('pp-ep', isEpiano(part) || isSolina(part) || isMellotron(part) || isDX7(part) || isMatdrum(part) || isAmsynth(part) || guitarOf(part) === 'classical');
        }

        /* ── routing ── */
        function aliasOptions(devs, key, current, nullLabel) {
            var opts = [];
            if (nullLabel) opts.push({ value: '', label: nullLabel });
            var seen = false;
            devs.forEach(function (d) {
                if (key === 'output' && !d.output) return;
                if (d.alias === current) seen = true;
                var st = d.status && d.status[key];
                opts.push({ value: d.alias, label: (d.label || d.alias) + ' (' + d.alias + ')' + (st && st !== 'available' ? ' – ' + statusText(st) : '') });
            });
            if (current && !seen) opts.push({ value: current, label: current + tx('part_panel.non_nel_registro') });
            return opts;
        }
        function selectEl(id, options, value) {
            var s = el('select', { class: 'pp-select', id: id });
            options.forEach(function (o) { s.appendChild(el('option', { value: o.value, text: o.label })); });
            s.value = value;
            return s;
        }
        function channelOptions(withAll) {
            var o = withAll ? [{ value: 'all', label: tx('part_panel.tutti_i_canali') }] : [];
            for (var i = 0; i < 16; i++) o.push({ value: String(i), label: tx('part_panel.canale_2') + (i + 1) });
            return o;
        }

        function buildRoutingPane(part) {
            var host = panes.routing;
            host.textContent = '';
            routingTouched = false;
            routingKey = routingKeyOf(part);
            if (!part || !part.input || !part.destination) {
                host.appendChild(note(part ? tx('part_panel.il_server_non_fornisce_il') : tx('part_panel.parti_non_ancora_lette_dal')));
                return;
            }
            routingDraft = draftFromPart(part);
            var devs = devicesStore.list;
            var inAlias = selectEl(u + '-rin', aliasOptions(devs, 'input', routingDraft.inAlias, tx('part_panel.nessun_ingresso_non_registra')), routingDraft.inAlias || '');
            var inCh = selectEl(u + '-rinch', channelOptions(true), routingDraft.inChannel === null ? 'all' : String(routingDraft.inChannel));
            var kindInt = el('button', { type: 'button', class: 'pp-seg', 'data-kind': 'internal', text: tx('part_panel.interno') });
            var kindExt = el('button', { type: 'button', class: 'pp-seg', 'data-kind': 'external', text: tx('part_panel.esterno_2') });
            var destAlias = selectEl(u + '-rdest', aliasOptions(devs, 'output', routingDraft.destAlias, null), routingDraft.destAlias || '');
            var destCh = selectEl(u + '-rdch', channelOptions(false), String(routingDraft.destChannel));
            var mon = el('input', { type: 'checkbox', id: u + '-rmon', class: 'pp-check' });
            mon.checked = routingDraft.monitor;
            var inHelp = el('small', { class: 'pp-help' });
            var kindHelp = el('p', { class: 'pp-note pp-note-warn', hidden: true });
            var apply = el('button', { type: 'button', class: 'pp-btn pp-btn-primary', text: tx('part_panel.applica_routing') });
            var restore = el('button', { type: 'button', class: 'pp-btn', text: tx('part_panel.ripristina') });
            var notesBox = el('div', { class: 'pp-notes', id: u + '-notes' });
            var statusLine = el('p', { class: 'pp-note', id: u + '-rstat' });

            function readDraft() {
                routingDraft = {
                    inAlias: inAlias.value === '' ? null : inAlias.value,
                    inChannel: inCh.value === 'all' ? null : parseInt(inCh.value, 10),
                    kind: kindExt.getAttribute('aria-pressed') === 'true' ? 'external' : 'internal',
                    destAlias: destAlias.value === '' ? null : destAlias.value,
                    destChannel: parseInt(destCh.value, 10),
                    monitor: mon.checked
                };
            }
            function sync() {
                readDraft();
                var ext = routingDraft.kind === 'external';
                destAlias.parentNode.hidden = !ext;
                if (ext && routingDraft.destAlias === null && destAlias.options.length) { destAlias.selectedIndex = 0; routingDraft.destAlias = destAlias.value || null; }
                var p = curPart();
                var cur = p && p.destination ? p.destination.kind : 'internal';
                kindHelp.hidden = routingDraft.kind === cur;
                kindHelp.textContent = routingDraft.kind === cur ? '' :
                    tx('part_panel.cambiando_il_tipo_di_destinazione') + (ext ? tx('part_panel.e_il_monitor_resta_spento') : '.');
                inHelp.textContent = routingDraft.inAlias === null ? tx('part_panel.senza_ingresso_questa_traccia_non') :
                    routingDraft.inChannel === null ? tx('part_panel.tutti_i_canali_ogni_traccia') : '';
                var patch = buildRoutingPatch(p, routingDraft);
                var changed = Object.keys(patch).length > 0;
                apply.disabled = !changed || busy || (ext && !routingDraft.destAlias);
                restore.disabled = !changed;
            }
            function setKind(k) {
                kindInt.setAttribute('aria-pressed', k === 'internal' ? 'true' : 'false');
                kindExt.setAttribute('aria-pressed', k === 'external' ? 'true' : 'false');
            }
            setKind(routingDraft.kind);
            host.appendChild(el('fieldset', { class: 'pp-fieldset' }, [el('legend', { text: tx('part_panel.ingresso_2') }),
                field(tx('part_panel.strumento_di_ingresso'), inAlias, u + '-rin'), field(tx('part_panel.canale_in_ingresso'), inCh, u + '-rinch'), inHelp]));
            host.appendChild(el('fieldset', { class: 'pp-fieldset' }, [el('legend', { text: tx('part_panel.destinazione_2') }),
                el('div', { class: 'pp-segrow', role: 'group', 'aria-label': tx('part_panel.tipo_di_destinazione') }, [kindInt, kindExt]),
                field(tx('part_panel.strumento_di_uscita'), destAlias, u + '-rdest'), field(tx('part_panel.canale_in_uscita'), destCh, u + '-rdch'), kindHelp,
                el('label', { class: 'pp-checkrow', for: u + '-rmon' }, [mon, el('span', { text: tx('part_panel.monitor_inoltra_l_ingresso_alla') })])]));
            host.appendChild(el('div', { class: 'pp-actions' }, [apply, restore]));
            host.appendChild(statusLine);
            host.appendChild(notesBox);
            var rdest = destAlias.parentNode;   // .pp-field del selettore di uscita

            function onAny(e) {
                var seg = e.target.closest ? e.target.closest('.pp-seg') : null;
                if (seg) setKind(seg.getAttribute('data-kind'));
                routingTouched = true;
                sync();
            }
            host.addEventListener('change', onAny);
            host.addEventListener('click', function (e) { if (e.target.closest && e.target.closest('.pp-seg')) onAny(e); });
            apply.addEventListener('click', function () {
                readDraft();
                var patch = buildRoutingPatch(curPart(), routingDraft);
                if (!Object.keys(patch).length) return;
                patchPart(patch, tx('part_panel.routing_applicato')).then(function (r) { if (r && r.ok) { routingTouched = false; buildRoutingPane(curPart()); renderNotes(); } });
            });
            restore.addEventListener('click', function () { routingTouched = false; buildRoutingPane(curPart()); renderNotes(); });
            rdest.hidden = routingDraft.kind !== 'external';
            sync();
            buildPartExtras(host, part);
        }

        /* ── avvisi e stato (si aggiornano senza ricostruire) ── */
        function renderNotes() {
            var part = curPart();
            var runtime = runtimeCache[partId] || null;
            var state_ = state ? state.get('parts') : null;
            var notes = describeNotes(partId, state_ ? state_.conflicts : [], runtime, part);
            var warns = notes.filter(function (n) { return n.level === 'warn'; }).length;
            alertBtn.hidden = warns === 0;
            if (warns) setText(alertBtn, '⚠ ' + warns + (warns === 1 ? tx('part_panel.avviso') : tx('part_panel.avvisi')));
            var box = container.querySelector('#' + u + '-notes');
            if (box) {
                var key = notes.map(function (n) { return n.code + n.text; }).join('|');
                if (box.getAttribute('data-key') !== key) {
                    box.setAttribute('data-key', key);
                    box.textContent = '';
                    if (!notes.length) box.appendChild(el('p', { class: 'pp-note', text: tx('part_panel.nessun_avviso_di_routing_per') }));
                    notes.forEach(function (n) {
                        box.appendChild(el('p', { class: 'pp-alertline', 'data-level': n.level }, [el('strong', { text: n.level === 'warn' ? tx('part_panel.attenzione') : tx('part_panel.nota') }), n.text]));
                    });
                }
            }
            var rs = container.querySelector('#' + u + '-rstat');
            if (rs && runtime) setText(rs, tx('part_panel.ingresso_3') + statusText(runtime.input_status) + tx('part_panel.destinazione_3') + statusText(runtime.destination_status) +
                (runtime.monitor_effective ? tx('part_panel.monitor_attivo') : tx('part_panel.monitor_non_attivo')));
        }

        function refresh() {
            if (dead) return;
            var part = curPart();
            var s = signature(part);
            if (s !== sig) {
                sig = s;
                buildStructure(part);
                if (docked && part) openBrowser();       // tipo di parte o parte cambiati: il browser agganciato si riallinea
                soundKey = null;
                routingKey = routingKeyOf(part);
            } else if (!routingTouched) {
                // Routing cambiato da un altro client e nessuna bozza in corso: il modulo si riallinea.
                var rk = routingKeyOf(part);
                if (rk !== routingKey) { routingKey = rk; buildRoutingPane(part); }
            }
            setText(titleEl, tx('part_panel.parte') + (partId + 1));
            setText(destEl, destinationLabel(part, curDevice(part)));
            var t = soundTitle(part, instrumentsStore.loaded ? instrumentsStore.list : null);
            var pend = pendingIdx !== null ? stepList(part)[pendingIdx] : null;
            if (pend) t = isMug73(part) ? { name: i18n.mugName(pend.name), detail: tx('part_panel.mug_73') + i18n.mugCategory(pend.category) }
                : isOrgan(part) ? { name: pend.name, detail: tx('live.organo') }
                : { name: pend.name, detail: 'Bank ' + pend.bank + tx('part_panel.programma_2') + pend.program };   // risposta in volo: si vede subito
            setText(soundName, t.name);
            setText(soundDetail, t.detail);
            if (t.kit) changeBtn.setAttribute('data-kit', t.kit); else changeBtn.removeAttribute('data-kit');
            refreshSoundFields(part);
            if (browserOpen && browserDraw) {
                var sk = browserKeyOf(part);
                if (sk !== browserSoundKey) { browserSoundKey = sk; browserDraw(false); }   // suono cambiato altrove: si ricentra
            }
            var ext = isExternal(part);
            Object.keys(controls).forEach(function (cc) {
                var c = controls[cc];
                if (dragging[cc] || root.document.activeElement === c.range) return;
                var has = part && part.cc && part.cc[cc] !== undefined;
                var v = has ? part.cc[cc] : (!ext && cc === '91' ? 0 : c.def);
                show(cc, v);
                if (c.unsent) c.unsent.hidden = !(ext && !has);
            });
            if (epUi && epUi.sync) epUi.sync(part);          // chitarra del SoundFont: manopole dai CC della parte
            renderNotes();
        }

        // Batteria del canale 10: un kit MatSynth (id) o null = quella del SoundFont. Ritorna una Promise<bool>.
        function setKit(kit, name) {
            say(tx('part_panel.kit_caricamento'), 'info');
            return api.request('POST', '/api/drumkit', { kit: kit }).then(function (r) {
                if (r.ok && r.body && r.body.drum_kit) {
                    if (state) state.set('drumkit', r.body.drum_kit);
                    if (!dead) say(kit ? tx('part_panel.kit_attivato', { name: name || kit }) : tx('part_panel.kit_tolto'), 'ok');
                    return true;
                }
                if (!dead) say(tx('part_panel.kit_non_cambiato') + errorText(r), 'error');
                api.request('GET', '/api/drumkit').then(function (g) { if (g.ok && g.body && g.body.drum_kit && state) state.set('drumkit', g.body.drum_kit); });
                return false;
            });
        }

        /* ── PATCH parte (suono, routing) ── */
        function patchPart(body, okText) {
            if (busy) return Promise.resolve(null);
            var pid = partId;
            busy = true;
            say(tx('part_panel.invio_in_corso'), 'info');
            return api.request('PATCH', '/api/parts/' + pid, body).then(function (r) {
                busy = false;
                if (dead) return r;
                if (!r.ok) {
                    say(errorText(r), 'error');
                    if (r.unknown_outcome) resync();
                    return r;
                }
                if (r.body && r.body.part && state) {
                    state.mergePartsUpdate({ parts: [r.body.part], runtime: isObj(r.body.runtime) ? [r.body.runtime] : undefined, conflicts: r.body.conflicts });
                }
                var applied = r.body && r.body.applied;
                var delivery = applied ? applied.delivery : null;
                if (pid === partId) {
                    if (delivery === 'failed') say(tx('part_panel.configurazione_salvata_ma_invio_no'), 'warn');
                    else if (delivery === 'skipped' && applied.destination_status !== 'loading') say(tx('part_panel.destinazione_non_disponibile_confi'), 'warn');
                    else if (applied && applied.warnings && applied.warnings.length) say(applied.warnings[0].message, 'warn');
                    else say(okText + tx('part_panel.inviato_non_verificato_sullo_strum'), 'ok');
                }
                refresh();
                return r;
            });
        }

        /* ── frecce suono: passo avanti/indietro nell'elenco ──
         * Toccate in fretta, le richieste non si perdono ne' si accodano tutte: conta solo l'ultimo suono voluto,
         * inviato appena la richiesta in corso finisce (uso tipico: scorrere i suoni ascoltandoli). */
        // Elenco su cui scorrono le frecce: strumenti FluidSynth o preset di Mug-73.
        function stepList(part) {
            if (isOrgan(part)) { var op = organPresets(); return op ? op.list : []; }
            return isMug73(part) ? mug73Store.list : instrumentsStore.list;
        }
        function browserKeyOf(part) {
            if (!part || !part.sound) return '';
            if (isOrgan(part)) { var op = organPresets(); return 'o' + (op && op.current ? op.current.id : ''); }
            return isMug73(part) ? 'm' + mug73Key(part.sound) : part.sound.bank + '-' + part.sound.program;
        }
        function stepSound(dir) {
            var part = curPart();
            if (!part || !hasSoundList(part) || !api) return;
            var tok = stepToken;
            if (isOrgan(part)) { stepOrgan(dir, tok); return; }
            var mug = isMug73(part);
            (mug ? mug73Store : instrumentsStore).load(false).then(function (list) {
                if (dead || tok !== stepToken) return;
                if (!list.length) { say(mug ? (mug73Store.error || tx('part_panel.nessun_suono_di_mug_73')) : tx('part_panel.elenco_strumenti_non_disponibile_r'), 'error'); return; }
                var p = curPart();
                var from = pendingIdx !== null ? pendingIdx : (p && p.sound ? (mug ? mug73Index(list, p.sound) : indexOfInstrument(list, p.sound.bank, p.sound.program)) : -1);
                pendingIdx = stepIndex(list.length, from, dir);
                refresh();
                flushStep();
            });
        }

        // Organo: le frecce scorrono i suoi preset; la scelta passa da POST /api/organ/presets/apply.
        function stepOrgan(dir, tok) {
            var op = organPresets();
            if (!op) return;
            op.load(api, false).then(function (list) {
                if (dead || tok !== stepToken) return;
                if (!list.length) { say(op.error || tx('organ.preset_non_letti'), 'error'); return; }
                var from = pendingIdx !== null ? pendingIdx : root.MatSynth.organPanel.presetIndex(list, op.current ? op.current.id : null);
                pendingIdx = stepIndex(list.length, from, dir);
                refresh();
                flushStep();
            });
        }
        function applyOrgan(it, pid) {
            return organPresets().apply(api, pid, it.id, u).then(function (r) {
                if (!dead && pid === partId) {
                    if (r.ok) say(tx('organ.preset_scelto', { name: it.name }), 'ok');
                    else say(errorText(r), 'error');
                }
                return r;
            });
        }

        function flushStep() {
            if (stepInFlight || pendingIdx === null || dead) return;
            var part = curPart();
            var idx = pendingIdx, it = stepList(part)[idx], tok = stepToken;
            if (!it) { pendingIdx = null; return; }
            stepInFlight = true;
            if (isOrgan(part)) {
                applyOrgan(it, partId).then(function (r) {
                    stepInFlight = false;
                    if (dead || tok !== stepToken) return;
                    if (!r.ok || pendingIdx === idx) { pendingIdx = null; refresh(); return; }
                    flushStep();
                });
                return;
            }
            var body = isMug73(part) ? mug73Body(it) : { bank: it.bank, program: it.program, name: it.name.slice(0, 64) };
            patchPart({ sound: body }, tx('part_panel.suono_cambiato')).then(function (r) {
                stepInFlight = false;
                if (dead || tok !== stepToken) return;
                if (r === null) { setTimeout(flushStep, 120); return; }          // un'altra modifica della parte era in corso
                if (r.ok && !isMug73(part) && activeKit(curPart())) setKit(null);   // un suono del SoundFont: il kit lascia il posto
                if (!r.ok || pendingIdx === idx) { pendingIdx = null; refresh(); return; }
                flushStep();                                                      // nel frattempo e' stato chiesto un altro suono
            });
        }

        // Dopo un esito sconosciuto lo stato autoritativo si rilegge (2.6): nessuna ripetizione automatica.
        function resync() {
            api.request('GET', '/api/parts').then(function (r) {
                if (r.ok && r.body && Array.isArray(r.body.parts) && state) {
                    state.set('parts', { source: 'api', items: r.body.parts, runtime: r.body.runtime || [], conflicts: r.body.conflicts || [] });
                }
            });
        }

        /* ── browser strumenti (solo interni) ── */
        // Vista agganciata: "chiudere" = chiudere il foglio (schermo stretto); il contenuto resta montato.
        // Agganciato (Suona): un tocco fuori dal pannello dei suoni lo chiude.
        if (docked) root.document.addEventListener('pointerdown', function (e) {
            if (!dockHost.classList.contains('is-open')) return;
            if (dockHost.contains(e.target) || changeBtn.contains(e.target) || prevBtn.contains(e.target) || nextBtn.contains(e.target) || editBtn.contains(e.target)) return;
            if (e.target.closest && e.target.closest('.pp-m73')) return;          // pannello di Mug-73 aperto sopra
            closeBrowser();
        }, true);

        function closeBrowser() {
            if (docked) {
                dockHost.classList.remove('is-open');
                changeBtn.setAttribute('aria-expanded', 'false');
                if (root.document.activeElement && dockHost.contains(root.document.activeElement)) changeBtn.focus();
                return;
            }
            browserOpen = false;
            browserDraw = null;
            browserSoundKey = null;
            browserEl.hidden = true;
            browserEl.textContent = '';
            mainEl.hidden = false;
            changeBtn.setAttribute('aria-expanded', 'false');
            changeBtn.focus();
        }

        function getKeys(pref) { return state && state.getPref ? cleanKeys(state.getPref(pref, [])) : []; }
        function setKeys(pref, v) { if (state && state.setPref) state.setPref(pref, v); }

        function focusSearchIfFine(search) {
            // Su tablet/telefono la tastiera a schermo coprirebbe l'elenco: il campo si tocca solo se serve.
            if (!(root.matchMedia && root.matchMedia('(pointer: coarse)').matches)) search.focus();
        }

        // Pulsante del suono: senza host apre/chiude il browser a scomparsa; con host apre/chiude il foglio
        // (su schermo largo il browser e' gia' visibile: il tocco porta il fuoco sulla ricerca).
        function toggleBrowser() {
            if (!docked) { if (browserOpen) closeBrowser(); else openBrowser(); return; }
            var part = curPart();
            if (!hasSoundList(part)) { selectTab('sound'); var nm = container.querySelector('#' + u + '-xname'); if (nm) nm.focus(); return; }
            var open = !dockHost.classList.contains('is-open');
            dockHost.classList.toggle('is-open', open);
            changeBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
            if (!browserOpen) openBrowser();
            var s = browserEl.querySelector('.pp-search');
            if (open && s) focusSearchIfFine(s);
        }

        function openBrowser() {
            var part = curPart();
            if (!part) return;
            if (!hasSoundList(part) && !docked) { selectTab('sound'); var nm = container.querySelector('#' + u + '-xname'); if (nm) nm.focus(); return; }
            browserOpen = true;
            browserSoundKey = browserKeyOf(part);
            if (!docked) { mainEl.hidden = true; changeBtn.setAttribute('aria-expanded', 'true'); }
            browserEl.hidden = false;
            browserEl.textContent = '';
            var pid = partId;
            var search = el('input', { type: 'search', class: 'pp-text pp-search', id: u + '-isearch', placeholder: tx('part_panel.cerca_strumento_bank_o_programma'), autocomplete: 'off', 'aria-label': tx('part_panel.cerca_strumento') });
            var closeB = el('button', { type: 'button', class: 'pp-btn pp-browserclose', text: tx('part_panel.chiudi') });
            var info = el('p', { class: 'pp-note pp-browserinfo', role: 'status' });
            var cats = el('div', { class: 'pp-cats', role: 'group', 'aria-label': tx('part_panel.categorie_preferiti_recenti_e_fami') });
            // Canale 10: il menu si apre sulle batterie (poi resta la categoria scelta a mano).
            var category = catByPart[pid] !== undefined ? catByPart[pid] : (isDrumChannel(part) ? 'drums' : '');
            var catsKey = null;
            var list = el('ul', { class: 'pp-instlist', 'aria-label': tx('part_panel.strumenti') });
            var kitsEl = el('div', { class: 'pp-kits', role: 'group', 'aria-label': tx('part_panel.kit_titolo'), hidden: true });
            browserEl.appendChild(el('div', { class: 'pp-browserhead' }, [el('strong', { text: tx('part_panel.suono_della_parte') + (pid + 1) }), closeB]));
            if (isMug73(part)) { openMug73Browser(pid, search, cats, info, list, closeB); return; }
            if (isOrgan(part) && organPresets()) { openOrganBrowser(pid, search, cats, info, list, closeB); return; }
            if (isExternal(part)) {
                // Parte esterna: il suono e' quello dello strumento collegato, non un elenco FluidSynth.
                browserEl.appendChild(el('p', { class: 'pp-note', text: isOrgan(part) ? tx('organ.comandi_nella_scheda') : tx('part_panel.la_parte') + (pid + 1) + tx('part_panel.suona_con_uno_strumento_esterno') }));
                browserDraw = function () {};
                return;
            }
            browserEl.appendChild(search);
            var bankSelect = el('select', { class: 'pp-select', id: u + '-bank', 'aria-label': tx('part_panel.banco_soundfont') });
            var bank = null, banksKey = null, pageStart = null, shownWindow = { start: 0, end: 0 };
            browserEl.appendChild(el('label', { for: u + '-bank', text: tx('part_panel.banco_soundfont') }));
            browserEl.appendChild(bankSelect);
            browserEl.appendChild(cats);
            browserEl.appendChild(kitsEl);
            browserEl.appendChild(info);
            browserEl.appendChild(list);
            var LIMIT = 120;
            var prevPage = el('button', { type: 'button', class: 'pp-btn', text: tx('part_panel.pagina_precedente') });
            var nextPage = el('button', { type: 'button', class: 'pp-btn', text: tx('part_panel.pagina_successiva') });
            var pages = el('div', { class: 'pp-browserpages', hidden: true }, [prevPage, nextPage]);
            browserEl.appendChild(pages);
            function drawBanks() {
                var banks = instrumentBanks(instrumentsStore.list), key = JSON.stringify(banks);
                if (key === banksKey) return;
                banksKey = key;
                if (bank !== null && !banks.some(function (b) { return b.bank === bank; })) bank = null;
                bankSelect.textContent = '';
                bankSelect.appendChild(el('option', { value: '', text: tx('part_panel.tutti_i_banchi') }));
                banks.forEach(function (b) {
                    bankSelect.appendChild(el('option', { value: b.bank, text: tx('part_panel.banco_n', { n: b.bank }) + ' (' + b.count + ')' }));
                });
                bankSelect.value = bank === null ? '' : String(bank);
            }
            // Le schede dei kit MatSynth: in testa a "Batterie" (e a "Tutti"), sopra i kit del SoundFont.
            function drawKits(p) {
                kitsEl.textContent = '';
                var dk = drumKitState();
                var q = norm(search.value);
                var kits = bank === null && dk && dk.kits && isDrumChannel(p) && (category === 'drums' || category === '') ?
                    dk.kits.filter(function (k) { return !q || q.split(/\s+/).every(function (w) { return norm(k.name + ' ' + kitDesc(k.id) + ' matsynth').indexOf(w) >= 0; }); }) : [];
                kitsEl.hidden = !kits.length;
                if (!kits.length) return false;
                kitsEl.appendChild(el('p', { class: 'pp-kits-title' }, [el('i', { class: 'fas fa-drum', 'aria-hidden': 'true' }), ' ' + tx('part_panel.kit_titolo')]));
                var row = el('div', { class: 'pp-kits-row' });
                kits.forEach(function (k) {
                    var on = dk.kit === k.id;
                    row.appendChild(el('button', { type: 'button', class: 'pp-kit' + (on ? ' is-on' : ''), 'data-kit': k.id, 'data-name': k.name,
                        'aria-pressed': on ? 'true' : 'false', disabled: !k.available && !on ? true : null }, [
                        el('span', { class: 'pp-kit-art', 'aria-hidden': 'true' }, [el('i', { class: 'fas fa-drum' })]),
                        el('span', { class: 'pp-kit-text' }, [
                            el('span', { class: 'pp-kit-badge', text: on ? '✓ ' + tx('part_panel.kit_in_uso') : tx('part_panel.kit_acustica') }),
                            el('strong', { class: 'pp-kit-name', text: k.name }),
                            el('small', { class: 'pp-kit-desc', text: k.available ? kitDesc(k.id) : tx('part_panel.kit_non_installata') })])]));
                });
                kitsEl.appendChild(row);
                kitsEl.appendChild(el('p', { class: 'pp-kits-sep', text: tx('part_panel.kit_dal_soundfont') }));
                return true;
            }
            kitsEl.addEventListener('click', function (e) {
                var b = e.target.closest ? e.target.closest('.pp-kit') : null;
                if (!b || b.disabled || pickBusy) return;
                var id = b.getAttribute('data-kit');
                var dk = drumKitState();
                if (dk && dk.kit === id) { closeBrowser(); return; }
                pickBusy = true;
                b.classList.add('is-busy');
                setKit(id, b.getAttribute('data-name')).then(function (done) {
                    pickBusy = false;
                    b.classList.remove('is-busy');
                    if (done && browserOpen) closeBrowser(); else if (browserOpen) draw(true);
                });
            });
            var pickBusy = false;
            function drawCats() {
                var all = instrumentsStore.loaded ? filterInstruments(instrumentsStore.list, '', 0, '', bank).items : [];
                var found = all.length ? instrumentCategories(all) : [];
                var favN = pickByKeys(all, getKeys('soundFavs')).length;
                var recN = pickByKeys(all, getKeys('soundRecents')).length;
                var special = [];
                if (favN) special.push({ id: 'fav', label: tx('part_panel.preferiti'), count: favN });
                if (recN) special.push({ id: 'recent', label: tx('part_panel.recenti'), count: recN });
                var valid = special.concat(found);
                if (category && !valid.some(function (c) { return c.id === category; })) category = '';
                var key = valid.map(function (c) { return c.id + c.count; }).join() + '|' + category;
                if (key === catsKey) return;
                catsKey = key;
                cats.textContent = '';
                cats.hidden = valid.length < 2 && !special.length;
                special.concat([{ id: '', label: tx('part_panel.tutti') }], found).forEach(function (c) {
                    cats.appendChild(el('button', { type: 'button', class: 'pp-cat' + (c.id === 'fav' || c.id === 'recent' ? ' pp-cat-special' : ''), 'data-cat': c.id,
                        'aria-pressed': c.id === category ? 'true' : 'false', text: c.label + (c.count ? ' ' + c.count : '') }));
                });
            }
            function draw(keepScroll) {
                var p = curPart();
                var sound = p && p.sound ? p.sound : {};
                var oldTop = list.scrollTop;
                list.textContent = '';
                pages.hidden = true;
                drawBanks();
                drawCats();
                if (!instrumentsStore.loaded) {
                    info.textContent = instrumentsStore.loading ? tx('part_panel.lettura_degli_strumenti') : (instrumentsStore.error || tx('part_panel.elenco_non_ancora_letto'));
                    if (!instrumentsStore.loading) list.appendChild(el('li', null, [el('button', { type: 'button', class: 'pp-btn', 'data-retry': '1', text: tx('part_panel.riprova') })]));
                    return;
                }
                var favs = getKeys('soundFavs');
                drawKits(p);
                var kitOn = !!activeKit(p);          // suona un kit MatSynth: nessuna voce del SoundFont e' "in uso"
                var base = category === 'fav' ? pickByKeys(instrumentsStore.list, favs) :
                    category === 'recent' ? pickByKeys(instrumentsStore.list, getKeys('soundRecents')) : instrumentsStore.list;
                var gm = category === 'fav' || category === 'recent' ? '' : category;
                // Si filtra tutto e poi si disegna una finestra che contiene il suono attuale: con migliaia di voci
                // il suono in uso non deve finire oltre il limite e restare irraggiungibile.
                var res = filterInstruments(base, search.value, 0, gm, bank);
                var selIdx = -1;
                for (var q = 0; q < res.items.length && !kitOn; q++) if (res.items[q].bank === sound.bank && res.items[q].program === sound.program) { selIdx = q; break; }
                var win = windowAround(res.total, selIdx, LIMIT);
                if (pageStart !== null) {
                    var start = Math.max(0, Math.min(pageStart, Math.max(0, res.total - LIMIT)));
                    win = { start: start, end: Math.min(start + LIMIT, res.total) };
                }
                shownWindow = win;
                pages.hidden = res.total <= LIMIT;
                prevPage.disabled = win.start === 0;
                nextPage.disabled = win.end >= res.total;
                var shown = res.items.slice(win.start, win.end);
                info.textContent = instrumentsStore.error ? instrumentsStore.error :
                    res.total === 0 ? tx('part_panel.nessuno_strumento_corrisponde') :
                    res.total > shown.length ? tx('part_panel.mostrati') + (win.start + 1) + '–' + win.end + ' di ' + res.total + tx('part_panel.cerca_o_scegli_una_categoria') : res.total + (res.total === 1 ? tx('part_panel.strumento') : tx('part_panel.strumenti_2'));
                shown.forEach(function (it) {
                    var sel = !kitOn && it.bank === sound.bank && it.program === sound.program;
                    var k = soundKeyOf(it.bank, it.program);
                    var fav = favs.indexOf(k) >= 0;
                    var b = el('button', { type: 'button', class: 'pp-inst' + (sel ? ' is-selected' : ''), 'aria-current': sel ? 'true' : null,
                        'data-bank': it.bank, 'data-program': it.program }, [
                        el('span', { class: 'pp-inst-mark', 'aria-hidden': 'true', text: sel ? '✓' : '' }),
                        el('span', { class: 'pp-inst-name', text: it.name }),
                        el('small', { class: 'pp-inst-num', text: it.bank + '-' + it.program })]);
                    var star = el('button', { type: 'button', class: 'pp-star', 'data-fav': k, 'aria-pressed': fav ? 'true' : 'false',
                        'aria-label': (fav ? tx('part_panel.togli_dai_preferiti') : tx('part_panel.aggiungi_ai_preferiti')) + it.name, title: fav ? tx('part_panel.togli_dai_preferiti_2') : tx('part_panel.aggiungi_ai_preferiti_2') },
                        [el('span', { 'aria-hidden': 'true', text: fav ? '★' : '☆' })]);
                    list.appendChild(el('li', { class: 'pp-instrow' }, [b, star]));
                });
                if (keepScroll) { list.scrollTop = oldTop; return; }
                // Si apre sul suono in uso (al centro), non in cima: niente scorrimento a mano per ritrovarlo.
                var cur = list.querySelector('.is-selected');
                list.scrollTop = cur ? Math.max(0, cur.offsetTop - (list.clientHeight - cur.offsetHeight) / 2) : 0;
            }
            browserDraw = draw;
            search.addEventListener('input', function () { pageStart = null; draw(false); });
            bankSelect.addEventListener('change', function () {
                bank = bankSelect.value === '' ? null : Number(bankSelect.value);
                category = '';
                catByPart[pid] = '';
                pageStart = null;
                draw(false);
            });
            prevPage.addEventListener('click', function () { pageStart = Math.max(0, shownWindow.start - LIMIT); draw(false); });
            nextPage.addEventListener('click', function () { pageStart = shownWindow.end; draw(false); });
            cats.addEventListener('click', function (e) {
                var b = e.target.closest ? e.target.closest('.pp-cat') : null;
                if (!b) return;
                category = b.getAttribute('data-cat') || '';
                catByPart[pid] = category;
                pageStart = null;
                draw(false);
            });
            closeB.addEventListener('click', closeBrowser);
            browserEl.onkeydown = function (e) {
                if (e.key === 'Escape') { e.stopPropagation(); closeBrowser(); return; }
                // Frecce su/giu' tra ricerca e voci dell'elenco; Invio sulla voce = scelta (pulsante nativo).
                if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
                var items = Array.prototype.slice.call(list.querySelectorAll('.pp-inst'));
                if (!items.length) return;
                var i = items.indexOf(root.document.activeElement);
                var next = null;
                if (e.target === search) next = e.key === 'ArrowDown' ? (list.querySelector('.pp-inst.is-selected') || items[0]) : null;
                else if (i >= 0) next = e.key === 'ArrowDown' ? items[Math.min(items.length - 1, i + 1)] : (i === 0 ? search : items[i - 1]);
                if (next) { next.focus(); e.preventDefault(); }
            };
            list.addEventListener('click', function (e) {
                if (e.target.closest && e.target.closest('[data-retry]')) {
                    instrumentsStore.load(true).then(function () { if (browserOpen) draw(false); });
                    draw(false);
                    return;
                }
                var st = e.target.closest ? e.target.closest('.pp-star') : null;
                if (st) {
                    setKeys('soundFavs', toggleKey(getKeys('soundFavs'), st.getAttribute('data-fav')));
                    draw(true);
                    var again = list.querySelector('[data-fav="' + st.getAttribute('data-fav') + '"]');
                    if (again) again.focus();
                    return;
                }
                var b = e.target.closest ? e.target.closest('.pp-inst') : null;
                if (!b || pickBusy) return;
                pickBusy = true;
                b.disabled = true;
                var bank = parseInt(b.getAttribute('data-bank'), 10), prog = parseInt(b.getAttribute('data-program'), 10);
                var inst = findInstrument(instrumentsStore.list, bank, prog);
                var prevKey = browserSoundKey;
                browserSoundKey = bank + '-' + prog;     // scelto qui: l'elenco non deve saltare per ricentrarsi
                patchPart({ sound: { bank: bank, program: prog, name: inst ? inst.name.slice(0, 64) : null } }, tx('part_panel.suono_cambiato')).then(function (r) {
                    pickBusy = false;
                    if (!(r && r.ok)) browserSoundKey = prevKey;
                    if (r && r.ok) {
                        setKeys('soundRecents', pushRecent(getKeys('soundRecents'), soundKeyOf(bank, prog)));
                        if (activeKit(curPart())) setKit(null);  // un kit del SoundFont: il kit MatSynth lascia il posto
                        closeBrowser(); return;                  // scelto: l'elenco si chiude (fase 3)
                        draw(true);     // resta aperto: si provano altri suoni di fila
                        var cur = list.querySelector('.is-selected');
                        if (cur) cur.focus();
                    } else b.disabled = false;
                });
            });
            draw(false);
            instrumentsStore.load(!instrumentsStore.loaded && !instrumentsStore.loading ? true : false).then(function () { if (browserOpen && pid === partId) draw(false); });
            if (!docked) focusSearchIfFine(search);
        }

        /* Elenco dei preset di Mug-73: stesso aspetto e stessi comandi del browser FluidSynth (ricerca, gruppi,
         * elenco centrato sul suono in uso, scelta senza chiudere), dati da mug73Store. */
        function openMug73Browser(pid, search, cats, info, list, closeB) {
            search.placeholder = tx('part_panel.cerca_suono_o_categoria');
            search.setAttribute('aria-label', tx('part_panel.cerca_un_suono_di_mug'));
            cats.setAttribute('aria-label', tx('part_panel.gruppi_di_suoni_di_mug'));
            list.setAttribute('aria-label', tx('part_panel.suoni_di_mug_73'));
            browserEl.appendChild(note(tx('part_panel.mug_73_e_un_solo'), 'pp-browserinfo'));
            browserEl.appendChild(search);
            browserEl.appendChild(cats);
            browserEl.appendChild(info);
            browserEl.appendChild(list);
            var group = catByPart['m' + pid] || '';
            var pickBusy = false;
            function draw(keepScroll) {
                var p = curPart();
                var oldTop = list.scrollTop;
                list.textContent = '';
                cats.textContent = '';
                if (!mug73Store.loaded) {
                    info.textContent = mug73Store.loading ? tx('part_panel.lettura_dei_suoni_di_mug') : (mug73Store.error || tx('part_panel.elenco_non_ancora_letto'));
                    if (!mug73Store.loading) list.appendChild(el('li', null, [el('button', { type: 'button', class: 'pp-btn', 'data-retry': '1', text: tx('part_panel.riprova') })]));
                    return;
                }
                var groups = mug73Groups(mug73Store.list);
                if (group && !groups.some(function (g) { return g.id === group; })) group = '';
                [{ id: '', label: tx('part_panel.tutti') }].concat(groups).forEach(function (g) {
                    cats.appendChild(el('button', { type: 'button', class: 'pp-cat', 'data-cat': g.id, 'aria-pressed': g.id === group ? 'true' : 'false',
                        text: g.label + (g.count ? ' ' + g.count : '') }));
                });
                var items = filterMug73(mug73Store.list, search.value, group);
                var curKey = p && p.sound ? mug73Key(p.sound) : '';
                info.textContent = items.length ? items.length + (items.length === 1 ? tx('part_panel.suono_2') : tx('part_panel.suoni')) : tx('part_panel.nessun_suono_corrisponde');
                items.forEach(function (it) {
                    var sel = mug73Key(it) === curKey;
                    var sub = i18n.mugCategory(String(it.category || '')).split('/').slice(1).join('/');
                    list.appendChild(el('li', { class: 'pp-instrow' }, [el('button', { type: 'button', class: 'pp-inst' + (sel ? ' is-selected' : ''), 'aria-current': sel ? 'true' : null,
                        'data-key': mug73Key(it) }, [
                        el('span', { class: 'pp-inst-mark', 'aria-hidden': 'true', text: sel ? '✓' : '' }),
                        el('span', { class: 'pp-inst-name', text: i18n.mugName(it.name) }),
                        el('small', { class: 'pp-inst-num', text: sub || i18n.mugCategory(it.category) })])]));
                });
                if (keepScroll) { list.scrollTop = oldTop; return; }
                var cur = list.querySelector('.is-selected');
                list.scrollTop = cur ? Math.max(0, cur.offsetTop - (list.clientHeight - cur.offsetHeight) / 2) : 0;
            }
            browserDraw = draw;
            search.addEventListener('input', function () { draw(false); });
            cats.addEventListener('click', function (e) {
                var b = e.target.closest ? e.target.closest('.pp-cat') : null;
                if (!b) return;
                group = b.getAttribute('data-cat') || '';
                catByPart['m' + pid] = group;
                draw(false);
            });
            closeB.addEventListener('click', closeBrowser);
            browserEl.onkeydown = function (e) {
                if (e.key === 'Escape') { e.stopPropagation(); closeBrowser(); return; }
                if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
                var items = Array.prototype.slice.call(list.querySelectorAll('.pp-inst'));
                if (!items.length) return;
                var i = items.indexOf(root.document.activeElement);
                var next = null;
                if (e.target === search) next = e.key === 'ArrowDown' ? (list.querySelector('.pp-inst.is-selected') || items[0]) : null;
                else if (i >= 0) next = e.key === 'ArrowDown' ? items[Math.min(items.length - 1, i + 1)] : (i === 0 ? search : items[i - 1]);
                if (next) { next.focus(); e.preventDefault(); }
            };
            list.addEventListener('click', function (e) {
                if (e.target.closest && e.target.closest('[data-retry]')) {
                    mug73Store.load(true).then(function () { if (browserOpen) draw(false); });
                    draw(false);
                    return;
                }
                var b = e.target.closest ? e.target.closest('.pp-inst') : null;
                if (!b || pickBusy) return;
                var key = b.getAttribute('data-key');
                var it = mug73Store.list.filter(function (x) { return mug73Key(x) === key; })[0];
                if (!it) return;
                pickBusy = true;
                b.disabled = true;
                var prevKey = browserSoundKey;
                browserSoundKey = 'm' + key;
                patchPart({ sound: mug73Body(it) }, tx('part_panel.suono_di_mug_73_cambiato')).then(function (r) {
                    pickBusy = false;
                    if (!(r && r.ok)) { browserSoundKey = prevKey; b.disabled = false; return; }
                    closeBrowser(); return;                  // scelto: l'elenco si chiude (fase 3)
                    draw(true);
                    var cur = list.querySelector('.is-selected');
                    if (cur) cur.focus();
                });
            });
            draw(false);
            mug73Store.load(false).then(function () { if (browserOpen && pid === partId) draw(false); });
            if (!docked) focusSearchIfFine(search);
        }

        /* Elenco dei suoni dell'organo: registrazioni di setBfree e i tuoi preset (organ_panel.js), stesso aspetto del
         * browser di Mug-73. La scelta applica il preset (POST /api/organ/presets/apply); i tuoi si cancellano qui. */
        function openOrganBrowser(pid, search, cats, info, list, closeB) {
            var OP = root.MatSynth.organPanel, store = OP.presets;
            search.placeholder = tx('organ.cerca_suono');
            search.setAttribute('aria-label', tx('organ.cerca_suono'));
            cats.setAttribute('aria-label', tx('organ.gruppi_suoni'));
            list.setAttribute('aria-label', tx('organ.suoni'));
            browserEl.appendChild(note(tx('organ.suoni_aiuto'), 'pp-browserinfo'));
            browserEl.appendChild(search);
            browserEl.appendChild(cats);
            browserEl.appendChild(info);
            browserEl.appendChild(list);
            var group = catByPart['o' + pid] || '';
            var pickBusy = false;
            function draw(keepScroll) {
                var oldTop = list.scrollTop;
                list.textContent = '';
                cats.textContent = '';
                if (!store.loaded) {
                    info.textContent = store.loading ? tx('organ.preset_lettura') : (store.error || tx('part_panel.elenco_non_ancora_letto'));
                    if (!store.loading) list.appendChild(el('li', null, [el('button', { type: 'button', class: 'pp-btn', 'data-retry': '1', text: tx('part_panel.riprova') })]));
                    return;
                }
                var groups = OP.presetGroups(store.list, store.groups);
                if (group && !groups.some(function (g) { return g.id === group; })) group = '';
                [{ id: '', label: tx('part_panel.tutti') }].concat(groups).forEach(function (g) {
                    cats.appendChild(el('button', { type: 'button', class: 'pp-cat', 'data-cat': g.id, 'aria-pressed': g.id === group ? 'true' : 'false',
                        text: g.label + (g.count ? ' ' + g.count : '') }));
                });
                var items = OP.filterPresets(store.list, search.value, group);
                var curId = store.current ? store.current.id : '';
                info.textContent = items.length ? items.length + (items.length === 1 ? tx('part_panel.suono_2') : tx('part_panel.suoni')) : tx('part_panel.nessun_suono_corrisponde');
                items.forEach(function (it) {
                    var sel = it.id === curId;
                    var row = [el('button', { type: 'button', class: 'pp-inst' + (sel ? ' is-selected' : ''), 'aria-current': sel ? 'true' : null, 'data-id': it.id }, [
                        el('span', { class: 'pp-inst-mark', 'aria-hidden': 'true', text: sel ? '✓' : '' }),
                        el('span', { class: 'pp-inst-name', text: it.name + (sel && store.current.modified ? ' *' : '') }),
                        el('small', { class: 'pp-inst-num', text: OP.presetGroups([it])[0].label })])];
                    if (it.user) row.push(el('button', { type: 'button', class: 'pp-btn pp-inst-del', 'data-del': it.id,
                        'aria-label': tx('organ.preset_cancella', { name: it.name }), title: tx('organ.preset_cancella', { name: it.name }) },
                        [el('i', { class: 'fas fa-trash-alt', 'aria-hidden': 'true' })]));
                    list.appendChild(el('li', { class: 'pp-instrow' }, row));
                });
                if (keepScroll) { list.scrollTop = oldTop; return; }
                var cur = list.querySelector('.is-selected');
                list.scrollTop = cur ? Math.max(0, cur.offsetTop - (list.clientHeight - cur.offsetHeight) / 2) : 0;
            }
            browserDraw = draw;
            search.addEventListener('input', function () { draw(false); });
            cats.addEventListener('click', function (e) {
                var b = e.target.closest ? e.target.closest('.pp-cat') : null;
                if (!b) return;
                group = b.getAttribute('data-cat') || '';
                catByPart['o' + pid] = group;
                draw(false);
            });
            closeB.addEventListener('click', closeBrowser);
            browserEl.onkeydown = function (e) {
                if (e.key === 'Escape') { e.stopPropagation(); closeBrowser(); return; }
                if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
                var items = Array.prototype.slice.call(list.querySelectorAll('.pp-inst'));
                if (!items.length) return;
                var i = items.indexOf(root.document.activeElement);
                var next = null;
                if (e.target === search) next = e.key === 'ArrowDown' ? (list.querySelector('.pp-inst.is-selected') || items[0]) : null;
                else if (i >= 0) next = e.key === 'ArrowDown' ? items[Math.min(items.length - 1, i + 1)] : (i === 0 ? search : items[i - 1]);
                if (next) { next.focus(); e.preventDefault(); }
            };
            list.addEventListener('click', function (e) {
                if (e.target.closest && e.target.closest('[data-retry]')) {
                    store.load(api, true).then(function () { if (browserOpen) draw(false); });
                    draw(false);
                    return;
                }
                var del = e.target.closest ? e.target.closest('[data-del]') : null;
                if (del) { deleteOrganPreset(del.getAttribute('data-del')); return; }
                var b = e.target.closest ? e.target.closest('.pp-inst') : null;
                if (!b || pickBusy) return;
                var it = store.list[OP.presetIndex(store.list, b.getAttribute('data-id'))];
                if (!it) return;
                pickBusy = true;
                b.disabled = true;
                var prevKey = browserSoundKey;
                browserSoundKey = 'o' + it.id;
                applyOrgan(it, pid).then(function (r) {
                    pickBusy = false;
                    if (!r.ok) { browserSoundKey = prevKey; b.disabled = false; return; }
                    if (!docked) { closeBrowser(); return; }
                    draw(true);
                });
            });
            draw(false);
            store.load(api, false).then(function () { if (browserOpen && pid === partId) draw(false); });
            if (!docked) focusSearchIfFine(search);
        }

        function deleteOrganPreset(id) {
            var store = organPresets();
            var it = store.list[root.MatSynth.organPanel.presetIndex(store.list, id)];
            if (!it) return;
            var dlg = root.MatSynth.dialogs;
            var ask = dlg ? dlg.choice({ title: tx('organ.preset_cancella', { name: it.name }), body: tx('organ.preset_cancella_aiuto'), dismissId: 'no',
                actions: [{ id: 'ok', label: tx('organ.preset_cancella_ok'), kind: 'danger' }, { id: 'no', label: tx('part_panel.annulla') }] })
                : Promise.resolve(root.confirm && root.confirm(tx('organ.preset_cancella', { name: it.name })) ? 'ok' : 'no');
            ask.then(function (c) {
                if (c !== 'ok' || dead) return;
                store.remove(api, id).then(function (r) {
                    if (dead) return;
                    if (!r.ok) { say(errorText(r), 'error'); return; }
                    say(tx('organ.preset_cancellato', { name: it.name }), 'ok');
                });
            });
        }

        /* ── schede ── */
        function selectTab(name) {
            activeTab = name;
            TABS.forEach(function (t) {
                var tab = tabsEl.querySelector('#' + u + '-tab-' + t.id);
                var on = t.id === name;
                tab.setAttribute('aria-selected', on ? 'true' : 'false');
                tab.tabIndex = on ? 0 : -1;
                panes[t.id].hidden = !on;
            });
            if (name === 'routing' && !devicesStore.loaded) devicesStore.load(false);
        }

        /* ── eventi (delegati sul contenitore: un listener per tipo, rimossi in destroy; le manopole hanno i propri) ── */
        function onClick(e) {
            var tab = e.target.closest ? e.target.closest('.pp-tab') : null;
            if (tab) { selectTab(tab.dataset.tab); return; }
            if (e.target.closest && e.target.closest('.pp-step')) { stepSound(e.target.closest('.pp-step-next') ? 1 : -1); return; }
            if (e.target.closest && e.target.closest('.pp-change')) { toggleBrowser(); return; }
            if (e.target.closest && e.target.closest('.pp-alert')) selectTab('routing');
        }

        function onKey(e) {
            if (!e.target.classList || !e.target.classList.contains('pp-tab')) return;
            if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
                var ids = TABS.map(function (t) { return t.id; });
                var i = ids.indexOf(e.target.dataset.tab);
                var next = ids[(i + (e.key === 'ArrowRight' ? 1 : ids.length - 1)) % ids.length];
                selectTab(next);
                container.querySelector('#' + u + '-tab-' + next).focus();
                e.preventDefault();
            }
        }

        container.addEventListener('click', onClick);
        container.addEventListener('keydown', onKey);

        var unsub = state ? state.subscribe('parts', function (value, domain, meta) {
            readRuntime(value);
            if (meta && meta.origin === u) return;
            if (meta && meta.part_id !== undefined && meta.part_id !== partId) return;
            refresh();
        }) : function () {};
        var unsubKit = state ? state.subscribe('drumkit', function () {
            if (dead) return;
            refresh();
            if (browserOpen && browserDraw) browserDraw(true);
        }) : function () {};
        var unsubInst = onStore('instruments', function () { if (dead) return; refresh(); if (browserOpen && browserDraw) browserDraw(false); });
        var unsubDev = onStore('devices', function () { if (!dead) refresh(); });
        var unsubMug = onStore('mug73', function () { if (!dead && browserOpen && browserDraw) browserDraw(true); });
        // Preset dell'organo: titolo del suono e menu seguono il preset in uso e l'elenco (evento del server).
        var op0 = organPresets();
        var unsubOrgan = op0 ? op0.on(function () {
            if (dead) return;
            refresh();
            if (browserOpen && browserDraw && isOrgan(curPart())) browserDraw(true);
        }) : function () {};
        if (op0 && api && isOrgan(curPart())) op0.load(api, false);
        // Il registro dispositivi serve a conoscere i `controls` di una parte esterna: si legge una volta.
        var p0 = curPart();
        if (isExternal(p0) && !devicesStore.loaded) devicesStore.load(false);

        refresh();

        return {
            setPart: function (id) {
                if (!Number.isInteger(id) || id < 0 || id > 15 || id === partId) { if (id === partId) refresh(); return; }
                coal.flush();          // eventuale ultimo valore ancora in coda va alla parte precedente
                if (browserOpen && !docked) closeBrowser();
                partId = id;
                pendingIdx = null; stepInFlight = false; stepToken += 1;
                dragging = {};
                routingTouched = false;
                say('', 'info');
                var p = curPart();
                if (isExternal(p) && !devicesStore.loaded) devicesStore.load(false);
                if (isOrgan(p) && op0 && api) op0.load(api, false);
                sig = null;
                refresh();
            },
            getPart: function () { return partId; },
            step: function (dir) { stepSound(dir > 0 ? 1 : -1); },          // scorciatoie [ ] della vista Suona
            // Apre il menu dei suoni (scorciatoia "/" di Suona, riga del suono in Studio); fuoco sulla ricerca col mouse.
            openSearch: function () {
                var part = curPart();
                if (!part || !hasSoundList(part)) return;
                if (!docked) { if (!browserOpen) openBrowser(); }
                else {
                    if (!browserOpen) openBrowser();
                    if (!dockHost.classList.contains('is-open')) { dockHost.classList.add('is-open'); changeBtn.setAttribute('aria-expanded', 'true'); }
                }
                var s = browserEl.querySelector('.pp-search');
                if (s) focusSearchIfFine(s);
            },
            refresh: refresh,
            destroy: function () {
                dead = true;
                coal.flush();
                container.removeEventListener('click', onClick);
                container.removeEventListener('keydown', onKey);
                unsub(); unsubInst(); unsubDev(); unsubMug(); unsubOrgan(); unsubKit();
                if (epUi) { epUi.destroy(); epUi = null; }
                destroySends();
                mountedCount = Math.max(0, mountedCount - 1);
                clearTimeout(statusTimer);
                container.textContent = '';
                container.classList.remove('pp');
                if (docked) { dockHost.textContent = ''; dockHost.classList.remove('is-open'); }
            }
        };
    }

    function mount(container, opts) {
        opts = opts || {};
        if (!container) throw new Error(tx('part_panel.partpanel_mount_container_mancante'));
        return mountModern(container, opts);
    }

    return {
        mount: mount, panLabel: panLabel, clampCC: clampCC, THROTTLE_MS: THROTTLE_MS,
        createKnob: createKnob, knobFromDrag: knobFromDrag, knobKey: knobKey, knobArc: knobArc, knobClamp: knobClamp,
        // Parte pura e archivi condivisi (usati da live.js / library_scenes.js e dai test)
        parseInstruments: parseInstruments, filterInstruments: filterInstruments, findInstrument: findInstrument,
        instrumentCategory: instrumentCategory, instrumentCategories: instrumentCategories, instrumentBanks: instrumentBanks,
        indexOfInstrument: indexOfInstrument, stepIndex: stepIndex, windowAround: windowAround,
        soundKeyOf: soundKeyOf, toggleKey: toggleKey, pushRecent: pushRecent, pickByKeys: pickByKeys, RECENT_MAX: RECENT_MAX,
        parseMidiField: parseMidiField, allowedControls: allowedControls, destinationLabel: destinationLabel,
        soundTitle: soundTitle, isDrumChannel: isDrumChannel, activeKit: activeKit, describeNotes: describeNotes, isMug73: isMug73, hasSoundList: hasSoundList, mug73Key: mug73Key, mug73Index: mug73Index,
        mug73Groups: mug73Groups, filterMug73: filterMug73, mug73Body: mug73Body, mug73: mug73Store, openMug73Panel: openMug73Panel, buildRoutingPatch: buildRoutingPatch,
        draftFromPart: draftFromPart, errorText: errorText, createCoalescer: createCoalescer, statusText: statusText,
        isExternal: isExternal,
        instruments: instrumentsStore, devices: devicesStore, onStore: onStore,
        runtimeFor: function (id) { return runtimeCache[id] || null; }
    };
});
