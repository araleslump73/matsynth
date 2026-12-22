/* MatSynth - band.js
 * Scheda Band (pagina sua, templates/partials/band.html): suono la tastiera e sotto suonano batteria, basso e strumento
 * (band_player.py, /api/band/live).
 *  - Accendi/Spegni grande; accesa aspetta il primo accordo, poi tiene il tempo lei (io la seguo).
 *  - Accordo che la band sente, grande, e i movimenti della battuta che si accendono a tempo.
 *  - BPM con -/+ e Tap, stile del batterista da una griglia (gli stili di studio_drums.js).
 *  - Pad delle sezioni (Intro, Strofa, Ritornello, Fill, Finale), una striscia per Batteria, Basso, Strumento e
 *    Risposta (stile o modo in vista, il resto in popover), scelta del suono per Basso/Strumento/Risposta
 *    (/api/band/sounds) e MIDI learn dei pad (/api/band/learn).
 *  - Batterista: foglio a parte con lo stesso pannello delle tracce (studio_drums.mountShared), il suono della batteria
 *    (parte 9, instrument_picker.js) e il kit Matdrum. Le scelte (`drums`) si mandano in coda, unite, senza perderne.
 *  - Leggero sul Pi: lo stato si chiede solo a band accesa e scheda Band in vista (ogni POLL_MS); il battito lo anima la
 *    pagina da se' (requestAnimationFrame), dal battito e dal BPM dell'ultima risposta, e tocca il DOM solo quando
 *    cambia movimento.
 * Parte pura in testa (provata con node --test tests/js). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.band = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var NODE = typeof module === 'object' && module.exports;
    var tx = (NODE ? require('./i18n.js') : root.MatSynth.i18n).t;
    var SD = NODE ? require('./studio_drums.js') : root.MatSynth.studioDrums;     // caricato prima (index.html)

    /* ══════════════════ Parte pura ══════════════════ */

    var BPM_MIN = 30, BPM_MAX = 300;      // i limiti della barra di trasporto
    var TAP_RESET_MS = 2000;            // pausa oltre la quale il tap ricomincia
    var TAP_KEEP = 5;                   // ultimi tocchi usati per la media

    function clampBpm(v) {
        v = Math.round(Number(v));
        if (!isFinite(v)) return null;
        return Math.max(BPM_MIN, Math.min(BPM_MAX, v));
    }

    // Tocchi (ms, crescenti) -> {taps, bpm|null}: media degli intervalli degli ultimi TAP_KEEP tocchi.
    function tap(taps, now) {
        var list = (taps || []).filter(function (t) { return now - t < TAP_RESET_MS * TAP_KEEP; });
        if (list.length && now - list[list.length - 1] > TAP_RESET_MS) list = [];
        list.push(now);
        list = list.slice(-TAP_KEEP);
        if (list.length < 2) return { taps: list, bpm: null };
        var span = (list[list.length - 1] - list[0]) / (list.length - 1);
        return { taps: list, bpm: clampBpm(60000 / span) };
    }

    // Battito (quarti dal primo accordo) adesso, da quello dell'ultima risposta e dal tempo passato.
    function beatNow(beat, bpm, elapsedMs) {
        if (beat === null || beat === undefined || !bpm) return null;
        return beat + Math.max(0, elapsedMs) / 60000 * bpm;
    }

    // Movimento della battuta (indice in pulses) in cui cade il battito `beat`.
    function pulseIndex(beat, barQ, pulses) {
        if (beat === null || beat === undefined || !barQ || !pulses || !pulses.length) return -1;
        var pos = ((beat % barQ) + barQ) % barQ;
        var idx = 0;
        for (var i = 0; i < pulses.length; i++) if (pulses[i] <= pos + 1e-6) idx = i;
        return idx;
    }

    // Accordo da mostrare: radice grande, resto (qualita', /basso) piccolo.
    function splitChord(name) {
        var m = /^([A-G][b#]?)(.*)$/.exec(name || '');
        if (!m) return { root: '', rest: '' };
        return { root: m[1], rest: m[2] };
    }

    function styleLabel(id) {
        var sd = NODE ? null : root.MatSynth.studioDrums;
        var list = sd && sd.STYLES ? sd.STYLES : [];
        for (var i = 0; i < list.length; i++) if (list[i][0] === id) return tx(list[i][1]);
        return id;
    }

    // Metri accettati dalla band (gli altri la route li rifiuta con 400): 7/8 a gruppi 2+2+3.
    var METROS = [
        { id: '4/4', num: 4, den: 4, groups: null }, { id: '3/4', num: 3, den: 4, groups: null },
        { id: '6/8', num: 6, den: 8, groups: null }, { id: '7/8', num: 7, den: 8, groups: [2, 2, 3] },
        { id: '5/4', num: 5, den: 4, groups: null }, { id: '12/8', num: 12, den: 8, groups: null }
    ];
    var ANSWER_MODES = ['pause', 'free'];
    var ANSWER_EVERY = [1, 2, 4];
    var START_MODES = ['chord', 'count'];
    var ANSWER_LENS = [0, 2, 4, 8];     // quarti; 0 = lunga come la mia frase
    var ROLL_MAX = 16;                  // rettangolini del rullo
    var BASS_STYLES = ['root', 'root5', 'octaves', 'walking', 'pedal', 'funk', 'ballad', 'phrase'];
    var BASS_KEYS = { root: 'band.basso_root', root5: 'band.basso_root5', octaves: 'band.basso_octaves',
        walking: 'band.basso_walking', pedal: 'band.basso_pedal', funk: 'band.basso_funk', ballad: 'band.basso_ballad',
        phrase: 'band.basso_phrase' };
    var DRUM_MODES = ['follow', 'own'];
    var INSTRUMENTS = [[null, 'band.strum_nessuno'], ['pad', 'band.strum_pad'], ['piano', 'band.strum_piano'],
        ['guitar', 'band.strum_guitar']];
    var SECTIONS = ['intro', 'verse', 'chorus', 'fill', 'ending'];
    var ACTIONS = ['power'].concat(SECTIONS);

    // Terzo strumento valido (pad, piano, chitarra) o null
    function instOf(v) {
        for (var i = 1; i < INSTRUMENTS.length; i++) if (INSTRUMENTS[i][0] === v) return v;
        return null;
    }

    function metroById(id) {
        for (var i = 0; i < METROS.length; i++) if (METROS[i].id === id) return METROS[i];
        return METROS[0];
    }
    function metroId(num, den) {
        for (var i = 0; i < METROS.length; i++) if (METROS[i].num === num && METROS[i].den === den) return METROS[i].id;
        return null;
    }

    /* ── Rullo della risposta: [[nota, battito], ...] (ultime <= 16) -> rettangolini in coordinate 0..1 ──
     * x dal battito (finestra di almeno 4 quarti, la piu' vecchia a sinistra), y dall'altezza (acuto in alto, almeno 12
     * semitoni di scala); w = durata nominale di un'ottavo. `key` serve a ridisegnare solo se la lista e' cambiata. */
    function cleanAnswerNotes(v) {
        if (!Array.isArray(v)) return [];
        var out = [];
        v.forEach(function (e) {
            if (!Array.isArray(e)) return;
            var n = Number(e[0]), b = Number(e[1]);
            if (e[0] === null || e[1] === null || !isFinite(n) || !isFinite(b)) return;
            out.push([n, b]);
        });
        return out.slice(-ROLL_MAX);
    }
    function rollKey(v) { return cleanAnswerNotes(v).map(function (e) { return e[0] + '@' + e[1]; }).join(','); }
    function rollModel(v) {
        var notes = cleanAnswerNotes(v);
        if (!notes.length) return { rects: [], key: '' };
        var b0 = Infinity, b1 = -Infinity, lo = Infinity, hi = -Infinity;
        notes.forEach(function (e) { b0 = Math.min(b0, e[1]); b1 = Math.max(b1, e[1]); lo = Math.min(lo, e[0]); hi = Math.max(hi, e[0]); });
        var span = Math.max(4, b1 - b0 + 0.5);
        var range = Math.max(12, hi - lo), mid = (hi + lo) / 2;
        var w = Math.min(0.8 / span, 0.2), h = Math.max(1 / (range + 2), 0.1);
        var rects = notes.map(function (e, i) {
            return { x: (e[1] - b0) / span, y: Math.max(0, Math.min(1 - h, 0.5 - (e[0] - mid) / (range + 2) - h / 2)), w: w, h: h, last: i === notes.length - 1 };
        });
        return { rects: rects, key: rollKey(notes) };
    }

    function clamp01(v, dflt) {
        v = Number(v);
        return isFinite(v) ? Math.max(0, Math.min(1, v)) : dflt;
    }

    /* ── Suoni della band (contratto: GET /api/band/sounds, POST /api/band/live {sounds:{parte: spec}}) ──
     * spec = {kind:'gm', bank, program} | {kind:'track', track} | {kind:'engine', alias} | null (predefinito). */
    var SOUND_PARTS = ['answer', 'inst', 'bass'];
    var SOUND_TABS = [['rec', 'band.snd_cons'], ['sf', 'band.snd_sf'], ['eng', 'band.snd_motori'], ['trk', 'band.snd_tracce']];

    function cleanSpec(v) {
        if (!v || typeof v !== 'object') return null;
        if (v.kind === 'gm') {
            var bank = Number(v.bank), prog = Number(v.program);
            return isFinite(bank) && isFinite(prog) ? { kind: 'gm', bank: bank, program: prog } : null;
        }
        if (v.kind === 'track') { var t = Number(v.track); return Number.isInteger(t) && t >= 0 ? { kind: 'track', track: t } : null; }
        if (v.kind === 'engine') return typeof v.alias === 'string' && v.alias ? { kind: 'engine', alias: v.alias } : null;
        return null;
    }
    function cleanSounds(v) {
        v = v && typeof v === 'object' ? v : {};
        var out = {};
        SOUND_PARTS.forEach(function (p) { out[p] = cleanSpec(v[p]); });
        return out;
    }
    function hasSounds(v) { return SOUND_PARTS.some(function (p) { return !!(v && v[p]); }); }
    // Chiave stabile per confrontare due spec ('' = predefinito).
    function specKey(spec) {
        spec = cleanSpec(spec);
        if (!spec) return '';
        return spec.kind === 'gm' ? 'gm:' + spec.bank + ':' + spec.program : spec.kind === 'track' ? 'track:' + spec.track : 'engine:' + spec.alias;
    }
    // Etichetta tradotta (chiave band.snd_<id>, o label_key del Pi); se non c'e' la traduzione, il nome grezzo.
    function trKey(key, fallback) {
        var r = key ? tx(key) : '';
        return r && r !== key ? r : fallback;
    }
    // Voce di preset del Pi -> {id, label, spec, key}.
    function presetItem(p) {
        var spec = cleanSpec(p && p.kind ? p : { kind: 'gm', bank: p && p.bank, program: p && p.program });
        if (!p || !spec) return null;
        var id = String(p.id === undefined ? specKey(spec) : p.id);
        return { id: id, label: trKey(p.label_key || 'band.snd_' + id, p.label || p.name || id), spec: spec, key: specKey(spec) };
    }
    function nameOf(e, dflt) { return String(e && (e.label || e.name || e.title) || dflt); }
    // Risposta di /api/band/sounds + parte -> elenchi per le quattro schede del popover (tollerante sui campi).
    function soundModel(data, part) {
        data = data && typeof data === 'object' ? data : {};
        var presets = data.presets && Array.isArray(data.presets[part]) ? data.presets[part] : [];
        var sf = (Array.isArray(data.soundfont) ? data.soundfont : []).map(function (e) {
            var spec = cleanSpec({ kind: 'gm', bank: e && e.bank !== undefined ? e.bank : 0, program: e && e.program });
            if (!spec) return null;
            return { id: specKey(spec), label: nameOf(e, 'GM ' + spec.program), sub: spec.bank + ':' + spec.program, spec: spec, key: specKey(spec) };
        }).filter(Boolean);
        var eng = (Array.isArray(data.engines) ? data.engines : []).map(function (e) {
            var alias = typeof e === 'string' ? e : e && (e.alias || e.id);
            var spec = cleanSpec({ kind: 'engine', alias: alias });
            return spec ? { id: spec.alias, label: typeof e === 'string' ? e : nameOf(e, spec.alias), sub: '', spec: spec, key: specKey(spec) } : null;
        }).filter(Boolean);
        var trk = (Array.isArray(data.tracks) ? data.tracks : []).map(function (e) {
            var n = e && typeof e === 'object' ? (e.track !== undefined ? e.track : e.index) : e;
            var spec = cleanSpec({ kind: 'track', track: n });
            return spec ? { id: 'track' + spec.track, label: e && typeof e === 'object' ? nameOf(e, tx('band.snd_traccia_n', { n: spec.track + 1 })) : tx('band.snd_traccia_n', { n: spec.track + 1 }),
                sub: '', spec: spec, key: specKey(spec) } : null;
        }).filter(Boolean);
        return { rec: presets.map(presetItem).filter(Boolean), sf: sf, eng: eng, trk: trk };
    }
    // Filtro di ricerca (parole del testo in qualunque ordine, senza maiuscole) sulle voci del SoundFont.
    function filterSounds(list, q) {
        var words = String(q || '').toLowerCase().split(/\s+/).filter(Boolean);
        if (!words.length) return list;
        return list.filter(function (e) {
            var hay = (e.label + ' ' + (e.sub || '')).toLowerCase();
            return words.every(function (w) { return hay.indexOf(w) >= 0; });
        });
    }
    // Testo sul pulsante Suono: etichetta del Pi (sound_labels), se no la voce nota, se no una descrizione della spec.
    function soundLabel(part, sounds, labels, model) {
        var spec = sounds && sounds[part] ? cleanSpec(sounds[part]) : null;
        if (!spec) return tx('band.snd_default');
        var l = labels && labels[part];
        if (typeof l === 'string' && l) return l;
        var lists = model ? [model.rec, model.sf, model.eng, model.trk] : [];
        var key = specKey(spec);
        for (var i = 0; i < lists.length; i++) for (var j = 0; j < lists[i].length; j++) if (lists[i][j].key === key) return lists[i][j].label;
        return spec.kind === 'gm' ? 'GM ' + spec.bank + ':' + spec.program : spec.kind === 'engine' ? spec.alias : tx('band.snd_traccia_n', { n: spec.track + 1 });
    }

    /* ── Batterista: le scelte fatte (stesso formato di `drum_overrides` del Pi) ──
     * Solo quelle toccate; in una modifica (`patch`) una chiave a null vuol dire "torna al valore di base". */
    var DRUM_UNIT = ['complexity', 'loudness', 'fill', 'ghosts', 'rolls', 'swing', 'humanizer', 'dynamics', 'cymbals',
        'vol_kick', 'vol_snare', 'vol_hihat', 'vol_ride', 'vol_toms', 'vol_perc'];
    var KIT_PARTS = ['kick_snare', 'toms', 'hats_ride', 'percussion'];

    function cleanDrums(v) {
        var out = {};
        if (!v || typeof v !== 'object') return out;
        DRUM_UNIT.forEach(function (k) {
            if (typeof v[k] === 'number' && v[k] >= 0 && v[k] <= 1) out[k] = v[k];
        });
        if (SD.CHARACTERS.some(function (c) { return c[0] === v.drummer; })) out.drummer = v.drummer;
        if (SD.PACES.some(function (p) { return p[0] === v.pace; })) out.pace = v.pace;
        var kit = {};
        KIT_PARTS.forEach(function (k) { if (v.kit && typeof v.kit[k] === 'boolean') kit[k] = v.kit[k]; });
        if (Object.keys(kit).length) out.kit = kit;
        return out;
    }
    // Coda delle modifiche da mandare: `patch` sopra `queue`, i null restano (vanno detti al Pi).
    function queueDrumPatch(queue, patch) {
        var out = Object.assign({}, queue);
        Object.keys(patch || {}).forEach(function (k) {
            out[k] = k === 'kit' && patch.kit ? Object.assign({}, out.kit, patch.kit) : patch[k];
        });
        return out;
    }
    // Modifica applicata a scelte o impostazioni: un null toglie la chiave (con `keepNull` la lascia com'era).
    function mergeDrums(cur, patch, keepNull) {
        var out = Object.assign({}, cur);
        Object.keys(patch || {}).forEach(function (k) {
            if (patch[k] === null) { if (!keepNull) delete out[k]; }
            else out[k] = k === 'kit' ? Object.assign({}, out.kit, patch.kit) : patch[k];
        });
        return out;
    }
    // Vero se le scelte del Pi contengono gia' tutte quelle locali.
    function drumsCovered(server, local) {
        return Object.keys(local || {}).every(function (k) {
            if (k === 'kit') return Object.keys(local.kit).every(function (p) { return !!server.kit && server.kit[p] === local.kit[p]; });
            return typeof local[k] === 'number' ? Math.abs(server[k] - local[k]) < 1e-3 : server[k] === local[k];
        });
    }

    // Scelte salvate (localStorage) -> scelte valide, con i predefiniti per quel che manca o non vale.
    function cleanPrefs(v) {
        v = v && typeof v === 'object' ? v : {};
        return {
            style: typeof v.style === 'string' && v.style ? v.style : 'rock',
            bass_style: BASS_STYLES.indexOf(v.bass_style) >= 0 ? v.bass_style : 'root',
            instrument: instOf(v.instrument),
            listen: clamp01(v.listen, 0.5),
            auto_stop: !!v.auto_stop, follow_stops: !!v.follow_stops,
            answer: !!v.answer,
            answer_copy: clamp01(v.answer_copy, 0.5),
            answer_mode: ANSWER_MODES.indexOf(v.answer_mode) >= 0 ? v.answer_mode : 'pause',
            answer_every: ANSWER_EVERY.indexOf(v.answer_every) >= 0 ? v.answer_every : 2,
            record: !!v.record,
            start: START_MODES.indexOf(v.start) >= 0 ? v.start : 'chord',
            answer_len: ANSWER_LENS.indexOf(v.answer_len) >= 0 ? v.answer_len : 0,
            drum_mode: DRUM_MODES.indexOf(v.drum_mode) >= 0 ? v.drum_mode : 'follow',
            sounds: cleanSounds(v.sounds),
            volumes: cleanVolumes(v.volumes),
            drums: cleanDrums(v.drums)
        };
    }
    // Volumi ricordati (0-127) di basso, strumento e risposta; quello della batteria e' della sua traccia, non della pagina.
    function cleanVolumes(v) {
        var out = {};
        SOUND_PARTS.forEach(function (k) {
            var n = v && typeof v === 'object' ? v[k] : null;
            if (typeof n === 'number' && isFinite(n)) out[k] = Math.max(0, Math.min(127, Math.round(n)));
        });
        return out;
    }

    // Corpo del POST di accensione: tutte le scelte insieme.
    function startBody(p) {
        // niente bpm ne' metro: sono quelli della barra di trasporto
        var b = { on: true, style: p.style, listen: p.listen,
            auto_stop: p.auto_stop, follow_stops: p.follow_stops, bass_style: p.bass_style, instrument: p.instrument, answer: p.answer,
            answer_copy: p.answer_copy, answer_mode: p.answer_mode, answer_every: p.answer_every, record: p.record,
            drum_mode: p.drum_mode, start: p.start, answer_len: p.answer_len };
        if (p.volumes && Object.keys(p.volumes).length) b.volumes = p.volumes;
        if (p.drums && Object.keys(p.drums).length) b.drums = p.drums;
        if (hasSounds(p.sounds)) b.sounds = p.sounds;      // solo se ne ho scelti: senza, i predefiniti
        return b;
    }

    // Stato di un pad: 'current' (suona), 'pending' (in arrivo dalla prossima battuta) o ''.
    function padState(id, section, pending) {
        if (pending && pending === id && pending !== section) return 'pending';
        return section === id ? 'current' : '';
    }

    // Etichetta di un'assegnazione MIDI learn, o '' se non c'e'.
    function learnText(m) {
        if (!m || typeof m.number !== 'number') return '';
        var ch = (Number(m.channel) || 0) + 1;
        return tx(m.type === 'note' ? 'band.learn_nota' : 'band.learn_cc', { n: m.number, c: ch });
    }

    var pure = { cleanDrums: cleanDrums, queueDrumPatch: queueDrumPatch, mergeDrums: mergeDrums, drumsCovered: drumsCovered,
        clampBpm: clampBpm, tap: tap, beatNow: beatNow, pulseIndex: pulseIndex, splitChord: splitChord,
        BPM_MIN: BPM_MIN, BPM_MAX: BPM_MAX, METROS: METROS, BASS_STYLES: BASS_STYLES, ANSWER_MODES: ANSWER_MODES, ANSWER_EVERY: ANSWER_EVERY, START_MODES: START_MODES, ANSWER_LENS: ANSWER_LENS, ROLL_MAX: ROLL_MAX,
        cleanAnswerNotes: cleanAnswerNotes, rollModel: rollModel, INSTRUMENTS: INSTRUMENTS,
        SECTIONS: SECTIONS, ACTIONS: ACTIONS, metroById: metroById, metroId: metroId, cleanPrefs: cleanPrefs,
        startBody: startBody, padState: padState, learnText: learnText,
        SOUND_PARTS: SOUND_PARTS, SOUND_TABS: SOUND_TABS, BASS_KEYS: BASS_KEYS, cleanSpec: cleanSpec, cleanSounds: cleanSounds, cleanVolumes: cleanVolumes,
        specKey: specKey, soundModel: soundModel, filterSounds: filterSounds, soundLabel: soundLabel };
    if (NODE) return pure;

    /* ══════════════════ Vista ══════════════════ */

    var POLL_MS = 400;
    var LEARN_POLL_MS = 500;
    var BPM_DEBOUNCE_MS = 700;
    var SLIDER_DEBOUNCE_MS = 250;
    var LONG_PRESS_MS = 650;
    var LS_KEY = 'matsynth.band';
    var api = root.MatSynth.api;
    var doc = root.document;

    var snd = { data: null, loading: false, part: null, tab: 'rec', query: '', failed: false };
    var st = { on: false, started: false, bpm: 100, metro: '4/4', style: 'rock', chord: '', beat: null, barQ: 4,
        pulses: [0, 1, 2, 3], at: 0, playing: false, section: 'verse', pending: null, prefs: cleanPrefs({}),
        answering: false, answerNotes: [], sounds: cleanSounds(null), soundLabels: {},
        drums: null };          // impostazioni effettive del batterista (`drums` del Pi, con le mie scelte sopra)
    var learn = { supported: false, active: false, mappings: {}, learning: null, timer: null };
    var el = {};
    var taps = [];
    var pollTimer = null, raf = 0, bpmTimer = null, busy = false, sliderTimers = {};
    var shownPulse = -2, shownChord = null;
    var visible = false;

    function $(id) { return doc.getElementById(id); }

    function load() {
        try { st.prefs = cleanPrefs(JSON.parse(root.localStorage.getItem(LS_KEY) || '{}')); } catch (e) { st.prefs = cleanPrefs({}); }
        st.style = st.prefs.style;
        st.sounds = cleanSounds(st.prefs.sounds);
    }
    function save() {
        st.prefs.style = st.style;
        st.prefs.sounds = st.sounds;
        try { root.localStorage.setItem(LS_KEY, JSON.stringify(st.prefs)); } catch (e) { /* pieno */ }
    }

    // `fromDrums`: risposta a una mia modifica del batterista (le sue scelte valgono anche a band spenta).
    function apply(body, fromDrums) {
        if (!body) return;
        var was = st.on;
        st.on = !!body.on;
        st.started = !!body.started;
        if (body.bpm && !bpmTimer) st.bpm = body.bpm;              // quello della barra (non mentre lo sto cambiando qui)
        if (body.num && body.den) st.metro = body.num + '/' + body.den;
        if (body.style) st.style = body.style;
        st.chord = body.chord || '';
        st.beat = body.beat === undefined ? null : body.beat;
        if (body.bar_q) st.barQ = body.bar_q;
        if (body.pulses && body.pulses.length) st.pulses = body.pulses;
        st.playing = !!body.playing;
        st.section = body.section || st.section;
        st.pending = body.section_pending || null;
        st.sectionAuto = !!body.section_auto;
        st.answering = !!body.answering;
        showVolumes(body.volumes);
        st.answerNotes = cleanAnswerNotes(body.answer_notes);   // assente = vuoto: la UI non si rompe
        if (st.on) {                                   // accesa: le scelte vere sono quelle della band
            var p = st.prefs;
            if (body.bass_style && BASS_STYLES.indexOf(body.bass_style) >= 0) p.bass_style = body.bass_style;
            if (body.instrument !== undefined) p.instrument = instOf(body.instrument);
            if (body.listen !== undefined) p.listen = clamp01(body.listen, p.listen);
            if (body.auto_stop !== undefined) p.auto_stop = !!body.auto_stop;
            if (body.follow_stops !== undefined) p.follow_stops = !!body.follow_stops;
            if (body.answer !== undefined) p.answer = !!body.answer;
            if (body.answer_copy !== undefined) p.answer_copy = clamp01(body.answer_copy, p.answer_copy);
            if (ANSWER_MODES.indexOf(body.answer_mode) >= 0) p.answer_mode = body.answer_mode;
            if (ANSWER_EVERY.indexOf(body.answer_every) >= 0) p.answer_every = body.answer_every;
            if (body.record !== undefined) p.record = !!body.record;
            if (DRUM_MODES.indexOf(body.drum_mode) >= 0) p.drum_mode = body.drum_mode;
            if (START_MODES.indexOf(body.start) >= 0) p.start = body.start;
            if (ANSWER_LENS.indexOf(body.answer_len) >= 0) p.answer_len = body.answer_len;
        }
        applyDrums(body, !!fromDrums);
        // suoni: se il Pi li manda (contratto 5) sono quelli veri; se non li conosce ancora, restano le mie scelte
        if (body.sounds && typeof body.sounds === 'object') { st.sounds = cleanSounds(body.sounds); save(); }
        if (body.sound_labels && typeof body.sound_labels === 'object') st.soundLabels = body.sound_labels;
        jamNote(body.jam);
        st.at = root.performance.now();
        if (was && !st.on && !jamShown) {
            if (body.ended) note(tx('band.finita'));
            else if (body.playing) note(tx('band.fermata_dal_trasporto'));
        }
        render();
        schedule();
    }

    /* ── Volume di ogni striscia: lo stesso CC7 della traccia (Suona e Console si muovono insieme) ── */
    var VOL_HOLD_MS = 900;               // dopo l'ultimo tocco comanda il dito, non lo stato che arriva dal Pi
    var volAt = {}, volCoal = null;
    function showVolume(row, v) {
        var inp = row.querySelector('input');
        if (row.volShown === v) return;
        row.volShown = v;
        inp.value = String(v);
        row.querySelector('output').textContent = String(v);
        row.style.setProperty('--v', (v / 127 * 100).toFixed(1) + '%');
        row.classList.toggle('is-zero', v === 0);
    }
    function showVolumes(vols) {
        if (!vols || !el.vols) return;
        el.vols.forEach(function (row) {
            var k = row.getAttribute('data-vol'), v = vols[k];
            if (typeof v === 'number' && root.performance.now() - (volAt[k] || -1e9) > VOL_HOLD_MS) showVolume(row, v);
        });
    }
    function setVolume(row, v, final) {
        var k = row.getAttribute('data-vol');
        volAt[k] = root.performance.now();
        showVolume(row, v);
        if (k !== 'drums') { st.prefs.volumes[k] = v; if (final) save(); }
        volCoal.push(k, v, null, final);
    }
    function bindVolumes() {
        var pp = root.MatSynth.partPanel;
        volCoal = pp.createCoalescer(function (k, v) {
            api.request('POST', '/api/band/volume', { part: k, value: v }).then(function (r) {
                if (!r.ok) note(r.error && r.error.message ? r.error.message : tx('band.errore'), true);
            });
        }, pp.THROTTLE_MS);
        el.vols.forEach(function (row) {
            var inp = row.querySelector('input'), lastTap = -1e9;
            inp.addEventListener('input', function () { setVolume(row, parseInt(inp.value, 10), false); });
            inp.addEventListener('change', function () { setVolume(row, parseInt(inp.value, 10), true); });
            inp.addEventListener('pointerup', function () {      // doppio tocco = 100, come i fader di Suona
                var now = root.performance.now();
                if (now - lastTap < 320) { lastTap = -1e9; root.setTimeout(function () { setVolume(row, 100, true); }, 0); } else lastTap = now;
            });
        });
    }

    function note(msg, isErr) {
        if (!el.status) return;
        el.status.textContent = msg || '';
        el.status.classList.toggle('is-error', !!isErr);
    }

    function post(body) {
        if (drumBusy) { setTimeout(function () { post(body); }, 80); return Promise.resolve(); }   // subito dopo la modifica in volo
        if (busy) return Promise.resolve();
        busy = true;
        el.root.classList.add('is-busy');
        return api.request('POST', '/api/band/live', body).then(function (r) {
            busy = false;
            el.root.classList.remove('is-busy');
            if (r.ok) { note(''); apply(r.body); } else note(r.error && r.error.message ? r.error.message : tx('band.errore'), true);
        });
    }

    function poll() {
        pollTimer = null;
        var seq = drumSeq;
        api.request('GET', '/api/band/live').then(function (r) {
            // letto prima di una modifica del batterista fatta nel frattempo: quella parte e' vecchia
            if (r.ok && r.body && seq !== drumSeq) { delete r.body.drums; delete r.body.drum_overrides; }
            if (r.ok) apply(r.body); else schedule();
        });
    }

    // Si chiede lo stato solo se serve: band accesa e pannello in vista.
    function schedule() {
        if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
        if (st.on && visible && !doc.hidden) pollTimer = setTimeout(poll, POLL_MS);
        if (st.on && st.started && visible && !doc.hidden) { if (!raf) raf = root.requestAnimationFrame(frame); }
        else if (raf) { root.cancelAnimationFrame(raf); raf = 0; setPulse(-1); }
    }

    function frame() {
        raf = 0;
        var b = beatNow(st.beat, st.bpm, root.performance.now() - st.at);
        setPulse(pulseIndex(b, st.barQ, st.pulses));
        if (st.on && st.started && visible && !doc.hidden) raf = root.requestAnimationFrame(frame);
    }

    function buildPulses() {
        if (el.pulses.childElementCount === st.pulses.length) return;
        el.pulses.textContent = '';
        st.pulses.forEach(function (_, i) {
            var d = doc.createElement('span');
            d.className = 'bd-pulse' + (i === 0 ? ' is-one' : '');
            el.pulses.appendChild(d);
        });
        shownPulse = -2;
    }

    function setPulse(i) {
        if (i === shownPulse) return;
        shownPulse = i;
        var kids = el.pulses.children;
        for (var k = 0; k < kids.length; k++) kids[k].classList.toggle('is-on', k === i);
        if (i >= 0) {
            el.root.classList.remove('is-beat', 'is-downbeat');
            void el.root.offsetWidth;                       // riparte l'animazione del colpo
            el.root.classList.add(i === 0 ? 'is-downbeat' : 'is-beat');
        }
    }

    function setPressed(group, attr, value) {
        group.querySelectorAll('[' + attr + ']').forEach(function (b) {
            var v = b.getAttribute(attr);
            b.setAttribute('aria-pressed', v === String(value) ? 'true' : 'false');
        });
    }

    function renderLearn() {
        el.root.classList.toggle('is-learn', learn.active);
        el.learnBtn.setAttribute('aria-pressed', learn.active ? 'true' : 'false');
        el.root.querySelectorAll('[data-tag]').forEach(function (t) {
            var a = t.getAttribute('data-tag');
            t.hidden = !learn.active;
            if (!learn.active) return;
            var txt = learn.learning === a ? tx('band.learn_ascolto') : (learnText(learn.mappings[a]) || tx('band.learn_assegna'));
            t.textContent = txt;
            t.classList.toggle('is-set', !!learnText(learn.mappings[a]));
            t.parentNode.classList.toggle('is-learning', learn.learning === a);
        });
        if (!learn.active) el.root.querySelectorAll('.is-learning').forEach(function (n) { n.classList.remove('is-learning'); });
    }

    function render() {
        var p = st.prefs;
        el.root.classList.toggle('is-on', st.on);
        el.root.classList.toggle('is-waiting', st.on && !st.started);
        el.power.setAttribute('aria-pressed', st.on ? 'true' : 'false');
        el.powerLabel.textContent = st.on ? tx('band.spegni') : tx('band.accendi');
        el.bpm.textContent = String(st.bpm);
        el.styleName.textContent = styleLabel(st.style);
        buildPulses();
        var chord = st.on ? (st.started || st.chord ? st.chord : '') : '';
        if (chord !== shownChord) {
            shownChord = chord;
            var c = splitChord(chord);
            el.chordRoot.textContent = c.root || '—';
            el.chordRest.textContent = c.rest;
            el.chord.classList.remove('is-new');
            void el.chord.offsetWidth;
            if (c.root) el.chord.classList.add('is-new');
        }
        el.hint.textContent = !st.on ? tx('band.spenta_spiega')
            : !st.started ? tx('band.suona_un_accordo') : tx('band.ti_segue');
        setPressed(el.styleGrid, 'data-style', st.style);
        el.pads.forEach(function (b) {
            var s = padState(b.getAttribute('data-sec'), st.on ? st.section : null, st.on ? st.pending : null);
            b.classList.toggle('is-current', s === 'current');
            b.classList.toggle('is-pending', s === 'pending');
            b.setAttribute('aria-pressed', s === 'current' ? 'true' : 'false');
            var au = b.querySelector('.bd-auto');
            if (au) {
                var show = st.on && s === 'current' && !!st.sectionAuto;
                if (show && au.hidden) { au.classList.remove('is-new'); void au.offsetWidth; au.classList.add('is-new'); }
                au.hidden = !show;
            }
            b.setAttribute('aria-disabled', st.on || learn.active ? 'false' : 'true');
        });
        setPressed(el.metro, 'data-metro', st.metro);
        setPressed(el.bass, 'data-bass', p.bass_style);
        el.bassName.textContent = tx(BASS_KEYS[p.bass_style] || BASS_KEYS.root);
        el.metroName.textContent = st.metro;
        renderSounds();
        setPressed(el.drumMode, 'data-drum', p.drum_mode);
        el.listen.disabled = p.drum_mode === 'own';
        el.listen.classList.toggle('is-disabled', p.drum_mode === 'own');
        setPressed(el.inst, 'data-inst', p.instrument === null ? '' : p.instrument);
        setPressed(el.ansMode, 'data-ansmode', p.answer_mode);
        setPressed(el.ansEvery, 'data-ansevery', String(p.answer_every));
        el.ansEveryRow.hidden = p.answer_mode !== 'free';
        setPressed(el.start, 'data-start', p.start);
        setPressed(el.ansLen, 'data-anslen', String(p.answer_len));
        el.start.querySelectorAll('.bd-chip').forEach(function (b) { b.disabled = st.on; });   // vale solo all'accensione
        el.startNote.hidden = !st.on;
        renderRoll();
        renderDrummer();
        if (doc.activeElement !== el.listen) el.listen.value = String(Math.round(p.listen * 100));
        if (doc.activeElement !== el.copy) el.copy.value = String(Math.round(p.answer_copy * 100));
        el.autostop.setAttribute('aria-checked', p.auto_stop ? 'true' : 'false');
        el.stops.setAttribute('aria-checked', p.follow_stops ? 'true' : 'false');
        el.answer.setAttribute('aria-checked', p.answer ? 'true' : 'false');
        el.rec.setAttribute('aria-checked', p.record ? 'true' : 'false');
        el.answering.classList.toggle('is-quiet', !(st.on && st.answering));
        el.root.querySelector('[data-strip="inst"]').classList.toggle('is-off', p.instrument === null);
        el.root.querySelector('[data-strip="answer"]').classList.toggle('is-off', !p.answer);
        renderLearn();
    }

    // Rullo: rettangolini riusati (max 16); si tocca il DOM solo se la lista e' cambiata.
    var shownRoll = null;
    function renderRoll() {
        var key = st.on && p_answerOn() ? rollKey(st.answerNotes) : '';
        if (key === shownRoll) return;
        var prev = shownRoll || '';
        shownRoll = key;
        el.roll.classList.toggle('is-empty', !key);    // il posto c'e' sempre: le strisce non cambiano altezza
        if (!key) { el.roll.textContent = ''; return; }
        var m = rollModel(st.answerNotes), had = {};
        prev.split(',').forEach(function (k) { had[k] = true; });
        var keys = key.split(',');
        while (el.roll.childElementCount < m.rects.length) el.roll.appendChild(doc.createElement('i'));
        while (el.roll.childElementCount > m.rects.length) el.roll.removeChild(el.roll.lastChild);
        m.rects.forEach(function (r, i) {
            var d = el.roll.children[i];
            d.style.left = (r.x * 92).toFixed(2) + '%';
            d.style.top = (r.y * 100).toFixed(2) + '%';
            d.style.width = Math.max(r.w * 92, 2.5).toFixed(2) + '%';
            d.style.height = (r.h * 100).toFixed(2) + '%';
            d.classList.remove('is-new');
            if (!had[keys[i]]) { void d.offsetWidth; d.classList.add('is-new'); }   // glow solo per le note arrivate adesso
        });
    }
    function p_answerOn() { return !!st.prefs.answer; }

    function setBpm(v) {
        v = clampBpm(v);
        if (!v || v === Math.round(st.bpm)) return;
        st.bpm = v;
        save();
        render();
        if (bpmTimer) clearTimeout(bpmTimer);
        bpmTimer = setTimeout(function () {
            bpmTimer = null;
            post({ bpm: st.bpm });
        }, BPM_DEBOUNCE_MS);
    }

    // Cambia una scelta: la ricorda e, a band accesa, la manda subito (spenta viaggia con l'accensione).
    // Esito della jam registrata (lo stato lo porta dopo stop/finale): un messaggio solo per esito nuovo.
    var lastJam = null, jamShown = false;
    function jamNote(jam) {
        jamShown = false;
        if (!jam) return;
        var key = JSON.stringify(jam);
        if (key === lastJam) return;
        lastJam = key;
        jamShown = true;
        if (jam.ok) note(tx('band.jam_ok', { n: (jam.tracks || []).length }));
        else if (jam.error === 'EMPTY') note(tx('band.jam_vuota'));
        else if (jam.error) note(tx('band.jam_errore', { msg: jam.error.message || jam.error }), true);
    }

    function setPref(key, value, debounce) {
        st.prefs[key] = value;
        save();
        render();
        if (!st.on) return;
        var body = {};
        body[key] = value;
        if (sliderTimers[key]) { clearTimeout(sliderTimers[key]); sliderTimers[key] = null; }
        if (debounce) sliderTimers[key] = setTimeout(function () { sliderTimers[key] = null; post(body); }, SLIDER_DEBOUNCE_MS);
        else post(body);
    }

    /* ── Popover: uno aperto alla volta; si chiudono con un tocco fuori, con Esc o scegliendo ── */
    function closePops(except) {
        el.root.querySelectorAll('.bd-pop:not([hidden])').forEach(function (pp) { if (pp !== except) pp.hidden = true; });
        el.root.querySelectorAll('[aria-expanded="true"]').forEach(function (b) {
            var id = b.getAttribute('data-pop') || (b.hasAttribute('data-snd') ? 'bd-snd-pop' : '');
            var pp = id ? $(id) : null;
            if (pp && pp !== except) b.setAttribute('aria-expanded', 'false');
        });
    }
    // Se sotto non c'e' posto (e sopra si') il popover si apre verso l'alto.
    function placePop(pop) {
        pop.classList.remove('is-up');
        if (root.getComputedStyle(pop).position !== 'absolute') return;      // schermo stretto: foglio dal basso
        var r = pop.getBoundingClientRect(), w = pop.parentNode.getBoundingClientRect();
        if (r.bottom > root.innerHeight && w.top - r.height - 8 > 0) pop.classList.add('is-up');
    }
    function togglePop(btn) {
        var pop = $(btn.getAttribute('data-pop'));
        if (!pop) return;
        var open = pop.hidden;
        closePops();
        pop.hidden = !open;
        if (open) placePop(pop);
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    }

    /* ── Scelta del suono: un solo popover, spostato sotto la striscia che lo apre ── */
    function renderSounds() {
        var model = snd.data ? soundModel(snd.data, 'bass') : null;
        SOUND_PARTS.forEach(function (part) {
            var m = snd.data ? soundModel(snd.data, part) : null;
            var lab = $('bd-snd-' + part);
            if (lab) lab.textContent = soundLabel(part, st.sounds, st.soundLabels, m || model);
            var btn = el.root.querySelector('[data-snd="' + part + '"]');
            if (btn) btn.classList.toggle('is-custom', !!st.sounds[part]);
        });
        if (!el.sndPop.hidden && snd.part) renderSoundList();
    }
    function soundItem(it, cur) {
        var b = doc.createElement('button');
        b.type = 'button';
        b.className = 'bd-snd-item';
        b.setAttribute('role', 'option');
        b.setAttribute('aria-selected', it.key === cur ? 'true' : 'false');
        b.setAttribute('data-spec', it.key);
        b.textContent = it.label;
        if (it.sub) { var sm = doc.createElement('small'); sm.textContent = it.sub; b.appendChild(sm); }
        return b;
    }
    var SND_MAX = 120;                   // il SoundFont puo' avere migliaia di voci: se ne disegnano poche, il resto si cerca
    function renderSoundList() {
        var part = snd.part, model = soundModel(snd.data, part), cur = specKey(st.sounds[part]);
        el.sndTabs.textContent = '';
        SOUND_TABS.forEach(function (t) {
            var b = doc.createElement('button');
            b.type = 'button';
            b.className = 'bd-snd-tab';
            b.setAttribute('role', 'tab');
            b.setAttribute('data-tab', t[0]);
            b.setAttribute('aria-selected', snd.tab === t[0] ? 'true' : 'false');
            b.textContent = tx(t[1]);
            el.sndTabs.appendChild(b);
        });
        el.sndSearch.hidden = snd.tab !== 'sf';
        el.sndList.textContent = '';
        el.sndList.classList.toggle('bd-snd-grid', snd.tab === 'rec');
        var list = model[snd.tab] || [], shown = list;
        if (snd.tab === 'sf') { shown = filterSounds(list, snd.query); }
        var more = shown.length > SND_MAX;
        if (more) shown = shown.slice(0, SND_MAX);
        if (snd.tab === 'rec') {                        // il predefinito e' sempre il primo
            var d = soundItem({ label: tx('band.snd_default'), key: '' }, cur);
            d.setAttribute('data-default', '1');
            el.sndList.appendChild(d);
        }
        shown.forEach(function (it) { el.sndList.appendChild(soundItem(it, cur)); });
        el.sndNote.textContent = snd.failed ? tx('band.snd_non_disp') : (!shown.length && snd.tab !== 'rec' ? tx('band.snd_vuoto') : '');
        if (more) el.sndNote.textContent = '… ' + list.length;
    }
    function openSound(btn) {
        var part = btn.getAttribute('data-snd');
        var wrap = btn.closest('.bd-popwrap');
        var open = el.sndPop.hidden || snd.part !== part;
        closePops();
        if (!open) return;
        snd.part = part;
        snd.tab = 'rec';
        wrap.appendChild(el.sndPop);
        el.sndPop.hidden = false;
        btn.setAttribute('aria-expanded', 'true');
        if (snd.data) { renderSoundList(); placePop(el.sndPop); return; }
        snd.data = {};                                  // l'elenco c'e' subito (solo "Predefinito"); poi arriva quello del Pi
        renderSoundList();
        placePop(el.sndPop);
        if (snd.loading) return;
        snd.loading = true;
        api.request('GET', '/api/band/sounds').then(function (r) {
            snd.loading = false;
            if (r.ok && r.body) { snd.data = r.body; snd.failed = false; } else { snd.data = null; snd.failed = true; }
            if (!el.sndPop.hidden) { if (!snd.data) snd.data = {}; renderSoundList(); }
            if (snd.failed) snd.data = null;            // al prossimo tocco si riprova
            renderSounds();
        });
    }
    function pickSound(part, key) {
        var model = soundModel(snd.data || {}, part), spec = null;
        if (key) {
            [model.rec, model.sf, model.eng, model.trk].forEach(function (l) { l.forEach(function (it) { if (!spec && it.key === key) spec = it.spec; }); });
            if (!spec) return;
        }
        var before = st.sounds[part];
        st.sounds[part] = spec;
        st.soundLabels[part] = null;
        save();
        closePops();
        render();
        var body = { sounds: {} };
        body.sounds[part] = spec;
        soundPost(body, part, before, 0);
    }
    // Invia la scelta; se il Pi la rifiuta (400 / 409 motore non disponibile) torna al suono di prima e lo dice con gentilezza.
    function soundPost(body, part, before, tries) {
        if (busy) { if (tries < 20) setTimeout(function () { soundPost(body, part, before, tries + 1); }, 120); return; }
        busy = true;
        el.root.classList.add('is-busy');
        api.request('POST', '/api/band/live', body).then(function (r) {
            busy = false;
            el.root.classList.remove('is-busy');
            if (r.ok) { note(''); apply(r.body); return; }
            st.sounds[part] = before;
            save();
            var d = r.error && r.error.details || {};
            note(tx('band.snd_errore', { msg: d.alias || (r.error && r.error.message) || tx('band.errore') }), true);
            render();
        });
    }
    /* ══════════════════ Batterista: coda delle modifiche ══════════════════ */

    var drumQueue = null, drumSending = null, drumBusy = false, drumTimer = null, drumSeq = 0;

    function applyDrums(body, fromDrums) {
        var mine = st.prefs.drums;
        if (body.drum_overrides && typeof body.drum_overrides === 'object' && !drumBusy && !drumQueue) {
            var server = cleanDrums(body.drum_overrides);
            // a band spenta comandano le scelte salvate qui: quelle che il Pi non ha (prima visita, riavvio) gli si mandano
            if (!st.on && !fromDrums && !drumsCovered(server, mine)) queueDrums(mergeDrums({}, mine));
            else { st.prefs.drums = server; save(); }
        }
        if (body.drums && typeof body.drums === 'object') st.drums = mergeDrums(body.drums, st.prefs.drums);
    }

    function queueDrums(patch) {
        drumSeq++;
        drumQueue = queueDrumPatch(drumQueue, patch);
        flushDrums();
    }
    // Una richiesta alla volta: quel che arriva mentre e' in volo (o mentre c'e' un altro POST) si unisce e parte dopo.
    function flushDrums() {
        if (drumTimer || drumBusy || !drumQueue) return;
        if (busy) { drumTimer = setTimeout(function () { drumTimer = null; flushDrums(); }, 120); return; }
        drumSending = drumQueue;
        drumQueue = null;
        drumBusy = true;
        api.request('POST', '/api/band/live', { drums: drumSending }).then(function (r) {
            drumBusy = false;
            drumSending = null;
            drumSeq++;
            if (r.ok) { drumNote(''); apply(r.body, true); }
            else drumNote(r.error && r.error.message ? r.error.message : tx('band.errore'), true);
            flushDrums();
        });
    }
    // Un tocco nel pannello: si ricorda e si vede subito, poi va al Pi.
    function changeDrums(patch) {
        // il batterista con la stella e' "quello dello stile": sceglierlo torna a seguire lo stile
        if (patch.drummer && patch.drummer === SD.baseDrummer(st.style)) patch = { drummer: null };
        st.prefs.drums = mergeDrums(st.prefs.drums, patch);
        if (st.drums) {
            st.drums = mergeDrums(st.drums, patch, true);
            if (patch.drummer === null) st.drums.drummer = SD.baseDrummer(st.style);
        }
        save();
        queueDrums(patch);
        renderDrummer();
    }

    /* ══════════════════ Batterista: il foglio ══════════════════ */

    var drPanel = null, drShown = '', drKits = null, drKit = null, drKitLoading = false;

    function drummerOpen() { return !!el.drSheet && !el.drSheet.hidden; }

    function drummerName() {
        var id = (st.drums && st.drums.drummer) || st.prefs.drums.drummer || SD.baseDrummer(st.style);
        for (var i = 0; i < SD.CHARACTERS.length; i++) if (SD.CHARACTERS[i][0] === id) return { id: id, name: SD.CHARACTERS[i][2] };
        return { id: '', name: '' };
    }

    function renderDrummer() {
        if (!el.drBtn) return;
        var who = drummerName();
        if (el.drBtn.getAttribute('data-drummer') !== who.id || el.drName.textContent !== who.name) {
            el.drBtn.setAttribute('data-drummer', who.id);
            el.drName.textContent = who.name;
            el.drAvatar.textContent = who.name.charAt(0);
        }
        if (!drummerOpen() || !drPanel || !st.drums) return;
        var key = JSON.stringify([st.drums, st.barQ]);
        if (key === drShown) return;                  // a band accesa lo stato arriva di continuo: si tocca solo se cambia
        drShown = key;
        drPanel.update(st.drums, st.barQ);
    }

    function drumNote(msg, isErr) {
        note(msg, isErr);
        if (!el.drStatus) return;
        el.drStatus.textContent = msg || '';
        el.drStatus.classList.toggle('is-error', !!isErr);
    }

    // Suono della batteria: la parte 9 (traccia 10), con il selettore delle tracce e, se va su Matdrum, il kit.
    function renderDrumSound() {
        if (!drummerOpen()) return;
        var state = root.MatSynth.state, live = root.MatSynth.live;
        var part = state && state.getPart(9);
        var src = part && live ? live.sourceOf(part) : null;
        el.drSnd.disabled = !src;
        el.drSndName.textContent = !src ? '—' : src.kind === 'pi' && part.sound && part.sound.name ? src.label + ' · ' + part.sound.name : src.label;
        var md = !!src && src.kind === 'matdrum';
        el.drKitWrap.hidden = !md;
        if (md && !drKits) loadKits();
    }
    function takeKits(body) {
        if (!body) return;
        if (Array.isArray(body.kits)) drKits = body.kits;
        if (body.values && body.values.kit !== undefined) drKit = body.values.kit;
        var sel = el.drKit;
        sel.textContent = '';
        (drKits || []).forEach(function (k) {
            var o = doc.createElement('option');
            o.value = String(k.index);
            o.textContent = (k.composed ? '★ ' : '') + String(k.name || k.id);
            sel.appendChild(o);
        });
        sel.disabled = !drKits || !drKits.length;
        if (sel.disabled) { var none = doc.createElement('option'); none.textContent = tx('matdrum.nessun_kit'); sel.appendChild(none); }
        else sel.value = String(drKit);
    }
    function loadKits() {
        if (drKitLoading) return;
        drKitLoading = true;
        api.request('GET', '/api/matdrum').then(function (r) {
            drKitLoading = false;
            if (r.ok) takeKits(r.body);
        });
    }
    function pickKit() {
        api.request('POST', '/api/matdrum', { changes: { kit: Number(el.drKit.value) } }).then(function (r) {
            if (r.ok) { drumNote(''); takeKits(r.body); return; }
            drumNote(r.error && r.error.message ? r.error.message : tx('band.errore'), true);
            loadKits();
        });
    }
    function pickDrumSound() {
        var ms = root.MatSynth, IP = ms.instrumentPicker;
        if (!IP || !ms.state.getPart(9) || IP.isBusy(9)) return;
        IP.open({ t: 9, anchor: el.drSnd, api: api, state: ms.state, pp: ms.partPanel,
            say: function (msg, kind) { drumNote(msg, kind === 'error' || kind === 'warn'); },
            onBusy: function (k, on) { el.drSnd.classList.toggle('is-busy', on); } });
    }

    function openDrummer() {
        if (drummerOpen()) return;
        closePops();
        if (!drPanel) {
            drPanel = SD.mountShared(el.drHost, { onChange: changeDrums, idPrefix: 'bd-dr-', mixTitle: tx('band.dr_mix') });
        }
        el.drSheet.hidden = false;
        el.drBack.hidden = false;
        el.drBtn.setAttribute('aria-expanded', 'true');
        drumNote('');
        drShown = '';
        drKits = null;                                  // i kit possono essere cambiati (costruttore)
        renderDrummer();
        renderDrumSound();
        var pp = root.MatSynth.partPanel;
        if (pp && !pp.devices.loaded) pp.devices.load(false).then(renderDrumSound);
        el.drClose.focus({ preventScroll: true });
    }
    function closeDrummer(refocus) {
        if (!drummerOpen()) return;
        var IP = root.MatSynth.instrumentPicker;
        if (IP && IP.isOpen()) IP.close(false);
        el.drSheet.hidden = true;
        el.drBack.hidden = true;
        el.drBtn.setAttribute('aria-expanded', 'false');
        if (refocus) el.drBtn.focus({ preventScroll: true });
    }
    function bindDrummer() {
        el.drBtn.addEventListener('click', openDrummer);
        el.drClose.addEventListener('click', function () { closeDrummer(true); });
        el.drBack.addEventListener('click', function () { closeDrummer(true); });
        el.drSnd.addEventListener('click', pickDrumSound);
        el.drKit.addEventListener('change', pickKit);
        if (root.MatSynth.state) root.MatSynth.state.subscribe('parts', renderDrumSound);
        if (api.on) api.on('matdrum_changed', function (m) {
            if (drummerOpen() && drKits && m && m.values && m.values.kit !== undefined) takeKits({ values: m.values });
        });
    }

    function buildStyles() {
        var sd = root.MatSynth.studioDrums;
        var list = sd && sd.STYLES ? sd.STYLES : [['rock', 'drummer.stile_rock']];
        list.forEach(function (s) {
            var b = doc.createElement('button');
            b.type = 'button';
            b.className = 'bd-stylechip';
            b.setAttribute('data-style', s[0]);
            b.textContent = tx(s[1]);
            el.styleGrid.appendChild(b);
        });
    }

    function chip(parent, attr, value, text) {
        var b = doc.createElement('button');
        b.type = 'button';
        b.className = 'bd-chip';
        b.setAttribute(attr, value);
        b.textContent = text;
        parent.appendChild(b);
    }

    function buildOptions() {
        METROS.forEach(function (m) { chip(el.metro, 'data-metro', m.id, m.id); });
        BASS_STYLES.forEach(function (b) { chip(el.bass, 'data-bass', b, tx(BASS_KEYS[b])); });
        DRUM_MODES.forEach(function (m) { chip(el.drumMode, 'data-drum', m, tx(m === 'own' ? 'band.drum_own' : 'band.drum_follow')); });
        ANSWER_MODES.forEach(function (m) { chip(el.ansMode, 'data-ansmode', m, tx(m === 'free' ? 'band.risp_libera' : 'band.risp_pausa')); });
        START_MODES.forEach(function (m) { chip(el.start, 'data-start', m, tx(m === 'count' ? 'band.part_conteggio' : 'band.part_accordo')); });
        ANSWER_LENS.forEach(function (n) { chip(el.ansLen, 'data-anslen', String(n), tx(n ? 'band.lunga_n' : 'band.lunga_frase', { n: n })); });
        ANSWER_EVERY.forEach(function (n) { chip(el.ansEvery, 'data-ansevery', String(n), tx('band.ogni_n', { n: n })); });
        INSTRUMENTS.forEach(function (i) { chip(el.inst, 'data-inst', i[0] === null ? '' : i[0], tx(i[1])); });
    }

    // Pressione con ripetizione per -/+ (tenuto premuto scorre).
    function repeatButton(btn, step) {
        var timer = null, delay;
        function fire() { setBpm(Math.round(st.bpm) + step); }
        function down(e) {
            e.preventDefault();
            fire();
            delay = 380;
            (function again() { timer = setTimeout(function () { fire(); delay = Math.max(60, delay * 0.8); again(); }, delay); })();
        }
        function up() { if (timer) { clearTimeout(timer); timer = null; } }
        btn.addEventListener('pointerdown', down);
        ['pointerup', 'pointerleave', 'pointercancel'].forEach(function (ev) { btn.addEventListener(ev, up); });
    }

    /* ── MIDI learn dei pad: /api/band/learn (assente = pulsante nascosto) ── */

    function learnApply(body) {
        if (!body) return;
        learn.mappings = body.mappings || {};
        learn.learning = body.learning || null;
        renderLearn();
        learnSchedule();
    }
    function learnSchedule() {
        if (learn.timer) { clearTimeout(learn.timer); learn.timer = null; }
        if (learn.active && learn.learning) learn.timer = setTimeout(learnPoll, LEARN_POLL_MS);   // solo finche' serve
    }
    function learnPoll() {
        learn.timer = null;
        api.request('GET', '/api/band/learn').then(function (r) {
            if (r.ok) learnApply(r.body); else learnSchedule();
        });
    }
    function learnPost(body) {
        return api.request('POST', '/api/band/learn', body).then(function (r) {
            if (r.ok) { note(''); learnApply(r.body && r.body.mappings ? r.body : Object.assign({ mappings: learn.mappings }, r.body || {}, { learning: r.body && r.body.learning !== undefined ? r.body.learning : body.action || null })); }
            else note(r.error && r.error.message ? r.error.message : tx('band.errore'), true);
        });
    }
    function learnProbe() {
        api.request('GET', '/api/band/learn').then(function (r) {
            if (r.http === 404 || (!r.ok && r.http === 405)) return;      // route non presente: niente pulsante
            if (!r.ok) return;
            learn.supported = true;
            el.learnBtn.hidden = false;
            learnApply(r.body);
        });
    }
    function setLearn(on) {
        learn.active = !!on;
        if (!on && learn.learning) learnPost({ cancel: true });
        if (on) { learnPoll(); note(tx('band.learn_cancella')); } else note('');
        render();
        learnSchedule();
    }
    // Tocco su un elemento in modalita' Learn: mette in ascolto (o annulla se e' gia' lui); tenuto cancella.
    function learnTap(action) {
        if (learn.learning === action) { learnPost({ cancel: true }); return; }
        learnPost({ action: action });
    }
    function learnBind(btn, action, normal) {
        var timer = null, long = false;
        btn.addEventListener('pointerdown', function () {
            if (!learn.active) return;
            long = false;
            timer = setTimeout(function () { long = true; timer = null; learnPost({ action: action, clear: true }); }, LONG_PRESS_MS);
        });
        ['pointerup', 'pointerleave', 'pointercancel'].forEach(function (ev) {
            btn.addEventListener(ev, function () { if (timer) { clearTimeout(timer); timer = null; } });
        });
        btn.addEventListener('click', function () {
            if (learn.active) { if (!long) learnTap(action); long = false; return; }
            normal();
        });
    }

    function init() {
        el.root = $('bd-band');       // la pagina Band: view-band, nascosta finche' non e' la scheda aperta
        if (!el.root || !api) return;
        ['power', 'powerLabel', 'chord', 'chordRoot', 'chordRest', 'pulses', 'hint', 'bpm', 'bpmDown', 'bpmUp', 'tap',
            'styleBtn', 'styleName', 'stylePop', 'styleGrid', 'status', 'metro', 'metroName', 'bass', 'bassName',
            'drBtn', 'drName', 'drAvatar', 'drSheet', 'drBack', 'drClose', 'drHost', 'drSnd', 'drSndName', 'drKit', 'drKitWrap', 'drStatus',
            'sndPop', 'sndTabs', 'sndSearch', 'sndList', 'sndNote', 'sndClose', 'drumMode', 'inst',
            'listen', 'copy', 'autostop', 'stops', 'answer', 'answering', 'learnBtn', 'rec', 'ansMode', 'ansEvery', 'ansEveryRow', 'start', 'startNote', 'ansLen', 'roll'].forEach(function (k) {
            el[k] = $('bd-' + k.replace(/[A-Z]/g, function (c) { return '-' + c.toLowerCase(); }));
        });
        el.pads = Array.prototype.slice.call(el.root.querySelectorAll('.bd-pad'));
        el.vols = Array.prototype.slice.call(el.root.querySelectorAll('.bd-vol'));
        load();
        showVolumes(Object.assign({ bass: 100, inst: 100, answer: 100 }, st.prefs.volumes));
        bindVolumes();
        buildStyles();
        buildOptions();
        bindDrummer();
        learnBind(el.power, 'power', function () { post(st.on ? { on: false } : startBody(st.prefs)); });
        el.pads.forEach(function (b) {
            var sec = b.getAttribute('data-sec');
            learnBind(b, sec, function () {
                if (!st.on) { note(tx('band.spenta_spiega')); return; }
                post({ section: sec });
            });
        });
        repeatButton(el.bpmDown, -1);
        repeatButton(el.bpmUp, +1);
        el.tap.addEventListener('pointerdown', function (e) {
            e.preventDefault();
            var r = tap(taps, root.performance.now());
            taps = r.taps;
            el.tap.classList.remove('is-hit');
            void el.tap.offsetWidth;
            el.tap.classList.add('is-hit');
            if (r.bpm) setBpm(r.bpm);
        });
        // popover (stile, metro, stile del basso, opzioni batteria e risposta): un tocco apre, un secondo chiude
        el.root.querySelectorAll('[data-pop]').forEach(function (b) { b.addEventListener('click', function () { togglePop(b); }); });
        el.root.querySelectorAll('[data-snd]').forEach(function (b) { b.addEventListener('click', function () { openSound(b); }); });
        el.sndClose.addEventListener('click', function () { closePops(); });
        el.sndTabs.addEventListener('click', function (e) {
            var b = e.target.closest('[data-tab]');
            if (b) { snd.tab = b.getAttribute('data-tab'); renderSoundList(); }
        });
        var searchTimer = null;
        el.sndSearch.addEventListener('input', function () {
            if (searchTimer) clearTimeout(searchTimer);
            searchTimer = setTimeout(function () { searchTimer = null; snd.query = el.sndSearch.value; renderSoundList(); }, 150);
        });
        el.sndList.addEventListener('click', function (e) {
            var b = e.target.closest('[data-spec]');
            if (b && snd.part) pickSound(snd.part, b.getAttribute('data-spec'));
        });
        doc.addEventListener('keydown', function (e) {
            if (e.key !== 'Escape') return;
            var IP = root.MatSynth.instrumentPicker;
            if (drummerOpen() && IP && IP.isOpen()) IP.close(true);      // prima quel che sta sopra
            else closeDrummer(true);
            closePops();
        });
        el.styleGrid.addEventListener('click', function (e) {
            var b = e.target.closest('[data-style]');
            if (!b) return;
            st.style = b.getAttribute('data-style');
            delete st.prefs.drums.swing;                 // come il Pi: ogni stile parte col suo swing
            save();
            closePops();
            render();
            post({ style: st.style });
        });
        el.metro.addEventListener('click', function (e) {
            var b = e.target.closest('[data-metro]');
            if (!b) return;
            var m = metroById(b.getAttribute('data-metro'));
            closePops();
            post({ num: m.num, den: m.den, groups: m.groups });        // cambia il metro della barra di trasporto
        });
        el.bass.addEventListener('click', function (e) {
            var b = e.target.closest('[data-bass]'); if (b) { closePops(); setPref('bass_style', b.getAttribute('data-bass')); }
        });
        el.drumMode.addEventListener('click', function (e) {
            var b = e.target.closest('[data-drum]'); if (b) setPref('drum_mode', b.getAttribute('data-drum'));
        });
        el.ansMode.addEventListener('click', function (e) {
            var b = e.target.closest('[data-ansmode]'); if (b) setPref('answer_mode', b.getAttribute('data-ansmode'));
        });
        el.ansEvery.addEventListener('click', function (e) {
            var b = e.target.closest('[data-ansevery]'); if (b) setPref('answer_every', parseInt(b.getAttribute('data-ansevery'), 10));
        });
        el.start.addEventListener('click', function (e) {
            var b = e.target.closest('[data-start]'); if (b && !st.on) setPref('start', b.getAttribute('data-start'));
        });
        el.ansLen.addEventListener('click', function (e) {
            var b = e.target.closest('[data-anslen]'); if (b) setPref('answer_len', parseInt(b.getAttribute('data-anslen'), 10));
        });
        el.inst.addEventListener('click', function (e) {
            var b = e.target.closest('[data-inst]'); if (b) setPref('instrument', b.getAttribute('data-inst') || null);
        });
        el.listen.addEventListener('input', function () { setPref('listen', clamp01(el.listen.value / 100, 0.5), true); });
        el.copy.addEventListener('input', function () { setPref('answer_copy', clamp01(el.copy.value / 100, 0.5), true); });
        el.autostop.addEventListener('click', function () { setPref('auto_stop', !st.prefs.auto_stop); });
        el.stops.addEventListener('click', function () { setPref('follow_stops', !st.prefs.follow_stops); });
        el.answer.addEventListener('click', function () { setPref('answer', !st.prefs.answer); });
        el.rec.addEventListener('click', function () { setPref('record', !st.prefs.record); });
        el.learnBtn.addEventListener('click', function () { setLearn(!learn.active); });
        doc.addEventListener('pointerdown', function (e) {
            if (!e.target.closest('.bd-pop, [data-pop], [data-snd]')) closePops();
        });
        doc.addEventListener('matsynth:viewchange', function (e) {
            visible = !!(e.detail && e.detail.view === 'band');
            if (visible) poll(); else { schedule(); closePops(); closeDrummer(); if (learn.active) setLearn(false); }
        });
        doc.addEventListener('visibilitychange', function () { if (!doc.hidden && visible) poll(); else schedule(); });
        // BPM o metro cambiati dalla barra di trasporto: si rileggono subito
        if (root.MatSynth.state) root.MatSynth.state.subscribe('daw', function () {
            if (!visible || doc.hidden) return;
            if (pollTimer) clearTimeout(pollTimer);
            pollTimer = setTimeout(poll, 100);
        });
        visible = !!el.root.offsetParent;
        render();
        poll();                          // la band puo' essere gia' accesa (altra pagina, ricarica)
        learnProbe();
    }

    if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', init); else init();

    pure.state = st;
    return pure;
});
