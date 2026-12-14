'use strict';
// fx_pedals.js: tabella dei tipi, formati in unita' vere e visualizzazioni SVG dei pedali da chitarra.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const P = require('../../home/matteo/matsynth_web/static/js/fx_pedals.js');
const WEB = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web');
const t = (k) => k;

test('chiavi delle manopole = parametri di fx_types.py, nello stesso ordine di matfx', () => {
    const src = fs.readFileSync(path.join(WEB, 'fx_types.py'), 'utf8');
    for (const type of P.PEDALS) {
        const m = src.match(new RegExp("'" + type + "':\\s*\\{'params': \\(([^}]*?)\\),\\s*'send'"));
        assert.ok(m, 'tipo ' + type + ' non trovato in fx_types.py');
        const py = [...m[1].matchAll(/\('(\w+)',/g)].map(x => x[1]);
        const js = P.PARAMS[type].map(d => d.key).sort();
        assert.deepEqual(js, py.slice().sort(), type);
    }
});

test('send ammessi come in fx_types.py e tutti i tipi hanno colore e icona', () => {
    const src = fs.readFileSync(path.join(WEB, 'fx_types.py'), 'utf8');
    for (const type of P.ORDER) {
        const m = src.match(new RegExp("'" + type + "':[^\\n]*?(?:\\n[^\\n]*?)*?'send': (True|False)"));
        assert.equal(P.sendOk(type), m[1] === 'True', type);
        assert.match(P.color(type), /^#[0-9a-f]{6}$/);
        assert.ok(P.icon(type).startsWith('fa-'));
    }
    assert.equal(P.isPedal('eq'), false);
    assert.equal(P.isPedal('rev'), false);
    assert.equal(P.isPedal('delay'), true);
});

test('formati in unita\' vere (stesse formule dei DSP in C)', () => {
    const f = (type, key, v) => P.PARAMS[type].find(d => d.key === key).fmt(v);
    assert.equal(f('comp', 'thresh', 0), '-50 dB');
    assert.equal(f('comp', 'thresh', 50), '-25 dB');
    assert.equal(f('comp', 'ratio', 0), '1:1');
    assert.equal(f('comp', 'ratio', 100), '20:1');
    assert.equal(f('comp', 'attack', 0), '1 ms');
    assert.equal(f('comp', 'release', 100), '800 ms');
    assert.equal(f('comp', 'makeup', 100), '+24 dB');
    assert.equal(f('delay', 'time', 0), '20 ms');
    assert.equal(f('delay', 'time', 100), '1.5 s');
    assert.equal(f('delay', 'time', 50), '390 ms');
    assert.equal(f('delay', 'feedback', 100), '92%');
    assert.equal(f('delay', 'tone', 0), '1.5 kHz');
    assert.equal(f('delay', 'tone', 100), '12 kHz');
    assert.equal(f('drive', 'tone', 0), '1.2 kHz');
    assert.equal(f('chorus', 'rate', 0), '0.1 Hz');
    assert.equal(f('chorus', 'rate', 100), '5 Hz');
    assert.equal(f('chorus', 'depth', 100), '±3.5 ms');
    assert.equal(f('phaser', 'feedback', 100), '85%');
    assert.equal(f('trem', 'rate', 0), '0.5 Hz');
    assert.equal(f('trem', 'rate', 100), '12 Hz');
    assert.equal(f('cab', 'low', 50), '0 dB');
    assert.equal(f('cab', 'presence', 100), '+6 dB');
    assert.equal(f('cab', 'low', 0), '-6 dB');
});

test('le scelte coprono 0..100 e hanno testi; il drive sceglie il tipo piu\' vicino', () => {
    for (const type of P.PEDALS) {
        for (const d of P.PARAMS[type]) {
            assert.ok(d.label.startsWith('fxp.'), d.key);
            if (d.choice) {
                assert.ok(d.choice.length >= 2);
                assert.equal(d.choice[0][0], 0);
                assert.equal(d.choice[d.choice.length - 1][0], 100);
                d.choice.forEach(c => assert.match(c[1], /^fxp\./));
            } else assert.equal(typeof d.fmt(50), 'string');
        }
    }
    assert.deepEqual([0, 20, 50, 80, 100].map(v => P.driveType(v)), [0, 0, 1, 2, 2]);
});

test('risposta della cassa come in C: bassi tagliati, picco di presenza, alti che crollano', () => {
    const db = P.cabResponse({ model: 0, low: 0.5, presence: 0.5 }, [50, 100, 1000, 2500, 8000, 12000]);
    assert.ok(db[0] < db[2] - 6, '50 Hz tagliati');
    assert.ok(db[3] > db[2] + 1.5, 'presenza');
    assert.ok(db[4] < db[3] - 8 && db[5] < db[4], 'alti');
    const hi = P.cabResponse({ model: 0, low: 0.5, presence: 1 }, [4500])[0], mid = P.cabResponse({ model: 0, low: 0.5, presence: 0 }, [4500])[0];
    assert.ok(hi - mid > 6, 'la manopola presenza muove 4,5 kHz');
});

test('ogni visualizzazione e\' un SVG valido, senza NaN, anche con parametri mancanti o estremi', () => {
    const extreme = [{}, null, { time: 1, feedback: 1, mix: 1, pingpong: 1, rate: 1, depth: 1, gain: 1, type: 1, model: 1, thresh: 0, ratio: 1 },
        { time: 0, feedback: 0, mix: 0, rate: 0, depth: 0, gain: 0, type: 0, model: 0, thresh: 1, ratio: 0, shape: 1, stages: 1, voices: 1, low: 0, presence: 1 }];
    for (const type of P.PEDALS) {
        for (const p of extreme) {
            const svg = P.viz(type, p);
            assert.match(svg, /^<svg class="fxv" viewBox="0 0 200 56"/, type);
            assert.ok(svg.endsWith('</svg>'));
            assert.ok(!/NaN|undefined|Infinity/.test(svg), type + ': ' + (svg.match(/.{20}(NaN|undefined|Infinity).{20}/) || [''])[0]);
        }
    }
    assert.equal(P.viz('eq', {}), '');
    assert.equal(P.viz('rev', {}), '');
});

test('animazioni: la durata segue la velocita\' vera dell\'LFO, con limiti', () => {
    const dur = (svg) => parseFloat(svg.match(/--dur:([\d.]+)s/)[1]);
    assert.ok(dur(P.viz('chorus', { rate: 0 })) <= 8);               // 0,1 Hz: 10 s, limitato a 8
    assert.ok(dur(P.viz('chorus', { rate: 1 })) >= 0.5);             // 5 Hz: 0,2 s, limitato a 0,5
    assert.ok(dur(P.viz('chorus', { rate: 0.2 })) > dur(P.viz('chorus', { rate: 0.8 })));
    assert.ok(dur(P.viz('trem', { rate: 0.1 })) > dur(P.viz('trem', { rate: 0.9 })));
    assert.match(P.viz('trem', { depth: 1 }), /--lo:0/);
    assert.match(P.viz('trem', { shape: 1 }), /is-hard/);
    assert.ok(!/is-hard/.test(P.viz('trem', { shape: 0 })));
});

test('delay: le ripetizioni seguono tempo e feedback; il ping-pong alterna sopra e sotto l\'asse', () => {
    const bars = (p) => (P.viz('delay', p).match(/class="fxv-echo/g) || []).length;
    assert.ok(bars({ time: 0.2, feedback: 0.8, mix: 0.6 }) > bars({ time: 0.2, feedback: 0.1, mix: 0.6 }));
    assert.ok(bars({ time: 0.9, feedback: 0.8, mix: 0.6 }) < bars({ time: 0.1, feedback: 0.8, mix: 0.6 }));
    const ys = [...P.viz('delay', { time: 0.2, feedback: 0.8, mix: 0.6, pingpong: 1 }).matchAll(/class="fxv-echo[^"]*" x="[\d.]+" y="([\d.]+)" width="4" height="([\d.]+)"/g)];
    const below = ys.filter(m => parseFloat(m[1]) >= 28 - 0.01 && parseFloat(m[1]) <= 28.01);
    assert.ok(below.length >= 1, 'almeno una ripetizione sotto l\'asse');
});

test('nomi dei pedali e dei preset: chiavi dei testi, i tuoi restano col nome salvato', () => {
    assert.equal(P.baseName('drive', t), 'fxp.name_drive');
    assert.equal(P.presetKey('cab', 'bright'), 'fxp.p_cab_bright');
    assert.equal(P.presetKey('eq', 'bright'), null);               // eq e rev hanno i loro (fx_card.js)
    assert.equal(P.presetKey('drive', 'nonesiste'), null);
    const py = fs.readFileSync(path.join(WEB, 'fx_presets.py'), 'utf8');
    for (const type of P.PEDALS) {
        const block = py.match(new RegExp("    '" + type + "': \\[\\n([\\s\\S]*?)\\n    \\],"));
        const ids = [...block[1].matchAll(/\{'id': '(\w+)'/g)].map(m => m[1]);
        assert.ok(ids.length >= 3, type);
        ids.forEach(id => assert.ok(P.presetKey(type, id), 'manca il nome del preset ' + type + ':' + id));
    }
});
