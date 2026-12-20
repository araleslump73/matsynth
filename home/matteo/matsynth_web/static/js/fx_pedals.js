/* MatSynth - fx_pedals.js
 * Tabella dei tipi di effetto di matfx per la pagina: colore, icona, nome, manopole (con la stessa formula in unita'
 * vere del DSP in home/matteo/mateq/*.h) e le visualizzazioni dei pedali da chitarra (gate, compressore, drive, cassa, chorus,
 * phaser, flanger, tremolo, delay, wah) come stringhe SVG. Modulo puro: nessun DOM, nessuna rete; lo usano fx_card.js (la scheda),
 * live.js (le pastiglie) e routing_map.js (la patchbay). Provato in tests/js/fx_pedals.test.js.
 *
 * Le manopole viaggiano da 0 a 100 (sul server 0..1); `fmt(v)` mostra il valore vero. Le scelte (tipo di drive, modello
 * di cassa, voci, stadi, ping-pong) sono bottoni `choice`: [[valore 0..100, chiave del testo], ...]. Le animazioni sono
 * solo CSS (transform/opacity, durata dalla velocita' vera dell'LFO): niente lavoro per fotogramma in JavaScript.
 */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.fxPedals = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var isNode = typeof module === 'object' && module.exports;
    var PC = isNode ? require('./peq_curve.js') : root.MatSynth.peqCurve;

    var COLORS = { eq: '#ffb347', rev: '#b794ff', comp: '#7fd6e8', drive: '#ff7a45', cab: '#d4a76a', chorus: '#4aa3ff',
        phaser: '#e56bff', trem: '#9be36b', delay: '#46e0a8', amp: '#ff5a36', peq: '#5ad2c8',
        gate: '#8f9bff', flanger: '#ffd24a', wah: '#ff4d6d' };
    var ICONS = { eq: 'fa-sliders-h', rev: 'fa-water', comp: 'fa-compress-alt', drive: 'fa-bolt', cab: 'fa-volume-up',
        chorus: 'fa-wave-square', phaser: 'fa-wind', trem: 'fa-heartbeat', delay: 'fa-hourglass-half', amp: 'fa-fire', peq: 'fa-sliders-h',
        gate: 'fa-door-open', flanger: 'fa-fighter-jet', wah: 'fa-shoe-prints' };
    var NAMES = { comp: 'fxp.name_comp', drive: 'fxp.name_drive', cab: 'fxp.name_cab',
        chorus: 'fxp.name_chorus', phaser: 'fxp.name_phaser', trem: 'fxp.name_trem', delay: 'fxp.name_delay', amp: 'fxp.name_amp', peq: 'fxp.name_peq',
        gate: 'fxp.name_gate', flanger: 'fxp.name_flanger', wah: 'fxp.name_wah' };
    var HELP = { comp: 'fxp.aiuto_comp', drive: 'fxp.aiuto_drive', cab: 'fxp.aiuto_cab', chorus: 'fxp.aiuto_chorus', phaser: 'fxp.aiuto_phaser',
        trem: 'fxp.aiuto_trem', delay: 'fxp.aiuto_delay', amp: 'fxp.aiuto_amp', eq: 'fxp.aiuto_peq', peq: 'fxp.aiuto_peq',
        gate: 'fxp.aiuto_gate', flanger: 'fxp.aiuto_flanger', wah: 'fxp.aiuto_wah' };
    // Ordine in cui si offrono (griglia "aggiungi" del mixer): lungo la catena tipica di una chitarra; eq e' il multibanda (peq.h, scheda sua; peq e' un sinonimo storico che non si offre piu').
    var ORDER = ['eq', 'rev', 'gate', 'comp', 'drive', 'cab', 'chorus', 'phaser', 'flanger', 'trem', 'delay', 'wah', 'amp'];
    var SEND = { rev: true, chorus: true, delay: true };            // tipi che possono stare in send (come fx_types.py)
    var PEDALS = ['gate', 'comp', 'drive', 'cab', 'chorus', 'phaser', 'flanger', 'trem', 'delay', 'wah', 'amp'];      // peq come eq: scheda sua, non un pedale

    function pow(a, b) { return Math.pow(a, b); }
    function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : v; }
    function n1(v) { return Math.round(v * 10) / 10; }
    function r2(v) { return Math.round(v * 100) / 100; }
    function sgn(v) { return (v > 0.05 ? '+' : '') + n1(v); }

    function fmtPct(v) { return Math.round(v) + '%'; }
    function fmtHz(hz) { return hz >= 1000 ? n1(hz / 1000) + ' kHz' : (hz < 10 ? r2(hz) : Math.round(hz)) + ' Hz'; }
    function fmtMs(ms) { return ms >= 1000 ? r2(ms / 1000) + ' s' : ms < 10 ? n1(ms) + ' ms' : Math.round(ms) + ' ms'; }

    // Le stesse formule di comp.h, drive.h, cab.h, chorus.h, phaser.h, trem.h, delay.h (v = 0..100 -> unita' vera).
    var DRIVE_HP = [400, 720, 120, 160, 60];                       // Hz per modello (OD, TS, dist, metal, fuzz), come drive.h
    var F = {
        compThresh: function (v) { return -50 + 50 * v / 100; },
        compRatio: function (v) { var x = v / 100; return 1 + 19 * x * x; },
        compAttack: function (v) { return 1 * pow(80, v / 100); },                          // ms
        compRelease: function (v) { return 30 * pow(800 / 30, v / 100); },                  // ms
        compMakeup: function (v) { return 24 * v / 100; },
        driveTone: function (v) { return 1200 * pow(8000 / 1200, v / 100); },
        driveBass: function (v, t) { return DRIVE_HP[t] * pow(2.8, 2 * (v / 100 - 0.5)); },     // Hz: passa-alto prima del clip
        driveMid: function (v) { return (v - 50) * 0.16; },                                  // dB, campana a 800 Hz
        ampEq: function (v) { return (v - 50) * 0.24; },                                     // dB: bass/mid/treble
        ampPres: function (v) { return (v - 50) * 0.16; },                                   // dB
        cabShelf: function (v) { return (v - 50) * 0.12; },                                 // dB
        chorusRate: function (v) { return 0.1 * pow(50, v / 100); },
        chorusDepth: function (v) { return 3.5 * v / 100; },                                // ms
        phaserRate: function (v) { return 0.05 * pow(100, v / 100); },
        phaserFb: function (v) { return 85 * v / 100; },
        tremRate: function (v) { return 0.5 * pow(24, v / 100); },
        delayTime: function (v) { var x = v / 100; return 20 + 1480 * x * x; },             // ms
        delayFb: function (v) { return 92 * v / 100; },
        delayTone: function (v) { return 1500 * pow(8, v / 100); },
        gateThresh: function (v) { return -80 + 60 * v / 100; },                            // dBFS
        gateAttack: function (v) { return 0.1 * pow(200, v / 100); },                       // ms (0,1..20)
        gateHold: function (v) { return 300 * v / 100; },                                   // ms
        gateRelease: function (v) { return 5 * pow(160, v / 100); },                        // ms (5..800)
        gateRange: function (v) { return 80 * v / 100; },                                   // dB di attenuazione a gate chiuso
        flangerRate: function (v) { return 0.05 * pow(100, v / 100); },                     // Hz (0,05..5)
        flangerFb: function (v) { return 90 * (v / 100 - 0.5) * 2; },                       // % (-90..+90)
        flangerManual: function (v) { return 0.3 * pow(5 / 0.3, v / 100); },                // ms (0,3..5)
        wahMode: function (v) { return v < 25 ? 0 : v < 75 ? 1 : 2; },                      // 0 pedale, 1 LFO, 2 inviluppo (il piu' vicino)
        wahFreq: function (v, mode) {                                                       // Hz: pedale / velocita' LFO / base inviluppo
            return mode === 0 ? 350 * pow(2200 / 350, v / 100) : mode === 1 ? 0.2 * pow(30, v / 100) : 200 * pow(6, v / 100);
        },
        wahQ: function (v) { return pow(10, v / 100); }
    };
    // Tempi del delay agganciato al tempo (stesse formule di fx_types.py: sync_ms/sync_time), quarti per ogni valore.
    var SYNC_BEATS = { '1/4': 1, '1/8.': 0.75, '1/8': 0.5, '1/8t': 1 / 3, '1/16': 0.25 };
    function syncMs(sync, bpm) {
        if (!SYNC_BEATS.hasOwnProperty(sync) || !(bpm > 0) || !isFinite(bpm)) return null;
        return clamp(60000 / bpm * SYNC_BEATS[sync], 20, 1500);
    }
    function syncTime(sync, bpm) { var ms = syncMs(sync, bpm); return ms === null ? null : Math.sqrt((ms - 20) / 1480); }

    function ampDb(v) { return sgn(F.ampEq(v)) + ' dB'; }
    function knob(key, label, color, fmt) { return { key: key, label: label, color: color, fmt: fmt }; }
    function choice(key, label, options) { return { key: key, label: label, choice: options }; }

    var PARAMS = {
        gate: [knob('thresh', 'fxp.gate_thresh', '#8f9bff', function (v) { return Math.round(F.gateThresh(v)) + ' dB'; }),
            knob('attack', 'fxp.gate_attack', '#ffb347', function (v) { return fmtMs(F.gateAttack(v)); }),
            knob('hold', 'fxp.gate_hold', '#b794ff', function (v) { return fmtMs(F.gateHold(v)); }),
            knob('release', 'fxp.gate_release', '#4cd99a', function (v) { return fmtMs(F.gateRelease(v)); }),
            knob('range', 'fxp.gate_range', '#ff6b9d', function (v) { return v < 1 ? '0 dB' : '-' + Math.round(F.gateRange(v)) + ' dB'; })],
        flanger: [knob('rate', 'fxp.flanger_rate', '#ffd24a', function (v) { return fmtHz(F.flangerRate(v)); }),
            knob('depth', 'fxp.flanger_depth', '#b794ff', fmtPct),
            knob('feedback', 'fxp.flanger_feedback', '#ff6b9d', function (v) { var f = F.flangerFb(v); return (f > 0.5 ? '+' : '') + Math.round(f) + '%'; }),
            knob('manual', 'fxp.flanger_manual', '#4aa3ff', function (v) { return fmtMs(F.flangerManual(v)); }),
            knob('mix', 'fxp.flanger_mix', '#4cd99a', fmtPct)],
        wah: [choice('mode', 'fxp.wah_mode', [[0, 'fxp.wah_m0'], [50, 'fxp.wah_m1'], [100, 'fxp.wah_m2']]),
            knob('freq', 'fxp.wah_freq', '#ff4d6d', null),                    // fmt sotto: dipende dal modo (la scheda lo rilegge dall'istanza)
            knob('q', 'fxp.wah_q', '#b794ff', function (v) { return String(n1(F.wahQ(v))); }),
            knob('sens', 'fxp.wah_sens', '#ffb347', fmtPct),
            knob('mix', 'fxp.wah_mix', '#4cd99a', fmtPct)],
        comp: [knob('thresh', 'fxp.comp_thresh', '#7fd6e8', function (v) { return Math.round(F.compThresh(v)) + ' dB'; }),
            knob('ratio', 'fxp.comp_ratio', '#b794ff', function (v) { var r = F.compRatio(v); return (r < 10 ? n1(r) : Math.round(r)) + ':1'; }),
            knob('attack', 'fxp.comp_attack', '#ffb347', function (v) { return fmtMs(F.compAttack(v)); }),
            knob('release', 'fxp.comp_release', '#4cd99a', function (v) { return fmtMs(F.compRelease(v)); }),
            knob('makeup', 'fxp.comp_makeup', '#ff6b9d', function (v) { return '+' + Math.round(F.compMakeup(v)) + ' dB'; }),
            knob('blend', 'fxp.comp_blend', '#ffd24a', fmtPct)],                                 // parallelo: 100% = tutto compresso
        drive: [choice('type', 'fxp.drive_type', [[0, 'fxp.drive_t0', 'fxp.drive_s0'], [25, 'fxp.drive_t3', 'fxp.drive_s3'], [50, 'fxp.drive_t1', 'fxp.drive_s1'], [75, 'fxp.drive_t4', 'fxp.drive_s4'], [100, 'fxp.drive_t2', 'fxp.drive_s2']]),
            knob('gain', 'fxp.drive_gain', '#ff7a45', fmtPct),
            knob('tone', 'fxp.drive_tone', '#ffd24a', function (v) { return fmtHz(F.driveTone(v)); }),
            knob('level', 'fxp.drive_level', '#4cd99a', fmtPct),
            knob('bass', 'fxp.drive_bass', '#b794ff', null),                  // fmt sotto: dipende dal modello scelto
            knob('mid', 'fxp.drive_mid', '#6fb6ff', function (v) { return sgn(F.driveMid(v)) + ' dB'; })],
        cab: [choice('model', 'fxp.cab_model', [[0, 'fxp.cab_m0'], [33.3, 'fxp.cab_m1'], [66.7, 'fxp.cab_m2'], [100, 'fxp.cab_m3']]),
            knob('low', 'fxp.cab_low', '#d4a76a', function (v) { return sgn(F.cabShelf(v)) + ' dB'; }),
            knob('presence', 'fxp.cab_presence', '#ffd24a', function (v) { return sgn(F.cabShelf(v)) + ' dB'; }),
            knob('mix', 'fxp.cab_mix', '#6fb6ff', fmtPct)],
        chorus: [choice('voices', 'fxp.chorus_voices', [[0, 'fxp.voci_1'], [100, 'fxp.voci_2']]),
            knob('rate', 'fxp.chorus_rate', '#4aa3ff', function (v) { return fmtHz(F.chorusRate(v)); }),
            knob('depth', 'fxp.chorus_depth', '#b794ff', function (v) { return '±' + n1(F.chorusDepth(v)) + ' ms'; }),
            knob('mix', 'fxp.chorus_mix', '#4cd99a', fmtPct)],
        phaser: [choice('stages', 'fxp.phaser_stages', [[0, 'fxp.stadi_4'], [100, 'fxp.stadi_6']]),
            knob('rate', 'fxp.phaser_rate', '#e56bff', function (v) { return fmtHz(F.phaserRate(v)); }),
            knob('depth', 'fxp.phaser_depth', '#ffb347', fmtPct),
            knob('feedback', 'fxp.phaser_feedback', '#ff6b9d', function (v) { return Math.round(F.phaserFb(v)) + '%'; }),
            knob('mix', 'fxp.phaser_mix', '#4cd99a', fmtPct)],
        trem: [knob('rate', 'fxp.trem_rate', '#9be36b', function (v) { return fmtHz(F.tremRate(v)); }),
            knob('depth', 'fxp.trem_depth', '#ffb347', fmtPct),
            knob('shape', 'fxp.trem_shape', '#b794ff', fmtPct),
            knob('stereo', 'fxp.trem_stereo', '#6fb6ff', fmtPct)],
        delay: [choice('pingpong', 'fxp.delay_pp', [[0, 'fxp.delay_pp0'], [100, 'fxp.delay_pp1']]),
            knob('time', 'fxp.delay_time', '#46e0a8', function (v) { return fmtMs(F.delayTime(v)); }),
            knob('feedback', 'fxp.delay_feedback', '#ff6b9d', function (v) { return Math.round(F.delayFb(v)) + '%'; }),
            knob('tone', 'fxp.delay_tone', '#ffb347', function (v) { return fmtHz(F.delayTone(v)); }),
            knob('mix', 'fxp.delay_mix', '#6fb6ff', fmtPct)],
        amp: [choice('voice', 'fxp.amp_voice', [[0, 'fxp.amp_v0'], [50, 'fxp.amp_v1'], [100, 'fxp.amp_v2']]),
            choice('cab', 'fxp.amp_cab', [[0, 'fxp.amp_c0', 'fxp.amp_cs0'], [25, 'fxp.amp_c1', 'fxp.amp_cs1'], [50, 'fxp.amp_c2', 'fxp.amp_cs2'], [75, 'fxp.amp_c3', 'fxp.amp_cs3'], [100, 'fxp.amp_c4', 'fxp.amp_cs4']]),
            knob('gain', 'fxp.amp_gain', '#ff5a36', fmtPct),
            knob('bass', 'fxp.amp_bass', '#d4a76a', ampDb),
            knob('mid', 'fxp.amp_mid', '#ffd24a', ampDb),
            knob('treble', 'fxp.amp_treble', '#6fb6ff', ampDb),
            knob('presence', 'fxp.amp_presence', '#b794ff', function (v) { return sgn(F.ampPres(v)) + ' dB'; }),
            knob('master', 'fxp.amp_master', '#4cd99a', fmtPct)]
    };
    // Il "Tight" del drive mostra la frequenza vera del passa-alto del modello scelto: qui quella dell'overdrive; la scheda
    // (fx_card.js) lo sostituisce con un formato che legge il modello dell'istanza (P.F.driveBass(v, modello)).
    PARAMS.drive[4].fmt = function (v) { return fmtHz(F.driveBass(v, 0)); };
    // Idem per la frequenza del wah: modo e unita' (Hz del pedale, velocita' dell'LFO, base dell'inviluppo) vengono dall'istanza.
    function wahFreqText(v, modeV) { var m = F.wahMode(modeV), f = F.wahFreq(v, m); return m === 1 ? (f < 1 ? r2(f) : n1(f)) + ' Hz' : fmtHz(f); }
    PARAMS.wah[1].fmt = function (v) { return wahFreqText(v, 100); };

    // Opzioni dell'istanza (non manopole: non vanno a matfx). Il delay si aggancia al tempo: `sync` e' un campo dell'istanza.
    // Valori: chiave `sync` di fx_types.SYNCS; [valore, testo lungo, testo breve].
    var INST_OPTS = {
        delay: [{ key: 'sync', label: 'fxp.delay_sync', def: 'free', choice: [['free', 'fxp.sync_free_l', 'fxp.sync_free'], ['1/4', 'fxp.sync_q_l', 'fxp.sync_q'],
            ['1/8.', 'fxp.sync_ed_l', 'fxp.sync_ed'], ['1/8', 'fxp.sync_e_l', 'fxp.sync_e'], ['1/8t', 'fxp.sync_et_l', 'fxp.sync_et'], ['1/16', 'fxp.sync_s_l', 'fxp.sync_s']] }]
    };

    // Nomi dei preset di fabbrica dei pedali (stessi id di fx_presets.FACTORY): "tipo:id" -> chiave del testo.
    var PRESET_KEYS = {
        'comp:parallel': 'fxp.p_comp_parallel',
        'gate:light': 'fxp.p_gate_light', 'gate:hi_gain': 'fxp.p_gate_hi_gain', 'gate:tight': 'fxp.p_gate_tight',
        'flanger:jet': 'fxp.p_flanger_jet', 'flanger:soft': 'fxp.p_flanger_soft', 'flanger:metal': 'fxp.p_flanger_metal',
        'wah:auto': 'fxp.p_wah_auto', 'wah:lfo': 'fxp.p_wah_lfo', 'wah:pedal': 'fxp.p_wah_pedal',
        'comp:strum': 'fxp.p_comp_strum', 'comp:sustain': 'fxp.p_comp_sustain', 'comp:gentle': 'fxp.p_comp_gentle', 'comp:limit': 'fxp.p_comp_limit',
        'drive:blues': 'fxp.p_drive_blues', 'drive:crunch': 'fxp.p_drive_crunch', 'drive:lead': 'fxp.p_drive_lead', 'drive:fuzz': 'fxp.p_drive_fuzz', 'drive:ts': 'fxp.p_drive_ts', 'drive:metal': 'fxp.p_drive_metal',
        'amp:clean_us': 'fxp.p_amp_clean_us', 'amp:crunch_uk': 'fxp.p_amp_crunch_uk', 'amp:lead': 'fxp.p_amp_lead', 'amp:blues': 'fxp.p_amp_blues', 'peq:flat': 'fxp.p_peq_flat',
        'cab:open12': 'fxp.p_cab_open12', 'cab:cab212': 'fxp.p_cab_cab212', 'cab:cab412': 'fxp.p_cab_cab412', 'cab:bright': 'fxp.p_cab_bright',
        'chorus:light': 'fxp.p_chorus_light', 'chorus:classic': 'fxp.p_chorus_classic', 'chorus:lush': 'fxp.p_chorus_lush', 'chorus:eighties': 'fxp.p_chorus_eighties',
        'phaser:soft': 'fxp.p_phaser_soft', 'phaser:classic': 'fxp.p_phaser_classic', 'phaser:deep': 'fxp.p_phaser_deep',
        'trem:gentle': 'fxp.p_trem_gentle', 'trem:classic': 'fxp.p_trem_classic', 'trem:pan': 'fxp.p_trem_pan', 'trem:choppy': 'fxp.p_trem_choppy',
        'delay:slap': 'fxp.p_delay_slap', 'delay:echo': 'fxp.p_delay_echo', 'delay:tape': 'fxp.p_delay_tape', 'delay:ambient': 'fxp.p_delay_ambient'
    };

    function isPedal(type) { return PARAMS.hasOwnProperty(type); }
    function sendOk(type) { return SEND[type] === true; }
    function color(type) { return COLORS[type] || '#8892a6'; }
    function icon(type) { return ICONS[type] || 'fa-magic'; }
    // Nome di base dei pedali ("Drive", "Compressore"); eq e rev hanno i loro testi storici nei chiamanti. `t` = funzione dei testi.
    function baseName(type, t) { return NAMES[type] ? t(NAMES[type]) : String(type); }
    function helpKey(type) { return HELP[type] || 'fxp.aiuto_comp'; }
    function presetKey(type, id) { return PRESET_KEYS[type + ':' + id] || null; }
    function u(v, d) { v = Number(v); return isFinite(v) ? clamp(v, 0, 1) * 100 : d; }

    /* ═══════════ Visualizzazioni (SVG 200 x 56) ═══════════ */
    var W = 200, H = 56;

    function path(pts) { return 'M' + pts.map(function (p) { return r2(p[0]) + ' ' + r2(p[1]); }).join(' L'); }

    function tanh(x) { var a = Math.exp(x), b = Math.exp(-x); return (a - b) / (a + b); }

    // Forma della saturazione del drive (drive.h) per l'ingresso x gia' moltiplicato: stesse tre curve, scala -1..1.
    function driveShape(type, v) {
        if (type === 0) return v >= 0 ? tanh(v) : 0.8 * tanh(1.25 * v);
        if (type === 1) { var a = clamp(v, -1, 1); return 1.35 * (a - a * a * a / 3); }
        return tanh(3 * v + 0.6) - 0.537;
    }
    // Modello del drive (0 OD, 1 TS, 2 distorsione, 3 metal, 4 fuzz): il piu' vicino fra 0/25/50/75/100, come drive.h.
    function driveType(t) { return clamp(Math.round(t / 25), 0, 4); }
    var DRIVE_CURVE = [0, 0, 1, 1, 2];                          // curva di driveShape usata dal modello (TS simmetrico: la prima)

    function vizDrive(p) {
        var model = driveType(u(p.type, 0)), type = DRIVE_CURVE[model], g = u(p.gain, 40) / 100;
        var pre = type === 0 ? 1 + 24 * g * g : type === 1 ? 3 + 60 * g * g : 4 + 80 * g * g;
        if (model === 3) pre *= 1.6;                              // metal: due stadi, piu' gain
        var pts = [], n = 56, x;
        for (var i = 0; i <= n; i++) {
            x = -0.5 + i / n;                                       // ingresso da -0,5 a 0,5
            pts.push([28 + (x + 0.5) * (W - 56), H / 2 - clamp(driveShape(type, x * pre), -1.1, 1.1) * (H / 2 - 5)]);
        }
        var d = path(pts);
        return '<line class="fxv-axis" x1="28" y1="' + H / 2 + '" x2="' + (W - 28) + '" y2="' + H / 2 + '"/>' +
            '<line class="fxv-axis" x1="' + W / 2 + '" y1="4" x2="' + W / 2 + '" y2="' + (H - 4) + '"/>' +
            '<path class="fxv-glow" d="' + d + '"/><path class="fxv-line" d="' + d + '"/>';
    }

    function vizComp(p) {
        var thr = -50 + 50 * u(p.thresh, 50) / 100, ratio = F.compRatio(u(p.ratio, 45)), mk = F.compMakeup(u(p.makeup, 15)), bl = u(p.blend, 100) / 100;
        var pts = [], ref = [], n = 40, x0 = 30, x1 = W - 30, y0 = H - 6, y1 = 6;
        function py(db) { return y0 - clamp((db + 60) / 60, 0, 1) * (y0 - y1); }
        for (var i = 0; i <= n; i++) {
            var inDb = -60 + 60 * i / n, over = inDb - thr, red;
            red = over < -3 ? 0 : over > 3 ? over * (1 - 1 / ratio) : (1 - 1 / ratio) * (over + 3) * (over + 3) / 12;
            var px = x0 + (x1 - x0) * i / n;
            var outDb = inDb - red + mk;
            if (bl < 1) outDb = inDb + 20 * Math.log((1 - bl) + bl * pow(10, (outDb - inDb) / 20)) / Math.LN10;     // parallelo: secco + compresso
            pts.push([px, py(outDb)]);
            ref.push([px, py(inDb)]);
        }
        var tx = x0 + (x1 - x0) * (thr + 60) / 60;
        return '<path class="fxv-axis" d="' + path(ref) + '"/><line class="fxv-thr" x1="' + r2(tx) + '" y1="4" x2="' + r2(tx) + '" y2="' + (H - 4) + '"/>' +
            '<path class="fxv-glow" d="' + path(pts) + '"/><path class="fxv-line" d="' + path(pts) + '"/>' +
            '<rect class="fxv-grbar" x="' + (W - 22) + '" y="6" width="8" height="' + (H - 12) + '" rx="3"/><rect class="fxv-gr" x="' + (W - 22) + '" y="6" width="8" height="0" rx="3"/>';
    }

    // Risposta in frequenza della cassa (stessa tabella di cab.h e stesse formule RBJ).
    var CAB_MODEL = [
        [[1, 85, 0.75, 0], [2, 180, 0.9, 2.5], [2, 2400, 1.1, 4.5], [0, 5200, 0.6, 0], [0, 5800, 0.9, 0]],
        [[1, 85, 0.85, 0], [2, 150, 0.9, 3], [2, 700, 1.0, -2.5], [2, 2800, 1.2, 5], [0, 4800, 0.6, 0], [0, 5400, 1.0, 0]],
        [[1, 90, 0.9, 0], [2, 110, 0.9, 3.5], [2, 600, 1.0, -3.5], [2, 3000, 1.3, 4.5], [0, 4300, 0.6, 0], [0, 4900, 0.9, 0]],
        [[1, 100, 0.75, 0], [2, 1200, 1.0, -1.5], [2, 3500, 1.4, 6], [0, 6500, 0.6, 0], [0, 7500, 0.9, 0]]
    ];
    function bqCoef(kind, fs, f, Q, db) {
        var w = 2 * Math.PI * f / fs, cw = Math.cos(w), sw = Math.sin(w), A = pow(10, db / 40), al = sw / (2 * Q), b0, b1, b2, a0, a1, a2, s;
        if (kind === 0) { b0 = (1 - cw) / 2; b1 = 1 - cw; b2 = b0; a0 = 1 + al; a1 = -2 * cw; a2 = 1 - al; }
        else if (kind === 1) { b0 = (1 + cw) / 2; b1 = -(1 + cw); b2 = b0; a0 = 1 + al; a1 = -2 * cw; a2 = 1 - al; }
        else if (kind === 2) { b0 = 1 + al * A; b1 = -2 * cw; b2 = 1 - al * A; a0 = 1 + al / A; a1 = -2 * cw; a2 = 1 - al / A; }
        else if (kind === 3) {
            s = 2 * Math.sqrt(A) * al;
            b0 = A * ((A + 1) - (A - 1) * cw + s); b1 = 2 * A * ((A - 1) - (A + 1) * cw); b2 = A * ((A + 1) - (A - 1) * cw - s);
            a0 = (A + 1) + (A - 1) * cw + s; a1 = -2 * ((A - 1) + (A + 1) * cw); a2 = (A + 1) + (A - 1) * cw - s;
        } else {
            s = 2 * Math.sqrt(A) * al;
            b0 = A * ((A + 1) + (A - 1) * cw + s); b1 = -2 * A * ((A - 1) + (A + 1) * cw); b2 = A * ((A + 1) + (A - 1) * cw - s);
            a0 = (A + 1) - (A - 1) * cw + s; a1 = 2 * ((A - 1) - (A + 1) * cw); a2 = (A + 1) - (A - 1) * cw - s;
        }
        return [b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0];
    }
    function bqMag(c, w) {                                           // |H| a pulsazione w
        var cw = Math.cos(w), sw = Math.sin(w), c2 = Math.cos(2 * w), s2 = Math.sin(2 * w);
        var nr = c[0] + c[1] * cw + c[2] * c2, ni = -(c[1] * sw + c[2] * s2);
        var dr = 1 + c[3] * cw + c[4] * c2, di = -(c[3] * sw + c[4] * s2);
        return Math.sqrt((nr * nr + ni * ni) / (dr * dr + di * di));
    }
    // Risposta della cassa in dB a `freqs` (Hz), a 48 kHz. `p` = parametri 0..1.
    function cabResponse(p, freqs) {
        var m = Math.round(clamp(Number(p.model) || 0, 0, 1) * 3), low = Number(p.low), pres = Number(p.presence), fs = 48000;
        low = isFinite(low) ? low : 0.5; pres = isFinite(pres) ? pres : 0.5;
        var st = CAB_MODEL[m].map(function (s) { return bqCoef(s[0], fs, s[1], s[2], s[3]); });
        if (Math.abs(low - 0.5) > 0.01) st.push(bqCoef(3, fs, 150, 0.7, (low - 0.5) * 12));
        if (Math.abs(pres - 0.5) > 0.01) st.push(bqCoef(4, fs, 3500, 0.7, (pres - 0.5) * 12));
        return freqs.map(function (f) {
            var w = 2 * Math.PI * f / fs, mag = 1;
            st.forEach(function (c) { mag *= bqMag(c, w); });
            return 20 * Math.log(mag + 1e-9) / Math.LN10;
        });
    }
    function vizCab(p) {
        var n = 56, fr = [], i;
        for (i = 0; i <= n; i++) fr.push(40 * pow(16000 / 40, i / n));
        var db = cabResponse(p, fr), pts = db.map(function (d, k) { return [10 + (W - 20) * k / n, 8 + (H - 16) * (1 - clamp((d + 30) / 42, 0, 1))]; });
        var line = path(pts), mix = u(p.mix, 100) / 100;
        return '<line class="fxv-axis" x1="10" y1="' + r2(8 + (H - 16) * (1 - 30 / 42)) + '" x2="' + (W - 10) + '" y2="' + r2(8 + (H - 16) * (1 - 30 / 42)) + '"/>' +
            '<path class="fxv-fill" d="' + line + ' L' + (W - 10) + ' ' + (H - 8) + ' L10 ' + (H - 8) + ' Z" style="opacity:' + r2(0.25 + 0.55 * mix) + '"/>' +
            '<path class="fxv-glow" d="' + line + '"/><path class="fxv-line" d="' + line + '"/>';
    }

    function wavePath(period, amp, phase, x0, x1) {
        var pts = [], steps = 10;
        for (var x = x0; x <= x1 + 0.01; x += period / steps) pts.push([x, H / 2 - amp * Math.sin(2 * Math.PI * (x / period + phase))]);
        return path(pts);
    }
    function lfoSecs(hz) { return r2(clamp(1 / Math.max(hz, 0.05), 0.5, 8)); }

    function vizChorus(p) {
        var hz = F.chorusRate(u(p.rate, 25)), depth = u(p.depth, 50) / 100, two = u(p.voices, 0) >= 50;
        var amp = 6 + 14 * depth, period = 50, dur = lfoSecs(hz);
        var a = wavePath(period, amp, 0, -period, W + period), b = wavePath(period, amp, 0.25, -period, W + period);
        return '<g class="fxv-slide" style="--dur:' + dur + 's;--dx:-' + period + 'px"><path class="fxv-glow" d="' + a + '"/><path class="fxv-line" d="' + a + '"/></g>' +
            '<g class="fxv-slide fxv-b" style="--dur:' + dur + 's;--dx:-' + period + 'px;opacity:' + (two ? 0.85 : 0.35) + '"><path class="fxv-line fxv-line2" d="' + b + '"/></g>';
    }

    function vizPhaser(p) {
        var hz = F.phaserRate(u(p.rate, 30)), depth = u(p.depth, 70) / 100, notches = u(p.stages, 0) >= 50 ? 3 : 2, fb = F.phaserFb(u(p.feedback, 40)) / 85;
        var pts = [], n = 80, i, k;
        for (i = 0; i <= n; i++) {
            var x = 10 + (W - 20) * i / n, v = 0.78 - 0.12 * (i / n);
            for (k = 0; k < notches; k++) {
                var c = (0.2 + 0.2 * k) * (W - 20) + 10 + k * 10, w = 7 + 8 * (1 - fb);
                v -= (0.35 + 0.4 * fb) * Math.exp(-((x - c) * (x - c)) / (2 * w * w));
            }
            pts.push([x, 6 + (H - 12) * (1 - clamp(v, 0.05, 0.95))]);
        }
        var d = path(pts), dur = r2(clamp(1 / (2 * Math.max(hz, 0.05)), 0.4, 6));
        return '<g class="fxv-sweep" style="--dur:' + dur + 's;--dx:' + Math.round(10 + 62 * depth) + 'px"><path class="fxv-glow" d="' + d + '"/><path class="fxv-line" d="' + d + '"/></g>';
    }

    function vizTrem(p) {
        var hz = F.tremRate(u(p.rate, 40)), depth = u(p.depth, 60) / 100, shape = u(p.shape, 0) / 100, period = 9, amp = 20;
        var carrier = wavePath(period, amp, 0, 0, W);
        var dur = r2(clamp(1 / (2 * Math.max(hz, 0.05)), 0.12, 4));
        return '<g class="fxv-trem' + (shape > 0.6 ? ' is-hard' : '') + '" style="--dur:' + dur + 's;--lo:' + r2(1 - depth) + '"><path class="fxv-glow" d="' + carrier + '"/><path class="fxv-line fxv-dense" d="' + carrier + '"/></g>' +
            '<path class="fxv-env" d="M0 ' + H / 2 + ' L' + W + ' ' + H / 2 + '"/>';
    }

    function vizDelay(p) {
        var ms = F.delayTime(u(p.time, 30)), fb = F.delayFb(u(p.feedback, 35)) / 100, mix = u(p.mix, 30) / 100, pp = u(p.pingpong, 0) >= 50;
        var bars = '<line class="fxv-axis" x1="8" y1="' + H / 2 + '" x2="' + (W - 8) + '" y2="' + H / 2 + '"/>', amp = 1, span = 1500, cycle = 2.4;
        for (var t = 0; t < 9; t++) {
            var x = 14 + (W - 28) * Math.min(1, t * ms / span), h = (t === 0 ? 1 : mix * 1.6 * amp) * (H / 2 - 6), up = !pp || t % 2 === 0;
            if (t * ms > span || (t > 0 && h < 2)) break;
            h = clamp(h, 2, H / 2 - 6);
            bars += '<rect class="fxv-echo' + (t === 0 ? ' is-dry' : '') + '" x="' + r2(x - 2) + '" y="' + r2(up ? H / 2 - h : H / 2) + '" width="4" height="' + r2(h) +
                '" rx="2" style="animation-delay:' + r2(t * ms / span * cycle * 0.8) + 's;--cyc:' + cycle + 's"/>';
            if (t > 0) amp *= fb;
        }
        return bars;
    }


    /* ═══════════ Noise gate, flanger, wah ═══════════ */
    // Gate: a sinistra il segnale in ingresso (rumore + note che svaniscono), al centro la porta (due ante che si aprono sulle
    // note), a destra l'uscita calcolata con soglia, hold, rilascio e range veri. Il segnale scorre da sinistra a destra (CSS).
    var GATE_P = 70;                                                   // periodo del disegno in px: una nota ogni periodo
    function gateEnv(x) {                                              // inviluppo 0..1 di una nota a x=10 (mod periodo) che svanisce
        var d = ((x % GATE_P) + GATE_P) % GATE_P - 10;
        return d < 0 ? 0 : (d < 3 ? d / 3 : 1) * Math.exp(-d / 16) * 0.95;
    }
    function gateNoise(x) { return 0.55 * Math.sin(x * 2.9) + 0.45 * Math.sin(x * 5.3 + 1.7); }
    function vizGate(p) {
        var thr = u(p.thresh, 50) / 100, hold = u(p.hold, 30) / 100 * 22, rel = 3 + u(p.release, 40) / 100 * 34, rng = u(p.range, 80) / 100;
        var n = 2 * GATE_P, mid = H / 2, amp = H / 2 - 5, inP = [], outP = [], g = 1, holdLeft = 0, x, env, open, sig, noise, prevEnv = 0;
        for (var i = 0; i <= n; i++) {
            x = i;
            env = gateEnv(x);
            noise = 0.1 * gateNoise(x);
            sig = env * Math.sin(x * 1.25) + noise;
            open = env + 0.1 > thr;                                    // il rumore pesa 0,1: con soglia bassa il gate resta aperto
            if (open) { g = 1; holdLeft = hold; }
            else if (holdLeft > 0) holdLeft--;
            else g = Math.max(0, g - 1 / rel);
            inP.push([x, mid - sig * amp]);
            outP.push([x, mid - sig * (1 - (1 - g) * rng) * amp]);
            prevEnv = env;
        }
        var ty = amp * thr, dIn = path(inP), dOut = path(outP), L = 8, R = 192, M = W / 2;
        return '<defs><clipPath id="fxv-gate-in"><rect x="' + L + '" y="0" width="' + (M - 5 - L) + '" height="' + H + '"/></clipPath>' +
            '<clipPath id="fxv-gate-out"><rect x="' + (M + 5) + '" y="0" width="' + (R - M - 5) + '" height="' + H + '"/></clipPath></defs>' +
            '<line class="fxv-axis" x1="' + L + '" y1="' + mid + '" x2="' + R + '" y2="' + mid + '"/>' +
            '<line class="fxv-thr" x1="' + L + '" y1="' + r2(mid - ty) + '" x2="' + (M - 5) + '" y2="' + r2(mid - ty) + '"/>' +
            '<line class="fxv-thr" x1="' + L + '" y1="' + r2(mid + ty) + '" x2="' + (M - 5) + '" y2="' + r2(mid + ty) + '"/>' +
            '<g clip-path="url(#fxv-gate-in)"><g class="fxv-slide fxv-b fxv-gsig" style="--dur:2.8s;--dx:-' + GATE_P + 'px"><path class="fxv-line fxv-line2" d="' + dIn + '"/></g></g>' +
            '<g clip-path="url(#fxv-gate-out)"><g class="fxv-slide fxv-b fxv-gsig" style="--dur:2.8s;--dx:-' + GATE_P + 'px;transform:translateX(-' + GATE_P + 'px)">' +
            '<path class="fxv-glow" d="' + dOut + '"/><path class="fxv-line" d="' + dOut + '"/></g></g>' +
            '<rect class="fxv-door fxv-door-t" x="' + (M - 4) + '" y="3" width="8" height="' + (mid - 3) + '" rx="3"/>' +
            '<rect class="fxv-door fxv-door-b" x="' + (M - 4) + '" y="' + mid + '" width="8" height="' + (mid - 3) + '" rx="3"/>' +
            '<rect class="fxv-grbar" x="' + (W - 12) + '" y="6" width="6" height="' + (H - 12) + '" rx="3"/><rect class="fxv-gr" x="' + (W - 12) + '" y="6" width="6" height="0" rx="3"/>';
    }

    // Flanger: la risposta a pettine (tacche che si muovono) di secco + linea di ritardo con retroazione, vera per feedback e
    // mix; la distanza delle tacche segue "manual" e l'LFO la allarga e la stringe (scaleX, CSS) alla velocita' vera.
    function flangerCurve(spacing, fb, mix, x0, x1) {
        var pts = [], g = fb, step = 2, x, ph, c, s, dr, di, den, hr, hi, mag, db;
        for (x = x0; x <= x1 + 0.01; x += step) {
            ph = 2 * Math.PI * x / spacing; c = Math.cos(ph); s = Math.sin(ph);
            dr = c - g; di = -s;                                        // e^{-j ph} / (1 - g e^{-j ph}) = e^{-j ph}(1 - g e^{j ph}) / |..|^2
            den = 1 - 2 * g * c + g * g;
            var nr = c * (1 - g * c) - s * g * s, ni = -s * (1 - g * c) + c * g * s;      // e^{-j ph} * (1 - g e^{+j ph}) parte reale e immaginaria
            hr = (1 - mix / 2) + (mix / 2) * nr / den; hi = (mix / 2) * ni / den;
            mag = Math.sqrt(hr * hr + hi * hi);
            db = 20 * Math.log(mag + 1e-4) / Math.LN10;
            pts.push([x, H - 7 - clamp((db + 24) / 34, 0, 1) * (H - 14)]);
        }
        return pts;
    }
    function vizFlanger(p) {
        var hz = F.flangerRate(u(p.rate, 30)), depth = u(p.depth, 60) / 100, fb = (u(p.feedback, 65) / 100 - 0.5) * 1.8, man = u(p.manual, 40) / 100, mix = u(p.mix, 50) / 100;
        var spacing = 90 * pow(12 / 90, man), k = 1 + 3 * depth, wide = Math.round(W * k);
        var pts = flangerCurve(spacing, fb, mix, -80, wide), d = path(pts), dur = r2(clamp(1 / (2 * Math.max(hz, 0.05)), 0.2, 10));
        var area = d + ' L' + wide + ' ' + (H - 4) + ' L-80 ' + (H - 4) + ' Z';
        return '<line class="fxv-axis" x1="0" y1="' + r2(H - 7 - (24 / 34) * (H - 14)) + '" x2="' + W + '" y2="' + r2(H - 7 - (24 / 34) * (H - 14)) + '"/>' +
            '<g class="fxv-comb" style="--dur:' + dur + 's;--lo:' + r2(1 / k) + '"><path class="fxv-fill" d="' + area + '" style="opacity:' + r2(0.35 + 0.4 * mix) + '"/>' +
            '<path class="fxv-glow fxv-ns" d="' + d + '"/><path class="fxv-line fxv-ns" d="' + d + '"/></g>';
    }

    // Wah: il picco di risonanza (passa-banda vero con Q) su un asse a frequenza logaritmica. Pedale: il picco sta fermo dove
    // dice la manopola e il pedale a destra dondola; LFO: il picco va e viene; inviluppo: scatta in su a ogni nota e ricade.
    function wahCurve(q, x0, x1, cx, ppo) {
        var pts = [], x, w, nr, ni, br, bi, lr, li, mag, db, den;
        for (x = x0; x <= x1 + 0.01; x += 2) {
            w = pow(2, (x - cx) / ppo);                                // f / fc
            nr = 1 - w * w; ni = w / q; den = nr * nr + ni * ni;
            br = (ni * ni) / den; bi = (ni * nr) / den;                // passa-banda (jw/Q) / (1 - w^2 + jw/Q)
            lr = nr / den * (0.4 / q); li = -ni / den * (0.4 / q);     // + 0,4/Q di passa-basso
            mag = Math.sqrt((br + lr) * (br + lr) + (bi + li) * (bi + li));
            db = 20 * Math.log(mag + 1e-4) / Math.LN10;
            pts.push([x, H - 6 - clamp((db + 36) / 42, 0, 1) * (H - 14)]);
        }
        return pts;
    }
    function vizWah(p) {
        var mode = F.wahMode(u(p.mode, 100)), fv = u(p.freq, 40), q = F.wahQ(u(p.q, 50)), sens = u(p.sens, 60) / 100, ppo = 22, cx, dx;
        if (mode === 0) cx = 40 + 80 * fv / 100;                        // posizione del pedale
        else if (mode === 1) cx = W / 2;
        else cx = 36 + 56 * fv / 100;
        dx = mode === 1 ? 20 + 50 * sens : 6 + 3 * ppo * sens;
        var d = path(wahCurve(q, -60, W + 60, cx, ppo)), s = '<line class="fxv-axis" x1="8" y1="' + (H - 6) + '" x2="' + (W - 8) + '" y2="' + (H - 6) + '"/>';
        var cls = mode === 0 ? 'fxv-wah-fix' : mode === 1 ? 'fxv-wah-lfo' : 'fxv-wah-env';
        var dur = mode === 1 ? r2(clamp(1 / (2 * Math.max(F.wahFreq(fv, 1), 0.05)), 0.25, 6)) : 1.8;
        s += '<g class="' + cls + '" style="--dur:' + dur + 's;--dx:' + r2(dx) + 'px"><path class="fxv-glow" d="' + d + '"/><path class="fxv-line" d="' + d + '"/></g>';
        if (mode === 0) {                                              // pedale a destra: la punta sale con la manopola, dondola a pedale acceso
            var tilt = r2(-10 + 20 * fv / 100);
            s += '<g transform="translate(176 20)"><g class="fxv-treadle" style="transform:rotate(' + tilt + 'deg)"><g class="fxv-rock">' +
                '<path class="fxv-shoe" d="M-17 4 L-17 -2 Q-6 -6 8 -3 Q18 -1 18 4 Q18 8 14 8 L-14 8 Q-17 8 -17 4 Z"/></g></g>' +
                '<circle class="fxv-pivot" cx="0" cy="12" r="2.4"/></g>';
        }
        return s;
    }

    // Testata a valvole: 3 tubi che brillano (intensita' = gain e voce, sfarfallio piu' svelto sul lead) e, solo se c'e' una
    // cassa, un cono che pulsa piano (piu' svelto con il master). Tutto CSS (fxv-tube, fxv-cone), nessun JS per fotogramma.
    function vizAmp(p) {
        var g = u(p.gain, 40) / 100, vo = Math.round(clamp(Number(p.voice) || 0, 0, 1) * 2), master = u(p.master, 50) / 100;
        var hasCab = u(p.cab, 0) >= 12.5, glow = r2(clamp(0.3 + 0.45 * g + 0.12 * vo, 0.3, 1));
        var flick = r2(1.6 - 0.35 * vo - 0.5 * g), x0 = hasCab ? 8 : 48, i, s = '';
        s += '<rect class="fxv-amp-body" x="' + x0 + '" y="9" width="104" height="38" rx="5"/>' +
            '<rect class="fxv-amp-win" x="' + (x0 + 6) + '" y="13" width="92" height="20" rx="3"/>';
        for (i = 0; i < 3; i++) {
            var cx = x0 + 22 + i * 30;
            s += '<ellipse class="fxv-tube-halo fxv-v' + vo + '" cx="' + cx + '" cy="22" rx="12" ry="11" style="--gi:' + glow + ';--fl:' + r2(flick + i * 0.17) + 's"/>' +
                '<rect class="fxv-tube-glass" x="' + (cx - 5) + '" y="15" width="10" height="16" rx="5"/>' +
                '<rect class="fxv-tube-fil fxv-v' + vo + '" x="' + (cx - 1.5) + '" y="19" width="3" height="8" rx="1.5" style="--gi:' + glow + ';--fl:' + r2(flick + i * 0.17) + 's"/>';
        }
        for (i = 0; i < 6; i++) s += '<circle class="fxv-amp-knob" cx="' + (x0 + 14 + i * 15) + '" cy="40" r="2.4"/>';
        if (hasCab) {
            var cc = 158;
            s += '<rect class="fxv-spk-box" x="' + (cc - 28) + '" y="6" width="56" height="44" rx="5"/>' +
                '<g class="fxv-cone" style="--dur:' + r2(1.3 - 0.6 * master) + 's"><circle class="fxv-spk-r1" cx="' + cc + '" cy="28" r="17"/>' +
                '<circle class="fxv-spk-r2" cx="' + cc + '" cy="28" r="9"/><circle class="fxv-spk-dome" cx="' + cc + '" cy="28" r="3.2"/></g>';
        }
        return s;
    }

    // EQ parametrico: la curva di risposta vera (peq_curve.js), ridotta; l'editor intero lo fa fx_card.js con peq_editor.js.
    function vizPeq(p) {
        var v = PC.fromParams(p), w = W - 20, hh = H - 8, d = PC.curvePath(v, w, hh, 80), ar = PC.curvePath(v, w, hh, 80, true);
        return '<g transform="translate(10 4)"><line class="fxv-axis" x1="0" y1="' + hh / 2 + '" x2="' + w + '" y2="' + hh / 2 + '"/>' +
            '<path class="fxv-fill" d="' + ar + '"/><path class="fxv-glow" d="' + d + '"/><path class="fxv-line" d="' + d + '"/></g>';
    }

    var VIZ = { gate: vizGate, flanger: vizFlanger, wah: vizWah, amp: vizAmp, eq: vizPeq, peq: vizPeq, comp: vizComp, drive: vizDrive, cab: vizCab, chorus: vizChorus, phaser: vizPhaser, trem: vizTrem, delay: vizDelay };

    // SVG (stringa) della visualizzazione di un pedale, `params` = parametri 0..1 dell'istanza.
    function viz(type, params) {
        var f = VIZ[type];
        return f ? '<svg class="fxv" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="xMidYMid meet" aria-hidden="true" focusable="false">' + f(params || {}) + '</svg>' : '';
    }

    return { COLORS: COLORS, ICONS: ICONS, ORDER: ORDER, PEDALS: PEDALS, PARAMS: PARAMS, INST_OPTS: INST_OPTS, F: F, syncMs: syncMs, syncTime: syncTime, wahFreqText: wahFreqText, isPedal: isPedal, sendOk: sendOk, color: color, icon: icon,
        baseName: baseName, helpKey: helpKey, presetKey: presetKey, viz: viz, cabResponse: cabResponse, driveShape: driveShape, driveType: driveType,
        fmtHz: fmtHz, fmtMs: fmtMs, vizW: W, vizH: H };
});
