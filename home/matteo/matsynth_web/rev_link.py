"""Riverbero: valori e validazione (le istanze, i collegamenti e l'invio a matfx stanno in fx_link.py).

Parametri di un'istanza riverbero, tutti da 0 a 1: mix (livello della coda; in un send e' il livello di ritorno),
decay, damp, pre (pre-delay, da 0 a 100 ms) e lowcut (taglio dei bassi della coda, da 20 a 500 Hz). Il vecchio stato
(last_state.json, chiave `reverb`: {"enabled", "mix", ...}) si legge ancora, per la migrazione a `fx`.
Parte pura provata in tests/test_rev_link.py.
"""

PARAMS = ('mix', 'decay', 'damp', 'pre', 'lowcut')
PRE_MAX_MS = 100
LOWCUT_MIN_HZ, LOWCUT_MAX_HZ = 20, 500     # lowcut 0 - 1 = taglio dei bassi della coda, scala logaritmica

DEFAULT = {'enabled': False, 'mix': 0.15, 'decay': 0.5, 'damp': 0.5, 'pre': 0.25, 'lowcut': 0.55}


def _unit(v):
    """Numero valido da 0 a 1 (arrotondato a 3 decimali) o None. I booleani non sono numeri."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    if not 0 <= v <= 1:
        return None
    return round(float(v), 3)


def view(state):
    """Valori salvati con i predefiniti per quanto manca o non e' valido."""
    out = dict(DEFAULT)
    saved = state.get('reverb') if isinstance(state, dict) else None
    if isinstance(saved, dict):
        for k in PARAMS:
            v = _unit(saved.get(k))
            if v is not None:
                out[k] = v
        if isinstance(saved.get('enabled'), bool):
            out['enabled'] = saved['enabled']
    return out


def update(data):
    """Corpo di POST /api/reverb -> (valori da cambiare, None) oppure (None, messaggio).
    Chiavi: mix/decay/damp da 0 a 1, enabled (bool), save (bool, la gestisce il chiamante)."""
    if not isinstance(data, dict):
        return None, 'atteso un oggetto {mix, decay, damp}'
    out = {}
    for k, v in data.items():
        if k in PARAMS:
            n = _unit(v)
            if n is None:
                return None, f'{k}: numero da 0 a 1'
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
