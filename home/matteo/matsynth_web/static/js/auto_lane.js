/* MatSynth - auto_lane.js (automazioni visibili, fase 3: docs/proposte/automazioni-visibili.md 4.1-4.3)
 * Lane delle automazioni di Studio, sotto la riga di una traccia: selettore del controllo (stesso menu dell'editor MIDI),
 * curva a gradini su tutta la traccia (stessa scala e scorrimento delle clip), strumenti Seleziona/Matita/Linea/Cancella e
 * barra di conferma (Annulla / Fatto / Ascolta il tratto), "Valore fisso" sul tratto selezionato e spostamento nel tempo di un gradino.
 * Logica pura in editor_model.js (MS.editorModel); qui solo DOM e gesti. Lo stesso codice serve l'editor MIDI (attach(): la lane
 * del controllo sta al posto della Velocity, con il suo DOM; scala e scorrimento orizzontali sono quelli del piano roll).
 *
 * Regole: un gesto resta dentro la clip in cui parte (la PUT porta quella `clip`); fuori dalle clip non si modifica; niente modifica
 * durante play/record (il motivo e' scritto nella barra, spazio riservato: nulla si sposta); le clip del batterista sono in sola lettura.
 * Leggero per il Pi: una sola richiesta alla volta (curve delle lane aperte, poi l'elenco dei controlli registrati delle tracce
 * in vista, uno ogni ~0,8 s), mai durante il Record; il disegno e' tutto su canvas grandi quanto la parte visibile. */
