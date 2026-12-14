'use strict';
// Logica pura e flussi della fase ui-live (vista Suona, Libreria Scene/SoundFont, pannello sonoro esteso).
// Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const WEB = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web');
const read = (rel) => fs.readFileSync(path.join(WEB, rel), 'utf8');
const code = (rel) => read(rel).replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
const pp = require(path.join(WEB, 'static/js/part_panel.js'));
const live = require(path.join(WEB, 'static/js/live.js'));
const lib = require(path.join(WEB, 'static/js/library_scenes.js'));
const { createState } = require(path.join(WEB, 'static/js/state.js'));

/* ── part_panel: parte pura ─────────────────────────────────────────── */

test('parseInstruments: righe "bank-program Nome", scarta il resto, nomi con trattino', () => {
    const l = pp.parseInstruments(['000-000 Piano a coda', '128-016 Batteria - power', 'rumore', '', '001-005  Chorus  ']);
    assert.deepEqual(l, [
        { bank: 0, program: 0, name: 'Piano a coda' },
        { bank: 128, program: 16, name: 'Batteria - power' },
        { bank: 1, program: 5, name: 'Chorus' }]);
    assert.deepEqual(pp.parseInstruments(null), []);
});

test('cambio e ricaricamento SoundFont scartano gli strumenti vecchi anche con lettura in corso', async () => {
    const state = createState({});
    const responses = [];
    const window = { MatSynth: { state, i18n: { t: key => key }, api: {
        request() { return new Promise(resolve => responses.push(resolve)); }
    } } };
    vm.runInNewContext(read('static/js/part_panel.js'), { window, Promise, setTimeout, clearTimeout, console });
    const panel = window.MatSynth.partPanel;
    assert.throws(() => panel.mount({ classList: { add() { throw new Error('test mount'); } } }));
    state.set('soundfont', { state: 'loaded', file: 'A.sf2' });
    responses.shift()(okR(['000-000 Vecchio']));
    await new Promise(r => setImmediate(r));
    assert.equal(panel.instruments.list[0].name, 'Vecchio');
    const pending = panel.instruments.load(true);
    state.set('soundfont', { state: 'loading', file: 'A.sf2' });
    assert.equal(panel.instruments.list.length, 0);
    state.set('soundfont', { state: 'loaded', file: 'A.sf2' });
    responses.shift()(okR(['000-000 Vecchio']));
    await pending;
    await new Promise(r => setImmediate(r));
    assert.equal(panel.instruments.list.length, 0);
    responses.shift()(okR(['001-002 Nuovo']));
    await new Promise(r => setImmediate(r));
    assert.equal(panel.instruments.list[0].name, 'Nuovo');
});

test('filterInstruments: parole multiple, accenti e bank-program, limite con totale', () => {
    const l = pp.parseInstruments(['000-000 Pianoforte a coda', '000-001 Pianoforte brillante', '000-024 Chitarra nylon', '128-000 Batteria standard']);
    assert.equal(pp.filterInstruments(l, 'piano coda', 10).total, 1);
    assert.equal(pp.filterInstruments(l, 'PIANOFORTE', 10).total, 2);
    assert.equal(pp.filterInstruments(l, 'batteria', 10).items[0].bank, 128);
    assert.equal(pp.filterInstruments(l, '0-24', 10).items[0].name, 'Chitarra nylon');
    const lim = pp.filterInstruments(l, '', 2);
    assert.equal(lim.items.length, 2);
    assert.equal(lim.total, 4);
    assert.equal(pp.filterInstruments(l, 'xyz', 5).total, 0);
});

test('banchi SoundFont: distinti, ordinati, filtro esatto anche per banco 0 e oltre 128', () => {
    const list = pp.parseInstruments(['256-005 Custom', '008-005 Detuned', '000-005 EP', '000-000 Piano', '128-000 Kit']);
    assert.deepEqual(pp.instrumentBanks(list), [
        { bank: 0, count: 2 }, { bank: 8, count: 1 }, { bank: 128, count: 1 }, { bank: 256, count: 1 }
    ]);
    assert.equal(pp.filterInstruments(list, '', 0, '', 0).total, 2);
    assert.equal(pp.filterInstruments(list, 'detuned', 0, 'piano', 8).total, 1);
    assert.equal(pp.filterInstruments(list, '', 0, '', 256).items[0].name, 'Custom');
    assert.equal(pp.filterInstruments(list, '', 0, '', null).total, 5);
    assert.equal(pp.filterInstruments(list, 'custom', 0, '', 8).total, 0);
});

test('stepIndex: avanti/indietro con giro completo e partenza da suono assente', () => {
    assert.equal(pp.stepIndex(5, 0, 1), 1);
    assert.equal(pp.stepIndex(5, 4, 1), 0);          // dopo l'ultimo si torna al primo
    assert.equal(pp.stepIndex(5, 0, -1), 4);         // prima del primo si va all'ultimo
    assert.equal(pp.stepIndex(5, -1, 1), 0);         // suono attuale fuori elenco: primo / ultimo
    assert.equal(pp.stepIndex(5, -1, -1), 4);
    assert.equal(pp.stepIndex(0, 0, 1), -1);
    assert.equal(pp.stepIndex(1, 0, 1), 0);
});

test('indexOfInstrument: posizione per bank/program, -1 se assente', () => {
    const l = pp.parseInstruments(['000-000 A', '000-001 B', '128-000 C']);
    assert.equal(pp.indexOfInstrument(l, 0, 1), 1);
    assert.equal(pp.indexOfInstrument(l, 128, 0), 2);
    assert.equal(pp.indexOfInstrument(l, 5, 5), -1);
});

test('windowAround: la finestra contiene sempre il suono attuale, anche oltre il limite', () => {
    assert.deepEqual(pp.windowAround(50, 10, 120), { start: 0, end: 50 });           // sta tutto
    assert.deepEqual(pp.windowAround(1000, 10, 120), { start: 0, end: 120 });        // dentro la prima finestra
    const w = pp.windowAround(1000, 500, 120);
    assert.ok(w.start <= 500 && 500 < w.end && w.end - w.start === 120, JSON.stringify(w));
    const last = pp.windowAround(1000, 999, 120);
    assert.deepEqual(last, { start: 880, end: 1000 });                               // non esce dall'elenco
    assert.deepEqual(pp.windowAround(1000, -1, 120), { start: 0, end: 120 });        // suono non nell'elenco filtrato
});

test('parseMidiField: vuoto = null, 0..127, errore altrimenti (mai coercizione silenziosa)', () => {
    assert.deepEqual(pp.parseMidiField(''), { value: null, error: null });
    assert.deepEqual(pp.parseMidiField('  '), { value: null, error: null });
    assert.equal(pp.parseMidiField('0').value, 0);
    assert.equal(pp.parseMidiField('127').value, 127);
    ['128', '-1', '1.5', 'abc', '1e2'].forEach(t => assert.ok(pp.parseMidiField(t).error, t));
});

test('allowedControls: interna tutti; esterna solo i dichiarati, nessuno se non dichiara', () => {
    const internal = { destination: { kind: 'internal' } };
    const ext = { destination: { kind: 'external', device_alias: 'fantom' } };
    assert.deepEqual(pp.allowedControls(internal, null).sort((a, b) => a - b), [7, 10, 71, 72, 73, 74, 75, 91, 93]);
    assert.deepEqual(pp.allowedControls(ext, { controls: ['7', '74', '91', '99'] }).sort((a, b) => a - b), [7, 74, 91]);
    assert.deepEqual(pp.allowedControls(ext, { controls: null }), []);
    assert.deepEqual(pp.allowedControls(ext, null), []);
});

test('soundTitle: l\'esterna non mostra mai nomi FluidSynth, solo il nome utente e MSB/LSB/PC', () => {
    const inst = pp.parseInstruments(['000-005 Piano Chorus']);
    const internal = { destination: { kind: 'internal' }, sound: { bank: 0, program: 5, name: null } };
    assert.equal(pp.soundTitle(internal, inst).name, 'Piano Chorus');
    assert.equal(pp.soundTitle(internal, null).name, 'Bank 0 · Programma 5');
    const ext = { destination: { kind: 'external', device_alias: 'f' }, sound: { bank_msb: 1, bank_lsb: null, program: 7, name: null } };
    const t = pp.soundTitle(ext, inst);
    assert.equal(t.name, 'Suono non impostato');
    assert.match(t.detail, /MSB 1/);
    assert.match(t.detail, /Programma 7/);
    assert.doesNotMatch(t.detail, /LSB/);
    assert.ok(!/Piano Chorus/.test(JSON.stringify(t)));
});

