'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const GT = require('../../home/matteo/matsynth_web/static/js/guitar_panel.js');

// comandi di guitar_params.py: letti dal sorgente Python, cosi' pannello e server non si separano
const PY = fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/guitar_params.py'), 'utf8');
function pyControls(name) {
    const block = PY.split(name + ' = ModelParams(')[1].split('}, (')[0];
    const out = {};
    for (const m of block.matchAll(/'(\w+)':\s*\((\d+),\s*(\d+)\)/g)) out[m[1]] = +m[3];
    return out;
}
function pySteps(name) {
    const line = PY.split('\n').find((l) => l.startsWith(name + ' = '));
    const out = {};
    for (const m of line.matchAll(/'?(\w+)'?:\s*(\d+)/g)) out[m[1]] = +m[2];
    return out;
}

test('strum + LAYOUT e DEFAULTS: stessi comandi e valori iniziali di guitar_params.py', () => {
    const want = pyControls('CLASSICAL');
    const names = GT.STRUM.concat(...GT.LAYOUT.map((g) => g[1]));
    assert.equal(new Set(names).size, names.length);
    assert.deepEqual(names.slice().sort(), Object.keys(want).sort());
    assert.deepEqual(GT.DEFAULTS, want);
});

test('SEGMENTS: stessi valori dei *_STEPS di guitar_params.py', () => {
    assert.deepEqual(Object.fromEntries(GT.SEGMENTS.strum), pySteps('STRUM_STEPS'));
    assert.deepEqual(Object.fromEntries(GT.SEGMENTS.touch), pySteps('TOUCH_STEPS'));
    assert.deepEqual(Object.fromEntries(GT.SEGMENTS.bend_range), pySteps('BEND_STEPS'));
});

test('segmentOf: stesse fasce di guitard.cpp', () => {
    assert.deepEqual([0, 31, 32, 63, 64, 95, 96, 127].map((v) => GT.segmentOf('strum', v)),
        ['off', 'off', 'down', 'down', 'alternate', 'alternate', 'up', 'up']);
    assert.deepEqual([0, 42, 43, 85, 86].map((v) => GT.segmentOf('touch', v)), ['finger', 'finger', 'nail', 'nail', 'pick']);
    assert.deepEqual([0, 64, 110].map((v) => GT.segmentOf('bend_range', v)), ['2', '5', '12']);
    Object.keys(GT.SEGMENTS).forEach((k) => GT.SEGMENTS[k].forEach((o) => assert.equal(GT.segmentOf(k, o[1]), o[0], k)));
});

test('touchChoice: "Nessuno" (flat da 64, la classica di prima) prevale sulle fasce del tocco', () => {
    assert.equal(GT.touchChoice({ touch: 110, flat: 0 }), 'pick');
    assert.equal(GT.touchChoice({ touch: 110, flat: 63 }), 'pick');
    assert.equal(GT.touchChoice({ touch: 110, flat: 64 }), 'none');
    assert.equal(GT.touchChoice({ touch: 20 }), 'finger');   // stato salvato prima del comando flat
});

test('knobText: grandezze vere (durata del Mi basso come guitard.cpp)', () => {
    assert.equal(GT.knobText('decay', 0), '2,0 s');
    assert.equal(GT.knobText('decay', 127), '22,0 s');
    assert.equal(GT.knobText('strum_speed', 127), '4 ms');
    assert.equal(GT.knobText('strum_speed', 0), '160 ms');
    assert.equal(GT.knobText('strum_speed', 64), '25 ms');
    assert.ok(GT.SWITCHES.real && GT.SWITCHES.vel_touch && !GT.SWITCHES.legato && !GT.SWITCHES.harmonics);
    assert.ok(!GT.LAYOUT.some((g) => g[1].includes('legato') || g[1].includes('harmonics')));
    assert.equal(GT.DEFAULTS.real, 127);
    assert.equal(GT.knobText('body', 127), '100%');
});

test('sfKnobText: scarto dal campione, sustain 0 = originale, mandate in %', () => {
    assert.equal(GT.sfKnobText(74, 64), '0');
    assert.equal(GT.sfKnobText(74, 80), '+16');
    assert.equal(GT.sfKnobText(73, 40), '−24');
    assert.equal(GT.sfKnobText(85, 0), 'Originale');
    assert.equal(GT.sfKnobText(91, 127), '100%');
});

