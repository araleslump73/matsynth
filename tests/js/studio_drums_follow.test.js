// Il pannello del batterista segue il Play (studio_model.drumFollowSelection). Esecuzione: node --test tests/js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');

const model = require(path.join('..', '..', 'home', 'matteo', 'matsynth_web', 'static', 'js', 'studio_model.js'));

const DAW = {
    clips: {
        9: [{ id: 1, start_beat: 0, end_beat: 16, drums: { style: 'rock' } },
            { id: 2, start_beat: 16, end_beat: 32, drums: { style: 'jazz' } },
            { id: 3, start_beat: 32, end_beat: 40 },                             // clip MIDI normale
            { id: 4, start_beat: 48, end_beat: 64, drums: { style: 'funk' } }],
        2: [{ id: 7, start_beat: 0, end_beat: 64, drums: { style: 'pop' } }]
    }
};
const one = (id, track) => ({ kind: 'clip', track: track === undefined ? 9 : track, clip_ids: [id] });

test('il cursore entra in un\'altra clip batterista della traccia: la selezione passa a lei', () => {
    assert.deepStrictEqual(model.drumFollowSelection(DAW, one(1), 16), one(2));
    assert.deepStrictEqual(model.drumFollowSelection(DAW, one(2), 50), one(4));
    assert.deepStrictEqual(model.drumFollowSelection(DAW, one(4), 3), one(1));   // dopo il loop torna indietro
});

test('dentro la clip mostrata, fra due clip o su una clip MIDI: niente cambio', () => {
    assert.strictEqual(model.drumFollowSelection(DAW, one(1), 8), null);
    assert.strictEqual(model.drumFollowSelection(DAW, one(2), 36), null);        // clip MIDI normale
    assert.strictEqual(model.drumFollowSelection(DAW, one(2), 44), null);        // vuoto
    assert.strictEqual(model.drumFollowSelection(DAW, one(2), 70), null);
});

test('solo con una clip batterista selezionata, e solo sulla sua traccia', () => {
    assert.strictEqual(model.drumFollowSelection(DAW, one(3), 20), null);        // selezionata una clip MIDI
    assert.strictEqual(model.drumFollowSelection(DAW, { kind: 'clip', track: 9, clip_ids: [1, 2] }, 50), null);
    assert.strictEqual(model.drumFollowSelection(DAW, { kind: 'track', track: 9 }, 20), null);
    assert.strictEqual(model.drumFollowSelection(DAW, { kind: 'none' }, 20), null);
    assert.strictEqual(model.drumFollowSelection(DAW, one(7, 2), 20), null);     // l'altra traccia non conta
    assert.strictEqual(model.drumFollowSelection(DAW, one(99), 20), null);       // clip che non c'e' piu'
});
