'use strict';
// Parti pure di static/js/settings.js e controlli statici della fase ui-offline-settings.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const S = require('../../home/matteo/matsynth_web/static/js/settings.js');

const WEB = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web');
const read = (rel) => fs.readFileSync(path.join(WEB, rel), 'utf8');

test('validateAlias: stessa regola di midi_router.ALIAS_RE', () => {
    ['keyboard-main', 'fantom', 'a', 'x1-y2', 'a'.repeat(32)].forEach(a => assert.equal(S.validateAlias(a), null, a));
    ['', '-x', 'Fantom', 'a b', 'a_b', 'a'.repeat(33), null, 5].forEach(a => assert.notEqual(S.validateAlias(a), null, String(a)));
});

test('portStatusInfo: etichette 3.5 e stato sconosciuto', () => {
    assert.equal(S.portStatusInfo('available').label, 'disponibile');
    assert.equal(S.portStatusInfo('missing').label, 'assente');
    assert.equal(S.portStatusInfo('ambiguous').label, 'ambigua');
    assert.equal(S.portStatusInfo('unbound').label, 'non associato');
    assert.equal(S.portStatusInfo('offline').tone, 'error');
    assert.equal(S.portStatusInfo('boh').label, 'boh');
    assert.equal(S.portStatusInfo(undefined).label, 'sconosciuto');
});

test('descriptorLabel', () => {
    assert.equal(S.descriptorLabel(null), 'Non associato');
    assert.equal(S.descriptorLabel({ client: 'FANTOM-08', port: 'FANTOM-08 MIDI 1' }), 'FANTOM-08 · FANTOM-08 MIDI 1');
    assert.equal(S.descriptorLabel({ client: 'Solo', port: '' }), 'Solo');
    assert.equal(S.descriptorLabel({ client: 'X', port: 'X' }), 'X');
});

test('portChoices: esclude le uscite interne, segna la porta gia\' associata, marca le escluse', () => {
    const ports = {
        inputs: [{ name: 'FANTOM-08:FANTOM-08 MIDI 1 20:0', descriptor: { client: 'FANTOM-08', port: 'FANTOM-08 MIDI 1' }, aliases: ['keyboard-main'], excluded: null },
                 { name: 'Midi Through:Midi Through Port-0 14:0', descriptor: { client: 'Midi Through', port: 'Midi Through Port-0' }, aliases: [], excluded: 'through' }],
        outputs: [{ name: 'FLUID Synth (1):Synth input port (1:0) 128:0', descriptor: { client: 'FLUID Synth', port: 'Synth input port' }, aliases: [], internal: true, excluded: null },
                  { name: 'FANTOM-08:FANTOM-08 MIDI 1 20:0', descriptor: { client: 'FANTOM-08', port: 'FANTOM-08 MIDI 1' }, aliases: ['fantom'], internal: false, excluded: null }]
    };
    const ins = S.portChoices(ports, 'input', 'keyboard-main');
    assert.equal(ins.length, 2);
    assert.equal(ins[0].selected, true);
    assert.equal(ins[1].selected, false);
    assert.match(ins[1].label, /Port-0 \(Midi Through\)$/);
    const outs = S.portChoices(ports, 'output', 'fantom');
    assert.equal(outs.length, 1);
    assert.equal(outs[0].selected, true);
    assert.deepEqual(S.portChoices(null, 'input', 'x'), []);
    assert.deepEqual(S.portChoices({}, 'output', 'x'), []);
});

test('deviceBody: from_port oppure null', () => {
    assert.deepEqual(S.deviceBody('input', 'FANTOM-08:x 20:0'), { input: { from_port: 'FANTOM-08:x 20:0' } });
    assert.deepEqual(S.deviceBody('output', ''), { output: null });
});

