"""Riverbero dell'uscita principale: valori, validazione e invio a matrev.

matrev (home/matteo/mateq) e' un client JACK stereo come mateq (vedi eq_link.py): jack_routes.py lo mette sul
percorso del segnale dopo l'EQ, sulla coppia `reverb_pair` (predefinita "1,2"). Si controlla con un datagramma UDP
su 127.0.0.1: cinque numeri da 0 a 1: mix, decay, damp, pre (pre-delay, da 0 a 100 ms) e lowcut (taglio dei bassi della coda, da 20 a 500 Hz). Nessuna risposta, nessuna connessione: un datagramma perso lo
corregge il successivo, e a ogni avvio startfluid.sh passa a matrev i valori salvati.

Salvataggio in last_state.json, chiave `reverb`: {"enabled": false, "mix": 0.15, "decay": 0.5, "damp": 0.5, "pre": 0.25, "lowcut": 0.55}.
Spento di fabbrica. Il progetto lo salva nel suo blocco `sound.fx.reverb` e lo riapplica all'apertura; le scene non lo toccano.
Parte pura provata in tests/test_rev_link.py.
"""

import socket

PARAMS = ('mix', 'decay', 'damp', 'pre', 'lowcut')
PRE_MAX_MS = 100
LOWCUT_MIN_HZ, LOWCUT_MAX_HZ = 20, 500     # lowcut 0 - 1 = taglio dei bassi della coda, scala logaritmica
UDP_HOST = '127.0.0.1'
UDP_PORT = 7392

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


def message(values):
    """Datagramma per matrev: "mix decay damp pre lowcut\\n"."""
    return ('%g %g %g %g %g\n' % tuple(values.get(k, DEFAULT[k]) for k in PARAMS)).encode('ascii')


def send(values, port=UDP_PORT, sock_factory=socket.socket):
    """Manda i valori a matrev. -> True se il datagramma e' partito (non vuol dire che matrev lo abbia ricevuto)."""
    try:
        s = sock_factory(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.sendto(message(values), (UDP_HOST, port))
        finally:
            s.close()
        return True
    except OSError:
        return False
