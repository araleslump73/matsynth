'use strict';
// Parte pura di mix_strip.js (manopola ad arco e riga send condivisa). Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const WEB = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web');
const S = require(path.join(WEB, 'static', 'js', 'mix_strip.js'));

const BODY = {
    tracks: [{ n: 0, source: 'fluidsynth', send_mode: 'pending', sends: { rev1: 0.4 } },
        { n: 16, source: 'matape', send_mode: 'audio', sends: {} },
        { n: 3, source: 'organ', send_mode: 'engine', sends: { rev1: 0.2 }, shared_with: [4] }],
    returns: [{ id: 'rev1', type: 'rev', name: 'Riverbero', on: true }],
    inserts: { instances: [{ id: 'eq1', type: 'eq', on: true }], chains: { organ: { private: ['eq1'], shared: [] } } },
    available: { matfx: true, jack: true }
};

test('knob: valore dal trascinamento, tasti e doppio clic', () => {
    assert.equal(S.dragValue(0.5, 300, 150, false), 1);                  // 150 px in su = tutta la corsa
    assert.equal(S.dragValue(0.5, 300, 375, false), 0);
    assert.ok(Math.abs(S.dragValue(0.5, 300, 285, true) - 0.525) < 1e-9);  // con Maiusc quattro volte piu' fine
    assert.equal(S.keyValue(0.5, 'ArrowUp', false), 0.55);
    assert.equal(S.keyValue(0.5, 'ArrowDown', true), 0.49);
    assert.equal(S.keyValue(0.5, 'Home'), 0);
    assert.equal(S.keyValue(0.5, 'End'), 1);
    assert.equal(S.keyValue(0.5, 'x'), null);
    assert.equal(S.dblValue(0.7, 0.25, false), 0.25);
    assert.equal(S.dblValue(0.25, 0.25, false), 0);                      // gia' al predefinito: si azzera
    assert.equal(S.dblValue(0.5, 0.5, true), 0.5);
    assert.equal(S.dblValue(0.9, 0.5, true), 0.5);
});

test('arco della manopola: parte dall\'angolo e resta nel riquadro 44x44', () => {
    const p = S.arcPoint(0);
    assert.ok(Math.abs(p.x - 22) < 1e-9 && p.y < 22);
    assert.match(S.arcPath(-135, 135), /^M [\d.]+ [\d.]+ A 17 17 0 1 1 /);
});

test('sendsView: livelli, modo e catena dalla risposta normalizzata', () => {
    const m = S.normalize(BODY);
    assert.equal(m.tracks[2].index, 3);
    const v = S.sendsView(m, 0);
    assert.equal(v.mode, 'pending');
    assert.deepEqual(v.returns.map(r => [r.type, r.level]), [['rev', 0.4]]);                  // solo i ritorni che esistono: niente segnaposto
    assert.equal(S.returnsOf({ returns: [] }).length, 0);
    const o = S.sendsView(m, 3);
    assert.deepEqual(o.chain.map(c => c.id), ['eq1']);
    assert.deepEqual(o.shared, [4]);
    assert.deepEqual(S.sendsView(m, 16).chain, []);                      // tracce audio: nessun insert
    assert.equal(S.sendsView(null, 5).known, false);
});

test('mergeDelta: solo i send cambiati; viewSig cambia solo con la struttura', () => {
    const m = S.normalize(BODY);
    const d = S.mergeDelta(m, { delta: true, tracks: { '0': { sends: { rev1: 0.9 } } } });
    assert.equal(S.sendsView(d, 0).returns[0].level, 0.9);
    assert.equal(S.sendsView(m, 0).returns[0].level, 0.4);               // l'originale non cambia
    assert.equal(S.viewSig(S.sendsView(m, 0)), S.viewSig(S.sendsView(d, 0)));
    assert.notEqual(S.viewSig(S.sendsView(m, 0)), S.viewSig(S.sendsView(m, 3)));
});

test('parti FluidSynth: riverbero interno = CC91 (fluid_rev), i ritorni matfx (anche Reverb) sono send veri e condivisi', () => {
    const intr = S.internalReturn(), rev = { type: 'rev', id: 'rev1' }, eco = { type: 'delay', id: 'delay1' };
    const info = { send_mode: 'fluid', fluid_rev: 0.5, sends: { delay1: 0.3, rev1: 0.7 } };
    assert.equal(S.levelOf(info, intr), 0.5);
    assert.equal(S.levelOf(info, rev), 0.7);
    assert.equal(S.levelOf(info, eco), 0.3);
    assert.equal(S.levelOf({ send_mode: 'fluid', fluid_rev: null }, intr), 0);
    assert.deepEqual(S.sendBody('fluid', intr, 0.4, true), { fluid_rev: 0.4, save: true });
    assert.deepEqual(S.sendBody('fluid', rev, 0.4, true), { sends: { rev1: 0.4 }, save: true });
    assert.deepEqual(S.sendBody('fluid', eco, 0.2, false), { sends: { delay1: 0.2 }, save: false });
    assert.deepEqual(S.sendBody('engine', { type: 'delay', id: null }, 0.2, false), { return_type: 'delay', level: 0.2, save: false });
    assert.equal(S.sharedFor('fluid', intr), false);
    assert.equal(S.sharedFor('fluid', rev), true);
    const v = S.sendsView(S.normalize({ tracks: [{ n: 0, source: 'fluidsynth', send_mode: 'fluid', fluid_rev: 0.5, fluid_cho: 0.25, sends: { rev1: 0.7 } }], returns: [{ id: 'rev1', type: 'rev', name: 'R' }] }), 0);
    assert.deepEqual(v.returns.map(r => [r.internal || false, r.level]), [[true, 0.5], [true, 0.25], [false, 0.7]]);
    const ch = S.internalChorus();
    assert.equal(S.levelOf({ fluid_cho: 0.25 }, ch), 0.25);
    assert.deepEqual(S.sendBody('fluid', ch, 0.4, true), { fluid_cho: 0.4, save: true });
});

