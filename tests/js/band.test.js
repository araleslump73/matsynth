'use strict';
// Test unitari di band.js (parte pura). Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const band = require('../../home/matteo/matsynth_web/static/js/band.js');

test('tap: media degli ultimi tocchi, ricomincia dopo una pausa', () => {
    let r = band.tap([], 0);
    assert.equal(r.bpm, null);
    r = band.tap(r.taps, 500);
    assert.equal(r.bpm, 120);
    r = band.tap(r.taps, 1000);
    r = band.tap(r.taps, 1600);                          // intervalli 500 500 600
    assert.equal(r.bpm, Math.round(60000 / (1600 / 3)));
    r = band.tap(r.taps, 5000);                          // pausa lunga: si riparte
    assert.equal(r.bpm, null);
    assert.deepEqual(r.taps, [5000]);
});

test('tap e BPM restano nei limiti', () => {
    assert.equal(band.clampBpm(10), band.BPM_MIN);
    assert.equal(band.clampBpm(999), band.BPM_MAX);
    assert.equal(band.clampBpm('abc'), null);
    const r = band.tap([0], 100);                        // 600 BPM
    assert.equal(r.bpm, band.BPM_MAX);
});

test('battito animato dalla pagina e movimento della battuta', () => {
    assert.equal(band.beatNow(null, 120, 100), null);
    assert.equal(band.beatNow(2, 120, 1000), 4);         // 1 s a 120 = 2 quarti
    const pulses = [0, 1, 2, 3];
    assert.equal(band.pulseIndex(0, 4, pulses), 0);
    assert.equal(band.pulseIndex(2.99, 4, pulses), 2);
    assert.equal(band.pulseIndex(5.2, 4, pulses), 1);    // seconda battuta
    assert.equal(band.pulseIndex(null, 4, pulses), -1);
    // 7/8 a gruppi 2+2+3: movimenti a 0, 1, 2 quarti, battuta di 3,5
    assert.equal(band.pulseIndex(3.0, 3.5, [0, 1, 2]), 2);
    assert.equal(band.pulseIndex(3.6, 3.5, [0, 1, 2]), 0);
});

test('accordo: radice grande, resto piccolo', () => {
    assert.deepEqual(band.splitChord('Bbmaj7/F'), { root: 'Bb', rest: 'maj7/F' });
    assert.deepEqual(band.splitChord('F#m'), { root: 'F#', rest: 'm' });
    assert.deepEqual(band.splitChord(''), { root: '', rest: '' });
});

test('metri accettati: 7/8 a gruppi 2+2+3, ricerca per id e per num/den', () => {
    assert.deepEqual(band.METROS.map(m => m.id), ['4/4', '3/4', '6/8', '7/8', '5/4', '12/8']);
    assert.deepEqual(band.metroById('7/8').groups, [2, 2, 3]);
    assert.equal(band.metroById('9/9').id, '4/4');       // sconosciuto: 4/4
    assert.equal(band.metroId(12, 8), '12/8');
    assert.equal(band.metroId(11, 8), null);
});

test('scelte salvate: valori non validi tornano ai predefiniti', () => {
    const d = band.cleanPrefs(null);
    assert.deepEqual(d, { style: 'rock', bass_style: 'root', instrument: null, listen: 0.5,
        auto_stop: false, follow_stops: false, answer: false, answer_copy: 0.5, answer_mode: 'pause', answer_every: 2, record: false,
        drum_mode: 'follow', start: 'chord', answer_len: 0, sounds: { answer: null, inst: null, bass: null }, volumes: {}, drums: {} });
    const p = band.cleanPrefs({ bpm: 999, metro: '7/8', style: 'prog', bass_style: 'xx', instrument: 'piano', listen: 3, answer: 1, answer_copy: 'a' });
    assert.ok(!('bpm' in p) && !('metro' in p));       // tempo e metro sono della barra di trasporto
    assert.equal(p.bass_style, 'root');
    assert.equal(p.instrument, 'piano');
    assert.equal(p.listen, 1);
    assert.equal(p.answer, true);
    assert.equal(p.answer_copy, 0.5);
    assert.equal(band.cleanPrefs({ instrument: 'organ' }).instrument, null);
    assert.equal(band.cleanPrefs({ drum_mode: 'own' }).drum_mode, 'own');
    assert.equal(band.cleanPrefs({ drum_mode: 'boh' }).drum_mode, 'follow');
    assert.equal(band.cleanPrefs({}).drum_mode, 'follow');
    assert.ok(band.BASS_STYLES.includes('walking') && band.BASS_STYLES.length === 8 && band.BASS_STYLES.includes('phrase'));
});

