'use strict';
// Estensione di tastiera (keys_range.js): etichetta, limiti, fascia, divisione, pedale in comune, mapping nota/x, chip.
// Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const WEB = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web');
const kr = require(path.join(WEB, 'static/js/keys_range.js'));

function part(keys, extra) {
    const p = Object.assign({ part_id: 0, input: { device_alias: 'kb', channel: null },
        destination: { kind: 'internal', device_alias: null, channel: 0 }, sound: { bank: 0, program: 0, name: null } }, extra || {});
    if (keys) p.keys = keys;
    return p;
}
const ext = (alias, channel) => ({ destination: { kind: 'external', device_alias: alias, channel } });

test('of: senza keys (o senza pedal) vale il predefinito', () => {
    assert.deepEqual(kr.of(part()), { lo: 0, hi: 127, octave: 0, pedal: true });
    assert.deepEqual(kr.of(null), kr.DEFAULT);
    assert.deepEqual(kr.of(part({ lo: 36, hi: 59, octave: -1 })), { lo: 36, hi: 59, octave: -1, pedal: true });
    assert.equal(kr.of(part({ lo: 0, hi: 127, octave: 0, pedal: false })).pedal, false);
});

test('batterie: ottava ignorata', () => {
    const k = { lo: 0, hi: 127, octave: 2 };
    for (const d of [part(k, { destination: { kind: 'internal', device_alias: null, channel: 9 } }),
        part(k, { sound: { bank: 128, program: 0 } }), part(k, ext('matdrum', 0))]) {
        assert.equal(kr.isDrum(d), true);
        assert.equal(kr.effOctave(d), 0);
        assert.equal(kr.isDefault(d), true);
        assert.equal(kr.label(d), '');
    }
    assert.equal(kr.isDrum(part(k, ext('dx7', 9))), false);
    assert.equal(kr.effOctave(part(k)), 2);
});

test('label e isDefault', () => {
    assert.equal(kr.label(part()), '');
    assert.equal(kr.label(part({ lo: 36, hi: 59, octave: 1 })), 'C2–B3 · +1');
    assert.equal(kr.label(part({ lo: 36, hi: 59, octave: 0 })), 'C2–B3');
    assert.equal(kr.label(part({ lo: 0, hi: 127, octave: 1 })), '+1');
    assert.equal(kr.label(part({ lo: 0, hi: 127, octave: -2 })), '−2');
    assert.equal(kr.label(part({ lo: 60, hi: 127, octave: 0 })), 'C4–G9');
    assert.equal(kr.isDefault(part({ lo: 0, hi: 127, octave: 0, pedal: false })), true);   // il pedale non conta
    assert.equal(kr.isDefault(part({ lo: 1, hi: 127, octave: 0 })), false);
});

test('fascia: spostamento con ampiezza, estremi e tasti', () => {
    assert.deepEqual(kr.shiftBand(36, 59, 12), { lo: 48, hi: 71 });
    assert.deepEqual(kr.shiftBand(36, 59, -100), { lo: 0, hi: 23 });
    assert.deepEqual(kr.shiftBand(36, 59, 100), { lo: 104, hi: 127 });
    assert.deepEqual(kr.shiftBand(0, 127, 5), { lo: 0, hi: 127 });
    const k = { lo: 40, hi: 50 };
    assert.deepEqual(kr.setEnd(k, 'lo', 70, false), { lo: 50, hi: 50 });
    assert.deepEqual(kr.setEnd(k, 'hi', 10, false), { lo: 40, hi: 40 });
    assert.deepEqual(kr.setEnd(k, 'lo', 70, true), { lo: 70, hi: 70 });    // Impara: l'altro segue
    assert.deepEqual(kr.setEnd(k, 'hi', 10, true), { lo: 10, hi: 10 });
    assert.deepEqual(kr.setEnd(k, 'hi', 200, true), { lo: 40, hi: 127 });
    assert.deepEqual(kr.keyStep(k, 'lo', 'ArrowRight'), { lo: 41, hi: 50 });
    assert.deepEqual(kr.keyStep(k, 'hi', 'PageUp'), { lo: 40, hi: 62 });
    assert.deepEqual(kr.keyStep(k, 'lo', 'Home'), { lo: 0, hi: 50 });
    assert.deepEqual(kr.keyStep(k, 'hi', 'End'), { lo: 40, hi: 127 });
    assert.equal(kr.keyStep(k, 'hi', 'a'), null);
    // con le sole frecce si raggiunge ogni valore
    let v = { lo: 0, hi: 127 };
    for (let n = 1; n < 128; n++) { v = kr.keyStep(v, 'lo', 'ArrowRight'); assert.equal(v.lo, n); }
});

test('mapping nota <-> x: andata e ritorno sulle 128 note', () => {
    const m = { w: 26, g: 44 };
    for (let n = 0; n < 128; n++) {
        const [a, b] = kr.span(n);
        assert.equal(kr.noteAtEdge(a, 'lo'), n);
        assert.equal(kr.noteAtEdge(b, 'hi'), n);
        assert.equal(kr.noteFromX(kr.xOf(n, 'lo', m), 'lo', m), n);
        assert.equal(kr.noteFromX(kr.xOf(n, 'hi', m), 'hi', m), n);
        assert.equal(kr.noteAt((a + b) / 2, kr.isBlack(n) ? 0.2 : 0.9), n);
        if (n) { assert.ok(a > kr.span(n - 1)[0]); assert.ok(b > kr.span(n - 1)[1]); }
    }
    assert.equal(kr.span(127)[1], kr.WHITES);
    assert.equal(kr.noteFromX(-500, 'lo', m), 0);
    assert.equal(kr.noteFromX(1e5, 'hi', m), 127);
});

