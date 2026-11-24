/* MatSynth - settings.js (fase ui-offline-settings)
 * Pannello Impostazioni della shell: Connessione, Audio e hardware, MIDI (porte e alias), Modalita' MIDI.
 * (Il SoundFont si gestisce in Libreria > SoundFont, ui-live: qui un rimando per i vecchi link.)
 *
 * Regole:
 *  - Nessuna richiesta all'avvio della pagina: i dati si leggono solo quando il pannello si apre o si cambia
 *    scheda (nessun polling; sul Pi Zero 2 W ogni timer costa). L'unico ciclo temporizzato e' l'attesa del
 *    riavvio, limitata nel tempo e attiva solo dopo una richiesta esplicita.
 *  - Ogni azione passa da MatSynth.api.request e mostra l'esito reale: timeout/rete = "esito non confermato",
 *    mai successo. Una risposta 200 a "salva e riavvia" dice solo che il riavvio e' STATO RICHIESTO: il
 *    backend lo esegue in un thread dopo 1 s e non ne riporta l'esito (sudo puo' fallire), quindi l'esito si
 *    deduce osservando che il servizio sparisce e ritorna (evaluateRestart).
 *  - Le funzioni pure (sotto) non toccano DOM/rete e sono provate con `node --test tests/js`. */