test('SF_GROUPS: i CC sono comandi delle parti del Pi (midi_router.CC_KEYS)', () => {
    const src = fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/midi_router.py'), 'utf8');
    const ccs = [].concat(...GT.SF_GROUPS.map((g) => g.ccs.map((c) => c[0])));
    assert.deepEqual(ccs.slice().sort((a, b) => a - b), [71, 72, 73, 74, 75, 85, 91, 93]);
    ccs.forEach((cc) => assert.ok(src.includes("'" + cc + "'"), 'CC ' + cc));
});

test('presetLabel: tradotti quelli di fabbrica, il nome per i tuoi', () => {
    assert.equal(GT.presetLabel({ id: 'dark' }), 'Nylon scuro');
    assert.equal(GT.presetLabel({ id: 'pick' }), 'Plettro');
    assert.equal(GT.presetLabel({ id: 'u:3', name: 'Mio', user: true }), 'Mio');
});

test('modelChips: nove modelli, la Classica spenta se in uso altrove o se guitard e\' spento', () => {
    const free = GT.modelChips({ current: 'nylon', takenBy: null, classicalOn: true });
    assert.equal(free.length, 9);
    assert.deepEqual(free.filter((c) => c.current).map((c) => c.id), ['nylon']);
    assert.ok(free.every((c) => c.ok));
    const busy = GT.modelChips({ current: 'nylon', takenBy: 3, classicalOn: true });
    assert.equal(busy[0].ok, false);
    assert.equal(busy[0].reason, 'in uso sulla traccia 4');
    assert.equal(GT.modelChips({ current: 'nylon', takenBy: null, classicalOn: false })[0].ok, false);
    // sulla Classica (anche se "occupata" dai dati di un'altra traccia) la scheda in uso resta toccabile
    assert.equal(GT.modelChips({ current: 'classical', takenBy: 3, classicalOn: true })[0].ok, true);
});

test('strumOrder: corde in sequenza giu\' / su, una sola senza strum', () => {
    assert.deepEqual(GT.strumOrder('down', false, 0), [0, 1, 2, 3, 4, 5]);
    assert.deepEqual(GT.strumOrder('up', false, 0), [5, 4, 3, 2, 1, 0]);
    assert.deepEqual(GT.strumOrder('alternate', true, 0), [5, 4, 3, 2, 1, 0]);
    assert.deepEqual(GT.strumOrder('off', false, 8), [2]);
});

test('fretPos: 19 tasti, il 19° al 97%, 12° a 3/4 circa, tasti sempre piu\' stretti', () => {
    assert.equal(GT.fretPos(0), 0);
    assert.equal(GT.fretPos(19), 97);
    assert.ok(GT.fretPos(12) > 72 && GT.fretPos(12) < 74);
    const gaps = [];
    for (let f = 1; f <= 19; f++) gaps.push(GT.fretPos(f) - GT.fretPos(f - 1));
    for (let i = 1; i < gaps.length; i++) assert.ok(gaps[i] < gaps[i - 1]);
});

test('fingerPos: a meta\' fra i tasti, corda a vuoto al capotasto, oltre il 19° verso il bordo', () => {
    assert.equal(GT.fingerPos(0), 0.8);
    assert.equal(GT.fingerPos(5), +((GT.fretPos(4) + GT.fretPos(5)) / 2).toFixed(2));
    assert.ok(GT.fingerPos(20) > 97 && GT.fingerPos(24) <= 99.4 && GT.fingerPos(24) > GT.fingerPos(20));
});

test('Fingers: accordo di Do, corde e tasti come una chitarra vera', () => {
    const f = new GT.Fingers();
    // C3 E3 G3 C4 E4: la piu' acuta libera che la raggiunge
    const got = [48, 52, 55, 60, 64].map((n) => f.on(n));
    assert.deepEqual(got.map((r) => [r.string, r.fret]), [[1, 3], [2, 2], [3, 0], [4, 1], [5, 0]]);   // il Do aperto
    assert.deepEqual(f.on(64), { string: got[4].string, fret: got[4].fret, note: 64 });   // stessa nota: stessa corda
    assert.equal(f.off(52), got[1].string);
    assert.equal(f.off(52), -1);
    assert.deepEqual(f.on(30), { string: 0, fret: 2, note: 42 });   // sotto il Mi basso: un'ottava sopra
    f.clear();
    assert.ok(f.held.every((h) => h === null));
});

