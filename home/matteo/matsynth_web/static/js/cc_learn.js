/* MatSynth - cc_learn.js
 * MIDI learn nei pannelli degli strumenti (DX7, piano elettrico, Solina, Mellotron, organo): pulsante "Learn", poi si tocca
 * un comando del pannello e si muove un controller della tastiera. Le assegnazioni stanno sul server
 * (cc_learn.py): GET/POST /api/<strumento>/midi ({learn} | {target, cc, mode} | {reset}), evento `<strumento>_midi`.
 * Mentre il learn e' acceso i comandi non cambiano valore: toccarli li sceglie soltanto. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.ccLearn = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var tx = (typeof module === 'object' && module.exports ? require('./i18n.js') : root.MatSynth.i18n).t;
    var WAIT_MS = 21000;                         // l'attesa scade sul server dopo 20 s

    /* ══════════════════ Parte pura ══════════════════ */

    // {"cc": {target, mode}} -> {target: {cc, mode}}
    function byTarget(map) {
        var out = {};
        Object.keys(map || {}).forEach(function (cc) {
            var e = map[cc];
            if (e && e.target) out[e.target] = { cc: Number(cc), mode: e.mode };
        });
        return out;
    }

    // Frase del fumetto per la funzione scelta
    function status(target, map, waiting) {
        if (waiting === target) return { kind: 'wait', text: tx('learn.muovi') };
        var a = byTarget(map)[target];
        return a ? { kind: 'set', text: 'CC ' + a.cc } : { kind: 'none', text: tx('learn.libero') };
    }

    /* ══════════════════ DOM ══════════════════ */

    // opts: {api, inst, host (il pannello: i comandi sono dentro), bar (dove va il pulsante), label(target),
    //        switches: {target: true} (comandi a due stati: si puo' scegliere "a pressione"), say, errorText,
    //        onState({on, map, waiting, sel}): per comandi che stanno altrove (la pagina di Mug-73 in un iframe)}
    // -> {bind(el, target), select(target), setOn(bool), destroy()}
    function mount(opts) {
        var d = root.document, api = opts.api, dead = false;
        var url = '/api/' + opts.inst + '/midi';
        var map = {}, waiting = null, on = false, sel = null, selEl = null, timer = null, justSet = null;
        var bound = [];
        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        function button(cls, text, title) {
            var b = el('button', cls, text);
            b.type = 'button';
            if (title) { b.title = title; b.setAttribute('aria-label', title); }
            return b;
        }
        var host = opts.host;
        host.classList.add('ccl-host');

        // pulsanti: Learn (sempre) e Ripristina (solo col learn acceso)
        var tools = el('div', 'ccl-tools');
        var btn = button('ccl-btn', '', tx('learn.aiuto'));
        btn.appendChild(el('span', 'ccl-dot'));
        btn.appendChild(el('span', 'ccl-btn-t', tx('learn.learn')));
        btn.setAttribute('aria-pressed', 'false');
        var reset = button('ccl-reset', '', tx('learn.ripristina_aiuto'));
        var ri = el('i', 'fas fa-undo-alt');
        ri.setAttribute('aria-hidden', 'true');
        reset.appendChild(ri);
        reset.appendChild(el('span', '', tx('learn.ripristina')));
        tools.appendChild(btn);
        tools.appendChild(reset);
        opts.bar.appendChild(tools);
        var hint = el('div', 'ccl-hint', tx('learn.tocca'));
        hint.setAttribute('role', 'status');
        opts.bar.parentNode.insertBefore(hint, opts.bar.nextSibling);      // subito sotto i pulsanti

        // fumetto vicino al comando scelto
        var chip = el('div', 'ccl-chip');
        chip.setAttribute('role', 'status');
        var chipName = el('span', 'ccl-chip-name'), chipState = el('span', 'ccl-chip-state');
        var chipMode = button('ccl-chip-act', ''), chipDel = button('ccl-chip-act', tx('learn.togli'));
        var chipX = button('ccl-chip-x', '×', tx('learn.chiudi'));
        [chipName, chipState, chipMode, chipDel, chipX].forEach(function (n) { chip.appendChild(n); });
        host.appendChild(chip);

        function post(body) {
            return api.request('POST', url, body).then(function (r) {
                if (dead) return;
                if (!r.ok) { if (opts.say) opts.say(opts.errorText(r), 'error'); return; }
                take(r.body);
            });
        }
        function take(m) {
            if (!m || dead) return;
            var before = sel ? byTarget(map)[sel] : null;
            map = m.midi_map || {};
            var wasWaiting = waiting;
            waiting = m.learning || null;
            clearTimeout(timer);
            if (waiting) timer = setTimeout(function () { if (!dead) load(); }, WAIT_MS);
            // appena imparato: il fumetto e il comando fanno un lampo
            var after = sel ? byTarget(map)[sel] : null;
            if (sel && wasWaiting === sel && !waiting && after && (!before || before.cc !== after.cc)) justSet = sel;
            paint();
        }
        function load() { api.request('GET', url).then(function (r) { if (r.ok) take(r.body); }); }

        function paint() {
            var bt = byTarget(map);
            host.classList.toggle('ccl-on', on);
            btn.setAttribute('aria-pressed', on ? 'true' : 'false');
            bound.forEach(function (b) {
                var a = bt[b.target];
                b.badge.textContent = a ? String(a.cc) : '';
                b.el.classList.toggle('ccl-mapped', !!a);
                b.el.classList.toggle('ccl-sel', on && b.el === selEl);
                b.el.classList.toggle('ccl-waiting', on && b.el === selEl && waiting === sel);
            });
            hint.textContent = waiting && !sel ? tx('learn.muovi') : tx('learn.tocca');
            if (opts.onState) opts.onState({ on: on, map: map, waiting: on ? waiting : null, sel: on ? sel : null });
            if (!on || !sel) { chip.classList.remove('is-open'); return; }
            var st = status(sel, map, waiting), a = bt[sel];
            chipName.textContent = opts.label ? opts.label(sel) : sel;
            chipState.textContent = st.text;
            chip.setAttribute('data-kind', st.kind);
            chipDel.hidden = !a || st.kind === 'wait';
            chipMode.hidden = !a || st.kind === 'wait' || !(opts.switches && opts.switches[sel]);
            if (a) chipMode.textContent = a.mode === 'press' ? tx('learn.a_pressione') : tx('learn.segue');
            if (a) chipMode.title = tx('learn.modo_aiuto');
            chip.classList.add('is-open');
            if (justSet === sel) {
                justSet = null;
                chip.classList.remove('ccl-flash');
                if (selEl) selEl.classList.remove('ccl-flash');
                void chip.offsetWidth;            // riparte l'animazione
                chip.classList.add('ccl-flash');
                if (selEl) selEl.classList.add('ccl-flash');
            }
            place();
        }
        // sotto il comando, dentro il pannello (sopra se sotto non c'e' posto)
        function place() {
            // comando fuori dal pannello (Mug-73): sotto la riga d'aiuto
            var ref = selEl && selEl.isConnected ? selEl : (hint.offsetHeight ? hint : opts.bar);
            var hr = host.getBoundingClientRect(), er = ref.getBoundingClientRect();
            var w = chip.offsetWidth || 200, h = chip.offsetHeight || 40;
            var left = er.left - hr.left + er.width / 2 - w / 2;
            left = Math.max(6, Math.min(left, hr.width - w - 6));
            var top = er.bottom - hr.top + 8;
            if (top + h > hr.height - 4 && er.top - hr.top - h - 8 > 0) top = er.top - hr.top - h - 8;
            chip.style.left = Math.round(left) + 'px';
            chip.style.top = Math.round(top) + 'px';
        }

        function setOn(v) {
            if (on === v) return;
            on = v;
            if (!on) {
                if (waiting) post({ learn: null });
                sel = null;
                selEl = null;
            } else load();
            paint();
        }
        function choose(target, elm) {
            sel = target;
            selEl = elm;
            post({ learn: target });
            paint();
        }

        btn.addEventListener('click', function () { setOn(!on); });
        reset.addEventListener('click', function () {
            if (root.confirm && !root.confirm(tx('learn.ripristina_conferma'))) return;
            post({ reset: true });
        });
        chipX.addEventListener('click', function () {
            if (waiting) post({ learn: null });
            sel = null;
            selEl = null;
            paint();
        });
        chipDel.addEventListener('click', function () { if (sel) post({ target: sel, cc: null }); });
        chipMode.addEventListener('click', function () {
            var a = sel && byTarget(map)[sel];
            if (a) post({ target: sel, cc: a.cc, mode: a.mode === 'press' ? 'abs' : 'press' });
        });

        // col learn acceso un tocco sceglie il comando e basta: il valore non cambia
        function intercept(e) {
            if (!on) return;
            var t = e.target && e.target.closest ? e.target.closest('[data-ccl]') : null;
            if (!t || !host.contains(t)) return;
            e.preventDefault();
            e.stopPropagation();
            if (e.type === 'pointerdown' || (e.type === 'keydown' && (e.key === 'Enter' || e.key === ' ')))
                choose(t.getAttribute('data-ccl'), t);
        }
        var EVENTS = ['pointerdown', 'pointerup', 'click', 'dblclick', 'wheel', 'keydown', 'touchstart'];
        EVENTS.forEach(function (ev) { host.addEventListener(ev, intercept, { capture: true, passive: false }); });
        function onKey(e) { if (on && e.key === 'Escape') setOn(false); }
        d.addEventListener('keydown', onKey);
        function onResize() { if (on && sel) place(); }
        if (root.addEventListener) root.addEventListener('resize', onResize);

        var unsub = api.on ? api.on(opts.inst + '_midi', function (m) { take(m); }) : function () {};
        load();

        return {
            select: function (target) { if (on && !dead) choose(target, null); },
            setOn: function (v) { if (!dead) setOn(!!v); },
            bind: function (elm, target) {
                if (!elm) return;
                elm.setAttribute('data-ccl', target);
                elm.classList.add('ccl-bound');
                var badge = el('span', 'ccl-badge');
                badge.setAttribute('aria-hidden', 'true');
                elm.appendChild(badge);
                bound.push({ el: elm, target: target, badge: badge });
                paint();
            },
            destroy: function () {
                if (waiting && on) post({ learn: null });
                dead = true;
                clearTimeout(timer);
                unsub();
                EVENTS.forEach(function (ev) { host.removeEventListener(ev, intercept, { capture: true }); });
                d.removeEventListener('keydown', onKey);
                if (root.removeEventListener) root.removeEventListener('resize', onResize);
                tools.remove();
                hint.remove();
                chip.remove();
            }
        };
    }

    return { mount: mount, byTarget: byTarget, status: status };
});
