"""Equalizzatore a 3 bande dell'uscita principale: valori, validazione e invio a mateq.

mateq (home/matteo/mateq) e' un client JACK che sta tra le sorgenti (FluidSynth, Mug-73) e le uscite della scheda
(jack_routes.py lo inserisce sulla coppia `eq_pair`). Si controlla con un datagramma UDP su 127.0.0.1: tre numeri,
i dB di basso (shelf 100 Hz), medio (campana 1 kHz) e alto (shelf 8 kHz). Nessuna risposta, nessuna connessione:
un datagramma perso lo corregge il successivo, e a ogni avvio startfluid.sh passa a mateq i valori salvati.

Salvataggio in last_state.json, chiave `eq`: {"enabled": true, "low": 0, "mid": 0, "high": 0}. Il progetto lo
salva nel suo blocco `sound.fx.eq` e lo riapplica all'apertura; le scene non lo toccano. Parte pura provata in
tests/test_eq_link.py.
"""

import socket

BANDS = ('low', 'mid', 'high')
MAX_DB = 12
UDP_HOST = '127.0.0.1'
UDP_PORT = 7391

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


def message(values):
    """Datagramma per mateq: "basso medio alto\\n" in dB."""
    return ('%g %g %g\n' % tuple(values.get(b, 0) for b in BANDS)).encode('ascii')


def send(values, port=UDP_PORT, sock_factory=socket.socket):
    """Manda i valori a mateq. -> True se il datagramma e' partito (non vuol dire che mateq lo abbia ricevuto)."""
    try:
        s = sock_factory(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.sendto(message(values), (UDP_HOST, port))
        finally:
            s.close()
        return True
    except OSError:
        return False