test('networkView: indirizzi, URL e rete assente', () => {
    const v = S.networkView({ hostname: 'matsynth', ips: ['192.168.4.1', 'fe80::1', ''] }, { protocol: 'http:', port: '5000' });
    assert.equal(v.mdns, 'matsynth.local');
    assert.equal(v.hasNetwork, true);
    assert.deepEqual(v.addresses.map(a => a.url), ['http://192.168.4.1:5000/', 'http://[fe80::1]:5000/']);
    assert.equal(v.mdnsUrl, 'http://matsynth.local:5000/');
    const none = S.networkView({ hostname: 'matsynth', ips: [] }, { protocol: 'http:', port: '' });
    assert.equal(none.hasNetwork, false);
    assert.equal(S.networkView(null, {}).hostname, '');
});

test('deviceListView: corrente non rilevato e lista malformata', () => {
    const v = S.deviceListView({ devices: [{ id: 'plughw:1', name: 'Scheda 1: USB' }, { id: '', name: 'x' }, null], current: 'plughw:2' });
    assert.deepEqual(v.options, [{ id: 'plughw:1', name: 'Scheda 1: USB' }]);
    assert.equal(v.currentMissing, true);
    assert.equal(S.deviceListView({ devices: [{ id: 'a' }], current: 'a' }).currentMissing, false);
    assert.deepEqual(S.deviceListView('boh').options, []);
});

test('restartGuard: blocca durante Play/Record, avvisa se non salvato', () => {
    assert.equal(S.restartGuard({ transport: { is_recording: true } }).blocked, true);
    assert.match(S.restartGuard({ transport: { is_playing: true } }).reason, /Riproduzione/);
    const g = S.restartGuard({ transport: {}, project: { dirty: true }, scene: { dirty: true } });
    assert.equal(g.blocked, false);
    assert.equal(g.warnings.length, 2);
    assert.deepEqual(S.restartGuard({}).warnings, []);
});

test('evaluateRestart: confermato solo se il servizio e\' sparito E tornato', () => {
    assert.equal(S.evaluateRestart({ elapsed: 3000, sawDown: false, up: true }), 'waiting');
    assert.equal(S.evaluateRestart({ elapsed: 5000, sawDown: true, up: false }), 'waiting');
    assert.equal(S.evaluateRestart({ elapsed: 9000, sawDown: true, up: true }), 'confirmed');
    // mai sparito: un 200 iniziale NON e' prova di riavvio
    assert.equal(S.evaluateRestart({ elapsed: S.RESTART_DOWN_WAIT_MS, sawDown: false, up: true }), 'unconfirmed');
    assert.equal(S.evaluateRestart({ elapsed: S.RESTART_TOTAL_MS, sawDown: true, up: false }), 'unreachable');
});

test('isServiceDown: rete/timeout/5xx = giu\'; 2xx e 4xx = risponde', () => {
    assert.equal(S.isServiceDown({ ok: true, http: 200 }), false);
    assert.equal(S.isServiceDown({ ok: false, http: 0, unknown_outcome: true }), true);
    assert.equal(S.isServiceDown({ ok: false, http: 502 }), true);
    assert.equal(S.isServiceDown({ ok: false, http: 404 }), false);
});

test('errorText: codice DEVICE_IN_USE con parti (1-based) e avviso su esito sconosciuto', () => {
    const r = { ok: false, error: { code: 'DEVICE_IN_USE', message: 'Dispositivo fantom usato da parti', details: { parts: [0, 4] } } };
    assert.equal(S.errorText(r), 'Dispositivo fantom usato da parti (parti: 1, 5)');
    const t = { ok: false, unknown_outcome: true, error: { code: 'CLIENT_TIMEOUT', message: 'Esito non confermato: nessuna risposta entro 8 s', details: {} } };
    assert.match(S.errorText(t), /Controlla lo stato prima di ripetere/);
    assert.equal(S.errorText({ ok: true }), '');
});

// ── Controlli statici ────────────────────────────────────────────────────

