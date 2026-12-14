/* MatSynth - strum_editor.js
 * Editor dei tuoi strumming, aperto dal pannello Chitarra (guitar_panel.js): in alto le sei corde che la mano attraversa
 * mentre lo schema suona; sotto, un passo per colonna col gesto (si tocca) e la forza (si trascina). Niente "salva":
 * ogni modifica va al server (/api/strum/styles) e si sente al passo dopo (anteprima /api/strum/audition, su un Mi
 * minore, nel metro dello schema). La notazione e' quella di strum_styles.py, i controlli sono di strum_user.py. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.strumEditor = mod;
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    var NODE = typeof module === 'object' && module.exports;
    var tx = (NODE ? require('./i18n.js') : root.MatSynth.i18n).t;

    /* ══════════════════ Parte pura ══════════════════ */

    var METERS = { '4/4': [8, 12, 16], '3/4': [6, 9, 12], '2/4': [4, 6, 8], '6/8': [6, 12], '12/8': [12], '5/4': [10, 20], '7/8': [7, 14] };
    var MAX_BARS = 4;
    // forza di ogni gesto quando la riga non la dice (strum_styles.LEVEL)
    var LEVEL = { D: 1, d: 0.8, U: 0.82, u: 0.62, X: 0.55, x: 0.4, c: 0.72, k: 0.8, B: 0.92, A: 0.8, 1: 0.62, 2: 0.64, 3: 0.68, T: 0.66, P: 0.92, R: 1 };
    // [gruppo, nome del gruppo, [[segno, nome, nome corto sotto il pennello]]]
    var GESTURES = [
        ['pick', 'strum.fam_pick', [['D', 'strum.g_down', 'strum.c_down'], ['d', 'strum.g_down_soft', 'strum.c_down_soft'],
            ['U', 'strum.g_up', 'strum.c_up'], ['u', 'strum.g_up_soft', 'strum.c_up_soft'], ['X', 'strum.g_mute', 'strum.c_mute'],
            ['x', 'strum.g_mute_soft', 'strum.c_mute_soft'], ['c', 'strum.g_chick', 'strum.c_chick'], ['k', 'strum.g_skank', 'strum.c_skank'],
            ['R', 'strum.g_rasg', 'strum.c_rasg']]],
        ['finger', 'strum.fam_finger', [['B', 'strum.g_bass', 'strum.c_bass'], ['A', 'strum.g_bass_alt', 'strum.c_bass_alt'],
            ['1', 'strum.g_index', 'strum.c_index'], ['2', 'strum.g_middle', 'strum.c_middle'], ['3', 'strum.g_ring', 'strum.c_ring'],
            ['T', 'strum.g_pinch', 'strum.c_pinch'], ['P', 'strum.g_thumb_ring', 'strum.c_thumb_ring']]],
        ['rest', 'strum.fam_rest', [['.', 'strum.g_rest', 'strum.c_rest']]]
    ];
    var FINGER = /[BA123TP]/;

    function fill(n, c) { return new Array(n + 1).join(c); }
    // La forza del passo, 1..9 (quella scritta, o la piu' vicina a quella del gesto)
    function forceOf(bar, i) {
        var f = bar.f.charAt(i);
        if (f >= '1' && f <= '9') return +f;
        return Math.max(1, Math.min(9, Math.round((LEVEL[bar.g.charAt(i)] || 0.6) * 10) - 1));
    }
    function percent(force) { return (force + 1) * 10; }
    function setAt(s, i, c) { return s.slice(0, i) + c + s.slice(i + 1); }
    // Cambia il numero di passi tenendo i colpi al loro tempo; se le due griglie non si dividono, ripete o taglia.
    function resize(bar, n) {
        var old = bar.g.length, g = '', f = '', i;
        for (i = 0; i < n; i++) {
            var from;
            if (n % old === 0) from = i % (n / old) === 0 ? i / (n / old) : -1;
            else if (old % n === 0) from = i * (old / n);
            else from = i % old;
            g += from < 0 ? '.' : bar.g.charAt(from);
            f += from < 0 ? '.' : bar.f.charAt(from);
        }
        return { g: g, f: f };
    }
    // Il conteggio sopra ogni passo: "1 & 2 &", "1 e & a", terzine...
    function counts(meter, n) {
        var beats = +meter.split('/')[0], per = n / beats;
        var subs = per === 2 ? ['', '&'] : per === 3 ? ['', '·', '·'] : per === 4 ? ['', 'e', '&', 'a'] : [''];
        var out = [];
        for (var i = 0; i < n; i++) out.push(per >= 1 && i % per === 0 ? String(i / per + 1) : subs[i % subs.length] || '·');
        return out;
    }
    // Da uno stile di fabbrica (schema in 4/4 della scheda) o dal niente: la voce da salvare
    function starter(name, pat, speed) {
        var bars = (pat && pat.length ? pat : ['D.dU.Udu']).slice(0, MAX_BARS).map(function (g) { return { g: g, f: fill(g.length, '.') }; });
        return { name: name, meter: '4/4', speed: speed === undefined ? 84 : speed, bars: bars };
    }
    function freeName(styles, base) {
        for (var i = 1; ; i++) {
            var name = base + ' ' + i;
            if (!styles.some(function (s) { return s.name.toLowerCase() === name.toLowerCase(); })) return name;
        }
    }
    // Ordine in cui il disegno accende le corde (0 = Mi grave) e se la mano va in su
    function stringsOf(c) {
        switch (c) {
            case 'D': case 'd': case 'X': case 'x': case 'R': return { s: [0, 1, 2, 3, 4, 5], up: false };
            case 'U': return { s: [5, 4, 3, 2], up: true };
            case 'u': return { s: [5, 4, 3], up: true };
            case 'c': return { s: [1, 2, 3, 4, 5], up: false };
            case 'k': case 'T': return { s: [3, 4, 5], up: false };
            case 'B': return { s: [0], up: false };
            case 'A': return { s: [1], up: false };
            case '1': return { s: [3], up: false };
            case '2': return { s: [4], up: false };
            case '3': return { s: [5], up: false };
            case 'P': return { s: [0, 5], up: false };
            default: return { s: [], up: false };
        }
    }

    /* ══════════════════ Editor ══════════════════ */

    // opts: {api, partId, theme, style: {value, name, meter, speed, bars}, presets: [{label, pat, speed}], glyph(g, c, H),
    //        svg(tag, attrs), createKnob-less, say, errorText, onClose()}
    // -> {step(m), remote(styles), close()}
    function open(opts) {
        var d = root.document, api = opts.api, value = opts.style.value, me = 'se' + Date.now().toString(36);
        var st = JSON.parse(JSON.stringify(opts.style)), bar = 0, brush = 'D', history = [], closed = false;
        var playing = false, saving = false, dirty = false, asked = 0, cells = [], playBar = -1, flip = false, lastHead = null;

        function el(tag, cls, text) {
            var n = d.createElement(tag);
            if (cls) n.className = cls;
            if (text !== undefined) n.textContent = text;
            return n;
        }
        function btn(cls, text, onClick) {
            var b = el('button', cls, text);
            b.type = 'button';
            if (onClick) b.addEventListener('click', onClick);
            return b;
        }
        function icon(name) { var i = el('i', 'fas ' + name); i.setAttribute('aria-hidden', 'true'); return i; }
        function glyphSvg(c, cls) {
            var svg = opts.svg('svg', { viewBox: '-7 0 14 26', class: 'se-glyph ' + (cls || ''), 'aria-hidden': 'true' });
            opts.glyph(svg, c, 26);
            return svg;
        }
        function fail(r) { if (opts.say) opts.say(opts.errorText(r), 'error'); }

        var back = el('div', 'se-back gt-' + opts.theme);
        var panel = el('div', 'se');
        panel.setAttribute('role', 'dialog');
        panel.setAttribute('aria-modal', 'true');
        panel.setAttribute('aria-label', tx('strum.titolo'));
        back.appendChild(panel);

        /* testa: nome, suona/ferma, chiudi */
        var head = el('div', 'se-head');
        var playBtn = btn('se-play', undefined, function () { if (playing) stop(); else play(); });
        var nameIn = el('input', 'se-name');
        nameIn.type = 'text';
        nameIn.maxLength = 24;
        nameIn.setAttribute('aria-label', tx('strum.nome'));
        nameIn.addEventListener('change', function () {
            var v = nameIn.value.trim();
            if (!v) { nameIn.value = st.name; return; }
            remember(); st.name = v; changed();
        });
        var closeBtn = btn('se-x', undefined, close);
        closeBtn.appendChild(icon('fa-xmark'));
        closeBtn.setAttribute('aria-label', tx('strum.fatto'));
        var titleBox = el('div', 'se-title');
        var sub = el('div', 'se-sub');
        titleBox.appendChild(el('span', 'se-kicker', tx('strum.titolo')));
        titleBox.appendChild(nameIn);
        titleBox.appendChild(sub);
        head.appendChild(playBtn);
        head.appendChild(titleBox);
        head.appendChild(closeBtn);
        panel.appendChild(head);

        /* palco: le sei corde e la mano */
        var stage = el('div', 'se-stage');
        stage.setAttribute('aria-hidden', 'true');
        var strings = [];
        for (var s = 0; s < 6; s++) {
            var line = el('span', 'se-string');
            line.style.top = (13 + s * 14.4) + '%';      // Mi grave in alto, come lo vede chi suona: la pennata giu' scende
            line.style.height = (3.6 - s * 0.45) + 'px';
            stage.appendChild(line);
            strings.push(line);
        }
        var hand = el('span', 'se-hand');
        stage.appendChild(hand);
        var flash = el('span', 'se-flash');
        stage.appendChild(flash);
        var now = el('div', 'se-nowbox');                // il gesto che sta suonando, in grande
        var nowGlyph = el('span', 'se-now-glyph'), nowName = el('span', 'se-now-name');
        now.appendChild(nowGlyph);
        now.appendChild(nowName);
        stage.appendChild(now);
        var dots = el('div', 'se-dots');                 // i passi della battuta, come led
        stage.appendChild(dots);
        var dotEls = [], lastDot = null;
        panel.appendChild(stage);

        /* metro, passi, battute, velocita', parti da */
        var tools = el('div', 'se-tools');
        function group(title, cls) {
            var g = el('div', 'se-group ' + (cls || ''));
            g.appendChild(el('span', 'se-lbl', title));
            var row = el('div', 'se-chips');
            g.appendChild(row);
            tools.appendChild(g);
            return row;
        }
        var meterRow = group(tx('strum.metro'));
        var meterBtns = {};
        Object.keys(METERS).forEach(function (m) {
            var b = btn('se-chip', m, function () {
                if (st.meter === m) return;
                remember();
                st.meter = m;
                st.bars = st.bars.map(function (x) { return resize(x, METERS[m][0]); });
                changed();
            });
            meterBtns[m] = b;
            meterRow.appendChild(b);
        });
        var stepsRow = group(tx('strum.passi'));
        var fromRow = group(tx('strum.parti_da'), 'se-from');
        var from = el('select', 'se-select');
        from.setAttribute('aria-label', tx('strum.parti_da'));
        from.appendChild(el('option', '', tx('strum.scegli')));
        opts.presets.forEach(function (p, i) { var o = el('option', '', p.label); o.value = String(i); from.appendChild(o); });
        from.addEventListener('change', function () {
            var p = opts.presets[+from.value];
            from.selectedIndex = 0;
            if (!p) return;
            remember();
            var next = starter(st.name, p.pat, p.speed);
            st.meter = next.meter; st.bars = next.bars; st.speed = next.speed; bar = 0;
            changed();
        });
        fromRow.appendChild(from);
        var speedRow = group(tx('strum.velocita'), 'se-speed');
        var speed = el('input', 'se-range');
        speed.type = 'range';
        speed.min = '0';
        speed.max = '127';
        speed.setAttribute('aria-label', tx('strum.velocita'));
        speed.addEventListener('pointerdown', remember);
        speed.addEventListener('input', function () { st.speed = +speed.value; paintSpeed(); save(); });
        var speedVal = el('span', 'se-val');
        speedRow.appendChild(speed);
        speedRow.appendChild(speedVal);
        panel.appendChild(tools);

        /* i gesti: il "pennello" */
        var tray = el('div', 'se-tray');
        var trayHead = el('div', 'se-tray-head');
        trayHead.appendChild(el('span', 'se-step-n', '1'));
        trayHead.appendChild(el('span', 'se-lbl', tx('strum.gesto')));
        var brushName = el('span', 'se-brush-name');
        trayHead.appendChild(brushName);
        tray.appendChild(trayHead);
        var palette = el('div', 'se-palette');
        var brushBtns = {};
        GESTURES.forEach(function (g) {
            var fam = el('div', 'se-fam se-fam-' + g[0]);
            fam.appendChild(el('span', 'se-fam-name', tx(g[1])));
            var box = el('div', 'se-fam-row');
            box.setAttribute('role', 'group');
            box.setAttribute('aria-label', tx(g[1]));
            g[2].forEach(function (it) {
                var b = btn('se-brush', undefined, function () { brush = it[0]; paintBrush(); });
                b.title = tx(it[1]);
                b.setAttribute('aria-label', b.title);
                var ic = el('span', 'se-brush-ic');
                ic.appendChild(glyphSvg(it[0]));
                b.appendChild(ic);
                b.appendChild(el('span', 'se-brush-txt', tx(it[2])));
                brushBtns[it[0]] = b;
                box.appendChild(b);
            });
            fam.appendChild(box);
            palette.appendChild(fam);
        });
        tray.appendChild(palette);
        panel.appendChild(tray);

        /* le battute, subito sopra la griglia */
        var barsHead = el('div', 'se-bars-head');
        barsHead.appendChild(el('span', 'se-step-n', '2'));
        barsHead.appendChild(el('span', 'se-how', tx('strum.aiuto')));
        var barsBox = el('div', 'se-barsbox');
        barsBox.appendChild(el('span', 'se-lbl', tx('strum.battute')));
        var barsRow = el('div', 'se-chips se-bars');
        barsBox.appendChild(barsRow);
        barsHead.appendChild(barsBox);
        panel.appendChild(barsHead);

        /* la griglia */
        var scroll = el('div', 'se-scroll');
        var grid = el('div', 'se-grid');
        scroll.appendChild(grid);
        panel.appendChild(scroll);

        var foot = el('div', 'se-foot');
        var undoBtn = btn('se-btn se-undo', undefined, function () {
            var prev = history.pop();
            if (!prev) return;
            st = prev;
            bar = Math.min(bar, st.bars.length - 1);
            changed();
        });
        undoBtn.appendChild(icon('fa-rotate-left'));
        undoBtn.appendChild(el('span', '', tx('strum.annulla')));
        var delBtn = btn('se-btn se-danger', undefined, function () {
            if (root.confirm && !root.confirm(tx('strum.conferma_elimina') + ' ' + st.name + '?')) return;
            stop();
            api.request('DELETE', '/api/strum/styles/' + value).then(function (r) {
                if (!r.ok) { fail(r); return; }
                dirty = false;
                close();
            });
        });
        delBtn.appendChild(icon('fa-trash-can'));
        delBtn.appendChild(el('span', '', tx('strum.elimina')));
        var okBtn = btn('se-btn se-ok', undefined, close);
        okBtn.appendChild(icon('fa-check'));
        okBtn.appendChild(el('span', '', tx('strum.fatto')));
        foot.appendChild(delBtn);
        foot.appendChild(el('span', 'se-spacer'));
        foot.appendChild(undoBtn);
        foot.appendChild(okBtn);
        panel.appendChild(foot);

        function remember() {
            history.push(JSON.parse(JSON.stringify(st)));
            if (history.length > 60) history.shift();
            undoBtn.disabled = false;
        }
        function changed() { paint(); save(); }
        // Una richiesta alla volta: l'ultima modifica vince
        function save() {
            dirty = true;
            if (saving || closed && !dirty) return;
            saving = true;
            dirty = false;
            api.request('POST', '/api/strum/styles', { value: value, name: st.name, meter: st.meter, speed: st.speed,
                bars: st.bars, origin: me }).then(function (r) {
                saving = false;
                if (!r.ok) { fail(r); return; }
                if (dirty) save();
            });
        }

        function audition(v) {
            asked = Date.now();
            return api.request('POST', '/api/strum/audition', { part: opts.partId, value: v });
        }
        function play() {
            playing = true;
            paintPlay();
            audition(value).then(function (r) { if (!r.ok) { playing = false; paintPlay(); fail(r); } });
        }
        function stop() {
            if (!playing) return;
            playing = false;
            audition(null);
            paintPlay();
            head_(null);
            dot_(null);
            now.classList.remove('se-now-a', 'se-now-b');
            playBar = -1;
            paintTabs();
        }
        function paintPlay() {
            playBtn.textContent = '';
            playBtn.appendChild(icon(playing ? 'fa-stop' : 'fa-play'));
            playBtn.setAttribute('aria-label', tx(playing ? 'strum.ferma' : 'strum.ascolta'));
            playBtn.setAttribute('aria-pressed', playing ? 'true' : 'false');
            panel.classList.toggle('se-on', playing);
        }
        function paintBrush() {
            Object.keys(brushBtns).forEach(function (c) { brushBtns[c].setAttribute('aria-pressed', c === brush ? 'true' : 'false'); });
            brushName.textContent = gestureName(brush);
            tray.classList.toggle('se-tray-finger', FINGER.test(brush));
        }
        function paintSpeed() { speedVal.textContent = Math.round(st.speed / 1.27) + '%'; }
        function paintTabs() {
            Array.prototype.forEach.call(barsRow.querySelectorAll('[data-bar]'), function (b) {
                b.classList.toggle('se-now', +b.getAttribute('data-bar') === playBar);
            });
        }
        function paint() {
            if (d.activeElement !== nameIn) nameIn.value = st.name;
            speed.value = String(st.speed);
            paintSpeed();
            Object.keys(meterBtns).forEach(function (m) { meterBtns[m].setAttribute('aria-pressed', m === st.meter ? 'true' : 'false'); });
            var n = st.bars[0].g.length;
            stepsRow.textContent = '';
            METERS[st.meter].forEach(function (k) {
                var b = btn('se-chip', String(k), function () {
                    if (k === st.bars[0].g.length) return;
                    remember();
                    st.bars = st.bars.map(function (x) { return resize(x, k); });
                    changed();
                });
                b.setAttribute('aria-pressed', k === n ? 'true' : 'false');
                stepsRow.appendChild(b);
            });
            barsRow.textContent = '';
            st.bars.forEach(function (x, i) {
                var b = btn('se-chip se-tab', undefined, function () { bar = i; paint(); });
                b.appendChild(el('span', 'se-tab-n', String(i + 1)));
                b.appendChild(miniBar(x));
                b.setAttribute('aria-label', tx('strum.battute') + ' ' + (i + 1));
                b.setAttribute('data-bar', String(i));
                b.setAttribute('aria-pressed', i === bar ? 'true' : 'false');
                barsRow.appendChild(b);
            });
            var plus = btn('se-chip', '+', function () {
                remember();
                st.bars.splice(bar + 1, 0, { g: st.bars[bar].g, f: st.bars[bar].f });
                bar++;
                changed();
            });
            plus.setAttribute('aria-label', tx('strum.aggiungi_battuta'));
            plus.disabled = st.bars.length >= MAX_BARS;
            var minus = btn('se-chip', '−', function () {
                remember();
                st.bars.splice(bar, 1);
                bar = Math.min(bar, st.bars.length - 1);
                changed();
            });
            minus.setAttribute('aria-label', tx('strum.togli_battuta'));
            minus.disabled = st.bars.length <= 1;
            barsRow.appendChild(plus);
            barsRow.appendChild(minus);
            drawGrid();
            paintTabs();
            sub.textContent = '';
            [st.meter, n + ' ' + tx('strum.passi').toLowerCase()].forEach(function (t) {
                sub.appendChild(el('span', 'se-pill', t));
            });
            if (dotEls.length !== n) {
                dots.textContent = '';
                dotEls = [];
                lastDot = null;
                var per = n / +st.meter.split('/')[0];
                for (var k = 0; k < n; k++) {
                    var dt = el('i', 'se-dot' + (per >= 1 && k % per === 0 ? ' se-dot-beat' : ''));
                    dots.appendChild(dt);
                    dotEls.push(dt);
                }
            }
            undoBtn.disabled = !history.length;
        }

        // la battuta in piccolo: una tacca per passo, alta quanto la forza
        function miniBar(x) {
            var m = el('span', 'se-mini');
            for (var i = 0; i < x.g.length; i++) {
                var c = x.g.charAt(i), t = el('i', c === '.' ? 'se-mini-rest' : FINGER.test(c) ? 'se-mini-finger' : '');
                if (c !== '.') t.style.height = percent(forceOf(x, i)) + '%';
                m.appendChild(t);
            }
            return m;
        }
        function drawGrid() {
            var x = st.bars[bar], n = x.g.length, names = counts(st.meter, n), per = Math.max(1, n / +st.meter.split('/')[0]);
            grid.textContent = '';
            cells = [];
            lastHead = null;
            grid.style.gridTemplateColumns = 'repeat(' + n + ', minmax(' + (n > 12 ? 40 : 46) + 'px, 1fr))';
            for (var i = 0; i < n; i++) (function (i) {
                var beat = Math.floor(i / per), inBeat = i % per;
                var col = el('div', 'se-col' + (/\d/.test(names[i]) ? ' se-beat' : '') + (beat % 2 ? ' se-odd' : '') +
                    (inBeat === 0 ? ' se-first' : '') + (inBeat === Math.ceil(per) - 1 || i === n - 1 ? ' se-last' : ''));
                col.appendChild(el('span', 'se-count', names[i]));
                var pad = btn('se-pad', undefined, function () {
                    remember();
                    var cur = st.bars[bar];
                    cur.g = setAt(cur.g, i, cur.g.charAt(i) === brush ? '.' : brush);
                    if (cur.g.charAt(i) === '.') cur.f = setAt(cur.f, i, '.');
                    changed();
                });
                var lane = el('div', 'se-lane');
                lane.setAttribute('role', 'slider');
                lane.setAttribute('tabindex', '0');
                lane.setAttribute('data-step', String(i));
                lane.setAttribute('aria-label', tx('strum.forza') + ' ' + (i + 1));
                lane.setAttribute('aria-valuemin', '20');
                lane.setAttribute('aria-valuemax', '100');
                var fillBar = el('span', 'se-fill'), num = el('span', 'se-num');
                lane.appendChild(fillBar);
                lane.appendChild(num);
                lane.addEventListener('keydown', function (e) {
                    var step = e.key === 'ArrowUp' ? 1 : e.key === 'ArrowDown' ? -1 : 0;
                    if (!step) return;
                    e.preventDefault();
                    remember();
                    setForce(i, forceOf(st.bars[bar], i) + step);
                    save();
                });
                col.appendChild(pad);
                col.appendChild(lane);
                grid.appendChild(col);
                cells.push({ col: col, pad: pad, lane: lane, fill: fillBar, num: num });
                paintCell(i);
            })(i);
        }
        function paintCell(i) {
            var x = st.bars[bar], c = x.g.charAt(i), cell = cells[i], f = forceOf(x, i), rest = c === '.';
            cell.pad.textContent = '';
            var glyph = glyphSvg(c);
            if (!rest) {                             // la freccia cresce e si illumina con la forza
                glyph.style.transform = 'scale(' + (0.66 + 0.042 * f).toFixed(2) + ')';
                glyph.style.opacity = String((0.42 + 0.065 * f).toFixed(2));
            }
            cell.pad.appendChild(glyph);
            cell.pad.setAttribute('aria-label', (i + 1) + ': ' + gestureName(c));
            cell.col.classList.toggle('se-rest-col', rest);
            cell.col.classList.toggle('se-finger', FINGER.test(c));
            cell.fill.style.transform = 'scaleY(' + (rest ? 0 : percent(f) / 100) + ')';
            cell.num.textContent = rest ? '' : String(percent(f));
            cell.lane.setAttribute('aria-valuenow', String(percent(f)));
        }
        function gestureName(c, which) {
            var out = c;
            GESTURES.forEach(function (g) { g[2].forEach(function (it) { if (it[0] === c) out = tx(it[which || 1]); }); });
            return out;
        }
        function setForce(i, f) {
            var x = st.bars[bar];
            if (x.g.charAt(i) === '.') return false;
            f = Math.max(1, Math.min(9, f));
            if (x.f.charAt(i) === String(f)) return false;
            x.f = setAt(x.f, i, String(f));
            paintCell(i);
            var tab = barsRow.querySelector('[data-bar="' + bar + '"] .se-mini');
            if (tab) tab.replaceWith(miniBar(x));
            return true;
        }
        /* trascinando sulle colonne si disegna la forza, anche attraverso piu' passi */
        var drawing = null;
        function drawAt(e) {
            for (var i = 0; i < cells.length; i++) {
                var r = cells[i].lane.getBoundingClientRect();
                if (e.clientX < r.left - 3 || e.clientX > r.right + 3) continue;
                var f = Math.round((r.bottom - e.clientY) / r.height * 10) - 1;
                if (setForce(i, f)) save();
                return;
            }
        }
        grid.addEventListener('pointerdown', function (e) {
            if (!e.target.closest || !e.target.closest('.se-lane')) return;
            e.preventDefault();
            drawing = e.pointerId;
            if (grid.setPointerCapture) { try { grid.setPointerCapture(e.pointerId); } catch (_) { /* non serve */ } }
            remember();
            panel.classList.add('se-drawing');
            drawAt(e);
        });
        grid.addEventListener('pointermove', function (e) { if (drawing === e.pointerId) drawAt(e); });
        function drawEnd() { drawing = null; panel.classList.remove('se-drawing'); }
        grid.addEventListener('pointerup', drawEnd);
        grid.addEventListener('pointercancel', drawEnd);

        /* il passo che suona: colonna accesa, corde nell'ordine della mano, mano che passa */
        function head_(i) {
            if (lastHead) lastHead.col.classList.remove('se-head-a', 'se-head-b');
            lastHead = i === null ? null : cells[i] || null;
            if (lastHead) lastHead.col.classList.add(flip ? 'se-head-a' : 'se-head-b');
        }
        function dot_(i) {
            if (lastDot) lastDot.classList.remove('se-dot-on');
            lastDot = i === null ? null : dotEls[i] || null;
            if (lastDot) lastDot.classList.add('se-dot-on');
        }
        function hit(c, force) {
            nowGlyph.textContent = '';
            nowGlyph.appendChild(glyphSvg(c));
            nowName.textContent = gestureName(c, 2);
            now.classList.toggle('se-now-finger', FINGER.test(c));
            now.style.setProperty('--se-force', ((force + 1) / 10).toFixed(2));
            now.classList.remove('se-now-a', 'se-now-b');
            now.classList.add(flip ? 'se-now-a' : 'se-now-b');
            var h = stringsOf(c);
            if (!h.s.length) return;
            var ab = flip ? 'a' : 'b', mute = c === 'X' || c === 'x', step = /[123TPBA]/.test(c) ? 0 : c === 'R' ? 34 : 11;
            var glow = (force + 1) / 10;
            strings.forEach(function (l) { l.className = 'se-string'; l.style.animationDelay = ''; });
            h.s.forEach(function (k, order) {
                var l = strings[k];
                l.style.setProperty('--se-force', glow.toFixed(2));
                l.style.animationDelay = order * step + 'ms';
                l.classList.add((mute ? 'se-mute-' : 'se-ring-') + ab);
            });
            hand.style.setProperty('--se-force', glow.toFixed(2));
            flash.style.setProperty('--se-force', glow.toFixed(2));
            hand.className = 'se-hand ' + (/[123TPBA]/.test(c) ? '' : (h.up ? 'se-up-' : 'se-down-') + ab);
            flash.className = 'se-flash se-flash-' + ab;
        }
        function step(m) {
            if (closed) return;
            if (!m || m.style !== 'u' + value || m.slot < 0) { if (!m || m.slot < 0) { head_(null); dot_(null); } return; }
            if (playing && Date.now() - asked > 45000) audition(value);      // il server ferma un'anteprima abbandonata
            flip = !flip;
            var nb = st.bars.length, b = ((m.bar % nb) + nb) % nb;
            if (b !== playBar) { playBar = b; paintTabs(); }
            var c = st.bars[b].g.charAt(m.slot);
            head_(b === bar ? m.slot : null);
            dot_(m.slot);
            if (c && c !== '.') hit(c, forceOf(st.bars[b], m.slot));
        }

        function onKey(e) {
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
        }
        // i tasti dell'editor non comandano il trasporto sotto
        back.addEventListener('keydown', function (e) { if (e.key !== 'Escape' && e.key !== 'Tab') e.stopPropagation(); });
        d.addEventListener('keydown', onKey, true);
        back.addEventListener('pointerdown', function (e) { if (e.target === back) close(); });

        function close() {
            if (closed) return;
            stop();
            closed = true;
            d.removeEventListener('keydown', onKey, true);
            back.remove();
            if (opts.onClose) opts.onClose();
        }

        d.body.appendChild(back);
        paintBrush();
        paint();
        paintPlay();
        play();                      // si sente subito
        playBtn.focus();

        return {
            step: step,
            close: close,
            value: value,
            // modifiche da un altro schermo
            remote: function (styles, origin) {
                if (closed || origin === me) return;
                var mine = styles.filter(function (x) { return x.value === value; })[0];
                if (!mine) { close(); return; }
                if (saving || dirty || drawing !== null) return;
                st = JSON.parse(JSON.stringify(mine));
                bar = Math.min(bar, st.bars.length - 1);
                paint();
            }
        };
    }

    return { METERS: METERS, LEVEL: LEVEL, GESTURES: GESTURES, MAX_BARS: MAX_BARS, forceOf: forceOf, percent: percent, resize: resize,
        counts: counts, starter: starter, freeName: freeName, stringsOf: stringsOf, open: open };
});