(function (root) {
    'use strict';
    var MS = root.MatSynth = root.MatSynth || {};
    var i18n = typeof module === 'object' && module.exports ? require('./i18n.js') : MS.i18n;
    var tx = i18n.t, tn = i18n.tn;
    var doc = root.document;

    var LANE_H = 136, BAR_H = 44, CURVE_H = LANE_H - BAR_H, PAD = 4, DRAG_PX = 6, AXIS_PX = 8;
    var LIST_GAP = 800, FIRST_DELAY = 500;
    var TOOLS = [['select', 'fa-mouse-pointer', 'editor.ae_seleziona'], ['pencil', 'fa-pencil-alt', 'editor.ae_matita'],
        ['line', 'fa-chart-line', 'editor.ae_linea'], ['erase', 'fa-eraser', 'editor.ae_cancella']];

    function create(host) {
        var M = host.M, api = host.api;
        var lanes = {}, lists = {}, busy = false, timer = null, menu = null, menuLane = null;
        var FIXED_ICON = 'fa-grip-lines';

        function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
        function setText(n, s) { if (n && n.textContent !== s) n.textContent = s; }
        function rev() { return host.revision ? host.revision() : host.daw().revision; }
        function clipsOf(t) { return host.clipsOf(t) || []; }
        function readonly(c) { return !!(c.readonly || (c.drums && !c.drums.locked)); }   // batterista: solo se bloccata
        // Studio: la curva letta deve essere della revisione corrente; editor: la ricarica la fa l'editor (stessa clip e controllo).
        function ready(L) { return !!L.ctrl && L.curveCtrl === L.ctrl && (L.attached || L.curveRev === rev()); }
        function hOf(L) { return L.attached ? L.curve.clientHeight : CURVE_H; }
        function meta(L) { return { min: L.range[0], max: L.range[1], integer: L.integer }; }
        function step() { return M.autoStep(host.snap()); }
        function view() { return { ppb: host.ppb(), scrollX: host.scrollLeft() }; }
        function moveStep() { return M.moveStep(host.snap()); }
        function ctrlName(L) { return L.ctrl ? (host.ctrlName ? host.ctrlName(L.ctrl) : M.ctrlLabel(L.ctrl)) : ''; }
        // Anteprima di una modifica: come il server delle automazioni (ripristina il valore a `to`), salvo un host che
        // ne ha una sua (traccia Tempo: il tempo nuovo resta).
        function replaced(points, req) { return host.replace ? host.replace(points, req) : M.applyReplace(points, req, req.clipId, req.clipEnd); }

        /* ── DOM ─────────────────────────────────────────────────────── */
        function buildNode(t) {
            var node = doc.createElement('div');
            node.className = 'st-alane'; node.setAttribute('data-alane', t); node.hidden = true;
            var tools = TOOLS.map(function (d) {
                return '<button type="button" class="ed-atool" data-st-atool="' + d[0] + '" aria-pressed="false" title="' + esc(tx(d[2])) + '" aria-label="' + esc(tx(d[2])) + '"><i class="fas ' + d[1] + '" aria-hidden="true"></i></button>';
            }).join('');
            node.innerHTML =
                '<div class="st-ahead">' +
                '<button type="button" class="st-asel" data-st-actl="menu" aria-haspopup="dialog" aria-expanded="false"><span class="st-asel-name"></span><i class="fas fa-caret-down" aria-hidden="true"></i></button>' +
                '<div class="st-ainfo"><span class="st-aval"></span><span class="st-acount"></span></div>' +
                '<div class="st-atools" role="group" aria-label="' + esc(tx('editor.ae_strumenti')) + '">' + tools + '</div>' +
                '</div>' +
                '<div class="st-aview">' +
                '<div class="st-acurve"><canvas aria-hidden="true"></canvas></div>' +
                '<div class="st-abar" role="status" aria-live="polite"><span class="ed-abar-text st-abar-text"></span>' +
                '<button type="button" class="st-btn ed-abar-btn" data-st-abar="fixed" aria-pressed="false" hidden><i class="fas ' + FIXED_ICON + '" aria-hidden="true"></i><span class="st-btn-label st-always">' + esc(tx('editor.ae_valore_fisso')) + '</span></button>' +
                '<button type="button" class="st-btn ed-abar-btn" data-st-abar="cancel"><span class="st-btn-label st-always">' + esc(tx('editor.ae_annulla')) + '</span></button>' +
                '<button type="button" class="st-btn ed-abar-btn" data-st-abar="ok"><i class="fas fa-check" aria-hidden="true"></i><span class="st-btn-label st-always">' + esc(tx('editor.ae_fatto')) + '</span></button>' +
                '<button type="button" class="st-btn ed-abar-btn" data-st-abar="listen"><i class="fas fa-headphones" aria-hidden="true"></i><span class="st-btn-label st-always">' + esc(tx('editor.ae_ascolta')) + '</span></button>' +
                '</div></div>';
            var L = lanes[t] = {
                t: t, node: node, open: false, ctrl: null, points: [], range: [0, 127], integer: true, curveRev: null, curveCtrl: null,
                canvas: node.querySelector('canvas'), curve: node.querySelector('.st-acurve'), raf: 0, w: 0,
                ae: newAe(), emptyKey: 'studio.auto_nessun_evento',
                sel: node.querySelector('.st-asel'), name: node.querySelector('.st-asel-name'), val: node.querySelector('.st-aval'), cnt: node.querySelector('.st-acount'),
                bar: node.querySelector('.st-abar'), barText: node.querySelector('.st-abar-text'), viewEl: node.querySelector('.st-aview'),
                bFixed: node.querySelector('[data-st-abar="fixed"]'), bCancel: node.querySelector('[data-st-abar="cancel"]'), bOk: node.querySelector('[data-st-abar="ok"]'), bListen: node.querySelector('[data-st-abar="listen"]'),
                tools: node.querySelectorAll('[data-st-atool]')
            };
            node.addEventListener('click', function (e) { onClick(L, e); });
            ['pointerdown', 'pointermove', 'pointerup', 'pointercancel'].forEach(function (n) {
                L.curve.addEventListener(n, function (e) { e.stopPropagation(); if (n === 'pointerdown') aeDown(L, e); else if (n === 'pointermove') aeMove(L, e); else aeUp(L, e); });
            });
            L.curve.addEventListener('contextmenu', function (e) { e.preventDefault(); e.stopPropagation(); });
            renderUi(L);
            return node;
        }

        function newAe() { return { tool: 'select', g: null, pending: null, sel: null, lineA: null, fixed: null, done: null, listenTo: null, listenSeen: false }; }

        // Lane gia' presente nella pagina (editor MIDI: al posto della Velocity). refs: curve (elemento dei gesti), canvas, bar, barText,
        // bFixed, bCancel, bOk, bListen, tools (pulsanti degli strumenti), toolsWrap, readout, emptyKey, drawBack/drawFront(ctx, v, w, h).
        // Un'unica lane, attiva solo con un controllo scelto (setCtrl), sempre sulla clip aperta (host.clipsOf = quella sola).
        function attach(refs) {
            var L = lanes.ed = {
                t: 0, node: null, attached: true, single: true, open: false, ctrl: null, points: [], range: [0, 127], integer: true, curveRev: null, curveCtrl: null,
                canvas: refs.canvas, curve: refs.curve, raf: 0, w: 0, ae: newAe(), emptyKey: refs.emptyKey || 'editor.auto_nessun_evento',
                val: refs.readout, bar: refs.bar, barText: refs.barText, toolsWrap: refs.toolsWrap, bFixed: refs.bFixed, bCancel: refs.bCancel, bOk: refs.bOk, bListen: refs.bListen,
                tools: refs.tools, drawBack: refs.drawBack, drawFront: refs.drawFront
            };
            return {
                lane: L,
                setTrack: function (t) { L.t = t; },
                // Controllo scelto (null = lane spenta, torna la Velocity); la curva si azzera e va riletta (setCurve).
                setCtrl: function (id) { setCtrl(L, id); },
                resetCurve: function () { L.points = []; L.curveCtrl = null; L.curveRev = null; },
                setCurve: function (ctrl, body) {
                    var c = M.parseCurve(ctrl, body);
                    L.points = c.points; L.range = c.range; L.integer = c.integer; L.curveCtrl = ctrl;
                    renderUi(L); schedDraw(L);
                },
                curveCtrl: function () { return L.curveCtrl; },
                // Punti gia' pronti (traccia Tempo: dallo stato DAW, senza GET): {beat, value}, scala e interi.
                setPoints: function (points, range, integer) {
                    L.points = M.sortPoints(points); L.range = range || L.range; L.integer = integer !== false; L.curveCtrl = L.ctrl;
                    renderUi(L); schedDraw(L);
                },
                isOpen: function () { return L.open; },
                reset: function () { aeReset(L); },
                render: function () { renderUi(L); },
                draw: function () { if (L.open) draw(L); },
                down: function (e) { aeDown(L, e); }, move: function (e) { aeMove(L, e); }, up: function (e) { aeUp(L, e); },
                tool: function (name) { aeSetTool(L, name); },
                action: function (act) { barAction(L, act); },
                frame: function () { if (L.open) { checkListen(L); renderReadout(L); } },
                readout: function () { renderReadout(L); },
                points: function () { return L.points; }
            };
        }
        function barAction(L, act) {
            if (act === 'cancel') { aeReset(L); renderUi(L); schedDraw(L); }
            else if (act === 'ok') aeSend(L);
            else if (act === 'listen') aeListen(L);
            else if (act === 'fixed') aeToggleFixed(L);
        }

        function onClick(L, e) {
            var b = e.target.closest ? e.target.closest('button') : null;
            if (!b || b.disabled) return;
            if (b.hasAttribute('data-st-actl')) return menuLane === L ? closeMenu() : openMenu(L);
            if (b.hasAttribute('data-st-atool')) return aeSetTool(L, b.getAttribute('data-st-atool'));
            barAction(L, b.getAttribute('data-st-abar'));
        }

        /* ── Apertura e geometria ────────────────────────────────────── */
        function isOpen(t) { return !!(lanes[t] && lanes[t].open); }
        function extra(t) { return isOpen(t) ? LANE_H : 0; }
        function toggle(t) {
            var L = lanes[t];
            if (!L) return;
            L.open = !L.open;
            if (!L.open) { if (menuLane === L) closeMenu(); aeReset(L); }
            host.relayout();
            schedulePump(0);
        }
        function hasRecorded(t) { return !!(lists[t] && lists[t].list.length); }

        // Chiamata da renderTracks: larghezze, visibilita', pallino e stato dei pulsanti Automazione.
        function layout(contentW, viewW) {
            var btns = host.rows.querySelectorAll('[data-st-auto]');
            for (var i = 0; i < btns.length; i++) {
                var t = Number(btns[i].getAttribute('data-st-auto')), on = isOpen(t), rec = hasRecorded(t);
                if (btns[i].getAttribute('aria-pressed') !== String(on)) btns[i].setAttribute('aria-pressed', String(on));
                btns[i].classList.toggle('has-rec', rec);
            }
            Object.keys(lanes).forEach(function (k) {
                var L = lanes[k], show = L.open && !host.hidden(L.t);
                if (L.node.hidden === show) L.node.hidden = !show;
                if (!show) return;
                L.node.style.width = contentW + 'px';
                L.viewEl.style.width = Math.max(1, viewW) + 'px';
                renderUi(L);
            });
        }

        /* ── Rete: una richiesta alla volta ─────────────────────────── */
        function schedulePump(ms) {
            if (timer) clearTimeout(timer);
            timer = setTimeout(pump, ms === undefined ? FIRST_DELAY : ms);
        }
        function pump() {
            timer = null;
            if (busy || !host.visible()) return;
            var r = rev();
            if (r === undefined || r === null || host.transport().is_recording) return;
            var k, L, t;
            for (k in lanes) {
                L = lanes[k];
                if (L.open && L.ctrl && !host.hidden(L.t) && (L.curveCtrl !== L.ctrl || L.curveRev !== r)) return fetchCurve(L, r);
            }
            var cand = [];
            for (k in lanes) if (lanes[k].open && !host.hidden(lanes[k].t)) cand.push(lanes[k].t);
            host.visibleTracks().forEach(function (v) { if (cand.indexOf(v) < 0) cand.push(v); });
            for (var i = 0; i < cand.length; i++) {
                t = cand[i];
                if (!clipsOf(t).length) continue;
                if (!lists[t] || lists[t].rev !== r) return fetchList(t, r);
            }
        }
        function fetchList(t, r) {
            busy = true;
            api.request('GET', '/api/daw/track/' + t + '/automation').then(function (res) {
                busy = false;
                var b = res.ok && res.body ? res.body : {};
                var had = !!lists[t];
                lists[t] = { rev: r, list: res.ok && Array.isArray(b.controllers) ? b.controllers : (lists[t] ? lists[t].list : []) };
                layout(host.contentWidth(), host.viewWidth());
                if (lanes[t] && menuLane === lanes[t]) renderMenu();
                schedulePump(isOpen(t) || !had ? 0 : LIST_GAP);
            });
        }
        function fetchCurve(L, r) {
            busy = true;
            var ctrl = L.ctrl;
            api.request('GET', '/api/daw/track/' + L.t + '/automation/' + ctrl).then(function (res) {
                busy = false;
                var b = res.ok && res.body ? res.body : {};
                if (ctrl === L.ctrl) {
                    if (res.ok) { var c = M.parseCurve(ctrl, b); L.points = c.points; L.range = c.range; L.integer = c.integer; }
                    L.curveCtrl = ctrl; L.curveRev = r;
                    renderUi(L); schedDraw(L);
                }
                schedulePump(0);
            });
        }

        /* ── Menu dei controlli (stesso catalogo dell'editor), sopra tutto: non sposta nulla ── */
        function ensureMenu() {
            if (menu) return;
            menu = doc.createElement('div');
            menu.className = 'st-actl-menu'; menu.hidden = true; menu.setAttribute('role', 'dialog'); menu.setAttribute('aria-label', tx('editor.auto_menu'));
            menu.innerHTML = '<input type="search" class="ed-ctrl-search" placeholder="' + esc(tx('editor.auto_cerca')) + '" aria-label="' + esc(tx('editor.auto_cerca')) + '" autocomplete="off"><div class="ed-ctrl-list"></div>';
            host.root.appendChild(menu);
            menu.querySelector('input').addEventListener('input', renderMenu);
            menu.addEventListener('click', function (e) {
                var b = e.target.closest('[data-st-actl-ctrl]');
                if (b && menuLane) selectCtrl(menuLane, b.getAttribute('data-st-actl-ctrl'));
            });
            menu.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.stopPropagation(); closeMenu(); } });
            doc.addEventListener('pointerdown', function (e) {
                if (menu.hidden || menu.contains(e.target) || (menuLane && menuLane.sel.contains(e.target))) return;
                closeMenu();
            }, true);
        }
        function openMenu(L) {
            ensureMenu();
            closeMenu();
            menuLane = L; menu.hidden = false; L.sel.setAttribute('aria-expanded', 'true');
            menu.querySelector('input').value = '';
            var r = L.sel.getBoundingClientRect(), w = Math.min(360, root.innerWidth - 16);
            menu.style.width = w + 'px';
            menu.style.left = Math.max(8, Math.min(root.innerWidth - w - 8, r.left)) + 'px';
            var below = r.bottom + 4, maxH = Math.max(160, Math.min(root.innerHeight * 0.6, 420));
            menu.style.top = (below + maxH > root.innerHeight - 8 ? Math.max(8, r.top - 4 - maxH) : below) + 'px';
            menu.style.maxHeight = maxH + 'px';
            renderMenu();
            menu.querySelector('input').focus();
        }
        function closeMenu() {
            if (!menu || menu.hidden) return;
            menu.hidden = true;
            if (menuLane) menuLane.sel.setAttribute('aria-expanded', 'false');
            menuLane = null;
        }
        function renderMenu() {
            if (!menu || !menuLane) return;
            var L = menuLane, cat = M.ctrlCatalogue(lists[L.t] ? lists[L.t].list : [], host.isMug(L.t), menu.querySelector('input').value);
            var groups = [['recorded', 'studio.auto_registrati'], ['common', 'editor.auto_comuni'], ['mug73', 'editor.auto_mug73'], ['other', 'editor.auto_altri_cc']];
            var list = menu.querySelector('.ed-ctrl-list'), any = false;
            list.textContent = '';
            groups.forEach(function (g) {
                var items = cat[g[0]];
                if (!items.length) return;
                any = true;
                var h = doc.createElement('div'); h.className = 'ed-ctrl-group'; h.textContent = tx(g[1]); list.appendChild(h);
                items.forEach(function (it) {
                    var b = doc.createElement('button');
                    b.type = 'button'; b.className = 'ed-ctrl-item'; b.setAttribute('data-st-actl-ctrl', it.id); b.setAttribute('aria-pressed', String(it.id === L.ctrl));
                    if (it.count !== undefined) { var dot = doc.createElement('span'); dot.className = 'ed-dot'; dot.setAttribute('aria-hidden', 'true'); b.appendChild(dot); }
                    b.appendChild(doc.createTextNode(it.label));
                    if (it.count !== undefined) { var c = doc.createElement('span'); c.className = 'ed-ctrl-count'; c.textContent = tn('editor.auto_eventi', it.count); b.appendChild(c); }
                    list.appendChild(b);
                });
            });
            if (!any) { var e = doc.createElement('div'); e.className = 'ed-ctrl-empty'; e.textContent = tx('editor.auto_nessun_risultato'); list.appendChild(e); }
        }
        function selectCtrl(L, id) {
            closeMenu();
            if (id === L.ctrl) return;
            setCtrl(L, id);
            renderUi(L); schedDraw(L); schedulePump(0);
        }

        /* ── Stato mostrato nella parte sinistra e nella barra ───────── */
        function singleClip(L) { return L.single ? (clipsOf(L.t)[0] || null) : null; }
        function block(L) {
            if (host.recording()) return tx('editor.ae_fermo_record');
            if (host.transport().is_playing) return tx('editor.ae_fermo_play');
            if (!L.ctrl) return tx('studio.auto_scegli');
            if (L.single) {
                var c = singleClip(L);
                if (!c) return tx('editor.ae_senza_clip');
                if (readonly(c)) return tx('editor.ae_clip_batteria');
            }
            if (host.busy() || !ready(L)) return tx('editor.ae_attendi');
            return null;
        }
        function hint(L) {
            var ae = L.ae;
            if (ae.fixed) return tx('editor.ae_hint_fixed');
            if (ae.tool === 'line' && ae.lineA) return tx('editor.ae_hint_line_end');
            if (ae.tool === 'pencil') return tx('editor.ae_hint_pencil');
            if (ae.tool === 'line') return tx('editor.ae_hint_line');
            if (ae.tool === 'erase') return tx('editor.ae_hint_erase');
            return tx('editor.ae_hint_select');
        }
        function toolId(b) { return b.getAttribute('data-st-atool') || b.getAttribute('data-ed-atool'); }
        function renderUi(L) {
            var ae = L.ae;
            if (L.attached) {                                                   // fila e barra sempre nel layout: nulla si sposta
                if (L.bar) L.bar.classList.toggle('is-on', L.open);
                if (L.toolsWrap) L.toolsWrap.classList.toggle('is-off', !L.open);
            }
            if (!L.open) return;
            var bl = block(L), name = ctrlName(L), text, strong = false;
            if (L.name) setText(L.name, L.ctrl ? name : tx('studio.auto_scegli'));
            if (L.cnt) {
                var n = ready(L) ? L.points.length : (lists[L.t] && L.ctrl ? ((lists[L.t].list.filter(function (c) { return c.ctrl === L.ctrl; })[0] || {}).count || 0) : 0);
                setText(L.cnt, L.ctrl ? tn('editor.auto_eventi', n) : '');
            }
            var range = ae.pending || (ae.g && ae.g.from !== undefined && ae.g.moved ? ae.g : null);
            if (bl) text = bl;
            else if (ae.pending) {
                var pm = ae.pending.move;
                text = pm ? tx('editor.ae_sposta', { ctrl: name, a: host.fmtBeat(pm.from), b: host.fmtBeat(pm.to) })
                    : tx(ae.pending.points.length ? 'editor.ae_sostituisce' : 'editor.ae_toglie', { ctrl: name, a: host.fmtBeat(ae.pending.from), b: host.fmtBeat(ae.pending.to) });
                strong = true;
            }
            else if (ae.g && range) { text = tx('editor.ae_selezione', { a: host.fmtBeat(range.from), b: host.fmtBeat(range.to) }); strong = true; }
            else if (ae.done) { text = tx('editor.ae_dopo'); strong = true; }
            else if (ae.fixed) { text = tx('editor.ae_hint_fixed'); strong = true; }
            else if (ae.sel) { text = tx('editor.ae_selezione', { a: host.fmtBeat(ae.sel.from), b: host.fmtBeat(ae.sel.to) }); strong = true; }
            else text = hint(L);
            setText(L.barText, text);
            L.barText.classList.toggle('is-strong', strong && !bl);
            L.barText.title = text;
            var pend = !!ae.pending && !ae.g;
            L.bCancel.hidden = !pend; L.bOk.hidden = !pend;
            L.bListen.hidden = !(ae.done && !ae.pending && !ae.g);
            L.bFixed.hidden = !((ae.sel || ae.fixed) && !ae.pending && (!ae.g || ae.g.kind === 'fixed'));   // "Valore fisso": solo con un tratto selezionato
            L.bFixed.setAttribute('aria-pressed', String(!!ae.fixed));
            L.bFixed.disabled = !!bl;
            L.bOk.disabled = !!bl; L.bListen.disabled = !!bl;
            for (var i = 0; i < L.tools.length; i++) {
                var tl = L.tools[i];
                tl.setAttribute('aria-pressed', String(toolId(tl) === ae.tool));
                tl.disabled = !!bl;
                tl.title = bl || tl.getAttribute('aria-label');
            }
            L.curve.classList.toggle('is-edit', !bl);
        }
        // Valore al cursore (o alla testina) nelle unita' del controllo: a ogni fotogramma, ma il testo cambia solo se serve.
        function renderReadout(L) {
            if (!L.open || (L.node && L.node.hidden) || !L.val) return;
            if (!L.ctrl || !ready(L)) { setText(L.val, ''); return; }
            var beat = !host.transport().is_playing && host.cursorBeat() !== null ? host.cursorBeat() : host.posBeat();
            setText(L.val, tx('editor.auto_valore', { value: M.formatValue(M.valueAt(L.points, beat), L.integer), pos: host.fmtBeat(beat) }));
        }
        function frame() {
            Object.keys(lanes).forEach(function (k) {
                var L = lanes[k];
                if (!L.open) return;
                checkListen(L); renderReadout(L);
            });
        }

        /* ── Disegno ─────────────────────────────────────────────────── */
        function schedDraw(L) {
            if (!L.open) return;
            if (L.attached && host.requestDraw) return host.requestDraw();      // l'editor ridisegna tutto in un fotogramma
            if (L.raf) return;
            L.raf = root.requestAnimationFrame(function () { L.raf = 0; draw(L); });
        }
        function drawAll() { Object.keys(lanes).forEach(function (k) { var L = lanes[k]; if (L.open && !L.attached && !L.node.hidden) draw(L); }); }

        function strokeCurve(ctx, points, v, w, h, lo, hi, color, width, dash, dots) {
            var g = M.stepPath(points, v, w, h, lo, hi, PAD);
            if (!g.path.length) return;
            ctx.save();
            ctx.strokeStyle = color; ctx.lineWidth = width; ctx.lineJoin = 'round'; ctx.setLineDash(dash || []);
            ctx.beginPath();
            g.path.forEach(function (p, i) { if (i) ctx.lineTo(p[0], p[1]); else ctx.moveTo(p[0], p[1]); });
            ctx.stroke();
            ctx.restore();
            if (dots) { ctx.fillStyle = color; g.dots.forEach(function (p) { ctx.beginPath(); ctx.arc(p[0], p[1], 3, 0, 6.2832); ctx.fill(); }); }
        }

        function draw(L) {
            var w = L.curve.clientWidth, h = hOf(L);
            if (w < 2 || h < 2) return;
            var dpr = Math.min(2, root.devicePixelRatio || 1), cv = L.canvas;
            if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
                cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); cv.style.width = w + 'px'; cv.style.height = h + 'px';
            }
            var ctx = cv.getContext('2d'), v = view(), ae = L.ae;
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            ctx.fillStyle = '#0d0d14'; ctx.fillRect(0, 0, w, h);
            if (L.drawBack) L.drawBack(ctx, v, w, h);
            else {
                var color = host.color(L.t);
                clipsOf(L.t).forEach(function (c) {                              // zone delle clip in trasparenza (batteria: piu' scura)
                    var x0 = Math.max(0, M.beatToX(v, c.start_beat)), x1 = Math.min(w, M.beatToX(v, c.end_beat));
                    if (x1 <= x0) return;
                    ctx.globalAlpha = readonly(c) ? 0.05 : 0.14; ctx.fillStyle = color; ctx.fillRect(x0, 0, x1 - x0, h);
                    ctx.globalAlpha = 0.5; ctx.fillRect(x0, 0, 1, h); ctx.fillRect(x1 - 1, 0, 1, h);
                    ctx.globalAlpha = 1;
                });
            }
            ctx.fillStyle = '#1f1f2e'; ctx.fillRect(0, 3, w, 1); ctx.fillRect(0, h - 4, w, 1);
            var hl = highlight(L);
            if (hl) {
                var hx0 = M.beatToX(v, hl.from), hx1 = M.beatToX(v, hl.to);
                ctx.fillStyle = hl.solid ? 'rgba(0,212,255,0.16)' : 'rgba(255,171,64,0.14)'; ctx.fillRect(hx0, 0, Math.max(1, hx1 - hx0), h);
                ctx.fillStyle = hl.solid ? '#00d4ff' : '#ffab40'; ctx.fillRect(hx0, 0, 1, h); ctx.fillRect(hx1 - 1, 0, 1, h);
            }
            if (L.drawFront) L.drawFront(ctx, v, w, h);
            var lo = L.range[0], hi = L.range[1], ok = ready(L);
            ctx.font = '9px sans-serif'; ctx.textBaseline = 'top'; ctx.fillStyle = '#9a9cb0';
            if (L.ctrl) {
                ctx.fillText(M.formatValue(hi, L.integer), 3, 5);
                ctx.textBaseline = 'bottom'; ctx.fillText(M.formatValue(lo, L.integer), 3, h - 5);
            }
            var preview = ok ? previewPoints(L) : null;
            if (!L.ctrl || (ok && !L.points.length && !preview)) {
                ctx.font = '12px sans-serif'; ctx.textBaseline = 'middle'; ctx.textAlign = 'center';
                ctx.fillText(tx(L.ctrl ? L.emptyKey : 'studio.auto_scegli'), w / 2, h / 2); ctx.textAlign = 'left';
            }
            if (ok && L.points.length) {
                if (preview) strokeCurve(ctx, L.points, v, w, h, lo, hi, '#6b6e86', 1.5, [5, 4], false);
                else strokeCurve(ctx, L.points, v, w, h, lo, hi, '#00d4ff', 1.5, null, true);
            }
            if (preview) strokeCurve(ctx, preview, v, w, h, lo, hi, '#00d4ff', 2, null, true);
            if (ae.lineA && !ae.g) {
                ctx.fillStyle = '#ffab40'; ctx.beginPath(); ctx.arc(M.beatToX(v, ae.lineA.beat), M.valueToY(ae.lineA.value, meta(L), h, PAD), 5, 0, 6.2832); ctx.fill();
            }
            drawFixed(L, ctx, v, w, h);
            drawLabel(L, ctx, v, w, h);
        }

        // Maniglia orizzontale del "Valore fisso": linea sul tratto selezionato, all'altezza del valore, con un pomello.
        function drawFixed(L, ctx, v, w, h) {
            var f = L.ae.fixed;
            if (!f || L.ae.pending) return;
            var g = L.ae.g, val = g && g.kind === 'fixed' ? g.value : f.value;
            var x0 = Math.max(0, M.beatToX(v, f.from)), x1 = Math.min(w, M.beatToX(v, f.to));
            if (x1 <= x0) return;
            var y = M.valueToY(val, meta(L), h, PAD), cx = (x0 + x1) / 2;
            ctx.save();
            ctx.strokeStyle = '#ffab40'; ctx.lineWidth = 3; ctx.lineCap = 'round';
            ctx.beginPath(); ctx.moveTo(x0 + 2, y); ctx.lineTo(x1 - 2, y); ctx.stroke();
            ctx.fillStyle = '#ffab40'; ctx.beginPath(); ctx.arc(cx, y, 8, 0, 6.2832); ctx.fill();
            ctx.fillStyle = '#0d0d14'; ctx.fillRect(cx - 4, y - 3, 8, 2); ctx.fillRect(cx - 4, y + 1, 8, 2);
            ctx.restore();
        }

        /* ── Modifica della curva ────────────────────────────────────── */
        function aeReset(L) { var ae = L.ae; ae.g = null; ae.pending = null; ae.sel = null; ae.lineA = null; ae.fixed = null; ae.done = null; }
        function setCtrl(L, id) {
            L.ctrl = id; L.points = []; L.curveCtrl = null; L.curveRev = null;
            L.range = id ? M.ctrlRange(id) : [0, 127]; L.integer = id ? !/^m73:/.test(id) : true;
            if (L.attached) L.open = !!id;
            aeReset(L);
        }
        function clipById(t, id) { var c = clipsOf(t); for (var i = 0; i < c.length; i++) if (c[i].id === id) return c[i]; return null; }
        // Clip che contiene il beat (le sovrapposte: la prima), o null: fuori dalle clip non si modifica.
        function clipAt(t, beat) {
            var c = clipsOf(t);
            for (var i = 0; i < c.length; i++) if (beat >= c[i].start_beat && beat < c[i].end_beat) return c[i];
            return null;
        }
        function laneValue(L, y) { return M.yToValue(y, meta(L), hOf(L), PAD); }
        function laneBeat(x) { return M.xToBeat(view(), x); }
        function local(L, e) { var r = L.curve.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; }

        function currentReq(L) {
            var ae = L.ae, g = ae.g;
            if (!g) return ae.pending;
            var clip = [Number(g.clip.start_beat), Number(g.clip.end_beat)], mt = meta(L), req = null;
            if (g.kind === 'step') {
                if (!g.moved) req = null;
                else if (g.axis === 'h') req = M.moveStepPoints(L.points, g.idx, g.rawBeat, clip, moveStep());
                else req = M.stepEdit(L.points, g.idx, g.value, clip, mt);
            }
            else if (g.kind === 'pencil') req = M.pencilPoints(g.samples, step(), clip, mt);
            else if (g.kind === 'line') req = g.moved || g.hadA ? M.rampPoints(g.a, g.b, step(), clip, mt) : null;
            else if (g.kind === 'fixed') req = g.moved ? M.fixedValuePoints(ae.fixed.from, ae.fixed.to, g.value, clip, mt) : null;
            else return ae.pending;
            if (req) { req.clipId = g.clip.id; req.clipEnd = clip[1]; }
            return req;
        }
        function previewPoints(L) {
            var req = currentReq(L);
            return req ? replaced(L.points, req) : null;
        }
        function highlight(L) {
            var ae = L.ae, g = ae.g;
            if (g && (g.kind === 'range' || g.kind === 'erase') && g.moved && g.from !== undefined) return { from: g.from, to: g.to, solid: g.kind === 'range' };
            if (g && g.kind === 'fixed' && ae.fixed) return { from: ae.fixed.from, to: ae.fixed.to, solid: true };
            if (g) return null;
            if (ae.pending) return { from: ae.pending.from, to: ae.pending.to, solid: false };
            if (ae.fixed) return { from: ae.fixed.from, to: ae.fixed.to, solid: true };
            if (ae.sel) return { from: ae.sel.from, to: ae.sel.to, solid: true };
            if (ae.done) return { from: ae.done.from, to: ae.done.to, solid: true };
            return null;
        }
        function drawLabel(L, ctx, v, w, h) {
            var g = L.ae.g;
            if (!g || g.x === undefined || (g.kind !== 'step' && g.kind !== 'pencil' && g.kind !== 'line' && g.kind !== 'fixed')) return;
            if (g.kind === 'step' && !g.moved) return;
            var val = g.kind === 'step' || g.kind === 'fixed' ? g.value : laneValue(L, g.y), beat = M.snapFloor(laneBeat(g.x), step());
            if (g.kind === 'fixed') beat = L.ae.fixed.from;
            else if (g.kind === 'step' && g.axis === 'h') { var rq = currentReq(L); beat = rq && rq.move ? rq.move.to : L.points[g.idx].beat; }
            var text = tx('editor.ae_etichetta', { ctrl: ctrlName(L), value: M.formatValue(val, L.integer), pos: host.fmtBeat(beat) });
            ctx.font = '600 12px sans-serif'; ctx.textBaseline = 'middle'; ctx.textAlign = 'left';
            var tw = ctx.measureText(text).width + 12;
            var lx = Math.max(2, Math.min(w - tw - 2, g.x - tw / 2)), ly = g.y + 26 > h - 12 ? g.y - 26 : g.y + 26;
            ly = Math.max(12, Math.min(h - 12, ly));
            ctx.fillStyle = 'rgba(15,15,24,0.92)'; ctx.fillRect(lx, ly - 10, tw, 20);
            ctx.strokeStyle = '#00d4ff'; ctx.lineWidth = 1; ctx.strokeRect(lx + 0.5, ly - 9.5, tw - 1, 19);
            ctx.fillStyle = '#ffffff'; ctx.fillText(text, lx + 6, ly);
        }

        function aeSetTool(L, tool) {
            var ae = L.ae;
            if (tool === 'erase' && ae.sel) {                                  // Cancella sul tratto selezionato
                var s = ae.sel; ae.tool = 'erase';
                return aeSetPending(L, { from: s.from, to: s.to, points: [], clipId: s.clipId, clipEnd: s.clipEnd });
            }
            ae.tool = tool; ae.fixed = null; if (tool !== 'line') ae.lineA = null;
            renderUi(L); schedDraw(L);
        }
        // "Valore fisso": la maniglia compare sul tratto selezionato, al valore che la curva ha all'inizio del tratto.
        function aeToggleFixed(L) {
            var ae = L.ae;
            if (ae.fixed) { ae.fixed = null; renderUi(L); schedDraw(L); return; }
            if (!ae.sel || block(L)) return;
            var cur = M.valueAt(L.points, ae.sel.from);
            ae.tool = 'select';
            ae.fixed = { from: ae.sel.from, to: ae.sel.to, clipId: ae.sel.clipId, clipEnd: ae.sel.clipEnd, value: cur !== null ? cur : M.quantValue((L.range[0] + L.range[1]) / 2, meta(L)) };
            renderUi(L); schedDraw(L);
        }
        function aeSetPending(L, req) {
            var ae = L.ae;
            ae.g = null; ae.lineA = null; ae.sel = null; ae.fixed = null; ae.done = null;
            ae.pending = req && req.to > req.from ? req : null;
            if (!ae.pending) host.showReason(tx('editor.ae_nessun_cambio'));
            renderUi(L); schedDraw(L);
        }

        function aeDown(L, e) {
            var ae = L.ae;
            if (block(L)) return;
            if (e.button !== undefined && e.button !== 0) return;
            var p = local(L, e), beat = laneBeat(p.x), clip = clipAt(L.t, beat), h = hOf(L);
            if (!clip) { if (!L.single) host.showReason(tx('studio.auto_fuori_clip')); return; }          // fuori dalle clip: nessun gesto
            if (readonly(clip)) { host.showReason(tx('editor.ae_clip_batteria')); return; }
            e.preventDefault();
            try { L.curve.setPointerCapture(e.pointerId); } catch (_e) { /* ignorato */ }
            var g = { kind: ae.tool, clip: clip, x0: p.x, y0: p.y, x: p.x, y: p.y, moved: false, b0: beat };
            var fx = ae.fixed;
            if (fx && ae.tool === 'select' && clipById(L.t, fx.clipId) && p.x >= M.beatToX(view(), fx.from) - 12 && p.x <= M.beatToX(view(), fx.to) + 12 &&
                Math.abs(M.valueToY(fx.value, meta(L), h, PAD) - p.y) <= 24) {      // presa della maniglia del valore fisso
                g.kind = 'fixed'; g.clip = clipById(L.t, fx.clipId); g.value = fx.value;
                ae.g = g;
                renderUi(L); schedDraw(L);
                return;
            }
            ae.done = null; ae.fixed = null;
            if (ae.tool === 'pencil') { ae.pending = null; ae.sel = null; }
            if (ae.tool === 'select') {
                var idx = M.stepIndexAt(L.points, beat), pt = L.points[idx];
                if (pt && pt.beat >= clip.start_beat - 1e-9 && Math.abs(M.valueToY(pt.value, meta(L), h, PAD) - p.y) <= 24) { g.kind = 'step'; g.idx = idx; g.value = pt.value; g.axis = null; g.rawBeat = pt.beat; }
                else g.kind = 'range';
            } else if (ae.tool === 'pencil') {
                g.samples = [{ beat: beat, value: laneValue(L, p.y) }];
            } else if (ae.tool === 'line') {
                if (ae.lineA && ae.lineA.clipId !== clip.id) ae.lineA = null;          // la rampa non attraversa le clip
                g.hadA = !!ae.lineA;
                g.a = ae.lineA || { beat: beat, value: laneValue(L, p.y), clipId: clip.id };
                g.b = { beat: beat, value: laneValue(L, p.y) };
            }
            ae.g = g;
            renderUi(L); schedDraw(L);
        }

        function aeMove(L, e) {
            var g = L.ae.g;
            if (!g) return;
            var p = local(L, e), c0 = Number(g.clip.start_beat), c1 = Number(g.clip.end_beat), st = step();
            g.x = p.x; g.y = p.y;
            var thr = g.kind === 'step' ? AXIS_PX : DRAG_PX, dx = p.x - g.x0, dy = p.y - g.y0;
            if (!g.moved && Math.abs(dx) < thr && Math.abs(dy) < thr) { schedDraw(L); return; }
            if (!g.moved) {
                if (g.kind !== 'fixed') { L.ae.pending = null; if (g.kind !== 'range') L.ae.sel = null; }
                if (g.kind === 'step') g.axis = Math.abs(dx) > Math.abs(dy) ? 'h' : 'v';        // l'asse si decide con i primi ~8 px
            }
            g.moved = true;
            var beat = laneBeat(p.x), inClip = beat >= c0 && beat < c1;
            if (g.kind === 'step') {
                if (g.axis === 'h') g.rawBeat = L.points[g.idx].beat + dx / host.ppb();
                else g.value = laneValue(L, p.y);
            }
            else if (g.kind === 'fixed') g.value = laneValue(L, p.y);
            else if (g.kind === 'pencil') {
                if (inClip) {
                    var last = g.samples[g.samples.length - 1], val = laneValue(L, p.y);
                    var gap = beat - last.beat, n = Math.min(512, Math.floor(Math.abs(gap) / (st / 2)));
                    for (var i = 1; i <= n; i++) g.samples.push({ beat: last.beat + gap * i / (n + 1), value: M.quantValue(last.value + (val - last.value) * i / (n + 1), meta(L)) });
                    g.samples.push({ beat: beat, value: val });
                }
            } else if (g.kind === 'line') {
                g.b = { beat: Math.max(c0, Math.min(c1 - 1e-6, beat)), value: laneValue(L, p.y) };
            } else if (g.kind === 'range' || g.kind === 'erase') {
                var lo = Math.min(g.b0, beat), hi = Math.max(g.b0, beat);
                var rg = M.clampToClip(M.snapFloor(lo, st), Math.max(M.snapCeil(hi, st), M.snapFloor(lo, st) + st), [c0, c1]);
                if (rg) { g.from = rg[0]; g.to = rg[1]; }
            }
            renderUi(L); schedDraw(L);
        }

        function aeUp(L, e) {
            var ae = L.ae, g = ae.g;
            if (!g) return;
            if (e.type === 'pointercancel') { ae.g = null; renderUi(L); schedDraw(L); return; }
            var req = null, cid = g.clip.id, cend = Number(g.clip.end_beat);
            if (g.kind === 'step') {
                var old = L.points[g.idx];
                req = g.moved && old && (g.axis === 'h' || g.value !== old.value) ? currentReq(L) : null;
                ae.g = null;
                if (g.moved) return aeSetPending(L, req);
            } else if (g.kind === 'fixed') {
                req = g.moved ? currentReq(L) : null;
                ae.g = null;
                if (g.moved) return aeSetPending(L, req);
            } else if (g.kind === 'pencil') {
                req = currentReq(L); ae.g = null;
                return aeSetPending(L, req);
            } else if (g.kind === 'line') {
                if (g.moved || g.hadA) { req = currentReq(L); ae.g = null; return aeSetPending(L, req); }
                ae.g = null; ae.lineA = g.a;                                  // primo tocco: manca ancora la fine
            } else if (g.kind === 'range') {
                ae.g = null;
                ae.sel = g.moved && g.from !== undefined ? { from: g.from, to: g.to, clipId: cid, clipEnd: cend } : null;
            } else if (g.kind === 'erase') {
                ae.g = null;
                if (g.moved && g.from !== undefined) return aeSetPending(L, { from: g.from, to: g.to, points: [], clipId: cid, clipEnd: cend });
            }
            renderUi(L); schedDraw(L);
        }

        function aeSend(L) {
            var ae = L.ae, req = ae.pending, ctrl = L.ctrl;
            if (!req || block(L)) return;
            // `host.send(req)`: l'host manda la modifica a modo suo (traccia Tempo); altrimenti la PUT dell'automazione.
            var sent = host.send ? host.send(req) : host.edit(M.automationRequest(L.t, ctrl, req.clipId, rev(), req));
            sent.then(function (res) {
                if (!res) { renderUi(L); return; }
                if (res.ok) {
                    if (L.ctrl === ctrl) L.points = replaced(L.points, req);
                    ae.pending = null; ae.done = { from: req.from, to: req.to };
                } else if (res.error && res.error.code === 'REVISION_CONFLICT') ae.pending = null;
                renderUi(L); schedDraw(L);
                if (!L.attached) schedulePump(200);
            });
            renderUi(L);
        }

        // Ascolta il tratto: Play da una battuta prima; si ferma quando la posizione supera la fine (controllo a ogni fotogramma).
        function aeListen(L) {
            var ae = L.ae, d = ae.done;
            if (!d || block(L)) return;
            var from = Math.max(0, d.from - (host.barBeats ? host.barBeats() : host.beatsPerMeasure()));   // una battuta (7/8: 3.5 quarti)
            host.seekPlay(from).then(function (ok) { if (ok) { ae.listenTo = d.to; ae.listenSeen = false; } });
        }
        function checkListen(L) {
            var ae = L.ae;
            if (ae.listenTo === null) return;
            if (!host.transport().is_playing) { if (ae.listenSeen) ae.listenTo = null; return; }
            if (host.posBeat() < ae.listenTo) { ae.listenSeen = true; return; }
            if (ae.listenSeen) { ae.listenTo = null; host.stop(); }
        }

        return {
            buildNode: buildNode, attach: attach, toggle: toggle, isOpen: isOpen, extra: extra, layout: layout, draw: drawAll, frame: frame,
            refresh: function () { schedulePump(); },
            hasRecorded: hasRecorded, closeMenu: closeMenu,
            debug: function (t) { return lanes[t]; }
        };
    }

    MS.autoLane = { create: create, LANE_H: LANE_H, BAR_H: BAR_H };
    if (typeof module === 'object' && module.exports) module.exports = MS.autoLane;
})(typeof window !== 'undefined' ? window : this);
