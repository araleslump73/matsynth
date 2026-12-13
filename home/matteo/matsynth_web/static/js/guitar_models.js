/* MatSynth - guitar_models.js
 * Lo strumento "Chitarra": un selettore di modelli con due motori.
 *  - Classica: guitard (DSP di MatSynth, alias `cguitar`), una traccia alla volta (il server rifiuta la seconda,
 *    GUITAR_BUSY).
 *  - Nylon, Acciaio, Jazz, Clean, Muted, Overdrive, Distorsione, Armonici: le chitarre del SoundFont (FluidSynth,
 *    banco 0, GM 24-31), quante tracce si vuole.
 * Ogni modello del SoundFont ha una ricetta (CC della parte): suono e mandate. I livelli (`level`, CC7 che rende il
 * modello forte quanto la Nylon a 90) li ha misurati FluidSynth su MatSynth_Eq.sf2: cambiando modello il volume della
 * parte si scala del loro rapporto, cosi' il fader dell'utente resta suo e Overdrive non salta su di 5 dB.
 * Strum e "corde reali" valgono per tutti: per la Classica li fa guitard (CC74/75/76 del suo pannello), per il SoundFont
 * il router (CC86/87 e CC88 della parte, strum.py e strings.py). Cambiando modello restano.
 * Parte pura in testa (provata con node --test tests/js), poi `apply` che parla col server. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.guitarModels = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var NODE = typeof module === 'object' && module.exports;
    var tx = (NODE ? require('./i18n.js') : root.MatSynth.i18n).t;
    function L() { return NODE ? require('./live.js') : root.MatSynth.live; }

    var CLASSICAL_ALIAS = 'cguitar';
    var STRUM_CC = '86', SPEED_CC = '87', SUSTAIN_CC = '85';   // comandi del router (midi_router.ROUTER_KEYS)
    var REAL_CC = '88', TONE_CC = '89';                      // corde reali (interruttore, da 64) e tono (64 = com'e')
    var REF_LEVEL = 90;                                      // CC7 della Nylon nella misura dei livelli
    var SF_DEFAULT = { '71': 64, '72': 64, '73': 64, '74': 64, '75': 64, '85': 0, '89': 64, '91': 0, '93': 0 };   // + '88' (corde reali, 127) segue la parte

    // theme: colore della scheda (guitar.css .gm-<theme>)
    var MODELS = [
        { id: 'classical', engine: 'guitard', icon: 'fa-guitar', theme: 'amber' },
        { id: 'nylon', engine: 'sf', program: 24, level: 90, cc: { '91': 35 }, icon: 'fa-guitar', theme: 'wood' },
        { id: 'steel', engine: 'sf', program: 25, level: 90, cc: { '91': 35 }, icon: 'fa-guitar', theme: 'maple' },
        { id: 'jazz', engine: 'sf', program: 26, level: 59, cc: { '74': 45, '91': 30 }, icon: 'fa-music', theme: 'sunburst' },
        { id: 'clean', engine: 'sf', program: 27, level: 98, cc: { '74': 70, '91': 40 }, icon: 'fa-bolt', theme: 'ice' },
        { id: 'muted', engine: 'sf', program: 28, level: 103, cc: { '91': 25 }, icon: 'fa-hand-paper', theme: 'slate' },
        { id: 'overdrive', engine: 'sf', program: 29, level: 66, cc: { '74': 60, '91': 30 }, icon: 'fa-fire', theme: 'orange' },
        { id: 'distortion', engine: 'sf', program: 30, level: 71, cc: { '91': 55, '93': 20 }, icon: 'fa-fire-alt', theme: 'red' },
        { id: 'harmonics', engine: 'sf', program: 31, level: 90, cc: { '91': 50 }, icon: 'fa-star', theme: 'violet' }
    ];
    var BY_ID = {};
    MODELS.forEach(function (m) { BY_ID[m.id] = m; });

    function model(id) { return BY_ID[id] || null; }
    var LABEL_KEYS = { classical: 'guitar.m_classical', nylon: 'guitar.m_nylon', steel: 'guitar.m_steel', jazz: 'guitar.m_jazz',
        clean: 'guitar.m_clean', muted: 'guitar.m_muted', overdrive: 'guitar.m_overdrive', distortion: 'guitar.m_distortion',
        harmonics: 'guitar.m_harmonics' };
    function label(id) { return LABEL_KEYS[id] ? tx(LABEL_KEYS[id]) : String(id); }

    // Modello della parte, o null se non e' una chitarra.
    function modelOf(part) {
        var d = part && part.destination;
        if (!d) return null;
        if (d.kind === 'external') return d.device_alias === CLASSICAL_ALIAS ? 'classical' : null;
        var s = part.sound || {};
        if (s.bank !== 0) return null;
        for (var i = 1; i < MODELS.length; i++) if (MODELS[i].program === s.program) return MODELS[i].id;
        return null;
    }

    // Altre tracce attive che usano gia' la Classica: numero della prima (0-based), o null.
    function classicalTakenBy(others) {
        for (var i = 0; i < (others || []).length; i++) {
            var p = others[i], d = p && p.destination;
            if (d && d.kind === 'external' && d.device_alias === CLASSICAL_ALIAS) return Number.isInteger(p.part_id) ? p.part_id : i;
        }
        return null;
    }

    function clamp7(v) { return Math.max(1, Math.min(127, Math.round(v))); }

    // Volume (CC7) nel nuovo modello: quello attuale scalato del rapporto fra i livelli (CC7 di FluidSynth: ~40 log10).
    function scaledVolume(part, fromId, toId) {
        var cur = part && part.cc && Number.isInteger(part.cc['7']) ? part.cc['7'] : 100;
        var to = model(toId), from = model(fromId);
        var fromLevel = from && from.engine === 'sf' ? from.level : REF_LEVEL;
        return clamp7(cur * to.level / fromLevel);
    }

    // Strum e corde reali della parte: {strum, speed, real} (0..127) dai CC della parte o, per la Classica, dai valori di guitard.
    function strumOf(part, classicalValues) {
        if (modelOf(part) === 'classical') {
            var v = classicalValues || {};
            return { strum: v.strum | 0, speed: v.strum_speed === undefined ? 64 : v.strum_speed | 0, real: v.real === undefined ? 127 : v.real | 0 };
        }
        var cc = (part && part.cc) || {};
        return { strum: cc[STRUM_CC] | 0, speed: cc[SPEED_CC] === undefined ? 64 : cc[SPEED_CC] | 0,
            real: cc[REAL_CC] === undefined ? 127 : cc[REAL_CC] | 0 };
    }

    // CC della parte per un modello del SoundFont: suono e mandate della ricetta (o della memoria), strum, volume.
    function recipeCc(part, toId, opts) {
        var to = model(toId), cur = modelOf(part);
        var cc = {};
        Object.keys(SF_DEFAULT).forEach(function (k) { cc[k] = SF_DEFAULT[k]; });
        Object.keys(to.cc).forEach(function (k) { cc[k] = to.cc[k]; });
        var mem = opts && opts.memory && opts.memory.model === toId && opts.memory.cc;
        if (mem) Object.keys(mem).forEach(function (k) { if (k in SF_DEFAULT) cc[k] = mem[k]; });
        var st = (opts && opts.strum) || strumOf(part);
        cc[STRUM_CC] = st.strum;
        cc[SPEED_CC] = st.speed;
        cc[REAL_CC] = st.real === undefined ? 127 : st.real;
        cc['7'] = scaledVolume(part, cur, toId);
        if (part && part.destination && part.destination.kind === 'internal' && part.cc && Number.isInteger(part.cc['10'])) cc['10'] = part.cc['10'];
        return cc;
    }

    // Cosa fare per portare la parte sul modello `toId`. -> {patch, strumToClassical} | {error}
    // opts: {others (parti delle altre tracce attive), memory ({model, cc} ultimo SoundFont della traccia), strum}
    function plan(part, toId, opts) {
        opts = opts || {};
        var to = model(toId);
        if (!to) return { error: 'modello sconosciuto' };
        if (!part || !part.destination) return { error: tx('live.parte_non_ancora_letta_dal') };
        var live = L();
        if (to.engine === 'guitard') {
            var by = classicalTakenBy(opts.others);
            if (by !== null) return { error: tx('guitar.classica_occupata', { n: by + 1 }) };
            var p = live.sourcePatch(part, 'cguitar', undefined, null, opts.others);
            if (p.error) return p;
            return { patch: p.patch, strumToClassical: opts.strum || strumOf(part) };
        }
        var sound = { bank: 0, program: to.program, name: null };
        var cc = recipeCc(part, toId, opts);
        if (part.destination.kind === 'internal') return { patch: { sound: sound, cc: cc } };   // stesso canale FluidSynth
        var sp = live.sourcePatch(part, 'pi', undefined, { sound: sound, cc: cc }, opts.others);
        if (sp.error) return sp;
        sp.patch.sound = sound;
        sp.patch.cc = cc;
        return { patch: sp.patch };
    }

    // Ricordo dell'ultimo modello di una traccia (pref `liveGuitarModel`): modello e comandi del suono.
    function memoryOf(part) {
        var id = modelOf(part);
        if (!id) return null;
        if (id === 'classical') return { model: id, cc: {} };
        var cc = {};
        Object.keys(SF_DEFAULT).forEach(function (k) { if (part.cc && Number.isInteger(part.cc[k])) cc[k] = part.cc[k]; });
        return { model: id, cc: cc };
    }

    /* ══════════════════ Applicazione (rete) ══════════════════ */

    // ctx: {api, state, others, say, errorText}. -> Promise della risposta del PATCH (o null).
    function apply(t, toId, ctx) {
        var state = ctx.state, part = state.getPart(t), say = ctx.say || function () {};
        if (!part) return Promise.resolve(null);
        var from = modelOf(part);
        var mems = state.getPref('liveGuitarModel', {}) || {};
        var mem = memoryOf(part);
        if (mem) { var next = Object.assign({}, mems); next[t] = mem; state.setPref('liveGuitarModel', next); mems = next; }
        var api = ctx.api;
        var classicalNow = from === 'classical' ? api.request('GET', '/api/cguitar') : Promise.resolve(null);
        return classicalNow.then(function (r) {
            var st = strumOf(part, r && r.ok && r.body ? r.body.values : null);
            var pl = plan(part, toId, { others: ctx.others, memory: mems[t], strum: st });
            if (pl.error) { say(pl.error, 'warn'); return null; }
            return api.request('PATCH', '/api/parts/' + t, pl.patch).then(function (res) {
                if (!res.ok) { say(ctx.errorText ? ctx.errorText(res) : tx('guitar.errore'), 'error'); return res; }
                if (res.body && res.body.part) state.mergePartsUpdate({ parts: [res.body.part], runtime: res.body.runtime ? [res.body.runtime] : undefined, conflicts: res.body.conflicts });
                if (pl.strumToClassical)          // lo strum segue la parte anche sulla Classica
                    api.request('POST', '/api/cguitar', { changes: { strum: pl.strumToClassical.strum, strum_speed: pl.strumToClassical.speed, real: pl.strumToClassical.real } });
                return res;
            });
        });
    }

    return { MODELS: MODELS, CLASSICAL_ALIAS: CLASSICAL_ALIAS, STRUM_CC: STRUM_CC, SPEED_CC: SPEED_CC, SUSTAIN_CC: SUSTAIN_CC, REAL_CC: REAL_CC, TONE_CC: TONE_CC,
        REF_LEVEL: REF_LEVEL, model: model, label: label, modelOf: modelOf, classicalTakenBy: classicalTakenBy,
        scaledVolume: scaledVolume, strumOf: strumOf, recipeCc: recipeCc, plan: plan, memoryOf: memoryOf, apply: apply };
});