test('chitarra fra gli strumenti: scelta, salvata e mandata', () => {
    assert.deepEqual(band.INSTRUMENTS.map(i => i[0]), [null, 'pad', 'piano', 'guitar']);
    assert.equal(band.INSTRUMENTS[3][1], 'band.strum_guitar');
    assert.equal(band.cleanPrefs({ instrument: 'guitar' }).instrument, 'guitar');
    assert.equal(band.cleanPrefs({ instrument: 'Guitar' }).instrument, null);
    assert.equal(band.startBody(band.cleanPrefs({ instrument: 'guitar' })).instrument, 'guitar');
    for (const lang of ['it', 'en']) {
        const d = JSON.parse(require('fs').readFileSync(require('path').join(__dirname, '../../home/matteo/matsynth_web/static/lang/' + lang + '.json'), 'utf8'));
        for (const k of ['band.strum_guitar', 'band.snd_guitar_steel', 'band.snd_guitar_clean']) assert.ok(d[k], lang + ' ' + k);
    }
});

test('corpo di accensione: tutte le scelte, senza tempo ne metro', () => {
    const b = band.startBody(band.cleanPrefs({ bpm: 80, style: 'prog', metro: '7/8', bass_style: 'funk', instrument: 'pad',
        listen: 0.7, auto_stop: true, answer: true, answer_copy: 0.3, answer_mode: 'free', answer_every: 4, record: true, drum_mode: 'own' }));
    assert.deepEqual(b, { on: true, style: 'prog', listen: 0.7,
        auto_stop: true, follow_stops: false, bass_style: 'funk', instrument: 'pad', answer: true, answer_copy: 0.3, answer_mode: 'free', answer_every: 4, record: true, drum_mode: 'own', start: 'chord', answer_len: 0 });
    assert.equal(band.startBody(band.cleanPrefs({})).drum_mode, 'follow');
});

test('pad: corrente, in arrivo (solo se diversa dalla corrente), spento', () => {
    assert.equal(band.padState('verse', 'verse', null), 'current');
    assert.equal(band.padState('chorus', 'verse', 'chorus'), 'pending');
    assert.equal(band.padState('verse', 'verse', 'chorus'), 'current');
    assert.equal(band.padState('fill', 'verse', 'chorus'), '');
    assert.equal(band.padState('intro', null, null), '');
    assert.deepEqual(band.SECTIONS, ['intro', 'verse', 'chorus', 'fill', 'ending']);
});

test('etichetta del MIDI learn: CC o nota col canale da 1, vuota se non assegnato', () => {
    assert.equal(band.learnText(null), '');
    assert.equal(band.learnText({ type: 'cc', channel: 0, number: 22 }), 'CC 22 · ch 1');
    assert.equal(band.learnText({ type: 'note', channel: 9, number: 36 }), 'Nota 36 · ch 10');
});

test('stile basso: Fraseggio (phrase) accettato e salvato, uno sconosciuto torna a root', () => {
    assert.equal(band.cleanPrefs({ bass_style: 'phrase' }).bass_style, 'phrase');
    assert.equal(band.cleanPrefs({ bass_style: 'boh' }).bass_style, 'root');
    assert.equal(band.startBody(band.cleanPrefs({ bass_style: 'phrase' })).bass_style, 'phrase');
    assert.ok(band.BASS_STYLES.every(id => band.BASS_KEYS[id]));
});

test('suoni: spec valide, chiave stabile, predefinito = null', () => {
    assert.deepEqual(band.cleanSpec({ kind: 'gm', bank: 0, program: 40, extra: 1 }), { kind: 'gm', bank: 0, program: 40 });
    assert.deepEqual(band.cleanSpec({ kind: 'track', track: 3 }), { kind: 'track', track: 3 });
    assert.deepEqual(band.cleanSpec({ kind: 'engine', alias: 'dx7' }), { kind: 'engine', alias: 'dx7' });
    assert.equal(band.cleanSpec({ kind: 'engine', alias: '' }), null);
    assert.equal(band.cleanSpec({ kind: 'track', track: -1 }), null);
    assert.equal(band.cleanSpec({ kind: 'boh' }), null);
    assert.equal(band.specKey(null), '');
    assert.equal(band.specKey({ kind: 'gm', bank: 128, program: 5 }), 'gm:128:5');
    assert.deepEqual(band.cleanSounds({ bass: { kind: 'gm', bank: 0, program: 33 }, x: 1 }), { answer: null, inst: null, bass: { kind: 'gm', bank: 0, program: 33 } });
    // l'accensione porta i suoni solo se ne ho scelti
    assert.equal('sounds' in band.startBody(band.cleanPrefs({})), false);
    const b = band.startBody(band.cleanPrefs({ sounds: { answer: { kind: 'engine', alias: 'epiano' } } }));
    assert.deepEqual(b.sounds.answer, { kind: 'engine', alias: 'epiano' });
});

