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