test('sendStep: passi intermedi sul socket senza risposta, da/verso 0 e rilascio via PATCH', () => {
    const calls = [];
    const http = { push: (e, m) => { calls.push(['push', e, m]); return true; }, request: (m, u, b) => { calls.push([m, u, b]); return Promise.resolve({ ok: true }); } };
    const rev = { type: 'rev', id: 'rev1' };
    assert.equal(S.sendStep(http, 3, 'engine', rev, 0.4, false, 0.3), null);
    assert.deepEqual(calls.pop(), ['push', 'mixer_send', { n: 3, sends: { rev1: 0.4 } }]);
    assert.ok(S.sendStep(http, 3, 'engine', rev, 0.4, false, 0));            // da 0: struttura, PATCH
    assert.equal(calls.pop()[0], 'PATCH');
    assert.ok(S.sendStep(http, 3, 'engine', rev, 0, false, 0.4));            // a 0: PATCH
    assert.ok(S.sendStep(http, 3, 'engine', rev, 0.5, true, 0.4));           // rilascio: PATCH con save
    assert.deepEqual(calls.pop(), ['PATCH', '/api/mixer/track/3', { sends: { rev1: 0.5 }, save: true }]);
    assert.equal(S.sendStep(http, 0, 'fluid', S.internalReturn(), 0.6, false, 0.5), null);
    assert.deepEqual(calls.pop(), ['push', 'mixer_send', { n: 0, fluid_rev: 0.6 }]);
    assert.equal(S.sendStep(http, 0, 'fluid', S.internalChorus(), 0.6, false, 0.5), null);
    assert.deepEqual(calls.pop(), ['push', 'mixer_send', { n: 0, fluid_cho: 0.6 }]);
    const off = { push: () => false, request: () => Promise.resolve({ ok: true }) };
    assert.ok(S.sendStep(off, 3, 'engine', rev, 0.4, false, 0.3));           // socket assente: HTTP
});

/* ── Estensione tastiera: etichetta nella riga send ─────────────────── */
function fakeDoc() {
    function el(tag) {
        const n = { tag, kids: [], attrs: {}, parentNode: null, style: { setProperty() {} }, classList: { add() {}, remove() {}, toggle() {} },
            setAttribute(k, v) { n.attrs[k] = String(v); }, addEventListener() {},
            appendChild(c) { return n.insertBefore(c, null); },
            insertBefore(c, ref) {
                if (c.parentNode) c.parentNode.removeChild(c);
                const i = ref ? n.kids.indexOf(ref) : -1;
                n.kids.splice(i < 0 ? n.kids.length : i, 0, c);
                c.parentNode = n;
                return c;
            },
            removeChild(c) { n.kids.splice(n.kids.indexOf(c), 1); c.parentNode = null; return c; },
            set textContent(v) { n.kids = []; n.text = v; }, get textContent() { return n.text || ''; },
            set innerHTML(v) { n.firstChild = { namespaceURI: 'svg' }; } };
        return n;
    }
    return { createElement: el, createElementNS: (ns, t) => el(t), createTextNode: t => el(t) };
}
const byClass = (n, c) => (n.attrs.class || '').split(' ').includes(c) ? n : n.kids.map(k => byClass(k, c)).find(Boolean);

// mix_strip.js come nel browser (con `window`), su un DOM finto.
function withSends(keysRange, run) {
    const subs = [];
    const doc = fakeDoc();
    const window = { document: doc, MatSynth: {
        keysRange,
        i18n: { t: k => k },
        state: { get: () => ({}), getPart: t => ({ part_id: t }), subscribe(d, fn) { subs.push(fn); return () => subs.splice(subs.indexOf(fn), 1); } },
        partPanel: { createCoalescer: () => ({ push() {}, flush() {} }) },
        fxPedals: {}
    } };
    const src = require('node:fs').readFileSync(path.join(WEB, 'static', 'js', 'mix_strip.js'), 'utf8');
    require('node:vm').runInNewContext(src, { window });
    run(window.MatSynth.mixStrip, subs, doc);
}

test('sendsBlock senza keysRange: riga come prima', () => {
    withSends(undefined, (M, subs) => {
        const b = M.sendsBlock({ index: 0 });
        const top = byClass(b.el, 'mxs-top');
        assert.deepEqual(top.kids.map(k => k.attrs.class), ['mxs-knobs', 'mx-btn mxs-open']);
        assert.equal(subs.length, 0);
        b.destroy();
    });
});

test('sendsBlock: etichetta estensione solo sulle tracce MIDI, ricreata al cambio traccia', () => {
    const made = [];
    let doc;
    const keysRange = { chip(t) {
        const el = doc.createElement('button');
        el.setAttribute('class', 'kr-chip');
        el.setAttribute('data-t', t);
        made.push(t);
        return { el, update() {} };
    } };
    withSends(keysRange, (M, subs, d) => {
        doc = d;
        const b = M.sendsBlock({ index: 2 });
        assert.equal(byClass(b.el, 'kr-chip').attrs['data-t'], '2');
        assert.equal(subs.length, 2);
        b.setIndex(16);                       // traccia audio: niente etichetta
        assert.equal(byClass(b.el, 'kr-chip'), undefined);
        assert.equal(byClass(b.el, 'mxs-side'), undefined);
        b.setIndex(3);
        assert.equal(byClass(b.el, 'kr-chip').attrs['data-t'], '3');
        assert.deepEqual(made, [2, 3]);
        b.destroy();
        assert.equal(subs.length, 0);
    });
});
