/* MatSynth - guitar_panel.js
 * Pannello dello strumento Chitarra nella scheda Suono della parte (part_panel.js). Un solo pannello per tutti i
 * modelli (guitar_models.js):
 *  - in testa il manico: le dita sulle corde e i tasti delle note che suonano davvero (evento `guitar_notes` del
 *    router, stessa scelta di corda di guitard e strings.py) e il tratto di corda fra il dito e il ponte che vibra;
 *  - le schede dei Modelli: Classica (guitard, una traccia sola: spenta se e' in uso altrove) e le otto chitarre del
 *    SoundFont;
 *  - lo Strum (spento, giu', alternato, su) e la sua velocita', uguali per ogni modello: per la Classica vanno a
 *    guitard (/api/cguitar), per il SoundFont sono i CC 86/87 della parte (li esegue il router, strum.py);
 *  - Classica: preset, tocco (polpastrello, unghia, plettro), tono, tecnica, mano, palm mute a pressione, MIDI learn;
 *  - SoundFont: filtro, inviluppo (con il sustain, CC 85 -> NRPN), riverbero e chorus della parte.
 * Animazioni solo transform/opacity e solo quando la traccia suona; ferme con prefers-reduced-motion (guitar.css). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.guitarPanel = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var NODE = typeof module === 'object' && module.exports;
    var tx = (NODE ? require('./i18n.js') : root.MatSynth.i18n).t;
    function GM() { return NODE ? require('./guitar_models.js') : root.MatSynth.guitarModels; }
    function L() { return NODE ? require('./live.js') : root.MatSynth.live; }

    /* ══════════════════ Parte pura ══════════════════ */

    var STRUM = ['strum', 'strum_speed'];               // in cima, per ogni modello
    // comandi della Classica fuori dallo strum, a gruppi (guitar_params.CLASSICAL)
    // `real` = corde reali (una nota per corda, come una chitarra vera); vale anche per le chitarre del SoundFont (CC88)
    var LAYOUT = [['tono', ['bright', 'pluck', 'body', 'decay']], ['tecnica', ['real', 'bend_range']],
        ['mano', ['touch', 'flat', 'vel_touch', 'palm', 'noise', 'beat']]];   // `flat` = il pulsante "Nessuno" del tocco, non un comando a se'
    // valori iniziali = preset "Nylon" (guitar_params.py)
    var DEFAULTS = { bright: 64, pluck: 64, body: 64, decay: 64, strum: 0, strum_speed: 64, real: 127, noise: 40,
        bend_range: 0, palm: 0, touch: 64, flat: 0, vel_touch: 0, beat: 64 };
    // comandi a scatti: [id della scelta, valore mandato], stesse fasce di guitard.cpp (guitar_params.*_STEPS)
    var SEGMENTS = {
        strum: [['off', 0], ['down', 40], ['alternate', 80], ['up', 112]],
        touch: [['finger', 20], ['nail', 64], ['pick', 110]],
        bend_range: [['2', 0], ['5', 64], ['12', 110]]
    };
    var SWITCHES = { real: true, vel_touch: true };   // real = corde reali (da 64 acceso); vel_touch = tocco secondo la velocity (da 64 acceso)
    // manopole delle chitarre del SoundFont: CC della parte (midi_router.CC_KEYS)
    var SF_GROUPS = [
        { id: 'filtro', title: 'guitar.g_filtro', ccs: [[74, 'guitar.k_tone'], [71, 'guitar.k_resonance']], color: '#ffb454' },
        { id: 'inviluppo', title: 'guitar.g_inviluppo', ccs: [[73, 'guitar.k_attack'], [75, 'guitar.k_decay'], [85, 'guitar.k_sustain'],
            [72, 'guitar.k_release']], color: '#5fd3a0' },
        { id: 'effetti', title: 'guitar.g_effetti', ccs: [[91, 'guitar.k_reverb'], [93, 'guitar.k_chorus']], color: '#7c9cff' }
    ];
    var SF_DEF = { 71: 64, 72: 64, 73: 64, 74: 64, 75: 64, 85: 0, 89: 64, 91: 0, 93: 0, 88: 127 };

    // Scelta attiva di un comando a scatti per il valore v (fasce di guitard.cpp e di strum.py).
    function segmentOf(name, v) {
        v = Number(v) || 0;
        if (name === 'strum') return v < 32 ? 'off' : v < 64 ? 'down' : v < 96 ? 'alternate' : 'up';
        var i = v < 43 ? 0 : v < 86 ? 1 : 2;
        return SEGMENTS[name][i][0];
    }

    // Scelta del tocco da mostrare: "Nessuno" (la classica di prima, CC83 `flat` da 64) prevale sulle tre fasce del CC82.
    function touchChoice(values) { return (Number(values.flat) || 0) >= 64 ? 'none' : segmentOf('touch', values.touch); }

    /* Mano destra: comandi della parte (strum.py, strum_styles.py: li esegue il router, per tutti i modelli, Classica
     * compresa). nome -> [chiave CC della parte, iniziale]; chiave assente = l'iniziale. `style` (119) = numero dello
     * stile del Ritmo (0 = Libera), `pace` (20) andatura, `voicing` (21) accordo da chitarra, `intensity` (90). */
    var SHAPE = { sync: [102, 0], swing: [104, 0], accel: [106, 0], force: [107, 0], up_n: [108, 127], down_n: [109, 127],
        up_vel: [110, 127], profile: [111, 48], h_time: [114, 0], h_vel: [115, 0], ring: [116, 48], damp: [117, 127],
        chuck: [118, 0], style: [119, 0], pace: [20, 64], voicing: [21, 127], intensity: [90, 64],
        chuck_lvl: [22, 64], chuck_kind: [23, 0], chuck_chord: [24, 64] };
    // stoppate del Ritmo: con la sinistra o col palmo (apagado); `style` = come vuole lo stile (rumba col palmo)
    var CHUCK_KINDS = [['style', 0], ['left', 64], ['palm', 127]];
    function chuckKindOf(v) { v = Number(v) || 0; return v < 43 ? 'style' : v < 85 ? 'left' : 'palm'; }
    // Stili del Ritmo, nell'ordine di strum_styles.STYLES (valore della 119 = posizione + 1): famiglia, velocita' della
    // pennata consigliata e lo schema in 4/4 per la scheda (un carattere per passo, come strum_styles)
    var RHYTHM = [
        { id: 'drums', fam: 'follow' },
        { id: 'rock', fam: 'strum', speed: 96, pat: ['duDuduDu'] },
        { id: 'pop', fam: 'strum', speed: 84, pat: ['D.dU.Udu'] },
        { id: 'ballad', fam: 'strum', speed: 60, pat: ['D..u.udu'] },
        { id: 'folk', fam: 'strum', speed: 80, pat: ['B.dUA.dU'] },
        { id: 'country', fam: 'strum', speed: 92, pat: ['B.cuA.cu'] },
        { id: 'waltz', fam: 'strum', speed: 72, pat: ['B.c.A.c.'] },
        { id: 'reggae', fam: 'strum', speed: 110, pat: ['..k...k.'] },
        { id: 'funk', fam: 'strum', speed: 110, pat: ['D.duXudu.ud.XudU'] },
        { id: 'blues', fam: 'strum', speed: 88, pat: ['d.uD.ud.uD.u'] },
        { id: 'arpeggio', fam: 'finger', speed: 70, pat: ['B123A321'] },
        { id: 'travis', fam: 'finger', speed: 70, pat: ['P2A1B2A1'] },
        { id: 'bossa', fam: 'finger', speed: 70, pat: ['P.T.BT.T', 'B.T.B.T.'] },
        { id: 'rumba', fam: 'strum', speed: 104, pat: ['D.XudUXu', 'R.XudUXu'] },
        { id: 'rasgueado', fam: 'strum', speed: 104, pat: ['R.dUR.dU'] }
    ];
    // I tuoi strumming (strum_editor.js, /api/strum/styles): id 'u<valore della 119>'
    var userStyles = [];
    function setUserStyles(list) {
        userStyles = (list || []).map(function (e) {
            var fingers = e.bars.every(function (b) { return /^[BA123TP.]+$/.test(b.g); });
            return { id: 'u' + e.value, value: e.value, fam: fingers ? 'finger' : 'strum', speed: e.speed, name: e.name, meter: e.meter,
                pat: e.bars.map(function (b) { return b.g; }), force: e.bars.map(function (b) { return b.f; }), bars: e.bars };
        });
    }
    function userById(id) { for (var i = 0; i < userStyles.length; i++) if (userStyles[i].id === id) return userStyles[i]; return null; }
    var LEGACY = { 16: 'rock', 32: 'folk', 48: 'pop', 64: 'rock', 80: 'reggae', 96: 'waltz', 112: 'ballad' };   // Ripeti di prima
    var PACES = [['half', 20, '½×'], ['normal', 64, '1×'], ['double', 110, '2×']];
    // regolazioni fini: [gruppo, [comandi]]; il gruppo `free` vale solo per la mano Libera
    var FINE = [['strum', ['accel', 'force', 'profile', 'up_vel']], ['free', ['up_n', 'down_n', 'damp', 'chuck']],
        ['ring', ['ring']]];
    var SHAPE_SWITCHES = { damp: true };

    function rhythmById(id) { for (var i = 0; i < RHYTHM.length; i++) if (RHYTHM[i].id === id) return RHYTHM[i]; return userById(id); }
    function styleValue(id) {
        for (var i = 0; i < RHYTHM.length; i++) if (RHYTHM[i].id === id) return i + 1;
        var u = userById(id);
        return u ? u.value : 0;
    }
    // Lo stile del Ritmo dai comandi della parte (come strum.rhythm_of), o null = mano Libera.
    function styleIdOf(v, sync) {
        v = Number(v) || 0;
        if (v <= 0) return null;
        if ((Number(sync) || 0) < 64 && userById('u' + v)) return 'u' + v;
        if (v >= 16) return (Number(sync) || 0) >= 64 ? LEGACY[v - v % 16] || null : null;
        return v <= RHYTHM.length ? RHYTHM[v - 1].id : null;
    }
    // La mano destra: 'off' (ogni nota come la suoni), 'free' (ogni accordo una pennata), 'rhythm' (accompagna a tempo).
    function handOf(strum, shape) {
        if (segmentOf('strum', strum) === 'off') return 'off';
        return styleIdOf(shape && shape.style, shape && shape.sync) ? 'rhythm' : 'free';
    }
    function paceOf(v) { v = v === undefined || v === null ? 64 : Number(v) || 0; return v < 43 ? 'half' : v < 85 ? 'normal' : 'double'; }
    // I comandi della mano di una parte (CC della parte, o l'iniziale).
    function shapeOf(part) {
        var cc = (part && part.cc) || {}, out = {};
        Object.keys(SHAPE).forEach(function (n) { var v = cc[SHAPE[n][0]]; out[n] = Number.isInteger(v) ? v : SHAPE[n][1]; });
        return out;
    }
    // Durata di una pennata giu' su sei corde col Ritmo (strum.RHYTHM_SPREAD_MS, la Classica un quarto piu' morbida).
    function rhythmSpreadMs(v, classical) { return (70 - 58 * Math.max(0, Math.min(127, Number(v) || 0)) / 127) * (classical ? 1.25 : 1); }
    // Il disegno di un passo dello schema (strum_styles): [tipo, altezza o direzione, accento]
    function glyphOf(c) {
        switch (c) {
            case 'D': return ['down', 1, true];
            case 'd': return ['down', 1, false];
            case 'U': return ['up', 0.66, true];
            case 'u': return ['up', 0.5, false];
            case 'X': return ['mute', 1, true];
            case 'x': return ['mute', 1, false];
            case 'c': return ['down', 0.66, false];
            case 'k': return ['down', 0.45, true];
            case 'B': return ['bass', 0, true];
            case 'A': return ['bass', 0, false];
            case '1': case '2': case '3': return ['finger', +c, false];
            case 'T': return ['pinch', 3, false];
            case 'P': return ['pinch', 0, true];
            case 'R': return ['rasg', 1, true];
            default: return ['rest', 0, false];
        }
    }
    function shapeText(name, v) {
        v = Number(v) || 0;
        switch (name) {
            case 'swing': return Math.round(50 + 25 * v / 127) + '%';
            case 'chuck_lvl': return Math.round((0.25 + 0.75 * v / 64) * 100) + '%';   // strum.Rhythm.chuck_lvl
            case 'chuck_chord': return Math.round(v / 64 * 100) + '%';
            case 'up_n': case 'down_n': return String(2 + Math.round(v / 127 * 4));
            case 'up_vel': return Math.round(50 + 50 * v / 127) + '%';
            case 'profile': var d = (96 - v) / 96 * 8; return (d > 0.05 ? '−' : d < -0.05 ? '+' : '') + Math.abs(d).toFixed(0) + '%';
            case 'h_time': return Math.round(15 * v / 127) + ' ms';
            case 'h_vel': return '±' + Math.round(20 * v / 127) + '%';
            case 'ring': return Math.round(400 * v / 127) + ' ms';
            case 'chuck': return v === 0 ? tx('guitar.mai') : '≤ ' + v;
            default: return pct(v);
        }
    }

    function pct(v) { return Math.round(v * 100 / 127) + '%'; }
    // Tempo fra una corda e l'altra dello strum (strum.spacing_ms, guitard.cpp): 127 -> 4 ms, 0 -> 160 ms, esponenziale.
    function strumGapMs(v) { return 4 * Math.pow(40, 1 - (Number(v) || 0) / 127); }
    function secs(t) { return (t < 1 ? Math.round(t * 1000) + ' ms' : t.toFixed(1).replace('.', ',') + ' s'); }

    // Testo sotto la manopola della Classica: le grandezze vere dove guitard ne ha una.
    function knobText(name, v) {
        v = Number(v) || 0;
        if (name === 'decay') return secs(2 + 20 * Math.pow(v / 127, 1.3));                 // T60 del Mi basso
        if (name === 'strum_speed') return Math.round(strumGapMs(v)) + ' ms';              // tra una corda e l'altra
        if (name === 'strum_rhythm') return Math.round(rhythmSpreadMs(v)) + ' ms';         // tutta la pennata, col Ritmo
        return pct(v);
    }
    // Testo sotto le manopole del SoundFont: scarto dal suono del campione (64 = com'e'), sustain 0 = originale.
    function sfKnobText(cc, v) {
        v = Number(v) || 0;
        if (cc === 91 || cc === 93) return pct(v);
        if (cc === 85) return v === 0 ? tx('guitar.originale') : pct(v);
        var d = v - 64;
        return d === 0 ? '0' : (d > 0 ? '+' : '−') + Math.abs(d);
    }

    var PRESET_KEYS = { nylon: 'guitar.preset_nylon', dark: 'guitar.preset_dark', flamenco: 'guitar.preset_flamenco',
        arpeggio: 'guitar.preset_arpeggio', pick: 'guitar.preset_pick' };
    var CONTROL_KEYS = { bright: 'guitar.c_bright', pluck: 'guitar.c_pluck', body: 'guitar.c_body', decay: 'guitar.c_decay',
        strum: 'guitar.c_strum', strum_speed: 'guitar.c_strum_speed', real: 'guitar.c_real', noise: 'guitar.c_noise',
        bend_range: 'guitar.c_bend_range', palm: 'guitar.c_palm', touch: 'guitar.c_touch', vel_touch: 'guitar.c_vel_touch', beat: 'guitar.c_beat' };
    var GROUP_KEYS = { tono: 'guitar.g_tono', tecnica: 'guitar.g_tecnica', mano: 'guitar.g_mano' };
    var SHAPE_KEYS = { swing: 'guitar.k_swing', accel: 'guitar.k_accel', force: 'guitar.k_force', up_n: 'guitar.k_up_n',
        down_n: 'guitar.k_down_n', up_vel: 'guitar.k_up_vel', profile: 'guitar.k_profile', h_time: 'guitar.k_h_time',
        h_vel: 'guitar.k_h_vel', ring: 'guitar.k_ring', damp: 'guitar.k_damp', chuck: 'guitar.k_chuck', intensity: 'guitar.k_intensity',
        pace: 'guitar.k_pace', voicing: 'guitar.k_voicing', human: 'guitar.k_human', chuck_lvl: 'guitar.k_chuck_lvl',
        chuck_chord: 'guitar.k_chuck_chord', chuck_kind: 'guitar.k_chuck_kind' };
    var CHUCK_KIND_KEYS = { style: 'guitar.ck_style', left: 'guitar.ck_left', palm: 'guitar.ck_palm' };
    var CHUCK_KIND_HINTS = { style: 'guitar.ck_style_hint', left: 'guitar.ck_left_hint', palm: 'guitar.ck_palm_hint' };
    var FINE_KEYS = { strum: 'guitar.sg_strum', free: 'guitar.sg_free', ring: 'guitar.sg_ring' };
    var FAMILY_KEYS = { follow: 'guitar.fam_follow', strum: 'guitar.fam_pick', finger: 'guitar.fam_finger' };
    var HAND_KEYS = { off: 'guitar.h_off', free: 'guitar.h_free', rhythm: 'guitar.h_rhythm' };
    var HAND_HINTS = { off: 'guitar.h_off_hint', free: 'guitar.h_free_hint', rhythm: 'guitar.h_rhythm_hint' };
    var HAND_ICON = { off: 'fa-ban', free: 'fa-hand-paper', rhythm: 'fa-drum' };
    var STYLE_NAMES = { drums: 'guitar.rs_drums', rock: 'guitar.rs_rock', pop: 'guitar.rs_pop', ballad: 'guitar.rs_ballad',
        folk: 'guitar.rs_folk', country: 'guitar.rs_country', waltz: 'guitar.rs_waltz', reggae: 'guitar.rs_reggae',
        funk: 'guitar.rs_funk', blues: 'guitar.rs_blues', arpeggio: 'guitar.rs_arpeggio', travis: 'guitar.rs_travis',
        bossa: 'guitar.rs_bossa', rumba: 'guitar.rs_rumba', rasgueado: 'guitar.rs_rasgueado' };
    function styleLabel(id) { return STYLE_NAMES[id] ? tx(STYLE_NAMES[id]) : id; }
    var CHOICE_KEYS = { down: 'guitar.s_down', alternate: 'guitar.s_alternate', up: 'guitar.s_up',
        finger: 'guitar.t_finger', nail: 'guitar.t_nail', pick: 'guitar.t_pick', none: 'guitar.t_none' };
    var STRUM_ICON = { off: 'fa-ban', down: 'fa-arrow-down', alternate: 'fa-exchange-alt', up: 'fa-arrow-up' };

    function presetLabel(p) { return !p.user && PRESET_KEYS[p.id] ? tx(PRESET_KEYS[p.id]) : String(p.name || p.id); }
    function controlLabel(name) { return tx(CONTROL_KEYS[name]); }

    // Schede dei modelli: [{id, label, theme, icon, sub, current, ok, reason}].
    // ctx: {current (modello della parte), takenBy (traccia 0-based che usa la Classica, o null), classicalOn (bool|null)}
    function modelChips(ctx) {
        var gm = GM();
        return gm.MODELS.map(function (m) {
            var c = { id: m.id, label: gm.label(m.id), theme: m.theme, icon: m.icon,
                sub: m.engine === 'guitard' ? tx('guitar.d_classical') : tx('guitar.d_sf') + ' · GM ' + (m.program + 1),
                current: m.id === ctx.current, ok: true, reason: '' };
            if (m.engine === 'guitard' && !c.current) {
                if (ctx.takenBy !== null && ctx.takenBy !== undefined) { c.ok = false; c.reason = tx('guitar.in_uso', { n: ctx.takenBy + 1 }); }
                else if (ctx.classicalOn === false) { c.ok = false; c.reason = tx('guitar.classica_spenta'); }
            }
            return c;
        });
    }

    // Corde da far vibrare per un colpo: con lo strum tutte, in ordine (giu': dal Mi basso, su: dal cantino); se no una.
    // -> [indice della corda 0 = Mi basso], `alt` = colpo alternato corrente (true = su)
    function strumOrder(mode, alt, one) {
        if (mode === 'off') return [one % 6];
        var up = mode === 'up' || (mode === 'alternate' && alt);
        return up ? [5, 4, 3, 2, 1, 0] : [0, 1, 2, 3, 4, 5];
    }

    // Manico disegnato: 19 tasti come una classica vera, alla distanza vera (regola del 12° tasto), il 19° al 97%.
    var FRETS_DRAWN = 19;
    function fretPos(f) { return +((1 - Math.pow(2, -f / 12)) / (1 - Math.pow(2, -FRETS_DRAWN / 12)) * 97).toFixed(2); }
    // Dove sta il dito per il tasto f: a meta' fra i due tasti; 0 = corda a vuoto (al capotasto); oltre il 19° (il
    // cantino arriva al 24°) in fila verso il bordo.
    function fingerPos(f) {
        if (f <= 0) return 0.8;
        if (f > FRETS_DRAWN) return +Math.min(99.4, 97 + (f - FRETS_DRAWN) * 0.5).toFixed(2);
        return +((fretPos(f - 1) + fretPos(f)) / 2).toFixed(2);
    }

    // Corde e tasti delle note che suonano: le regole di strings.py e di pick() in guitard.cpp, cosi' le dita disegnate
    // sono quelle che la chitarra usa davvero. 0 = Mi basso.
    var OPEN = [40, 45, 50, 55, 59, 64], FRETS_ON = [19, 19, 19, 19, 19, 24];
    var LOW = OPEN[0], HIGH = OPEN[5] + 24;
    function fold(n) { while (n < LOW) n += 12; while (n > HIGH) n -= 12; return n; }
    function Fingers() { this.held = [null, null, null, null, null, null]; this.age = 0; }
    // -> {string, fret, note (piegata nell'estensione)}: la stessa nota ripizzica la sua corda, se no la piu' acuta
    // libera che la raggiunge, se no la piu' vecchia (la nota che c'era e' fermata).
    Fingers.prototype.on = function (note) {
        var n = fold(note), h = this.held, s, best = -1;
        for (s = 0; s < 6; s++) if (h[s] && h[s].note === n) { h[s].age = ++this.age; return { string: s, fret: n - OPEN[s], note: n }; }
        for (s = 5; s >= 0; s--) {
            if (n < OPEN[s] || n > OPEN[s] + FRETS_ON[s]) continue;
            if (!h[s]) { best = s; break; }
            if (best < 0 || h[s].age < h[best].age) best = s;
        }
        if (best < 0) return null;
        h[best] = { note: n, age: ++this.age };
        return { string: best, fret: n - OPEN[best], note: n };
    };
    // -> corda lasciata, o -1
    Fingers.prototype.off = function (note) {
        var n = fold(note);
        for (var s = 0; s < 6; s++) if (this.held[s] && this.held[s].note === n) { this.held[s] = null; return s; }
        return -1;
    };
    Fingers.prototype.clear = function () { this.held = [null, null, null, null, null, null]; };

    // Vibrazione disegnata: la frequenza vera non si vedrebbe, quindi rallentata (corde gravi lente, acute veloci, 6-16 Hz);
    // durata come in guitard: le gravi e le corde a vuoto suonano piu' a lungo, i tasti alti meno (secondi a 1/e).
    function vibHz(note) { return +(6 + Math.max(0, Math.min(1, (fold(note) - LOW) / 48)) * 10).toFixed(2); }
    function ringTau(string, fret) { return +((1.6 - string * 0.16) / (1 + 1.2 * Math.min(fret, 12) / 12)).toFixed(3); }
    // Ampiezza (px) del ventre al tempo t (s) dal pizzico: smorzata, oscillante; `tau` piu' corto al rilascio.
    function vibAmp(peak, hz, tau, t) { return t < 0 ? 0 : peak * Math.exp(-t / tau) * Math.cos(2 * Math.PI * hz * t); }

    // Classica con lo strum: guitard sfalsa le note da se', al router arrivano insieme. Ritardi (ms) per le corde di un
    // accordo nell'ordine in cui le prende la pennata (giu': dal Mi basso; su: dal cantino).
    function strumDelays(strs, up, gapMs) {
        var order = strs.slice().sort(function (a, b) { return up ? b - a : a - b; });
        return strs.map(function (s) { return Math.round(order.indexOf(s) * gapMs); });
    }

    /* ══════════════════ DOM ══════════════════ */

    var uid = 0;
    // icone del tocco: nessuno, dito, unghia, plettro (disegnate, cosi' non dipendono dal set di icone)
    var TOUCH_SVG = {
        none: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 2.4c1.7 0 3.3.6 4.6 1.5L5.9 16.6A7.6 7.6 0 0 1 12 4.4zm0 15.2c-1.7 0-3.3-.6-4.6-1.5L18.1 7.4A7.6 7.6 0 0 1 12 19.6z',
        finger: 'M9 22c-2.8 0-5-2.2-5-5v-6c0-.8.7-1.5 1.5-1.5S7 10.2 7 11v2V4.5C7 3.7 7.7 3 8.5 3S10 3.7 10 4.5V11l.1-1.5c0-.8.7-1.5 1.5-1.5s1.5.7 1.5 1.5V11V10c0-.8.7-1.5 1.5-1.5s1.4.7 1.4 1.5v1.2c0-.8.7-1.4 1.5-1.4S19 11.4 19 12.2V16c0 3.3-2.7 6-6 6H9z',
        nail: 'M12 2c2.6 0 4.5 2.2 4.5 4.8V20c0 1.1-.9 2-2 2h-5c-1.1 0-2-.9-2-2V6.8C7.5 4.2 9.4 2 12 2zm0 1.6c-1.6 0-2.8 1.3-2.8 3.2 0 1.2 1.2 2 2.8 2s2.8-.8 2.8-2c0-1.9-1.2-3.2-2.8-3.2z',
        pick: 'M12 22C8 18.5 3 12 3 7.5 3 4 6.8 2 12 2s9 2 9 5.5C21 12 16 18.5 12 22z'
    };
    function svgIcon(d, path) {           // dal parser HTML: l'SVG in linea prende il suo namespace da solo
        var w = d.createElement('span');
        w.className = 'gt-ticon-w';
        w.innerHTML = '<svg class="gt-ticon" viewBox="0 0 24 24" aria-hidden="true"><path d="' + path + '"/></svg>';
        return w;
    }

    function drawGlyph(g, gl, H) {
        var kind = gl[0], acc = gl[2], cls = 'gt-gl' + (acc ? ' gt-acc' : '');
        if (kind === 'down' || kind === 'up') {
            var len = (H - 8) * gl[1], top = kind === 'down' ? 4 : H - 4 - len, bot = top + len;
            g.appendChild(svgEl('path', { class: cls, d: kind === 'down'
                ? 'M0 ' + top + 'V' + bot + 'M-3 ' + (bot - 4) + 'L0 ' + bot + 'L3 ' + (bot - 4)
                : 'M0 ' + bot + 'V' + top + 'M-3 ' + (top + 4) + 'L0 ' + top + 'L3 ' + (top + 4) }));
        } else if (kind === 'mute') {
            g.appendChild(svgEl('path', { class: cls, d: 'M-3 9L3 17M3 9L-3 17' }));
        } else if (kind === 'bass') {
            g.appendChild(svgEl('circle', { class: cls + (acc ? ' gt-fill' : ''), cx: 0, cy: H - 6, r: 3 }));
        } else if (kind === 'finger') {
            g.appendChild(svgEl('circle', { class: cls + ' gt-fill', cx: 0, cy: H - 6 - gl[1] * 4.5, r: 1.8 }));
        } else if (kind === 'pinch') {
            if (gl[1] === 0) g.appendChild(svgEl('circle', { class: cls + ' gt-fill', cx: 0, cy: H - 6, r: 3 }));
            [1, 2, 3].forEach(function (f) {
                if (gl[1] === 0 && f < 3) return;
                g.appendChild(svgEl('circle', { class: cls + ' gt-fill', cx: 0, cy: H - 6 - f * 4.5, r: 1.8 }));
            });
        } else if (kind === 'rasg') {
            g.appendChild(svgEl('path', { class: cls, d: 'M-4 4L-1 20M-1.5 4L1 20M1 4L3 20M3.5 4L5 20' }));
        } else {
            g.appendChild(svgEl('circle', { class: 'gt-rest', cx: 0, cy: H / 2, r: 0.9 }));
        }
    }
    var svgNs = null;
    function svgEl(tag, attrs) {
        if (!svgNs) {                     // il namespace lo da' il parser HTML (nessun URL scritto nel codice)
            var probe = root.document.createElement('div');
            probe.innerHTML = '<svg></svg>';
            svgNs = probe.firstChild.namespaceURI;
        }
        var n = root.document.createElementNS(svgNs, tag);
        Object.keys(attrs).forEach(function (k) { n.setAttribute(k, attrs[k]); });
        return n;
    }

    // opts: {api, state, partId, model, getPart(), sendCC(cc, v, final), createKnob, createCoalescer, say, errorText}
    // -> {destroy, sync(part)}
    function mountConsole(host, opts) {
        var d = root.document, api = opts.api, gm = GM();
        var modelId = opts.model || 'classical', model = gm.model(modelId) || gm.model('classical');
        var classical = model.engine === 'guitard';
        var url = '/api/' + gm.CLASSICAL_ALIAS, me = 'gt' + (++uid), dead = false;
        var values = Object.assign({}, DEFAULTS), presets = [], current = null, classicalOn = null;
        var dragging = {}, knobs = {}, presetBtns = {}, switches = {}, segs = {}, sfKnobs = {};
        var palmHeld = null;
        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        function btn(cls, text) { var b = el('button', cls, text); b.type = 'button'; return b; }
        function fail(r) { if (!dead && opts.say) opts.say(opts.errorText(r), 'error'); }
        function part() { return opts.getPart ? opts.getPart() : null; }

        var box = el('div', 'gt gt-' + model.theme + (classical ? ' gt-classical' : ' gt-sf'));
        box.setAttribute('data-model', model.id);
        host.appendChild(box);

        /* ── manico: dita sulle note vere, corda che vibra fra il dito e il ponte, nome del modello ── */
        var hero = el('div', 'gt-hero');
        var neck = el('div', 'gt-neck');
        neck.setAttribute('aria-hidden', 'true');
        for (var f = 1; f <= FRETS_DRAWN; f++) {
            var fret = el('span', 'gt-fret');
            fret.style.left = fretPos(f) + '%';
            neck.appendChild(fret);
            if ([3, 5, 7, 9, 12, 15, 17, 19].indexOf(f) >= 0) {
                var dot = el('span', 'gt-dot' + (f === 12 ? ' gt-dot2' : ''));
                dot.style.left = ((fretPos(f - 1) + fretPos(f)) / 2) + '%';
                neck.appendChild(dot);
            }
        }
        var vibs = [], dots = [];
        for (var s = 0; s < 6; s++) {          // 0 = Mi basso, in basso come guardando la chitarra suonata
            var st = el('span', 'gt-str' + (s < 3 ? ' gt-wound' : ''));
            st.style.setProperty('--i', 5 - s);
            st.style.setProperty('--w', (2.6 - s * 0.32).toFixed(2) + 'px');
            neck.appendChild(st);
            // tratto che vibra: dal dito al ponte (a destra), un solo path per corda mosso da un rAF
            var vw = el('span', 'gt-vib');
            vw.style.setProperty('--i', 5 - s);
            vw.style.setProperty('--w', (2.6 - s * 0.32).toFixed(2));
            vw.innerHTML = '<svg viewBox="0 -10 1000 20" preserveAspectRatio="none"><path class="gt-vib-glow"/><path class="gt-vib-core"/></svg>';
            neck.appendChild(vw);
            var fd = el('span', 'gt-finger');
            fd.style.setProperty('--i', 5 - s);
            fd.style.setProperty('--w', (2.6 - s * 0.32).toFixed(2));
            neck.appendChild(fd);
            var ps = vw.querySelectorAll('path');
            vibs.push({ el: vw, paths: [ps[0], ps[1]], x0: 0, t0: 0, rel: -1, peak: 0, hz: 8, tau: 1, run: false });
            dots.push(fd);
        }
        hero.appendChild(neck);
        var plate = el('div', 'gt-plate');
        var pi = el('i', 'fas ' + model.icon + ' gt-plate-icon');
        pi.setAttribute('aria-hidden', 'true');
        plate.appendChild(pi);
        var pt = el('div', 'gt-plate-text');
        pt.appendChild(el('span', 'gt-plate-name', gm.label(model.id)));
        pt.appendChild(el('span', 'gt-plate-sub', classical ? tx('guitar.d_classical') : tx('guitar.d_sf') + ' · GM ' + (model.program + 1)));
        plate.appendChild(pt);
        hero.appendChild(plate);
        box.appendChild(hero);

        var fingers = new Fingers(), alt = false, lastStrum = 0, raf = 0, timers = [];
        var still = !!(root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches);
        var REL_TAU = 0.09;                    // il dito che lascia la corda la ferma in fretta
        function later(ms, fn) {
            var id = root.setTimeout(function () { timers.splice(timers.indexOf(id), 1); if (!dead) fn(); }, ms);
            timers.push(id);
        }
        function now() { return root.performance && root.performance.now ? root.performance.now() : Date.now(); }
        function frame() {
            raf = 0;
            var t1 = now(), any = false;
            vibs.forEach(function (v) {
                if (!v.run) return;
                var t = (t1 - v.t0) / 1000, env = v.peak * Math.exp(-t / v.tau);
                if (v.rel >= 0) env *= Math.exp(-Math.max(0, t1 - v.rel) / 1000 / REL_TAU);
                var a = still ? 0 : env * Math.cos(2 * Math.PI * v.hz * t);
                var d = 'M' + v.x0 + ' 0Q' + ((v.x0 + 1000) / 2) + ' ' + (2 * a).toFixed(2) + ' 1000 0';
                v.paths[0].setAttribute('d', d);
                v.paths[1].setAttribute('d', d);
                var lit = v.peak ? env / v.peak : 0;
                if (v.rel >= 0 && lit < 0.04) { v.run = false; v.el.classList.remove('gt-on'); return; }
                // tenuta: resta una scia tenue anche quando quasi non si muove piu'
                v.el.style.opacity = (v.rel >= 0 ? lit : 0.3 + 0.7 * lit).toFixed(3);
                if (lit < 0.02) { v.run = false; return; }
                any = true;
            });
            if (any) raf = root.requestAnimationFrame(frame);
        }
        function kick() { if (!raf && root.requestAnimationFrame) raf = root.requestAnimationFrame(frame); }
        function pluck(s, fretN, note, vel) {
            var v = vibs[s];
            v.x0 = Math.round(fingerPos(fretN) * 10);
            v.t0 = now(); v.rel = -1; v.run = true;
            v.peak = 1.2 + 3.8 * Math.max(1, vel) / 127;
            v.hz = vibHz(note); v.tau = ringTau(s, fretN);
            v.el.classList.add('gt-on');
            var dt = dots[s];
            dt.classList.remove('gt-press');
            void dt.offsetWidth;               // eslint-disable-line no-void
            dt.classList.add('gt-press');
            kick();
        }
        function press(r) {                    // il dito si appoggia (subito, anche se la pennata lo pizzica dopo)
            var dt = dots[r.string];
            dt.style.left = fingerPos(r.fret) + '%';
            dt.classList.toggle('gt-open', r.fret === 0);
            dt.classList.add('gt-on');
            hero.classList.add('gt-playing');
        }
        function lift(s) {
            dots[s].classList.remove('gt-on', 'gt-press');
            if (fingers.held.every(function (h) { return !h; })) hero.classList.remove('gt-playing');
            var v = vibs[s];
            if (v.el.classList.contains('gt-on') && v.rel < 0) { v.rel = now(); v.run = true; kick(); }
        }
        function clearAll() {
            timers.splice(0).forEach(function (id) { root.clearTimeout(id); });
            fingers.clear();
            for (var i = 0; i < 6; i++) lift(i);
        }
        function strike(r, vel, delay) {      // pizzica la corda del dito `r` (dopo `delay` ms se e' ancora sua)
            if (delay > 0) later(delay, function () { var h = fingers.held[r.string]; if (h && h.note === r.note) pluck(r.string, r.fret, r.note, vel); });
            else pluck(r.string, r.fret, r.note, vel);
        }
        function noteOn(note, vel) { var r = fingers.on(note); if (r) { press(r); strike(r, vel, 0); } }
        function noteOff(note) { var s = fingers.off(note); if (s >= 0) lift(s); }
        // Un gruppo di note del router (gia' in ordine, `dt` ms dal primo). Classica con lo strum: le note arrivano
        // insieme e guitard le sfalsa, quindi qui le dita si posano insieme e le corde si pizzicano in fila.
        function apply(list) {
            var mode = segmentOf('strum', values.strum), stagger = false;   // il router sfalsa le note, anche per la Classica
            var i = 0;
            while (i < list.length) {
                var e = list[i];
                if (stagger && e[1] >= 0 && e[2] > 0) {
                    var group = [];
                    while (i < list.length && list[i][1] >= 0 && list[i][2] > 0 && list[i][3] - e[3] <= 30) group.push(list[i++]);
                    var strumNow = function (group) {
                        var t = Date.now();
                        if (mode === 'alternate') alt = t - lastStrum > 1000 ? false : !alt;
                        lastStrum = t;
                        var up = mode === 'up' || (mode === 'alternate' && alt);
                        var rs = group.map(function (g) { var r = fingers.on(g[1]); if (r) press(r); return r; });
                        var del = strumDelays(rs.map(function (r) { return r ? r.string : -1; }), up, strumGapMs(values.strum_speed));
                        rs.forEach(function (r, k) { if (r) strike(r, group[k][2], del[k]); });
                    };
                    if (e[3] > 0) later(e[3], strumNow.bind(null, group)); else strumNow(group);
                    continue;
                }
                (function (ev) {
                    var run = function () {
                        if (ev[1] < 0) clearAll();
                        else if (ev[2] > 0) noteOn(ev[1], ev[2]);
                        else noteOff(ev[1]);
                    };
                    if (ev[3] > 0) later(ev[3], run); else run();
                })(e);
                i++;
            }
        }
        /* ── modelli ── */
        var chipsRow = el('div', 'gt-models');
        chipsRow.setAttribute('role', 'group');
        chipsRow.setAttribute('aria-label', tx('guitar.modello'));
        box.appendChild(chipsRow);
        var chipsKey = null, switching = false;
        function others() {
            var st = opts.state, live = L(), out = [];
            if (!st) return out;
            var daw = st.get ? st.get('daw') : null;
            for (var k = 0; k < 16; k++) if (k !== opts.partId && live.trackActive(daw, k)) out.push(st.getPart(k));
            return out;
        }
        function drawChips() {
            var list = modelChips({ current: model.id, takenBy: gm.classicalTakenBy(others()), classicalOn: classicalOn });
            var key = JSON.stringify(list);
            if (key === chipsKey) return;
            chipsKey = key;
            chipsRow.textContent = '';
            list.forEach(function (c) {
                var b = btn('gt-chip gt-' + c.theme);
                b.setAttribute('data-model', c.id);
                b.setAttribute('aria-pressed', c.current ? 'true' : 'false');
                if (!c.ok) b.setAttribute('aria-disabled', 'true');
                var ic = el('i', 'fas ' + c.icon + ' gt-chip-icon');
                ic.setAttribute('aria-hidden', 'true');
                b.appendChild(ic);
                b.appendChild(el('span', 'gt-chip-name', c.label));
                b.appendChild(el('span', 'gt-chip-sub', c.reason || c.sub));
                b.setAttribute('aria-label', c.label + ', ' + (c.reason || c.sub));
                chipsRow.appendChild(b);
            });
        }
        chipsRow.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('[data-model]') : null;
            if (!b || switching || b.getAttribute('aria-pressed') === 'true') return;
            if (b.getAttribute('aria-disabled') === 'true') {
                var why = b.querySelector('.gt-chip-sub');
                if (why && opts.say) opts.say(why.textContent, 'warn');
                return;
            }
            switching = true;
            box.classList.add('gt-switching');
            b.classList.add('gt-chip-go');
            gm.apply(opts.partId, b.getAttribute('data-model'), { api: api, state: opts.state, others: others(), say: opts.say,
                errorText: opts.errorText }).then(function () {
                switching = false;                      // se e' andato, part_panel rimonta il pannello col modello nuovo
                if (!dead) { box.classList.remove('gt-switching'); b.classList.remove('gt-chip-go'); }
            }, function () { switching = false; if (!dead) box.classList.remove('gt-switching'); });
        });

        var face = el('div', 'gt-face');
        box.appendChild(face);

        /* ── mano destra, per tutti i modelli: Spento / Libera (ogni accordo una pennata) / Ritmo (accompagna a tempo) ── */
        var shape = {}, shapeKnobs = {}, shapeSegs = {}, shapeSw = {}, cards = {}, lastStyle = classical ? 'arpeggio' : 'pop';
        Object.keys(SHAPE).forEach(function (n) { shape[n] = SHAPE[n][1]; });
        function sendShape(name, v, final) {
            shape[name] = v;
            opts.sendCC(SHAPE[name][0], v, final !== false);
            paintStrum();
        }
        var hand = el('div', 'gt-strum gt-hand');
        hand.appendChild(el('span', 'gt-sec-title', tx('guitar.mano_destra')));
        var handSeg = el('div', 'gt-strum-seg');
        handSeg.setAttribute('role', 'group');
        handSeg.setAttribute('aria-label', tx('guitar.mano_destra'));
        segs.hand = {};
        ['off', 'free', 'rhythm'].forEach(function (id) {
            var b = btn('gt-sbtn');
            b.setAttribute('data-v', id);
            b.title = tx(HAND_HINTS[id]);
            var ic = el('i', 'fas ' + HAND_ICON[id]);
            ic.setAttribute('aria-hidden', 'true');
            b.appendChild(ic);
            b.appendChild(el('span', '', tx(HAND_KEYS[id])));
            b.addEventListener('click', function () { chooseHand(id); });
            segs.hand[id] = b;
            handSeg.appendChild(b);
        });
        hand.appendChild(handSeg);

        // Libera: la direzione della pennata
        var dirSeg = el('div', 'gt-dir gt-only-free');
        dirSeg.setAttribute('role', 'group');
        dirSeg.setAttribute('aria-label', controlLabel('strum'));
        segs.strum = {};
        SEGMENTS.strum.slice(1).forEach(function (o) {
            var b = btn('gt-dbtn');
            b.setAttribute('data-v', o[0]);
            var ic = el('i', 'fas ' + STRUM_ICON[o[0]]);
            ic.setAttribute('aria-hidden', 'true');
            b.appendChild(ic);
            b.appendChild(el('span', '', tx(CHOICE_KEYS[o[0]])));
            b.addEventListener('click', function () { setStrum('strum', o[1]); });
            segs.strum[o[0]] = b;
            dirSeg.appendChild(b);
        });
        hand.appendChild(dirSeg);

        // Ritmo: gli stili a schede, ognuna col suo schema disegnato (il cursore scorre mentre suona)
        var deck = el('div', 'gt-rhythm gt-only-rhythm');
        ['follow', 'strum', 'finger'].forEach(function (fam) {
            var sec = el('div', 'gt-rfam gt-rfam-' + fam);
            sec.appendChild(el('span', 'gt-rfam-title', tx(FAMILY_KEYS[fam])));
            var grid = el('div', 'gt-rgrid');
            grid.setAttribute('role', 'group');
            grid.setAttribute('aria-label', tx(FAMILY_KEYS[fam]));
            RHYTHM.filter(function (st) { return st.fam === fam; }).forEach(function (st) {
                var b = btn('gt-rcard');
                b.setAttribute('data-id', st.id);
                b.appendChild(el('span', 'gt-rname', styleLabel(st.id)));
                var sub = el('span', 'gt-rsub', st.fam === 'follow' ? tx('guitar.rs_drums_sub') : '');
                b.appendChild(sub);
                var strip = el('span', 'gt-rstrip');
                b.appendChild(strip);
                b.addEventListener('click', function () { chooseStyle(st.id); });
                cards[st.id] = { el: b, strip: strip, sub: sub, tokens: undefined, ph: null, cells: [] };
                drawStrip(st.id, st.pat ? st.pat[0] : null, 4);
                grid.appendChild(b);
            });
            sec.appendChild(grid);
            deck.appendChild(sec);
        });
        var mine = el('div', 'gt-rfam gt-rfam-mine');
        mine.appendChild(el('span', 'gt-rfam-title', tx('strum.miei')));
        var mineGrid = el('div', 'gt-rgrid');
        mineGrid.setAttribute('role', 'group');
        mineGrid.setAttribute('aria-label', tx('strum.miei'));
        mine.appendChild(mineGrid);
        deck.appendChild(mine);
        hand.appendChild(deck);

        var editor = null, mineKey = '';
        function drawMine() {
            var key = JSON.stringify(userStyles);
            if (key === mineKey) return;
            mineKey = key;
            Object.keys(cards).forEach(function (id) { if (id.charAt(0) === 'u') delete cards[id]; });
            mineGrid.textContent = '';
            userStyles.forEach(function (st) {
                var wrap = el('div', 'gt-rwrap');
                var b = btn('gt-rcard');
                b.setAttribute('data-id', st.id);
                b.appendChild(el('span', 'gt-rname', st.name));
                b.appendChild(el('span', 'gt-rsub', st.meter));
                var strip = el('span', 'gt-rstrip');
                b.appendChild(strip);
                b.addEventListener('click', function () { chooseStyle(st.id); });
                cards[st.id] = { el: b, strip: strip, sub: b.querySelector ? b.querySelector('.gt-rsub') : null, tokens: undefined, ph: null, cells: [] };
                var pen = btn('gt-redit');
                pen.setAttribute('aria-label', tx('strum.modifica') + ': ' + st.name);
                pen.title = tx('strum.modifica');
                var ic = el('i', 'fas fa-pen');
                ic.setAttribute('aria-hidden', 'true');
                pen.appendChild(ic);
                pen.addEventListener('click', function () { chooseStyle(st.id); openEditor(st.value); });
                wrap.appendChild(b);
                wrap.appendChild(pen);
                mineGrid.appendChild(wrap);
                drawStrip(st.id, st.pat[0], +st.meter.split('/')[0]);
            });
            var add = btn('gt-rcard gt-radd');
            add.appendChild(el('span', 'gt-rplus', '+'));
            add.appendChild(el('span', 'gt-rname', tx('strum.nuovo')));
            add.addEventListener('click', newStyle);
            mineGrid.appendChild(add);
        }
        function takeStyles(list, origin) {
            setUserStyles(list);
            drawMine();
            paintStrum();
            if (editor) editor.remote(list, origin);
        }
        function openEditor(value) {
            var SE = root.MatSynth && root.MatSynth.strumEditor, u = userById('u' + value);
            if (!SE || !u || editor) return;
            editor = SE.open({ api: api, partId: opts.partId, theme: model.theme, say: opts.say, errorText: opts.errorText,
                style: { value: u.value, name: u.name, meter: u.meter, speed: u.speed, bars: u.bars },
                presets: RHYTHM.filter(function (r) { return r.pat; }).map(function (r) { return { label: styleLabel(r.id), pat: r.pat, speed: r.speed }; }),
                svg: svgEl, glyph: function (g, c, H) { drawGlyph(g, glyphOf(c), H); },
                onClose: function () {
                    editor = null;
                    api.request('GET', '/api/strum/styles').then(function (r) {
                        if (dead || !r.ok || !r.body) return;
                        takeStyles(r.body.styles);
                        var st = userById('u' + value);
                        if (st) chooseStyle(st.id);
                        else sendShape('style', styleValue('pop'));           // cancellato: si torna al pop
                    });
                } });
        }
        function newStyle() {
            var SE = root.MatSynth && root.MatSynth.strumEditor;
            if (!SE) return;
            var on = handNow() === 'rhythm' ? rhythmById(styleIdOf(shape.style, shape.sync)) : null;      // parte da quello che suoni
            var body = SE.starter(SE.freeName(userStyles, tx('strum.mio')), on && on.pat, on && on.speed);
            api.request('POST', '/api/strum/styles', body).then(function (r) {
                if (!r.ok) { fail(r); return; }
                if (dead) return;
                takeStyles(r.body.styles);
                chooseStyle('u' + r.body.value);
                openEditor(r.body.value);
            });
        }

        // comandi sotto: velocita' della pennata (tutte e due), e del Ritmo intensita', andatura, swing, umanizza, accordo
        var ctl = el('div', 'gt-hand-row gt-not-off');
        var speedKnob = opts.createKnob({ label: controlLabel('strum_speed'), ariaLabel: controlLabel('strum_speed'), min: 0, max: 127,
            def: 64, size: 'lg', color: 'var(--gt-accent)',
            format: function (v) { return handNow() === 'rhythm' ? knobText('strum_rhythm', v) : knobText('strum_speed', v); },
            onChange: function (v, final) { setStrum('strum_speed', v, !!final, true); },
            onDrag: function (on) { dragging.strum_speed = on; } });
        speedKnob.el.classList.add('gt-speed');
        ctl.appendChild(speedKnob.el);
        function shapeKnob(name, cls, onChange, fmt) {
            var label = tx(SHAPE_KEYS[name]);
            var k = opts.createKnob({ label: label, ariaLabel: label, min: 0, max: 127, def: SHAPE[name] ? SHAPE[name][1] : 0,
                size: 'lg', color: 'var(--gt-accent)', format: fmt || function (v) { return shapeText(name, v); },
                onChange: onChange || function (v, final) { sendShape(name, v, !!final); },
                onDrag: function (on) { dragging['sh' + name] = on; } });
            if (cls) k.el.classList.add(cls);
            shapeKnobs[name] = k;
            return k;
        }
        ctl.appendChild(shapeKnob('intensity', 'gt-only-rhythm', null, pct).el);
        var paceSeg = el('div', 'gt-seg gt-only-rhythm');
        paceSeg.setAttribute('role', 'group');
        paceSeg.setAttribute('aria-label', tx(SHAPE_KEYS.pace));
        paceSeg.appendChild(el('span', 'gt-seg-lbl', tx(SHAPE_KEYS.pace)));
        var paceBtns = el('div', 'gt-seg-btns');
        shapeSegs.pace = {};
        PACES.forEach(function (o) {
            var b = btn('gt-seg-btn', o[2]);
            b.addEventListener('click', function () { sendShape('pace', o[1]); });
            shapeSegs.pace[o[0]] = b;
            paceBtns.appendChild(b);
        });
        paceSeg.appendChild(paceBtns);
        ctl.appendChild(paceSeg);
        ctl.appendChild(shapeKnob('swing', 'gt-only-rhythm').el);
        ctl.appendChild(shapeKnob('human', 'gt-only-rhythm', function (v, final) {      // tempo e forza insieme
            shape.h_time = v; shape.h_vel = v;
            opts.sendCC(SHAPE.h_time[0], v, !!final);
            opts.sendCC(SHAPE.h_vel[0], v, !!final);
        }, pct).el);
        var voiceSw = btn('gt-switch gt-only-rhythm', tx(SHAPE_KEYS.voicing));
        voiceSw.title = tx('guitar.voicing_hint');
        voiceSw.addEventListener('click', function () { sendShape('voicing', shape.voicing >= 64 ? 0 : 127); });
        shapeSw.voicing = voiceSw;
        ctl.appendChild(voiceSw);
        var realSw = null;                // SoundFont: le corde reali sono un comando della parte (CC88); la Classica ha il suo nel gruppo Tecnica
        if (!classical) {
            realSw = btn('gt-switch gt-real', controlLabel('real'));
            realSw.title = tx('guitar.real_hint');
            realSw.addEventListener('click', function () {
                var v = realSw.getAttribute('aria-pressed') === 'true' ? 0 : 127;
                realSw.setAttribute('aria-pressed', v >= 64 ? 'true' : 'false');
                opts.sendCC(+gm.REAL_CC, v, true);
            });
            hand.appendChild(realSw);
        }
        hand.appendChild(ctl);
        // stoppate: con la sinistra (un'ombra d'accordo sotto il colpo) o col palmo (l'accordo tagliato), volume, quanto accordo
        var chuckRow = el('div', 'gt-hand-row gt-chuck-row gt-only-rhythm');
        var kindSeg = el('div', 'gt-seg gt-chuck-kind');
        kindSeg.setAttribute('role', 'group');
        kindSeg.setAttribute('aria-label', tx(SHAPE_KEYS.chuck_kind));
        kindSeg.appendChild(el('span', 'gt-seg-lbl', tx(SHAPE_KEYS.chuck_kind)));
        var kindBtns = el('div', 'gt-seg-btns');
        shapeSegs.chuck_kind = {};
        CHUCK_KINDS.forEach(function (o) {
            var b = btn('gt-seg-btn', tx(CHUCK_KIND_KEYS[o[0]]));
            b.title = tx(CHUCK_KIND_HINTS[o[0]]);
            b.setAttribute('data-v', o[0]);
            b.addEventListener('click', function () { sendShape('chuck_kind', o[1]); });
            shapeSegs.chuck_kind[o[0]] = b;
            kindBtns.appendChild(b);
        });
        kindSeg.appendChild(kindBtns);
        chuckRow.appendChild(kindSeg);
        chuckRow.appendChild(shapeKnob('chuck_lvl').el);
        var chordKnob = shapeKnob('chuck_chord');
        chordKnob.el.classList.add('gt-chuck-chord');
        chuckRow.appendChild(chordKnob.el);
        hand.appendChild(chuckRow);
        face.appendChild(hand);

        // regolazioni fini della pennata (chiuse)
        var shapeBox = el('details', 'gt-shape gt-not-off');
        shapeBox.appendChild(el('summary', 'gt-shape-sum', tx('guitar.g_fine')));
        var shapeBody = el('div', 'gt-shape-body');
        shapeBox.appendChild(shapeBody);
        FINE.forEach(function (g) {
            var gr = group(tx(FINE_KEYS[g[0]]), 'gt-g-shape gt-g-' + g[0] + (g[0] === 'free' ? ' gt-only-free' : ''));
            g[1].forEach(function (name) {
                if (SHAPE_SWITCHES[name]) {
                    var sw = btn('gt-switch', tx(SHAPE_KEYS[name]));
                    sw.addEventListener('click', function () { sendShape(name, shape[name] >= 64 ? 0 : 127); });
                    shapeSw[name] = sw;
                    gr.row.appendChild(sw);
                    return;
                }
                gr.row.appendChild(shapeKnob(name).el);
            });
            shapeBody.appendChild(gr.el);
        });
        face.appendChild(shapeBox);

        // Lo schema di una scheda: un passo = una colonna (frecce giu'/su, stoppate, basso e dita), i tempi segnati.
        function drawStrip(id, tokens, pulses) {
            var c = cards[id];
            if (!c || c.tokens === tokens) return;
            c.tokens = tokens;
            c.strip.textContent = '';
            c.cells = [];
            c.ph = null;
            if (!tokens) {
                var ic = el('i', 'fas fa-drum gt-rdrum');
                ic.setAttribute('aria-hidden', 'true');
                c.strip.appendChild(ic);
                return;
            }
            var n = tokens.length, W = 10, H = 26, svg = svgEl('svg', { viewBox: '0 0 ' + n * W + ' ' + H, preserveAspectRatio: 'none',
                class: 'gt-rsvg', 'aria-hidden': 'true' });
            var per = pulses > 0 && n % pulses === 0 ? n / pulses : 0;
            for (var k = 0; k < n; k++) if (per && k % per === 0) svg.appendChild(svgEl('rect', { x: k * W, y: 0, width: 0.6, height: H,
                class: k === 0 ? 'gt-rbar' : 'gt-rbeat' }));
            c.ph = svgEl('rect', { x: 0, y: 0, width: W, height: H, rx: 2, class: 'gt-rph' });
            svg.appendChild(c.ph);
            for (var i = 0; i < n; i++) {
                var g = svgEl('g', { class: 'gt-rg', transform: 'translate(' + (i * W + W / 2) + ' 0)' });
                drawGlyph(g, glyphOf(tokens[i]), H);
                svg.appendChild(g);
                c.cells.push(g);
            }
            c.strip.appendChild(svg);
        }
        // Un passo suonato (evento strum_step del router): la scheda dello stile scelto si accende e il cursore avanza.
        var stepOn = null, flip = false;
        function onStep(m) {
            if (editor) editor.step(m);
            if (m.slot < 0 || !m.style) {
                if (stepOn && cards[stepOn]) cards[stepOn].el.classList.remove('gt-playing');
                stepOn = null;
                return;
            }
            var c = cards[m.style];
            if (!c) return;
            if (stepOn !== m.style) {
                if (stepOn && cards[stepOn]) cards[stepOn].el.classList.remove('gt-playing');
                stepOn = m.style;
                c.el.classList.add('gt-playing');
            }
            drawStrip(m.style, m.tokens, m.pulses);
            if (m.style === 'drums') c.sub.textContent = m.playing ? '→ ' + styleLabel(m.playing) : tx('guitar.rs_drums_sub');
            if (c.ph) c.ph.setAttribute('x', m.slot * 10);
            var cell = c.cells[m.slot];
            if (cell) { flip = !flip; cell.setAttribute('class', 'gt-rg ' + (flip ? 'gt-hit-a' : 'gt-hit-b')); }
            if (c.lastCell && c.lastCell !== cell) c.lastCell.setAttribute('class', 'gt-rg');
            c.lastCell = cell;
        }

        function handNow() { return handOf(values.strum, shape); }
        function chooseHand(id) {
            if (id === 'off') { setStrum('strum', 0); return; }
            if (id === 'free') {
                if (styleIdOf(shape.style, shape.sync)) { lastStyle = styleIdOf(shape.style, shape.sync); sendShape('style', 0); }
                if (shape.sync >= 64) sendShape('sync', 0);
                if (segmentOf('strum', values.strum) === 'off') setStrum('strum', 40);
                return;
            }
            chooseStyle(styleIdOf(shape.style, shape.sync) || lastStyle);
        }
        function chooseStyle(id) {
            var st = rhythmById(id);
            if (!st) return;
            lastStyle = id;
            if (segmentOf('strum', values.strum) === 'off') setStrum('strum', 80);
            if (shape.sync >= 64) sendShape('sync', 0);
            sendShape('style', styleValue(id));
            if (st.speed !== undefined) setStrum('strum_speed', st.speed);
        }

        var coal = opts.createCoalescer(function (name, value) {
            var changes = {};
            changes[name] = value;
            api.request('POST', url, { changes: changes, origin: me }).then(function (r) {
                if (!r.ok) fail(r); else if (!dead && r.body) { current = r.body.preset; paint(); }
            });
        }, 40);
        function setStrum(name, v, final, fromKnob) {
            values[name] = v;
            if (!fromKnob) paint(); else paintStrum();
            if (classical) { current = null; coal.push(name, v, null, final !== false); paintPresets(); return; }
            opts.sendCC(name === 'strum' ? +gm.STRUM_CC : +gm.SPEED_CC, v, final !== false);
        }
        function paintStrum() {
            var h = handNow();
            box.setAttribute('data-hand', h);
            box.setAttribute('data-strum', segmentOf('strum', values.strum));
            Object.keys(segs.hand).forEach(function (id) { segs.hand[id].setAttribute('aria-pressed', id === h ? 'true' : 'false'); });
            var dir = segmentOf('strum', values.strum);
            Object.keys(segs.strum).forEach(function (id) { segs.strum[id].setAttribute('aria-pressed', h === 'free' && id === dir ? 'true' : 'false'); });
            var on = h === 'rhythm' ? styleIdOf(shape.style, shape.sync) : null;
            Object.keys(cards).forEach(function (id) { cards[id].el.setAttribute('aria-pressed', id === on ? 'true' : 'false'); });
            var rs = on ? rhythmById(on) : null;          // le dita non stoppano: la riga delle stoppate solo per la pennata
            box.setAttribute('data-rfam', rs ? (rs.fam === 'follow' ? 'strum' : rs.fam) : '');
            if (!dragging.strum_speed) speedKnob.set(values.strum_speed);
            paintShape();
        }
        function paintShape() {
            Object.keys(shapeKnobs).forEach(function (n) {
                if (dragging['sh' + n]) return;
                shapeKnobs[n].set(n === 'human' ? Math.max(shape.h_time, shape.h_vel) : shape[n]);
            });
            Object.keys(shapeSw).forEach(function (n) { shapeSw[n].setAttribute('aria-pressed', shape[n] >= 64 ? 'true' : 'false'); });
            var pc = paceOf(shape.pace);
            Object.keys(shapeSegs.pace).forEach(function (id) { shapeSegs.pace[id].setAttribute('aria-pressed', id === pc ? 'true' : 'false'); });
            var ck = chuckKindOf(shape.chuck_kind);
            Object.keys(shapeSegs.chuck_kind).forEach(function (id) { shapeSegs.chuck_kind[id].setAttribute('aria-pressed', id === ck ? 'true' : 'false'); });
            box.setAttribute('data-chuck', ck);
        }

        function paintPresets() {
            Object.keys(presetBtns).forEach(function (id) { presetBtns[id].setAttribute('aria-pressed', id === current ? 'true' : 'false'); });
        }
        function paint() {
            paintStrum();
            Object.keys(knobs).forEach(function (k) { if (!dragging[k]) knobs[k].set(values[k]); });
            paintPresets();
            Object.keys(switches).forEach(function (k) { switches[k].setAttribute('aria-pressed', values[k] >= 64 ? 'true' : 'false'); });
            Object.keys(segs).forEach(function (k) {
                if (k === 'strum' || k === 'hand') return;
                var on = k === 'touch' ? touchChoice(values) : segmentOf(k, values[k]);
                Object.keys(segs[k]).forEach(function (id) { segs[k][id].setAttribute('aria-pressed', id === on ? 'true' : 'false'); });
            });
            if (classical) box.setAttribute('data-touch', touchChoice(values));
        }
        function take(body) {
            if (!body) return;
            if ('enabled' in body) { classicalOn = body.enabled !== false; drawChips(); }
            if (!classical) return;
            if (body.values) Object.keys(body.values).forEach(function (k) {
                if (!(k in values)) return;
                if (k === 'palm' && palmHeld !== null) return;   // durante il tocco lungo resta alzato
                values[k] = body.values[k];
            });
            if ('preset' in body) current = body.preset;
            if (body.presets) { presets = body.presets; drawPresets(); }
            paint();
        }

        var presetRow = null, learnTargets = {};
        function drawPresets() {
            if (!presetRow) return;
            presetRow.textContent = '';
            presetBtns = {};
            presets.forEach(function (p) {
                var b = btn('gt-preset', presetLabel(p));
                b.addEventListener('click', function () {
                    api.request('POST', url, { preset: p.id, origin: me }).then(function (r) { if (!r.ok) fail(r); else take(r.body); });
                });
                presetBtns[p.id] = b;
                if (!p.user) { presetRow.appendChild(b); return; }
                var wrap = el('div', 'gt-pwrap');
                wrap.appendChild(b);
                var x = btn('gt-pdel', '×');
                x.setAttribute('aria-label', tx('guitar.cancella') + ': ' + p.name);
                x.title = tx('guitar.cancella');
                x.addEventListener('click', function () {
                    if (root.confirm && !root.confirm(tx('guitar.confirm_del') + ' ' + p.name + '?')) return;
                    api.request('DELETE', url + '/presets/' + encodeURIComponent(p.id)).then(function (r) { if (!r.ok) fail(r); else take(r.body); });
                });
                wrap.appendChild(x);
                presetRow.appendChild(wrap);
            });
            paint();
        }

        function group(title, cls) {
            var g = el('div', 'gt-group ' + (cls || ''));
            g.appendChild(el('span', 'gt-sec-title', title));
            var row = el('div', 'gt-row');
            g.appendChild(row);
            return { el: g, row: row };
        }

        if (classical) buildClassical(); else buildSoundFont();

        function buildClassical() {
            presetRow = el('div', 'gt-presets');
            presetRow.setAttribute('role', 'group');
            presetRow.setAttribute('aria-label', tx('guitar.suono'));
            face.appendChild(presetRow);
            var saveRow = el('div', 'gt-save');
            var nameIn = el('input', 'gt-save-name');
            nameIn.type = 'text';
            nameIn.maxLength = 32;
            nameIn.placeholder = tx('guitar.nome_preset');
            nameIn.setAttribute('aria-label', tx('guitar.nome_preset'));
            var saveBtn = btn('gt-save-btn', tx('guitar.salva'));
            function save() {
                var name = nameIn.value.trim();
                if (!name) { nameIn.focus(); return; }
                api.request('POST', url + '/presets', { name: name }).then(function (r) {
                    if (!r.ok) { fail(r); return; }
                    if (!dead) { nameIn.value = ''; take(r.body); }
                });
            }
            saveBtn.addEventListener('click', save);
            nameIn.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); save(); } });
            saveRow.appendChild(nameIn);
            saveRow.appendChild(saveBtn);

            var groups = el('div', 'gt-groups');
            face.appendChild(groups);
            LAYOUT.forEach(function (g) {
                var gr = group(tx(GROUP_KEYS[g[0]]), 'gt-g-' + g[0]);
                g[1].forEach(function (name) {
                    var label = controlLabel(name);
                    if (name === 'flat') return;      // e' il primo pulsante del tocco, qui sotto
                    if (name === 'touch') {           // quattro icone grandi: nessuno (la classica di prima) + tre tocchi
                        var tw = el('div', 'gt-touch');
                        tw.setAttribute('role', 'group');
                        tw.setAttribute('aria-label', label);
                        tw.appendChild(el('span', 'gt-seg-lbl', label));
                        var tb = el('div', 'gt-touch-btns');
                        segs.touch = {};
                        [['none', null]].concat(SEGMENTS.touch).forEach(function (o) {
                            var b = btn('gt-tbtn');
                            b.setAttribute('data-v', o[0]);
                            b.appendChild(svgIcon(d, TOUCH_SVG[o[0]]));
                            b.appendChild(el('span', '', tx(CHOICE_KEYS[o[0]])));
                            b.addEventListener('click', function () {
                                if (o[1] === null) { set('flat', 127); return; }
                                if (values.flat >= 64) set('flat', 0);
                                set(name, o[1]);
                            });
                            segs.touch[o[0]] = b;
                            tb.appendChild(b);
                        });
                        tw.appendChild(tb);
                        gr.row.appendChild(tw);
                        learnTargets[name] = tw;
                        return;
                    }
                    if (SEGMENTS[name]) {
                        var seg = el('div', 'gt-seg');
                        seg.setAttribute('role', 'group');
                        seg.setAttribute('aria-label', label);
                        seg.appendChild(el('span', 'gt-seg-lbl', label));
                        var btns = el('div', 'gt-seg-btns');
                        segs[name] = {};
                        SEGMENTS[name].forEach(function (o) {
                            var b = btn('gt-seg-btn', '±' + o[0]);
                            b.addEventListener('click', function () { set(name, o[1]); });
                            segs[name][o[0]] = b;
                            btns.appendChild(b);
                        });
                        seg.appendChild(btns);
                        gr.row.appendChild(seg);
                        learnTargets[name] = seg;
                        return;
                    }
                    if (SWITCHES[name]) {
                        var sw = btn('gt-switch', label);
                        sw.addEventListener('click', function () { set(name, values[name] >= 64 ? 0 : 127); });
                        switches[name] = sw;
                        gr.row.appendChild(sw);
                        learnTargets[name] = sw;
                        return;
                    }
                    var k = opts.createKnob({ label: label, ariaLabel: label, min: 0, max: 127, def: DEFAULTS[name], size: 'lg',
                        color: 'var(--gt-accent)', format: function (v) { return knobText(name, v); },
                        onChange: function (v, final) {
                            values[name] = v;
                            current = null;
                            paintPresets();
                            coal.push(name, v, null, !!final);
                        },
                        onDrag: function (on) { dragging[name] = on; } });
                    knobs[name] = k;
                    gr.row.appendChild(k.el);
                    learnTargets[name] = k.el;
                });
                if (g[0] === 'mano') gr.row.appendChild(palmButton());
                groups.appendChild(gr.el);
            });
            face.appendChild(saveRow);
        }

        function set(name, v, final) {
            values[name] = v;
            current = null;
            paint();
            coal.push(name, v, null, final !== false);
        }

        function palmButton() {          // palm mute a pressione: col dito o col mouse, finche' resta premuto
            var hold = btn('gt-palm', tx('guitar.palm_hold'));
            hold.setAttribute('aria-pressed', 'false');
            var down = function (e) {
                if (palmHeld !== null) return;
                if (e && e.pointerId !== undefined && hold.setPointerCapture) {
                    try { hold.setPointerCapture(e.pointerId); } catch (_) { /* non serve */ }
                }
                palmHeld = values.palm;
                hold.setAttribute('aria-pressed', 'true');
                values.palm = 127;
                paint();
                coal.push('palm', 127, null, true);
            };
            var up = function () {
                if (palmHeld === null) return;
                var back = palmHeld;
                palmHeld = null;
                hold.setAttribute('aria-pressed', 'false');
                values.palm = back;
                paint();
                coal.push('palm', back, null, true);
            };
            hold.addEventListener('pointerdown', function (e) { e.preventDefault(); down(e); });
            hold.addEventListener('pointerup', up);
            hold.addEventListener('pointercancel', up);
            hold.addEventListener('lostpointercapture', up);
            hold.addEventListener('contextmenu', function (e) { e.preventDefault(); });   // tocco lungo: niente menu
            hold.addEventListener('keydown', function (e) { if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) { e.preventDefault(); down(); } });
            hold.addEventListener('keyup', function (e) { if (e.key === ' ' || e.key === 'Enter') up(); });
            hold.addEventListener('blur', up);
            return hold;
        }

        function buildSoundFont() {
            var groups = el('div', 'gt-groups');
            face.appendChild(groups);
            SF_GROUPS.forEach(function (g) {
                var gr = group(tx(g.title), 'gt-g-' + g.id);
                g.ccs.forEach(function (c) {
                    var cc = c[0], label = tx(c[1]);
                    var k = opts.createKnob({ label: label, ariaLabel: label + ' (CC' + cc + ')', min: 0, max: 127, def: SF_DEF[cc],
                        size: 'lg', bipolar: cc !== 91 && cc !== 93 && cc !== 85, color: g.color,
                        format: function (v) { return sfKnobText(cc, v); },
                        onChange: function (v, final) { opts.sendCC(cc, v, !!final); },
                        onDrag: function (on) { dragging['cc' + cc] = on; } });
                    sfKnobs[cc] = k;
                    gr.row.appendChild(k.el);
                });
                groups.appendChild(gr.el);
            });
            face.appendChild(el('p', 'gt-note', tx('guitar.sf_nota')));
        }

        // Chitarra del SoundFont: manopole e strum dai CC della parte (part_panel chiama sync a ogni aggiornamento).
        function sync(p) {
            if (dead) return;
            drawChips();
            if (!p) return;
            var sh = shapeOf(p);
            Object.keys(sh).forEach(function (n) { if (!dragging['sh' + n] && !(dragging.shhuman && (n === 'h_time' || n === 'h_vel'))) shape[n] = sh[n]; });
            if (classical) { paintStrum(); return; }      // lo strum della Classica e' del suo strumento (preset, learn)
            var cc = p.cc || {};
            Object.keys(sfKnobs).forEach(function (k) {
                if (dragging['cc' + k]) return;
                sfKnobs[k].set(Number.isInteger(cc[k]) ? cc[k] : SF_DEF[k]);
            });
            var st = gm.strumOf(p);
            values.strum = st.strum;
            values.strum_speed = st.speed;
            if (realSw) realSw.setAttribute('aria-pressed', st.real >= 64 ? 'true' : 'false');
            paintStrum();
        }

        paint();
        sync(part());

        // MIDI learn (cc_learn.js) della Classica: quale controller della tastiera muove ogni comando
        var CL = root.MatSynth && root.MatSynth.ccLearn;
        var learn = null;
        if (classical && CL) {
            learnTargets.strum = dirSeg;
            learnTargets.strum_speed = speedKnob.el;
            learn = CL.mount({ api: api, inst: gm.CLASSICAL_ALIAS, host: box, bar: plate, switches: SWITCHES,
                label: controlLabel, say: opts.say, errorText: opts.errorText });
            if (learn) Object.keys(learnTargets).forEach(function (k) { learn.bind(learnTargets[k], k); });
        }

        var unsub = api.on && classical ? api.on(gm.CLASSICAL_ALIAS + '_changed', function (m) {
            if (!m || !m.values || m.origin === me) return;
            take({ values: m.values });
            current = null;
            api.request('GET', url).then(function (r) { if (r.ok && !dead) take(r.body); });
        }) : function () {};
        var unsubPresets = api.on && classical ? api.on(gm.CLASSICAL_ALIAS + '_presets', function (m) { if (!dead) take(m); }) : function () {};
        // dita e corde: le note vere della parte di questo pannello (router, max 25 Hz; -1 = tutte ferme)
        var unsubAct = api.on && Number.isInteger(opts.partId) ? api.on('guitar_notes', function (m) {
            if (dead || !m || !Array.isArray(m.notes)) return;
            var mine = m.notes.filter(function (e) { return Array.isArray(e) && (e[0] === opts.partId || e[0] === -1); });
            if (mine.length) apply(mine);
        }) : function () {};
        // Ritmo: il passo che suona adesso (router, a ogni passo dello schema)
        var unsubStep = api.on && Number.isInteger(opts.partId) ? api.on('strum_step', function (m) {
            if (!dead && m && m.part === opts.partId) onStep(m);
        }) : function () {};
        drawMine();
        var unsubStyles = api.on ? api.on('strum_styles', function (m) { if (!dead && m && m.styles) takeStyles(m.styles, m.origin); }) : function () {};
        api.request('GET', '/api/strum/styles').then(function (r) { if (!dead && r.ok && r.body && r.body.styles) takeStyles(r.body.styles); });
        // Classica: valori e preset; per tutti: se guitard e' acceso (scheda Classica)
        api.request('GET', url).then(function (r) {
            if (dead) return;
            if (!r.ok) { if (classical) fail(r); else { classicalOn = false; drawChips(); } return; }
            take(r.body);
        });
        root.requestAnimationFrame && root.requestAnimationFrame(function () { box.classList.add('gt-in'); });

        return {
            sync: sync,
            destroy: function () {
                if (palmHeld !== null) coal.push('palm', palmHeld, null, true);   // chiuso col dito ancora giu'
                if (learn) learn.destroy();
                if (editor) editor.close();
                dead = true; unsub(); unsubPresets(); unsubAct(); unsubStep(); unsubStyles(); coal.flush();
                timers.splice(0).forEach(function (id) { root.clearTimeout(id); });
                if (raf && root.cancelAnimationFrame) root.cancelAnimationFrame(raf);
                box.remove();
            }
        };
    }

    return { setUserStyles: setUserStyles, STRUM: STRUM, LAYOUT: LAYOUT, DEFAULTS: DEFAULTS, SEGMENTS: SEGMENTS, SWITCHES: SWITCHES, SF_GROUPS: SF_GROUPS,
        segmentOf: segmentOf, touchChoice: touchChoice, knobText: knobText, strumGapMs: strumGapMs, sfKnobText: sfKnobText, presetLabel: presetLabel, modelChips: modelChips,
        SHAPE: SHAPE, CHUCK_KINDS: CHUCK_KINDS, chuckKindOf: chuckKindOf, RHYTHM: RHYTHM, PACES: PACES, FINE: FINE, styleIdOf: styleIdOf, styleValue: styleValue, handOf: handOf, paceOf: paceOf,
        shapeOf: shapeOf, rhythmSpreadMs: rhythmSpreadMs, glyphOf: glyphOf, shapeText: shapeText, strumOrder: strumOrder, fretPos: fretPos, fingerPos: fingerPos, Fingers: Fingers, fold: fold, vibHz: vibHz, ringTau: ringTau,
        vibAmp: vibAmp, strumDelays: strumDelays, mountConsole: mountConsole };
});
