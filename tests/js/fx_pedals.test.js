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
    assert.equal(f('drive', 'mid', 0), '-8 dB');
    assert.equal(f('drive', 'mid', 100), '+8 dB');
    assert.equal(f('amp', 'bass', 100), '+12 dB');
    assert.equal(f('amp', 'treble', 0), '-12 dB');
    assert.equal(f('amp', 'presence', 100), '+8 dB');
    assert.equal(P.F.driveBass(50, 0), 400);
    assert.equal(Math.round(P.F.driveBass(100, 4)), 168);          // fuzz 60 Hz * 2,8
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
    assert.deepEqual([0, 20, 50, 80, 100].map(v => P.driveType(v)), [0, 1, 2, 3, 4]);
    assert.deepEqual([10, 40, 60, 90].map(v => P.driveType(v)), [0, 2, 2, 4]);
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
    const extreme = [{}, null, { time: 1, feedback: 1, mix: 1, hold: 1, release: 1, range: 1, manual: 1, mode: 1, freq: 1, q: 1, sens: 1, blend: 0, pingpong: 1, rate: 1, depth: 1, gain: 1, type: 1, model: 1, thresh: 0, ratio: 1 },
        { time: 0, feedback: 0, mix: 0, rate: 0, depth: 0, gain: 0, type: 0, model: 0, thresh: 1, ratio: 0, shape: 1, stages: 1, voices: 1, low: 0, presence: 1 }];
    for (const type of P.PEDALS) {
        for (const p of extreme) {
            const svg = P.viz(type, p);
            assert.match(svg, /^<svg class="fxv" viewBox="0 0 200 56"/, type);
            assert.ok(svg.endsWith('</svg>'));
            assert.ok(!/NaN|undefined|Infinity/.test(svg), type + ': ' + (svg.match(/.{20}(NaN|undefined|Infinity).{20}/) || [''])[0]);
        }
    }
    assert.match(P.viz('eq', {}), /^<svg class="fxv"/);                  // l'eq e' il multibanda: ha la sua curva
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

test('drive a 6 comandi, amp a 8 e peq fuori dai pedali', () => {
    assert.equal(P.PARAMS.drive.length, 6);
    assert.equal(P.PARAMS.drive[0].choice.length, 5);
    assert.deepEqual(P.PARAMS.drive[0].choice.map(c => c[0]), [0, 25, 50, 75, 100]);
    assert.equal(P.PARAMS.amp.length, 8);
    assert.equal(P.isPedal('peq'), false);
    assert.ok(P.ORDER.includes('eq') && !P.ORDER.includes('peq'));       // peq e' solo un sinonimo storico di eq
    assert.equal(P.isPedal('eq'), false);
    assert.equal(P.PEDALS.includes('peq'), false);
    assert.ok(P.viz('peq', {}).includes('<svg'));
});

test('viz amp: tre valvole, la cassa compare solo con cab > 0', () => {
    const v = (p) => P.viz('amp', p);
    assert.equal((v({}).match(/class="fxv-tube-glass"/g) || []).length, 3);
    assert.ok(!/fxv-cone/.test(v({ cab: 0 })));
    assert.ok(/fxv-cone/.test(v({ cab: 0.75 })));
    const gi = (p) => parseFloat(v(p).match(/--gi:([\d.]+)/)[1]);
    assert.ok(gi({ gain: 0.9, voice: 1 }) > gi({ gain: 0.1, voice: 0 }));
});

test('peq: miniatura = curva vera (piatta con i predefiniti, mossa con una campana)', () => {
    const C = require('../../home/matteo/matsynth_web/static/js/peq_curve.js');
    const flat = P.viz('peq', C.toParams(C.defaults()));
    assert.match(flat, /^<svg class="fxv"/);
    const p = C.toParams(C.defaults());
    p.b2_gain = C.vOfGain(9);
    const bump = P.viz('peq', p);
    assert.notEqual(bump, flat);
    assert.match(bump, /fxv-line/);
});