test('soundTitle: sul canale 10 con un kit MatSynth attivo mostra il kit, altrove il suono della parte', () => {
    const state = createState({});
    const window = { MatSynth: { state, i18n: { t: key => key } } };
    vm.runInNewContext(read('static/js/part_panel.js'), { window, Promise, setTimeout, clearTimeout, console });
    const p = window.MatSynth.partPanel;
    const drums = { destination: { kind: 'internal', channel: 9 }, sound: { bank: 128, program: 32, name: 'Jazz' } };
    const piano = { destination: { kind: 'internal', channel: 0 }, sound: { bank: 0, program: 0, name: 'Piano' } };
    const ext10 = { destination: { kind: 'external', device_alias: 'f', channel: 9 }, sound: { bank_msb: null, bank_lsb: null, program: null, name: 'Fuori' } };
    assert.equal(p.soundTitle(drums, null).name, 'Jazz');
    const kits = [{ id: 'pearl', name: 'Black Pearl', available: true }, { id: 'zeppelin', name: 'Red Zeppelin', available: true }];
    state.set('drumkit', { kit: 'zeppelin', kits });
    assert.deepEqual(JSON.parse(JSON.stringify(p.soundTitle(drums, null))), { name: 'Red Zeppelin', detail: 'part_panel.kit_dettaglio', kit: 'zeppelin' });
    assert.equal(p.soundTitle(piano, null).name, 'Piano');
    assert.equal(p.soundTitle(ext10, null).name, 'Fuori');
    assert.ok(p.isDrumChannel(drums) && !p.isDrumChannel(piano) && !p.isDrumChannel(ext10));
    assert.deepEqual(JSON.parse(JSON.stringify(p.activeKit(drums))), { id: 'zeppelin', name: 'Red Zeppelin' });
    state.set('drumkit', { kit: null, kits });
    assert.equal(p.soundTitle(drums, null).name, 'Jazz');
    assert.equal(p.activeKit(drums), null);
});

test('buildRoutingPatch: solo i gruppi cambiati; interno azzera l\'alias di uscita', () => {
    const part = { input: { device_alias: 'keyboard-main', channel: 0 }, destination: { kind: 'internal', device_alias: null, channel: 0 }, monitor: true };
    const same = pp.draftFromPart(part);
    assert.deepEqual(pp.buildRoutingPatch(part, same), {});
    const d1 = Object.assign({}, same, { kind: 'external', destAlias: 'fantom', destChannel: 4 });
    assert.deepEqual(pp.buildRoutingPatch(part, d1), { destination: { kind: 'external', device_alias: 'fantom', channel: 4 } });
    const d2 = Object.assign({}, same, { inChannel: null, monitor: false });
    assert.deepEqual(pp.buildRoutingPatch(part, d2), { input: { device_alias: 'keyboard-main', channel: null }, monitor: false });
    const d3 = Object.assign({}, same, { destAlias: 'ignorato', destChannel: 3 });
    assert.deepEqual(pp.buildRoutingPatch(part, d3), { destination: { kind: 'internal', device_alias: null, channel: 3 } });
});

test('describeNotes: conflitti 3.6, stato porte e avvisi del backend', () => {
    const part = { input: { device_alias: 'k', channel: 0 }, destination: { kind: 'internal' } };
    const conflicts = [{ type: 'shared_destination', parts: [1, 4] }, { type: 'double_monitor', parts: [1, 2] }, { type: 'shared_input', parts: [5, 6] }];
    const n = pp.describeNotes(1, conflicts, null, part);
    assert.deepEqual(n.map(x => x.code), ['shared_destination', 'double_monitor']);
    assert.match(n[0].text, /parte 5/);
    const rt = { input_status: 'missing', destination_status: 'available', warnings: [{ code: 'ALTRO', message: 'Avviso del backend' }] };
    const n2 = pp.describeNotes(0, [], rt, part);
    assert.deepEqual(n2.map(x => [x.code, x.level]), [['input_status', 'warn'], ['ALTRO', 'info']]);
});

test('errorText: esito sconosciuto non e\' mai un successo; codici in italiano; extra per chiamante', () => {
    assert.match(pp.errorText({ unknown_outcome: true, error: { message: 'timeout' } }), /Esito non confermato/);
    assert.match(pp.errorText({ error: { code: 'RECORDING_ACTIVE', message: '' } }), /registrazione/);
    assert.match(pp.errorText({ error: { code: 'VALIDATION_FAILED', message: 'no', details: { path: 'parts[1].cc.7' } } }), /parts\[1\]\.cc\.7/);
    assert.equal(pp.errorText({ error: { code: 'X', message: 'm' } }, { X: 'extra' }), 'extra m');
});

test('createCoalescer: un invio ogni `wait` ms per chiave e il valore finale; flush immediato', () => {
    let t = 1000; const timers = []; const sent = [];
    const c = pp.createCoalescer((k, v) => sent.push([k, v]), 40, () => t, (fn, ms) => { timers.push({ fn, at: t + ms }); return timers.length - 1; }, (id) => { if (timers[id]) timers[id].dead = true; });
    c.push('7', 10, null, false);              // primo: parte subito
    t = 1010; c.push('7', 11, null, false);
    t = 1020; c.push('7', 12, null, false);      // coalescati: nessun invio intermedio
    assert.deepEqual(sent, [['7', 10]]);
    t = 1040; timers.filter(x => !x.dead && x.at <= t).forEach(x => { x.dead = true; x.fn(); });
    assert.deepEqual(sent, [['7', 10], ['7', 12]]);    // l'ultimo valore, non 11
    t = 1050; c.push('7', 99, null, true);               // rilascio: valore finale subito
    assert.deepEqual(sent[sent.length - 1], ['7', 99]);
    assert.equal(c.hasPending(), false);
    c.push('10', 1, null, false); c.push('10', 2, null, false); c.flush();
    assert.deepEqual(sent.slice(-1)[0], ['10', 2]);
});

/* ── live.js: parte pura ────────────────────────────────────────────── */

test('master: clampStep arrotonda al passo e limita; masterFromState segna i valori non letti', () => {
    const g = live.MASTER[0];
    assert.equal(live.clampStep(g, 0.30000000000000004), 0.3);
    assert.equal(live.clampStep(g, 9), 3);
    assert.equal(live.clampStep(g, -1), 0);
    assert.equal(live.clampStep(g, 'x'), 1);
    const m = live.masterFromState({ gain: '1.5', 'reverb.level': 2 });
    assert.deepEqual(m.gain, { value: 1.5, known: true });
    assert.deepEqual(m['reverb.level'], { value: 1, known: true });
    assert.deepEqual(m['chorus.level'], { value: 0.4, known: false });
    assert.equal(live.formatMaster(g, 1), '1.0');
});

test('nextPartId gira 1-16; partRowInfo non espone nomi FluidSynth per le esterne', () => {
    assert.equal(live.nextPartId(15, 1), 0);
    assert.equal(live.nextPartId(0, -1), 15);
    const ext = { destination: { kind: 'external', device_alias: 'fantom', channel: 4 }, sound: { name: 'Pad mio', program: 3 } };
    const i = live.partRowInfo(ext, 2, pp, pp.parseInstruments(['000-003 Nome FluidSynth']), null, []);
    assert.equal(i.name, 'Pad mio');
    assert.equal(i.dest, 'fantom · ch 5');
    const n = live.partRowInfo({ destination: { kind: 'internal', channel: 0 }, sound: { bank: 0, program: 3 } }, 0, pp, pp.parseInstruments(['000-003 Nome FluidSynth']), null, [{ type: 'shared_destination', parts: [0, 1] }]);
    assert.equal(n.name, 'Nome FluidSynth');
    assert.equal(n.warn, 1);
});

/* ── library_scenes.js: pura ─────────────────────────────────────────── */

const SC = [
    { id: 'a', name: 'Piano caldo', favorite: true, valid: true, soundfont: { file: 'GeneralUser.sf2' } },
    { id: 'b', name: 'Organo', favorite: false, valid: true, soundfont: null },
    { id: 'c', name: 'Rotta', favorite: true, valid: false, error: { message: 'x' } },
    { id: 'd', name: 'Pad', favorite: false, valid: true, soundfont: { file: 'Piano-Pro.sf2' } }];

test('filterScenes / favoriteScenes / neighborScene', () => {
    assert.deepEqual(lib.filterScenes(SC, 'piano').map(s => s.id), ['a', 'd']);     // anche per SoundFont
    assert.deepEqual(lib.filterScenes(SC, ' ').length, 4);
    assert.deepEqual(lib.favoriteScenes(SC).map(s => s.id), ['a']);                  // la non valida non e' richiamabile
    assert.equal(lib.neighborScene(SC, 'a', 1).id, 'b');
    assert.equal(lib.neighborScene(SC, 'b', 1).id, 'd');                             // salta la non valida
    assert.equal(lib.neighborScene(SC, 'd', 1), null);                               // niente giro ai bordi
    assert.equal(lib.neighborScene(SC, 'a', -1), null);
    assert.equal(lib.neighborScene(SC, null, 1).id, 'a');
    assert.equal(lib.neighborScene(SC, null, -1).id, 'd');
    assert.equal(lib.neighborScene([], 'a', 1), null);
});

