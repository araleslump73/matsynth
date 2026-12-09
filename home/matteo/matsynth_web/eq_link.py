"""Equalizzatore a 3 bande: valori e validazione (le istanze, i collegamenti e l'invio a matfx stanno in fx_link.py).

Parametri di un'istanza EQ: low (shelf 100 Hz), mid (campana 1 kHz), high (shelf 8 kHz), in dB da -12 a 12. Il vecchio
stato (last_state.json, chiave `eq`: {"enabled", "low", "mid", "high"}) si legge ancora, per la migrazione a `fx`.
Parte pura provata in tests/test_eq_link.py.
"""

BANDS = ('low', 'mid', 'high')
MAX_DB = 12

DEFAULT = {'enabled': True, 'low': 0, 'mid': 0, 'high': 0}


def _db(v):
    """Numero valido da -12 a 12 (anche decimale) o None. I booleani non sono numeri."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    if not -MAX_DB <= v <= MAX_DB:
        return None
    return int(v) if float(v).is_integer() else round(float(v), 1)


db_value = _db          # la stessa regola vale per l'EQ delle tracce audio (audio_tracks.py)


def view(state):
    """Valori salvati con i predefiniti (EQ acceso, tutto piatto) per quanto manca o non e' valido."""
    out = dict(DEFAULT)
    saved = state.get('eq') if isinstance(state, dict) else None
    if isinstance(saved, dict):
        for b in BANDS:
            v = _db(saved.get(b))
            if v is not None:
                out[b] = v
        if isinstance(saved.get('enabled'), bool):
            out['enabled'] = saved['enabled']
    return out


def update(data):
    """Corpo di POST /api/eq -> (valori da cambiare, None) oppure (None, messaggio).
    Chiavi: low/mid/high in dB (da -12 a 12), enabled (bool), save (bool, la gestisce il chiamante)."""
    if not isinstance(data, dict):
        return None, 'atteso un oggetto {low, mid, high}'
    out = {}
    for k, v in data.items():
        if k in BANDS:
            n = _db(v)
            if n is None:
                return None, f'{k}: numero da -{MAX_DB} a {MAX_DB} dB'
            out[k] = n
        elif k == 'enabled':
            if not isinstance(v, bool):
                return None, 'enabled: vero o falso'
            out[k] = v
        elif k != 'save':
            return None, f'chiave sconosciuta: {k}'
    if not out:
        return None, 'niente da cambiare'
    return out, None


def is_flat(values):
    return all(abs(values.get(b, 0)) < 0.05 for b in BANDS)
