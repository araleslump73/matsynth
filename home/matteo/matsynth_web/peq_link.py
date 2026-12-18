"""EQ parametrico per traccia audio (stile XR18): valori normalizzati e validazione. Parte pura, provata in
tests/test_peq_link.py. Il DSP e' home/matteo/mateq/peq.h (matape: comando `peq <traccia> v1..v18`).

18 valori 0..1 (stesso ordine di peq.h e di peq_curve.js): lc_on, lc_freq, poi per le bande 1..4 type, freq, gain, q.
Una traccia senza `peq` usa il vecchio EQ a 3 bande (`eq`, dB): from_legacy() ne da l'equivalente.
"""
import math

NP = 18

# copia di PEQ_DEFAULT (peq.h)
DEFAULT = (0.0, 0.4628,
           0.25, 0.2311, 0.5, 0.3333,
           0.5, 0.4659, 0.5, 0.4,
           0.5, 0.6990, 0.5, 0.4,
           0.75, 0.8004, 0.5, 0.3333)

_TYPE_LCUT, _TYPE_HCUT = 0, 4
_LEGACY_Q_SHELF = 0.7071
_LEGACY_Q_MID = 0.7


def defaults():
    return list(DEFAULT)


def _num(v):
    """Numero finito in 0..1 o None (i booleani non sono numeri)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (math.inf, -math.inf):
        return None
    return float(v)


def clean(raw):
    """Elenco di valori (anche piu' corto: il resto e' di fabbrica) -> 18 float limitati a 0..1, oppure None se
    non e' un elenco di al piu' 18 numeri."""
    if not isinstance(raw, (list, tuple)) or len(raw) > NP:
        return None
    out = defaults()
    for i, v in enumerate(raw):
        n = _num(v)
        if n is None:
            return None
        out[i] = round(min(1.0, max(0.0, n)), 4)
    return out


def freq_to_v(hz):
    return math.log(hz / 20.0) / math.log(1000.0)


def q_to_v(q):
    return math.log(q / 0.3) / math.log(10.0 / 0.3)


def from_legacy(low, mid, high):
    """EQ a 3 bande (dB, +-12) -> 18 valori che suonano come lui: shelf basso 100 Hz, campana 1 kHz Q 0,7, shelf
    alto 8 kHz, la terza banda piatta, il guadagno su +-15 dB (v = 0,5 + dB / 30)."""
    v = defaults()
    for base, kind, hz, q, db in ((2, 0.25, 100.0, _LEGACY_Q_SHELF, low), (6, 0.5, 1000.0, _LEGACY_Q_MID, mid),
                                  (14, 0.75, 8000.0, _LEGACY_Q_SHELF, high)):
        v[base:base + 4] = [kind, freq_to_v(hz), 0.5 + float(db) / 30.0, q_to_v(q)]
    v[10:14] = [0.5, DEFAULT[11], 0.5, DEFAULT[13]]          # banda 3 piatta
    return [round(min(1.0, max(0.0, x)), 4) for x in v]


def is_flat(values, eps=0.001):
    """Nessun effetto: low cut spento, nessun taglio (passa-alto/basso) e ogni banda a 0 dB."""
    v = clean(values)
    if v is None or v[0] >= 0.5:
        return False
    for b in range(4):
        t, g = v[2 + 4 * b], v[4 + 4 * b]
        if int(t * 4.0 + 0.5) in (_TYPE_LCUT, _TYPE_HCUT) or abs(g - 0.5) > eps:
            return False
    return True


def command(slot, values):
    """Riga per matape."""
    return f'peq {slot} ' + ' '.join(f'{x:.4f}' for x in values)
