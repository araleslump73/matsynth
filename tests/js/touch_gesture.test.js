'use strict';
// touch_gesture.js: un gesto di scroll che parte da uno slider o dal pad non deve cambiarne il valore.
const test = require('node:test');
const assert = require('node:assert/strict');
const tg = require('../../home/matteo/matsynth_web/static/js/touch_gesture.js');

// Bersaglio finto: ascoltatori in ordine di registrazione, stopImmediatePropagation e preventDefault.
function target() {
    const handlers = {};
    return {
        addEventListener(t, fn) { (handlers[t] = handlers[t] || []).push(fn); },
        emit(type, ev) {
            let stopped = false;
            ev.type = type;
            ev.stopImmediatePropagation = () => { stopped = true; };
            ev.stopPropagation = () => { stopped = true; };       // un solo nodo: ferma anche gli ascoltatori dopo
            ev.preventDefault = () => { ev.defaultPrevented = true; };
            for (const fn of handlers[type] || []) { if (stopped) break; fn(ev); }
            return { ev, stopped };
        }
    };
}
const finger = (x, y) => ({ pointerType: 'touch', isPrimary: true, pointerId: 1, clientX: x, clientY: y });

function setupRanges() {
    const doc = target();
    const seen = [];
    const input = { tagName: 'INPUT', type: 'range', value: '50',
        dispatchEvent(ev) { send(ev.type); return true; } };
    function send(type) { if (!doc.emit(type, { target: input }).stopped) seen.push(type + ':' + input.value); }
    const native = (v) => { input.value = String(v); send('input'); };       // il browser salta sul punto toccato
    const touch = (type, x, y) => doc.emit(type, Object.assign({ target: input }, finger(x, y)));
    tg.installRanges(doc);
    return { input, seen, native, touch, send, doc };
}

test('direction: soglia e asse dominante', () => {
    assert.equal(tg.direction(3, 4), null);
    assert.equal(tg.direction(20, 5), 'x');
    assert.equal(tg.direction(-5, 20), 'y');
});

test('slider, scroll verticale: il valore torna com\'era e nessun input arriva', () => {
    const t = setupRanges();
    t.touch('pointerdown', 100, 100);
    t.native(80);
    t.touch('pointercancel', 100, 130);
    assert.equal(t.input.value, '50');
    assert.deepEqual(t.seen, []);
});

test('slider, trascinamento orizzontale: gli eventi passano dopo la soglia', () => {
    const t = setupRanges();
    t.touch('pointerdown', 100, 100);
    t.native(60);
    t.touch('pointermove', 105, 101);
    assert.deepEqual(t.seen, []);
    t.touch('pointermove', 120, 102);
    assert.deepEqual(t.seen, ['input:60']);
    t.native(70);
    t.send('change');
    t.touch('pointerup', 130, 102);
    assert.deepEqual(t.seen, ['input:60', 'input:70', 'change:70']);
});

test('slider, tocco secco: input e change al rilascio', () => {
    const t = setupRanges();
    t.touch('pointerdown', 100, 100);
    t.native(90);
    t.touch('pointerup', 100, 100);
    assert.deepEqual(t.seen, ['input:90', 'change:90']);
});

test('slider, il mouse non e\' toccato', () => {
    const t = setupRanges();
    t.doc.emit('pointerdown', { target: t.input, pointerType: 'mouse', isPrimary: true, pointerId: 1, clientX: 0, clientY: 0 });
    t.native(10);
    assert.deepEqual(t.seen, ['input:10']);
});

function setupGate(t) {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const el = target();
    const grabs = [];
    const targets = [];
    const g = tg.gate(el, { axis: 'x', onGrab: (pt) => { grabs.push([pt.clientX, pt.clientY]); targets.push(pt.target); } });
    const touch = (type, x, y) => el.emit(type, Object.assign(finger(x, y), { cancelable: true })).ev;
    return { el, g, grabs, targets, touch };
}

test('pad, partenza verticale: scroll, il pad non prende mai il dito', (t) => {
    const s = setupGate(t);
    s.g.down(finger(100, 100));
    s.touch('pointermove', 102, 115);
    t.mock.timers.tick(500);                         // niente presa a scoppio ritardato
    assert.equal(s.touch('touchmove', 102, 130).defaultPrevented, undefined);
    s.touch('pointercancel', 102, 130);
    assert.deepEqual(s.grabs, []);
});

test('pad, partenza orizzontale: preso subito, poi si muove libero senza scroll', (t) => {
    const s = setupGate(t);
    s.g.down(finger(100, 100));
    s.touch('pointermove', 115, 103);
    assert.deepEqual(s.grabs, [[115, 103]]);
    assert.equal(s.touch('touchmove', 115, 160).defaultPrevented, true);
    s.touch('pointerup', 115, 160);
    assert.equal(s.grabs.length, 1);
});

test('pad, dito fermo: preso dopo HOLD_MS, poi anche il verticale e\' del pad', (t) => {
    const s = setupGate(t);
    s.g.down(finger(100, 100));
    t.mock.timers.tick(tg.HOLD_MS - 1);
    assert.deepEqual(s.grabs, []);
    t.mock.timers.tick(1);
    assert.deepEqual(s.grabs, [[100, 100]]);
    assert.equal(s.touch('touchmove', 100, 140).defaultPrevented, true);
});

