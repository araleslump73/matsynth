/* MatSynth - organ_setup.js
 * Regolazioni dello strumento organo (setBfree) nel pannello #ms-panel-organ, aperto dal pannello dell'organo.
 * Il catalogo (parametri, limiti, griglie dei CC, scorciatoie) arriva dal server: GET /api/organ/setup
 * (organ_setup.py). Qui ci sono i testi, i cursori e i disegni: anteprima animata del Leslie con le sue rampe,
 * tempi di arrivo, curva di tono, forme d'onda e decadimento della percussione.
 * Ogni parametro dice se vale "subito" (CC dal vivo) o "al riavvio": il riavvio del solo organo e' un pulsante
 * (POST /api/organ/restart, avanzamento con l'evento `organ_restart`). */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.organSetup = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var I18N = typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n;
    var tx = I18N.t;

    /* ══════════════════ Testi ══════════════════ */

    var SECTION_KEYS = { leslie: 'organ_setup.s_leslie', tone: 'organ_setup.s_tone', perc: 'organ_setup.s_perc',
        vibrato: 'organ_setup.s_vibrato', drive: 'organ_setup.s_drive', reverb: 'organ_setup.s_reverb', tuning: 'organ_setup.s_tuning' };
    var SECTION_ICONS = { leslie: 'fa-sync-alt', tone: 'fa-wave-square', perc: 'fa-drum', vibrato: 'fa-water',
        drive: 'fa-fire', reverb: 'fa-church', tuning: 'fa-sliders-h' };
    // gruppo -> [titolo, spiegazione]
    var GROUP_KEYS = {
        speed: ['organ_setup.g_speed', 'organ_setup.gh_speed'], ramps: ['organ_setup.g_ramps', 'organ_setup.gh_ramps'],
        brake: ['organ_setup.g_brake', 'organ_setup.gh_brake'], horn_tone: ['organ_setup.g_horn_tone', 'organ_setup.gh_horn_tone'],
        drum_tone: ['organ_setup.g_drum_tone', 'organ_setup.gh_drum_tone'], cabinet: ['organ_setup.g_cabinet', 'organ_setup.gh_cabinet'],
        wave: ['organ_setup.g_wave', 'organ_setup.gh_wave'], eq: ['organ_setup.g_eq', 'organ_setup.gh_eq'],
        crosstalk: ['organ_setup.g_crosstalk', 'organ_setup.gh_crosstalk'], click: ['organ_setup.g_click', 'organ_setup.gh_click'],
        perc: ['organ_setup.g_perc', 'organ_setup.gh_perc'], scanner: ['organ_setup.g_scanner', 'organ_setup.gh_scanner'],
        drive: ['organ_setup.g_drive', 'organ_setup.gh_drive'], reverb: ['organ_setup.g_reverb', 'organ_setup.gh_reverb'],
        tuning: ['organ_setup.g_tuning', null], transpose: ['organ_setup.g_transpose', 'organ_setup.gh_transpose']
    };
    // parametro -> [etichetta, spiegazione]
    var PARAM_KEYS = {
        'whirl.horn.slowrpm': ['organ_setup.p_horn_slow'], 'whirl.horn.fastrpm': ['organ_setup.p_horn_fast'],
        'whirl.drum.slowrpm': ['organ_setup.p_drum_slow'], 'whirl.drum.fastrpm': ['organ_setup.p_drum_fast'],
        'whirl.horn.acceleration': ['organ_setup.p_horn_acc'], 'whirl.horn.deceleration': ['organ_setup.p_horn_dec'],
        'whirl.drum.acceleration': ['organ_setup.p_drum_acc'], 'whirl.drum.deceleration': ['organ_setup.p_drum_dec'],
        'whirl.horn.brakepos': ['organ_setup.p_horn', 'organ_setup.h_brake'], 'whirl.drum.brakepos': ['organ_setup.p_drum'],
        'whirl.horn.filter.a.type': ['organ_setup.p_f_type'], 'whirl.horn.filter.a.hz': ['organ_setup.p_f_hz'],
        'whirl.horn.filter.a.q': ['organ_setup.p_f_q'], 'whirl.horn.filter.a.gain': ['organ_setup.p_f_gain'],
        'whirl.horn.filter.b.type': ['organ_setup.p_f_type'], 'whirl.horn.filter.b.hz': ['organ_setup.p_f_hz'],
        'whirl.horn.filter.b.q': ['organ_setup.p_f_q'], 'whirl.horn.filter.b.gain': ['organ_setup.p_f_gain'],
        'whirl.drum.filter.type': ['organ_setup.p_f_type'], 'whirl.drum.filter.hz': ['organ_setup.p_f_hz'],
        'whirl.drum.filter.q': ['organ_setup.p_f_q'], 'whirl.drum.filter.gain': ['organ_setup.p_f_gain'],
        'whirl.horn.radius': ['organ_setup.p_horn_radius'], 'whirl.drum.radius': ['organ_setup.p_drum_radius'],
        'whirl.mic.distance': ['organ_setup.p_mic_dist'], 'whirl.horn.mic.angle': ['organ_setup.p_mic_angle'],
        'whirl.horn.offset.x': ['organ_setup.p_off_x'], 'whirl.horn.offset.z': ['organ_setup.p_off_z'],
        'whirl.horn.level': ['organ_setup.p_horn_level'], 'whirl.horn.leak': ['organ_setup.p_horn_leak', 'organ_setup.h_leak'],
        'whirl.bypass': ['organ_setup.p_bypass', 'organ_setup.h_bypass'],
        'osc.wave': ['organ_setup.p_wave'],
        'osc.eq.macro': ['organ_setup.p_eq_macro', 'organ_setup.h_eq_macro'],
        'osc.eq.p1y': ['organ_setup.p_p1y'], 'osc.eq.r1y': ['organ_setup.p_r1y'],
        'osc.eq.p4y': ['organ_setup.p_p4y'], 'osc.eq.r4y': ['organ_setup.p_r4y'],
        'osc.compartment-crosstalk': ['organ_setup.p_xt_comp'], 'osc.transformer-crosstalk': ['organ_setup.p_xt_trans'],
        'osc.terminalstrip-crosstalk': ['organ_setup.p_xt_term'], 'osc.wiring-crosstalk': ['organ_setup.p_xt_wiring'],
        'osc.attack.click.level': ['organ_setup.p_click_att', 'organ_setup.h_click_att'],
        'osc.release.click.level': ['organ_setup.p_click_rel', 'organ_setup.h_click_rel'],
        'osc.attack.click.minlength': ['organ_setup.p_click_min', 'organ_setup.h_click_len'],
        'osc.attack.click.maxlength': ['organ_setup.p_click_max'],
        'osc.attack.model': ['organ_setup.p_model_att'], 'osc.release.model': ['organ_setup.p_model_rel'],
        'osc.perc.fast': ['organ_setup.p_perc_fast'], 'osc.perc.slow': ['organ_setup.p_perc_slow'],
        'osc.perc.normal': ['organ_setup.p_perc_normal'], 'osc.perc.soft': ['organ_setup.p_perc_soft'],
        'osc.perc.gain': ['organ_setup.p_perc_gain', 'organ_setup.h_perc_gain'],
        'scanner.hz': ['organ_setup.p_scan_hz', 'organ_setup.h_scan_hz'], 'scanner.modulation.v1': ['organ_setup.p_v1'],
        'scanner.modulation.v2': ['organ_setup.p_v2'], 'scanner.modulation.v3': ['organ_setup.p_v3'],
        'overdrive.inputgain': ['organ_setup.p_od_in', 'organ_setup.h_od_in'], 'overdrive.outputgain': ['organ_setup.p_od_out', 'organ_setup.h_od_out'],
        'xov.ctl_biased': ['organ_setup.p_od_bias', 'organ_setup.h_od_bias'],
        'xov.ctl_biased_gfb': ['organ_setup.p_od_gfb', 'organ_setup.h_od_gfb'],
        'xov.ctl_sagtobias': ['organ_setup.p_od_sag', 'organ_setup.h_od_sag'],
        'reverb.inputgain': ['organ_setup.p_rv_in'], 'reverb.outputgain': ['organ_setup.p_rv_out'],
        'osc.tuning': ['organ_setup.p_tuning'], 'osc.temperament': ['organ_setup.p_temperament', 'organ_setup.h_temperament'],
        'midi.transpose': ['organ_setup.p_tr_all'], 'midi.upper.transpose': ['organ_setup.p_tr_upper'],
        'midi.lower.transpose': ['organ_setup.p_tr_lower'], 'midi.pedals.transpose': ['organ_setup.p_tr_pedal']
    };
    // Sottotitolo prima di alcune righe (i due filtri della tromba)
    var SUBTITLE_BEFORE = { 'whirl.horn.filter.a.type': 'organ_setup.filtro_1', 'whirl.horn.filter.b.type': 'organ_setup.filtro_2' };
    var FILTER_KEYS = ['organ_setup.ft_0', 'organ_setup.ft_1', 'organ_setup.ft_2', 'organ_setup.ft_3', 'organ_setup.ft_4',
        'organ_setup.ft_5', 'organ_setup.ft_6', 'organ_setup.ft_7', 'organ_setup.ft_8'];
    var CHOICE_KEYS = {
        sine: 'organ_setup.w_sine', triangle: 'organ_setup.w_triangle', square: 'organ_setup.w_square', saw: 'organ_setup.w_saw',
        xwave: 'organ_setup.w_xwave', chspline: 'organ_setup.m_chspline', peak24: 'organ_setup.m_peak24', peak46: 'organ_setup.m_peak46',
        click: 'organ_setup.md_click', cosine: 'organ_setup.md_cosine', linear: 'organ_setup.md_linear', shelf: 'organ_setup.md_shelf',
        gear60: 'organ_setup.t_gear60', gear50: 'organ_setup.t_gear50', equal: 'organ_setup.t_equal'
    };
    var PRESET_KEYS = { classic: 'organ_setup.pr_classic', lazy: 'organ_setup.pr_lazy', snappy: 'organ_setup.pr_snappy',
        mellow: 'organ_setup.pr_mellow', sharp: 'organ_setup.pr_sharp', flat: 'organ_setup.pr_flat', bassy: 'organ_setup.pr_bassy',
        middy: 'organ_setup.pr_middy', scoop: 'organ_setup.pr_scoop', trebly: 'organ_setup.pr_trebly', clean: 'organ_setup.pr_clean',
        standard: 'organ_setup.pr_standard', worn: 'organ_setup.pr_worn', none: 'organ_setup.pr_none', light: 'organ_setup.pr_light',
        strong: 'organ_setup.pr_strong' };

    function labelOf(key) { var k = PARAM_KEYS[key]; return k ? tx(k[0]) : key; }
    function hintOf(key) { var k = PARAM_KEYS[key]; return k && k[1] ? tx(k[1]) : ''; }
    function choiceLabel(p, v) {
        if (p.unit === 'ftype') return tx(FILTER_KEYS[v] || FILTER_KEYS[0]);
        return CHOICE_KEYS[v] ? tx(CHOICE_KEYS[v]) : String(v);
    }

    /* ══════════════════ Parte pura ══════════════════ */

    var LN20 = Math.log(20);
    // Rotori di setBfree (whirl.c): velocita' = obiettivo + (inizio - obiettivo) * e^(-t / tau). 95% in tau * ln 20.
    function rampAt(from, to, tau, t) { return to + (from - to) * Math.exp(-t / Math.max(tau, 1e-6)); }
    function settle(tau) { return tau * LN20; }
    // Un passo dell'anteprima: rpm attuale verso l'obiettivo con la costante di salita o di discesa.
    function stepRotor(rpm, target, accTau, decTau, dt) {
        var tau = target > rpm ? accTau : decTau;
        var next = rampAt(rpm, target, tau, dt);
        return Math.abs(next - target) < 0.05 ? target : next;
    }
    // Obiettivi dal comando Leslie (0 lento, 1 fermo, 2 veloce) e dai valori.
    function leslieTargets(state, v) {
        if (state === 2) return { horn: v['whirl.horn.fastrpm'], drum: v['whirl.drum.fastrpm'] };
        if (state === 1) return { horn: 0, drum: 0 };
        return { horn: v['whirl.horn.slowrpm'], drum: v['whirl.drum.slowrpm'] };
    }

    function round6(x) { return Math.round(x * 1e6) / 1e6; }
    function dB(x) { return 20 * Math.log(x) / Math.LN10; }
    var LOG_N = 400, DB_N = 240;
    // Come si muove il cursore: griglia del CC, logaritmico (frequenze), in dB (guadagni) o lineare a passi.
    function scaleOf(p) {
        if (p.grid) return 'grid';
        if (p.scale === 'log') return 'log';
        if (p.unit === 'gain') return 'db';
        return 'lin';
    }
    function dbRange(p) {
        var hi = dB(p.max);
        return [p.min > 0 ? dB(p.min) : Math.max(-60, hi - 60), hi];
    }
    function sliderMax(p) {
        var s = scaleOf(p);
        if (s === 'grid') return p.grid.length - 1;
        if (s === 'log') return LOG_N;
        if (s === 'db') return DB_N;
        return Math.round((p.max - p.min) / p.step);
    }
    function clampPos(p, pos) { return Math.max(0, Math.min(sliderMax(p), Math.round(pos))); }
    function snapStep(p, v) {
        var x = p.min + Math.round((v - p.min) / p.step) * p.step;
        return round6(Math.max(p.min, Math.min(p.max, x)));
    }
    function toPos(p, v) {
        var s = scaleOf(p), n = sliderMax(p), i, best = 0;
        if (s === 'grid') {
            for (i = 1; i < p.grid.length; i++) if (Math.abs(p.grid[i] - v) < Math.abs(p.grid[best] - v)) best = i;
            return best;
        }
        if (s === 'log') return clampPos(p, Math.log(v / p.min) / Math.log(p.max / p.min) * n);
        if (s === 'db') {
            if (v <= 0) return 0;
            var r = dbRange(p), pos = clampPos(p, (dB(v) - r[0]) / (r[1] - r[0]) * n);
            return p.min === 0 ? Math.max(1, pos) : pos;
        }
        return clampPos(p, (v - p.min) / p.step);
    }
    function fromPos(p, pos) {
        pos = clampPos(p, pos);
        if (toPos(p, p['default']) === pos) return p['default'];     // il valore iniziale resta esatto
        var s = scaleOf(p), n = sliderMax(p);
        if (s === 'grid') return p.grid[pos];
        if (s === 'log') return snapStep(p, p.min * Math.pow(p.max / p.min, pos / n));
        if (s === 'db') {
            if (pos === 0 && p.min === 0) return 0;
            var r = dbRange(p), v = Math.pow(10, (r[0] + (r[1] - r[0]) * pos / n) / 20);
            return Math.max(p.min, Math.min(p.max, Number(v.toPrecision(4))));   // in dB: cifre significative, non passi
        }
        return snapStep(p, p.min + pos * p.step);
    }

    function num(x, digits) {
        return Number(x).toLocaleString(I18N.locale(), { minimumFractionDigits: digits, maximumFractionDigits: digits });
    }
    function trim(x, digits) {          // decimali solo se servono
        return Number(x).toLocaleString(I18N.locale(), { maximumFractionDigits: digits });
    }
    function seconds(s) { return (s < 1 ? num(s, 2) : s < 10 ? num(s, 1) : num(s, 0)) + ' s'; }
    function format(p, v) {
        if (p.kind === 'choice') return choiceLabel(p, v);
        if (p.kind === 'switch') return v ? tx('organ_setup.si') : tx('organ_setup.no');
        switch (p.unit) {
            case 's': return seconds(v);
            case 'rpm': return trim(v, v < 100 ? 1 : 0) + ' ' + tx('organ_setup.u_rpm');
            case 'hz': return v >= 1000 ? trim(v / 1000, 2) + ' kHz' : trim(v, v < 100 ? 2 : 1) + ' Hz';
            case 'cm': return trim(v, 1) + ' cm';
            case 'deg': return trim(v, 0) + '°';
            case 'db': return (v > 0 ? '+' : '') + num(v, 1) + ' dB';
            case 'gain': return v <= 0 ? tx('organ_setup.spento') : (dB(v) > 0.05 ? '+' : '') + num(dB(v), 1) + ' dB';
            case 'pct': return trim(v * 100, 0) + ' %';
            case 'st': return (v > 0 ? '+' : '') + v + ' ' + tx('organ_setup.u_semitoni');
            case 'turn': return v <= 0 ? tx('organ_setup.libero') : trim(v * 360, 0) + '°';
            default: return trim(v, 2);
        }
    }
    function isDefault(p, v) {
        return typeof v === 'number' && typeof p['default'] === 'number' ? Math.abs(v - p['default']) < 1e-6 : v === p['default'];
    }

    // Curva di tono "chspline" di setBfree (tonegen.c): Hermite tra (0, p1y) e (1, p4y) con pendenze r1y e r4y.
    function eqAt(v, t) {
        var t2 = t * t, t3 = t2 * t;
        return v['osc.eq.p1y'] * (2 * t3 - 3 * t2 + 1) + v['osc.eq.p4y'] * (-2 * t3 + 3 * t2) +
            v['osc.eq.r1y'] * (t3 - 2 * t2 + t) + v['osc.eq.r4y'] * (t3 - t2);
    }
    // Un periodo della forma d'onda: armoniche {n: ampiezza} -> n punti in -1..1.
    function waveShape(harmonics, n) {
        var out = [], max = 0, i, x, y;
        for (i = 0; i < n; i++) {
            x = i / (n - 1);
            y = 0;
            Object.keys(harmonics || {}).forEach(function (h) { y += harmonics[h] * Math.sin(2 * Math.PI * (+h) * x); });
            if (!Object.keys(harmonics || {}).length) y = Math.sin(2 * Math.PI * x);
            out.push(y);
            max = Math.max(max, Math.abs(y));
        }
        return out.map(function (y) { return max ? y / max : 0; });
    }
    // Passi "belli" per gli assi dei tempi.
    function niceStep(span, maxTicks) {
        var steps = [0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 20, 30];
        for (var i = 0; i < steps.length; i++) if (span / steps[i] <= maxTicks) return steps[i];
        return 60;
    }
    function sectionsPending(params, pending) {
        var out = {};
        params.forEach(function (p) { if (pending.indexOf(p.key) >= 0) out[p.section] = (out[p.section] || 0) + 1; });
        return out;
    }

    /* ══════════════════ DOM ══════════════════ */

    var active = null, subscribed = false, svgNs = null;

    function svgEl(d, tag, attrs, parent) {
        if (!svgNs) {                                  // namespace SVG dal parser, come in organ_panel.js
            var probe = d.createElement('div');
            probe.innerHTML = '<svg></svg>';
            svgNs = probe.firstChild.namespaceURI;
        }
        var n = d.createElementNS(svgNs, tag);
        Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, String(attrs[k])); });
        if (parent) parent.appendChild(n);
        return n;
    }

    // opts: {api, partId, say, errorText}
    function open(opts) {
        var d = root.document, MS = root.MatSynth || {};
        var panel = d.getElementById('ms-panel-organ'), body = d.getElementById('os-body');
        if (!panel || !body || !opts || !opts.api) return false;
        if (active) active.destroy();
        var api = opts.api, dead = false, me = 'setup' + Date.now();
        var data = null, values = null, organ = null, status = null, restart = null;
        var section = 'leslie', painters = [], dragging = {}, raf = 0;
        var outbox = {}, outTimer = null;

        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined && text !== null) n.textContent = text;
            return n;
        }
        function button(cls, text, onClick) {
            var b = el('button', 'pp-btn ' + (cls || ''), text);
            b.type = 'button';
            if (onClick) b.addEventListener('click', onClick);
            return b;
        }
        function icon(name) { var i = el('i', 'fas ' + name); i.setAttribute('aria-hidden', 'true'); return i; }
        function fail(r) { if (!dead) opts.say(opts.errorText(r), 'error'); }

        /* ── invio: le modifiche si raccolgono per 60 ms, l'ultima vince ── */
        function send(changes) {
            Object.keys(changes).forEach(function (k) { outbox[k] = changes[k]; });
            if (outTimer) return;
            outTimer = setTimeout(flush, 60);
        }
        function flush() {
            outTimer = null;
            var changes = outbox;
            outbox = {};
            if (!Object.keys(changes).length) return;
            api.request('POST', '/api/organ/setup', { changes: changes, origin: me }).then(function (r) {
                if (dead) return;
                if (!r.ok) { fail(r); return; }
                applyStatus(r.body);
            });
        }
        function setValue(key, v) {
            values[key] = v;
            var c = {};
            c[key] = v;
            send(c);
            if (status && !byKey(key).live && status.pending.indexOf(key) < 0) status.pending.push(key);
            repaint();
        }
        function post(body) {
            flush();
            api.request('POST', '/api/organ/setup', Object.assign({ origin: me }, body)).then(function (r) {
                if (dead) return;
                if (!r.ok) { fail(r); return; }
                values = r.body.values;
                applyStatus(r.body);
            });
        }
        function byKey(k) {
            for (var i = 0; i < data.params.length; i++) if (data.params[i].key === k) return data.params[i];
            return null;
        }
        function applyStatus(s) {
            if (!s || !s.pending) return;
            status = { enabled: s.enabled, pending: s.pending.slice(), map_ready: s.map_ready, restarting: s.restarting,
                last_restart_s: s.last_restart_s };
            if (s.restarting && !restart) restart = { phase: 'starting', t0: now() };
            repaint();
        }
        function repaint() { if (!dead && values) painters.forEach(function (p) { p(); }); }
        function now() { return root.performance && root.performance.now ? root.performance.now() : Date.now(); }

        /* ── struttura ── */
        body.textContent = '';
        var shell = el('div', 'os');
        body.appendChild(shell);
        var banner = el('div', 'os-banner');
        banner.setAttribute('role', 'status');
        banner.setAttribute('aria-live', 'polite');
        var tabs = el('div', 'os-tabs');
        tabs.setAttribute('role', 'tablist');
        tabs.setAttribute('aria-label', tx('organ_setup.sezioni'));
        var page = el('div', 'os-page');
        page.setAttribute('role', 'tabpanel');
        shell.appendChild(banner);
        shell.appendChild(tabs);
        shell.appendChild(page);
        page.appendChild(el('p', 'os-loading', tx('organ_setup.carico')));

        /* ── banner: riavvio in attesa, in corso, fatto ── */
        var bIcon = el('span', 'os-banner-icon'), bText = el('div', 'os-banner-text');
        var bMain = el('strong', 'os-banner-main'), bSub = el('span', 'os-banner-sub');
        var bBar = el('div', 'os-progress'), bFill = el('div', 'os-progress-fill');
        bBar.appendChild(bFill);
        bText.appendChild(bMain);
        bText.appendChild(bSub);
        bText.appendChild(bBar);
        var bBtn = button('os-restart', '', startRestart);
        bBtn.appendChild(icon('fa-redo-alt'));
        bBtn.appendChild(d.createTextNode(' ' + tx('organ_setup.b_riavvia')));
        banner.appendChild(bIcon);
        banner.appendChild(bText);
        banner.appendChild(bBtn);
        var legend = el('p', 'os-legend');
        var lgLive = el('span', 'os-badge os-badge-live');
        lgLive.appendChild(icon('fa-bolt'));
        lgLive.appendChild(d.createTextNode(' ' + tx('organ_setup.badge_live')));
        var lgRe = el('span', 'os-badge os-badge-restart');
        lgRe.appendChild(icon('fa-redo-alt'));
        lgRe.appendChild(d.createTextNode(' ' + tx('organ_setup.badge_restart')));
        legend.appendChild(lgLive);
        legend.appendChild(d.createTextNode(' ' + tx('organ_setup.legenda_live') + ' '));
        legend.appendChild(lgRe);
        legend.appendChild(d.createTextNode(' ' + tx('organ_setup.legenda_restart')));

        function paintBanner() {
            if (!status) return;
            if (data) drawTabs();
            var est = Math.round(status.last_restart_s || 15);
            var tone, main, sub = '', showBtn = false, showBar = false;
            if (restart && restart.phase !== 'done' && restart.phase !== 'failed') {
                tone = 'busy';
                main = tx({ stopping: 'organ_setup.ph_stopping', starting: 'organ_setup.ph_starting',
                    connecting: 'organ_setup.ph_connecting' }[restart.phase] || 'organ_setup.ph_starting');
                sub = tx('organ_setup.ph_attesa', { s: Math.round((now() - restart.t0) / 1000), est: est });
                showBar = true;
            } else if (restart && restart.phase === 'failed') {
                tone = 'error';
                main = tx('organ_setup.ph_failed');
                sub = restart.message || '';
                showBtn = status.enabled;
            } else if (!status.enabled) {
                tone = 'off';
                main = tx('organ_setup.b_spento');
            } else if (status.pending.length || !status.map_ready) {
                tone = 'pending';
                main = status.pending.length ? I18N.tn('organ_setup.b_pending', status.pending.length) : tx('organ_setup.b_map');
                sub = (status.pending.length && !status.map_ready ? tx('organ_setup.b_map') + ' ' : '') + tx('organ_setup.b_silenzio', { s: est });
                showBtn = true;
            } else if (restart && restart.phase === 'done') {
                tone = 'ok';
                main = tx('organ_setup.ph_done', { s: num(restart.seconds || 0, 1) });
            } else {
                tone = 'ok';
                main = tx('organ_setup.b_ok');
            }
            banner.setAttribute('data-tone', tone);
            bIcon.className = 'os-banner-icon fas ' + ({ busy: 'fa-cog fa-spin', error: 'fa-exclamation-triangle', off: 'fa-power-off',
                pending: 'fa-redo-alt', ok: 'fa-check-circle' }[tone]);
            bMain.textContent = main;
            bSub.textContent = sub;
            bSub.hidden = !sub;
            bBtn.hidden = !showBtn;
            bBar.hidden = !showBar;
            if (showBar) bFill.style.width = Math.min(96, (now() - restart.t0) / 10 / est) + '%';
        }
        painters.push(paintBanner);

        function startRestart() {
            flush();
            bBtn.disabled = true;
            api.request('POST', '/api/organ/restart', {}).then(function (r) {
                bBtn.disabled = false;
                if (dead) return;
                if (!r.ok) { fail(r); return; }
                restart = { phase: 'stopping', t0: now() };
                applyStatus(r.body);
                kick();
            });
        }

        /* ── schede ── */
        var tabsSig = null;
        function drawTabs() {
            var dots = sectionsPending(data.params, status ? status.pending : []);
            var sig = section + JSON.stringify(dots);
            if (sig === tabsSig) return;               // ridisegna solo se cambia qualcosa (non perde il fuoco)
            tabsSig = sig;
            tabs.textContent = '';
            data.sections.forEach(function (s) {
                var b = el('button', 'os-tab');
                b.type = 'button';
                b.setAttribute('role', 'tab');
                b.setAttribute('aria-selected', s === section ? 'true' : 'false');
                b.appendChild(icon(SECTION_ICONS[s] || 'fa-circle'));
                b.appendChild(el('span', 'os-tab-label', tx(SECTION_KEYS[s])));
                if (dots[s]) {
                    var dot = el('span', 'os-tab-dot', String(dots[s]));
                    dot.setAttribute('title', I18N.tn('organ_setup.b_pending', dots[s]));
                    b.appendChild(dot);
                }
                b.addEventListener('click', function () { section = s; drawPage(); });
                tabs.appendChild(b);
            });
        }

        /* ── una riga: etichetta, cursore o scelta, valore, valore iniziale ── */
        function row(host, p) {
            if (SUBTITLE_BEFORE[p.key]) host.appendChild(el('h4', 'os-sub', tx(SUBTITLE_BEFORE[p.key])));
            var r = el('div', 'os-row os-row-' + p.kind);
            r.setAttribute('data-key', p.key);
            var head = el('div', 'os-row-head');
            var id = 'os-' + p.key.replace(/[^a-z0-9]+/gi, '-');
            var lab = el('label', 'os-label', labelOf(p.key));
            lab.setAttribute('for', id);
            head.appendChild(lab);
            var badge = el('span', 'os-badge ' + (p.live ? 'os-badge-live' : 'os-badge-restart'));
            badge.appendChild(icon(p.live ? 'fa-bolt' : 'fa-redo-alt'));
            badge.setAttribute('title', p.live ? tx('organ_setup.legenda_live') : tx('organ_setup.legenda_restart'));
            badge.setAttribute('aria-label', p.live ? tx('organ_setup.badge_live') : tx('organ_setup.badge_restart'));
            head.appendChild(badge);
            var out = el('output', 'os-value');
            out.setAttribute('for', id);
            head.appendChild(out);
            var reset = button('os-reset', '');
            reset.appendChild(icon('fa-undo'));
            reset.addEventListener('click', function () { setValue(p.key, p['default']); });
            head.appendChild(reset);
            r.appendChild(head);
            var ctl;
            if (p.kind === 'num') {
                ctl = el('input', 'os-range');
                ctl.type = 'range';
                ctl.min = '0';
                ctl.max = String(sliderMax(p));
                ctl.step = '1';
                ctl.id = id;
                var defPos = toPos(p, p['default']) / sliderMax(p) * 100;
                ctl.style.setProperty('--os-def', defPos + '%');
                ctl.addEventListener('input', function () {
                    dragging[p.key] = true;
                    setValue(p.key, fromPos(p, +ctl.value));
                });
                ctl.addEventListener('change', function () { dragging[p.key] = false; flush(); });
                r.appendChild(ctl);
            } else if (p.kind === 'switch') {
                ctl = button('os-switch', '', function () { setValue(p.key, values[p.key] ? 0 : 1); });
                ctl.id = id;
                ctl.setAttribute('role', 'switch');
                r.appendChild(ctl);
            } else if (p.key === 'osc.wave') {
                ctl = el('div', 'os-chips os-waves');
                ctl.id = id;
                ctl.setAttribute('role', 'radiogroup');
                p.choices.forEach(function (c) {
                    var b = button('os-chip os-wave', '', function () { setValue(p.key, c); });
                    b.setAttribute('role', 'radio');
                    b.setAttribute('data-value', c);
                    b.appendChild(waveIcon(c));
                    b.appendChild(el('span', '', choiceLabel(p, c)));
                    ctl.appendChild(b);
                });
                r.appendChild(ctl);
            } else if (p.choices.length <= 4) {
                ctl = el('div', 'os-chips');
                ctl.id = id;
                ctl.setAttribute('role', 'radiogroup');
                p.choices.forEach(function (c) {
                    var b = button('os-chip', choiceLabel(p, c), function () { setValue(p.key, c); });
                    b.setAttribute('role', 'radio');
                    b.setAttribute('data-value', String(c));
                    ctl.appendChild(b);
                });
                r.appendChild(ctl);
            } else {
                ctl = el('select', 'os-select');
                ctl.id = id;
                p.choices.forEach(function (c) {
                    var o = el('option', '', choiceLabel(p, c));
                    o.value = String(c);
                    ctl.appendChild(o);
                });
                ctl.addEventListener('change', function () {
                    var v = ctl.value;
                    setValue(p.key, typeof p.choices[0] === 'number' ? +v : v);
                });
                r.appendChild(ctl);
            }
            var hint = hintOf(p.key);
            if (hint) r.appendChild(el('p', 'os-hint', hint));
            host.appendChild(r);
            painters.push(function () {
                var v = values[p.key];
                out.textContent = format(p, v);
                var def = isDefault(p, v);
                reset.hidden = def;
                reset.setAttribute('aria-label', tx('organ_setup.ripristina', { value: format(p, p['default']) }));
                reset.title = reset.getAttribute('aria-label');
                r.classList.toggle('is-changed', !def);
                r.classList.toggle('is-pending', !!(status && status.pending.indexOf(p.key) >= 0));
                if (p.kind === 'num') {
                    if (!dragging[p.key]) ctl.value = String(toPos(p, v));
                    var pct = toPos(p, v) / sliderMax(p) * 100;
                    ctl.style.setProperty('--os-fill', pct + '%');
                    ctl.setAttribute('aria-valuetext', format(p, v));
                } else if (p.kind === 'switch') {
                    ctl.setAttribute('aria-checked', v ? 'true' : 'false');
                    ctl.textContent = v ? tx('organ_setup.si') : tx('organ_setup.no');
                } else if (ctl.tagName === 'SELECT') {
                    ctl.value = String(v);
                } else {
                    Array.prototype.forEach.call(ctl.children, function (b) {
                        b.setAttribute('aria-checked', b.getAttribute('data-value') === String(v) ? 'true' : 'false');
                    });
                }
            });
        }

        function presetBar(host, group) {
            var names = data.presets[group];
            if (!names) return;
            var bar = el('div', 'os-presets');
            bar.appendChild(el('span', 'os-presets-title', tx('organ_setup.scorciatoie')));
            names.forEach(function (n) {
                var b = button('os-chip os-preset', tx(PRESET_KEYS[n] || n), function () { post({ preset: { group: group, name: n } }); });
                bar.appendChild(b);
            });
            host.appendChild(bar);
        }

        function card(host, group, extra) {
            var c = el('section', 'os-card os-card-' + group);
            var keys = GROUP_KEYS[group] || [group, null];
            var h = el('h3', 'os-card-title', tx(keys[0]));
            c.appendChild(h);
            if (keys[1]) c.appendChild(el('p', 'os-card-hint', tx(keys[1])));
            if (extra) extra(c);
            presetBar(c, group);
            data.params.filter(function (p) { return p.group === group && p.section === section; }).forEach(function (p) { row(c, p); });
            host.appendChild(c);
            return c;
        }

        /* ── disegni ── */
        function waveIcon(name) {
            var svg = svgEl(d, 'svg', { viewBox: '0 0 48 24', 'class': 'os-wave-icon', 'aria-hidden': 'true' });
            var pts = waveShape((data.waves || {})[name] || {}, 49).map(function (y, i) { return i + ',' + (12 - y * 9).toFixed(2); });
            svgEl(d, 'polyline', { points: pts.join(' ') }, svg);
            return svg;
        }

        // Leslie: due finestre del mobile, tromba e tamburo visti dall'alto, che girano con le rampe vere.
        var sim = null;
        function leslieHero(host) {
            var c = el('section', 'os-card os-hero');
            var art = svgEl(d, 'svg', { viewBox: '0 0 200 260', 'class': 'os-leslie', role: 'img', 'aria-label': tx('organ_setup.anteprima') });
            var defs = svgEl(d, 'defs', {}, art);
            var wood = svgEl(d, 'linearGradient', { id: 'os-wood', x1: 0, y1: 0, x2: 1, y2: 1 }, defs);
            svgEl(d, 'stop', { offset: '0', 'stop-color': '#6b4122' }, wood);
            svgEl(d, 'stop', { offset: '1', 'stop-color': '#2c180a' }, wood);
            var glow = svgEl(d, 'radialGradient', { id: 'os-glow' }, defs);
            svgEl(d, 'stop', { offset: '0', 'stop-color': '#f3b866', 'stop-opacity': '0.55' }, glow);
            svgEl(d, 'stop', { offset: '1', 'stop-color': '#f3b866', 'stop-opacity': '0' }, glow);
            svgEl(d, 'rect', { x: 4, y: 4, width: 192, height: 252, rx: 16, fill: 'url(#os-wood)', stroke: '#1a0e05', 'stroke-width': 2 }, art);
            for (var i = 0; i < 3; i++) svgEl(d, 'line', { x1: 24, x2: 176, y1: 126 + i * 4, y2: 126 + i * 4, 'class': 'os-louver' }, art);
            function windowAt(cy, h) {
                svgEl(d, 'rect', { x: 16, y: cy - h / 2, width: 168, height: h, rx: 10, 'class': 'os-window' }, art);
                var blur = svgEl(d, 'circle', { cx: 100, cy: cy, r: h / 2 - 8, fill: 'url(#os-glow)', opacity: 0 }, art);
                var rot = svgEl(d, 'g', { 'class': 'os-rotor' }, art);
                return { blur: blur, rot: rot, cy: cy };
            }
            var hornW = windowAt(66, 112), drumW = windowAt(194, 112);
            // tromba: una bocca vera e una finta, mozzo al centro
            svgEl(d, 'path', { d: 'M100,62 L148,48 Q156,66 148,84 L100,70 Z', 'class': 'os-horn' }, hornW.rot);
            svgEl(d, 'path', { d: 'M100,62 L52,48 Q44,66 52,84 L100,70 Z', 'class': 'os-horn os-horn-dummy' }, hornW.rot);
            svgEl(d, 'circle', { cx: 100, cy: 66, r: 9, 'class': 'os-hub' }, hornW.rot);
            // tamburo: cilindro con l'apertura a cucchiaio
            svgEl(d, 'circle', { cx: 100, cy: 194, r: 44, 'class': 'os-drum' }, drumW.rot);
            svgEl(d, 'path', { d: 'M100,194 L100,150 A44,44 0 0 1 138,172 Z', 'class': 'os-scoop' }, drumW.rot);
            svgEl(d, 'circle', { cx: 100, cy: 194, r: 7, 'class': 'os-hub' }, drumW.rot);
            c.appendChild(art);

            var side = el('div', 'os-hero-side');
            var seg = el('div', 'os-speed');
            seg.setAttribute('role', 'radiogroup');
            seg.setAttribute('aria-label', tx('organ.leslie'));
            [[0, 'organ.lento', 'fa-angle-right'], [1, 'organ.fermo', 'fa-stop'], [2, 'organ.veloce', 'fa-angle-double-right']].forEach(function (s) {
                var b = button('os-speed-btn', '', function () { setLeslie(s[0]); });
                b.setAttribute('role', 'radio');
                b.setAttribute('data-value', String(s[0]));
                b.appendChild(icon(s[2]));
                b.appendChild(el('span', '', tx(s[1])));
                seg.appendChild(b);
            });
            side.appendChild(seg);
            function meter(labelKey, cls) {
                var m = el('div', 'os-meter ' + cls);
                var top = el('div', 'os-meter-top');
                top.appendChild(el('span', 'os-meter-name', tx(labelKey)));
                var val = el('span', 'os-meter-val');
                top.appendChild(val);
                m.appendChild(top);
                var bar = el('div', 'os-meter-bar'), fill = el('div', 'os-meter-fill');
                bar.appendChild(fill);
                m.appendChild(bar);
                side.appendChild(m);
                return { val: val, fill: fill };
            }
            var mh = meter('organ_setup.tromba', 'os-meter-horn'), md = meter('organ_setup.tamburo', 'os-meter-drum');
            side.appendChild(el('p', 'os-card-hint', tx('organ_setup.anteprima')));
            c.appendChild(side);
            host.appendChild(c);

            sim = { horn: { rpm: values['whirl.horn.slowrpm'], angle: 0 }, drum: { rpm: values['whirl.drum.slowrpm'], angle: 0 },
                last: 0, hornW: hornW, drumW: drumW, mh: mh, md: md };
            var reduce = root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches;
            sim.draw = function (dt) {
                var v = values, tg = leslieTargets(organ ? organ.leslie : 0, v);
                [['horn', 'whirl.horn.acceleration', 'whirl.horn.deceleration', 'whirl.horn.brakepos'],
                    ['drum', 'whirl.drum.acceleration', 'whirl.drum.deceleration', 'whirl.drum.brakepos']].forEach(function (k) {
                    var r = sim[k[0]];
                    r.rpm = stepRotor(r.rpm, tg[k[0]], v[k[1]], v[k[2]], dt);
                    var brake = v[k[3]];
                    if (tg[k[0]] === 0 && brake > 0 && r.rpm < 3) {            // freno: si ferma nella sua posizione
                        var want = brake * 360, diff = ((want - r.angle) % 360 + 540) % 360 - 180;
                        r.angle += diff * Math.min(1, dt * 3);
                    } else if (!reduce) {
                        r.angle = (r.angle + r.rpm / 60 * 360 * dt * 0.12) % 360;   // rallentati: si vedono girare
                    }
                });
                var w = [[sim.hornW, sim.horn, v['whirl.horn.fastrpm'], sim.mh], [sim.drumW, sim.drum, v['whirl.drum.fastrpm'], sim.md]];
                w.forEach(function (x) {
                    x[0].rot.setAttribute('transform', 'rotate(' + x[1].angle.toFixed(2) + ' 100 ' + x[0].cy + ')');
                    x[0].blur.setAttribute('opacity', (Math.min(1, x[1].rpm / x[2]) * 0.9).toFixed(3));
                    x[3].val.textContent = format({ unit: 'rpm', kind: 'num' }, Math.round(x[1].rpm));
                    x[3].fill.style.width = Math.min(100, x[1].rpm / x[2] * 100).toFixed(1) + '%';
                });
            };
            painters.push(function () {
                Array.prototype.forEach.call(seg.children, function (b) {
                    b.setAttribute('aria-checked', organ && String(organ.leslie) === b.getAttribute('data-value') ? 'true' : 'false');
                });
            });
        }
        function setLeslie(v) {
            if (!organ) return;
            organ.leslie = v;
            repaint();
            api.request('POST', '/api/organ', { part: opts.partId, changes: { leslie: v }, origin: me }).then(function (r) {
                if (!r.ok) fail(r);
            });
        }

        // Tempi di arrivo: due grafici (accelera, rallenta), curve di tromba e tamburo in % del cambio, pallino al 95%.
        function rampCharts(host) {
            var c = el('section', 'os-card os-ramps');
            c.appendChild(el('h3', 'os-card-title', tx('organ_setup.quanto')));
            var grid = el('div', 'os-ramp-grid');
            c.appendChild(grid);
            var summary = el('p', 'os-ramp-summary');
            c.appendChild(summary);
            var legend = el('p', 'os-ramp-legend');
            legend.appendChild(el('span', 'os-key os-key-horn', tx('organ_setup.tromba')));
            legend.appendChild(el('span', 'os-key os-key-drum', tx('organ_setup.tamburo')));
            c.appendChild(legend);
            host.appendChild(c);
            var W = 240, H = 120, L = 40, R = 8, T = 10, B = 22;
            function chart(titleKey, accel) {
                var box = el('figure', 'os-chart');
                box.appendChild(el('figcaption', 'os-chart-title', tx(titleKey)));
                var svg = svgEl(d, 'svg', { viewBox: '0 0 ' + W + ' ' + H, 'class': 'os-chart-svg', 'aria-hidden': 'true' });
                box.appendChild(svg);
                grid.appendChild(box);
                return function () {
                    while (svg.firstChild) svg.removeChild(svg.firstChild);
                    var th = values[accel ? 'whirl.horn.acceleration' : 'whirl.horn.deceleration'];
                    var td = values[accel ? 'whirl.drum.acceleration' : 'whirl.drum.deceleration'];
                    var span = Math.max(1, Math.max(settle(th), settle(td)) * 1.15);
                    var step = niceStep(span, 5);
                    function X(t) { return L + (W - L - R) * t / span; }
                    function Y(f) { return T + (H - T - B) * (accel ? 1 - f : f); }
                    for (var t = 0; t <= span + 1e-9; t += step) {
                        svgEl(d, 'line', { x1: X(t), x2: X(t), y1: T, y2: H - B, 'class': 'os-grid' }, svg);
                        svgEl(d, 'text', { x: X(t), y: H - 6, 'class': 'os-axis', 'text-anchor': 'middle' }, svg).textContent = trim(t, 2);
                    }
                    // in alto il Veloce, in basso il Lento, per entrambi i grafici
                    svgEl(d, 'text', { x: 3, y: T + 8, 'class': 'os-axis' }, svg).textContent = tx('organ.veloce');
                    svgEl(d, 'text', { x: 3, y: H - B, 'class': 'os-axis' }, svg).textContent = tx('organ.lento');
                    var y95 = Y(0.95);
                    svgEl(d, 'line', { x1: L, x2: W - R, y1: y95, y2: y95, 'class': 'os-grid os-grid-95' }, svg);
                    [[th, 'os-line-horn'], [td, 'os-line-drum']].forEach(function (k) {
                        var pts = [];
                        for (var i = 0; i <= 80; i++) {
                            var tt = span * i / 80;
                            pts.push(X(tt).toFixed(1) + ',' + Y(1 - Math.exp(-tt / k[0])).toFixed(1));
                        }
                        svgEl(d, 'polyline', { points: pts.join(' '), 'class': 'os-line ' + k[1] }, svg);
                        svgEl(d, 'circle', { cx: X(settle(k[0])), cy: y95, r: 4, 'class': 'os-dot ' + k[1] }, svg);
                    });
                };
            }
            var up = chart('organ_setup.accelera', true), down = chart('organ_setup.rallenta', false);
            painters.push(function () {
                up();
                down();
                summary.textContent = tx('organ_setup.riassunto', {
                    ha: seconds(settle(values['whirl.horn.acceleration'])), hd: seconds(settle(values['whirl.horn.deceleration'])),
                    da: seconds(settle(values['whirl.drum.acceleration'])), dd: seconds(settle(values['whirl.drum.deceleration']))
                });
            });
        }

        function eqChart(c) {
            var W = 300, H = 110, svg = svgEl(d, 'svg', { viewBox: '0 0 ' + W + ' ' + H, 'class': 'os-chart-svg os-eq', 'aria-hidden': 'true' });
            var fig = el('figure', 'os-chart');
            fig.appendChild(svg);
            c.appendChild(fig);
            painters.push(function () {
                while (svg.firstChild) svg.removeChild(svg.firstChild);
                var free = values['osc.eq.macro'] === 'chspline', pts = [], ys = [], i;
                for (i = 0; i <= 60; i++) ys.push(eqAt(values, i / 60));
                var hi = Math.max(2, Math.max.apply(null, ys)), lo = Math.min(0, Math.min.apply(null, ys));
                function Y(y) { return 8 + (H - 30) * (hi - y) / (hi - lo); }
                svgEl(d, 'line', { x1: 0, x2: W, y1: Y(1), y2: Y(1), 'class': 'os-grid os-grid-95' }, svg);
                for (i = 0; i <= 60; i++) pts.push((i / 60 * W).toFixed(1) + ',' + Y(ys[i]).toFixed(1));
                svgEl(d, 'polygon', { points: '0,' + Y(lo) + ' ' + pts.join(' ') + ' ' + W + ',' + Y(lo), 'class': 'os-area' + (free ? '' : ' is-off') }, svg);
                svgEl(d, 'polyline', { points: pts.join(' '), 'class': 'os-line os-line-horn' + (free ? '' : ' is-off') }, svg);
                svgEl(d, 'text', { x: 2, y: H - 6, 'class': 'os-axis' }, svg).textContent = tx('organ_setup.gravi');
                svgEl(d, 'text', { x: W - 2, y: H - 6, 'class': 'os-axis', 'text-anchor': 'end' }, svg).textContent = tx('organ_setup.acuti');
            });
        }

        // Percussione: dal volume di partenza a -60 dB nel tempo di decadimento (tonegen.c), in dB e quindi rette.
        function percChart(c) {
            var W = 300, H = 120, L = 34, B = 20, svg = svgEl(d, 'svg', { viewBox: '0 0 ' + W + ' ' + H, 'class': 'os-chart-svg', 'aria-hidden': 'true' });
            var fig = el('figure', 'os-chart');
            fig.appendChild(svg);
            var legend = el('p', 'os-ramp-legend');
            legend.appendChild(el('span', 'os-key os-key-horn', labelOf('osc.perc.fast')));
            legend.appendChild(el('span', 'os-key os-key-drum', labelOf('osc.perc.slow')));
            legend.appendChild(el('span', 'os-key os-key-soft', labelOf('osc.perc.soft')));
            fig.appendChild(legend);
            c.appendChild(fig);
            painters.push(function () {
                while (svg.firstChild) svg.removeChild(svg.firstChild);
                var span = Math.max(values['osc.perc.fast'], values['osc.perc.slow']) * 1.1, step = niceStep(span, 6);
                function X(t) { return L + (W - L - 6) * t / span; }
                function Y(db) { return 8 + (H - 8 - B) * (-db / 60); }
                for (var t = 0; t <= span + 1e-9; t += step) {
                    svgEl(d, 'line', { x1: X(t), x2: X(t), y1: 8, y2: H - B, 'class': 'os-grid' }, svg);
                    svgEl(d, 'text', { x: X(t), y: H - 5, 'class': 'os-axis', 'text-anchor': 'middle' }, svg).textContent = trim(t, 1);
                }
                [0, -20, -40, -60].forEach(function (db) {
                    svgEl(d, 'text', { x: L - 4, y: Y(db) + 3, 'class': 'os-axis', 'text-anchor': 'end' }, svg).textContent = db + ' dB';
                });
                var n = values['osc.perc.normal'] > 0 ? dB(values['osc.perc.normal']) : -60;
                var s = values['osc.perc.soft'] > 0 ? dB(values['osc.perc.soft']) : -60;
                [[values['osc.perc.fast'], n, 'os-line-horn'], [values['osc.perc.slow'], n, 'os-line-drum'],
                    [values['osc.perc.fast'], s, 'os-line-soft'], [values['osc.perc.slow'], s, 'os-line-soft']].forEach(function (k) {
                    svgEl(d, 'line', { x1: X(0), y1: Y(Math.min(0, k[1])), x2: X(k[0]), y2: Y(-60), 'class': 'os-line ' + k[2] }, svg);
                });
            });
        }

        function tuningHero(c) {
            var big = el('div', 'os-bignum');
            c.appendChild(big);
            painters.push(function () {
                big.textContent = '';
                big.appendChild(el('span', 'os-bignum-label', tx('organ_setup.la')));
                big.appendChild(el('span', 'os-bignum-value', format(byKey('osc.tuning'), values['osc.tuning'])));
            });
        }

        /* ── pagine ── */
        function drawPage() {
            painters = [paintBanner];
            sim = null;
            page.textContent = '';
            drawTabs();
            page.appendChild(legend);
            var cols = el('div', 'os-cols');
            var single = data.params.filter(function (p) { return p.section === section; })
                .map(function (p) { return p.group; }).filter(function (g, i, a) { return a.indexOf(g) === i; }).length === 1;
            cols.classList.toggle('is-single', single && section !== 'leslie');
            if (section === 'leslie') {
                var top = el('div', 'os-hero-row');
                leslieHero(top);
                rampCharts(top);
                page.appendChild(top);
                page.appendChild(cols);
                ['ramps', 'speed', 'brake', 'horn_tone', 'drum_tone', 'cabinet'].forEach(function (g) { card(cols, g); });
            } else {
                page.appendChild(cols);
                var groups = [];
                data.params.forEach(function (p) { if (p.section === section && groups.indexOf(p.group) < 0) groups.push(p.group); });
                groups.forEach(function (g) {
                    card(cols, g, g === 'eq' ? eqChart : g === 'perc' ? percChart : g === 'tuning' ? tuningHero : null);
                });
            }
            var foot = el('div', 'os-foot');
            foot.appendChild(button('os-reset-all', tx('organ_setup.ripristina_sezione', { name: tx(SECTION_KEYS[section]) }), function () {
                post({ reset: section });
            }));
            page.appendChild(foot);
            repaint();
            kick();
        }

        /* ── animazione: una sola rAF, solo a pannello aperto ── */
        function frame(ts) {
            raf = 0;
            if (dead || panel.hidden) { if (panel.hidden) destroy(); return; }
            if (sim) {
                var dt = sim.last ? Math.min(0.1, (ts - sim.last) / 1000) : 0;
                sim.last = ts;
                sim.draw(dt);
            }
            if (restart && restart.phase !== 'done' && restart.phase !== 'failed') paintBanner();
            if (sim || (restart && restart.phase !== 'done' && restart.phase !== 'failed')) kick();
        }
        function kick() {
            if (!raf && !dead && root.requestAnimationFrame) raf = root.requestAnimationFrame(frame);
        }

        /* ── eventi del server ── */
        var inst = {
            onSetup: function (m) {
                if (!values || !m) return;
                if (m.origin !== me && m.values) {
                    Object.keys(m.values).forEach(function (k) { if (!dragging[k]) values[k] = m.values[k]; });
                }
                applyStatus(m);
                drawTabs();
            },
            onRestart: function (m) {
                if (!m) return;
                restart = { phase: m.phase, t0: restart ? restart.t0 : now(), seconds: m.seconds, message: m.message };
                if (m.phase === 'done' || m.phase === 'failed') load(false);
                if (m.phase === 'done') opts.say(tx('organ_setup.ph_done', { s: num(m.seconds || 0, 1) }), 'ok');
                repaint();
                kick();
            },
            onOrgan: function (m) {
                if (organ && m && m.values && 'leslie' in m.values) { organ.leslie = m.values.leslie; repaint(); }
            },
            destroy: destroy
        };
        function destroy() {
            if (dead) return;
            flush();
            dead = true;
            if (raf && root.cancelAnimationFrame) root.cancelAnimationFrame(raf);
            raf = 0;
            clearTimeout(outTimer);
            if (active === inst) active = null;
        }
        active = inst;
        if (!subscribed && api.on) {
            subscribed = true;
            api.on('organ_setup', function (m) { if (active) active.onSetup(m); });
            api.on('organ_restart', function (m) { if (active) active.onRestart(m); });
            api.on('organ_changed', function (m) { if (active) active.onOrgan(m); });
        }

        function load(first) {
            Promise.all([api.request('GET', '/api/organ/setup'), api.request('GET', '/api/organ')]).then(function (rs) {
                if (dead) return;
                var r = rs[0];
                if (!r.ok || !r.body || !r.body.params) { fail(r); return; }
                data = r.body;
                values = r.body.values;
                organ = rs[1].ok && rs[1].body ? rs[1].body.values : null;
                applyStatus(r.body);
                if (first || !page.querySelector('.os-cols')) drawPage();
                else { drawTabs(); repaint(); }
            });
        }
        load(true);
        if (MS.shell && MS.shell.openPanel) MS.shell.openPanel('organ');
        else panel.hidden = false;
        return true;
    }

    return {
        open: open, rampAt: rampAt, settle: settle, stepRotor: stepRotor, leslieTargets: leslieTargets,
        scaleOf: scaleOf, sliderMax: sliderMax, toPos: toPos, fromPos: fromPos, format: format, isDefault: isDefault,
        eqAt: eqAt, waveShape: waveShape, niceStep: niceStep, sectionsPending: sectionsPending, labelOf: labelOf
    };
});
