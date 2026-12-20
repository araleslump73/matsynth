/* MatSynth - studio_meter.js: cambi di metro a meta' brano (meter_map.js / PUT /api/daw/meter).
 * Un popover "Metro dalla battuta N": un tocco su un metro lo applica da quella battuta in poi; "Togli" rimuove il
 * cambio. Si apre dal righello (tocco lungo, tasto destro o doppio clic su una battuta; tocco sulla bandierina di un
 * cambio) e dalla lista "Cambi di metro" nel popover Tempo. Alla battuta 1 cambia il metro del brano.
 * Le funzioni pure (requestFor, listItems, PRESETS) girano anche sotto Node (tests/js). */
(function (root, factory) {
    'use strict';
    var node = typeof module === 'object' && module.exports;
    var mm = node ? require('./meter_map.js') : root.MatSynth.meterMap;
    var mod = factory(mm, root);
    if (node) module.exports = mod;
    else { root.MatSynth = root.MatSynth || {}; root.MatSynth.studioMeter = mod; }
})(typeof window !== 'undefined' ? window : this, function (meterMap, root) {
    'use strict';

    var PRESETS = ['2/4', '3/4', '4/4', '5/4', '6/8', '7/8', '9/8', '12/8'];
    var DENS = [2, 4, 8, 16];

    function parse(text) { var p = String(text).split('/'); return { num: Number(p[0]), den: Number(p[1]) }; }
    function validMeter(m) { return m && Number.isInteger(m.num) && m.num >= 1 && m.num <= 16 && DENS.indexOf(m.den) >= 0; }

    // La richiesta per mettere `meter` ({num, den}; null = togliere) dalla battuta `bar` (da 1). Alla battuta 1 e'
    // il metro del brano. `from` (facoltativo, da 2): il cambio che si sta spostando, tolto da li'.
    // null se non cambia niente.
    function requestFor(state, bar, meter, from) {
        var s = state || {}, b = Math.max(1, Math.floor(Number(bar) || 1));
        var f = Math.floor(Number(from) || 0);
        // Si SPOSTA il cambio solo se si sceglie lo stesso metro che ha (tocco sul chip evidenziato): un metro diverso
        // alla nuova battuta e' un cambio in piu' (4/4 dalla 6, poi 7/8 dalla 7: il 4/4 resta).
        var fromChange = f >= 2 ? meterMap.of(state || {}).changes().filter(function (c) { return c.bar === f; })[0] : null;
        var sameAsFrom = !!(fromChange && meter && fromChange.beats_per_measure === meter.num && (fromChange.beat_unit || 4) === meter.den);
        if (f >= 2 && f !== b && b >= 2 && (sameAsFrom || !meter)) {
            s = Object.assign({}, s, { meter_changes: (s.meter_changes || []).filter(function (c) { return c.bar !== f; }) });
            if (!meter) return null;
            var moved = requestFor(s, b, meter);
            var orig = meterMap.of(state || {}).changes();
            var next = moved ? moved.body.changes : meterMap.of(s).changes();
            if (JSON.stringify(orig) === JSON.stringify(next)) return null;
            var mb = { changes: next };
            if (typeof (state || {}).revision === 'number') mb.expected_revision = state.revision;
            return { method: 'PUT', url: '/api/daw/meter', body: mb };
        }
        if (b === 1) {
            if (!validMeter(meter)) return null;
            return { method: 'POST', url: '/api/daw/time_signature', body: { beats_per_measure: meter.num, beat_unit: meter.den } };
        }
        if (meter && !validMeter(meter)) return null;
        var now = meterMap.of(s).changes();
        var next = meterMap.withChange(s, b, meter);
        if (JSON.stringify(now) === JSON.stringify(next)) return null;
        var body = { changes: next };
        if (typeof s.revision === 'number') body.expected_revision = s.revision;
        return { method: 'PUT', url: '/api/daw/meter', body: body };
    }

    // Righe della lista: [{bar (da 1), text, beat}] dei cambi dopo la battuta 1.
    function listItems(state) {
        var m = meterMap.of(state);
        return m.segs.slice(1).map(function (sg) { return { bar: sg.bar + 1, text: sg.meter.text, beat: sg.start }; });
    }

    // env: api, daw(), tx, busy() -> testo del motivo o '', toast(msg, kind), errorText(r), done(), onOpenChange(open)
    function mount(env) {
        var doc = root.document, tx = env.tx;
        var pop = doc.createElement('div');
        pop.className = 'st-pop st-pop-meter';
        pop.id = 'st-meterpop';
        pop.setAttribute('role', 'dialog');
        pop.hidden = true;
        pop.innerHTML =
            '<div class="mt-head"><span class="mt-icon" aria-hidden="true"><b></b><i></i></span>' +
            '<div class="mt-title"><h3></h3><span class="mt-sub"></span></div>' +
            '<div class="mt-step" role="group">' +
            '<button type="button" class="mt-stepb" data-mt="prev" aria-label="' + tx('metro.battuta_prima') + '"><i class="fas fa-minus" aria-hidden="true"></i></button>' +
            '<span class="mt-bar" aria-live="polite"></span>' +
            '<button type="button" class="mt-stepb" data-mt="next" aria-label="' + tx('metro.battuta_dopo') + '"><i class="fas fa-plus" aria-hidden="true"></i></button></div>' +
            '<button type="button" class="mt-close" data-mt="close" aria-label="' + tx('metro.chiudi') + '"><i class="fas fa-times" aria-hidden="true"></i></button></div>' +
            '<div class="mt-grid" role="radiogroup"></div>' +
            '<div class="mt-other"><span>' + tx('shell.metro_altro') + '</span>' +
            '<input type="number" class="mt-num" min="1" max="16" step="1" inputmode="numeric" aria-label="' + tx('shell.metro_numeratore') + '">' +
            '<b>/</b><select class="mt-den" aria-label="' + tx('shell.metro_denominatore') + '">' +
            DENS.map(function (d) { return '<option value="' + d + '">' + d + '</option>'; }).join('') + '</select>' +
            '<button type="button" class="mt-ok" data-mt="other">' + tx('metro.applica') + '</button></div>' +
            '<button type="button" class="mt-remove" data-mt="remove"><i class="fas fa-trash-alt" aria-hidden="true"></i><span></span></button>' +
            '<p class="mt-note">' + tx('metro.nota') + '</p>';
        doc.body.appendChild(pop);
        var grid = pop.querySelector('.mt-grid'), title = pop.querySelector('h3'), sub = pop.querySelector('.mt-sub');
        var num = pop.querySelector('.mt-num'), den = pop.querySelector('.mt-den'), remove = pop.querySelector('.mt-remove');
        var icon = pop.querySelector('.mt-icon'), barEl = pop.querySelector('.mt-bar');
        var prev = pop.querySelector('[data-mt="prev"]');
        PRESETS.forEach(function (p) {
            var b = doc.createElement('button');
            b.type = 'button'; b.className = 'mt-chip'; b.setAttribute('role', 'radio'); b.setAttribute('data-meter', p);
            var m = parse(p);
            b.innerHTML = '<b>' + m.num + '</b><i>' + m.den + '</i>';
            b.setAttribute('aria-label', p);
            grid.appendChild(b);
        });
        var bar = 1, from = 0, sending = false;     // from: battuta del cambio aperto (da spostare con -/+), 0 = nessuno
        var MAX_BAR = 10000;

        function current() {
            var map = meterMap.of(env.daw());
            return map.barAt(map.barToBeat(bar - 1)).meter;
        }
        function render() {
            var d = env.daw(), m = current();
            var has = bar > 1 && listItems(d).some(function (it) { return it.bar === bar; });
            var moving = from >= 2 && from !== bar;
            title.textContent = bar === 1 ? tx('metro.del_brano') : tx('metro.dalla_battuta', { n: bar });
            sub.textContent = moving ? tx('metro.sposta', { from: from, n: bar })
                : has ? tx('metro.cambio_qui', { meter: m.text }) : tx('metro.ora', { meter: m.text });
            barEl.textContent = String(bar);
            prev.disabled = bar <= (from >= 2 ? 2 : 1);
            icon.querySelector('b').textContent = String(m.num);
            icon.querySelector('i').textContent = String(m.den);
            Array.prototype.forEach.call(grid.children, function (b) {
                b.setAttribute('aria-checked', String(b.getAttribute('data-meter') === m.text));
            });
            if (doc.activeElement !== num) num.value = String(m.num);
            if (doc.activeElement !== den) den.value = String(m.den);
            remove.hidden = !has || moving;
            remove.querySelector('span').textContent = tx('metro.togli', { n: bar });
            pop.classList.toggle('is-busy', sending);
        }
        function send(meter) {
            var why = env.busy();
            if (why) { env.toast(why, 'error'); return; }
            var req = requestFor(env.daw(), bar, meter, from);
            if (!req) { close(); return; }
            sending = true; render();
            env.api.request(req.method, req.url, req.body).then(function (r) {
                sending = false;
                if (!r.ok) { env.toast(env.errorText(r), 'error'); render(); return; }
                env.toast(meter ? tx(bar === 1 ? 'metro.fatto_brano' : 'metro.fatto', { n: bar, meter: meter.num + '/' + meter.den })
                    : tx('metro.tolto', { n: bar }), 'ok');
                close();
                env.done();
            });
        }
        pop.addEventListener('click', function (e) {
            var chip = e.target.closest('[data-meter]');
            if (chip) { send(parse(chip.getAttribute('data-meter'))); return; }
            var act = e.target.closest('[data-mt]');
            if (!act) return;
            var a = act.getAttribute('data-mt');
            if (a === 'close') close();
            else if (a === 'prev' || a === 'next') {
                bar = Math.max(from >= 2 ? 2 : 1, Math.min(MAX_BAR, bar + (a === 'prev' ? -1 : 1)));
                render();
            }
            else if (a === 'remove') send(null);
            else if (a === 'other') {
                var m = { num: Number(num.value), den: Number(den.value) };
                if (validMeter(m)) send(m); else { num.value = String(current().num); num.focus(); }
            }
        });
        num.addEventListener('keydown', function (e) { if (e.key === 'Enter') pop.querySelector('[data-mt="other"]').click(); });

        // Apre alla battuta `b` (da 1) vicino al punto (x, y) dello schermo.
        function open(b, x, y) {
            bar = Math.max(1, Math.floor(b) || 1);
            from = bar > 1 && listItems(env.daw()).some(function (it) { return it.bar === bar; }) ? bar : 0;
            sending = false;
            pop.hidden = false;
            render();
            var vw = root.innerWidth || doc.documentElement.clientWidth, vh = root.innerHeight || doc.documentElement.clientHeight;
            var w = pop.offsetWidth, h = pop.offsetHeight;
            pop.style.left = Math.max(8, Math.min((x || 0) - 24, vw - w - 8)) + 'px';
            pop.style.top = Math.max(8, Math.min((y || 0) + 12, vh - h - 8)) + 'px';
            pop.classList.remove('is-in'); void pop.offsetWidth; pop.classList.add('is-in');
            var f = grid.querySelector('[aria-checked="true"]') || grid.firstChild;
            if (f && !(root.matchMedia && root.matchMedia('(pointer: coarse)').matches)) f.focus();
            if (env.onOpenChange) env.onOpenChange(true);
        }
        function close() {
            if (pop.hidden) return;
            pop.hidden = true;
            if (env.onOpenChange) env.onOpenChange(false);
        }

        // Lista "Cambi di metro" (nel popover Tempo): una riga per cambio (tocco = apre il popover) e "+ Cambio di metro".
        function renderList(box, addBar) {
            if (!box) return;
            var items = listItems(env.daw());
            var sig = JSON.stringify(items) + '|' + addBar;
            if (box.getAttribute('data-sig') === sig) return;
            box.setAttribute('data-sig', sig);
            box.textContent = '';
            items.forEach(function (it) {
                var b = doc.createElement('button');
                b.type = 'button'; b.className = 'mt-row'; b.setAttribute('data-mt-bar', String(it.bar));
                b.innerHTML = '<span class="mt-row-bar"></span><span class="mt-row-meter"></span><i class="fas fa-pen" aria-hidden="true"></i>';
                b.querySelector('.mt-row-bar').textContent = tx('metro.battuta_n', { n: it.bar });
                b.querySelector('.mt-row-meter').textContent = it.text;
                box.appendChild(b);
            });
            var add = doc.createElement('button');
            add.type = 'button'; add.className = 'mt-add'; add.setAttribute('data-mt-bar', String(addBar));
            add.innerHTML = '<i class="fas fa-plus" aria-hidden="true"></i><span></span>';
            add.querySelector('span').textContent = tx('metro.aggiungi', { n: addBar });
            box.appendChild(add);
        }

        return { open: open, close: close, render: function () { if (!pop.hidden) render(); }, renderList: renderList,
                 isOpen: function () { return !pop.hidden; }, contains: function (t) { return pop.contains(t); } };
    }

    return { mount: mount, requestFor: requestFor, listItems: listItems, PRESETS: PRESETS };
});