test('Fingers: stesse corde di strings.py (sequenze a caso, confronto col Python)', (t) => {
    const cp = require('node:child_process');
    let seed = 7;
    const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
    const seq = [];
    const held = [];
    for (let i = 0; i < 400; i++) {
        if (held.length && rnd() < 0.45) seq.push(['off', held.splice(Math.floor(rnd() * held.length), 1)[0]]);
        else { const n = 40 + Math.floor(rnd() * 49); seq.push(['on', n]); if (!held.includes(n)) held.push(n); }   // il router manda gia' la nota piegata
    }
    const py = `
import json, sys
sys.path.insert(0, ${JSON.stringify(path.join(__dirname, '../../home/matteo/matsynth_web'))})
import strings
S = strings.Strings(); out = []
for op, n in json.loads(sys.stdin.read()):
    if op == 'on':
        S.note_on(0, n)
    else:
        S.note_off(0, n)
    out.append([e[1] if e else None for e in S._held.get(0, [None] * 6)])
print(json.dumps(out))`;
    let res;
    try { res = cp.execFileSync('python3', ['-c', py], { input: JSON.stringify(seq) }); } catch (e) { t.skip('python3 non disponibile'); return; }
    const want = JSON.parse(String(res));
    const f = new GT.Fingers();
    seq.forEach(([op, n], i) => {
        if (op === 'on') f.on(n); else f.off(n);
        assert.deepEqual(f.held.map((h) => (h ? h.note : null)), want[i], 'passo ' + i);
    });
});

test('vibrazione: lenta ma piu\' svelta sulle acute, piu\' lunga sulle gravi e a vuoto, smorzata', () => {
    assert.ok(GT.vibHz(40) >= 6 && GT.vibHz(88) <= 16 && GT.vibHz(64) > GT.vibHz(40));
    assert.ok(GT.ringTau(0, 0) > GT.ringTau(5, 0));
    assert.ok(GT.ringTau(2, 0) > GT.ringTau(2, 7));
    assert.equal(GT.vibAmp(4, 8, 1, 0), 4);
    assert.equal(GT.vibAmp(4, 8, 1, -0.1), 0);
    assert.ok(Math.abs(GT.vibAmp(4, 8, 0.5, 2)) < 0.1);
});

test('strumDelays: giu\' dal Mi basso, su dal cantino, nell\'ordine delle note', () => {
    assert.deepEqual(GT.strumDelays([5, 0, 3], false, 10), [20, 0, 10]);
    assert.deepEqual(GT.strumDelays([5, 0, 3], true, 10), [0, 20, 10]);
});

// ── forma della pennata e strum "a tempo": stesse chiavi, valori iniziali e fasce di strum.py / strum_clock.py ──
const STRUM_PY = fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/strum.py'), 'utf8');
function pyList(name) {
    const m = STRUM_PY.match(new RegExp(name + " = \\(([^)]*)\\)", 's'));
    return [...m[1].matchAll(/'(\w+)'/g)].map((x) => x[1]);
}
test('SHAPE: chiavi e valori iniziali come strum.py (NAMES, DEFAULTS, RHYTHM_KEYS)', () => {
    const names = pyList('NAMES');
    const defs = STRUM_PY.match(/DEFAULTS = \{([^}]*)\}/s)[1];
    const rk = { pace: 'PACE_KEY', voicing: 'VOICING_KEY', intensity: 'INTENSITY_KEY', chuck_lvl: 'CHUCK_LVL_KEY',
        chuck_kind: 'CHUCK_KIND_KEY', chuck_chord: 'CHUCK_CHORD_KEY' };
    Object.keys(GT.SHAPE).forEach((n) => {
        if (rk[n]) {
            assert.equal(GT.SHAPE[n][0], +STRUM_PY.match(new RegExp(rk[n] + " = '(\\d+)'"))[1], n);
            return;
        }
        const i = names.indexOf(n);
        assert.ok(i >= 0, n);
        assert.equal(GT.SHAPE[n][0], 102 + i, n);
        assert.equal(GT.SHAPE[n][1], +defs.match(new RegExp("'" + n + "': (\\d+)"))[1], n);
    });
    assert.equal(GT.SHAPE.style[0], 119);
});

