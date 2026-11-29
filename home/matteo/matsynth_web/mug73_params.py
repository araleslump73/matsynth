"""Parametri di Mug-73 registrabili nelle tracce.

Le manopole del pannello arrivano a mug73d come JSON (`{"t":"p","v":{"cutoff":0.4}}`, unita' della pagina),
non come MIDI. Per registrarle nelle tracce (che contengono solo byte MIDI: undo, progetto, export, editor
continuano a funzionare) ogni variazione diventa il gruppo NRPN `CC99=MUG73_NRPN_MSB, CC98=indice, CC6/CC38 =
valore a 14 bit` (4 eventi allo STESSO beat, sempre completi: nessuno stato da inseguire dopo un salto).
In riproduzione il gruppo non va alla porta MIDI: torna `{"t":"p"}` verso mug73d (vedi daw_recorder).

La tabella segue `PATCH_PARAMS` di crates/dsp/src/patch.rs del repo Mug-73 (stesso ordine = stesso indice:
non riordinare, aggiungere in coda). Un test (tests/test_automation_record.py) ne controlla la coerenza interna.
"""

MUG73_NRPN_MSB = 73           # CC99 che marca i gruppi di Mug-73 (le NRPN di altri strumenti passano com'erano)
NRPN_MSB, NRPN_LSB, DATA_MSB, DATA_LSB = 99, 98, 6, 38

# (id nella pagina, minimo, massimo, solo interi)
PARAMS = (
    ('tune', -2.0, 2.0, 0),
    ('poly', 0.0, 1.0, 1),
    ('voices', 2.0, 8.0, 1),
    ('glide', 0.0, 1.0, 0),
    ('modMix', 0.0, 1.0, 0),
    ('lfoRate', 0.0, 1.0, 0),
    ('lfoW', 0.0, 4.0, 1),
    ('lfoSync', 0.0, 1.0, 1),
    ('lfoDiv', 0.0, 8.0, 1),
    ('lfoMix', 0.0, 10.0, 0),
    ('lfoPwm', 0.0, 10.0, 0),
    ('lfoRes', 0.0, 10.0, 0),
    ('o3mod', 0.0, 1.0, 1),
    ('oscMod', 0.0, 1.0, 1),
    ('o3kbd', 0.0, 1.0, 1),
    ('r1', 0.0, 5.0, 1),
    ('r2', 0.0, 5.0, 1),
    ('r3', 0.0, 5.0, 1),
    ('f2', -7.0, 7.0, 0),
    ('f3', -7.0, 7.0, 0),
    ('w1', 0.0, 5.0, 1),
    ('w2', 0.0, 5.0, 1),
    ('w3', 0.0, 5.0, 1),
    ('m1', 0.0, 10.0, 0),
    ('m2', 0.0, 10.0, 0),
    ('m3', 0.0, 10.0, 0),
    ('mn', 0.0, 10.0, 0),
    ('s1', 0.0, 1.0, 1),
    ('s2', 0.0, 1.0, 1),
    ('s3', 0.0, 1.0, 1),
    ('sn', 0.0, 1.0, 1),
    ('xl', 0.0, 10.0, 0),
    ('xd', 0.0, 1.0, 1),
    ('drive', 0.0, 10.0, 0),
    ('pink', 0.0, 1.0, 1),
    ('cutoff', 0.0, 1.0, 0),
    ('emph', 0.0, 10.0, 0),
    ('contour', 0.0, 10.0, 0),
    ('kbd1', 0.0, 1.0, 1),
    ('kbd2', 0.0, 1.0, 1),
    ('filtMod', 0.0, 1.0, 1),
    ('fA', 0.0, 1.0, 0),
    ('fD', 0.0, 1.0, 0),
    ('fS', 0.0, 10.0, 0),
    ('fR', 0.0, 1.0, 0),
    ('aA', 0.0, 1.0, 0),
    ('aD', 0.0, 1.0, 0),
    ('aS', 0.0, 10.0, 0),
    ('aR', 0.0, 1.0, 0),
    ('lfoCut', 0.0, 10.0, 0),
    ('lfoPit', 0.0, 10.0, 0),
    ('lfoAmp', 0.0, 10.0, 0),
    ('vol', 0.0, 10.0, 0),
    ('a440', 0.0, 1.0, 1),
    ('legato', 0.0, 1.0, 1),
    ('uni', 0.0, 1.0, 1),
    ('detune', 0.0, 10.0, 0),
    ('spread', 0.0, 10.0, 0),
    ('drift', 0.0, 10.0, 0),
    ('fb', 0.0, 10.0, 0),
    ('dOn', 0.0, 1.0, 1),
    ('dType', 0.0, 2.0, 1),
    ('dDrive', 0.0, 10.0, 0),
    ('dTone', 0.0, 10.0, 0),
    ('dLevel', 0.0, 10.0, 0),
    ('cOn', 0.0, 1.0, 1),
    ('cRate', 0.0, 1.0, 0),
    ('cDepth', 0.0, 10.0, 0),
    ('cMix', 0.0, 10.0, 0),
    ('cMode', 0.0, 1.0, 1),
    ('rOn', 0.0, 1.0, 1),
    ('rSpeed', 0.0, 2.0, 1),
    ('rBal', 0.0, 10.0, 0),
    ('rSpread', 0.0, 10.0, 0),
    ('rInertia', 0.0, 10.0, 0),
    ('eOn', 0.0, 1.0, 1),
    ('eMode', 0.0, 1.0, 1),
    ('eTime', 0.0, 1.0, 0),
    ('eSync', 0.0, 1.0, 1),
    ('eFb', 0.0, 10.0, 0),
    ('eTone', 0.0, 10.0, 0),
    ('eMix', 0.0, 10.0, 0),
    ('eTape', 0.0, 1.0, 1),
    ('vOn', 0.0, 1.0, 1),
    ('vDecay', 0.0, 1.0, 0),
    ('vPre', 0.0, 1.0, 0),
    ('vDamp', 0.0, 10.0, 0),
    ('vMix', 0.0, 10.0, 0),
    ('vType', 0.0, 1.0, 1),
    ('kOn', 0.0, 1.0, 1),
    ('kThr', 0.0, 10.0, 0),
    ('kRat', 0.0, 10.0, 0),
    ('kSpd', 0.0, 10.0, 0),
    ('kGain', 0.0, 10.0, 0),
    ('kMix', 0.0, 10.0, 0),
    ('qOn', 0.0, 1.0, 1),
    ('qLo', -10.0, 10.0, 0),
    ('qMid', -10.0, 10.0, 0),
    ('qHi', -10.0, 10.0, 0),
    ('pOn', 0.0, 1.0, 1),
    ('pMode', 0.0, 1.0, 1),
    ('pRate', 0.0, 1.0, 0),
    ('pDepth', 0.0, 10.0, 0),
    ('pFb', 0.0, 10.0, 0),
    ('pMix', 0.0, 10.0, 0),
    ('arpOn', 0.0, 1.0, 1),
    ('arpHold', 0.0, 1.0, 1),
    ('arpMode', 0.0, 4.0, 1),
    ('arpOct', 0.0, 3.0, 1),
    ('arpBpm', 40.0, 240.0, 1),
    ('arpDiv', 0.0, 5.0, 1),
    ('arpGate', 0.0, 10.0, 0),
    ('arpSwing', 0.0, 10.0, 0),
    ('seqLen', 1.0, 16.0, 1),
    ('seqDiv', 0.0, 5.0, 1),
    ('seqDir', 0.0, 3.0, 1),
    ('seqGate', 0.0, 10.0, 0),
    ('ol', 0.0, 10.0, 0),
    ('velAcc', 0.0, 1.0, 1),
    ('seqPlay', 0.0, 1.0, 1),
)
INDEX = {p[0]: i for i, p in enumerate(PARAMS)}


