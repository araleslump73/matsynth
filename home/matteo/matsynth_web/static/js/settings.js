/* MatSynth - settings.js (fase ui-offline-settings)
 * Pannello Impostazioni della shell: Connessione, Audio e hardware, MIDI (porte e alias), Lingua.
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

    var i18n = (typeof module === 'object' && module.exports) ? require('./i18n.js') : root.MatSynth.i18n;
    var tx = i18n.t;

    /* ══════════════════ Parte pura ══════════════════ */

    var ALIAS_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;          // stessa regola di midi_router.ALIAS_RE
    var RESTART_DOWN_WAIT_MS = 20000;   // oltre questo tempo senza che il servizio sparisca: riavvio NON confermato
    var RESTART_TOTAL_MS = 90000;       // oltre questo tempo senza che torni: ancora irraggiungibile
    var SECTIONS = [
        { id: 'connessione', title: tx('settings.connessione') },
        { id: 'audio', title: tx('settings.audio_e_hardware') },
        { id: 'midi', title: 'MIDI' },
        { id: 'lingua', title: tx('settings.lingua') }
    ];

    function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }

    function validateAlias(alias) {
        if (typeof alias !== 'string' || !alias) return tx('settings.inserisci_un_nome_breve_alias');
        if (!ALIAS_RE.test(alias)) return tx('settings.alias_non_valido_usa_1');
        return null;
    }

    // Etichette di 3.5.
    var PORT_STATUS = {
        available: { label: tx('settings.disponibile'), tone: 'ok' },
        missing: { label: tx('settings.assente'), tone: 'warn' },
        ambiguous: { label: tx('settings.ambigua'), tone: 'warn' },
        unbound: { label: tx('settings.non_associato'), tone: 'dim' },
        offline: { label: tx('settings.errore_2'), tone: 'error' }
    };
    function portStatusInfo(status) {
        return PORT_STATUS[status] || { label: status ? String(status) : tx('settings.sconosciuto'), tone: 'dim' };
    }

    function descriptorLabel(d) {
        if (!isObj(d)) return tx('settings.non_associato_2');
        var c = d.client || '', p = d.port || '';
        if (c && p && c !== p) return c + ' · ' + p;
        return c || p || tx('settings.non_associato_2');
    }

    var EXCLUDED_LABEL = { system: tx('settings.di_sistema'), through: tx('settings.midi_through'), own: tx('settings.porta_interna_di_matsynth') };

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
            if (p.excluded) label += ' (' + (EXCLUDED_LABEL[p.excluded] || tx('settings.esclusa')) + ')';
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

    // Stessi limiti di net_config.py: 8-63 caratteri ASCII stampabili. null = valida.
    function wifiPasswordError(pw) {
        if (typeof pw !== 'string' || pw.length < 8 || pw.length > 63) return tx('settings.net_password_lunghezza');
        if (!/^[ -~]+$/.test(pw)) return tx('settings.net_password_caratteri');
        return null;
    }
    // Nuova rete: la password puo' mancare solo se la ricerca ha visto quella rete aperta.
    function wifiFormError(ssid, pw, networks) {
        if (!ssid) return tx('settings.net_manca_il_nome');
        if (!pw && (networks || []).some(function (n) { return n.ssid === ssid && !n.secured; })) return null;
        return wifiPasswordError(pw);
    }
    // Indirizzi da aprire dopo un riavvio di rete: in casa con il nome .local, in hotspot con l'indirizzo fisso.
    function netUrls(loc, hostname, address) {
        var proto = (loc && loc.protocol) || 'http:', port = loc && loc.port ? ':' + loc.port : '';
        return { home: proto + '//' + (hostname || 'matsynth') + '.local' + port + '/',
                 hotspot: proto + '//' + (address || '10.42.0.1') + port + '/' };
    }

    // Elenco schede (/api/audio_devices): forma {devices:[{id,name}], current}.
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
                     reason: t.is_recording ? tx('settings.blocked_recording') : tx('settings.blocked_playing'),
                     warnings: warnings };
        }
        if (snap.project && snap.project.dirty) warnings.push(tx('settings.il_progetto_ha_modifiche_non'));
        if (snap.scene && snap.scene.dirty) warnings.push(tx('settings.la_scena_ha_modifiche_non'));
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
        var msg = e.message || res.message || tx('settings.errore');
        var d = e.details || {};
        if (e.code === 'DEVICE_IN_USE' && Array.isArray(d.parts) && d.parts.length) {
            msg += tx('settings.parti') + d.parts.map(function (p) { return Number(p) + 1; }).join(', ') + ')';
        }
        if (res.unknown_outcome) msg += tx('settings.controlla_lo_stato_prima_di');
        return msg;
    }

    // Synth Mug-73 e JACK (campo `engine` di /api/audio_devices; letti da startfluid.sh, sez. 8).
    var ENGINE_RATES = [44100, 48000], ENGINE_PERIODS = [64, 128, 256, 512, 1024], ENGINE_NPERIODS = [2, 3, 4];
    var ENGINE_DEFAULTS = { available: false, mug73_available: false, organ_available: false, epiano_available: false, solina_available: false, dx7_available: false, cguitar_available: false, fallback: false, mug73: false, organ: false, epiano: false, solina: false, dx7: false, cguitar: false, audio_rate: 48000, jack_period: 128, jack_periods: 3, mug73_outputs: '1,2', mug73_level_db: 0 };

    function engineView(body) {
        var e = isObj(body) && isObj(body.engine) ? body.engine : {};
        var v = {};
        Object.keys(ENGINE_DEFAULTS).forEach(function (k) { v[k] = ENGINE_DEFAULTS[k]; });
        v.available = e.available === true;
        v.mug73_available = v.available && e.mug73_available === true;
        v.mug73 = e.mug73 === true;
        v.organ_available = v.available && e.organ_available === true;
        v.organ = e.organ === true;
        v.epiano_available = v.available && e.epiano_available === true;
        v.epiano = e.epiano === true;
        v.solina_available = v.available && e.solina_available === true;
        v.solina = e.solina === true;
        v.dx7_available = v.available && e.dx7_available === true;
        v.dx7 = e.dx7 === true;
        ['cguitar'].forEach(function (k) {
            v[k + '_available'] = v.available && e[k + '_available'] === true;
            v[k] = e[k] === true;
        });
        v.fallback = e.fallback === true;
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

    // Solo i campi cambiati, nella forma di POST /api/save_hardware.
    function engineChanges(view, form) {
        var body = {};
        if (!view || !form) return body;
        ['mug73', 'organ', 'epiano', 'solina', 'dx7', 'cguitar', 'audio_rate', 'jack_period', 'jack_periods', 'mug73_outputs'].forEach(function (k) {
            if (form[k] !== undefined && form[k] !== view[k]) body[k] = form[k];
        });
        return body;
    }

    // Matrice dei collegamenti audio (GET/POST /api/audio_routes, jack_routes.py). Una riga per coppia di
    // uscite, una colonna per sorgente; {fluidsynth: ["1,2"], mug73: ["3,4"]}.
    var ROUTE_SOURCES = [{ id: 'fluidsynth', label: 'FluidSynth' }, { id: 'mug73', label: 'Mug-73' },
        { id: 'organ', label: tx('live.organo') }, { id: 'epiano', label: tx('live.piano_elettrico') }, { id: 'solina', label: 'Solina' }, { id: 'dx7', label: 'DX7' },
        { id: 'cguitar', label: tx('guitar.classica') }, { id: 'matape', label: tx('audio.tracce_audio') }];
    var PAIR_RE = /^(\d{1,2}),(\d{1,2})$/;

    function validPair(p) {
        var m = typeof p === 'string' ? PAIR_RE.exec(p) : null;
        return !!m && +m[1] % 2 === 1 && +m[1] < 64 && +m[2] === +m[1] + 1;
    }
    // Destinazione: coppia stereo ("3,4") o uscita singola in mono ("3").
    function validDest(p) { return validPair(p) || (typeof p === 'string' && /^[1-9]\d?$/.test(p) && +p <= 64); }
    function pairStart(p) { return +p.split(',')[0]; }
    function sortPairs(list) {
        return list.filter(function (p, i) { return list.indexOf(p) === i; }).sort(function (a, b) {
            return pairStart(a) - pairStart(b) || (a.indexOf(',') < 0 ? 1 : 0) - (b.indexOf(',') < 0 ? 1 : 0);
        });
    }
    function pairLabel(p) { return p.indexOf(',') < 0 ? p + ' ' + tx('settings.mono') : p.replace(',', '–'); }

    function routesView(body) {
        var b = isObj(body) ? body : {};
        var j = isObj(b.jack) ? b.jack : {};
        var live = isObj(j.live) ? j.live : {};
        var routes = {};
        var sources = ROUTE_SOURCES.map(function (s) {
            var r = isObj(b.routes) && Array.isArray(b.routes[s.id]) ? b.routes[s.id].filter(validDest) : [];
            routes[s.id] = sortPairs(r);
            var l = isObj(live[s.id]) ? live[s.id] : {};
            return { id: s.id, label: s.label, present: l.present === true,
                     live: Array.isArray(l.pairs) ? sortPairs(l.pairs.filter(validDest)) : [], irregular: l.irregular === true };
        });
        return {
            routes: routes, sources: sources, mug73: b.mug73 === true, organ: b.organ === true, epiano: b.epiano === true, solina: b.solina === true, dx7: b.dx7 === true,
            cguitar: b.cguitar === true,
            jack: { running: j.running === true, rate: +j.rate || 0, buffer: +j.buffer || 0, outputs: +j.outputs || 0 }
        };
    }

    // Righe della matrice: le coppie della scheda (JACK attivo: uscite reali; altrimenti i canali della scheda
    // scelta) piu' quelle salvate che la scheda non ha, segnate `extra`.
    function pairRows(channels, routes, mono) {
        var rows = outputPairs(channels).map(function (p) { return { pair: p, extra: false }; });
        if (mono) {
            var n = channels >= 2 ? Math.min(channels, 64) : 2;
            for (var i = 1; i <= n; i++) rows.push({ pair: String(i), extra: false });
        }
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
        engineView: engineView, latencyMs: latencyMs, outputPairs: outputPairs, engineChanges: engineChanges,
        routesView: routesView, pairRows: pairRows, toggleRoute: toggleRoute, routesDiff: routesDiff,
        routesSummary: routesSummary, liveMismatch: liveMismatch, validPair: validPair, validDest: validDest,
        validateAlias: validateAlias, portStatusInfo: portStatusInfo, descriptorLabel: descriptorLabel,
        portChoices: portChoices, deviceBody: deviceBody, networkView: networkView,
        wifiPasswordError: wifiPasswordError, wifiFormError: wifiFormError, netUrls: netUrls,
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
            var cancel = btn(tx('settings.annulla'), 'ms-btn-secondary');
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
                        var console_ = b.synth && b.synth.console === 'available' ? tx('settings.console_fluidsynth_disponibile') : tx('settings.console_fluidsynth_non_disponibile');
                        finish(b.synth && b.synth.console === 'available' ? 'ok' : 'warn',
                            tx('settings.restart_confirmed', { console: console_ }));
                        if (onBack) onBack(r);
                    } else if (verdict === 'unconfirmed') {
                        finish('error', tx('settings.restart_unconfirmed', { s: Math.round(RESTART_DOWN_WAIT_MS / 1000) }));
                    } else if (verdict === 'unreachable') {
                        finish('error', tx('settings.restart_unreachable', { s: Math.round(RESTART_TOTAL_MS / 1000) }));
                    } else {
                        setStatus(out, 'busy', sawDown ? tx('settings.riavvio_in_corso_servizio_fermo') : tx('settings.riavvio_richiesto_attendo_che_il'));
                        timer = setTimeout(tick, 2000);
                    }
                });
            }
            timer = setTimeout(tick, 1500);
        }

        // POST /api/save_hardware: salva i soli campi passati e riavvia. 200 = riavvio RICHIESTO, non eseguito.
        function requestRestart(body, out, onBack) {
            setStatus(out, 'busy', tx('settings.invio_della_richiesta_di_riavvio'));
            return http.request('POST', '/api/save_hardware', body).then(function (r) {
                if (r.ok) {
                    setStatus(out, 'busy', tx('settings.richiesta_accettata_riavvio_non_an'));
                    watchRestart(out, onBack);
                } else if (r.unknown_outcome) {
                    setStatus(out, 'warn', errorText(r) + tx('settings.osservo_se_il_servizio_si'));
                    watchRestart(out, onBack);
                } else {
                    setStatus(out, 'error', tx('settings.riavvio_non_richiesto') + errorText(r));
                }
            });
        }

        function reloadButton() {
            return btn(tx('settings.ricarica_la_pagina'), 'ms-btn-secondary', 'sync-alt', { 'data-act': 'reload' });
        }

        /* ── Modalita' di rete, nuova rete Wi-Fi, password hotspot ──────── */
        // Tutti i messaggi stanno DOPO i comandi della loro scheda: comparendo non spostano cio' che si sta toccando.
        function netCards(host, gen) {
            var info = null, networks = [], hostname = '', ips = [];
            function input(id, type) {
                return h('input', { id: id, type: type, class: 'ms-select', maxlength: id === 'st-net-ssid' ? '32' : '63',
                    autocomplete: type === 'password' ? 'new-password' : 'off', autocapitalize: 'none', spellcheck: 'false' });
            }
            function check(label) {
                var box = h('input', { type: 'checkbox', class: 'pp-check' });
                return { input: box, row: h('label', { class: 'pp-checkrow' }, [box, h('span', { text: label })]) };
            }
            function showToggle(fields) {
                var c = check(tx('settings.net_mostra_password'));
                c.input.addEventListener('change', function () { fields.forEach(function (f) { f.type = c.input.checked ? 'text' : 'password'; }); });
                return c.row;
            }
            function hotspotName() { return info ? info.hotspot.ssid : 'MatSynth'; }

            // Riavvio nella modalita' scelta: dopo, il tablet e' (o puo' essere) su un'altra rete, quindi non si aspetta
            // il ritorno del servizio: si dice dove ricollegarsi.
            function askReboot(mode, profile, box, out) {
                var g = snapshotGuard();
                var u = netUrls(root.location, hostname, info && info.hotspot.address);
                askConfirm(box, {
                    title: mode === 'hotspot' ? tx('settings.net_titolo_hotspot') : tx('settings.net_titolo_wifi'),
                    text: mode === 'hotspot' ? tx('settings.net_conferma_hotspot', { ssid: hotspotName() })
                        : profile ? tx('settings.net_conferma_rete', { rete: profile, ssid: hotspotName() })
                        : tx('settings.net_conferma_wifi', { ssid: hotspotName() }),
                    warnings: g.warnings, blocked: g.blocked ? g.reason : '',
                    confirmLabel: tx('settings.conferma_riavvio'),
                    onConfirm: function () {
                        setBusy(true);
                        setStatus(out, 'busy', tx('settings.invio_della_richiesta_di_riavvio'));
                        http.request('POST', '/api/net/reboot', { mode: mode, profile: profile || '' }).then(function (r) {
                            if (!r.ok && !r.unknown_outcome) { setBusy(false); setStatus(out, 'error', tx('settings.riavvio_non_richiesto') + errorText(r)); return; }
                            // Il nome .local non si risolve su tutti i tablet: se si torna sulla rete di adesso vale anche l'IP.
                            var sameNet = !profile && info && info.active && info.active.mode === 'wifi' && ips.length;
                            setStatus(out, 'warn', mode === 'hotspot' ? tx('settings.net_dopo_hotspot', { ssid: hotspotName(), url: u.hotspot })
                                : tx('settings.net_dopo_wifi', { url: u.home, ssid: hotspotName(), hotspot: u.hotspot }) +
                                  (sameNet ? tx('settings.net_dopo_ip', { url: netUrls(root.location, hostname, ips[0]).hotspot }) : ''));
                        });
                    }
                });
            }

            /* Modalita' */
            var modeVal = h('span', { class: 'st-val', text: tx('settings.lettura') });
            var toWifi = btn(tx('settings.net_riavvia_in_wifi'), 'ms-btn-secondary', 'wifi');
            var toHot = btn(tx('settings.net_riavvia_in_hotspot'), 'ms-btn-secondary', 'broadcast-tower');
            var modeOut = status(), modeBox = h('div');
            host.appendChild(card(tx('settings.net_modalita'), [
                note(tx('settings.net_modalita_nota')),
                h('p', { class: 'st-line' }, [h('span', { class: 'st-key', text: tx('settings.net_adesso') }), modeVal]),
                h('div', { class: 'ms-actions' }, [toWifi, toHot]), modeOut, modeBox]));
            toWifi.addEventListener('click', function () { askReboot('wifi', '', modeBox, modeOut); });
            toHot.addEventListener('click', function () { askReboot('hotspot', '', modeBox, modeOut); });

            /* Nuova rete */
            var scanB = btn(tx('settings.net_cerca_reti'), 'ms-btn-secondary', 'search');
            var list = h('select', { id: 'st-net-list', class: 'ms-select' }, [h('option', { value: '', text: tx('settings.net_elenco_vuoto') })]);
            var ssid = input('st-net-ssid', 'text');
            var pw = input('st-net-pw', 'password');
            var hidden = check(tx('settings.net_rete_nascosta'));
            var saveB = btn(tx('settings.net_salva_rete'), 'st-primary', 'save');
            var wifiOut = status(), wifiBox = h('div');
            host.appendChild(card(tx('settings.net_nuova_rete'), [
                note(tx('settings.net_nuova_rete_nota')),
                h('div', { class: 'ms-actions' }, [scanB]),
                field(tx('settings.net_reti_trovate'), list, 'st-net-list'),
                field(tx('settings.net_nome_rete'), ssid, 'st-net-ssid'),
                field(tx('settings.net_password'), pw, 'st-net-pw'),
                showToggle([pw]), hidden.row,
                h('div', { class: 'ms-actions' }, [saveB]), wifiOut, wifiBox]));
            list.addEventListener('change', function () { if (list.value) { ssid.value = list.value; pw.value = ''; pw.focus(); } });
            scanB.addEventListener('click', function () {
                busy(scanB, function () {
                    setStatus(wifiOut, 'busy', tx('settings.net_ricerca_in_corso'));
                    return http.request('GET', '/api/net/scan', null, { timeout: 60000 }).then(function (r) {
                        if (gen !== loadGen) return;
                        if (!r.ok) { setStatus(wifiOut, 'error', errorText(r)); return; }
                        networks = (r.body && r.body.networks) || [];
                        list.textContent = '';
                        list.appendChild(h('option', { value: '', text: networks.length ? tx('settings.net_scegli') : tx('settings.net_nessuna_trovata') }));
                        networks.forEach(function (n) {
                            list.appendChild(h('option', { value: n.ssid, text: n.ssid + ' · ' + n.signal + '%' + (n.secured ? '' : tx('settings.net_aperta')) }));
                        });
                        setStatus(wifiOut, networks.length ? 'ok' : 'warn',
                            networks.length ? tx('settings.net_trovate', { n: networks.length }) : tx('settings.net_nessuna_trovata_aiuto'));
                    });
                });
            });
            saveB.addEventListener('click', function () {
                var name = ssid.value, bad = wifiFormError(name, pw.value, networks);
                if (bad) { setStatus(wifiOut, 'error', bad); return; }
                busy(saveB, function () {
                    setStatus(wifiOut, 'busy', tx('settings.net_salvataggio'));
                    return http.request('POST', '/api/net/wifi', { ssid: name, password: pw.value, hidden: hidden.input.checked }).then(function (r) {
                        if (!r.ok) { setStatus(wifiOut, 'error', errorText(r)); return; }
                        pw.value = '';
                        setStatus(wifiOut, 'ok', tx('settings.net_rete_salvata', { rete: name }));
                        askReboot('wifi', name, wifiBox, wifiOut);
                    });
                });
            });

            /* Password hotspot */
            var hp1 = input('st-net-hp1', 'password');
            var hp2 = input('st-net-hp2', 'password');
            var hpSave = btn(tx('settings.net_cambia_password'), 'st-primary', 'key');
            var hpOut = status();
            var hpName = h('span', { class: 'st-val', text: '—' });
            host.appendChild(card(tx('settings.net_password_hotspot'), [
                note(tx('settings.net_password_hotspot_nota')),
                h('p', { class: 'st-line' }, [h('span', { class: 'st-key', text: tx('settings.net_nome_rete') }), hpName]),
                field(tx('settings.net_nuova_password'), hp1, 'st-net-hp1'),
                field(tx('settings.net_ripeti_password'), hp2, 'st-net-hp2'),
                showToggle([hp1, hp2]),
                h('div', { class: 'ms-actions' }, [hpSave]), hpOut]));
            hpSave.addEventListener('click', function () {
                var bad = wifiPasswordError(hp1.value) || (hp1.value !== hp2.value ? tx('settings.net_password_diverse') : null);
                if (bad) { setStatus(hpOut, 'error', bad); return; }
                busy(hpSave, function () {
                    setStatus(hpOut, 'busy', tx('settings.net_salvataggio'));
                    return http.request('POST', '/api/net/hotspot_password', { password: hp1.value }).then(function (r) {
                        if (!r.ok) { setStatus(hpOut, 'error', errorText(r)); return; }
                        hp1.value = hp2.value = '';
                        setStatus(hpOut, 'ok', tx('settings.net_password_cambiata'));
                    });
                });
            });

            var actions = [toWifi, toHot, scanB, saveB, hpSave];
            function setBusy(on) { actions.forEach(function (b) { b.disabled = on; }); }
            setBusy(true);

            Promise.all([http.request('GET', '/api/net/status'), http.request('GET', '/api/network')]).then(function (res) {
                if (gen !== loadGen) return;
                var r = res[0];
                hostname = res[1].ok && res[1].body ? res[1].body.hostname : '';
                ips = res[1].ok && res[1].body ? cleanIps(res[1].body.ips).filter(function (ip) { return /^\d+(\.\d+){3}$/.test(ip); }) : [];
                if (!r.ok || !r.body || !r.body.hotspot) { modeVal.textContent = '—'; setStatus(modeOut, 'error', errorText(r)); return; }
                info = r.body;
                var a = info.active || {};
                modeVal.textContent = a.mode === 'hotspot' ? tx('settings.net_attivo_hotspot', { ssid: info.hotspot.ssid })
                    : a.mode === 'wifi' ? tx('settings.net_attivo_wifi', { rete: a.name }) : tx('settings.net_attivo_nessuno');
                hpName.textContent = info.hotspot.ssid;
                if (!info.available || !info.helper) {
                    setStatus(modeOut, 'warn', info.available ? tx('settings.net_manca_installazione') : tx('settings.net_non_disponibile'));
                    scanB.disabled = !info.available;
                    return;
                }
                setBusy(false);
            });
        }

        /* ── Scheda: Connessione ────────────────────────────────────────── */
        function renderConnessione(host, gen) {
            var out = status();
            var conn = state.get('connection');
            var live = h('p', { class: 'st-line' }, [h('span', { class: 'st-key', text: tx('settings.collegamento_a_matsynth') })]);
            function drawLive(c) {
                var old = live.querySelector('.st-badge');
                if (old) old.remove();
                live.appendChild(badge(c.connected ? { label: tx('settings.attivo'), tone: 'ok' } : { label: c.ever_connected ? tx('settings.perso') : tx('settings.in_attesa'), tone: c.ever_connected ? 'error' : 'warn' }));
            }
            drawLive(conn);
            // Si aggiorna da solo (la scheda puo' aprirsi prima che il socket si colleghi); l'iscrizione cade al cambio scheda.
            tabUnsub = state.subscribe('connection', drawLive);
            var netBox = h('div', { class: 'st-net' }, [h('p', { class: 'ms-note', text: tx('settings.lettura_della_rete') })]);
            var refresh = btn(tx('settings.aggiorna'), 'ms-btn-secondary', 'sync-alt');
            refresh.addEventListener('click', function () { busy(refresh, function () { return load(); }); });
            host.appendChild(card(tx('settings.rete'), [live, netBox, h('div', { class: 'ms-actions' }, [refresh]), out]));
            netCards(host, gen);
            host.appendChild(card(tx('settings.aprire_matsynth_da_un_altro'), [
                note(tx('settings.collega_telefono_o_tablet_alla') +
                     tx('settings.gli_indirizzi_sono_quelli_dichiara'))]));

            function load() {
                setStatus(out, 'busy', tx('settings.lettura_in_corso'));
                return http.request('GET', '/api/network').then(function (r) {
                    if (gen !== loadGen) return;
                    netBox.textContent = '';
                    if (!r.ok) { setStatus(out, 'error', tx('settings.impossibile_leggere_la_rete') + errorText(r)); return; }
                    setStatus(out, '', '');
                    var v = networkView(r.body, { protocol: root.location.protocol, port: root.location.port });
                    netBox.appendChild(h('p', { class: 'st-line' }, [
                        h('span', { class: 'st-key', text: tx('settings.rete') }),
                        badge(v.hasNetwork ? { label: tx('settings.indirizzo_assegnato'), tone: 'ok' } : { label: tx('settings.nessuna_rete'), tone: 'warn' })]));
                    if (v.hostname) {
                        netBox.appendChild(h('p', { class: 'st-line' }, [
                            h('span', { class: 'st-key', text: tx('settings.nome') }), h('span', { class: 'st-val', text: v.mdns })]));
                    }
                    if (v.hasNetwork) {
                        v.addresses.forEach(function (a) {
                            netBox.appendChild(h('p', { class: 'st-line' }, [
                                h('span', { class: 'st-key', text: tx('settings.indirizzo') }), h('span', { class: 'st-val', text: a.ip }),
                                h('a', { class: 'st-link', href: a.url, text: a.url })]));
                        });
                    } else {
                        netBox.appendChild(note(tx('settings.nessun_indirizzo_di_rete_il')));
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
            var mono = h('input', { type: 'checkbox' });
            mono.addEventListener('change', function () { draw(); });
            var head = h('div', { class: 'st-line' }, [h('span', { class: 'st-key', text: 'JACK' }), h('span', { class: 'st-val', text: tx('settings.lettura') })]);
            var grid = h('div', { class: 'st-matrix-wrap' });
            var summary = h('div', { class: 'st-matrix-sum', 'aria-live': 'polite' });
            var out = status();
            var applyB = btn(tx('settings.applica'), 'st-primary', 'check');
            var undoB = btn(tx('settings.annulla_modifiche'), 'ms-btn-secondary', 'undo');
            applyB.disabled = undoB.disabled = true;
            host.appendChild(card(tx('settings.collegamenti_audio'), [
                note(tx('settings.da_quale_uscita_della_scheda') +
                     tx('settings.piu_synth_sulla_stessa_coppia')),
                head, h('label', { class: 'st-line' }, [mono, h('span', { text: tx('settings.uscite_singole') })]),
                grid, summary, h('div', { class: 'ms-actions' }, [applyB, undoB]), out]));

            function channels() { return view && view.jack.running && view.jack.outputs ? view.jack.outputs : cardChannels; }

            function draw() {
                if (!view) return;
                var j = view.jack;
                head.textContent = '';
                head.appendChild(h('span', { class: 'st-key', text: 'JACK' }));
                head.appendChild(badge(j.running ? { label: tx('settings.attivo'), tone: 'ok' } : { label: tx('settings.non_attivo'), tone: 'dim' }));
                if (j.running) {
                    head.appendChild(h('span', { class: 'st-val', text: [(j.rate / 1000).toLocaleString(i18n.locale()) + ' kHz',
                        j.buffer + tx('settings.campioni'), j.outputs + tx('settings.uscite_3')].join(' · ') }));
                }
                var diff = routesDiff(view.routes, edited);
                var mism = liveMismatch(view);
                var table = h('table', { class: 'st-matrix' });
                var hr = h('tr', null, [h('th', { scope: 'col', class: 'st-mx-corner', text: tx('settings.uscite') })]);
                view.sources.forEach(function (s) {
                    var off = (s.id === 'mug73' && !view.mug73) || (s.id === 'organ' && !view.organ) || (s.id === 'epiano' && !view.epiano) || (s.id === 'solina' && !view.solina) || (s.id === 'dx7' && !view.dx7)
                        || (s.id === 'cguitar' && !view.cguitar);
                    var idle = s.id === 'matape' && !s.present;       // gira solo con le tracce audio: assente e' normale
                    var sub = !j.running || idle ? '' : off ? tx('settings.spento') : !s.present ? tx('settings.non_avviato') : mism.indexOf(s.id) >= 0
                        ? tx('settings.in_uso_3') + (s.live.map(pairLabel).join(', ') || tx('settings.nessuna')) + (s.irregular ? tx('settings.altri') : '') : '';
                    hr.appendChild(h('th', { scope: 'col', 'data-off': off || (j.running && !s.present && !idle) ? 'true' : null }, [
                        h('span', { text: s.label }), sub ? h('small', { text: sub }) : null]));
                });
                table.appendChild(h('thead', null, [hr]));
                var tb = h('tbody');
                pairRows(channels(), edited, mono.checked).forEach(function (row) {
                    var tr = h('tr', { 'data-extra': row.extra ? 'true' : null }, [
                        h('th', { scope: 'row' }, [h('span', { text: pairLabel(row.pair) }), row.extra ? h('small', { text: tx('settings.non_sulla_scheda') }) : null])]);
                    view.sources.forEach(function (s) {
                        var on = edited[s.id].indexOf(row.pair) >= 0;
                        var was = view.routes[s.id].indexOf(row.pair) >= 0;
                        var cell = h('button', {
                            type: 'button', class: 'st-mx-cell', 'aria-pressed': on ? 'true' : 'false',
                            'data-pending': on !== was ? 'true' : null,
                            'aria-label': tx('settings.mx_cell', { source: s.label, pair: pairLabel(row.pair), state: on ? tx('settings.collegato') : tx('settings.scollegato'), pending: on !== was ? tx('settings.da_applicare') : '' })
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
                    summary.appendChild(h('p', { class: 'st-line' }, [h('span', { class: 'st-key', text: tx('settings.uscite_2') + pairLabel(l.pair) }),
                        h('span', { class: 'st-val', text: l.labels.join(' + ') })]));
                });
                sum.silent.forEach(function (lbl) { summary.appendChild(h('p', { class: 'st-warn', text: tx('settings.silent_source', { source: lbl }) })); });
                if (!j.running) summary.appendChild(note(tx('settings.jack_non_e_attivo_si') +
                    tx('settings.i_collegamenti_salvati_valgono_dal')));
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
                setStatus(out, 'busy', tx('settings.applico_i_collegamenti'));
                http.request('POST', '/api/audio_routes', { routes: diff }).then(function (r) {
                        applying = false;
                        if (gen !== loadGen) return;
                        if (!r.ok) draw();
                        if (!r.ok) { setStatus(out, 'error', tx('settings.collegamenti_non_salvati') + errorText(r)); return; }
                        view = routesView(r.body);
                        edited = copyRoutes(view.routes);
                        var a = isObj(r.body.applied) ? r.body.applied : {};
                        draw();
                        if (!a.running) setStatus(out, 'ok', tx('settings.salvati_jack_non_e_attivo'));
                        else if (Array.isArray(a.errors) && a.errors.length) setStatus(out, 'error', tx('settings.salvati_ma_non_applicati_del') + a.errors.join('; ') + '.');
                        else if (Array.isArray(a.missing) && a.missing.length) setStatus(out, 'warn', tx('settings.applied_missing', { list: a.missing.map(function (k) {
                            return (ROUTE_SOURCES.filter(function (s) { return s.id === k; })[0] || { label: k }).label; }).join(', ') }));
                        else setStatus(out, 'ok', tx('settings.collegamenti_applicati_e_salvati'));
                });
            });
            undoB.addEventListener('click', function () {
                edited = copyRoutes(view.routes);
                setStatus(out, '', '');
                draw();
            });

            http.request('GET', '/api/audio_routes').then(function (r) {
                if (gen !== loadGen) return;
                if (!r.ok) { head.lastChild.textContent = tx('settings.non_disponibile'); setStatus(out, 'error', tx('settings.lettura_dei_collegamenti_non_riusc') + errorText(r)); return; }
                view = routesView(r.body);
                edited = copyRoutes(view.routes);
                draw();
            });

            return { setChannels: function (n) { cardChannels = n; draw(); } };
        }

        /* ── Ingresso di registrazione delle tracce audio (GET/POST /api/audio_input) ── */
        function renderInput(host, gen) {
            var sel = h('select', { id: 'st-au-input', class: 'ms-select', disabled: true });
            var late = h('input', { id: 'st-au-latency', type: 'number', class: 'ms-select', min: '-500', max: '500', step: '1', disabled: true });
            var out = status();
            var info = note('');
            function show(b) {
                var options = root.MatSynth.studioAudio.inputOptions(b.captures, b.channels);
                sel.textContent = '';
                options.forEach(function (o) { sel.appendChild(h('option', { value: o.value, text: o.label })); });
                sel.value = (b.channels || []).join(',');
                late.value = String(b.latency_ms || 0);
                sel.disabled = late.disabled = false;
                info.textContent = b.restart_needed ? tx('audio.ingresso_dopo_il_riavvio') : '';
            }
            function save() {
                var channels = sel.value ? sel.value.split(',').map(Number) : [];
                http.request('POST', '/api/audio_input', { channels: channels, latency_ms: Math.round(+late.value || 0) }).then(function (r) {
                    if (gen !== loadGen) return;
                    if (!r.ok) { setStatus(out, 'error', errorText(r)); return; }
                    show(r.body);
                    setStatus(out, 'ok', tx('audio.ingresso_salvato'));
                });
            }
            sel.addEventListener('change', save);
            late.addEventListener('change', save);
            host.appendChild(card(tx('audio.ingresso_di_registrazione'), [
                note(tx('audio.ingresso_spiegazione')),
                field(tx('audio.ingresso'), sel, 'st-au-input'),
                field(tx('audio.correzione_latenza_ms'), late, 'st-au-latency'),
                info, out]));
            http.request('GET', '/api/audio_input').then(function (r) {
                if (gen !== loadGen) return;
                if (r.ok) show(r.body); else setStatus(out, 'error', errorText(r));
            });
        }

        /* ── Scheda: Audio e hardware ───────────────────────────────────── */
        function renderAudio(host, gen) {
            var out = status();
            var audioSel = h('select', { id: 'st-audio', class: 'ms-select', disabled: true }, [h('option', { text: tx('settings.ricerca_schede_audio') })]);
            var audioState = null;
            var save = btn(tx('settings.salva_e_riavvia_il_servizio'), 'st-primary', 'save');
            save.disabled = true;
            var box = h('div');

            host.appendChild(card(tx('settings.uscita_audio_alsa'), [
                note(tx('settings.scheda_su_cui_fluidsynth_emette')),
                field(tx('settings.scheda_audio'), audioSel, 'st-audio')]));

            // JACK (FluidSynth instradabile sulle uscite della scheda) e, sopra JACK, il synth Mug-73.
            var engState = null, channelsOf = {};
            var engOn = h('input', { type: 'checkbox', id: 'st-mug73', disabled: true });
            var organOn = h('input', { type: 'checkbox', id: 'st-organ', disabled: true });
            var epianoOn = h('input', { type: 'checkbox', id: 'st-epiano', disabled: true });
            var solinaOn = h('input', { type: 'checkbox', id: 'st-solina', disabled: true });
            var dx7On = h('input', { type: 'checkbox', id: 'st-dx7', disabled: true });
            var cguitarOn = h('input', { type: 'checkbox', id: 'st-cguitar', disabled: true });
            function numSelect(id, values, fmt) {
                return h('select', { id: id, class: 'ms-select', disabled: true },
                    values.map(function (v) { return h('option', { value: String(v), text: fmt(v) }); }));
            }
            var rateSel = numSelect('st-rate', ENGINE_RATES, function (v) { return (v / 1000).toLocaleString(i18n.locale()) + ' kHz'; });
            var periodSel = numSelect('st-period', ENGINE_PERIODS, function (v) { return v + tx('settings.campioni'); });
            var nperSel = numSelect('st-nperiods', ENGINE_NPERIODS, String);
            var latency = h('p', { class: 'ms-note' });
            var jackNote = note(tx('settings.lettura_in_corso'));
            var engNote = note('');
            var jackWarn = h('p', { class: 'st-warn', hidden: true, text: tx('shell.jack_non_partito') });
            function drawLatency() {
                var ms = latencyMs(+periodSel.value, +nperSel.value, +rateSel.value);
                latency.textContent = tx('settings.latency', { ms: ms.toLocaleString(i18n.locale()) });
            }
            function drawSwitches() {
                if (!engState) return;
                organOn.disabled = !engState.organ_available;
                epianoOn.disabled = !engState.epiano_available;
                solinaOn.disabled = !engState.solina_available;
                dx7On.disabled = !engState.dx7_available;
                cguitarOn.disabled = !engState.cguitar_available;
                engOn.disabled = !engState.mug73_available;
                [rateSel, periodSel, nperSel].forEach(function (c) { c.disabled = !engState.available; });
            }
            [rateSel, periodSel, nperSel].forEach(function (s) { s.addEventListener('change', drawLatency); });
            audioSel.addEventListener('change', function () { matrix.setChannels(channelsOf[audioSel.value] || 0); });
            renderInput(host, gen);

            host.appendChild(card('JACK', [
                jackNote,
                jackWarn,
                field(tx('settings.frequenza_della_scheda'), rateSel, 'st-rate'),
                note(tx('settings.con_un_mixer_per_esempio')),
                field(tx('settings.periodo'), periodSel, 'st-period'),
                field(tx('settings.numero_di_periodi'), nperSel, 'st-nperiods'),
                latency,
                note(tx('settings.se_jack_non_parte_scheda'))]));
            // Livello di Mug-73 rispetto a FluidSynth: gia' tarato (stesso volume allo stesso fader); qui la
            // correzione a orecchio. Vale subito (POST /api/mug73/level), senza riavvio.
            var lvSel = h('select', { id: 'st-mug73-level', class: 'ms-select', disabled: true });
            for (var db = 12; db >= -12; db -= 2) lvSel.appendChild(h('option', { value: String(db), text: db === 0 ? tx('settings.0_db_tarato') : (db > 0 ? '+' : '−') + Math.abs(db) + ' dB' }));
            var lvOut = status();
            lvSel.addEventListener('change', function () {
                var v = +lvSel.value;
                lvSel.disabled = true;
                setStatus(lvOut, 'busy', tx('settings.invio'));
                http.request('POST', '/api/mug73/level', { db: v }).then(function (r) {
                    lvSel.disabled = false;
                    if (r.ok) { if (engState) engState.mug73_level_db = v; setStatus(lvOut, 'ok', tx('settings.livello_applicato')); }
                    else { setStatus(lvOut, 'error', tx('settings.livello_non_applicato') + errorText(r)); if (engState) lvSel.value = String(engState.mug73_level_db); }
                });
            });
            host.appendChild(card(tx('settings.synth_mug_73'), [
                engNote,
                h('label', { class: 'st-check', for: 'st-mug73' }, [engOn, h('span', { text: tx('settings.attiva_mug_73_accende_anche') })]),
                field(tx('settings.volume_rispetto_a_fluidsynth'), lvSel, 'st-mug73-level'),
                note(tx('settings.a_0_db_mug_73')),
                lvOut]));
            host.appendChild(card(tx('live.organo'), [
                note(tx('settings.organo_nota')),
                h('label', { class: 'st-check', for: 'st-organ' }, [organOn, h('span', { text: tx('settings.attiva_organo') })])]));
            host.appendChild(card(tx('live.piano_elettrico'), [
                note(tx('settings.piano_elettrico_nota')),
                h('label', { class: 'st-check', for: 'st-epiano' }, [epianoOn, h('span', { text: tx('settings.attiva_piano_elettrico') })])]));
            host.appendChild(card('Solina', [
                note(tx('settings.solina_nota')),
                h('label', { class: 'st-check', for: 'st-solina' }, [solinaOn, h('span', { text: tx('settings.attiva_solina') })])]));
            host.appendChild(card('DX7', [
                note(tx('settings.dx7_nota')),
                h('label', { class: 'st-check', for: 'st-dx7' }, [dx7On, h('span', { text: tx('settings.attiva_dx7') })])]));
            host.appendChild(card(tx('settings.chitarre'), [
                note(tx('settings.chitarre_nota')),
                h('label', { class: 'st-check', for: 'st-cguitar' }, [cguitarOn, h('span', { text: tx('settings.attiva_cguitar') })])]));
            var matrix = routesCard(host, gen);
            host.appendChild(card(tx('settings.riavvio'), [
                note(tx('settings.salvare_riavvia_il_servizio_matsyn')),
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
                if (view.currentMissing) sel.appendChild(h('option', { value: view.current, text: tx('settings.salvata') + view.current + ' (non rilevata)' }));
                view.options.forEach(function (o) { sel.appendChild(h('option', { value: o.id, text: o.name })); });
                sel.value = view.current || '';
                if (sel.value !== (view.current || '')) sel.value = '';
            }

            http.request('GET', '/api/audio_devices').then(function (r0) {
                if (gen !== loadGen) return;
                var problems = [];
                if (r0.ok) {
                    audioState = deviceListView(r0.body); fill(audioSel, audioState, tx('settings.nessuna_scheda_audio_rilevata'), null);
                    (r0.body.devices || []).forEach(function (d) { if (isObj(d)) channelsOf[String(d.id)] = +d.channels || 0; });
                    engState = engineView(r0.body);
                    jackWarn.hidden = !engState.fallback;
                    engOn.checked = engState.mug73;
                    organOn.checked = engState.organ;
                    epianoOn.checked = engState.epiano;
                    solinaOn.checked = engState.solina;
                    dx7On.checked = engState.dx7;
                    cguitarOn.checked = engState.cguitar;
                    lvSel.value = String(Math.round(engState.mug73_level_db / 2) * 2);
                    lvSel.disabled = !engState.mug73_available;
                    rateSel.value = String(engState.audio_rate);
                    periodSel.value = String(engState.jack_period);
                    nperSel.value = String(engState.jack_periods);
                    matrix.setChannels(channelsOf[audioSel.value] || 0);
                    drawLatency();
                    drawSwitches();
                    jackNote.textContent = engState.available
                        ? tx('settings.jack_condivide_la_scheda_tra')
                        : tx('settings.jack_non_e_installato_su');
                    engNote.textContent = engState.mug73_available
                        ? tx('settings.il_synth_mug_73_gira')
                        : tx('settings.mug_73_non_e_installato');
                }
                else { audioSel.textContent = ''; audioSel.appendChild(h('option', { text: tx('settings.non_disponibile_2') })); problems.push(tx('settings.schede_audio') + errorText(r0)); }
                if (problems.length) setStatus(out, 'error', tx('settings.lettura_non_riuscita') + problems.join('; ') + ').');
                save.disabled = false;
            });

            save.addEventListener('click', function () {
                var body = {};
                if (audioState && audioSel.value && audioSel.value !== audioState.current) body.audio = audioSel.value;
                if (engState && engState.available) {
                    var eb = engineChanges(engState, { mug73: engOn.checked, organ: organOn.checked, epiano: epianoOn.checked, solina: solinaOn.checked, dx7: dx7On.checked,
                                                      cguitar: cguitarOn.checked, audio_rate: +rateSel.value, jack_period: +periodSel.value,
                                                      jack_periods: +nperSel.value });
                    Object.keys(eb).forEach(function (k) { body[k] = eb[k]; });
                }
                var changed = Object.keys(body).length > 0;
                var g = snapshotGuard();
                askConfirm(box, {
                    title: tx('settings.riavviare_il_servizio_matsynth'),
                    text: (changed ? tx('settings.verranno_salvate_le_modifiche_e') : tx('settings.nessuna_modifica_da_salvare_il')) +
                          tx('settings.audio_e_midi_si_interrompono'),
                    warnings: g.warnings, blocked: g.blocked ? g.reason : '',
                    confirmLabel: tx('settings.conferma_riavvio'),
                    onConfirm: function () { busy(save, function () { return requestRestart(body, out, function () { box.appendChild(reloadButton()); }); }); }
                });
            });
        }

        /* ── Scheda: MIDI ───────────────────────────────────────────────── */
        function renderMidi(host, gen) {
            var out = status();
            var showAll = !!renderMidi.showAll;
            var portsBox = h('div', { class: 'st-ports' }, [note(tx('settings.lettura_delle_porte'))]);
            var devBox = h('div', { class: 'st-devices' });
            var allToggle = h('input', { type: 'checkbox', id: 'st-all-ports' });
            allToggle.checked = showAll;
            allToggle.addEventListener('change', function () { renderMidi.showAll = allToggle.checked; load(); });
            var refresh = btn(tx('settings.aggiorna'), 'ms-btn-secondary', 'sync-alt');
            refresh.addEventListener('click', function () { busy(refresh, function () { return load(); }); });

            host.appendChild(card(tx('settings.porte_midi_rilevate'), [
                portsBox,
                h('label', { class: 'st-check', for: 'st-all-ports' }, [allToggle, h('span', { text: tx('settings.mostra_anche_le_porte_escluse') })]),
                h('div', { class: 'ms-actions' }, [refresh])]));
            host.appendChild(card(tx('settings.dispositivi_alias'), [
                note(tx('settings.un_alias_rappresenta_uno_strumento')),
                devBox, out]));
            host.appendChild(newDeviceCard());

            function newDeviceCard() {
                var alias = h('input', { id: 'st-new-alias', class: 'ms-select', type: 'text', maxlength: '32', autocapitalize: 'none', autocomplete: 'off', placeholder: tx('settings.es_fantom') });
                var label = h('input', { id: 'st-new-label', class: 'ms-select', type: 'text', maxlength: '64', placeholder: 'es. FANTOM-08' });
                var add = btn(tx('settings.aggiungi_dispositivo'), 'ms-btn-secondary', 'plus');
                var st = status();
                add.addEventListener('click', function () {
                    var a = alias.value.trim(), l = label.value.trim() || a;
                    var bad = validateAlias(a);
                    if (bad) { setStatus(st, 'error', bad); alias.focus(); return; }
                    busy(add, function () {
                        setStatus(st, 'busy', tx('settings.salvataggio'));
                        return http.request('PUT', '/api/midi/devices/' + encodeURIComponent(a), { label: l }).then(function (r) {
                            if (!r.ok) { setStatus(st, 'error', tx('settings.non_aggiunto') + errorText(r)); return; }
                            setStatus(st, 'ok', tx(r.http === 201 ? 'settings.device_created' : 'settings.device_updated', { alias: a }));
                            alias.value = ''; label.value = '';
                            load();
                        });
                    });
                });
                return card(tx('settings.nuovo_dispositivo'), [field(tx('settings.alias_nome_breve'), alias, 'st-new-alias'), field(tx('settings.etichetta'), label, 'st-new-label'),
                    h('div', { class: 'ms-actions' }, [add]), st]);
            }

            function deviceDirection(d, direction, ports, rowStatus) {
                var title = direction === 'input' ? tx('settings.ingresso') : tx('settings.uscita');
                var st = (d.status && d.status[direction]) || 'unbound';
                var info = portStatusInfo(st);
                var selId = 'st-' + d.alias + '-' + direction;
                var sel = h('select', { id: selId, class: 'ms-select' });
                var choices = portChoices(ports, direction, d.alias);
                sel.appendChild(h('option', { value: '', text: tx('settings.nessuna_non_associato') }));
                var cur = '';
                choices.forEach(function (c) {
                    sel.appendChild(h('option', { value: c.value, text: c.label }));
                    if (c.selected && !cur) cur = c.value;
                });
                sel.value = cur;
                var assoc = btn(tx('settings.associa'), 'ms-btn-secondary', 'link');
                assoc.addEventListener('click', function () {
                    busy(assoc, function () {
                        setStatus(rowStatus, 'busy', tx('settings.salvataggio_associazione'));
                        return http.request('PUT', '/api/midi/devices/' + encodeURIComponent(d.alias), deviceBody(direction, sel.value)).then(function (r) {
                            if (!r.ok) { setStatus(rowStatus, 'error', tx('settings.associazione_non_salvata') + errorText(r)); return; }
                            setStatus(rowStatus, 'ok', tx(sel.value ? 'settings.port_bound' : 'settings.port_unbound', { title: title, alias: d.alias }));
                            load(true);
                        });
                    });
                });
                var parts = [
                    h('p', { class: 'st-line' }, [h('span', { class: 'st-key', text: title }), badge(info),
                        h('span', { class: 'st-val', text: descriptorLabel(d[direction]) })]),
                    field(direction === 'input' ? tx('settings.input_port') : tx('settings.output_port'), sel, selId),
                    h('div', { class: 'ms-actions' }, [assoc])
                ];
                if (st === 'ambiguous' && d.candidates && Array.isArray(d.candidates[direction]) && d.candidates[direction].length) {
                    var cid = selId + '-cand';
                    var cs = h('select', { id: cid, class: 'ms-select' });
                    d.candidates[direction].forEach(function (n) { cs.appendChild(h('option', { value: n, text: n })); });
                    var pick = btn(tx('settings.usa_questa_porta'), 'ms-btn-secondary', 'check');
                    pick.addEventListener('click', function () {
                        busy(pick, function () {
                            setStatus(rowStatus, 'busy', tx('settings.selezione'));
                            return http.request('POST', '/api/midi/devices/' + encodeURIComponent(d.alias) + '/select', { direction: direction, port: cs.value }).then(function (r) {
                                if (!r.ok) { setStatus(rowStatus, 'error', tx('settings.scelta_non_applicata') + errorText(r)); return; }
                                setStatus(rowStatus, 'ok', tx('settings.porta_scelta_vale_fino_alla'));
                                load(true);
                            });
                        });
                    });
                    parts.push(note(tx('settings.piu_porte_corrispondono_a_questo')));
                    parts.push(field(tx('settings.porta_da_usare'), cs, cid));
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
                var del = btn(tx('settings.elimina_dispositivo'), 'ms-btn-secondary', 'trash');
                del.addEventListener('click', function () {
                    askConfirm(box, {
                        title: tx('settings.delete_device_q', { alias: d.alias }), text: tx('settings.le_associazioni_di_questo_strument'),
                        confirmLabel: tx('settings.elimina'), icon: 'trash',
                        onConfirm: function () {
                            busy(del, function () {
                                setStatus(rowStatus, 'busy', tx('settings.eliminazione'));
                                return http.request('DELETE', '/api/midi/devices/' + encodeURIComponent(d.alias)).then(function (r) {
                                    if (!r.ok) { setStatus(rowStatus, 'error', tx('settings.non_eliminato') + errorText(r)); return; }
                                    setStatus(out, 'ok', tx('settings.device_deleted', { alias: d.alias }));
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
                [['inputs', tx('settings.ingressi')], ['outputs', tx('settings.uscite')]].forEach(function (pair) {
                    var list = Array.isArray(p[pair[0]]) ? p[pair[0]] : [];
                    portsBox.appendChild(h('h4', { class: 'st-sub', text: pair[1] }));
                    if (!list.length) { portsBox.appendChild(note(tx('settings.nessuna_porta_rilevata'))); return; }
                    var ul = h('ul', { class: 'st-list' });
                    list.forEach(function (x) {
                        var li = h('li', null, [h('span', { class: 'st-val', text: descriptorLabel(x.descriptor) || x.name })]);
                        if (x.internal) li.appendChild(h('span', { class: 'st-badge', 'data-tone': 'dim', text: tx('settings.interna') }));
                        if (x.excluded) li.appendChild(h('span', { class: 'st-badge', 'data-tone': 'dim', text: EXCLUDED_LABEL[x.excluded] || tx('settings.esclusa') }));
                        (x.aliases || []).forEach(function (a) { li.appendChild(h('span', { class: 'st-badge', 'data-tone': 'ok', text: a })); });
                        ul.appendChild(li);
                    });
                    portsBox.appendChild(ul);
                });
            }

            function load(keepStatus) {
                if (!keepStatus) setStatus(out, 'busy', tx('settings.lettura_in_corso'));
                var q = renderMidi.showAll ? '?all=1' : '';
                return Promise.all([http.request('GET', '/api/midi/ports' + q), http.request('GET', '/api/midi/devices')]).then(function (rs) {
                    if (gen !== loadGen) return;
                    if (!keepStatus) setStatus(out, '', '');
                    if (rs[0].ok && rs[0].body) renderPorts(rs[0].body);
                    else { portsBox.textContent = ''; portsBox.appendChild(h('p', { class: 'st-status', 'data-kind': 'error', text: tx('settings.porte_non_lette') + errorText(rs[0]) })); }
                    devBox.textContent = '';
                    if (!rs[1].ok) { setStatus(out, 'error', tx('settings.dispositivi_non_letti') + errorText(rs[1])); return; }
                    var devs = rs[1].body && Array.isArray(rs[1].body.devices) ? rs[1].body.devices : [];
                    if (!devs.length) devBox.appendChild(note(tx('settings.nessun_dispositivo_registrato_aggi')));
                    devs.forEach(function (d) { devBox.appendChild(deviceCard(d, rs[0].ok ? rs[0].body : null)); });
                });
            }
            softRefresh = function () { load(true); };
            load();
        }

        /* ── Scheda: Lingua ─────────────────────────────────────────────── */
        // Una sola lingua per tutto il dispositivo (anche per il pannello del synth Mug-73). Il server la salva e la
        // pagina si ricarica: i testi si leggono una volta sola all'avvio (/lang.js). La musica non si ferma.
        var LANGUAGES = [{ id: 'it', name: 'Italiano' }, { id: 'en', name: 'English' }];
        function renderLingua(host) {
            var out = status();
            var choices = h('div', { class: 'st-mode-choices' });
            host.appendChild(card(tx('settings.lingua_titolo'), [note(tx('settings.lingua_nota')), choices, out]));
            var current = i18n.lang();
            LANGUAGES.forEach(function (l) {
                var selected = l.id === current;
                var b = h('button', { type: 'button', class: 'st-mode-btn', 'aria-pressed': selected ? 'true' : 'false', 'data-lang': l.id, lang: l.id }, [
                    h('strong', { text: l.name + (selected ? tx('settings.lingua_in_uso') : '') })]);
                b.addEventListener('click', function () {
                    if (l.id === current) return;
                    busy(b, function () {
                        setStatus(out, 'busy', tx('settings.lingua_salvataggio'));
                        return http.request('POST', '/api/ui_lang', { lang: l.id }).then(function (r) {
                            if (!r.ok) { setStatus(out, 'error', tx('settings.lingua_non_salvata') + errorText(r)); return; }
                            setStatus(out, 'ok', tx('settings.lingua_ricarico'));
                            root.location.reload();
                        });
                    });
                });
                choices.appendChild(b);
            });
        }

        /* ── Schede e apertura ──────────────────────────────────────────── */
        var RENDERERS = { connessione: renderConnessione, audio: renderAudio, midi: renderMidi, lingua: renderLingua };

        function buildTabs() {
            tabsEl.textContent = '';
            SECTIONS.forEach(function (s) {
                var b = h('button', { type: 'button', class: 'set-tab', id: 'st-tab-' + s.id, role: 'tab', 'aria-controls': 'st-body',
                    'aria-selected': s.id === active ? 'true' : 'false', tabindex: s.id === active ? '0' : '-1', 'data-section': s.id, text: s.title });
                tabsEl.appendChild(b);
            });
        }

        // Titolo della categoria in testa alla colonna di destra; sotto la categoria aperta, a sinistra, le sue voci
        // (i titoli delle schede appena disegnate): un tocco porta li'.
        function buildOutline(section) {
            var cards = bodyEl.querySelectorAll('.st-card');
            bodyEl.insertBefore(h('h2', { class: 'set-title', text: section.title }), bodyEl.firstChild);
            if (cards.length < 2) return;
            var subs = h('div', { class: 'set-subs', role: 'presentation' });
            Array.prototype.forEach.call(cards, function (card) {
                var title = card.querySelector('.ms-card-title');
                if (!title) return;
                var b = h('button', { type: 'button', class: 'set-sub', text: title.textContent });
                b.addEventListener('click', function () {
                    Array.prototype.forEach.call(subs.children, function (n) { n.removeAttribute('aria-current'); });
                    b.setAttribute('aria-current', 'true');
                    bodyEl.scrollTop += card.getBoundingClientRect().top - bodyEl.getBoundingClientRect().top - 8;
                });
                subs.appendChild(b);
            });
            var tab = tabsEl.querySelector('#st-tab-' + section.id);
            tabsEl.insertBefore(subs, tab.nextSibling);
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
            bodyEl.scrollTop = 0;
            RENDERERS[id](bodyEl, loadGen);
            buildOutline(SECTIONS.filter(function (s) { return s.id === id; })[0]);
        }

        tabsEl.addEventListener('click', function (e) {
            var t = e.target.closest ? e.target.closest('.set-tab') : null;
            if (t) show(t.getAttribute('data-section'));
        });
        tabsEl.addEventListener('keydown', function (e) {
            var next = e.key === 'ArrowRight' || e.key === 'ArrowDown';
            if (!next && e.key !== 'ArrowLeft' && e.key !== 'ArrowUp') return;
            var i = SECTIONS.map(function (s) { return s.id; }).indexOf(active);
            i = (i + (next ? 1 : SECTIONS.length - 1)) % SECTIONS.length;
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