test('suoni: modello della lista da /api/band/sounds, tollerante e ricercabile', () => {
    const data = {
        presets: { answer: [{ id: 'sax', kind: 'gm', bank: 0, program: 65, label_key: 'band.snd_sax' }, { id: 'zzz', kind: 'gm', bank: 0, program: 1 }], bass: [] },
        soundfont: [{ bank: 0, program: 0, name: 'Grand Piano' }, { bank: 8, program: 4, name: 'Detuned EP' }, { program: 'x' }],
        engines: ['dx7', { alias: 'epiano', label: 'Piano elettrico' }, { nope: 1 }],
        tracks: [{ track: 0, name: 'Tastiera' }, { track: 2 }]
    };
    const m = band.soundModel(data, 'answer');
    assert.equal(m.rec.length, 2);
    assert.equal(m.rec[0].spec.program, 65);
    assert.equal(m.rec[1].label, 'zzz');                    // senza traduzione: id grezzo
    assert.deepEqual(m.sf.map(e => e.label), ['Grand Piano', 'Detuned EP']);
    assert.deepEqual(m.eng.map(e => e.spec.alias), ['dx7', 'epiano']);
    assert.deepEqual(m.trk.map(e => e.spec.track), [0, 2]);
    assert.equal(band.soundModel(data, 'bass').rec.length, 0);
    assert.deepEqual(band.soundModel(null, 'inst'), { rec: [], sf: [], eng: [], trk: [] });
    assert.deepEqual(band.filterSounds(m.sf, 'ep detuned').map(e => e.label), ['Detuned EP']);
    assert.equal(band.filterSounds(m.sf, '').length, 2);
    assert.deepEqual(band.filterSounds(m.sf, '8:4').map(e => e.label), ['Detuned EP']);
});

test('suoni: etichetta sul pulsante (Pi, voce nota, descrizione)', () => {
    const m = band.soundModel({ presets: { answer: [{ id: 'sax', kind: 'gm', bank: 0, program: 65 }] } }, 'answer');
    const sax = { kind: 'gm', bank: 0, program: 65 };
    assert.equal(band.soundLabel('answer', { answer: null }, {}, m), 'Predefinito');
    assert.equal(band.soundLabel('answer', { answer: sax }, { answer: 'Sax contralto' }, m), 'Sax contralto');
    assert.equal(band.soundLabel('answer', { answer: sax }, {}, m), 'Sax contralto');
    assert.equal(band.soundLabel('bass', { bass: { kind: 'engine', alias: 'solina' } }, {}, null), 'solina');
    assert.equal(band.soundLabel('bass', { bass: { kind: 'gm', bank: 1, program: 2 } }, null, null), 'GM 1:2');
});

