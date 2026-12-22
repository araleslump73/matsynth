'use strict';
// Lingua dell'interfaccia (i18n.js + static/lang/*.json). Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const WEB = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web');
const read = (rel) => fs.readFileSync(path.join(WEB, rel), 'utf8');
const i18n = require(path.join(WEB, 'static', 'js', 'i18n.js'));
const IT = JSON.parse(read('static/lang/it.json'));
const EN = JSON.parse(read('static/lang/en.json'));
const JS_DIR = path.join(WEB, 'static', 'js');
const jsFiles = fs.readdirSync(JS_DIR).filter(f => f.endsWith('.js') && f !== 'i18n.js');
// Codice senza commenti (i commenti sono in italiano e restano cosi').
const code = (src) => src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '').replace(/(\s)\/\/[^\n]*/g, '$1');
// Chiavi che compaiono come stringhe ma non sono testi (nomi di effetti, attributi data-*).
const NOT_KEYS = new Set(['chorus.level', 'reverb.level', 'editor.audition', 'editor.len', 'editor.track', 'studio.follow',
    'studio.inspector', 'studio.legacy',
    'reverb.damp', 'reverb.width', 'chorus.nr', 'chorus.speed', 'chorus.depth']);   // parametri FluidSynth (live.js), non testi

test('t(): segnaposto {nome}, chiave sconosciuta e valori mancanti', () => {
    i18n.use('it', { 'a.b': 'Ciao {name}, hai {n} note', 'a.c': 'Solo testo' });
    assert.equal(i18n.t('a.b', { name: 'Anna', n: 3 }), 'Ciao Anna, hai 3 note');
    assert.equal(i18n.t('a.b', { name: 'Anna' }), 'Ciao Anna, hai {n} note');      // segnaposto senza valore: resta visibile
    assert.equal(i18n.t('a.b', { name: 'x', n: 0 }), 'Ciao x, hai 0 note');          // 0 e' un valore
    assert.equal(i18n.t('a.c', { x: 1 }), 'Solo testo');
    assert.equal(i18n.t('non.esiste'), 'non.esiste');
    assert.ok(i18n.has('a.c') && !i18n.has('non.esiste'));
});

test('tn(): plurale con .one / .other e {n}', () => {
    i18n.use('it', { 'x.one': '{n} nota', 'x.other': '{n} note' });
    assert.equal(i18n.tn('x', 1), '1 nota');
    assert.equal(i18n.tn('x', 0), '0 note');
    assert.equal(i18n.tn('x', 5), '5 note');
});

test('lingua e locale: it predefinita, en seleziona i testi inglesi con ripiego sull\'italiano', () => {
    assert.equal(i18n.use('xx'), 'it');                          // lingua sconosciuta -> italiano
    assert.equal(i18n.locale(), 'it-IT');
    assert.equal(i18n.t('settings.impostazioni'), IT['settings.impostazioni']);
    assert.equal(i18n.use('en'), 'en');
    assert.equal(i18n.locale(), 'en-US');
    assert.equal(i18n.lang(), 'en');
    assert.equal(i18n.t('settings.impostazioni'), EN['settings.impostazioni']);
    assert.notEqual(EN['settings.impostazioni'], IT['settings.impostazioni']);
    i18n.use('it');
});

test('it.json e en.json: stesse chiavi e stessi segnaposto', () => {
    assert.deepEqual(Object.keys(EN).sort(), Object.keys(IT).sort());
    const ph = (s) => (s.match(/\{\w+\}/g) || []).sort().join(',');
    const bad = Object.keys(IT).filter(k => ph(IT[k]) !== ph(EN[k]));
    assert.deepEqual(bad, []);
    assert.deepEqual(Object.keys(IT).filter(k => typeof IT[k] !== 'string' || !IT[k].trim()), []);
    assert.deepEqual(Object.keys(EN).filter(k => typeof EN[k] !== 'string' || !EN[k].trim()), []);
});