test('pad, tocco secco: preso al rilascio nel punto toccato', (t) => {
    const s = setupGate(t);
    s.g.down(Object.assign(finger(100, 100), { target: 'fader-3' }));
    s.touch('pointerup', 101, 100);
    assert.deepEqual(s.grabs, [[101, 100]]);
    assert.equal(s.targets[0], 'fader-3');            // l'elemento toccato all'appoggio, per i gestori delegati
    t.mock.timers.tick(500);
    assert.equal(s.grabs.length, 1);
});

// Elementi finti con genitore, cattura del puntatore e stile calcolato: quanto basta a scrollsAlong e lostpointercapture.
function fakeDom(scrollerOverflowX) {
    const win = { getComputedStyle: (n) => ({ overflowX: n.ovx || 'visible', overflowY: n.ovy || 'visible' }) };
    const doc = { defaultView: win };
    const node = (props) => Object.assign({ nodeType: 1, ownerDocument: doc, scrollWidth: 100, clientWidth: 100,
        scrollHeight: 100, clientHeight: 100, captured: false, hasPointerCapture() { return this.captured; } }, props);
    doc.documentElement = node({});
    doc.body = node({ parentElement: doc.documentElement, parentNode: doc.documentElement });
    const list = node({ parentElement: doc.body, parentNode: doc.body, ovx: scrollerOverflowX, scrollWidth: 1200, clientWidth: 300 });
    const control = node({ parentElement: list, parentNode: list });
    const child = node({ parentElement: control, parentNode: control });     // il valore al centro della manopola
    return { list, control, child };
}

function setupDomGate(t, overflowX) {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const dom = fakeDom(overflowX);
    const el = Object.assign(target(), {});
    const grabs = [];
    const g = tg.gate(el, { axis: 'y', onGrab: (pt) => { grabs.push([pt.clientX, pt.clientY]); dom.control.captured = true; } });
    const touch = (type, x, y, extra) => el.emit(type, Object.assign(finger(x, y), { cancelable: true }, extra || {}));
    return { dom, el, g, grabs, touch };
}

test('manopola, niente da scorrere in orizzontale: presa al tocco, senza aspettare', (t) => {
    const s = setupDomGate(t, 'hidden');
    s.g.down(Object.assign(finger(100, 100), { target: s.dom.child }));
    assert.deepEqual(s.grabs, [[100, 100]]);
    assert.equal(s.touch('touchmove', 130, 104).ev.defaultPrevented, true);   // anche partendo in orizzontale
});

test('manopola in una lista che scorre in orizzontale: si arbitra', (t) => {
    const s = setupDomGate(t, 'auto');
    s.g.down(Object.assign(finger(100, 100), { target: s.dom.child }));
    assert.deepEqual(s.grabs, []);
    s.touch('pointermove', 115, 101);                // orizzontale: e' lo scroll della lista
    t.mock.timers.tick(500);
    assert.deepEqual(s.grabs, []);
});

test('presa dopo l\'appoggio: il lostpointercapture del figlio toccato non arriva ai gestori, quello finale si', (t) => {
    const s = setupDomGate(t, 'auto');
    const ended = [];
    s.el.addEventListener('lostpointercapture', (e) => ended.push(e.target));
    s.g.down(Object.assign(finger(100, 100), { target: s.dom.child }));
    s.touch('pointermove', 101, 112);                // verticale: presa, la cattura passa al controllo
    assert.equal(s.grabs.length, 1);
    assert.equal(s.touch('lostpointercapture', 101, 112, { target: s.dom.child }).stopped, true);
    assert.deepEqual(ended, []);
    s.touch('pointerup', 101, 140);
    s.dom.control.captured = false;
    assert.equal(s.touch('lostpointercapture', 101, 140, { target: s.dom.control }).stopped, false);
    assert.deepEqual(ended, [s.dom.control]);
});

test('pinch: le dita affiancate zoomano solo x, impilate solo y, in diagonale entrambi', () => {
    const o = { x: 0, y: 0 };
    assert.deepEqual(tg.pinch(o, { x: 100, y: 10 }, o, { x: 200, y: 20 }), { x: 2, y: 1 });
    assert.deepEqual(tg.pinch(o, { x: 10, y: 100 }, o, { x: 5, y: 50 }), { x: 1, y: 0.5 });
    assert.deepEqual(tg.pinch(o, { x: 100, y: 100 }, o, { x: 200, y: 200 }), { x: 2, y: 2 });
    assert.equal(tg.nearest([8, 16, 32, 64], 40), 32);
    assert.equal(tg.nearest([8, 16, 32, 64], 1000), 64);
});

test('inerzia: velocita\' dell\'ultimo tratto, niente se il dito si e\' fermato', () => {
    const s = [];
    for (let t = 0; t <= 300; t += 20) tg.sample(s, t, t * 2, 0);
    assert.ok(s[s.length - 1].t - s[0].t <= 100);
    assert.deepEqual(tg.velocity(s, 310), { x: 2, y: 0 });
    assert.equal(tg.velocity(s, 500), null);
    assert.equal(tg.velocity([{ t: 0, x: 0, y: 0 }, { t: 100, x: 5, y: 0 }], 100), null);
});
