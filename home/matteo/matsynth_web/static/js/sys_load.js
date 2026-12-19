/* MatSynth - sys_load.js
 * Carico del Pi nella barra alta: tre barrette (CPU, memoria, DSP di JACK) e un numero; un tocco apre il dettaglio
 * (ogni core, MB, temperatura, xrun). I valori arrivano col giro dei misuratori (api.sysWatch), ogni quanti secondi dice
 * Impostazioni > Audio e hardware > Carico del Pi; spento, l'indicatore sparisce e il Pi non legge e non manda niente.
 * Si disegna solo all'arrivo di un dato (nessuna animazione continua) e smette di ascoltare a scheda nascosta. */
(function (root) {
    'use strict';
    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    var XRUN_HOLD_MS = 10000;          // un xrun nuovo tiene l'indicatore rosso per 10 s

    function num(v) { return typeof v === 'number' && isFinite(v) ? v : null; }
    function coreMax(v) {
        var c = v && Array.isArray(v.cores) ? v.cores.filter(function (x) { return num(x) !== null; }) : [];
        return c.length ? Math.max.apply(null, c) : null;
    }

    // Tono complessivo: 'bad' (rosso), 'warn' (ambra) o 'ok'. L'audio soffre prima per il DSP di JACK e per un core
    // pieno (il motore gira su uno solo) che per la media della CPU.
    function tone(v, xrunRecent) {
        if (!v) return 'off';
        var dsp = num(v.dsp), cpu = num(v.cpu), mem = num(v.mem), temp = num(v.temp), core = coreMax(v);
        if (xrunRecent || dsp >= 80 || core >= 95 || mem >= 90 || temp >= 80) return 'bad';
        if (dsp >= 60 || core >= 85 || cpu >= 70 || mem >= 80 || temp >= 70) return 'warn';
        return 'ok';
    }

    function pct(v) { return num(v) === null ? '–' : Math.round(v) + '%'; }
    function frac(v) { return num(v) === null ? 0 : Math.max(0, Math.min(1, v / 100)); }

    var MS = root.MatSynth || {};
    var btn = null, pop = null, els = {}, cfg = null, stopWatch = null, last = null, x0 = null, xrunAt = 0;

    function $(id) { return root.document.getElementById(id); }
    function el(tag, cls, parent, text) {
        var e = root.document.createElement(tag);
        if (cls) e.className = cls;
        if (text) e.textContent = text;
        if (parent) parent.appendChild(e);
        return e;
    }

    function paint() {
        var v = last;
        if (v && num(v.xruns) !== null) {
            if (x0 === null || v.xruns < x0) x0 = v.xruns;            // matfx riavviato: il contatore riparte
            if (v.xruns > (els.xSeen === undefined ? x0 : els.xSeen)) xrunAt = Date.now();
            els.xSeen = v.xruns;
        }
        var recent = Date.now() - xrunAt < XRUN_HOLD_MS;
        var t = tone(v, recent);
        btn.setAttribute('data-tone', t);
        btn.style.setProperty('--cpu', frac(v && v.cpu).toFixed(3));
        btn.style.setProperty('--mem', frac(v && v.mem).toFixed(3));
        btn.style.setProperty('--dsp', frac(v && v.dsp).toFixed(3));
        var main = v ? (num(v.dsp) !== null ? v.dsp : v.cpu) : null;
        els.num.textContent = pct(main);
        var label = v ? tx('sys.etichetta', { cpu: pct(v.cpu), mem: pct(v.mem), dsp: pct(v.dsp) }) : tx('sys.in_attesa');
        btn.setAttribute('aria-label', label);
        btn.title = label;
        if (pop && !pop.hidden) paintPop(v, recent);
    }

    function row(key, value, fill, warn) {
        var r = el('div', 'sl-row', els.rows);
        el('span', 'sl-k', r, tx(key));
        var bar = el('span', 'sl-bar', r);
        el('span', 'sl-fill', bar).style.setProperty('--v', (fill || 0).toFixed(3));
        var val = el('span', 'sl-v', r, value);
        if (warn) r.setAttribute('data-tone', warn);
        return val;
    }

    function paintPop(v, recent) {
        els.rows.textContent = '';
        els.cores.textContent = '';
        if (!v) { el('p', 'sl-note', els.rows, tx('sys.in_attesa')); return; }
        row('sys.cpu', pct(v.cpu), frac(v.cpu), v.cpu >= 70 ? 'warn' : '');
        row('sys.jack', num(v.dsp) === null ? tx('sys.non_disponibile') : pct(v.dsp), frac(v.dsp),
            v.dsp >= 80 ? 'bad' : v.dsp >= 60 ? 'warn' : '');
        row('sys.memoria', num(v.mem_mb) === null ? pct(v.mem) : tx('sys.mb', { used: v.mem_mb, total: v.mem_total_mb }), frac(v.mem),
            v.mem >= 90 ? 'bad' : v.mem >= 80 ? 'warn' : '');
        if (num(v.temp) !== null) row('sys.temperatura', Math.round(v.temp) + ' °C', frac((v.temp - 30) * 100 / 55),
            v.temp >= 80 ? 'bad' : v.temp >= 70 ? 'warn' : '');
        (Array.isArray(v.cores) ? v.cores : []).forEach(function (c, i) {
            var b = el('span', 'sl-core', els.cores);
            b.style.setProperty('--v', frac(c).toFixed(3));
            if (c >= 95) b.setAttribute('data-tone', 'bad'); else if (c >= 85) b.setAttribute('data-tone', 'warn');
            b.title = tx('sys.core', { n: i + 1, v: pct(c) });
            el('i', '', b);
            el('small', '', b, String(i + 1));
        });
        els.coresWrap.hidden = !els.cores.children.length;
        var xr = num(v.xruns) === null ? null : v.xruns - (x0 === null ? v.xruns : x0);
        els.xrun.textContent = xr === null ? tx('sys.xrun_nd') : tx('sys.xrun', { n: xr });
        els.xrun.setAttribute('data-tone', recent ? 'bad' : xr ? 'warn' : 'ok');
        els.every.textContent = cfg ? tx('sys.ogni', { s: cfg.every }) : '';
    }

    function place() {
        var r = btn.getBoundingClientRect(), w = pop.offsetWidth;
        pop.style.top = Math.round(r.bottom + 8) + 'px';
        pop.style.left = Math.round(Math.max(10, Math.min(root.innerWidth - w - 10, r.right - w))) + 'px';
    }
    function openPop(open) {
        pop.hidden = !open;
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        if (open) { paintPop(last, Date.now() - xrunAt < XRUN_HOLD_MS); place(); }
    }

    // Ascolta solo se acceso e con la scheda visibile: altrimenti il Pi non legge niente.
    function sync() {
        var want = !!(cfg && cfg.on && !root.document.hidden && MS.api && MS.api.sysWatch);
        if (want && !stopWatch) stopWatch = MS.api.sysWatch(function (v) { last = v; paint(); });
        else if (!want && stopWatch) { stopWatch(); stopWatch = null; }
        btn.hidden = !(cfg && cfg.on);
        if (btn.hidden && !pop.hidden) openPop(false);
    }

    function setCfg(c) {
        if (!c || typeof c.on !== 'boolean') return;
        var changed = !cfg || cfg.every !== c.every;
        cfg = { on: c.on, every: c.every };
        if (!cfg.on) { last = null; paint(); }
        sync();
        if (changed && pop && !pop.hidden) paintPop(last, false);
    }

    function init() {
        MS = root.MatSynth || {};
        btn = $('ms-sys'); pop = $('ms-syspop');
        if (!btn || !pop || !MS.api) return;
        els.num = btn.querySelector('.ms-sys-num');
        els.rows = $('sl-rows'); els.cores = $('sl-cores'); els.coresWrap = $('sl-cores-wrap');
        els.xrun = $('sl-xrun'); els.every = $('sl-every');
        paint();
        btn.addEventListener('click', function () { openPop(pop.hidden); });
        $('sl-settings').addEventListener('click', function () {
            openPop(false);
            if (MS.shell && MS.shell.openPanel) MS.shell.openPanel('settings', 'audio');
        });
        root.document.addEventListener('pointerdown', function (e) {
            if (!pop.hidden && !pop.contains(e.target) && !btn.contains(e.target)) openPop(false);
        });
        root.document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && !pop.hidden) { openPop(false); btn.focus(); }
        });
        root.addEventListener('resize', function () { if (!pop.hidden) place(); });
        root.document.addEventListener('visibilitychange', sync);
        MS.api.on('sys_monitor', setCfg);
        MS.api.request('GET', '/api/sys_monitor').then(function (r) { if (r.ok && r.body) setCfg(r.body); });
    }

    var api = { tone: tone, coreMax: coreMax, init: init };
    if (typeof module === 'object' && module.exports) module.exports = api;
    else {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.sysLoad = api;
        if (root.document.readyState === 'loading') root.document.addEventListener('DOMContentLoaded', init); else init();
    }
})(typeof window === 'object' ? window : this);