test('soundfontView: ogni stato ha testo e tono', () => {
    assert.equal(lib.soundfontView({ state: 'loaded', file: 'X.sf2' }).tone, 'ok');
    assert.equal(lib.soundfontView({ state: 'loading', file: 'X.sf2' }).tone, 'busy');
    assert.match(lib.soundfontView({ state: 'failed', file: 'X.sf2', error: 'boom' }).text, /boom/);
    assert.equal(lib.soundfontView({ state: 'unknown' }).tone, 'warn');
    assert.equal(lib.soundfontView(null).tone, 'dim');
});

/* ── Servizio scene con fake ────────────────────────────────────────── */

const okR = (body) => ({ ok: true, http: 200, body: body || {}, error: null, warnings: (body && body.warnings) || [], unknown_outcome: false });
const errR = (code, details, extra) => Object.assign({ ok: false, http: 409, body: null, error: { code, message: code, details: details || {} }, warnings: [], unknown_outcome: false }, extra || {});

function harness(routes, answers, timers) {
    const calls = []; const notes = []; const dialogs = [];
    const state = createState({});
    const queue = {};
    Object.keys(routes).forEach(k => { queue[k] = Array.isArray(routes[k]) ? routes[k].slice() : [routes[k]]; });
    const api = {
        request(method, url, body) {
            calls.push({ method, url, body });
            const key = method + ' ' + url;
            const q = queue[key];
            if (!q) return Promise.resolve(okR({ scenes: [], scene_state: { scene_id: null, name: null, dirty: false }, parts: [], soundfont: { state: 'idle' } }));
            const r = q.length > 1 ? q.shift() : q[0];
            return Promise.resolve(typeof r === 'function' ? r(body) : r);
        },
        command(ev, payload, fb) { calls.push({ command: ev, payload, fallback: fb && fb.url }); return Promise.resolve(okR()); }
    };
    const ui = {
        choice(o) { dialogs.push({ kind: 'choice', title: o.title, ids: o.actions.map(a => a.id) }); const a = answers.shift(); return Promise.resolve(a === undefined ? o.dismissId : a); },
        prompt(o) { dialogs.push({ kind: 'prompt', title: o.title }); const a = answers.shift(); return Promise.resolve(a === undefined ? null : a); },
        progress() { dialogs.push({ kind: 'progress' }); return { update() {}, close() { dialogs.push({ kind: 'progress-close' }); } }; },
        notify(m, k) { notes.push([k, m]); }
    };
    const svc = lib.createSceneService({ api, state, ui, errorText: pp.errorText, setTimeout: timers ? fn => { timers.push(fn); return timers.length; } : () => 0, clearTimeout: () => {} });
    return { svc, calls, notes, dialogs, state };
}
const recallCalls = (h) => h.calls.filter(c => /\/recall$/.test(c.url));

test('recall riuscito: una sola POST /recall, nessun reload, notifica di successo', async () => {
    const h = harness({ 'POST /api/scenes/s-1/recall': okR({ recall: {} }) }, []);
    const r = await h.svc.recall('s-1');
    assert.equal(r.ok, true);
    assert.deepEqual(recallCalls(h).map(c => c.body), [{ discard_changes: false, allow_partial: false }]);
    assert.equal(h.notes[0][0], 'ok');
    assert.equal(h.dialogs.length, 0);
});

test('recall con avvisi (PART_UNAVAILABLE) e\' un avviso, non un successo pieno', async () => {
    const h = harness({ 'POST /api/scenes/s-1/recall': okR({ warnings: [{ code: 'PART_UNAVAILABLE', message: 'Parti saltate' }] }) }, []);
    await h.svc.recall('s-1');
    assert.equal(h.notes[0][0], 'warn');
    assert.match(h.notes[0][1], /Parti saltate/);
});

test('UNSAVED_CHANGES -> Salva: PUT della scena corrente e poi riprova SENZA discard', async () => {
    const h = harness({
        'POST /api/scenes/s-2/recall': [errR('UNSAVED_CHANGES', { scope: 'scene' }), okR({})],
        'PUT /api/scenes/s-1': okR({ scene: {} })
    }, ['save']);
    h.state.set('scene', { scene_id: 's-1', name: 'Attuale', dirty: true });
    const r = await h.svc.recall('s-2');
    assert.equal(r.ok, true);
    assert.deepEqual(h.dialogs[0].ids, ['save', 'discard', 'cancel']);
    const put = h.calls.find(c => c.method === 'PUT');
    assert.equal(put.url, '/api/scenes/s-1');
    assert.deepEqual(recallCalls(h).map(c => c.body.discard_changes), [false, false]);
});

test('UNSAVED_CHANGES -> Scarta riprova con discard_changes:true; Annulla non riprova', async () => {
    let h = harness({ 'POST /api/scenes/s-2/recall': [errR('UNSAVED_CHANGES', { scope: 'scene' }), okR({})] }, ['discard']);
    assert.equal((await h.svc.recall('s-2')).ok, true);
    assert.deepEqual(recallCalls(h).map(c => c.body.discard_changes), [false, true]);
    h = harness({ 'POST /api/scenes/s-2/recall': errR('UNSAVED_CHANGES', { scope: 'scene' }) }, ['cancel']);
    const r = await h.svc.recall('s-2');
    assert.equal(r.ok, false);
    assert.equal(recallCalls(h).length, 1);
});

test('Salva senza scena corrente diventa Salva come (nome richiesto)', async () => {
    const h = harness({ 'POST /api/scenes': okR({ scene: { id: 's-9' } }) }, ['Nuova']);
    h.state.set('scene', { scene_id: null, name: null, dirty: true });
    const r = await h.svc.saveCurrent();
    assert.equal(r.ok, true);
    assert.equal(h.dialogs[0].kind, 'prompt');
    assert.deepEqual(h.calls.find(c => c.method === 'POST').body, { name: 'Nuova' });
});

test('cambio SoundFont in due passi: conferma, carica, attende `loaded`, poi richiama con discard_changes:true', async () => {
    const h = harness({
        'POST /api/scenes/s-3/recall': [errR('SOUNDFONT_CHANGE_REQUIRED', { required: 'B.sf2', loaded: 'A.sf2' }), okR({})],
        'POST /api/soundfont/load': okR({ job: { state: 'loading', file: 'B.sf2' } })
    }, ['go']);
    h.state.set('soundfont', { state: 'loaded', file: 'A.sf2' });
    const p = h.svc.recall('s-3');
    await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r));
    // dopo il 202 il passo (b) NON parte: serve lo stato `loaded` osservato
    assert.equal(recallCalls(h).length, 1);
    assert.equal(h.state.get('soundfont').state, 'loading');
    h.state.set('soundfont', { state: 'loaded', file: 'B.sf2' });
    const r = await p;
    assert.equal(r.ok, true);
    assert.deepEqual(recallCalls(h).map(c => c.body.discard_changes), [false, true]);
    assert.ok(h.dialogs.some(d => d.kind === 'progress-close'));
});

test('SoundFont non caricato (failed): la scena NON viene richiamata e l\'utente vede l\'errore', async () => {
    const h = harness({
        'POST /api/scenes/s-3/recall': errR('SOUNDFONT_CHANGE_REQUIRED', { required: 'B.sf2', loaded: 'A.sf2' }),
        'POST /api/soundfont/load': okR({ job: { state: 'loading', file: 'B.sf2' } })
    }, ['go']);
    const p = h.svc.recall('s-3');
    await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r));
    h.state.set('soundfont', { state: 'failed', file: 'B.sf2', error: 'file corrotto' });
    const r = await p;
    assert.equal(r.ok, false);
    assert.equal(r.reason, 'soundfont');
    assert.equal(recallCalls(h).length, 1);
    assert.ok(h.dialogs.some(d => d.title === 'SoundFont non caricato'));
});

test('lo stato loaded arrivato prima della risposta POST non viene sovrascritto dal job loading', async () => {
    let h;
    h = harness({
        'POST /api/soundfont/load': () => {
            h.state.set('soundfont', { state: 'loaded', file: 'B.sf2' });
            return okR({ job: { state: 'loading', file: 'B.sf2' } });
        }
    }, []);
    const result = await h.svc.loadSoundfont('B.sf2');
    assert.equal(result.ok, true);
    assert.equal(h.state.get('soundfont').state, 'loaded');
});

test('il polling attende un caricamento lungo e recupera lo stato finale senza evento socket', async () => {
    const timers = [];
    const h = harness({
        'POST /api/soundfont/load': okR({ job: { state: 'loading', file: 'B.sf2' } }),
        'GET /api/soundfont/status': [
            okR({ soundfont: { state: 'loading', file: 'B.sf2' } }),
            okR({ soundfont: { state: 'loaded', file: 'B.sf2' } })
        ]
    }, [], timers);
    const p = h.svc.loadSoundfont('B.sf2');
    await new Promise(r => setImmediate(r));
    timers.shift()();
    await new Promise(r => setImmediate(r));
    assert.equal(h.state.get('soundfont').state, 'loading');
    timers.shift()();
    assert.equal((await p).ok, true);
});

