/* MatSynth - state.js
 * Stato condiviso lato client (UNA sola sorgente per pagina) e selezione esplicita (contracts.md 6.8, 9).
 * Il backend resta autoritativo: qui si tiene solo la copia dell'ultimo snapshot/evento ricevuto.
 * Domini: connection, transport, daw, parts, scene, project, soundfont, drumkit, ports, selection, prefs, clock.
 * `transport` notifica solo i cambi veri (Play, Stop, Rec, BPM, posizione da uno snapshot); la posizione che
 * avanza durante Play/Rec e' l'orologio (`clock`): i tick del server (pochi al secondo) lo correggono e le viste
 * la leggono a ogni fotogramma con clockNow()/onFrame(), senza ridisegnare altro.
 * Modulo puro (nessun DOM, storage iniettabile) per testarlo sotto Node. */
(function (root, factory) {
    'use strict';
    if (typeof module === 'object' && module.exports) module.exports = { createState: factory };
    if (typeof window !== 'undefined' && root === window) {
        var storage = null;
        try { storage = root.localStorage; } catch (e) { storage = null; }   // accesso puo' lanciare (finestra privata)
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.createState = factory;
        root.MatSynth.state = factory({ storage: storage });
    }
})(typeof window !== 'undefined' ? window : this, function createState(env) {
    'use strict';
    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : window.MatSynth.i18n).t;    // testi: cartella static/lang
    env = env || {};

    var PREFS_KEY = 'matsynth.prefs.v1';
    var SELECTION_KINDS = ['none', 'track', 'clip', 'range', 'notes', 'events'];
    var DOMAINS = ['connection', 'transport', 'daw', 'parts', 'scene', 'project', 'soundfont', 'drumkit', 'ports', 'selection', 'prefs', 'clock'];
    // Orologio del trasporto: posizione stimata tra un tick e l'altro. Scarto piccolo = correzione dolce (niente
    // saltelli a ogni tick), grande = salto (stop, spostamento, giro del loop). Senza tick la stima si ferma
    // dopo CLOCK_MAX_AHEAD_S (socket bloccato: la barra non scappa avanti).
    var CLOCK_SNAP_S = 0.03, CLOCK_MAX_AHEAD_S = 0.6;
    // Tick con l'ora del Pi (`pm`): il ritardo di rete non e' piu' un errore di posizione. Salto solo oltre
    // CLOCK_JUMP_S (stop, spostamento); sotto, la velocita' dell'orologio cambia al massimo di CLOCK_RATE_MAX.
    var CLOCK_JUMP_S = 0.15, CLOCK_RATE_MAX = 0.04, CLOCK_CATCH_S = 0.25, SKEW_WINDOW_MS = 8000;
    function nowMs() { return env.now ? env.now() : (typeof performance !== 'undefined' && performance.now ? performance.now() : Date.now()); }

    function emptySelection() {
        return { kind: 'none', track: null, clip_ids: [], start_beat: null, end_beat: null,
                 notes: [], event_indices: [], revision: null };
    }

    var data = {
        connection: { connected: false, ever_connected: false, since: null, last_error: null },
        transport: { is_playing: false, is_recording: false, bpm: 120, beats_per_measure: 4, beat_unit: 4, position: 0 },
        daw: null,
        parts: null,                 // {source:'api'|'legacy', items:[{part_id, sound, cc, ...}], conflicts, runtime}
        scene: { scene_id: null, name: null, dirty: false },
        project: { id: null, name: null, dirty: false, file_stat: null },
        soundfont: null,
        drumkit: null,               // {kit: null|'pearl'|..., kits: [{id, name, available}]} (batteria del canale 10)
        ports: null,
        selection: emptySelection(),
        prefs: {},
        clock: { pos: 0, at: 0, playing: false }
    };
    var skew = createSkew();
    var lastShown = 0;              // ultima posizione data alle viste: in avanti soltanto, tranne nei salti

    var subs = {};   // dominio -> array di funzioni
    DOMAINS.forEach(function (d) { subs[d] = []; });

    function checkDomain(d) {
        if (DOMAINS.indexOf(d) < 0) throw new Error(tx('state.dominio_sconosciuto', { d: d }));
    }

    function notify(domain, meta) {
        // Copia: un subscriber puo' annullare l'iscrizione durante la notifica.
        var list = subs[domain].slice();
        for (var i = 0; i < list.length; i++) {
            try { list[i](data[domain], domain, meta || {}); }
            catch (e) { if (typeof console !== 'undefined') console.error('[state] subscriber', domain, e); }
        }
    }

    function get(domain) { checkDomain(domain); return data[domain]; }

    function set(domain, value, meta) {
        checkDomain(domain);
        data[domain] = value;
        notify(domain, meta);
    }

    // Merge superficiale; notifica solo se qualche campo e' realmente cambiato
    // (i tick a 10-20 Hz non devono svegliare i subscriber senza motivo).
    function patch(domain, partial, meta) {
        checkDomain(domain);
        var cur = data[domain] || {};
        var changed = false;
        var next = {};
        Object.keys(cur).forEach(function (k) { next[k] = cur[k]; });
        Object.keys(partial).forEach(function (k) {
            if (next[k] !== partial[k]) { next[k] = partial[k]; changed = true; }
        });
        if (!changed) return false;
        data[domain] = next;
        notify(domain, meta);
        return true;
    }

    function subscribe(domain, fn) {
        checkDomain(domain);
        subs[domain].push(fn);
        var active = true;
        return function unsubscribe() {
            if (!active) return;
            active = false;
            var i = subs[domain].indexOf(fn);
            if (i >= 0) subs[domain].splice(i, 1);
        };
    }

    function subscriberCount(domain) { return subs[domain].length; }

    // ── Trasporto e stato DAW ───────────────────────────────────────────────
    function clipIdsOf(daw, track) {
        var ids = {};
        if (!daw || !daw.clips) return ids;
        Object.keys(daw.clips).forEach(function (t) {
            if (track !== null && track !== undefined && String(t) !== String(track)) return;
            (daw.clips[t] || []).forEach(function (c) { ids[c.id] = true; });
        });
        return ids;
    }

    // 6.8: a ogni nuova revision, note/eventi invalidati, clip filtrati su quelli esistenti, range conservato.
    function applyRevisionToSelection(daw) {
        var sel = data.selection;
        if (daw.revision === undefined || daw.revision === null) return;
        if (sel.kind === 'none' || sel.revision === daw.revision) return;
        var next = JSON.parse(JSON.stringify(sel));
        next.notes = [];
        next.event_indices = [];
        var alive = clipIdsOf(daw, sel.track);
        next.clip_ids = sel.clip_ids.filter(function (id) { return alive[id]; });
        if (next.items) {
            // Gruppo su piu' tracce: restano le clip che esistono ancora (gli ID sono unici nel progetto).
            var all = clipIdsOf(daw, null);
            next.items = next.items.filter(function (it) { return all[it.id]; });
            if (next.items.length && !next.clip_ids.length) next.track = next.items[0].track;
            next.clip_ids = next.items.filter(function (it) { return it.track === next.track; }).map(function (it) { return it.id; });
            if (!next.items.some(function (it) { return it.track !== next.track; })) delete next.items;
        }
        if (next.kind === 'clip' && next.clip_ids.length === 0) next.kind = sel.track !== null ? 'track' : 'none';
        if ((next.kind === 'notes' || next.kind === 'events')) next.kind = sel.track !== null ? 'track' : 'none';
        next.revision = daw.revision;
        var changed = JSON.stringify(next) !== JSON.stringify(sel);
        data.selection = next;
        if (changed) notify('selection', { reason: 'revision' });
    }

    // Puri (provati sotto Node): posizione dell'orologio a `t` ms, e prossimo stato dopo un tick.
    // Con loop ([inizio, fine] in secondi) la stima torna all'inizio a fine giro, come fa il Pi.
    function wrapLoop(p, loop) {
        if (!loop || !(loop[1] > loop[0]) || p < loop[1]) return p;
        return loop[0] + ((p - loop[1]) % (loop[1] - loop[0]));
    }
    function clockAt(c, t) {
        if (!c || !c.playing) return c ? c.pos : 0;
        var el = Math.min(CLOCK_MAX_AHEAD_S, Math.max(0, (t - c.at) / 1000));
        return wrapLoop(c.pos + el * (c.rate || 1), c.loop);
    }
    // Scarto tra l'orologio del Pi e quello della pagina: il pacchetto piu' veloce degli ultimi secondi e' quello
    // vero, gli altri sono in ritardo. -> ora (della pagina, ms) in cui valeva la posizione del tick.
    function createSkew() {
        var samples = [], lastPm = -1;
        return {
            at: function (pm, t) {
                var pmMs = pm * 1000;
                if (pmMs < lastPm) samples = [];                       // il Pi ha ripreso a contare da capo
                lastPm = pmMs;
                samples.push({ at: t, v: t - pmMs });
                while (samples.length && samples[0].at < t - SKEW_WINDOW_MS) samples.shift();
                var min = Infinity;
                for (var i = 0; i < samples.length; i++) if (samples[i].v < min) min = samples[i].v;
                return pmMs + min;
            }
        };
    }
    // extra (opzionale): {at: ora della pagina in cui valeva `pos`, loop}. Senza `at` vale l'arrivo del tick.
    function nextClock(prev, pos, playing, t, extra) {
        var loop = extra && extra.loop || null;
        if (extra && extra.at !== undefined && extra.at !== null) {
            if (!playing || !prev || !prev.playing) return { pos: wrapLoop(pos + Math.max(0, t - extra.at) / 1000, loop), at: t, playing: !!playing, jump: true, loop: loop };
            var target = wrapLoop(pos + Math.max(0, t - extra.at) / 1000, loop);      // dove deve essere adesso
            var shown = clockAt(prev, t), e = target - shown;
            if (loop && loop[1] > loop[0]) {                                           // la differenza si misura lungo il giro
                var len = loop[1] - loop[0];
                e = ((e % len) + len + len / 2) % len - len / 2;
            }
            if (Math.abs(e) > CLOCK_JUMP_S) return { pos: target, at: t, playing: true, jump: true, loop: loop };
            var rate = 1 + Math.max(-CLOCK_RATE_MAX, Math.min(CLOCK_RATE_MAX, e / CLOCK_CATCH_S));
            return { pos: shown, at: t, playing: true, jump: false, rate: rate, loop: loop };
        }
        if (!playing || !prev || !prev.playing) return { pos: pos, at: t, playing: !!playing, jump: true, loop: loop };
        var pred = clockAt(prev, t), err = pos - pred;
        if (Math.abs(err) > CLOCK_SNAP_S) return { pos: pos, at: t, playing: true, jump: true, loop: loop };
        return { pos: pred + err * 0.5, at: t, playing: true, jump: false, loop: loop };
    }
    function setClock(c) {
        data.clock = c;
        if (c.jump) lastShown = c.pos;
        notify('clock');
        startFrames();
    }
    // Posizione da mostrare adesso (secondi).
    function clockNow() {
        var p = clockAt(data.clock, nowMs());
        if (data.clock.playing && p < lastShown && lastShown - p < CLOCK_JUMP_S) p = lastShown;   // la correzione dolce non torna indietro (il giro del loop si')
        lastShown = p;
        return p;
    }

    // Un solo ciclo di fotogrammi per tutta la pagina, acceso solo mentre il trasporto gira.
    var frameFns = [], framesOn = false;
    function onFrame(fn) {
        frameFns.push(fn);
        startFrames();
        return function () { var i = frameFns.indexOf(fn); if (i >= 0) frameFns.splice(i, 1); };
    }
    function startFrames() {
        var raf = env.raf || (typeof requestAnimationFrame !== 'undefined' ? requestAnimationFrame : null);
        if (framesOn || !data.clock.playing || !raf || !frameFns.length) return;
        framesOn = true;
        raf(function frame() {
            if (!data.clock.playing) { framesOn = false; return; }
            var p = clockNow();
            var list = frameFns.slice();
            for (var i = 0; i < list.length; i++) {
                try { list[i](p); } catch (e) { if (typeof console !== 'undefined') console.error('[state] frame', e); }
            }
            raf(frame);
        });
    }

    function ingestDawState(daw) {
        if (!daw || typeof daw !== 'object') return;
        data.daw = daw;
        notify('daw');
        if (typeof daw.timeline_position === 'number') {
            setClock({ pos: daw.timeline_position, at: nowMs(), playing: !!(daw.is_playing || daw.is_recording), jump: true });
        }
        patch('transport', {
            is_playing: !!daw.is_playing,
            is_recording: !!daw.is_recording,
            bpm: daw.bpm || data.transport.bpm,
            beats_per_measure: daw.beats_per_measure || data.transport.beats_per_measure,
            beat_unit: daw.beat_unit || data.transport.beat_unit,
            position: typeof daw.timeline_position === 'number' ? daw.timeline_position : data.transport.position
        });
        applyRevisionToSelection(daw);
    }

    function ingestTick(tick) {
        if (!tick || typeof tick !== 'object') return;
        // Il tick porta solo la posizione e i flag: non tocca `daw` (nessuna revisione nei tick, 9.1).
        // La posizione va all'orologio (e resta leggibile in transport.position) senza svegliare chi ascolta
        // `transport`: quelli si ridisegnano solo quando cambiano i flag o il tempo.
        var playing = !!(tick.is_playing || tick.is_recording);
        if (typeof tick.t === 'number') {
            data.transport.position = tick.t;
            var t = nowMs();
            var extra = { loop: Array.isArray(tick.loop) && tick.loop.length === 2 ? tick.loop : null };
            if (typeof tick.pm === 'number') extra.at = skew.at(tick.pm, t);
            setClock(nextClock(data.clock, tick.t, playing, t, extra));
        }
        patch('transport', {
            is_playing: !!tick.is_playing,
            is_recording: !!tick.is_recording,
            bpm: tick.bpm || data.transport.bpm,
            beats_per_measure: tick.beats_per_measure || data.transport.beats_per_measure,
            beat_unit: tick.beat_unit || data.transport.beat_unit
        }, { tick: true });
    }

    // ── Selezione (forma 6.8) ───────────────────────────────────────────────
    function setSelection(sel) {
        var next = emptySelection();
        sel = sel || {};
        if (SELECTION_KINDS.indexOf(sel.kind) < 0 && sel.kind !== undefined) {
            throw new Error(tx('state.tipo_di_selezione_non_valido', { kind: sel.kind }));
        }
        next.kind = sel.kind || 'none';
        if (next.kind !== 'none') {
            next.track = Number.isInteger(sel.track) ? sel.track : null;
            next.clip_ids = Array.isArray(sel.clip_ids) ? sel.clip_ids.slice() : [];
            next.start_beat = typeof sel.start_beat === 'number' ? sel.start_beat : null;
            next.end_beat = typeof sel.end_beat === 'number' ? sel.end_beat : null;
            next.notes = Array.isArray(sel.notes) ? sel.notes.map(function (n) { return { on_idx: n.on_idx, off_idx: n.off_idx }; }) : [];
            next.event_indices = Array.isArray(sel.event_indices) ? sel.event_indices.slice() : [];
            // Selezione multipla (studio_model.js): clip su piu' tracce e piu' tracce. Campi presenti solo se servono.
            if (Array.isArray(sel.items) && sel.items.length) next.items = sel.items.map(function (it) { return { track: it.track, id: it.id }; });
            if (Array.isArray(sel.tracks) && sel.tracks.length > 1) next.tracks = sel.tracks.slice();
            // La revisione di riferimento e' quella dello stato DAW corrente se non indicata: serve a invalidare gli indici.
            next.revision = sel.revision !== undefined ? sel.revision :
                            (data.daw && data.daw.revision !== undefined ? data.daw.revision : null);
        }
        data.selection = next;
        notify('selection');
    }

    function clearSelection() { setSelection({ kind: 'none' }); }

    // ── Parti ───────────────────────────────────────────────────────────────
    function getPart(partId) {
        var p = data.parts;
        if (!p || !Array.isArray(p.items)) return null;
        for (var i = 0; i < p.items.length; i++) if (p.items[i].part_id === partId) return p.items[i];
        return null;
    }

    // Aggiorna un CC di una parte senza scrivere sul server (l'invio e' di chi chiama). meta.origin
    // permette ai subscriber di ignorare i propri eco (es. il pannello che ha generato il cambio).
    function updatePartCC(partId, cc, value, meta) {
        var p = data.parts;
        if (!p || !Array.isArray(p.items)) {
            p = { source: 'local', items: [], conflicts: [], runtime: [] };
            data.parts = p;
        }
        // Copy-on-write: chi ha gia' letto lo snapshot precedente non lo vede cambiare di nascosto.
        var items = p.items.slice();
        var idx = -1;
        for (var i = 0; i < items.length; i++) if (items[i].part_id === partId) { idx = i; break; }
        var item = idx >= 0 ? Object.assign({}, items[idx]) : { part_id: partId };
        item.cc = Object.assign({}, item.cc || {});
        item.cc[String(cc)] = value;
        if (idx >= 0) items[idx] = item; else items.push(item);
        data.parts = Object.assign({}, p, { items: items });
        notify('parts', Object.assign({ part_id: partId, cc: cc, value: value }, meta || {}));
    }

    // Evento `parts_update` (9.2): contiene solo le parti cambiate; le altre restano com'erano.
    function mergePartsUpdate(payload) {
        if (!payload || !Array.isArray(payload.parts)) return;
        var cur = data.parts || { source: 'api', items: [], conflicts: [], runtime: [] };
        var items = cur.items.slice();
        payload.parts.forEach(function (np) {
            var idx = -1;
            for (var i = 0; i < items.length; i++) if (items[i].part_id === np.part_id) { idx = i; break; }
            if (idx >= 0) items[idx] = np; else items.push(np);
        });
        items.sort(function (a, b) { return a.part_id - b.part_id; });
        data.parts = {
            source: 'api', items: items,
            runtime: Array.isArray(payload.runtime) ? payload.runtime : cur.runtime,
            conflicts: Array.isArray(payload.conflicts) ? payload.conflicts : cur.conflicts
        };
        notify('parts', { origin: 'server' });
    }

    // ── Preferenze (localStorage con try/catch: puo' mancare o lanciare) ─────
    function loadPrefs() {
        try {
            if (!env.storage) return;
            var raw = env.storage.getItem(PREFS_KEY);
            if (raw) {
                var parsed = JSON.parse(raw);
                if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) data.prefs = parsed;
            }
        } catch (e) { /* storage assente o JSON corrotto: si riparte da preferenze vuote */ }
    }

    function getPref(key, fallback) {
        var v = data.prefs[key];
        return v === undefined ? fallback : v;
    }

    function setPref(key, value) {
        var next = Object.assign({}, data.prefs);
        next[key] = value;
        data.prefs = next;
        try { if (env.storage) env.storage.setItem(PREFS_KEY, JSON.stringify(next)); } catch (e) { /* quota/privato: resta in memoria */ }
        notify('prefs', { key: key });
    }

    loadPrefs();

    return {
        DOMAINS: DOMAINS,
        PREFS_KEY: PREFS_KEY,
        get: get,
        set: set,
        patch: patch,
        subscribe: subscribe,
        subscriberCount: subscriberCount,
        setSelection: setSelection,
        clearSelection: clearSelection,
        ingestDawState: ingestDawState,
        ingestTick: ingestTick,
        clockNow: clockNow,
        onFrame: onFrame,
        clockAt: clockAt,
        nextClock: nextClock,
        createSkew: createSkew,
        getPart: getPart,
        updatePartCC: updatePartCC,
        mergePartsUpdate: mergePartsUpdate,
        getPref: getPref,
        setPref: setPref
    };
});