(function (root, factory) {
    'use strict';
    var mod = factory(root);
    if (typeof module === 'object' && module.exports) module.exports = mod;
    if (typeof window !== 'undefined' && root === window) {
        root.MatSynth = root.MatSynth || {};
        root.MatSynth.settings = mod;
        mod.init();
    }
})(typeof window !== 'undefined' ? window : this, function (root) {
    'use strict';

    /* ══════════════════ Parte pura ══════════════════ */

    var ALIAS_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;          // stessa regola di midi_router.ALIAS_RE
    var RESTART_DOWN_WAIT_MS = 20000;   // oltre questo tempo senza che il servizio sparisca: riavvio NON confermato
    var RESTART_TOTAL_MS = 90000;       // oltre questo tempo senza che torni: ancora irraggiungibile
    var SECTIONS = [
        { id: 'connessione', title: 'Connessione' },
        { id: 'audio', title: 'Audio e hardware' },
        { id: 'midi', title: 'MIDI' },
        { id: 'modalita', title: 'Modalità' }
    ];

    function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }

    function validateAlias(alias) {
        if (typeof alias !== 'string' || !alias) return 'Inserisci un nome breve (alias).';
        if (!ALIAS_RE.test(alias)) return 'Alias non valido: usa 1-32 caratteri tra minuscole, cifre e trattino, senza iniziare con il trattino.';
        return null;
    }

    // Etichette di 3.5.
    var PORT_STATUS = {
        available: { label: 'disponibile', tone: 'ok' },
        missing: { label: 'assente', tone: 'warn' },
        ambiguous: { label: 'ambigua', tone: 'warn' },
        unbound: { label: 'non associato', tone: 'dim' },
        offline: { label: 'errore', tone: 'error' }
    };
    function portStatusInfo(status) {
        return PORT_STATUS[status] || { label: status ? String(status) : 'sconosciuto', tone: 'dim' };
    }

    function descriptorLabel(d) {
        if (!isObj(d)) return 'Non associato';
        var c = d.client || '', p = d.port || '';
        if (c && p && c !== p) return c + ' · ' + p;
        return c || p || 'Non associato';
    }

    var EXCLUDED_LABEL = { system: 'di sistema', through: 'Midi Through', own: 'porta interna di MatSynth' };

    // Opzioni per associare un alias a una porta reale. Le uscite interne (FluidSynth) non si propongono
    // come esterne (3.4). Le porte escluse compaiono solo se la lista e' stata chiesta con ?all=1.
    function portChoices(ports, direction, alias) {
        var list = isObj(ports) && Array.isArray(ports[direction === 'output' ? 'outputs' : 'inputs'])
            ? ports[direction === 'output' ? 'outputs' : 'inputs'] : [];
        var out = [];
        list.forEach(function (p) {
            if (!isObj(p) || typeof p.name !== 'string') return;
            if (direction === 'output' && p.internal) return;
            var label = descriptorLabel(p.descriptor) || p.name;
            if (p.excluded) label += ' (' + (EXCLUDED_LABEL[p.excluded] || 'esclusa') + ')';
            var aliases = Array.isArray(p.aliases) ? p.aliases : [];
            out.push({ value: p.name, label: label, selected: aliases.indexOf(alias) >= 0 });
        });
        return out;
    }

    function deviceBody(direction, portName) {
        var body = {};
        body[direction] = portName ? { from_port: portName } : null;
        return body;
    }

    function modeLabel(m) { return m === 'managed' ? 'Managed' : m === 'legacy' ? 'Legacy' : '—'; }

    function modeView(info) {
        var eff = isObj(info) ? info.effective : null;
        var conf = isObj(info) ? info.configured : null;
        var restart = !!(isObj(info) && info.restart_required);
        var line = 'In uso: ' + modeLabel(eff) + ' · Configurata: ' + modeLabel(conf);
        if (restart) line += ' · riavvio necessario per applicarla';
        return { effective: eff, configured: conf, restartRequired: restart, line: line };
    }

    function cleanIps(list) {
        return (Array.isArray(list) ? list : []).filter(function (x) { return typeof x === 'string' && x; });
    }

    // Indirizzi di accesso. `loc` = {protocol, port}. Non e' un test di connettivita': sono gli indirizzi che
    // il Pi dichiara di avere (hostname -I).
    function networkView(body, loc) {
        loc = loc || {};
        var proto = loc.protocol || 'http:';
        var port = loc.port ? ':' + loc.port : '';
        var host = isObj(body) && typeof body.hostname === 'string' && body.hostname ? body.hostname : '';
        var addresses = cleanIps(isObj(body) ? body.ips : []).map(function (ip) {
            var h = ip.indexOf(':') >= 0 ? '[' + ip + ']' : ip;
            return { ip: ip, url: proto + '//' + h + port + '/' };
        });
        return {
            hostname: host,
            mdns: host ? host + '.local' : '',
            mdnsUrl: host ? proto + '//' + host + '.local' + port + '/' : '',
            addresses: addresses,
            hasNetwork: addresses.length > 0
        };
    }

    // Elenco schede (/api/audio_devices) o tastiere ALSA (/api/midi_devices): stessa forma {devices:[{id,name}], current}.
    function deviceListView(body) {
        var options = [];
        if (isObj(body) && Array.isArray(body.devices)) {
            body.devices.forEach(function (d) {
                if (isObj(d) && d.id !== undefined && d.id !== null && d.id !== '') {
                    options.push({ id: String(d.id), name: String(d.name || d.id) });
                }
            });
        }
        var current = isObj(body) && body.current ? String(body.current) : '';
        var known = options.some(function (o) { return o.id === current; });
        return { options: options, current: current, currentMissing: !!current && !known };
    }

    // Un riavvio ferma suono e DAW: bloccato durante Play/Record (fuori dal flusso live), avviso se ci sono
    // modifiche non salvate (la sessione DAW e' in RAM del processo che si riavvia).
    function restartGuard(snap) {
        snap = snap || {};
        var t = snap.transport || {};
        var warnings = [];
        if (t.is_recording || t.is_playing) {
            return { blocked: true,
                     reason: (t.is_recording ? 'Registrazione' : 'Riproduzione') + ' in corso: ferma il trasporto prima di riavviare.',
                     warnings: warnings };
        }
        if (snap.project && snap.project.dirty) warnings.push('Il progetto ha modifiche non salvate: andranno perse.');
        if (snap.scene && snap.scene.dirty) warnings.push('La scena ha modifiche non salvate: andranno perse.');
        return { blocked: false, reason: '', warnings: warnings };
    }

    // Esito del riavvio dedotto da cio' che si osserva (vedi intestazione): confermato solo se il servizio e'
    // sparito E ritornato.
    function evaluateRestart(obs) {
        var elapsed = obs.elapsed || 0;
        if (obs.sawDown && obs.up) return 'confirmed';
        if (!obs.sawDown && elapsed >= RESTART_DOWN_WAIT_MS) return 'unconfirmed';
        if (obs.sawDown && !obs.up && elapsed >= RESTART_TOTAL_MS) return 'unreachable';
        return 'waiting';
    }

    // Una richiesta fallita per rete o per server spento conta come "servizio giu'"; un 4xx significa che risponde.
    function isServiceDown(res) {
        if (!res) return true;
        if (res.ok) return false;
        return !!res.unknown_outcome || !res.http || res.http >= 500;
    }

    function errorText(res) {
        if (!res || res.ok) return '';
        var e = res.error || {};
        var msg = e.message || res.message || 'Errore';
        var d = e.details || {};
        if (e.code === 'DEVICE_IN_USE' && Array.isArray(d.parts) && d.parts.length) {
            msg += ' (parti: ' + d.parts.map(function (p) { return Number(p) + 1; }).join(', ') + ')';
        }
        if (res.unknown_outcome) msg += ' Controlla lo stato prima di ripetere l\'azione.';
        return msg;
    }

    // Synth Mug-73 e JACK (campo `engine` di /api/audio_devices; letti da startfluid.sh, sez. 8).
    var ENGINE_RATES = [44100, 48000], ENGINE_PERIODS = [64, 128, 256, 512, 1024], ENGINE_NPERIODS = [2, 3, 4];
    var ENGINE_DEFAULTS = { available: false, mug73_available: false, jack: false, mug73: false, audio_rate: 48000, jack_period: 128, jack_periods: 3, mug73_outputs: '1,2', mug73_level_db: 0 };

    function engineView(body) {
        var e = isObj(body) && isObj(body.engine) ? body.engine : {};
        var v = {};
        Object.keys(ENGINE_DEFAULTS).forEach(function (k) { v[k] = ENGINE_DEFAULTS[k]; });
        v.available = e.available === true;
        v.mug73_available = v.available && e.mug73_available === true;
        v.mug73 = e.mug73 === true;
        v.jack = e.jack === true || v.mug73;
        if (ENGINE_RATES.indexOf(e.audio_rate) >= 0) v.audio_rate = e.audio_rate;
        if (ENGINE_PERIODS.indexOf(e.jack_period) >= 0) v.jack_period = e.jack_period;
        if (ENGINE_NPERIODS.indexOf(e.jack_periods) >= 0) v.jack_periods = e.jack_periods;
        if (typeof e.mug73_outputs === 'string' && /^\d{1,2},\d{1,2}$/.test(e.mug73_outputs)) v.mug73_outputs = e.mug73_outputs;
        if (typeof e.mug73_level_db === 'number' && e.mug73_level_db >= -12 && e.mug73_level_db <= 12) v.mug73_level_db = e.mug73_level_db;
        return v;
    }

    // Latenza di uscita di JACK in ms (periodo x periodi / frequenza), un decimale.
    function latencyMs(period, periods, rate) {
        if (!(period > 0 && periods > 0 && rate > 0)) return 0;
        return Math.round(period * periods / rate * 10000) / 10;
    }

    // Coppie di uscite consecutive di una scheda con `channels` canali ("1,2", "3,4", ...). Con canali
    // sconosciuti (0) resta la sola 1-2; `keep` (il valore salvato) e' sempre tra le scelte.
    function outputPairs(channels, keep) {
        var pairs = [];
        var n = channels >= 2 ? Math.min(channels, 64) : 2;
        for (var a = 1; a + 1 <= n; a += 2) pairs.push(a + ',' + (a + 1));
        if (keep && pairs.indexOf(keep) < 0) pairs.push(keep);
        return pairs;
    }

    // Interruttori JACK e Mug-73: Mug-73 richiede JACK. `changed` = quale e' stato appena toccato.
    function engineSwitches(jack, mug73, changed) {
        if (changed === 'jack' && !jack) mug73 = false;
        if (mug73) jack = true;
        return { jack: !!jack, mug73: !!mug73 };
    }

    // Solo i campi cambiati, nella forma di POST /api/save_hardware.
    function engineChanges(view, form) {
        var body = {};
        if (!view || !form) return body;
        ['jack', 'mug73', 'audio_rate', 'jack_period', 'jack_periods', 'mug73_outputs'].forEach(function (k) {
            if (form[k] !== undefined && form[k] !== view[k]) body[k] = form[k];
        });
        return body;
    }

    // Matrice dei collegamenti audio (GET/POST /api/audio_routes, jack_routes.py). Una riga per coppia di
    // uscite, una colonna per sorgente; {fluidsynth: ["1,2"], mug73: ["3,4"]}.
    var ROUTE_SOURCES = [{ id: 'fluidsynth', label: 'FluidSynth' }, { id: 'mug73', label: 'Mug-73' }];
    var PAIR_RE = /^(\d{1,2}),(\d{1,2})$/;

    function validPair(p) {
        var m = typeof p === 'string' ? PAIR_RE.exec(p) : null;
        return !!m && +m[1] % 2 === 1 && +m[1] < 64 && +m[2] === +m[1] + 1;
    }
    function pairStart(p) { return +p.split(',')[0]; }
    function sortPairs(list) {
        return list.filter(function (p, i) { return list.indexOf(p) === i; }).sort(function (a, b) { return pairStart(a) - pairStart(b); });
    }
    function pairLabel(p) { return p.replace(',', '–'); }

    function routesView(body) {
        var b = isObj(body) ? body : {};
        var j = isObj(b.jack) ? b.jack : {};
        var live = isObj(j.live) ? j.live : {};
        var routes = {};
        var sources = ROUTE_SOURCES.map(function (s) {
            var r = isObj(b.routes) && Array.isArray(b.routes[s.id]) ? b.routes[s.id].filter(validPair) : [];
            routes[s.id] = sortPairs(r);
            var l = isObj(live[s.id]) ? live[s.id] : {};
            return { id: s.id, label: s.label, present: l.present === true,
                     live: Array.isArray(l.pairs) ? sortPairs(l.pairs.filter(validPair)) : [], irregular: l.irregular === true };
        });
        return {
            routes: routes, sources: sources, mug73: b.mug73 === true,
            jack: { running: j.running === true, rate: +j.rate || 0, buffer: +j.buffer || 0, outputs: +j.outputs || 0 }
        };
    }

    // Righe della matrice: le coppie della scheda (JACK attivo: uscite reali; altrimenti i canali della scheda
    // scelta) piu' quelle salvate che la scheda non ha, segnate `extra`.
    function pairRows(channels, routes) {
        var rows = outputPairs(channels).map(function (p) { return { pair: p, extra: false }; });
        var have = rows.map(function (r) { return r.pair; });
        var saved = [];
        Object.keys(routes || {}).forEach(function (k) { (routes[k] || []).forEach(function (p) { saved.push(p); }); });
        sortPairs(saved).forEach(function (p) { if (have.indexOf(p) < 0) rows.push({ pair: p, extra: true }); });
        return rows;
    }

    function copyRoutes(routes) {
        var out = {};
        Object.keys(routes || {}).forEach(function (k) { out[k] = (routes[k] || []).slice(); });
        return out;
    }

    function toggleRoute(routes, src, pair) {
        var out = copyRoutes(routes);
        var list = out[src] || [];
        var i = list.indexOf(pair);
        if (i >= 0) list.splice(i, 1); else list.push(pair);
        out[src] = sortPairs(list);
        return out;
    }

    function samePairs(a, b) { return sortPairs(a || []).join(' ') === sortPairs(b || []).join(' '); }

    // Solo le sorgenti cambiate, nella forma di POST /api/audio_routes.
    function routesDiff(saved, edited) {
        var out = {};
        Object.keys(edited || {}).forEach(function (k) { if (!samePairs((saved || {})[k], edited[k])) out[k] = edited[k].slice(); });
        return out;
    }

    // Riepilogo leggibile: cosa esce da ogni coppia, e le sorgenti che non escono da nessuna parte.
    function routesSummary(routes, sources) {
        var by = {}, silent = [];
        sources.forEach(function (s) {
            var r = routes[s.id] || [];
            if (!r.length) silent.push(s.label);
            r.forEach(function (p) { (by[p] = by[p] || []).push(s.label); });
        });
        var lines = sortPairs(Object.keys(by)).map(function (p) { return { pair: p, labels: by[p] }; });
        return { lines: lines, silent: silent };
    }

    // Sorgenti in funzione con collegamenti reali diversi da quelli salvati (o fatti a mano con altri strumenti).
    function liveMismatch(view) {
        if (!view.jack.running) return [];
        return view.sources.filter(function (s) {
            return s.present && (s.irregular || !samePairs(s.live, view.routes[s.id]));
        }).map(function (s) { return s.id; });
    }

    var api = {
        SECTIONS: SECTIONS, ALIAS_RE: ALIAS_RE, RESTART_DOWN_WAIT_MS: RESTART_DOWN_WAIT_MS, RESTART_TOTAL_MS: RESTART_TOTAL_MS,
        engineView: engineView, engineSwitches: engineSwitches, latencyMs: latencyMs, outputPairs: outputPairs, engineChanges: engineChanges,
        routesView: routesView, pairRows: pairRows, toggleRoute: toggleRoute, routesDiff: routesDiff,
        routesSummary: routesSummary, liveMismatch: liveMismatch, validPair: validPair,
        validateAlias: validateAlias, portStatusInfo: portStatusInfo, descriptorLabel: descriptorLabel,
        portChoices: portChoices, deviceBody: deviceBody, modeView: modeView, networkView: networkView,
        deviceListView: deviceListView, restartGuard: restartGuard, evaluateRestart: evaluateRestart,
        isServiceDown: isServiceDown, errorText: errorText
    };

    /* ══════════════════ Parte DOM (solo in pagina) ══════════════════ */

    api.init = function init() {
        var MS = root.MatSynth, doc = root.document;
        var http = MS.api, state = MS.state;
        var panel = doc.getElementById('ms-panel-settings');
        var tabsEl = doc.getElementById('st-tabs');
        var bodyEl = doc.getElementById('st-body');
        if (!panel || !tabsEl || !bodyEl) return;

        var active = null;            // scheda mostrata
        var pendingSection = null;    // scheda richiesta da openPanel('settings', section)
        var loadGen = 0;              // risposte di rendering vecchie vengono ignorate
        var restartWatch = null;      // un solo riavvio osservato alla volta
        var portsTimer = null;
        var tabUnsub = null;          // iscrizioni di stato della scheda corrente
        var softRefresh = null;       // rilettura della scheda corrente senza perdere i messaggi di esito

        function h(tag, attrs, kids) {
            var el = doc.createElement(tag);
            if (attrs) Object.keys(attrs).forEach(function (k) {
                var v = attrs[k];
                if (v === null || v === undefined || v === false) return;
                if (k === 'class') el.className = v;
                else if (k === 'text') el.textContent = v;
                else el.setAttribute(k, v === true ? '' : v);
            });
            (kids || []).forEach(function (c) { if (c) el.appendChild(typeof c === 'string' ? doc.createTextNode(c) : c); });
            return el;
        }
        function icon(name) { return h('i', { class: 'fas fa-' + name, 'aria-hidden': 'true' }); }
        function btn(label, cls, iconName, attrs) {
            var a = { type: 'button', class: 'ms-btn ' + (cls || 'ms-btn-secondary') };
            if (attrs) Object.keys(attrs).forEach(function (k) { a[k] = attrs[k]; });
            return h('button', a, [iconName ? icon(iconName) : null, h('span', { text: label })]);
        }
        function card(title, kids) {
            return h('section', { class: 'ms-card st-card' }, [h('h3', { class: 'ms-card-title', text: title })].concat(kids));
        }
        function note(text) { return h('p', { class: 'ms-note', text: text }); }
        function status() { return h('p', { class: 'st-status', role: 'status', 'aria-live': 'polite' }); }
        function setStatus(el, kind, text) {
            if (!el) return;
            el.setAttribute('data-kind', kind || '');
            el.textContent = text || '';
        }
        function badge(info) { return h('span', { class: 'st-badge', 'data-tone': info.tone, text: info.label }); }
        function field(label, control, id) {
            return h('div', { class: 'ms-field' }, [h('label', { for: id, text: label }), control]);
        }

        // Esegue un'azione asincrona con il pulsante disattivato: niente doppio invio.
        function busy(button, fn) {
            if (button.disabled) return;
            button.disabled = true;
            var done = function () { button.disabled = false; };
            var p;
            try { p = fn(); } catch (e) { done(); throw e; }
            Promise.resolve(p).then(done, done);
        }

        // Blocco di conferma esplicita nello stesso pannello (un window.confirm sul touch e' facile da accettare
        // per sbaglio e non spiega cosa succede). Il focus parte su "Annulla".
        function askConfirm(host, opts) {
            var old = host.querySelector('.st-confirm');
            if (old) old.remove();
            var cancel = btn('Annulla', 'ms-btn-secondary');
            var ok = btn(opts.confirmLabel, 'st-danger', opts.icon || 'power-off');
            var box = h('div', { class: 'st-confirm', role: 'alertdialog', 'aria-label': opts.title }, [
                h('strong', { text: opts.title }),
                h('p', { text: opts.text })
            ]);
            (opts.warnings || []).forEach(function (w) { box.appendChild(h('p', { class: 'st-warn', text: w })); });
            if (opts.blocked) {
                box.appendChild(h('p', { class: 'st-warn', text: opts.blocked }));
                ok.disabled = true;
            }
            box.appendChild(h('div', { class: 'ms-actions' }, [ok, cancel]));
            cancel.addEventListener('click', function () { box.remove(); });
            ok.addEventListener('click', function () { box.remove(); opts.onConfirm(); });
            host.appendChild(box);
            cancel.focus();
            return box;
        }

        function snapshotGuard() {
            return restartGuard({ transport: state.get('transport'), project: state.get('project'), scene: state.get('scene') });
        }

        /* ── Riavvio del servizio e osservazione dell'esito ─────────────── */
        function watchRestart(out, onBack) {
            if (restartWatch) restartWatch.cancel();
            var start = Date.now();
            var sawDown = false, stopped = false, timer = null;
            var unsub = state.subscribe('connection', function (c) { if (c && c.ever_connected && !c.connected) sawDown = true; });
            function finish(kind, text) {
                stopped = true;
                clearTimeout(timer);
                unsub();
                restartWatch = null;
                setStatus(out, kind, text);
            }
            restartWatch = { cancel: function () { stopped = true; clearTimeout(timer); unsub(); } };
            function tick() {
                if (stopped) return;
                http.request('GET', '/api/system/status', null, { timeout: 3000 }).then(function (r) {
                    if (stopped) return;
                    var down = isServiceDown(r);
                    if (down) sawDown = true;
                    var verdict = evaluateRestart({ elapsed: Date.now() - start, sawDown: sawDown, up: !down });
                    if (verdict === 'confirmed') {
                        var b = r.body || {};
                        var console_ = b.synth && b.synth.console === 'available' ? 'console FluidSynth disponibile' : 'console FluidSynth NON disponibile';
                        finish(b.synth && b.synth.console === 'available' ? 'ok' : 'warn',
                            'Servizio di nuovo raggiungibile dopo il riavvio; ' + console_ + '. Ricarica la pagina per rileggere lo stato.');
                        if (onBack) onBack(r);
                    } else if (verdict === 'unconfirmed') {
                        finish('error', 'Riavvio NON confermato: il servizio non si è mai fermato in ' + Math.round(RESTART_DOWN_WAIT_MS / 1000) +
                            ' s. Potrebbe non essere stato eseguito (permessi di sistema). Le modifiche salvate valgono dal prossimo riavvio.');
                    } else if (verdict === 'unreachable') {
                        finish('error', 'Il servizio non è tornato raggiungibile entro ' + Math.round(RESTART_TOTAL_MS / 1000) +
                            ' s. Controlla il dispositivo (alimentazione, rete) e ricarica la pagina.');
                    } else {
                        setStatus(out, 'busy', sawDown ? 'Riavvio in corso: servizio fermo, attendo che torni…' : 'Riavvio richiesto: attendo che il servizio si fermi e riparta…');
                        timer = setTimeout(tick, 2000);
                    }
                });
            }
            timer = setTimeout(tick, 1500);
        }

        // POST /api/save_hardware: salva i soli campi passati e riavvia. 200 = riavvio RICHIESTO, non eseguito.
        function requestRestart(body, out, onBack) {
            setStatus(out, 'busy', 'Invio della richiesta di riavvio…');
            return http.request('POST', '/api/save_hardware', body).then(function (r) {
                if (r.ok) {
                    setStatus(out, 'busy', 'Richiesta accettata, riavvio non ancora confermato…');
                    watchRestart(out, onBack);
                } else if (r.unknown_outcome) {
                    setStatus(out, 'warn', errorText(r) + ' Osservo se il servizio si riavvia…');
                    watchRestart(out, onBack);
                } else {
                    setStatus(out, 'error', 'Riavvio non richiesto: ' + errorText(r));
                }
            });
        }

        function reloadButton() {
            return btn('Ricarica la pagina', 'ms-btn-secondary', 'sync-alt', { 'data-act': 'reload' });
        }

        /* ── Scheda: Connessione ────────────────────────────────────────── */
        function renderConnessione(host, gen) {
            var out = status();
            var conn = state.get('connection');
            var live = h('p', { class: 'st-line' }, [h('span', { class: 'st-key', text: 'Collegamento a MatSynth' })]);
            function drawLive(c) {
                var old = live.querySelector('.st-badge');
                if (old) old.remove();
                live.appendChild(badge(c.connected ? { label: 'attivo', tone: 'ok' } : { label: c.ever_connected ? 'perso' : 'in attesa', tone: c.ever_connected ? 'error' : 'warn' }));
            }
            drawLive(conn);
            // Si aggiorna da solo (la scheda puo' aprirsi prima che il socket si colleghi); l'iscrizione cade al cambio scheda.
            tabUnsub = state.subscribe('connection', drawLive);
            var netBox = h('div', { class: 'st-net' }, [h('p', { class: 'ms-note', text: 'Lettura della rete…' })]);
            var refresh = btn('Aggiorna', 'ms-btn-secondary', 'sync-alt');
            refresh.addEventListener('click', function () { busy(refresh, function () { return load(); }); });
            host.appendChild(card('Rete', [live, netBox, h('div', { class: 'ms-actions' }, [refresh]), out]));
            host.appendChild(card('Aprire MatSynth da un altro dispositivo', [
                note('Collega telefono o tablet alla stessa rete (o all\'hotspot del dispositivo) e apri uno degli indirizzi qui sopra. ' +
                     'Gli indirizzi sono quelli dichiarati dal sistema: non dimostrano che la rete funzioni.')]));

            function load() {
                setStatus(out, 'busy', 'Lettura in corso…');
                return http.request('GET', '/api/network').then(function (r) {
                    if (gen !== loadGen) return;
                    netBox.textContent = '';
                    if (!r.ok) { setStatus(out, 'error', 'Impossibile leggere la rete: ' + errorText(r)); return; }
                    setStatus(out, '', '');
                    var v = networkView(r.body, { protocol: root.location.protocol, port: root.location.port });
                    netBox.appendChild(h('p', { class: 'st-line' }, [
                        h('span', { class: 'st-key', text: 'Rete' }),
                        badge(v.hasNetwork ? { label: 'indirizzo assegnato', tone: 'ok' } : { label: 'nessuna rete', tone: 'warn' })]));
                    if (v.hostname) {
                        netBox.appendChild(h('p', { class: 'st-line' }, [
                            h('span', { class: 'st-key', text: 'Nome' }), h('span', { class: 'st-val', text: v.mdns })]));
                    }
                    if (v.hasNetwork) {
                        v.addresses.forEach(function (a) {
                            netBox.appendChild(h('p', { class: 'st-line' }, [
                                h('span', { class: 'st-key', text: 'Indirizzo' }), h('span', { class: 'st-val', text: a.ip }),
                                h('a', { class: 'st-link', href: a.url, text: a.url })]));
                        });
                    } else {
                        netBox.appendChild(note('Nessun indirizzo di rete: il dispositivo è raggiungibile solo dal collegamento USB locale.'));
                    }
                });
            }
            load();
        }

        /* ── Matrice dei collegamenti audio (JACK) ──────────────────────── */
        // Un tocco prepara il cambio (casella tratteggiata), "Applica" lo salva e, se JACK gira, lo esegue
        // subito senza riavviare. Le scelte si leggono sempre anche come testo (riepilogo), non solo dal colore.
        function routesCard(host, gen) {
            var view = null, edited = null, cardChannels = 0, applying = false;
            var head = h('div', { class: 'st-line' }, [h('span', { class: 'st-key', text: 'JACK' }), h('span', { class: 'st-val', text: 'lettura…' })]);
            var grid = h('div', { class: 'st-matrix-wrap' });
            var summary = h('div', { class: 'st-matrix-sum', 'aria-live': 'polite' });
            var out = status();
            var applyB = btn('Applica', 'st-primary', 'check');
            var undoB = btn('Annulla modifiche', 'ms-btn-secondary', 'undo');
            applyB.disabled = undoB.disabled = true;
            host.appendChild(card('Collegamenti audio', [
                note('Da quale uscita della scheda esce ogni synth. Tocca una casella per collegare o scollegare, poi Applica. ' +
                     'Più synth sulla stessa coppia si sommano; un synth su più coppie esce da tutte.'),
                head, grid, summary, h('div', { class: 'ms-actions' }, [applyB, undoB]), out]));

            function channels() { return view && view.jack.running && view.jack.outputs ? view.jack.outputs : cardChannels; }

            function draw() {
                if (!view) return;
                var j = view.jack;
                head.textContent = '';
                head.appendChild(h('span', { class: 'st-key', text: 'JACK' }));
                head.appendChild(badge(j.running ? { label: 'attivo', tone: 'ok' } : { label: 'non attivo', tone: 'dim' }));
                if (j.running) {
                    head.appendChild(h('span', { class: 'st-val', text: [(j.rate / 1000).toLocaleString('it-IT') + ' kHz',
                        j.buffer + ' campioni', j.outputs + ' uscite'].join(' · ') }));
                }
                var diff = routesDiff(view.routes, edited);
                var mism = liveMismatch(view);
                var table = h('table', { class: 'st-matrix' });
                var hr = h('tr', null, [h('th', { scope: 'col', class: 'st-mx-corner', text: 'Uscite' })]);
                view.sources.forEach(function (s) {
                    var off = s.id === 'mug73' && !view.mug73;
                    var sub = !j.running ? '' : off ? 'spento' : !s.present ? 'non avviato' : mism.indexOf(s.id) >= 0
                        ? 'in uso: ' + (s.live.map(pairLabel).join(', ') || 'nessuna') + (s.irregular ? ' + altri' : '') : '';
                    hr.appendChild(h('th', { scope: 'col', 'data-off': off || (j.running && !s.present) ? 'true' : null }, [
                        h('span', { text: s.label }), sub ? h('small', { text: sub }) : null]));
                });
                table.appendChild(h('thead', null, [hr]));
                var tb = h('tbody');
                pairRows(channels(), edited).forEach(function (row) {
                    var tr = h('tr', { 'data-extra': row.extra ? 'true' : null }, [
                        h('th', { scope: 'row' }, [h('span', { text: pairLabel(row.pair) }), row.extra ? h('small', { text: 'non sulla scheda' }) : null])]);
                    view.sources.forEach(function (s) {
                        var on = edited[s.id].indexOf(row.pair) >= 0;
                        var was = view.routes[s.id].indexOf(row.pair) >= 0;
                        var cell = h('button', {
                            type: 'button', class: 'st-mx-cell', 'aria-pressed': on ? 'true' : 'false',
                            'data-pending': on !== was ? 'true' : null,
                            'aria-label': s.label + ' sulle uscite ' + pairLabel(row.pair) + (on ? ': collegato' : ': scollegato') + (on !== was ? ' (da applicare)' : '')
                        }, [h('span', { class: 'st-mx-dot', 'aria-hidden': 'true' })]);
                        cell.addEventListener('click', function () {
                            edited = toggleRoute(edited, s.id, row.pair);
                            setStatus(out, '', '');
                            draw();
                            var again = grid.querySelector('[data-src="' + s.id + '"][data-pair="' + row.pair + '"]');
                            if (again) again.focus();
                        });
                        cell.setAttribute('data-src', s.id);
                        cell.setAttribute('data-pair', row.pair);
                        tr.appendChild(h('td', null, [cell]));
                    });
                    tb.appendChild(tr);
                });
                table.appendChild(tb);
                grid.textContent = '';
                grid.appendChild(table);

                var sum = routesSummary(edited, view.sources);
                summary.textContent = '';
                sum.lines.forEach(function (l) {
                    summary.appendChild(h('p', { class: 'st-line' }, [h('span', { class: 'st-key', text: 'Uscite ' + pairLabel(l.pair) }),
                        h('span', { class: 'st-val', text: l.labels.join(' + ') })]));
                });
                sum.silent.forEach(function (lbl) { summary.appendChild(h('p', { class: 'st-warn', text: lbl + ' non esce da nessuna uscita: resta muto.' })); });
                if (!j.running) summary.appendChild(note('JACK non è attivo: si accende nella scheda JACK qui sopra (o con Mug-73) e serve la scheda audio accesa. Senza JACK FluidSynth esce sulle uscite 1–2; ' +
                    'i collegamenti salvati valgono dal prossimo avvio.'));
                var pending = Object.keys(diff).length > 0;
                applyB.disabled = undoB.disabled = applying || !pending;
            }

            // Niente busy(): riattiverebbe "Applica" dopo draw() anche senza modifiche in sospeso.
            applyB.addEventListener('click', function () {
                if (applying || !view) return;
                var diff = routesDiff(view.routes, edited);
                if (!Object.keys(diff).length) return;
                applying = true;
                draw();
                setStatus(out, 'busy', 'Applico i collegamenti…');
                http.request('POST', '/api/audio_routes', { routes: diff }).then(function (r) {
                        applying = false;
                        if (gen !== loadGen) return;
                        if (!r.ok) draw();
                        if (!r.ok) { setStatus(out, 'error', 'Collegamenti non salvati: ' + errorText(r)); return; }
                        view = routesView(r.body);
                        edited = copyRoutes(view.routes);
                        var a = isObj(r.body.applied) ? r.body.applied : {};
                        draw();
                        if (!a.running) setStatus(out, 'ok', 'Salvati. JACK non è attivo: valgono dal prossimo avvio.');
                        else if (Array.isArray(a.errors) && a.errors.length) setStatus(out, 'error', 'Salvati, ma non applicati del tutto: ' + a.errors.join('; ') + '.');
                        else if (Array.isArray(a.missing) && a.missing.length) setStatus(out, 'warn', 'Applicati. ' + a.missing.map(function (k) {
                            return (ROUTE_SOURCES.filter(function (s) { return s.id === k; })[0] || { label: k }).label; }).join(', ') +
                            ' non è avviato: per lui valgono dal prossimo avvio.');
                        else setStatus(out, 'ok', 'Collegamenti applicati e salvati.');
                });
            });
            undoB.addEventListener('click', function () {
                edited = copyRoutes(view.routes);
                setStatus(out, '', '');
                draw();
            });

            http.request('GET', '/api/audio_routes').then(function (r) {
                if (gen !== loadGen) return;
                if (!r.ok) { head.lastChild.textContent = 'non disponibile'; setStatus(out, 'error', 'Lettura dei collegamenti non riuscita: ' + errorText(r)); return; }
                view = routesView(r.body);
                edited = copyRoutes(view.routes);
                draw();
            });

            return { setChannels: function (n) { cardChannels = n; draw(); } };
        }

        /* ── Scheda: Audio e hardware ───────────────────────────────────── */
        function renderAudio(host, gen) {
            var out = status();
            var audioSel = h('select', { id: 'st-audio', class: 'ms-select', disabled: true }, [h('option', { text: 'Ricerca schede audio…' })]);
            var alsaSel = h('select', { id: 'st-alsa-kb', class: 'ms-select', disabled: true }, [h('option', { text: 'Ricerca tastiere…' })]);
            var audioState = null, alsaState = null;
            var save = btn('Salva e riavvia il servizio', 'st-primary', 'save');
            save.disabled = true;
            var box = h('div');

            host.appendChild(card('Uscita audio (ALSA)', [
                note('Scheda su cui FluidSynth emette l\'audio. La scelta si applica solo riavviando il servizio.'),
                field('Scheda audio', audioSel, 'st-audio')]));

            // JACK (FluidSynth instradabile sulle uscite della scheda) e, sopra JACK, il synth Mug-73.
            var engState = null, channelsOf = {};
            var jackOn = h('input', { type: 'checkbox', id: 'st-jack', disabled: true });
            var engOn = h('input', { type: 'checkbox', id: 'st-mug73', disabled: true });
            function numSelect(id, values, fmt) {
                return h('select', { id: id, class: 'ms-select', disabled: true },
                    values.map(function (v) { return h('option', { value: String(v), text: fmt(v) }); }));
            }
            var rateSel = numSelect('st-rate', ENGINE_RATES, function (v) { return (v / 1000).toLocaleString('it-IT') + ' kHz'; });
            var periodSel = numSelect('st-period', ENGINE_PERIODS, function (v) { return v + ' campioni'; });
            var nperSel = numSelect('st-nperiods', ENGINE_NPERIODS, String);
            var latency = h('p', { class: 'ms-note' });
            var jackNote = note('Lettura in corso…');
            var engNote = note('');
            function drawLatency() {
                var ms = latencyMs(+periodSel.value, +nperSel.value, +rateSel.value);
                latency.textContent = 'Latenza di uscita: ' + ms.toLocaleString('it-IT') + ' ms. Se senti crepitii, aumenta il periodo.';
            }
            // Mug-73 vive sopra JACK: acceso lui si accende JACK, spento JACK si spegne lui.
            function drawSwitches(changed) {
                if (!engState) return;
                var sw = engineSwitches(jackOn.checked, engOn.checked, changed);
                jackOn.checked = sw.jack;
                engOn.checked = sw.mug73;
                [rateSel, periodSel, nperSel].forEach(function (c) { c.disabled = !engState.available || !sw.jack; });
                engOn.disabled = !engState.mug73_available;
            }
            jackOn.addEventListener('change', function () { drawSwitches('jack'); });
            engOn.addEventListener('change', function () { drawSwitches('mug73'); });
            [rateSel, periodSel, nperSel].forEach(function (s) { s.addEventListener('change', drawLatency); });
            audioSel.addEventListener('change', function () { matrix.setChannels(channelsOf[audioSel.value] || 0); });
            host.appendChild(card('JACK', [
                jackNote,
                h('label', { class: 'st-check', for: 'st-jack' }, [jackOn, h('span', { text: 'Usa JACK: scegli tu da quali uscite della scheda escono i synth' })]),
                field('Frequenza della scheda', rateSel, 'st-rate'),
                note('Con un mixer (per esempio XR18) deve essere uguale a quella impostata sul mixer. Se la scheda non la accetta, all\'avvio si prova l\'altra.'),
                field('Periodo', periodSel, 'st-period'),
                field('Numero di periodi', nperSel, 'st-nperiods'),
                latency,
                note('Se JACK non parte (scheda spenta) FluidSynth suona da solo sulle uscite 1 e 2, come prima.')]));
            // Livello di Mug-73 rispetto a FluidSynth: gia' tarato (stesso volume allo stesso fader); qui la
            // correzione a orecchio. Vale subito (POST /api/mug73/level), senza riavvio.
            var lvSel = h('select', { id: 'st-mug73-level', class: 'ms-select', disabled: true });
            for (var db = 12; db >= -12; db -= 2) lvSel.appendChild(h('option', { value: String(db), text: db === 0 ? '0 dB (tarato)' : (db > 0 ? '+' : '−') + Math.abs(db) + ' dB' }));
            var lvOut = status();
            lvSel.addEventListener('change', function () {
                var v = +lvSel.value;
                lvSel.disabled = true;
                setStatus(lvOut, 'busy', 'Invio…');
                http.request('POST', '/api/mug73/level', { db: v }).then(function (r) {
                    lvSel.disabled = false;
                    if (r.ok) { if (engState) engState.mug73_level_db = v; setStatus(lvOut, 'ok', 'Livello applicato.'); }
                    else { setStatus(lvOut, 'error', 'Livello non applicato: ' + errorText(r)); if (engState) lvSel.value = String(engState.mug73_level_db); }
                });
            });
            host.appendChild(card('Synth Mug-73', [
                engNote,
                h('label', { class: 'st-check', for: 'st-mug73' }, [engOn, h('span', { text: 'Attiva Mug-73 (accende anche JACK)' })]),
                field('Volume rispetto a FluidSynth', lvSel, 'st-mug73-level'),
                note('A 0 dB Mug-73 e FluidSynth suonano allo stesso volume con lo stesso fader, e il fader Master del Pi li muove insieme. Cambia subito, senza riavvio.'),
                lvOut]));
            var matrix = routesCard(host, gen);
            host.appendChild(card('Tastiera per il collegamento ALSA (modalità Legacy)', [
                note('In modalità Legacy lo script di avvio collega questa tastiera a FluidSynth. Le associazioni per alias (scheda MIDI) valgono per il router di MatSynth e sono un\'altra cosa.'),
                field('Tastiera USB', alsaSel, 'st-alsa-kb')]));
            host.appendChild(card('Riavvio', [
                note('Salvare riavvia il servizio MatSynth: il suono si interrompe per alcuni secondi. Fallo fuori dall\'uso dal vivo.'),
                h('div', { class: 'ms-actions' }, [save]), box, out]));

            function fill(sel, view, emptyText, keepLabel) {
                sel.textContent = '';
                sel.disabled = false;
                if (!view.options.length) {
                    sel.appendChild(h('option', { value: '', text: emptyText }));
                    sel.disabled = true;
                    return;
                }
                if (keepLabel) sel.appendChild(h('option', { value: '', text: keepLabel }));
                if (view.currentMissing) sel.appendChild(h('option', { value: view.current, text: 'Salvata: ' + view.current + ' (non rilevata)' }));
                view.options.forEach(function (o) { sel.appendChild(h('option', { value: o.id, text: o.name })); });
                sel.value = view.current || '';
                if (sel.value !== (view.current || '')) sel.value = '';
            }

            Promise.all([http.request('GET', '/api/audio_devices'), http.request('GET', '/api/midi_devices')]).then(function (rs) {
                if (gen !== loadGen) return;
                var problems = [];
                if (rs[0].ok) {
                    audioState = deviceListView(rs[0].body); fill(audioSel, audioState, 'Nessuna scheda audio rilevata', null);
                    (rs[0].body.devices || []).forEach(function (d) { if (isObj(d)) channelsOf[String(d.id)] = +d.channels || 0; });
                    engState = engineView(rs[0].body);
                    jackOn.checked = engState.jack;
                    engOn.checked = engState.mug73;
                    lvSel.value = String(Math.round(engState.mug73_level_db / 2) * 2);
                    lvSel.disabled = !engState.mug73_available;
                    rateSel.value = String(engState.audio_rate);
                    periodSel.value = String(engState.jack_period);
                    nperSel.value = String(engState.jack_periods);
                    matrix.setChannels(channelsOf[audioSel.value] || 0);
                    drawLatency();
                    jackOn.disabled = !engState.available;
                    drawSwitches(null);
                    jackNote.textContent = engState.available
                        ? 'JACK condivide la scheda tra i synth. Le scelte di questa scheda valgono dal prossimo riavvio.'
                        : 'JACK non è installato su questo dispositivo.';
                    engNote.textContent = engState.mug73_available
                        ? 'Il synth Mug-73 gira sul dispositivo accanto a FluidSynth. Vale dal prossimo riavvio.'
                        : 'Mug-73 non è installato su questo dispositivo.';
                }
                else { audioSel.textContent = ''; audioSel.appendChild(h('option', { text: 'Non disponibile' })); problems.push('schede audio: ' + errorText(rs[0])); }
                if (rs[1].ok) { alsaState = deviceListView(rs[1].body); fill(alsaSel, alsaState, 'Nessuna tastiera rilevata', 'Lascia invariata'); }
                else { alsaSel.textContent = ''; alsaSel.appendChild(h('option', { text: 'Non disponibile' })); problems.push('tastiere: ' + errorText(rs[1])); }
                if (problems.length) setStatus(out, 'error', 'Lettura non riuscita (' + problems.join('; ') + ').');
                save.disabled = false;
            });

            save.addEventListener('click', function () {
                var body = {};
                if (audioState && audioSel.value && audioSel.value !== audioState.current) body.audio = audioSel.value;
                if (alsaState && alsaSel.value && alsaSel.value !== alsaState.current) body.midi = alsaSel.value;
                if (engState && engState.available) {
                    var eb = engineChanges(engState, { jack: jackOn.checked, mug73: engOn.checked, audio_rate: +rateSel.value, jack_period: +periodSel.value,
                                                      jack_periods: +nperSel.value });
                    Object.keys(eb).forEach(function (k) { body[k] = eb[k]; });
                }
                var changed = Object.keys(body).length > 0;
                var g = snapshotGuard();
                askConfirm(box, {
                    title: 'Riavviare il servizio MatSynth?',
                    text: (changed ? 'Verranno salvate le modifiche e il servizio sarà riavviato. ' : 'Nessuna modifica da salvare: il servizio sarà solo riavviato. ') +
                          'Audio e MIDI si interrompono per alcuni secondi.',
                    warnings: g.warnings, blocked: g.blocked ? g.reason : '',
                    confirmLabel: 'Conferma riavvio',
                    onConfirm: function () { busy(save, function () { return requestRestart(body, out, function () { box.appendChild(reloadButton()); }); }); }
                });
            });
        }

        /* ── Scheda: MIDI ───────────────────────────────────────────────── */
        function renderMidi(host, gen) {
            var out = status();
            var showAll = !!renderMidi.showAll;
            var portsBox = h('div', { class: 'st-ports' }, [note('Lettura delle porte…')]);
            var devBox = h('div', { class: 'st-devices' });
            var allToggle = h('input', { type: 'checkbox', id: 'st-all-ports' });
            allToggle.checked = showAll;
            allToggle.addEventListener('change', function () { renderMidi.showAll = allToggle.checked; load(); });
            var refresh = btn('Aggiorna', 'ms-btn-secondary', 'sync-alt');
            refresh.addEventListener('click', function () { busy(refresh, function () { return load(); }); });

            host.appendChild(card('Porte MIDI rilevate', [
                portsBox,
                h('label', { class: 'st-check', for: 'st-all-ports' }, [allToggle, h('span', { text: 'Mostra anche le porte escluse (sistema, Midi Through, interne)' })]),
                h('div', { class: 'ms-actions' }, [refresh])]));
            host.appendChild(card('Dispositivi (alias)', [
                note('Un alias rappresenta uno strumento (tastiera, modulo). Le parti usano l\'alias, non il nome della porta: se la porta cambia numero o nome ALSA basta riassociare qui.'),
                devBox, out]));
            host.appendChild(newDeviceCard());

            function newDeviceCard() {
                var alias = h('input', { id: 'st-new-alias', class: 'ms-select', type: 'text', maxlength: '32', autocapitalize: 'none', autocomplete: 'off', placeholder: 'es. fantom' });
                var label = h('input', { id: 'st-new-label', class: 'ms-select', type: 'text', maxlength: '64', placeholder: 'es. FANTOM-08' });
                var add = btn('Aggiungi dispositivo', 'ms-btn-secondary', 'plus');
                var st = status();
                add.addEventListener('click', function () {
                    var a = alias.value.trim(), l = label.value.trim() || a;
                    var bad = validateAlias(a);
                    if (bad) { setStatus(st, 'error', bad); alias.focus(); return; }
                    busy(add, function () {
                        setStatus(st, 'busy', 'Salvataggio…');
                        return http.request('PUT', '/api/midi/devices/' + encodeURIComponent(a), { label: l }).then(function (r) {
                            if (!r.ok) { setStatus(st, 'error', 'Non aggiunto: ' + errorText(r)); return; }
                            setStatus(st, 'ok', 'Dispositivo "' + a + '" ' + (r.http === 201 ? 'creato' : 'aggiornato') + '. Ora associa la porta.');
                            alias.value = ''; label.value = '';
                            load();
                        });
                    });
                });
                return card('Nuovo dispositivo', [field('Alias (nome breve)', alias, 'st-new-alias'), field('Etichetta', label, 'st-new-label'),
                    h('div', { class: 'ms-actions' }, [add]), st]);
            }

            function deviceDirection(d, direction, ports, rowStatus) {
                var title = direction === 'input' ? 'Ingresso' : 'Uscita';
                var st = (d.status && d.status[direction]) || 'unbound';
                var info = portStatusInfo(st);
                var selId = 'st-' + d.alias + '-' + direction;
                var sel = h('select', { id: selId, class: 'ms-select' });
                var choices = portChoices(ports, direction, d.alias);
                sel.appendChild(h('option', { value: '', text: 'Nessuna (non associato)' }));
                var cur = '';
                choices.forEach(function (c) {
                    sel.appendChild(h('option', { value: c.value, text: c.label }));
                    if (c.selected && !cur) cur = c.value;
                });
                sel.value = cur;
                var assoc = btn('Associa', 'ms-btn-secondary', 'link');
                assoc.addEventListener('click', function () {
                    busy(assoc, function () {
                        setStatus(rowStatus, 'busy', 'Salvataggio associazione…');
                        return http.request('PUT', '/api/midi/devices/' + encodeURIComponent(d.alias), deviceBody(direction, sel.value)).then(function (r) {
                            if (!r.ok) { setStatus(rowStatus, 'error', 'Associazione non salvata: ' + errorText(r)); return; }
                            setStatus(rowStatus, 'ok', title + ' di "' + d.alias + '" ' + (sel.value ? 'associato.' : 'scollegato dall\'alias.'));
                            load(true);
                        });
                    });
                });
                var parts = [
                    h('p', { class: 'st-line' }, [h('span', { class: 'st-key', text: title }), badge(info),
                        h('span', { class: 'st-val', text: descriptorLabel(d[direction]) })]),
                    field('Porta ' + (direction === 'input' ? 'di ingresso' : 'di uscita'), sel, selId),
                    h('div', { class: 'ms-actions' }, [assoc])
                ];
                if (st === 'ambiguous' && d.candidates && Array.isArray(d.candidates[direction]) && d.candidates[direction].length) {
                    var cid = selId + '-cand';
                    var cs = h('select', { id: cid, class: 'ms-select' });
                    d.candidates[direction].forEach(function (n) { cs.appendChild(h('option', { value: n, text: n })); });
                    var pick = btn('Usa questa porta', 'ms-btn-secondary', 'check');
                    pick.addEventListener('click', function () {
                        busy(pick, function () {
                            setStatus(rowStatus, 'busy', 'Selezione…');
                            return http.request('POST', '/api/midi/devices/' + encodeURIComponent(d.alias) + '/select', { direction: direction, port: cs.value }).then(function (r) {
                                if (!r.ok) { setStatus(rowStatus, 'error', 'Scelta non applicata: ' + errorText(r)); return; }
                                setStatus(rowStatus, 'ok', 'Porta scelta (vale fino alla prossima riconnessione).');
                                load(true);
                            });
                        });
                    });
                    parts.push(note('Più porte corrispondono a questo strumento: scegline una. La scelta vale solo fino alla prossima riconnessione.'));
                    parts.push(field('Porta da usare', cs, cid));
                    parts.push(h('div', { class: 'ms-actions' }, [pick]));
                }
                return h('div', { class: 'st-dir' }, parts);
            }

            function deviceCard(d, ports) {
                var rowStatus = status();
                var box = h('div', { class: 'st-device' }, [
                    h('h4', { class: 'st-device-title' }, [h('span', { text: d.label || d.alias }), h('code', { text: d.alias })]),
                    deviceDirection(d, 'input', ports, rowStatus),
                    deviceDirection(d, 'output', ports, rowStatus)
                ]);
                var del = btn('Elimina dispositivo', 'ms-btn-secondary', 'trash');
                del.addEventListener('click', function () {
                    askConfirm(box, {
                        title: 'Eliminare "' + d.alias + '"?', text: 'Le associazioni di questo strumento vanno perse. Se una parte lo usa, MatSynth rifiuta l\'eliminazione.',
                        confirmLabel: 'Elimina', icon: 'trash',
                        onConfirm: function () {
                            busy(del, function () {
                                setStatus(rowStatus, 'busy', 'Eliminazione…');
                                return http.request('DELETE', '/api/midi/devices/' + encodeURIComponent(d.alias)).then(function (r) {
                                    if (!r.ok) { setStatus(rowStatus, 'error', 'Non eliminato: ' + errorText(r)); return; }
                                    setStatus(out, 'ok', 'Dispositivo "' + d.alias + '" eliminato.');
                                    load(true);
                                });
                            });
                        }
                    });
                });
                box.appendChild(h('div', { class: 'ms-actions' }, [del]));
                box.appendChild(rowStatus);
                return box;
            }

            function renderPorts(p) {
                portsBox.textContent = '';
                [['inputs', 'Ingressi'], ['outputs', 'Uscite']].forEach(function (pair) {
                    var list = Array.isArray(p[pair[0]]) ? p[pair[0]] : [];
                    portsBox.appendChild(h('h4', { class: 'st-sub', text: pair[1] }));
                    if (!list.length) { portsBox.appendChild(note('Nessuna porta rilevata.')); return; }
                    var ul = h('ul', { class: 'st-list' });
                    list.forEach(function (x) {
                        var li = h('li', null, [h('span', { class: 'st-val', text: descriptorLabel(x.descriptor) || x.name })]);
                        if (x.internal) li.appendChild(h('span', { class: 'st-badge', 'data-tone': 'dim', text: 'interna' }));
                        if (x.excluded) li.appendChild(h('span', { class: 'st-badge', 'data-tone': 'dim', text: EXCLUDED_LABEL[x.excluded] || 'esclusa' }));
                        (x.aliases || []).forEach(function (a) { li.appendChild(h('span', { class: 'st-badge', 'data-tone': 'ok', text: a })); });
                        ul.appendChild(li);
                    });
                    portsBox.appendChild(ul);
                });
            }

            function load(keepStatus) {
                if (!keepStatus) setStatus(out, 'busy', 'Lettura in corso…');
                var q = renderMidi.showAll ? '?all=1' : '';
                return Promise.all([http.request('GET', '/api/midi/ports' + q), http.request('GET', '/api/midi/devices')]).then(function (rs) {
                    if (gen !== loadGen) return;
                    if (!keepStatus) setStatus(out, '', '');
                    if (rs[0].ok && rs[0].body) renderPorts(rs[0].body);
                    else { portsBox.textContent = ''; portsBox.appendChild(h('p', { class: 'st-status', 'data-kind': 'error', text: 'Porte non lette: ' + errorText(rs[0]) })); }
                    devBox.textContent = '';
                    if (!rs[1].ok) { setStatus(out, 'error', 'Dispositivi non letti: ' + errorText(rs[1])); return; }
                    var devs = rs[1].body && Array.isArray(rs[1].body.devices) ? rs[1].body.devices : [];
                    if (!devs.length) devBox.appendChild(note('Nessun dispositivo registrato. Aggiungine uno qui sotto e associa la porta.'));
                    devs.forEach(function (d) { devBox.appendChild(deviceCard(d, rs[0].ok ? rs[0].body : null)); });
                });
            }
            softRefresh = function () { load(true); };
            load();
        }

        /* ── Scheda: Modalità MIDI ──────────────────────────────────────── */
        function renderModalita(host, gen) {
            var out = status();
            var infoBox = h('div', { class: 'st-mode-info' }, [note('Lettura dello stato…')]);
            var choices = h('div', { class: 'st-mode-choices' });
            var restartBox = h('div');
            var restartOut = status();
            host.appendChild(card('Modalità MIDI', [infoBox, choices, out]));
            host.appendChild(card('Riavvio', [
                note('Il cambio di modalità vale solo dopo il riavvio del servizio: lo script di avvio rilegge la configurazione. Nessun riavvio parte da solo.'),
                restartBox, restartOut]));

            var MODES = [
                { id: 'legacy', title: 'Legacy (predefinita)', text: 'Come oggi: la tastiera è collegata a FluidSynth direttamente da ALSA all\'avvio. È la modalità sicura e anche il ritorno in caso di problemi.' },
                { id: 'managed', title: 'Managed (sperimentale)', text: 'Il router di MatSynth gestisce tastiera, monitor per parte e uscite esterne; ALSA non collega più la tastiera. NON è ancora verificata su hardware reale.' }
            ];

            function draw(sys) {
                var mv = modeView(sys.midi_mode);
                infoBox.textContent = '';
                infoBox.appendChild(h('p', { class: 'st-line' }, [h('span', { class: 'st-key', text: 'In uso' }), badge({ label: modeLabel(mv.effective), tone: 'ok' })]));
                infoBox.appendChild(h('p', { class: 'st-line' }, [h('span', { class: 'st-key', text: 'Configurata' }),
                    badge({ label: modeLabel(mv.configured), tone: mv.restartRequired ? 'warn' : 'ok' })]));
                if (mv.restartRequired) infoBox.appendChild(h('p', { class: 'st-warn', text: 'La modalità configurata è diversa da quella in uso: serve il riavvio del servizio.' }));
                (sys.warnings || []).forEach(function (w) {
                    infoBox.appendChild(h('p', { class: 'st-warn', text: (w && w.message) || (w && w.code) || String(w) }));
                });
                choices.textContent = '';
                MODES.forEach(function (m) {
                    var selected = mv.configured === m.id;
                    var b = h('button', { type: 'button', class: 'st-mode-btn', 'aria-pressed': selected ? 'true' : 'false', 'data-mode': m.id }, [
                        h('strong', { text: m.title + (selected ? ' — configurata' : '') }), h('span', { text: m.text })]);
                    b.addEventListener('click', function () { chooseMode(m, mv, b); });
                    choices.appendChild(b);
                });
                restartBox.textContent = '';
                var rb = btn('Riavvia il servizio', 'st-primary', 'power-off');
                rb.disabled = !mv.restartRequired;
                rb.addEventListener('click', function () {
                    var g = snapshotGuard();
                    askConfirm(restartBox, {
                        title: 'Riavviare il servizio MatSynth?',
                        text: 'Il servizio si riavvia e applica la modalità ' + modeLabel(mv.configured) + '. Il suono si interrompe per alcuni secondi.' +
                              (mv.configured === 'managed' ? ' Se qualcosa non va, torna a Legacy da questa scheda e riavvia di nuovo.' : ''),
                        warnings: g.warnings, blocked: g.blocked ? g.reason : '', confirmLabel: 'Conferma riavvio',
                        onConfirm: function () {
                            busy(rb, function () { return requestRestart({}, restartOut, function () { restartBox.appendChild(reloadButton()); }); });
                        }
                    });
                });
                restartBox.appendChild(h('div', { class: 'ms-actions' }, [rb]));
                if (!mv.restartRequired) restartBox.appendChild(note('Nessun riavvio necessario: modalità configurata e in uso coincidono.'));
            }

            function put(mode) {
                setStatus(out, 'busy', 'Salvataggio della modalità…');
                return http.request('PUT', '/api/system/mode', { mode: mode }).then(function (r) {
                    if (!r.ok) { setStatus(out, 'error', 'Modalità non salvata: ' + errorText(r)); return; }
                    setStatus(out, 'ok', 'Modalità salvata come configurata. Non è ancora in uso: serve il riavvio.');
                    return load(true);
                });
            }

            function chooseMode(m, mv, button) {
                if (mv.configured === m.id) return;
                if (m.id === 'managed') {
                    askConfirm(choices, {
                        title: 'Impostare Managed?',
                        text: 'Managed è sperimentale e non è stata ancora verificata su hardware reale. Dopo il riavvio la tastiera suona solo tramite il router di MatSynth. ' +
                              'Rollback: scegli Legacy e riavvia (oppure rimuovi la chiave midi_mode da last_state.json a mano sul dispositivo).',
                        confirmLabel: 'Imposta Managed', icon: 'check',
                        onConfirm: function () { busy(button, function () { return put('managed'); }); }
                    });
                } else {
                    busy(button, function () { return put('legacy'); });
                }
            }

            function load(keep) {
                if (!keep) setStatus(out, 'busy', 'Lettura in corso…');
                return http.request('GET', '/api/system/status').then(function (r) {
                    if (gen !== loadGen) return;
                    if (!r.ok || !r.body || !r.body.midi_mode) {
                        infoBox.textContent = '';
                        setStatus(out, 'error', 'Stato non letto: ' + (r.ok ? 'risposta senza modalità (backend precedente?)' : errorText(r)));
                        return;
                    }
                    if (!keep) setStatus(out, '', '');
                    draw(r.body);
                });
            }
            load();
        }

        /* ── Schede e apertura ──────────────────────────────────────────── */
        var RENDERERS = { connessione: renderConnessione, audio: renderAudio, midi: renderMidi, modalita: renderModalita };

        function buildTabs() {
            tabsEl.textContent = '';
            SECTIONS.forEach(function (s) {
                var b = h('button', { type: 'button', class: 'ms-tab', id: 'st-tab-' + s.id, role: 'tab', 'aria-controls': 'st-body',
                    'aria-selected': s.id === active ? 'true' : 'false', tabindex: s.id === active ? '0' : '-1', 'data-section': s.id, text: s.title });
                tabsEl.appendChild(b);
            });
        }

        function show(id) {
            if (!RENDERERS[id]) id = SECTIONS[0].id;
            active = id;
            loadGen += 1;
            clearTimeout(portsTimer);
            if (tabUnsub) { tabUnsub(); tabUnsub = null; }
            softRefresh = null;
            buildTabs();
            bodyEl.setAttribute('aria-labelledby', 'st-tab-' + id);
            bodyEl.textContent = '';
            RENDERERS[id](bodyEl, loadGen);
        }

        tabsEl.addEventListener('click', function (e) {
            var t = e.target.closest ? e.target.closest('.ms-tab') : null;
            if (t) show(t.getAttribute('data-section'));
        });
        tabsEl.addEventListener('keydown', function (e) {
            if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
            var i = SECTIONS.map(function (s) { return s.id; }).indexOf(active);
            i = (i + (e.key === 'ArrowRight' ? 1 : SECTIONS.length - 1)) % SECTIONS.length;
            show(SECTIONS[i].id);
            var el = doc.getElementById('st-tab-' + SECTIONS[i].id);
            if (el) el.focus();
            e.preventDefault();
        });
        bodyEl.addEventListener('click', function (e) {
            var r = e.target.closest ? e.target.closest('[data-act="reload"]') : null;
            if (r) root.location.reload();
        });

        // Il pannello e' di shell.openPanel: qui si osserva solo l'attributo `hidden` per leggere i dati ad ogni
        // apertura (freschi) e non prima (nessuna richiesta all'avvio della pagina).
        function onVisibility() {
            if (panel.hidden) { loadGen += 1; clearTimeout(portsTimer); if (tabUnsub) { tabUnsub(); tabUnsub = null; } return; }
            var want = pendingSection || active || SECTIONS[0].id;
            pendingSection = null;
            show(want);
        }
        new root.MutationObserver(function () {
            var visible = !panel.hidden;
            if (visible !== onVisibility.wasVisible) { onVisibility.wasVisible = visible; onVisibility(); }
        }).observe(panel, { attributes: true, attributeFilter: ['hidden'] });
        onVisibility.wasVisible = !panel.hidden;

        // La sezione richiesta: openPanel('settings', section) da codice, oppure data-section sul pulsante di apertura.
        if (MS.shell && typeof MS.shell.openPanel === 'function') {
            var orig = MS.shell.openPanel;
            MS.shell.openPanel = function (name, section) {
                // Il SoundFont non e' piu' qui: i vecchi collegamenti (?section=soundfont) aprono la Libreria.
                if (name === 'settings' && section === 'soundfont') return orig.call(MS.shell, 'library', 'soundfont');
                if (name === 'settings' && section) pendingSection = section;
                return orig.apply(MS.shell, arguments);
            };
        }
        doc.addEventListener('click', function (e) {
            var b = e.target.closest ? e.target.closest('[data-open-panel="settings"]') : null;
            if (b && b.getAttribute('data-section')) pendingSection = b.getAttribute('data-section');
        }, true);

        // Le porte possono cambiare a pannello aperto (cavo USB): l'evento ports_status ridisegna la scheda MIDI
        // dopo una breve pausa, senza polling.
        state.subscribe('ports', function () {
            if (panel.hidden || active !== 'midi') return;
            if (bodyEl.querySelector('.st-confirm') || bodyEl.contains(doc.activeElement) && /^(SELECT|INPUT)$/.test(doc.activeElement.tagName)) return;
            clearTimeout(portsTimer);
            portsTimer = setTimeout(function () { if (!panel.hidden && active === 'midi' && softRefresh) softRefresh(); }, 400);
        });

        // Apertura da URL (/settings e /presets rimandano qui): ?panel=settings&section=midi, poi l'URL si pulisce.
        (function deepLink() {
            var q;
            try { q = new root.URLSearchParams(root.location.search); } catch (e) { return; }
            var name = q.get('panel');
            if (name !== 'settings' && name !== 'library') return;
            try { root.history.replaceState(null, '', root.location.pathname + root.location.hash); } catch (e) { /* ignorato */ }
            if (MS.shell) MS.shell.openPanel(name, q.get('section') || undefined);
        })();
    };

    return api;
});
