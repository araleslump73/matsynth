"""Stadio Master dell'uscita: volume generale (dB) e limitatore di picco prima delle casse (uscite 1-2).

Vive in matfx (home/matteo/mateq/master.h), quindi non aggiunge processi. Acceso, matfx apre `master_in_L/R` e
`master_out_L/R`: tutto cio' che andrebbe sulle uscite 1 e 2 entra nel Master (le sorgenti con un cavo JACK, gli
effetti dall'interno di matfx) e il Master esce su 1-2. Spento non ha porte e non costa nulla: le sorgenti vanno dritte
come prima. Se matfx non c'e' (non installato, caduto) il Master resta spento da se'.

Stato in last_state.json, chiave `master`: {"on": bool, "db": float, "limit": bool}. Vale per l'impianto (come
`audio_routes`), non per il progetto. Il volume trascinato arriva a matfx con un datagramma ("m <dB> <0|1>") senza
toccare i collegamenti; accendere o spegnere rifa grafo e collegamenti (jack_routes.apply).

Parte pura provata in tests/test_master_link.py; `query` chiede i livelli a matfx (risposta UDP).
"""

import math
import socket

UDP_HOST = '127.0.0.1'
UDP_PORT = 7393                    # quella di matfx (fx_link.UDP_PORT)
DB_MIN, DB_MAX = -40.0, 18.0       # scala del fader (matfx accetta da -60 a +18)
DEFAULT = {'on': False, 'db': 0.0, 'limit': True}
PAIR = '1,2'                       # uscite che passano dal Master
IN_PORTS = ('matfx:master_in_L', 'matfx:master_in_R')
OUT_PORTS = ('matfx:master_out_L', 'matfx:master_out_R')
FLOOR_DB = -90.0                   # livello misurato "silenzio"


def _db(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    return round(min(DB_MAX, max(DB_MIN, float(v))), 1)


def view(state):
    """Valori salvati con i predefiniti per quanto manca o non e' valido."""
    raw = state.get('master') if isinstance(state, dict) else None
    out = dict(DEFAULT)
    if isinstance(raw, dict):
        if isinstance(raw.get('on'), bool):
            out['on'] = raw['on']
        if isinstance(raw.get('limit'), bool):
            out['limit'] = raw['limit']
        d = _db(raw.get('db'))
        if d is not None:
            out['db'] = d
    return out


def update(cur, body):
    """Corpo di POST /api/master -> (nuovi valori, None) oppure (None, messaggio). Chiavi: on, db, limit, save."""
    if not isinstance(body, dict):
        return None, 'atteso un oggetto'
    new = dict(cur)
    changed = False
    for k, v in body.items():
        if k == 'save':
            if not isinstance(v, bool):
                return None, 'save: vero o falso'
            continue
        if k in ('on', 'limit'):
            if not isinstance(v, bool):
                return None, f'{k}: vero o falso'
            new[k] = v
        elif k == 'db':
            d = _db(v)
            if d is None:
                return None, f'db: un numero da {DB_MIN:g} a {DB_MAX:g}'
            new['db'] = d
        else:
            return None, f'chiave sconosciuta: {k}'
        changed = True
    if not changed:
        return None, 'niente da cambiare'
    return new, None


def active(master):
    return bool(isinstance(master, dict) and master.get('on'))


def graph_line(master):
    """Riga M del grafo di matfx, o None col Master spento (matfx vecchi non la conoscono: non si manda)."""
    if not active(master):
        return None
    return f"M 1 {master.get('db', 0.0):g} {1 if master.get('limit', True) else 0}"


def level_message(master):
    return f"m {master.get('db', 0.0):g} {1 if master.get('limit', True) else 0}\n".encode('ascii')


def dest(n, on):
    """Porta JACK per l'uscita fisica `n`: col Master acceso le uscite 1 e 2 diventano i suoi ingressi."""
    if on and n in (1, 2):
        return IN_PORTS[n - 1]
    return f'system:playback_{n}'


def to_db(lin):
    """Lineare -> dB (FLOOR_DB per il silenzio), un decimale."""
    if not isinstance(lin, (int, float)) or lin != lin or lin <= 0:
        return FLOOR_DB
    return round(max(FLOOR_DB, 20 * math.log10(lin)), 1)


def parse_reply(data):
    """"m <acceso> <picco L> <picco R> <guadagno>" -> {'on', 'peak': [dB, dB], 'gr': dB (<= 0)} o None."""
    try:
        parts = data.decode('ascii', 'replace').split()
        if len(parts) != 5 or parts[0] != 'm':
            return None
        on = parts[1] == '1'
        l, r, g = (float(x) for x in parts[2:])
    except (ValueError, AttributeError):
        return None
    return {'on': on, 'peak': [to_db(l), to_db(r)], 'gr': min(0.0, to_db(g)) if g > 0 else FLOOR_DB}


def send_level(master, port=UDP_PORT, sock_factory=socket.socket):
    try:
        s = sock_factory(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.sendto(level_message(master), (UDP_HOST, port))
        finally:
            s.close()
        return True
    except OSError:
        return False


def query(port=UDP_PORT, timeout=0.08, sock_factory=socket.socket):
    """Livelli del Master da matfx (picchi da l'ultima richiesta) -> dict di parse_reply, o None se non risponde."""
    try:
        s = sock_factory(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return None
    try:
        s.settimeout(timeout)
        s.bind((UDP_HOST, 0))
        s.sendto(b'q\n', (UDP_HOST, port))
        data, _ = s.recvfrom(128)
        return parse_reply(data)
    except OSError:
        return None
    finally:
        s.close()
