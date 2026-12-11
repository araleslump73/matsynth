/* MatSynth - mug73_embed.js
 * Gira DENTRO la pagina di Mug-73 incorporata in Suona (/mug73/panel?embed=1, iframe creato da live.js), dopo lo
 * script della pagina e dopo remote.js. Usa i globali della pagina: MODS, MODS2, FXMODS, MODEL, S, fit,
 * applySettings, saveSettings (se mancano non fa nulla: si vede la pagina intera).
 *  - linguette: mostra solo i moduli del gruppo scelto (Oscillatori, Filtro e inviluppi, Effetti, Arpeggiatore);
 *  - scala adatta al dito: "Scala manuale" al 100% con manopole grandi, i moduli vanno a capo e il pannello si
 *    allunga verso il basso (si scorre la pagina di Suona, non l'iframe). Queste impostazioni restano in memoria:
 *    il pannello a tutto schermo tiene le sue (localStorage 'ladder72.settings');
 *  - pinch a due dita: cambia la scala del solo pannello (60-200%, ricordata in localStorage 'matsynth.mug73.scale');
 *    durante il gesto le manopole non si muovono e lo zoom del browser resta spento sul pannello;
 *  - messaggi col genitore (stessa origine):
 *      in   {mug73Tab: 'osc'|'filter'|'fx'|'arp'}   linguetta
 *           {mug73View: px}                          altezza utile della vista (sceglie la disposizione dei moduli)
 *      out  {mug73Height: px}                        altezza del contenuto, per l'iframe
 *           {mug73Saved: true}                       preset salvato nei tuoi (l'elenco dei suoni si rilegge)
 *  - MIDI learn guidato da MatSynth (cc_learn.js in live.js; la tastiera e' collegata al Pi, non al browser):
 *      in   {mug73Learn: {on, map, waiting, sel}}    stato: contorni e CC sui comandi, display "MIDI LEARN"
 *      out  {mug73LearnSel: id, name, sw}            comando toccato col learn acceso
 *           {mug73LearnOn: bool}                     Esc nella pagina
 *           {mug73LearnHello: true}                  pagina pronta: rimandami lo stato */