test('ogni chiave usata nel codice e nei template esiste, e ogni chiave del file e usata', () => {
    const TPLS = ['templates/index.html', 'templates/partials/live.html', 'templates/partials/band.html', 'templates/partials/studio.html',
        'templates/partials/editor.html', 'templates/partials/settings.html'];
    const sources = jsFiles.map(f => code(read('static/js/' + f))).concat(TPLS.map(f => read(f)));
    const all = sources.join('\n');
    // Chiavi richieste: tx('chiave') nel JS (anche dopo ? o :), t('chiave') nei template.
    const wanted = new Set();
    for (const m of all.matchAll(/\btx\(\s*'([a-z0-9_.]+)'/g)) wanted.add(m[1]);
    for (const m of all.matchAll(/[?:]\s*'([a-z][a-z0-9_]*\.[a-z0-9_]+)'/g)) wanted.add(m[1]);
    for (const m of all.matchAll(/\bt\('([a-z0-9_.]+)'/g)) wanted.add(m[1]);
    // Chiavi composte ('drummer.lab.' + etichetta che arriva dal Pi): il prefisso da solo non e' una chiave.
    const missing = [...wanted].filter(k => !NOT_KEYS.has(k) && !/[._]$/.test(k) && !(k in IT) && !((k + '.one') in IT));
    assert.deepEqual(missing, [], 'chiavi usate ma assenti da it.json');
    const base = (k) => k.replace(/\.(one|other)$/, '');
    // amsynth_panel.js compone le chiavi ('amsynth.g_' + gruppo, 'amsynth.c_' + comando): non compaiono per intero
    // e studio_drums.js le scritte del pad ('drummer.lab.' + gradino, 'drummer.pezzo_' + pezzo, 'drummer.backbeat_' + lane)
    const composed = /^amsynth\.[gc]_|^drummer\.(lab\.|pezzo_|backbeat_)|^band\.snd_(?!default$|cons$|sf$|motori$|tracce$|non_disp$|vuoto$|traccia_n$|cerca$)/;
    const unused = Object.keys(IT).filter(k => !composed.test(k) && !all.includes("'" + base(k) + "'"));
    assert.deepEqual(unused, [], 'chiavi in it.json che nessuno usa');
});

test('nessun testo italiano rimasto nel codice (lettere accentate nelle stringhe JS e nei template)', () => {
    const offenders = [];
    for (const f of jsFiles) {
        const src = code(read('static/js/' + f));
        for (const m of src.matchAll(/'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"|`((?:[^`\\]|\\.)*)`/g)) {
            const t = m[1] || m[2] || m[3] || '';
            if (/[àèéìòùÀÈÉ]/.test(t) && /\s/.test(t)) offenders.push(f + ': ' + t.slice(0, 80));
        }
    }
    const tpls = ['templates/index.html', 'templates/partials/live.html', 'templates/partials/band.html', 'templates/partials/studio.html',
        'templates/partials/editor.html', 'templates/partials/settings.html'];
    for (const f of tpls) {
        const html = read(f).replace(/\{#[\s\S]*?#\}/g, '').replace(/<!--[\s\S]*?-->/g, '').replace(/\{\{[\s\S]*?\}\}/g, '');
        for (const m of html.matchAll(/>([^<>{}]*[àèéìòùÀÈÉ][^<>{}]*)</g)) offenders.push(f + ': ' + m[1].trim().slice(0, 80));
        for (const m of html.matchAll(/\b(?:title|aria-label|placeholder|alt)="([^"]*[àèéìòùÀÈÉ][^"]*)"/g)) offenders.push(f + ': ' + m[1].slice(0, 80));
    }
    assert.deepEqual(offenders, [], 'testi italiani nel codice: spostali in static/lang/it.json e en.json');
});

test('i template non hanno testi scritti a mano fuori da {{ t() }}', () => {
    // Testo visibile tra i tag con almeno 3 lettere consecutive: deve essere un'espressione Jinja.
    const tpls = ['templates/index.html', 'templates/partials/live.html', 'templates/partials/band.html', 'templates/partials/studio.html',
        'templates/partials/editor.html', 'templates/partials/settings.html'];
    const offenders = [];
    for (const f of tpls) {
        const html = read(f).replace(/\{#[\s\S]*?#\}/g, '').replace(/<!--[\s\S]*?-->/g, '').replace(/\{%[\s\S]*?%\}/g, '')
            .replace(/<(script|style)\b[\s\S]*?<\/\1>/g, '').replace(/\{\{[\s\S]*?\}\}/g, '');
        for (const m of html.matchAll(/>([^<>]*[A-Za-z]{3}[^<>]*)</g)) offenders.push(f + ': ' + m[1].trim().slice(0, 60));
        for (const m of html.matchAll(/\b(?:title|aria-label|placeholder|alt)="([^"]*[A-Za-z]{3}[^"]*)"/g)) offenders.push(f + ': ' + m[1].slice(0, 60));
    }
    assert.deepEqual(offenders, []);
});

test('index.html: lingua dal server, /lang.js e i18n.js prima di ogni altro script dell\'applicazione', () => {
    const html = read('templates/index.html');
    assert.match(html, /<html lang="\{\{ lang \}\}">/);
    const lang = html.indexOf('/lang.js');
    const lib = html.indexOf('/static/js/i18n.js');
    const units = html.indexOf('/static/js/units.js');
    assert.ok(lang > 0 && lib > lang && units > lib, 'ordine: lang.js, i18n.js, units.js');
    assert.ok(lang < html.indexOf('socket.io.min.js') + 200);
});

test('nomi dei preset di Mug-73: tradotti solo in inglese, solo in visualizzazione', () => {
    i18n.use('it');
    assert.equal(i18n.mugName('Sub oceano'), 'Sub oceano');
    assert.equal(i18n.mugCategory('Bassi/Profondi'), 'Bassi/Profondi');
    i18n.use('en');
    assert.equal(i18n.mugName('Sub oceano'), 'Ocean Sub');
    assert.equal(i18n.mugName('Il mio preset'), 'Il mio preset');             // non e' di fabbrica: resta com'e'
    assert.equal(i18n.mugCategory('Bassi/Profondi'), 'Bass/Deep');
    assert.equal(i18n.mugCategory('Bassi'), 'Bass');
    assert.equal(i18n.mugCategory('I miei/Bassi'), 'Mine/Bass');
    assert.equal(i18n.mugCategory(''), '');
    assert.equal(i18n.mugName(undefined), undefined);
    assert.equal(i18n.mugName('toString'), 'toString');                         // niente chiavi ereditate dall'oggetto
    i18n.use('it');
});

test('part_panel: titolo del suono e gruppi di Mug-73 seguono la lingua (nome salvato sempre italiano)', () => {
    const pp = require(path.join(WEB, 'static', 'js', 'part_panel.js'));
    const part = { part_id: 2, destination: { kind: 'external', device_alias: 'mug73', channel: 2 },
        sound: { bank_msb: 0, bank_lsb: 0, program: 1, name: 'Sub oceano' } };
    i18n.use('it');
    assert.equal(pp.soundTitle(part).name, 'Sub oceano');
    assert.equal(pp.soundTitle({ part_id: 2, destination: part.destination, sound: { program: null } }).name, IT['part_panel.nessun_preset_scelto']);
    i18n.use('en');
    assert.equal(pp.soundTitle(part).name, 'Ocean Sub');
    assert.equal(part.sound.name, 'Sub oceano');                                  // il dato non cambia
    assert.equal(pp.soundTitle({ part_id: 2, destination: part.destination, sound: { program: null } }).name, EN['part_panel.nessun_preset_scelto']);
    i18n.use('it');
});
