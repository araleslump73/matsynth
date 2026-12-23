'use strict';
// Parte pura di mixer.js: lista Effetti (spostamento, trascinamento) e Annulla. Esecuzione: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const WEB = path.join(__dirname, '..', '..', 'home', 'matteo', 'matsynth_web');
const M = require(path.join(WEB, 'static', 'js', 'mixer.js'));

test('moveId: sposta un effetto nella fila', () => {
    assert.deepEqual(M.moveId(['a', 'b', 'c'], 'a', 2), ['b', 'c', 'a']);
    assert.deepEqual(M.moveId(['a', 'b', 'c'], 'c', 0), ['c', 'a', 'b']);
    assert.deepEqual(M.moveId(['a', 'b', 'c'], 'b', 9), ['a', 'c', 'b']);   // oltre la fine = in fondo
    assert.deepEqual(M.moveId(['a', 'b'], 'x', 0), ['a', 'b']);            // sconosciuto: fila uguale
});

test('dropIndex: posto d\'arrivo dal centro della riga trascinata', () => {
    const mids = [25, 85, 145, 205];
    assert.equal(M.dropIndex(mids, 0, 25), 0);
    assert.equal(M.dropIndex(mids, 0, 100), 1);
    assert.equal(M.dropIndex(mids, 0, 300), 3);
    assert.equal(M.dropIndex(mids, 3, 10), 0);
    assert.equal(M.dropIndex(mids, 2, 120), 2);   // poco sopra: resta li'
    assert.equal(M.dropIndex(mids, 2, 80), 1);
    // ordine finale coerente con moveId
    assert.deepEqual(M.moveId(['a', 'b', 'c', 'd'], 'a', M.dropIndex(mids, 0, 160)), ['b', 'c', 'a', 'd']);
});

test('undoPlan: togli, aggiungi, interruttore, catena caricata', () => {
    const now = [{ id: 'comp1', on: true }, { id: 'drive1', on: false }, { id: 'eq2', on: true }, { id: 'delay1', on: true }];
    // tolto drive1: torna nella fila (e' nel cassetto), stato acceso ripristinato
    let p = M.undoPlan({ order: ['comp1', 'drive1'], on: { comp1: true, drive1: true }, added: [] }, now);
    assert.deepEqual(p.order, ['comp1', 'drive1']);
    assert.deepEqual(p.remove, []);
    assert.deepEqual(p.toggles, [{ id: 'drive1', on: true }]);
    // aggiunto delay1: fuori dalla fila ed eliminato
    p = M.undoPlan({ order: ['comp1'], on: { comp1: true }, added: ['delay1'] }, now);
    assert.deepEqual(p.order, ['comp1']);
    assert.deepEqual(p.remove, ['delay1']);
    assert.deepEqual(p.toggles, []);
    // un effetto eliminato per sempre nel frattempo sparisce dal piano
    p = M.undoPlan({ order: ['gone1', 'comp1'], on: { gone1: true }, added: ['gone2'] }, now);
    assert.deepEqual(p.order, ['comp1']);
    assert.deepEqual(p.remove, []);
    assert.deepEqual(p.toggles, []);
    // catena svuotata: si rimette tutto
    p = M.undoPlan({ order: ['comp1', 'eq2'], on: { comp1: true, eq2: true }, added: [] }, now);
    assert.deepEqual(p.order, ['comp1', 'eq2']);
});

test('Console in Suona: le aggiunte vanno dopo l\'etichetta dell\'estensione tastiera', () => {
    const src = require('node:fs').readFileSync(path.join(WEB, 'static', 'js', 'mixer.js'), 'utf8');
    assert.match(src, /var after = chip \|\| src;\s*li\.insertBefore\(rec\.ext, after \? after\.nextSibling : li\.firstChild\)/);
});
