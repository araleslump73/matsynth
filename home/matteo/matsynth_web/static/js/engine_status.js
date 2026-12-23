/* MatSynth - engine_status.js
 * I motori (Mug-73, organo, piano elettrico, Solina, Mellotron, DX7, Amsynth, chitarra classica) partono quando una traccia li usa
 * (engines.py): qui il segnale in basso mentre uno si carica. Evento Socket.IO `engine_status`
 * {engine, phase: loading|ready|failed|stopped}, inoltrato da shell.js. */
(function (root) {
    'use strict';
    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;

    var LOOK = {
        mug73: { icon: 'fa-sliders-h', color: '#ff9f43' },
        organ: { icon: 'fa-grip-lines-vertical', color: '#ffc94d' },
        epiano: { icon: 'fa-music', color: '#4dd6ff' },
        solina: { icon: 'fa-water', color: '#a78bfa' },
        mellotron: { icon: 'fa-tape', color: '#e8dcc0' },
        dx7: { icon: 'fa-wave-square', color: '#2ee6b6' },
        amsynth: { icon: 'fa-chart-line', color: '#5b8cff' },
        matdrum: { icon: 'fa-drum', color: '#ff5a36' },
        cguitar: { icon: 'fa-guitar', color: '#ff7a8a' }
    };
    var TEXT = { loading: 'engines.loading', ready: 'engines.ready', failed: 'engines.failed' };
    var HIDE_MS = { ready: 1600, failed: 6000 };

    function name(key) {
        return key === 'mug73' ? 'Mug-73' : key === 'organ' ? tx('live.organo') : key === 'epiano' ? tx('live.piano_elettrico')
            : key === 'solina' ? 'Solina' : key === 'mellotron' ? 'Mellotron' : key === 'dx7' ? 'DX7' : key === 'amsynth' ? 'Amsynth' : key === 'matdrum' ? 'Matdrum' : tx('guitar.classica');
    }

    // Cosa mostrare per un evento, dato se quel motore ha gia' il suo segnale: null = niente (tolto, se c'era).
    // "Pronto" senza un caricamento visto (pagina aperta dopo) non si annuncia.
    function view(msg, shown) {
        if (!msg || !LOOK[msg.engine]) return null;
        var phase = msg.phase;
        if (phase !== 'loading' && phase !== 'failed' && !(phase === 'ready' && shown)) return null;
        return { phase: phase, icon: LOOK[msg.engine].icon, color: LOOK[msg.engine].color,
            text: tx(TEXT[phase], { name: name(msg.engine) }), hideAfter: HIDE_MS[phase] || 0 };
    }

    var chips = {}, box = null;

    function el(tag, cls, parent) {
        var e = root.document.createElement(tag);
        e.className = cls;
        if (parent) parent.appendChild(e);
        return e;
    }

    function drop(key) {
        var c = chips[key];
        if (!c) return;
        clearTimeout(c.timer);
        c.el.remove();
        delete chips[key];
    }

    function show(msg) {
        var key = msg && msg.engine, v = view(msg, !!chips[key]);
        if (!v) { drop(key); return; }
        if (!box) {
            box = el('div', 'eng-box', root.document.body);
            box.setAttribute('role', 'status');
            box.setAttribute('aria-live', 'polite');
        }
        var c = chips[key];
        if (!c) {
            c = chips[key] = { el: el('div', 'eng-chip', box) };
            var badge = el('span', 'eng-badge', c.el);
            c.icon = el('i', 'fas', badge);
            c.text = el('span', 'eng-text', c.el);
            var bars = el('span', 'eng-bars', c.el);
            bars.setAttribute('aria-hidden', 'true');
            for (var i = 0; i < 5; i++) el('i', '', bars);
        }
        clearTimeout(c.timer);
        c.el.setAttribute('data-phase', v.phase);
        c.el.style.setProperty('--eng', v.color);
        c.icon.className = 'fas ' + (v.phase === 'ready' ? 'fa-check' : v.phase === 'failed' ? 'fa-exclamation-triangle' : v.icon);
        c.text.textContent = v.text;
        if (v.hideAfter) c.timer = setTimeout(function () { drop(key); }, v.hideAfter);
    }

    var api = { show: show, view: view };
    if (typeof module === 'object' && module.exports) module.exports = api;
    else { root.MatSynth = root.MatSynth || {}; root.MatSynth.engineStatus = api; }
})(typeof window === 'object' ? window : this);