test('layout: maniglie da 44 px mai sovrapposte e dentro la vista', () => {
    const m = { w: 14, g: 44 }, total = 2 * m.g + kr.WHITES * m.w;
    for (const [lo, hi] of [[0, 0], [60, 60], [60, 61], [127, 127], [0, 127], [21, 108]]) {
        for (const left of [0, 300, total - 340]) {
            const g = kr.layout(lo, hi, m, left, 340);
            assert.ok(g.hitR - g.hitL >= 44, 'presa fascia');
            assert.ok(g.hitL - 44 >= left - 1e-9, 'maniglia sinistra in vista');
            assert.ok(g.hitR + 44 <= left + 340 + 1e-9, 'maniglia destra in vista');
        }
    }
    const open = kr.layout(36, 59, m, 0, total);
    assert.equal(open.pinL || open.pinR, false);
    assert.equal(open.hitL, open.a);
    assert.equal(open.hitR, open.b);
});

test('split: il punto e\' il primo tasto a destra, il pedale non c\'e\' nella patch', () => {
    assert.deepEqual(kr.split(part(), part(), 60), { left: { lo: 0, hi: 59 }, right: { lo: 60, hi: 127 } });
    assert.deepEqual(kr.split(part({ lo: 36, hi: 127, octave: 0 }), part({ lo: 0, hi: 84, octave: 0 }), 60),
        { left: { lo: 36, hi: 59 }, right: { lo: 60, hi: 84 } });
    // estremi attuali dalla parte sbagliata del punto: si riapre
    assert.deepEqual(kr.split(part({ lo: 70, hi: 80, octave: 0 }), part({ lo: 20, hi: 30, octave: 0 }), 60),
        { left: { lo: 0, hi: 59 }, right: { lo: 60, hi: 127 } });
    assert.deepEqual(kr.split(part(), part(), 0).left, { lo: 0, hi: 0 });
});

test('sameInput', () => {
    const i = (a, c) => ({ input: { device_alias: a, channel: c } });
    assert.equal(kr.sameInput(i('kb', null), i('kb', 3)), true);
    assert.equal(kr.sameInput(i('kb', 1), i('kb', 3)), false);
    assert.equal(kr.sameInput(i('kb', null), i('pad', null)), false);
});

test('pedalShared: stessa destinazione e canale, o motore a pedale unico', () => {
    const at = (t, extra) => part(null, Object.assign({ part_id: t }, extra));
    const parts = [
        at(0, { destination: { kind: 'internal', device_alias: null, channel: 0 } }),
        at(1, { destination: { kind: 'internal', device_alias: null, channel: 0 } }),
        at(2, ext('dx7', 0)), at(3, ext('dx7', 5)),
        at(4, ext('organ', 0)), at(5, ext('organ', 1)),
        at(6, ext('fantom', 2)), at(7, ext('fantom', 2))
    ];
    assert.deepEqual(kr.pedalShared(parts, [0, 1, 2, 3, 4, 5, 6, 7]), [[0, 1], [2, 3], [6, 7]]);
    assert.deepEqual(kr.pedalShared(parts, [0, 2, 4, 5]), []);        // le tracce non attive non contano
});

function fakeDoc() {
    let writes = 0;
    const el = (tag) => {
        const attrs = {}, style = {}, on = {};
        let text = '';
        return {
            tag, children: [], className: '', hidden: false, attrs, styles: style, on,
            style: { setProperty: (k, v) => { style[k] = v; writes++; } },
            appendChild(c) { this.children.push(c); return c; },
            setAttribute(k, v) { attrs[k] = String(v); writes++; },
            getAttribute: (k) => (k in attrs ? attrs[k] : null),
            addEventListener(k, f) { on[k] = f; },
            get textContent() { return text; },
            set textContent(v) { text = String(v); writes++; }
        };
    };
    return { createElement: el, writes: () => writes };
}
function find(n, cls) {
    if (n.className && n.className.split(' ').indexOf(cls) >= 0) return n;
    for (const c of n.children) { const r = find(c, cls); if (r) return r; }
    return null;
}

test('chip: discreta al predefinito, testo e pedale spento, nessuna scrittura se non cambia', () => {
    const d = fakeDoc();
    const c = kr.chip(1, { document: d, color: '#f00', state: { getPart: () => part() } });
    assert.equal(c.el.tag, 'button');
    assert.equal(c.el.type, 'button');
    assert.match(c.el.className, /is-default/);
    assert.equal(find(c.el, 'kr-chip-text').textContent, '');
    assert.equal(find(c.el, 'kr-chip-ped').hidden, true);
    assert.equal(c.el.styles['--kr-c'], '#f00');
    assert.ok(c.el.attrs['aria-label'].includes('2'));

    const p = part({ lo: 36, hi: 59, octave: 1, pedal: false });
    c.update(p, '#0f0');
    assert.doesNotMatch(c.el.className, /is-default/);
    assert.equal(find(c.el, 'kr-chip-text').textContent, 'C2–B3 · +1');
    assert.equal(find(c.el, 'kr-chip-ped').hidden, false);
    assert.equal(c.el.styles['--kr-c'], '#0f0');
    assert.ok(parseFloat(c.el.styles['--kr-w']) > 0);

    const before = d.writes();
    c.update(p, '#0f0');
    c.update(p);
    assert.equal(d.writes(), before);
});