test('schede: ordine salvato vecchio (senza band) la mette dopo Suona; ordine nuovo si rispetta', () => {
    const fs = require('fs'), path = require('path');
    const src = fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/static/js/shell.js'), 'utf8');
    const m = /function mergeNavOrder\([\s\S]*?\n    }\n/.exec(src);
    assert.ok(m, 'mergeNavOrder in shell.js');
    const merge = new Function(m[0] + '; return mergeNavOrder;')();
    const D = ['suona', 'band', 'patch', 'map', 'studio'];
    assert.deepEqual(merge(null, D), D);
    assert.deepEqual(merge(['suona', 'patch', 'map', 'studio'], D), D);
    assert.deepEqual(merge(['studio', 'suona', 'map', 'patch'], D), ['studio', 'suona', 'band', 'map', 'patch']);
    assert.deepEqual(merge(['map', 'studio', 'patch'], D), ['suona', 'band', 'map', 'studio', 'patch']);
    assert.deepEqual(merge(['patch', 'band', 'zzz', 'band', 'suona', 'map', 'studio'], D), ['patch', 'band', 'suona', 'map', 'studio']);
    assert.ok(D.every(id => src.includes("'" + id + "'")));
    assert.match(src, /NAV_DEFAULT = \['suona', 'band'/);
});

test('partenza e lunghezza della risposta: predefiniti e valori validi', () => {
    const d = band.cleanPrefs({});
    assert.equal(d.start, 'chord');
    assert.equal(d.answer_len, 0);
    assert.equal(band.cleanPrefs({ start: 'count', answer_len: 4 }).start, 'count');
    assert.equal(band.cleanPrefs({ start: 'x', answer_len: 3 }).start, 'chord');
    assert.equal(band.cleanPrefs({ answer_len: 3 }).answer_len, 0);
    const b = band.startBody(band.cleanPrefs({ start: 'count', answer_len: 8 }));
    assert.equal(b.start, 'count');
    assert.equal(b.answer_len, 8);
    assert.deepEqual(band.START_MODES, ['chord', 'count']);
    assert.deepEqual(band.ANSWER_LENS, [0, 2, 4, 8]);
});

test('rullo: lista vuota o sporca non rompe, al massimo 16 note', () => {
    assert.deepEqual(band.rollModel(undefined), { rects: [], key: '' });
    assert.deepEqual(band.rollModel([]).rects, []);
    assert.equal(band.rollModel([[60], 'x', null, [NaN, 1], [60, null]]).rects.length, 0);
    const many = Array.from({ length: 25 }, (_, i) => [60 + (i % 7), i * 0.5]);
    const m = band.rollModel(many);
    assert.equal(m.rects.length, band.ROLL_MAX);
    assert.equal(band.cleanAnswerNotes(many)[0][1], 9 * 0.5);     // restano le ultime
    assert.equal(m.rects[15].last, true);
});

test('rullo: posizioni normalizzate, acuto in alto, cronologico a destra', () => {
    const m = band.rollModel([[60, 8], [64, 8.5], [72, 9], [67, 10]]);
    m.rects.forEach(r => {
        assert.ok(r.x >= 0 && r.x <= 1 && r.y >= 0 && r.y + r.h <= 1.0001 && r.w > 0 && r.h > 0);
    });
    assert.equal(m.rects[0].x, 0);
    assert.ok(m.rects[3].x > m.rects[2].x && m.rects[2].x > m.rects[1].x);
    assert.ok(m.rects[2].y < m.rects[0].y);                       // 72 piu' in alto di 60
});

test('rullo: la chiave cambia solo se cambia la lista', () => {
    const a = [[60, 1], [62, 2]];
    assert.equal(band.rollModel(a).key, band.rollModel([[60, 1], [62, 2]]).key);
    assert.notEqual(band.rollModel(a).key, band.rollModel([[60, 1], [62, 2.5]]).key);
    assert.equal(band.rollModel([]).key, '');
});

test('volumi: solo le tre parti, 0-127, viaggiano con l\'accensione', () => {
    assert.deepEqual(band.cleanVolumes({ bass: 60.4, inst: 300, answer: 'x', drums: 5 }), { bass: 60, inst: 127 });
    assert.deepEqual(band.cleanVolumes(null), {});
    assert.equal(band.startBody(band.cleanPrefs({})).volumes, undefined);
    assert.deepEqual(band.startBody(band.cleanPrefs({ volumes: { bass: 60 } })).volumes, { bass: 60 });
});

test('batterista: scelte pulite, mandate all accensione solo se ci sono', () => {
    const raw = { complexity: 0.8, fill: 2, ghosts: 'x', drummer: 'anna', pace: 'half', style: 'jazz', follow: 'none', kit: { toms: false, boh: true } };
    const clean = { complexity: 0.8, drummer: 'anna', pace: 'half', kit: { toms: false } };
    assert.deepEqual(band.cleanPrefs({ drums: raw }).drums, clean);
    assert.deepEqual(band.cleanDrums({ drummer: 'ringo', pace: 'x', kit: {} }), {});
    assert.deepEqual(band.startBody(band.cleanPrefs({ drums: raw })).drums, clean);
    assert.ok(!('drums' in band.startBody(band.cleanPrefs({}))));
});

test('batterista: modifiche accodate e unite senza perderne, null = valore di base', () => {
    let q = band.queueDrumPatch(null, { fill: 0.3, kit: { toms: false } });
    q = band.queueDrumPatch(q, { fill: null, ghosts: 0.5, kit: { percussion: false } });
    assert.deepEqual(q, { fill: null, ghosts: 0.5, kit: { toms: false, percussion: false } });
    assert.deepEqual(band.mergeDrums({ fill: 0.3, kit: { toms: true, hats_ride: false } }, q), { ghosts: 0.5, kit: { toms: false, hats_ride: false, percussion: false } });
    assert.deepEqual(band.mergeDrums({ fill: 0.3 }, { fill: null }, true), { fill: 0.3 });       // il valore di base lo dice il Pi
    assert.ok(band.drumsCovered({ fill: 0.3, ghosts: 0.1, kit: { toms: false } }, { fill: 0.3, kit: { toms: false } }));
    assert.ok(!band.drumsCovered({}, { fill: 0.3 }));
    assert.ok(!band.drumsCovered({ kit: { toms: true } }, { kit: { toms: false } }));
    assert.ok(band.drumsCovered({ fill: 0.3 }, {}));
});