(function (root, factory) {
    'use strict';
    var mod = factory();
    if (typeof module === 'object' && module.exports) module.exports = mod;
    else if (root && root.document) mod.start(root);
})(typeof window !== 'undefined' ? window : this, function () {
    'use strict';

    /* ══════════════════ Parte pura ══════════════════ */

    var TABS = ['osc', 'filter', 'fx', 'arp'];
    // Moduli conosciuti; un modulo nuovo della pagina va negli effetti se e' in FXMODS, altrimenti negli oscillatori.
    var KNOWN = {
        'CONTROLLERS': 'osc', 'LFO': 'osc', 'OSCILLATORS': 'osc', 'MIXER': 'osc', 'VOICING': 'osc',
        'FILTER': 'filter', 'FILTER CONTOUR': 'filter', 'LOUDNESS': 'filter', 'OUTPUT': 'filter',
        'ARPEGGIATOR': 'arp'
    };
    var KNOB_BIG = 54, KNOB_SMALL = 44, NARROW_PX = 700;
    var SCALE_MIN = 60, SCALE_MAX = 200, SCALE_KEY = 'matsynth.mug73.scale';

    function normTab(t) { return TABS.indexOf(t) >= 0 ? t : 'osc'; }
    function tabOf(title, inFx) { return KNOWN[title] || (inFx ? 'fx' : 'osc'); }
    // {titolo: linguetta} per tutti i moduli della pagina
    function groups(mods, mods2, fxmods) {
        var out = {};
        [].concat(mods || [], mods2 || []).forEach(function (m) { out[m.t] = tabOf(m.t, false); });
        (fxmods || []).forEach(function (m) { out[m.t] = tabOf(m.t, true); });
        return out;
    }
    function knobFor(width) { return width >= NARROW_PX ? KNOB_BIG : KNOB_SMALL; }
    function clampScale(v) {
        v = Math.round((+v || 100) / 5) * 5;
        return Math.min(SCALE_MAX, Math.max(SCALE_MIN, v));
    }
    // scala (in %) dopo un pinch: quella di partenza per il rapporto tra le distanze delle dita
    function pinchScale(start, d0, d) { return d0 > 0 && d > 0 ? clampScale(start * d / d0) : clampScale(start); }

    // {"cc": {target, mode}} (MatSynth) -> {cc: target} (midiMap della pagina)
    function pageMap(map) {
        var out = {};
        Object.keys(map || {}).forEach(function (cc) { if (map[cc] && typeof map[cc].target === 'string') out[cc] = map[cc].target; });
        return out;
    }

    var LEARN_CSS = '.learning .synth .ccl-ok{outline:1px dashed rgba(240,164,58,.45);outline-offset:3px;border-radius:8px}' +
        '.learning .synth .mapped{outline:1px solid rgba(240,164,58,.85)!important}' +
        '.learning .synth [data-ccl]{position:relative}' +
        '.learning .synth [data-ccl]::after{content:"CC " attr(data-ccl);position:absolute;top:-9px;right:-9px;z-index:5;padding:1px 6px;' +
        'border-radius:999px;font:800 10px/1.4 ui-monospace,Menlo,monospace;color:#1a1108;background:#f0a43a;pointer-events:none;' +
        'box-shadow:0 0 0 1px rgba(0,0,0,.6),0 0 10px rgba(240,164,58,.8)}' +
        '.learning .learn-sel{box-shadow:0 0 0 5px rgba(240,164,58,.22),0 0 22px rgba(240,164,58,.55)}' +
        '.learning .ccl-waiting{animation:ccl-pulse 1.1s ease-in-out infinite}.ccl-flash{animation:ccl-flash .9s ease-out}' +
        '@keyframes ccl-pulse{50%{box-shadow:0 0 0 9px rgba(240,164,58,.08),0 0 30px rgba(240,164,58,.75)}}' +
        '@keyframes ccl-flash{0%{box-shadow:0 0 0 0 rgba(240,164,58,.9),0 0 30px #f0a43a}100%{box-shadow:0 0 0 16px transparent}}' +
        '@media (prefers-reduced-motion:reduce){.learning .ccl-waiting,.ccl-flash{animation:none}}';

    /* ══════════════════ Dentro la pagina ══════════════════ */

    function start(win) {
        var doc = win.document;
        function boot() {
            /* global MODS, MODS2, FXMODS, MODEL, S */
            if (typeof MODEL === 'undefined' || typeof S === 'undefined' || typeof MODS === 'undefined' ||
                typeof win.fit !== 'function') return;
            var map = groups(MODS, typeof MODS2 !== 'undefined' ? MODS2 : [], typeof FXMODS !== 'undefined' ? FXMODS : []);
            var q = new win.URLSearchParams(win.location.search);
            var tab = normTab(q.get('tab'));
            var viewH = +q.get('vh') || 700;
            var origin = win.location.origin;
            var parent = win.parent !== win ? win.parent : null;
            function post(msg) { if (parent) parent.postMessage(msg, origin); }

            // la disposizione dei moduli si sceglie su un'altezza che non dipende da quella dell'iframe
            // (l'iframe prende l'altezza del contenuto: niente rincorse tra le due)
            function pinHeight() { try { win.innerHeight = viewH; } catch (e) { /* resta quella vera */ } }
            pinHeight();

            win.saveSettings = function () {};
            var stored = null;
            try { stored = win.localStorage.getItem(SCALE_KEY); } catch (e) { /* storage bloccato: 100% */ }
            S.fit = 'manual'; S.scale = clampScale(stored || 100); S.sw = 'l'; S.knob = knobFor(doc.documentElement.clientWidth);
            S.fx = true; S.seq = false; S.kbd = false; S.help = false;

            function applyTab() {
                Object.keys(map).forEach(function (t) { if (MODEL[t]) MODEL[t].hidden = map[t] !== tab; });
            }
            var lastH = 0;
            function report() {
                var fb = doc.getElementById('fitbox');
                if (!fb) return;
                var h = Math.ceil(fb.offsetTop + fb.offsetHeight + 4);
                if (h !== lastH) { lastH = h; post({ mug73Height: h }); }
            }
            var origFit = win.fit;
            win.fit = function () {
                applyTab();
                var r = origFit.apply(this, arguments);
                report();
                return r;
            };
            var origFetch = win.fetch;
            if (typeof origFetch === 'function') {
                win.fetch = function (url, opts) {
                    var p = origFetch.apply(this, arguments);
                    if (opts && opts.method === 'PUT' && /\/user$/.test(String(url))) {
                        p.then(function (r) { if (r && r.ok) post({ mug73Saved: true }); }, function () {});
                    }
                    return p;
                };
            }
            win.addEventListener('message', function (e) {
                if (e.origin !== origin || !e.data || typeof e.data !== 'object') return;
                var redo = false;
                if (typeof e.data.mug73Tab === 'string' && normTab(e.data.mug73Tab) !== tab) { tab = normTab(e.data.mug73Tab); redo = true; }
                if (typeof e.data.mug73View === 'number' && e.data.mug73View > 200 && Math.abs(e.data.mug73View - viewH) > 40) {
                    viewH = Math.round(e.data.mug73View); pinHeight(); redo = true;
                }
                if (redo) win.fit();
            });
            // Pinch: due dita sul pannello. Durante il gesto si ingrandisce subito (solo transform), alla fine la pagina
            // ridispone i moduli alla scala nuova. Le dita non arrivano alle manopole: il secondo dito non ne prende una
            // e i movimenti si fermano qui.
            function setupPinch() {
                doc.documentElement.style.touchAction = 'pan-x pan-y';   // niente zoom del browser sul pannello
                var touch = new Set(), pinch = null, raf = 0;
                function dist(t) { return Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY); }
                function synth() { return doc.querySelector('.synth'); }
                function preview() {
                    raf = 0;
                    var sy = synth(), fb = doc.getElementById('fitbox');
                    if (!pinch || !sy || !fb) return;
                    var r = pinch.scale / S.scale;
                    sy.style.transform = 'scale(' + (pinch.z0 * r) + ')';
                    post({ mug73Height: Math.ceil(fb.offsetTop + pinch.h0 * r + 4) });
                    lastH = 0;
                }
                function stopPtr(e) { if (pinch || (e.pointerType === 'touch' && touch.size > 1)) e.stopPropagation(); }
                win.addEventListener('pointerdown', function (e) {
                    if (e.pointerType !== 'touch') return;
                    touch.add(e.pointerId);
                    stopPtr(e);
                }, true);
                win.addEventListener('pointermove', stopPtr, true);
                ['pointerup', 'pointercancel'].forEach(function (n) {
                    win.addEventListener(n, function (e) { touch.delete(e.pointerId); }, true);
                });
                win.addEventListener('touchstart', function (e) {
                    if (e.touches.length !== 2) return;
                    var sy = synth(), fb = doc.getElementById('fitbox');
                    var m = sy && /scale\(([\d.]+)\)/.exec(sy.style.transform);
                    pinch = { d0: dist(e.touches), start: S.scale, scale: S.scale, z0: m ? +m[1] : S.scale / 100,
                        h0: fb ? fb.offsetHeight : 0 };
                    e.preventDefault();
                }, { capture: true, passive: false });
                win.addEventListener('touchmove', function (e) {
                    if (!pinch || e.touches.length < 2) return;
                    e.preventDefault();
                    pinch.scale = pinchScale(pinch.start, pinch.d0, dist(e.touches));
                    if (!raf) raf = win.requestAnimationFrame(preview);
                }, { capture: true, passive: false });
                function end(e) {
                    if (!pinch || e.touches.length >= 2) return;
                    var sc = pinch.scale;
                    pinch = null;
                    if (raf) { win.cancelAnimationFrame(raf); raf = 0; }
                    S.scale = sc;
                    try { win.localStorage.setItem(SCALE_KEY, String(sc)); } catch (err) { /* resta per questa volta */ }
                    win.fit();
                }
                win.addEventListener('touchend', end, true);
                win.addEventListener('touchcancel', end, true);
            }
            win.addEventListener('resize', function () {
                var k = knobFor(doc.documentElement.clientWidth);
                if (k !== S.knob) { S.knob = k; if (typeof win.applySettings === 'function') win.applySettings(); }
            });
            // MIDI learn: la pagina ne ha uno suo (contorni, scelta col clic, display), ma col MIDI del browser.
            // Qui lo stato arriva da MatSynth e il comando toccato torna a MatSynth, che lo impara dalla tastiera del Pi.
            function setupLearn() {
                /* global learn, midiMap, refreshMapped, targetOf, targetName, show, tr, P */
                if (typeof learn === 'undefined' || typeof midiMap === 'undefined' || typeof refreshMapped !== 'function' ||
                    typeof targetOf !== 'function' || typeof P === 'undefined' || typeof win.selectTarget !== 'function') return;
                var st = doc.createElement('style');
                st.textContent = LEARN_CSS;
                doc.head.appendChild(st);
                var origSelect = win.selectTarget, prev = null;
                function say(v) { if (typeof show === 'function') show('MIDI LEARN', v); }
                function nameOf(t) { return typeof targetName === 'function' ? targetName(t) : t; }
                function trx(v) { return typeof tr === 'function' ? tr(v) : v; }
                win.setLearn = function (on) { post({ mug73LearnOn: !!on }); };      // Esc
                win.selectTarget = function (t, el) {
                    // le frasi di say() sono chiavi del dizionario della pagina (le traduce lei, come le sue)
                    if (typeof t !== 'string' || t.charAt(0) === '@' || !P[t]) { say('questo controllo non \u00e8 assegnabile'); return; }
                    origSelect(t, el);
                    post({ mug73LearnSel: t, name: nameOf(t), sw: !!(P[t].opts && P[t].opts.length === 2) });
                };
                function apply(s) {
                    var m = pageMap(s.map), rev = {};
                    Object.keys(m).forEach(function (cc) { rev[m[cc]] = cc; });
                    midiMap = m;                                   // eslint-disable-line no-global-assign
                    var was = learn.on;
                    learn.on = !!s.on;
                    doc.body.classList.toggle('learning', learn.on);
                    if (!s.sel) {
                        if (learn.el) learn.el.classList.remove('learn-sel');
                        learn.target = null;
                        learn.el = null;
                    }
                    refreshMapped();
                    doc.querySelectorAll('.synth [data-help]').forEach(function (el) {
                        var t = targetOf(el), cc = t ? rev[t] : undefined;
                        el.classList.toggle('ccl-ok', !!t && t.charAt(0) !== '@');       // assegnabile da MatSynth
                        if (cc !== undefined) el.setAttribute('data-ccl', cc); else el.removeAttribute('data-ccl');
                        el.classList.toggle('ccl-waiting', !!(s.on && s.waiting && s.waiting === s.sel && el === learn.el));
                    });
                    if (learn.on && !was) say('clicca un controllo');
                    else if (!learn.on && was) say('off');
                    else if (learn.on && s.sel && s.waiting !== s.sel && prev && prev.waiting === s.sel) {
                        // appena imparato (o scaduto)
                        if (rev[s.sel] !== undefined) {
                            say('CC ' + rev[s.sel] + ' → ' + nameOf(s.sel));
                            if (learn.el) { learn.el.classList.remove('ccl-flash'); void learn.el.offsetWidth; learn.el.classList.add('ccl-flash'); }
                        }
                    } else if (learn.on && s.sel && s.waiting === s.sel) say(nameOf(s.sel) + ' → ' + trx('muovi il controller'));
                    prev = s;
                }
                win.addEventListener('message', function (e) {
                    if (e.origin !== origin || !e.data || typeof e.data !== 'object' || !e.data.mug73Learn) return;
                    apply(e.data.mug73Learn);
                });
                post({ mug73LearnHello: true });
            }
            setupPinch();
            setupLearn();
            if (typeof win.applySettings === 'function') win.applySettings(); else win.fit();
            // i font arrivano dopo: le misure cambiano
            if (doc.fonts && doc.fonts.ready) doc.fonts.ready.then(function () { win.fit(); });
        }
        // dopo remote.js (anche lui parte su DOMContentLoaded, registrato prima)
        if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', boot); else boot();
    }

    return { TABS: TABS, normTab: normTab, tabOf: tabOf, groups: groups, knobFor: knobFor, clampScale: clampScale,
        pinchScale: pinchScale, pageMap: pageMap, SCALE_MIN: SCALE_MIN, SCALE_MAX: SCALE_MAX, start: start };
});