test('una risposta di polling vecchia non sovrascrive un evento loaded', async () => {
    const timers = [];
    let resolveStatus;
    const h = harness({
        'POST /api/soundfont/load': okR({ job: { state: 'loading', file: 'B.sf2' } }),
        'GET /api/soundfont/status': () => new Promise(resolve => { resolveStatus = resolve; })
    }, [], timers);
    const p = h.svc.loadSoundfont('B.sf2');
    await new Promise(r => setImmediate(r));
    timers.shift()();
    h.state.set('soundfont', { state: 'loaded', file: 'B.sf2' });
    resolveStatus(okR({ soundfont: { state: 'loading', file: 'B.sf2' } }));
    assert.equal((await p).ok, true);
    await new Promise(r => setImmediate(r));
    assert.equal(h.state.get('soundfont').state, 'loaded');
});

test('Play/Record attivi: controllo anticipato senza richiesta; Stop solo su scelta esplicita', async () => {
    const h = harness({}, ['stop']);
    h.state.set('transport', { is_playing: true, is_recording: false, bpm: 120, beats_per_measure: 4, position: 0 });
    const r = await h.svc.recall('s-1');
    assert.equal(r.reason, 'transport');
    assert.equal(recallCalls(h).length, 0);                                          // nessuna richiesta di richiamo
    const stop = h.calls.find(c => c.command === 'transport_cmd');
    assert.deepEqual(stop.payload, { cmd: 'stop_all' });
    assert.equal(stop.fallback, '/api/daw/stop_all');
    // senza scelta: nessuno Stop automatico
    const h2 = harness({}, ['close']);
    h2.state.set('transport', { is_playing: false, is_recording: true, bpm: 120, beats_per_measure: 4, position: 0 });
    await h2.svc.recall('s-1');
    assert.equal(h2.calls.filter(c => c.command).length, 0);
});

test('TRANSPORT_ACTIVE dal server: spiegazione, nessuna riprova automatica', async () => {
    const h = harness({ 'POST /api/scenes/s-1/recall': errR('TRANSPORT_ACTIVE', { is_playing: true, is_recording: false }) }, ['close']);
    const r = await h.svc.recall('s-1');
    assert.equal(r.reason, 'transport');
    assert.equal(recallCalls(h).length, 1);
});

test('PORTS_UNAVAILABLE: richiamo parziale solo dopo consenso (allow_partial); rifiuto = nessuna riprova', async () => {
    const det = { parts: [{ part_id: 3, alias: 'fantom', direction: 'output', status: 'missing' }] };
    let h = harness({ 'POST /api/scenes/s-1/recall': [errR('PORTS_UNAVAILABLE', det), okR({ warnings: [{ code: 'PART_UNAVAILABLE', message: 'x' }] })] }, ['partial']);
    const r = await h.svc.recall('s-1');
    assert.equal(r.ok, true);
    assert.deepEqual(recallCalls(h).map(c => c.body.allow_partial), [false, true]);
    assert.equal(h.notes[0][0], 'warn');
    h = harness({ 'POST /api/scenes/s-1/recall': errR('PORTS_UNAVAILABLE', det) }, ['cancel']);
    assert.equal((await h.svc.recall('s-1')).ok, false);
    assert.equal(recallCalls(h).length, 1);
});

test('OPERATION_IN_PROGRESS: solo un avviso breve (toast), nessun dialogo e nessuna riprova', async () => {
    const h = harness({ 'POST /api/scenes/s-1/recall': errR('OPERATION_IN_PROGRESS') }, []);
    const r = await h.svc.recall('s-1');
    assert.deepEqual([r.ok, r.reason], [false, 'busy']);
    assert.equal(recallCalls(h).length, 1);
    assert.equal(h.dialogs.length, 0);
    assert.equal(h.notes[0][0], 'warn');
    assert.match(h.notes[0][1], /riprova tra poco/);
});

test('PARTIAL_APPLY e\' un errore (mai successo) e rilegge lo stato', async () => {
    const h = harness({ 'POST /api/scenes/s-1/recall': errR('PARTIAL_APPLY', { committed: true, applied_parts: [0], failed_parts: [1, 2] }, { http: 503 }) }, []);
    const r = await h.svc.recall('s-1');
    assert.equal(r.ok, false);
    assert.equal(r.reason, 'partial-apply');
    assert.ok(!h.notes.some(n => n[0] === 'ok'));
    assert.ok(h.calls.some(c => c.url === '/api/scenes/current'));
});

test('esito sconosciuto (timeout): nessuna riprova automatica, stato riletto', async () => {
    const h = harness({ 'POST /api/scenes/s-1/recall': errR('CLIENT_TIMEOUT', {}, { unknown_outcome: true, http: 0 }) }, []);
    const r = await h.svc.recall('s-1');
    assert.equal(r.reason, 'unknown');
    assert.equal(recallCalls(h).length, 1);
    assert.ok(h.calls.some(c => c.url === '/api/scenes/current'));
    assert.ok(h.dialogs.some(d => d.title === 'Esito non confermato'));
});

test('Salva come con nome esistente: chiede conferma e usa overwrite_id; "Cambia nome" non sovrascrive', async () => {
    let h = harness({ 'POST /api/scenes': [errR('NAME_EXISTS', { existing_id: 's-7' }), okR({ scene: { id: 's-7' } })] }, ['Piano', 'overwrite']);
    assert.equal((await h.svc.saveAs('')).ok, true);
    const posts = h.calls.filter(c => c.method === 'POST');
    assert.deepEqual(posts.map(c => c.body), [{ name: 'Piano' }, { name: 'Piano', overwrite_id: 's-7' }]);
    h = harness({ 'POST /api/scenes': errR('NAME_EXISTS', { existing_id: 's-7' }) }, ['Piano', 'cancel']);
    assert.equal((await h.svc.saveAs('')).ok, false);
    assert.equal(h.calls.filter(c => c.method === 'POST').length, 1);               // nessun suffisso silenzioso
    h = harness({ 'POST /api/scenes': [errR('NAME_EXISTS', { existing_id: 's-7' }), okR({ scene: {} })] }, ['Piano', 'rename', 'Piano 2']);
    assert.equal((await h.svc.saveAs('')).ok, true);
    assert.deepEqual(h.calls.filter(c => c.method === 'POST').map(c => c.body.name), ['Piano', 'Piano 2']);
});

test('recall concorrente rifiutato; elimina chiede conferma', async () => {
    const h = harness({ 'POST /api/scenes/s-1/recall': okR({}) }, ['cancel']);
    const p1 = h.svc.recall('s-1');
    const p2 = await h.svc.recall('s-1');
    assert.equal(p2.reason, 'busy');
    await p1;
    const r = await h.svc.remove('s-1');
    assert.equal(r.cancelled, true);
    assert.ok(!h.calls.some(c => c.method === 'DELETE'));
});

/* ── Verifiche statiche ─────────────────────────────────────────────── */