test('gate, flanger e wah: unita\' vere come in gate.h, flanger.h, wah.h', () => {
    const f = (type, key, v) => P.PARAMS[type].find(d => d.key === key).fmt(v);
    assert.equal(f('gate', 'thresh', 0), '-80 dB');
    assert.equal(f('gate', 'thresh', 100), '-20 dB');
    assert.equal(f('gate', 'attack', 0), '0.1 ms');
    assert.equal(f('gate', 'attack', 100), '20 ms');
    assert.equal(f('gate', 'hold', 50), '150 ms');
    assert.equal(f('gate', 'release', 0), '5 ms');
    assert.equal(f('gate', 'release', 100), '800 ms');
    assert.equal(f('gate', 'range', 0), '0 dB');
    assert.equal(f('gate', 'range', 100), '-80 dB');
    assert.equal(f('flanger', 'rate', 0), '0.05 Hz');
    assert.equal(f('flanger', 'rate', 100), '5 Hz');
    assert.equal(f('flanger', 'feedback', 0), '-90%');
    assert.equal(f('flanger', 'feedback', 50), '0%');
    assert.equal(f('flanger', 'feedback', 100), '+90%');
    assert.equal(f('flanger', 'manual', 0), '0.3 ms');
    assert.equal(f('flanger', 'manual', 100), '5 ms');
    assert.equal(f('wah', 'q', 0), '1');
    assert.equal(f('comp', 'blend', 45), '45%');
    assert.equal(P.PARAMS.comp.length, 6);
    // la frequenza del wah dipende dal modo (pedale / LFO / inviluppo)
    assert.equal(P.wahFreqText(0, 0), '350 Hz');
    assert.equal(P.wahFreqText(100, 0), '2.2 kHz');
    assert.equal(P.wahFreqText(0, 50), '0.2 Hz');
    assert.equal(P.wahFreqText(100, 50), '6 Hz');
    assert.equal(P.wahFreqText(0, 100), '200 Hz');
    assert.equal(P.wahFreqText(100, 100), '1.2 kHz');
    assert.deepEqual([0, 20, 50, 70, 100].map(v => P.F.wahMode(v)), [0, 0, 1, 1, 2]);
});

test('viz gate: la soglia e il range cambiano il disegno; flanger e wah animati dalla velocita\' vera', () => {
    const g1 = P.viz('gate', { thresh: 0.2, range: 1 }), g2 = P.viz('gate', { thresh: 0.8, range: 1 });
    assert.notEqual(g1, g2);
    assert.match(g1, /fxv-door-t/);
    assert.notEqual(P.viz('gate', { thresh: 0.5, range: 0 }), P.viz('gate', { thresh: 0.5, range: 1 }));
    const dur = (svg) => parseFloat(svg.match(/--dur:([\d.]+)s/)[1]);
    assert.ok(dur(P.viz('flanger', { rate: 0.1 })) > dur(P.viz('flanger', { rate: 0.9 })));
    assert.notEqual(P.viz('flanger', { feedback: 0.1 }), P.viz('flanger', { feedback: 0.9 }));
    assert.match(P.viz('wah', { mode: 0 }), /fxv-treadle/);
    assert.ok(!/fxv-treadle/.test(P.viz('wah', { mode: 1 })));
    assert.match(P.viz('wah', { mode: 0.5 }), /fxv-wah-lfo/);
    assert.match(P.viz('wah', { mode: 1 }), /fxv-wah-env/);
    assert.ok(dur(P.viz('wah', { mode: 0.5, freq: 0 })) > dur(P.viz('wah', { mode: 0.5, freq: 1 })));
    // compressore in parallelo: la curva sale rispetto al tutto compresso
    assert.notEqual(P.viz('comp', { blend: 0.45 }), P.viz('comp', { blend: 1 }));
});

test('delay agganciato al tempo: stesse formule di fx_types.py', () => {
    assert.equal(P.syncMs('1/4', 120), 500);
    assert.equal(P.syncMs('1/8.', 120), 375);
    assert.equal(P.syncMs('1/4', 30), 1500);                       // limite del delay
    assert.equal(P.syncMs('free', 120), null);
    assert.equal(P.syncMs('1/4', 0), null);
    assert.ok(Math.abs(20 + 1480 * Math.pow(P.syncTime('1/8', 100), 2) - 300) < 0.01);
    const opt = P.INST_OPTS.delay[0];
    assert.equal(opt.key, 'sync');
    assert.deepEqual(opt.choice.map(c => c[0]), ['free', '1/4', '1/8.', '1/8', '1/8t', '1/16']);
    assert.equal(P.PARAMS.delay.some(d => d.key === 'sync'), false);   // non e' una manopola: non va a matfx
});