def encode(param_id, value):
    """(indice, valore a 14 bit) per un parametro della pagina, o None se sconosciuto / non numerico."""
    i = INDEX.get(param_id)
    if i is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    _, lo, hi, _ = PARAMS[i]
    if value != value:                      # NaN
        return None
    frac = (min(max(float(value), lo), hi) - lo) / (hi - lo)
    return i, int(round(frac * 16383))


def decode(index, v14):
    """(id, valore in unita' della pagina) da indice e valore a 14 bit; None se l'indice non esiste."""
    if not 0 <= index < len(PARAMS):
        return None
    pid, lo, hi, is_int = PARAMS[index]
    value = lo + (hi - lo) * min(max(v14, 0), 16383) / 16383
    return pid, (float(round(value)) if is_int else round(value, 5))


def group_bytes(channel, index, v14):
    """I 4 messaggi (byte grezzi) del gruppo, sul canale della traccia."""
    c = 0xB0 | (channel & 0x0F)
    return [[c, NRPN_MSB, MUG73_NRPN_MSB], [c, NRPN_LSB, index], [c, DATA_MSB, v14 >> 7], [c, DATA_LSB, v14 & 0x7F]]


def group_at(events, i, n=None):
    """Se events[i:i+4] (entro i primi `n` eventi) e' un gruppo Mug-73 completo ((beat, byte)) ritorna
    (indice, v14), altrimenti None."""
    if i + 3 >= (len(events) if n is None else n):
        return None
    d0 = events[i][1]
    if len(d0) < 3 or d0[1] != NRPN_MSB or d0[2] != MUG73_NRPN_MSB:
        return None
    beat = events[i][0]
    g = [events[i + k][1] for k in range(4)]
    for k, (cc) in enumerate((NRPN_MSB, NRPN_LSB, DATA_MSB, DATA_LSB)):
        d = g[k]
        if len(d) < 3 or (d[0] & 0xF0) != 0xB0 or d[1] != cc or events[i + k][0] != beat:
            return None
    if g[0][2] != MUG73_NRPN_MSB or g[1][2] >= len(PARAMS):
        return None
    return g[1][2], (g[2][2] << 7) | g[3][2]