test('nessun reload/navigazione, nessuna finestra nativa, nessun fetch diretto, nessun setInterval nei moduli ui-live', () => {
    ['static/js/live.js', 'static/js/library_scenes.js', 'static/js/part_panel.js'].forEach(f => {
        const c = code(f);
        assert.ok(!/location\.(href|reload|assign|replace)|window\.open|history\.go/.test(c), f + ': navigazione');
        assert.ok(!/(^|[^.\w])(confirm|alert|prompt)\s*\(/.test(c.replace(/function\s+\w+/g, 'function F')), f + ': finestra nativa');
        assert.ok(!/(^|[^.\w])fetch\s*\(|XMLHttpRequest/.test(c), f + ': rete fuori da api.js');
        assert.ok(!/setInterval\(/.test(c), f + ': setInterval');
        assert.ok(!/(^|[^.\w])io\s*\(/.test(c), f + ': un solo io()');
        assert.ok(!/dblclick|contextmenu|mouseover|mouseenter|longpress|touchhold/.test(c), f + ': azione solo hover/tasto destro/pressione lunga');
    });
    assert.match(code('static/js/library_scenes.js'), /'\/api\/scenes\/' \+ enc\(id\) \+ '\/recall'/);
});

test('cambio vista: live.js non invia richieste dal gestore viewchange', () => {
    const src = read('static/js/live.js');
    const i = src.indexOf("'matsynth:viewchange'");
    assert.ok(i > 0);
    const body = src.slice(i, src.indexOf('});', i) + 3);
    assert.ok(!/api\.|scenes\.refresh|loadMaster|instruments\.load|\.request\(/.test(body), 'gestore viewchange');
});

test('live.html: id unici attesi, script nell\'ordine giusto; /presets sonda library_scenes.js', () => {
    const html = read('templates/partials/live.html').replace(/\{#[\s\S]*?#\}/g, '');
    ['lv-root', 'lv-scene-name', 'lv-scene-dirty', 'lv-save', 'lv-saveas', 'lv-prev', 'lv-next', 'lv-scene-search', 'lv-strips', 'lv-part-panel', 'lv-master-rows', 'lv-master-status', 'lv-scene-pick', 'lv-scenepop'].forEach(id => assert.ok(html.includes('id="' + id + '"'), id));
    assert.ok(html.indexOf('library_scenes.js') < html.indexOf('live.js'));
    assert.match(html, /library_scenes\.js" defer/);
    assert.ok(fs.existsSync(path.join(WEB, 'static/js/library_scenes.js')));
    assert.match(read('templates/presets.html'), /\/static\/js\/library_scenes\.js/);
    // gli ID del vecchio segnaposto non esistono piu' (la shell non monta due pannelli sonori)
    assert.ok(!/live-part-panel|live-part-select/.test(html));
    assert.ok(!/initLive|live-part-panel/.test(code('static/js/shell.js')));
    // Rec/Play/Stop di Suona: nella barra in alto (index.html), comune a Suona e Studio (redesign fase 1)
    assert.ok(!/id="lv-(rec|play|tstop)"/.test(html));
    const index = read('templates/index.html');
    ['st-play', 'st-record', 'st-stop', 'st-bbt', 'st-tempo-btn', 'st-click', 'st-loop', 'st-undo', 'st-redo', 'ms-menu-btn'].forEach(id => assert.ok(index.includes('id="' + id + '"'), id));
});

test('scheda SoundFont rimossa dalle Impostazioni, rimando a Libreria > SoundFont', () => {
    const s = code('static/js/settings.js');
    assert.ok(!/renderSoundfont|\/load_sf2|\/list_sf2/.test(s));
    assert.ok(!/id: 'soundfont'/.test(s));
    assert.match(s, /'library', 'soundfont'/);
});

test('Libreria > SoundFont: stesso esplora risorse di Scene e Brani, niente elenco fatto a mano', () => {
    const s = code('static/js/library_scenes.js');
    assert.match(s, /explorer\.create\(box, \{\s*rootLabel: 'SoundFont'/);
    assert.ok(!/lb-list|lb-item|lb-name/.test(s), 'elenco SoundFont costruito a mano');
});

test('instrumentCategory / instrumentCategories: famiglie GM per program, bank >= 120 = batterie', () => {
    const l = pp.parseInstruments(['000-000 Piano', '000-007 Clavinet', '000-024 Nylon', '000-033 Basso finger', '008-004 Rhodes detune', '120-000 Kit', '128-016 Power']);
    assert.equal(pp.instrumentCategory(l[0]), 'piano');
    assert.equal(pp.instrumentCategory(l[1]), 'piano');
    assert.equal(pp.instrumentCategory(l[2]), 'guitar');
    assert.equal(pp.instrumentCategory(l[4]), 'piano');          // variazioni (bank 8) restano nella famiglia
    assert.equal(pp.instrumentCategory(l[6]), 'drums');
    assert.equal(pp.instrumentCategory(null), null);
    assert.deepEqual(pp.instrumentCategories(l).map(c => c.id + ':' + c.count), ['piano:3', 'guitar:1', 'bass:1', 'drums:2']);
    assert.deepEqual(pp.instrumentCategories([]), []);
});

test('filterInstruments con categoria: si combina con la ricerca e il totale conta solo la categoria', () => {
    const l = pp.parseInstruments(['000-000 Piano', '000-001 Piano brillante', '000-024 Chitarra', '128-000 Piano kit']);
    assert.equal(pp.filterInstruments(l, '', 10, 'piano').total, 2);
    assert.equal(pp.filterInstruments(l, 'piano', 10, 'drums').items[0].name, 'Piano kit');
    assert.equal(pp.filterInstruments(l, 'piano', 10, '').total, 3);
    assert.equal(pp.filterInstruments(l, '', 10, 'organ').total, 0);
});

test('shell: nessuna guardia per le scorciatoie legacy (vista classica rimossa)', () => {
    const sh = code('static/js/shell.js');
    assert.ok(!/guardLegacyShortcuts/.test(sh));
    assert.ok(!/legacy_daw\.js/.test(read('templates/index.html')));
});

/* ── Browser suoni: preferiti e recenti (redesign Suona, F3) ─────────── */

test('toggleKey: aggiunge in coda, toglie se presente, scarta chiavi non valide', () => {
    assert.deepEqual(pp.toggleKey([], '0-5'), ['0-5']);
    assert.deepEqual(pp.toggleKey(['0-5', '0-7'], '0-5'), ['0-7']);
    assert.deepEqual(pp.toggleKey(['0-1', 'x', 3, null], '0-2'), ['0-1', '0-2']);
    assert.deepEqual(pp.toggleKey(undefined, '128-0'), ['128-0']);
    const orig = ['0-1', '0-2'];
    pp.toggleKey(orig, '0-3');
    assert.deepEqual(orig, ['0-1', '0-2']);           // l'array salvato nelle preferenze non viene mutato
});

test('pushRecent: il piu\' recente in testa, niente doppioni, limite', () => {
    assert.deepEqual(pp.pushRecent(['0-1', '0-2'], '0-2'), ['0-2', '0-1']);
    assert.deepEqual(pp.pushRecent(null, '0-9'), ['0-9']);
    const many = Array.from({ length: 20 }, (_, i) => '0-' + i);
    const r = pp.pushRecent(many, '1-1');
    assert.equal(r.length, pp.RECENT_MAX);
    assert.equal(r[0], '1-1');
    assert.deepEqual(pp.pushRecent(['0-1', '0-2', '0-3'], '0-4', 2), ['0-4', '0-1']);
});

test('pickByKeys: ordine delle chiavi, salta i suoni assenti nel SoundFont attivo', () => {
    const l = pp.parseInstruments(['000-000 Piano', '000-048 Archi', '128-000 Batteria']);
    assert.deepEqual(pp.pickByKeys(l, ['128-0', '5-5', '0-0']).map((i) => i.name), ['Batteria', 'Piano']);
    assert.deepEqual(pp.pickByKeys(l, null), []);
    assert.equal(pp.soundKeyOf(0, 48), '0-48');
});

test('vista Suona: il pannello monta il browser agganciato nella sua colonna', () => {
    assert.match(code('static/js/live.js'), /browserHost:\s*\$\('lv-browser-host'\)/);
    assert.match(read('templates/partials/live.html'), /id="lv-browser-host"/);
});

/* ── Channel strip (redesign Suona, F2) ─────────────────────────────── */

const kbPart = (over) => Object.assign({
    part_id: 2, input: { device_alias: 'fantom', channel: null },
    destination: { kind: 'internal', device_alias: null, channel: 2 }, monitor: true,
    sound: { bank: 0, program: 5, name: 'Piano' }, cc: { 7: 90 } }, over || {});

test('dawFlag: chiavi stringa (JSON) e intere, assenza = false', () => {
    assert.equal(live.dawFlag({ muted: { '3': true } }, 'muted', 3), true);
    assert.equal(live.dawFlag({ armed: { 4: true } }, 'armed', 4), true);
    assert.equal(live.dawFlag({ solo: {} }, 'solo', 1), false);
    assert.equal(live.dawFlag(null, 'muted', 0), false);
});

test('sourceOf: Pi, tastiera (destinazione = ingresso) o altro strumento esterno', () => {
    assert.equal(live.sourceOf(kbPart()).kind, 'pi');
    assert.equal(live.sourceOf(null).kind, 'pi');
    const kb = kbPart({ destination: { kind: 'external', device_alias: 'fantom', channel: 0 } });
    assert.deepEqual(live.sourceOf(kb), { kind: 'keyboard', label: 'Tastiera' });
    const ext = kbPart({ destination: { kind: 'external', device_alias: 'jv1080', channel: 0 } });
    assert.deepEqual(live.sourceOf(ext), { kind: 'external', label: 'jv1080' });
});

test('sourcePatch: tastiera = destinazione sull\'ingresso con monitor spento; errori chiari', () => {
    const dev = { alias: 'fantom', label: 'FANTOM', output: { client: 'F', port: 'P' } };
    assert.deepEqual(live.sourcePatch(kbPart(), 'keyboard', dev).patch,
        { destination: { kind: 'external', device_alias: 'fantom', channel: 2 }, monitor: false });
    const ch5 = kbPart({ input: { device_alias: 'fantom', channel: 5 } });
    assert.equal(live.sourcePatch(ch5, 'keyboard', dev).patch.destination.channel, 5);   // stesso canale dell'ingresso
    assert.match(live.sourcePatch(kbPart(), 'keyboard', { alias: 'fantom', output: null }).error, /uscita MIDI/);
    assert.match(live.sourcePatch(kbPart({ input: { device_alias: null, channel: null } }), 'keyboard', dev).error, /ingresso/);
    assert.match(live.sourcePatch(kbPart(), 'keyboard', undefined).error, /non ancora letto/);
    assert.ok(live.sourcePatch(null, 'pi').error);
});

test('sourcePatch: ritorno al Pi con monitor acceso e ultimo suono interno ricordato', () => {
    const kb = kbPart({ destination: { kind: 'external', device_alias: 'fantom', channel: 2 }, monitor: false });
    assert.deepEqual(live.sourcePatch(kb, 'pi', null, null).patch,
        { destination: { kind: 'internal', device_alias: null, channel: 2 }, monitor: true });
    const mem = { sound: { bank: 0, program: 48, name: 'Archi' }, cc: { 7: 80 } };
    const p = live.sourcePatch(kb, 'pi', null, mem).patch;
    assert.deepEqual(p.sound, { bank: 0, program: 48, name: 'Archi' });
    assert.deepEqual(p.cc, { 7: 80 });
    assert.equal(live.sourcePatch(kb, 'pi', null, { sound: { name: 'x' } }).patch.sound, undefined);   // memoria non valida
});

test('faderValue / faderKey: verticale (in alto = 127), limiti e tasti', () => {
    const r = { top: 100, height: 100 };
    assert.equal(live.faderValue(100, r), 127);
    assert.equal(live.faderValue(200, r), 0);
    assert.equal(live.faderValue(150, r), 64);
    assert.equal(live.faderValue(50, r), 127);
    assert.equal(live.faderValue(400, r), 0);
    assert.equal(live.faderValue(150, { top: 0, height: 0 }), 0);
    assert.equal(live.faderKey(100, 'ArrowUp', false), 101);
    assert.equal(live.faderKey(125, 'ArrowUp', true), 127);
    assert.equal(live.faderKey(5, 'PageDown', false), 0);
    assert.equal(live.faderKey(50, 'End', false), 127);
    assert.equal(live.faderKey(50, 'a', false), null);
});

test('recordPlan: tracce armate, altrimenti arma la parte selezionata', () => {
    assert.deepEqual(live.recordPlan({ armed: { '1': true, '4': true } }, 0), { arm: null, tracks: [1, 4] });
    assert.deepEqual(live.recordPlan({ armed: {} }, 7), { arm: 7, tracks: [7] });
    assert.deepEqual(live.recordPlan(null, 0), { arm: 0, tracks: [0] });
});

test('mixer: fader senza scorrimento pagina, bersagli >= 44 px, nessun vecchio selettore parti', () => {
    const css = read('static/css/live.css');
    // Verticale = fader, mai la pagina; orizzontale = scorrono le strisce. Il tocco lo arbitra touch_gesture.js.
    assert.match(css, /\.lv-fader \{[^}]*touch-action: pan-x/);
    assert.match(code('static/js/live.js'), /gate\(el, \{ axis: 'y'/);
    assert.match(css, /\.lv-flag \{[^}]*min-height: var\(--ms-touch\)/);
    assert.match(css, /\.lv-strip-src \{[^}]*min-height: var\(--ms-touch\)/);
    const js = code('static/js/live.js');
    assert.ok(!/lv-part-toggle|lv-partlist|lv-part-prev/.test(js));
    assert.match(js, /api\.on\('input_activity'/);
});

test('mixer: etichetta Rec con le parti, disarmo automatico dopo la presa', () => {
    const html = read('templates/partials/live.html');
    assert.ok(!/lv-mode-note|data-section="modalita"/.test(html));
    const js = code('static/js/live.js');
    assert.ok(!/midi_mode|midiMode/.test(js));
    // Rec unico nella barra in alto (studio.js): etichetta "Rec P#" e disarmo automatico della parte armata dal Rec
    const st = code('static/js/studio.js');
    assert.match(st, /autoArmed/);
    assert.match(st, /tx\('studio\.rec_p'\)/);
    assert.match(st, /function recTarget\(/);
    assert.match(js, /MS\.studio\.renderTransport/);
});

test('master (F5): frazione <-> valore sulla scala dell\'effetto, tasti a passo dell\'effetto', () => {
    const gain = live.MASTER.find((d) => d.key === 'gain');
    const rev = live.MASTER.find((d) => d.key === 'reverb.level');
    assert.equal(live.masterFraction(gain, 0), 0);
    assert.equal(live.masterFraction(gain, 3), 1);
    assert.equal(live.masterFraction(gain, 9), 1);
    assert.equal(live.masterFromFraction(gain, 0.5), 1.5);
    assert.equal(live.masterFromFraction(rev, 0.333), 0.35);              // arrotondato al passo 0.05
    assert.equal(live.masterKey(gain, 1.0, 'ArrowUp', false), 1.1);
    assert.equal(live.masterKey(gain, 2.5, 'ArrowUp', true), 3);
    assert.equal(live.masterKey(rev, 0.4, 'Home', false), 0);
    assert.equal(live.masterKey(rev, 0.4, 'x', false), null);
    assert.equal(live.faderFraction(150, { top: 100, height: 100 }), 0.5);
});

test('Master Pi allargabile: limiti, spazio lasciato alle parti, tasti e doppio tocco', () => {
    const W = live.MASTER_W;
    assert.equal(live.masterWidth(50, 2000), W.min);                     // mai piu' stretta della colonna di sempre
    assert.equal(live.masterWidth(5000, 99999), W.max);
    assert.equal(live.masterWidth(700, 800), 580);                       // lascia 220 px alle strip delle parti
    assert.equal(live.masterWidth(700, 300), W.min);                     // finestra minuscola: resta la minima
    assert.equal(live.masterWidth('x', 2000), W.min);
    assert.equal(live.masterWidth(300.6, 2000), 301);
    assert.equal(live.masterWidthKey(300, 'ArrowLeft', false), 320);     // a sinistra = piu' larga, come trascinando
    assert.equal(live.masterWidthKey(300, 'ArrowRight', true), 220);
    assert.equal(live.masterWidthKey(300, 'End', false), W.max);
    assert.equal(live.masterWidthKey(300, 'a', false), null);
    assert.equal(live.masterWidthToggle(W.min), W.wide);
    assert.equal(live.masterWidthToggle(W.wide + 100), W.min);
    const html = read('templates/partials/live.html');
    assert.ok(html.includes('id="lv-master-grip"') && html.includes('role="separator"'));
});

test('pannello parte (F4): schede Suono | Avanzate, Volume e Pan in testata, tutto a manopole', () => {
    const js = code('static/js/part_panel.js');
    assert.match(js, /id: 'routing', label: tx\('part_panel\.avanzate'\)/);
    assert.ok(!/id: 'mix', label/.test(js));
    assert.ok(!/panes\.mix/.test(js));
    assert.match(js, /buildGroup\(volHost, groupById\('mix'\), allowed\)/);      // Volume e Pan: manopole nella testata
    assert.ok(!/type: 'range'/.test(js));                                        // nessuno slider nel pannello parte
    assert.deepEqual(JSON.parse(JSON.stringify(js.match(/ccs: \[[\d, ]+\]/g))), ['ccs: [7, 10]', 'ccs: [73, 75, 72]', 'ccs: [74, 71]', 'ccs: [91, 93]']);
    const html = read('templates/partials/live.html');
    assert.ok(html.indexOf('id="lv-master-rows"') > html.indexOf('id="lv-strips"'));      // master nel mixer
});

test('scorciatoie (F6): parti, scene, suono, mute, ricerca; nessuna con Ctrl/Alt/Meta', () => {
    const k = (code, key, extra) => live.shortcutAction(Object.assign({ code, key }, extra || {}));
    assert.deepEqual(k('Digit1', '1'), { type: 'part', id: 0 });
    assert.deepEqual(k('Digit0', '0'), { type: 'part', id: 9 });
    assert.deepEqual(k('Digit6', '&', { shiftKey: true }), { type: 'part', id: 15 });
    assert.equal(k('Digit7', '/', { shiftKey: true }), null);
    assert.deepEqual(k('PageDown', 'PageDown'), { type: 'scene', dir: 1 });
    assert.deepEqual(k('BracketLeft', '['), { type: 'sound', dir: -1 });
    assert.deepEqual(k('KeyM', 'm'), { type: 'mute' });
    assert.deepEqual(k('Slash', '/'), { type: 'search' });
    assert.equal(k('Digit1', '1', { ctrlKey: true }), null);
    assert.equal(k('KeyS', 's'), null);
    const js = code('static/js/live.js');
    assert.match(js, /doc\.addEventListener\('keydown', function \(e\) \{\s*if \(!visible\(\)/);   // in cattura, solo con Suona visibile
});

test('Mug-73 come sorgente: riconosciuto, PATCH con monitor acceso', () => {
    const m = kbPart({ destination: { kind: 'external', device_alias: 'mug73', channel: 3 } });
    assert.deepEqual(live.sourceOf(m), { kind: 'mug73', label: 'Mug-73' });
    assert.deepEqual(live.sourcePatch(kbPart(), 'mug73', null).patch,
        { destination: { kind: 'external', device_alias: 'mug73', channel: kbPart().destination.channel | 0 }, monitor: true });
});

test('Organo come sorgente: il nome dice la tastiera (canali 1-3)', () => {
    const o = (ch) => live.sourceOf(kbPart({ destination: { kind: 'external', device_alias: 'organ', channel: ch } }));
    assert.deepEqual([0, 1, 2].map((ch) => o(ch).label), ['Organo · Sup', 'Organo · Inf', 'Organo · Ped']);
    assert.deepEqual(o(5), { kind: 'organ', label: 'Organo' });
});

test('Organo: una traccia per tastiera, e tornando al Pi si riprende il proprio canale', () => {
    const og = (ch, id) => kbPart({ part_id: id, destination: { kind: 'external', device_alias: 'organ', channel: ch } });
    assert.equal(live.freeManual([]), 0);
    assert.equal(live.freeManual([og(0, 0)]), 1);
    assert.equal(live.freeManual([og(0, 0), og(1, 1), og(2, 3)]), null);
    assert.equal(live.sourcePatch(kbPart(), 'organ', null, null, [og(0, 0)]).patch.destination.channel, 1);
    assert.equal(live.sourcePatch(og(0, 4), 'pi', null, null, []).patch.destination.channel, 4);
    assert.equal(live.sourcePatch(og(1, 4), 'mug73').patch.destination.channel, 4);
    const taken = [kbPart({ part_id: 0, destination: { kind: 'internal', device_alias: null, channel: 4 } })];
    assert.equal(live.sourcePatch(og(0, 4), 'pi', null, null, taken).patch.destination.channel, 0);
});

test('stripOrder: le tracce dell\'organo vicine, per tastiera, dove sta la prima', () => {
    const l = (manuals) => manuals.map((manual, t) => ({ t, manual }));
    assert.deepEqual(live.stripOrder(l([null, null, 1, null, null, null, 0, 2])), [0, 1, 6, 2, 7, 3, 4, 5]);
    assert.deepEqual(live.stripOrder(l([null, null])), [0, 1]);
    assert.deepEqual(live.stripOrder([]), []);
});

test('nextSource: Pi -> Tastiera -> Mug-73 -> Pi, saltando quelle non pronte', () => {
    const all = { keyboard: true, mug73: true };
    assert.equal(live.nextSource('pi', all), 'keyboard');
    assert.equal(live.nextSource('keyboard', all), 'mug73');
    assert.equal(live.nextSource('mug73', all), 'pi');
    assert.equal(live.nextSource('pi', { keyboard: false, mug73: true }), 'mug73');
    assert.equal(live.nextSource('keyboard', { keyboard: true, mug73: false }), 'pi');
    assert.equal(live.nextSource('pi', {}), 'keyboard');            // nulla di pronto: sourcePatch spiega cosa manca
    assert.equal(live.nextSource('external', all), 'pi');
    assert.equal(live.nextSource('mug73', { keyboard: true, mug73: true, organ: true }), 'organ');
    assert.equal(live.nextSource('organ', { keyboard: true, mug73: true, organ: true }), 'pi');
    assert.deepEqual(live.sourcePatch({ destination: { kind: 'internal', channel: 4 } }, 'organ').patch,
        { destination: { kind: 'external', device_alias: 'organ', channel: 0 }, monitor: true });
});

test('deviceReady: uscita registrata e presente', () => {
    assert.equal(live.deviceReady({ output: { client: 'Mug-73', port: 'Mug-73' }, status: { output: 'available' } }), true);
    assert.equal(live.deviceReady({ output: { client: 'Mug-73', port: 'Mug-73' }, status: { output: 'missing' } }), false);
    assert.equal(live.deviceReady({ output: { client: 'DX7', port: 'DX7' }, status: { output: 'loading' } }), true);
    assert.equal(live.deviceReady({ output: null }), false);
    assert.equal(live.deviceReady(null), false);
});

const M73 = [
    { bank_msb: 0, bank_lsb: 0, program: 0, name: 'Sub oceano', category: 'Bassi/Profondi' },
    { bank_msb: 0, bank_lsb: 1, program: 2, name: 'Vetro', category: 'Pad/Vetro e cristallo' },
    { bank_msb: 1, bank_lsb: 0, program: 3, name: 'Mio lead', category: 'I miei/Lead' }];
const m73part = (sound) => ({ part_id: 0, input: { device_alias: 'keyboard-main', channel: 0 },
    destination: { kind: 'external', device_alias: 'mug73', channel: 0 }, monitor: true,
    sound: Object.assign({ bank_msb: null, bank_lsb: null, program: null, name: null }, sound || {}), cc: {} });

test('Mug-73: titolo del suono, indice e gruppi', () => {
    assert.equal(pp.isMug73(m73part()), true);
    assert.equal(pp.soundTitle(m73part()).name, 'Nessun preset scelto');
    assert.deepEqual(pp.soundTitle(m73part({ bank_msb: 0, bank_lsb: 1, program: 2, name: 'Vetro' })), { name: 'Vetro', detail: 'Mug-73 · Fabbrica 131' });
    assert.equal(pp.soundTitle(m73part({ bank_msb: 1, bank_lsb: 0, program: 3, name: 'Mio lead' })).detail, 'Mug-73 · I miei 4');
    assert.equal(pp.mug73Index(M73, { bank_msb: 1, bank_lsb: 0, program: 3 }), 2);
    assert.equal(pp.mug73Index(M73, { bank_msb: null, bank_lsb: null, program: null }), -1);
    assert.deepEqual(pp.mug73Groups(M73).map(g => g.id + g.count), ['Bassi1', 'Pad1', 'I miei1']);
});

test('Mug-73: ricerca su nome e categoria, corpo della PATCH', () => {
    assert.deepEqual(pp.filterMug73(M73, 'vetro', '').map(x => x.name), ['Vetro']);
    assert.deepEqual(pp.filterMug73(M73, 'cristallo', '').map(x => x.name), ['Vetro']);
    assert.deepEqual(pp.filterMug73(M73, '', 'I miei').map(x => x.name), ['Mio lead']);
    assert.deepEqual(pp.mug73Body(M73[1]), { bank_msb: 0, bank_lsb: 1, program: 2, name: 'Vetro' });
});

test('tracce in uso: trackActive, firstActive, activeCount; senza il campo sono tutte attive', () => {
    const daw = { track_active: { '0': true, '1': false, '2': true, '3': false } };
    assert.equal(live.trackActive(daw, 0), true);
    assert.equal(live.trackActive(daw, 1), false);
    assert.equal(live.trackActive({}, 5), true);              // server vecchio: nessun campo
    assert.equal(live.trackActive(null, 5), true);
    assert.equal(live.trackActive({ track_active: { '0': true } }, 9), true);   // chiave assente = attiva
    assert.equal(live.firstActive({ track_active: { '0': false, '1': false, '2': true } }), 2);
    assert.equal(live.activeCount({ track_active: Object.fromEntries([...Array(16).keys()].map(i => [i, i < 3])) }), 3);
});

test('nextPartId con le tracce in uso salta quelle tolte; senza daw gira su 16', () => {
    const active = { track_active: Object.fromEntries([...Array(16).keys()].map(i => [i, i === 0 || i === 2 || i === 5])) };
    assert.equal(live.nextPartId(0, 1, active), 2);
    assert.equal(live.nextPartId(2, 1, active), 5);
    assert.equal(live.nextPartId(5, 1, active), 0);          // giro completo
    assert.equal(live.nextPartId(0, -1, active), 5);
    assert.equal(live.nextPartId(0, 1, { track_active: { '0': true, '1': false } }), 2);   // chiavi assenti = attive
    assert.equal(live.nextPartId(3, 1), 4);
    assert.equal(live.nextPartId(0, -1, { track_active: Object.fromEntries([...Array(16).keys()].map(i => [i, i === 0])) }), 0);   // una sola traccia
});

test('recordPlan ignora le tracce armate ma non in uso', () => {
    const daw = { armed: { '1': true, '4': true }, track_active: Object.fromEntries([...Array(16).keys()].map(i => [i, i !== 4])) };
    assert.deepEqual(live.recordPlan(daw, 0), { arm: null, tracks: [1] });
});

/* ── manopole (pan nella strip, mandate effetti): parte pura ───────────── */

test('knobFromDrag: dal valore di partenza, in alto = piu\' alto, limiti, fine con Maiusc', () => {
    assert.equal(pp.knobFromDrag(64, 0, 0, 127), 64);
    assert.equal(pp.knobFromDrag(64, -40, 0, 127), 96);          // 40 px in su = +32 su 127 (corsa di 160 px)
    assert.equal(pp.knobFromDrag(64, 40, 0, 127), 32);
    assert.equal(pp.knobFromDrag(64, -1000, 0, 127), 127);
    assert.equal(pp.knobFromDrag(64, 1000, 0, 127), 0);
    assert.equal(pp.knobFromDrag(64, -40, 0, 127, true), 72);    // fine: 4 volte piu' lenta
    assert.equal(pp.knobFromDrag(NaN, 5, 0, 127), 0);            // valore non valido: minimo, mai NaN
});

test('knobKey: frecce, pagine, Home/End, Canc riporta al valore iniziale, altri tasti ignorati', () => {
    assert.equal(pp.knobKey(64, 'ArrowUp', false, 0, 127, 64), 65);
    assert.equal(pp.knobKey(64, 'ArrowLeft', true, 0, 127, 64), 54);
    assert.equal(pp.knobKey(125, 'PageUp', false, 0, 127, 64), 127);
    assert.equal(pp.knobKey(3, 'ArrowDown', true, 0, 127, 64), 0);
    assert.equal(pp.knobKey(10, 'Home', false, 0, 127, 64), 0);
    assert.equal(pp.knobKey(10, 'End', false, 0, 127, 64), 127);
    assert.equal(pp.knobKey(10, 'Delete', false, 0, 127, 40), 40);
    assert.equal(pp.knobKey(10, 'a', false, 0, 127, 64), null);
});

test('knobArc: arco da zero (effetti) o dal centro (pan), indice da -135 a +135 gradi', () => {
    const a = pp.knobArc(0, 0, 127, false, 0);
    assert.deepEqual([a.from, a.to, a.angle], [0, 0, -135]);
    const b = pp.knobArc(127, 0, 127, false, 0);
    assert.deepEqual([b.from, b.to, b.angle], [0, 270, 135]);
    const c = pp.knobArc(64, 0, 127, true, 64);                  // pan al centro: arco vuoto
    assert.equal(c.from, c.to);
    const r = pp.knobArc(127, 0, 127, true, 64);                 // tutto a destra: dal centro alla fine
    assert.ok(Math.abs(r.from - 135.0) < 1.1 && r.to === 270, JSON.stringify(r));
    const l = pp.knobArc(0, 0, 127, true, 64);                   // tutto a sinistra: dall'inizio al centro
    assert.ok(l.from === 0 && Math.abs(l.to - 135.0) < 1.1, JSON.stringify(l));
    assert.equal(pp.knobClamp(200, 0, 127), 127);
});

test('mobile dell\'organo: tracce vicine in un solo mobile', () => {
    assert.deepEqual(live.organRuns([true, true, false, true, false, false, true, true, true]),
        [{ from: 0, len: 2 }, { from: 3, len: 1 }, { from: 6, len: 3 }]);
    assert.deepEqual(live.organRuns([false, false]), []);
    assert.deepEqual(live.organRuns([]), []);
});

test('Leslie della targhetta: accelera con le rampe di setBfree, si ferma, tromba e tamburo in versi opposti', () => {
    let r = { horn: 40.32, drum: 36, ha: 0, da: 0 };
    r = live.rotorStep(r, 2, null, 0.161);                      // una costante di tempo della tromba: ~63% della strada
    assert.ok(r.horn > 40.32 + (423.36 - 40.32) * 0.6 && r.horn < 423.36);
    assert.ok(r.drum < 36 + (357.3 - 36) * 0.1);               // il tamburo e' pesante: quasi fermo dov'era
    assert.ok(r.ha > 0 && r.da > 180);                         // versi opposti (angolo del tamburo che scende)
    for (let i = 0; i < 400; i++) r = live.rotorStep(r, 1, null, 0.05);
    assert.equal(r.horn, 0);
    assert.equal(r.still, true);
    const custom = live.rotorStep({ horn: 0, drum: 0, ha: 0, da: 0 }, 0, { 'whirl.horn.slowrpm': 60, 'whirl.horn.acceleration': 1e-9 }, 0.1);
    assert.equal(custom.horn, 60);                             // valori dalle regolazioni dell'organo
});

test('oscilloscopio di Mug-73: linea piatta a riposo, onda dentro il vetro quando suona', () => {
    assert.equal(live.scopePath(0, 0.3), 'M0 12H64');
    const d = live.scopePath(1, 0.25);
    const ys = [...d.matchAll(/[ML]\d+ (-?[\d.]+)/g)].map((m) => +m[1]);
    assert.equal(ys.length, 33);
    assert.ok(Math.min(...ys) >= 0 && Math.max(...ys) <= 24);
    assert.ok(Math.max(...ys) - Math.min(...ys) > 8);                     // piena ampiezza: si vede
    const quiet = [...live.scopePath(0.1, 0.25).matchAll(/[ML]\d+ (-?[\d.]+)/g)].map((m) => +m[1]);
    assert.ok(Math.max(...quiet) - Math.min(...quiet) < 2.5);              // si spegne con l'inviluppo
});

test('mug73Section: iframe finche\' c\'e\' una traccia Mug-73, visibile solo sulla traccia selezionata', () => {
    const kinds = ['pi', 'mug73', null, 'organ'];
    assert.deepEqual(live.mug73Section(kinds, 1, false), { mount: true, show: true });
    assert.deepEqual(live.mug73Section(kinds, 0, false), { mount: true, show: false });     // resta caricato
    assert.deepEqual(live.mug73Section(kinds, 1, true), { mount: true, show: false });      // traccia audio selezionata
    assert.deepEqual(live.mug73Section(['pi', 'organ'], 0, false), { mount: false, show: false });
    assert.deepEqual(live.mug73Section([], 0, false), { mount: false, show: false });
});

test('mug73Tab: linguette note, altrimenti Oscillatori', () => {
    assert.deepEqual(live.MUG73_TABS, ['osc', 'filter', 'fx', 'arp']);
    assert.equal(live.mug73Tab('fx'), 'fx');
    assert.equal(live.mug73Tab('boh'), 'osc');
    assert.equal(live.mug73Tab(null), 'osc');
});

test('mug73_embed: ogni modulo della pagina di Mug-73 in una linguetta, i nuovi effetti negli Effetti', () => {
    const emb = require(path.join(WEB, 'static/js/mug73_embed.js'));
    assert.deepEqual(emb.TABS, live.MUG73_TABS);                     // stesse linguette dentro e fuori dall'iframe
    const g = emb.groups(
        [{ t: 'CONTROLLERS' }, { t: 'LFO' }, { t: 'OSCILLATORS' }, { t: 'MIXER' }],
        [{ t: 'FILTER' }, { t: 'FILTER CONTOUR' }, { t: 'LOUDNESS' }, { t: 'OUTPUT' }, { t: 'VOICING' }, { t: 'ARPEGGIATOR' }, { t: 'NUOVO' }],
        [{ t: 'DRIVE' }, { t: 'EQ' }, { t: 'REVERB' }, { t: 'FLANGER' }]);
    assert.equal(g.MIXER, 'osc');
    assert.equal(g.VOICING, 'osc');
    assert.equal(g['FILTER CONTOUR'], 'filter');
    assert.equal(g.LOUDNESS, 'filter');
    assert.equal(g.ARPEGGIATOR, 'arp');
    assert.equal(g.EQ, 'fx');
    assert.equal(g.FLANGER, 'fx');                                   // effetto nuovo: va negli effetti
    assert.equal(g.NUOVO, 'osc');                                    // modulo nuovo fuori dagli effetti
    assert.equal(emb.normTab('arp'), 'arp');
    assert.equal(emb.normTab('x'), 'osc');
    assert.ok(emb.knobFor(1024) > emb.knobFor(400));                 // manopole grandi, un po' meno sul telefono
    assert.ok(emb.knobFor(400) >= 44);
});

test('mug73_embed: pinch a passi del 5%, tra 60% e 200%', () => {
    const emb = require(path.join(WEB, 'static/js/mug73_embed.js'));
    assert.equal(emb.pinchScale(100, 200, 300), 150);                // dita allargate di una volta e mezza
    assert.equal(emb.pinchScale(100, 200, 100), 60);                 // non sotto il minimo
    assert.equal(emb.pinchScale(150, 100, 400), 200);                // non sopra il massimo
    assert.equal(emb.pinchScale(100, 200, 207), 105);                // a passi di 5
    assert.equal(emb.pinchScale(120, 0, 50), 120);                   // distanza iniziale nulla: resta com'era
    assert.equal(emb.clampScale('130'), 130);                        // valore letto da localStorage
    assert.equal(emb.clampScale(null), 100);
    assert.equal(emb.clampScale(999), emb.SCALE_MAX);
});


test('volume generale: testo in dB, meter e riduzione del limitatore', () => {
    const d = live.OUT_DEF;
    assert.equal(live.outText(0), '0.0 dB');
    assert.equal(live.outText(6), '+6.0 dB');
    assert.equal(live.outText(-3.5), '−3.5 dB');
    assert.equal(live.outText(d.min), '−∞ dB');
    assert.equal(live.outText('x'), '');
    assert.equal(live.meterFraction(0), 1);
    assert.equal(live.meterFraction(3), 1);
    assert.equal(live.meterFraction(-24), 0.5);
    assert.equal(live.meterFraction(-90), 0);
    assert.equal(live.meterFraction(null), 0);
    assert.equal(live.grText(0), '');
    assert.equal(live.grText(-0.2), '');
    assert.equal(live.grText(-2.34), '−2.3');
    // stessa scala dei fader master: 0 dB a 40/58, passi da mezzo dB
    assert.ok(Math.abs(live.masterFraction(d, 0) - 40 / 58) < 1e-9);
    assert.equal(live.masterFromFraction(d, 1), 18);
    assert.equal(live.masterKey(d, 0, 'ArrowUp', false), 0.5);
    assert.equal(live.masterKey(d, 0, 'ArrowDown', true), -5);
});