test('nessun riferimento a CDN o Google Fonts in template, CSS e JS (esclusi vendor e pagine legacy)', () => {
    const files = [];
    (function walk(dir) {
        fs.readdirSync(path.join(WEB, dir), { withFileTypes: true }).forEach(e => {
            const rel = dir + '/' + e.name;
            if (e.isDirectory()) { if (rel !== 'static/vendor') walk(rel); return; }
            if (/\.(html|css|js)$/.test(e.name) && !/old|loop/i.test(e.name)) files.push(rel);
        });
    })('templates');
    ['static'].forEach(d => (function walk(dir) {
        fs.readdirSync(path.join(WEB, dir), { withFileTypes: true }).forEach(e => {
            const rel = dir + '/' + e.name;
            if (e.isDirectory()) { if (rel !== 'static/vendor') walk(rel); return; }
            if (/\.(html|css|js)$/.test(e.name) && !/old|loop/i.test(e.name)) files.push(rel);
        });
    })(d));
    assert.ok(files.length > 10);
    files.forEach(f => {
        const src = read(f).replace(/\{#[\s\S]*?#\}/g, '').replace(/<!--[\s\S]*?-->/g, '').replace(/\/\*[\s\S]*?\*\//g, '');
        assert.ok(!/https?:\/\/(?!127\.0\.0\.1)/.test(src), f + ' contiene un URL esterno');
        assert.ok(!/googleapis|gstatic|cdn\./i.test(src), f + ' cita CDN/Google Fonts');
    });
});

test('asset vendor presenti, con licenza accanto, e referenziati dai template', () => {
    ['bootstrap/css/bootstrap.min.css', 'bootstrap/js/bootstrap.bundle.min.js', 'bootstrap/LICENSE',
     'fontawesome/css/fontawesome.min.css', 'fontawesome/css/solid.min.css', 'fontawesome/webfonts/fa-solid-900.woff2', 'fontawesome/LICENSE.txt',
     'socket.io/socket.io.min.js', 'socket.io/LICENSE', 'README.md'].forEach(f => {
        assert.ok(fs.existsSync(path.join(WEB, 'static', 'vendor', f)), f);
    });
    ['templates/index.html', 'templates/presets.html'].forEach(t => {
        const html = read(t);
        assert.match(html, /\/static\/vendor\/bootstrap\/css\/bootstrap\.min\.css/);
        assert.match(html, /\/static\/vendor\/fontawesome\/css\/solid\.min\.css/);
    });
    const index = read('templates/index.html');
    // Socket.IO prima di api.js (api.js cattura window.io al caricamento).
    assert.ok(index.indexOf('/static/vendor/socket.io/socket.io.min.js') < index.indexOf('/static/js/api.js'));
});

test('pannello Impostazioni: contenitori attesi e /settings rimanda alla shell', () => {
    const part = read('templates/partials/settings.html');
    ['id="st-tabs"', 'id="st-body"', 'id="ms-panel-settings-title"', 'settings.js'].forEach(s => assert.ok(part.includes(s), s));
    assert.match(read('templates/settings.html'), /url=\/\?panel=settings/);
});

test('settings.js: ogni richiesta passa da MatSynth.api e nessun riavvio parte da solo', () => {
    const src = read('static/js/settings.js').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
    assert.ok(!/\bfetch\s*\(/.test(src), 'niente fetch diretto');
    assert.ok(!/\bio\s*\(/.test(src), 'niente secondo io()');
    assert.ok(!/setInterval/.test(src), 'niente polling periodico');
    assert.ok(!/window\.confirm|\balert\s*\(/.test(src));
    // /api/save_hardware (riavvio) e' raggiungibile solo da requestRestart, chiamata da onConfirm.
    assert.equal((src.match(/save_hardware/g) || []).length, 1);
    assert.equal((src.match(/requestRestart\(/g) || []).length, 2);   // definizione + 1 uso, dentro onConfirm
});

test('engineView: predefiniti per campi assenti o non validi', () => {
    assert.deepEqual(S.engineView({}), { available: false, mug73_available: false, organ_available: false, epiano_available: false, solina_available: false, dx7_available: false, cguitar_available: false, fallback: false, mug73: false, organ: false, epiano: false, solina: false, dx7: false, cguitar: false, audio_rate: 48000, jack_period: 128, jack_periods: 3, mug73_outputs: '1,2', mug73_level_db: 0 });
    const v = S.engineView({ engine: { available: true, mug73: true, audio_rate: 44100, jack_period: 100, jack_periods: 2, mug73_outputs: '3,4' } });
    assert.deepEqual(v, { available: true, mug73_available: false, organ_available: false, epiano_available: false, solina_available: false, dx7_available: false, cguitar_available: false, fallback: false, mug73: true, organ: false, epiano: false, solina: false, dx7: false, cguitar: false, audio_rate: 44100, jack_period: 128, jack_periods: 2, mug73_outputs: '3,4', mug73_level_db: 0 });
    assert.equal(S.engineView({ engine: { mug73: 'true' } }).mug73, false);
});

test('latencyMs: periodo x periodi / frequenza', () => {
    assert.equal(S.latencyMs(128, 3, 48000), 8);
    assert.equal(S.latencyMs(256, 3, 44100), 17.4);
    assert.equal(S.latencyMs(0, 3, 48000), 0);
});

test('outputPairs: coppie consecutive, valore salvato sempre presente', () => {
    assert.deepEqual(S.outputPairs(2), ['1,2']);
    assert.deepEqual(S.outputPairs(0), ['1,2']);
    assert.deepEqual(S.outputPairs(18).slice(0, 3), ['1,2', '3,4', '5,6']);
    assert.equal(S.outputPairs(18).length, 9);
    assert.deepEqual(S.outputPairs(2, '3,4'), ['1,2', '3,4']);
});

test('engineChanges: solo i campi cambiati', () => {
    const view = S.engineView({ engine: { available: true, mug73: true } });
    assert.deepEqual(S.engineChanges(view, { mug73: true, audio_rate: 48000, jack_period: 256, jack_periods: 3, mug73_outputs: '3,4' }),
        { jack_period: 256, mug73_outputs: '3,4' });
    assert.deepEqual(S.engineChanges(view, {}), {});
    assert.deepEqual(S.engineChanges(null, { mug73: false }), {});
});

const ROUTES_BODY = {
    routes: { fluidsynth: ['1,2'], mug73: ['5,6', '3,4', 'x'] }, mug73: true,
    jack: { running: true, rate: 48000, buffer: 128, outputs: 18,
            live: { fluidsynth: { present: true, pairs: ['1,2'], irregular: false }, mug73: { present: true, pairs: ['3,4'], irregular: false } } }
};

test('routesView: coppie valide e ordinate, stato JACK', () => {
    const v = S.routesView(ROUTES_BODY);
    assert.deepEqual(v.routes, { fluidsynth: ['1,2'], mug73: ['3,4', '5,6'], organ: [], epiano: [], solina: [], dx7: [], cguitar: [], matape: [] });
    assert.equal(v.jack.outputs, 18);
    assert.deepEqual(v.sources.map(s => s.label), ['FluidSynth', 'Mug-73', 'Organo', 'Piano elettrico', 'Solina', 'DX7', 'Chitarra classica', 'Tracce audio']);
    const empty = S.routesView({});
    assert.deepEqual(empty.routes, { fluidsynth: [], mug73: [], organ: [], epiano: [], solina: [], dx7: [], cguitar: [], matape: [] });
    assert.equal(empty.jack.running, false);
});

test('pairRows: coppie della scheda piu\' quelle salvate che la scheda non ha', () => {
    assert.deepEqual(S.pairRows(2, { mug73: ['3,4'] }), [{ pair: '1,2', extra: false }, { pair: '3,4', extra: true }]);
    assert.equal(S.pairRows(18, { mug73: ['3,4'] }).length, 9);
    assert.equal(S.pairRows(18, {}).filter(r => r.extra).length, 0);
});

test('toggleRoute e routesDiff: copia, ordine, solo le sorgenti cambiate', () => {
    const saved = { fluidsynth: ['1,2'], mug73: ['3,4'] };
    let e = S.toggleRoute(saved, 'mug73', '1,2');
    assert.deepEqual(e.mug73, ['1,2', '3,4']);
    assert.deepEqual(saved.mug73, ['3,4']);                       // l'originale non cambia
    assert.deepEqual(S.routesDiff(saved, e), { mug73: ['1,2', '3,4'] });
    e = S.toggleRoute(e, 'mug73', '1,2');
    assert.deepEqual(S.routesDiff(saved, e), {});
    e = S.toggleRoute(saved, 'fluidsynth', '1,2');
    assert.deepEqual(S.routesDiff(saved, e), { fluidsynth: [] });
});

test('routesSummary: cosa esce da ogni coppia e sorgenti mute', () => {
    const v = S.routesView(ROUTES_BODY);
    const s = S.routesSummary({ fluidsynth: ['1,2'], mug73: ['1,2', '5,6'] }, v.sources);
    assert.deepEqual(s.lines, [{ pair: '1,2', labels: ['FluidSynth', 'Mug-73'] }, { pair: '5,6', labels: ['Mug-73'] }]);
    assert.deepEqual(S.routesSummary({ fluidsynth: [], mug73: ['3,4'], matape: ['1,2'] }, v.sources).silent, ['FluidSynth', 'Organo', 'Piano elettrico', 'Solina', 'DX7', 'Chitarra classica']);
});

test('liveMismatch: collegamenti reali diversi dai salvati', () => {
    assert.deepEqual(S.liveMismatch(S.routesView(ROUTES_BODY)), ['mug73']);   // salvato 3-4 + 5-6, reale 3-4
    const off = S.routesView(Object.assign({}, ROUTES_BODY, { jack: { running: false } }));
    assert.deepEqual(S.liveMismatch(off), []);
});

test('engineView: ripiego su ALSA segnalato dal server', () => {
    assert.equal(S.engineView({ engine: { available: true, fallback: true } }).fallback, true);
    assert.equal(S.engineView({ engine: { available: true } }).fallback, false);
});

test('nessun foglio di stile di altre viste ridefinisce .st-body (contenuto del pannello Impostazioni)', () => {
    const fs2 = require('node:fs'), path2 = require('node:path');
    const dir = path2.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web', 'static', 'css');
    fs2.readdirSync(dir).filter(f => f.endsWith('.css') && f !== 'settings.css').forEach(f => {
        assert.ok(!/(^|[\s,}])\.st-body/.test(fs2.readFileSync(path2.join(dir, f), 'utf8')), f);
    });
});

test('rete: password e nuova rete (stessi limiti del server), indirizzi dopo il riavvio', () => {
    assert.equal(S.wifiPasswordError('12345678'), null);
    for (const bad of ['corta', 'x'.repeat(64), 'passwòrd1', '']) assert.ok(S.wifiPasswordError(bad), bad);
    const nets = [{ ssid: 'Bar', secured: false }, { ssid: 'Casa', secured: true }];
    assert.equal(S.wifiFormError('Bar', '', nets), null);
    assert.ok(S.wifiFormError('Casa', '', nets), 'rete protetta senza password');
    assert.ok(S.wifiFormError('Scritta a mano', '', nets));
    assert.ok(S.wifiFormError('', '12345678', nets));
    assert.deepEqual(S.netUrls({ protocol: 'http:', port: '5000' }, 'matsynth', '10.42.0.1'),
        { home: 'http://matsynth.local:5000/', hotspot: 'http://10.42.0.1:5000/' });
});

test('matrice: uscite singole in mono', () => {
    assert.ok(S.validDest('2') && S.validDest('3,4'));
    assert.ok(!S.validDest('0') && !S.validDest('65') && !S.validDest('2,3'));
    assert.deepEqual(S.routesView({ routes: { fluidsynth: ['2', '1,2'] } }).routes.fluidsynth, ['1,2', '2']);
    assert.deepEqual(S.pairRows(4, {}, true).map((r) => r.pair), ['1,2', '3,4', '1', '2', '3', '4']);
    assert.deepEqual(S.pairRows(2, { matape: ['2'] }).map((r) => r.pair), ['1,2', '2']);
});
