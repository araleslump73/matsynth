"""I tuoi strumming: schemi del Ritmo scritti dall'utente (editor strum_editor.js), nella notazione di strum_styles
piu' una riga della forza. Modulo senza stato: controlla le voci e legge il file; lo scrive app.py.

Voce: {value, name, meter: '4/4', speed: 0..127, bars: [{g, f}]}. `g` e' il gesto, un carattere per passo (come negli
stili di fabbrica); `f` la forza, lunga uguale: '1'..'9' (dal 20% al 100%) o '.' (quella della lettera). `value` e' il
valore della chiave 119 che sceglie lo stile; i multipli di 16 restano alle fasce del vecchio "Ripeti"."""

import json

FORMAT = 'matsynth-strum'
MAX_STYLES = 32
MAX_BARS = 4
NAME_MAX = 24
VALUES = tuple(v for v in range(17, 128) if v % 16)
METERS = {'4/4': (8, 12, 16), '3/4': (6, 9, 12), '2/4': (4, 6, 8), '6/8': (6, 12), '12/8': (12,),
          '5/4': (10, 20), '7/8': (7, 14)}
GESTURES = frozenset('DdUuXxckBA123TPR.')
FINGER = frozenset('BA123TP.')
FORCES = frozenset('123456789.')


def family_of(bars):
    """'finger' se lo schema usa solo pollice e dita, altrimenti 'strum' (plettro)."""
    return 'finger' if all(set(b['g']) <= FINGER for b in bars) else 'strum'


def clean(data):
    """-> (voce senza value, None) o (None, motivo)."""
    if not isinstance(data, dict):
        return None, 'corpo JSON atteso'
    name = data.get('name')
    name = ' '.join(name.split()) if isinstance(name, str) else ''
    if not name or len(name) > NAME_MAX:
        return None, 'nome da 1 a %d caratteri' % NAME_MAX
    meter = data.get('meter')
    if not isinstance(meter, str) or meter not in METERS:
        return None, 'metro non previsto'
    speed = data.get('speed')
    if not isinstance(speed, int) or isinstance(speed, bool) or not 0 <= speed <= 127:
        return None, 'velocita\' 0..127'
    bars = data.get('bars')
    if not isinstance(bars, list) or not 1 <= len(bars) <= MAX_BARS:
        return None, 'da 1 a %d battute' % MAX_BARS
    out, n = [], None
    for b in bars:
        g, f = (b.get('g'), b.get('f')) if isinstance(b, dict) else (None, None)
        if not isinstance(g, str) or not isinstance(f, str) or len(g) != len(f):
            return None, 'battuta: gesto e forza della stessa lunghezza'
        if len(g) not in METERS[meter] or (n is not None and len(g) != n):
            return None, 'numero di passi non previsto per il metro'
        if not set(g) <= GESTURES or not set(f) <= FORCES:
            return None, 'segno sconosciuto'
        n = len(g)
        out.append({'g': g, 'f': f})
    return {'name': name, 'meter': meter, 'speed': speed, 'bars': out}, None


def read(path):
    """-> (voci, prossimo valore). File assente o rovinato: nessuno stile."""
    try:
        with open(path, encoding='utf-8') as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return [], VALUES[0]
    if not isinstance(doc, dict) or not isinstance(doc.get('styles'), list):
        return [], VALUES[0]
    items, seen = [], set()
    for e in doc['styles']:
        c, _bad = clean(e)
        v = e.get('value') if isinstance(e, dict) else None
        if c and v in VALUES and v not in seen:
            seen.add(v)
            items.append(dict(c, value=v))
    nxt = doc.get('next')
    return items[:MAX_STYLES], nxt if nxt in VALUES else VALUES[0]


def document(items, nxt):
    return {'format': FORMAT, 'version': 1, 'next': nxt, 'styles': items}


def save(items, nxt, data):
    """Crea (senza `value`) o sostituisce uno stile. -> (voci, prossimo, voce, None) o (items, nxt, None, motivo).
    Un valore cancellato torna in uso il piu' tardi possibile: un brano vecchio non cambia ritmo all'improvviso."""
    entry, bad = clean(data)
    if bad:
        return items, nxt, None, bad
    value = data.get('value')
    used = {e['value'] for e in items}
    if value is None:
        if len(items) >= MAX_STYLES:
            return items, nxt, None, 'al massimo %d strumming tuoi' % MAX_STYLES
        i = VALUES.index(nxt)
        value = next(v for v in VALUES[i:] + VALUES[:i] if v not in used)
        nxt = VALUES[(VALUES.index(value) + 1) % len(VALUES)]
        entry['value'] = value
        return items + [entry], nxt, entry, None
    if value not in used:
        return items, nxt, None, 'strumming sconosciuto'
    entry['value'] = value
    return [entry if e['value'] == value else e for e in items], nxt, entry, None