const STYLES_PY = fs.readFileSync(path.join(__dirname, '../../home/matteo/matsynth_web/strum_styles.py'), 'utf8');
test('RHYTHM: stessi stili, ordine, velocita\' e schema in 4/4 di strum_styles.py', () => {
    const block = STYLES_PY.split('STYLES = (')[1].split('\n)\n')[0];
    const py = block.split("{'id': ").slice(1).map((b) => {
        const id = b.match(/^'(\w+)'/)[1];
        const fam = b.match(/'family': '(\w+)'/)[1];
        const sp = b.match(/'speed': (\d+)/);
        const pat = b.match(/'4\/4': \[([^\]]*)\]/);
        return { id, fam, speed: sp ? +sp[1] : undefined, pat: pat ? [...pat[1].matchAll(/'([^']*)'/g)].map((m) => m[1]) : undefined };
    });
    assert.deepEqual(GT.RHYTHM.map((r) => r.id), py.map((r) => r.id));
    GT.RHYTHM.forEach((r, i) => {
        assert.equal(r.fam, py[i].fam, r.id);
        assert.equal(r.speed, py[i].speed, r.id);
        assert.deepEqual(r.pat, py[i].pat, r.id);
        assert.equal(GT.styleIdOf(GT.styleValue(r.id)), r.id);
    });
});

test('styleIdOf e handOf: stile dalla 119, Ripeti di prima solo col comando a tempo', () => {
    assert.equal(GT.styleIdOf(0), null);
    assert.equal(GT.styleIdOf(1), 'drums');
    assert.equal(GT.styleIdOf(40, 127), 'folk');
    assert.equal(GT.styleIdOf(40, 0), null);
    assert.equal(GT.styleIdOf(120, 127), 'ballad');
    assert.equal(GT.handOf(0, { style: 3 }), 'off');
    assert.equal(GT.handOf(40, { style: 0 }), 'free');
    assert.equal(GT.handOf(80, { style: 3 }), 'rhythm');
    assert.equal(GT.handOf(80, { style: 56, sync: 0 }), 'free');
});

test('shapeOf, paceOf e durata della pennata col Ritmo', () => {
    const sh = GT.shapeOf({ cc: { 119: 3, 116: 0, 111: 'x', 20: 110 } });
    assert.equal(sh.style, 3);
    assert.equal(sh.ring, 0);
    assert.equal(sh.profile, 48);
    assert.equal(GT.paceOf(sh.pace), 'double');
    assert.equal(GT.shapeOf(null).voicing, 127);
    assert.deepEqual(GT.PACES.map((p) => GT.paceOf(p[1])), ['half', 'normal', 'double']);
    assert.equal(Math.round(GT.rhythmSpreadMs(127)), 12);
    assert.equal(Math.round(GT.rhythmSpreadMs(0)), 70);
    assert.ok(GT.rhythmSpreadMs(64, true) > GT.rhythmSpreadMs(64));
});

test('glyphOf: ogni passo di ogni schema ha un disegno', () => {
    GT.RHYTHM.forEach((r) => (r.pat || []).join('').split('').forEach((c) => {
        const g = GT.glyphOf(c);
        assert.ok(c === '.' ? g[0] === 'rest' : g[0] !== 'rest', r.id + ' ' + c);
    }));
    assert.equal(GT.glyphOf('D')[2], true);
    assert.equal(GT.glyphOf('u')[0], 'up');
});

test('shapeText: unita\' vere', () => {
    assert.equal(GT.shapeText('swing', 0), '50%');
    assert.equal(GT.shapeText('swing', 127), '75%');
    assert.equal(GT.shapeText('up_n', 127), '6');
    assert.equal(GT.shapeText('down_n', 0), '2');
    assert.equal(GT.shapeText('ring', 127), '400 ms');
    assert.equal(GT.shapeText('h_time', 127), '15 ms');
    assert.equal(GT.shapeText('profile', 48), '−4%');
    assert.equal(GT.shapeText('profile', 96), '0%');
});


test('chuckKindOf: fasce della 23 come strum.Rhythm', () => {
    assert.equal(GT.chuckKindOf(undefined), 'style');
    assert.equal(GT.chuckKindOf(42), 'style');
    assert.equal(GT.chuckKindOf(43), 'left');
    assert.equal(GT.chuckKindOf(85), 'palm');
    GT.CHUCK_KINDS.forEach((k) => assert.equal(GT.chuckKindOf(k[1]), k[0]));
});
