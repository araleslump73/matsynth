'use strict';
// Menu ☰ riorganizzato, dialogo Esporta e pannello File (radici con cartelle). Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const WEB = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web');
const read = (rel) => fs.readFileSync(path.join(WEB, rel), 'utf8');
const exporter = require(path.join(WEB, 'static/js/export_dialog.js'));
const songs = require(path.join(WEB, 'static/js/library_midi.js'));
const explorer = require(path.join(WEB, 'static/js/explorer.js'));

test('Importa: il tipo del file decide dove va', () => {
    assert.equal(exporter.importKind('Ballata.MID'), 'song');
    assert.equal(exporter.importKind('brano.matsynth.json'), 'song');
    assert.equal(exporter.importKind('Piano.sf2'), 'soundfont');
    assert.equal(exporter.importKind('x.SF3'), 'soundfont');
    assert.equal(exporter.importKind('take.wav'), 'audio');
    assert.equal(exporter.importKind('take.mp3'), 'audio');
    assert.equal(exporter.importKind('foto.png'), null);
});

test('Esporta: click solo per l\'audio, avanzamento solo mentre lavora', () => {
    assert.deepEqual(exporter.FORMATS, ['wav', 'mp3', 'midi', 'project']);
    assert.ok(exporter.needsClick('wav') && exporter.needsClick('mp3'));
    assert.ok(!exporter.needsClick('midi') && !exporter.needsClick('project'));
    assert.equal(exporter.progressText(null), '');
    assert.equal(exporter.progressText({ state: 'done' }), '');
    assert.match(exporter.progressText({ state: 'recording', filename: 'Alba.wav', elapsed: 30, duration: 60 }), /Alba\.wav.*0:30.*1:00.*50%/);
    assert.match(exporter.progressText({ state: 'converting', filename: 'Alba.mp3' }), /Alba\.mp3/);
});

test('elenchi MIDI e audio: percorso relativo come ID, cartella conservata', () => {
    const l = songs.normalizeList([{ filename: 'Rock/a.mid', name: 'a.mid', folder: 'Rock', size: 1, modified: '2026-12-01 10:00' }]);
    assert.equal(l[0].filename, 'Rock/a.mid');
    assert.equal(l[0].folder, 'Rock');
    assert.equal(songs.normalizeList([{ filename: 'b.mid' }])[0].name, 'b');
});

// Servizio brani con rete e dialoghi finti (come in studio.test.js), per l'export senza domande.
function harness(replies) {
    const calls = [], dialogs = [];
    const ok = (body) => ({ ok: true, body: body || {}, warnings: [] });
    const svc = songs.createSongService({
        api: { request(method, url, body) {
            if (method === 'GET') return Promise.resolve(ok(url === '/api/projects' ? { projects: [], folders: [] } : { items: [], folders: [] }));
            calls.push([method, url, body]);
            return Promise.resolve(replies.shift() || ok());
        } },
        state: { get: () => ({ id: null }), set() {} },
        ui: { choice(o) { dialogs.push(o.title); return Promise.resolve('close'); }, prompt(o) { dialogs.push(o.title); return Promise.resolve(null); }, notify() {} }
    });
    return { svc, calls, dialogs };
}

test('Esporta MP3: registra il WAV senza domande, poi lo converte da solo', async () => {
    const h = harness([{ ok: true, body: { export: { state: 'recording', kind: 'export', job: 7, filename: 'Alba.wav' } }, warnings: [] },
        { ok: true, body: { export: { state: 'converting', kind: 'convert', job: 8, filename: 'Alba.mp3' } }, warnings: [] }]);
    assert.equal((await h.svc.exportAudio({ name: 'Alba', click: 'mix', mp3: true })).ok, true);
    assert.deepEqual(h.calls[0], ['POST', '/api/audio_export', { name: 'Alba', click: 'mix' }]);
    assert.deepEqual(h.dialogs, []);                                            // nessuna domanda
    h.svc.audioStatus({ state: 'done', kind: 'export', job: 7, filename: 'Alba.wav', warnings: [] });
    await new Promise((r) => setImmediate(r));
    assert.deepEqual(h.calls[1].slice(0, 2), ['POST', '/api/audio_files/Alba.wav/mp3']);
    assert.deepEqual(h.dialogs, []);                                            // il popup arriva solo a MP3 pronto
    h.svc.audioStatus({ state: 'done', kind: 'convert', job: 8, filename: 'Alba.mp3', warnings: [] });
    assert.equal(h.dialogs.length, 1);
});

test('Esporta MIDI con nome dal dialogo e cartella', async () => {
    const h = harness([]);
    assert.equal((await h.svc.exportMidi({ name: 'Intro', folder: 'Rock' })).ok, true);
    assert.deepEqual(h.calls[0], ['POST', '/api/daw/midi/save', { name: 'Intro', folder: 'Rock' }]);
});

test('menu ☰: gruppi Scena (solo Suona), Brano, Esporta/Importa/File; pannello File con le radici', () => {
    const html = read('templates/index.html');
    ['scene-save', 'scene-saveas', 'song-new', 'song-save', 'song-saveas', 'export', 'import'].forEach((a) =>
        assert.match(html, new RegExp('data-action="' + a + '"'), a));
    assert.match(html, /class="ms-menu-group ms-menu-live"/);
    assert.match(html, /data-open-panel="library" data-section="home"/);
    assert.match(html, /<button type="button" id="ms-dirty"/);
    assert.ok(html.indexOf('library_midi.js') < html.indexOf('export_dialog.js'));
    assert.match(read('static/css/style.css'), /body:not\(\[data-view="live"\]\) \.ms-menu-live \{ display: none; \}/);
    const shell = read('static/js/shell.js');
    ['progetti', 'scene', 'midi', 'audio', 'soundfont'].reduce((at, id) => {
        const i = shell.indexOf("placeholderSection('" + id + "'");
        assert.ok(i > at, 'ordine delle radici: ' + id);
        return i;
    }, -1);
    assert.match(shell, /function onSaveKey\(/);
    assert.ok(!/MIDI_FOLDER|AUDIO_FOLDER/.test(read('static/js/library_midi.js')), 'niente piu\' cartelle virtuali in Brani');
    assert.match(read('static/js/library_scenes.js'), /folderOps\(api, 'soundfonts'/);
    assert.equal(typeof explorer.create, 'function');
});
