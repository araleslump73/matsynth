"""Stili del Ritmo della chitarra: lo schema della mano destra per ogni metro, l'accordo messo come lo suona un
chitarrista (voicing) e cosa suona ogni passo. Modulo puro: niente I/O, niente thread (lo usano strum.py e i test).

Uno schema e' una stringa, un carattere per passo della battuta: la lunghezza decide la griglia (8 in 4/4 = crome,
16 = semicrome, 12 = terzine). Piu' stringhe = un giro di piu' battute. Passi:

    D d   pennata giu' su tutte le corde (maiuscola = accentata)
    U u   pennata su, sulle corde alte (U quattro corde, u tre)
    X x   pennata stoppata: la mano smorza le corde, si sente il colpo
    c     "chick": accordo senza il basso, giu' (il country, il valzer)
    k     skank: tre corde alte, corto (il levare del reggae)
    B A   basso col pollice: la fondamentale (B) e il basso alternato (A)
    1 2 3 un dito: indice, medio, anulare sulle tre corde alte dell'accordo
    T     indice, medio e anulare insieme (bossa)
    P     pollice e anulare insieme (il primo passo del Travis)
    R     rasgueado: quattro dita che aprono una dopo l'altra, giu'
    .     pausa (la mano va, non tocca)

I metri senza schema scritto (5/4, 7/8, 11/8...) si fanno a gruppi da 2 e 3 pulsazioni con le cellule dello stile.
"""

import meter as meter_mod
import strum_user

# chiave della parte 119: numero dello stile (1..len). Le fasce di prima (Ripeti, 16-127 a passi di 16) si leggono
# ancora: LEGACY le traduce.
STYLE_KEY = '119'
STRUM_CELLS = {4: {2: 'D.du', 3: 'D.dudu'}, 8: {2: 'Du', 3: 'Ddu'}}
FINGER_CELLS = {4: {2: 'B123', 3: 'B12321'}, 8: {2: 'B2', 3: 'B21'}}
BOOM_CELLS = {4: {2: 'B.cu', 3: 'B.c.c.'}, 8: {2: 'Bc', 3: 'Bcc'}}

# id, famiglia (strum = plettro, finger = dita), velocita' della pennata consigliata (0-127, come il comando 87),
# schemi per metro, cellule per i metri dispari, passo d'inizio (se si attacca su una pausa)
STYLES = (
    {'id': 'drums', 'family': 'follow'},
    {'id': 'rock', 'family': 'strum', 'speed': 96,
     'pat': {'4/4': ['duDuduDu'], '3/4': ['Dududu'], '2/4': ['duDu'], '6/8': ['DduDdu'],
             '12/8': ['DduDduDduDdu']}},
    {'id': 'pop', 'family': 'strum', 'speed': 84,
     'pat': {'4/4': ['D.dU.Udu'], '3/4': ['D.dUdu'], '2/4': ['D.dU'], '6/8': ['D.uDdu'], '12/8': ['D.uDduD.uDdu']}},
    {'id': 'ballad', 'family': 'strum', 'speed': 60,
     'pat': {'4/4': ['D..u.udu'], '3/4': ['D..udu'], '2/4': ['D.du'], '6/8': ['D.ud.u'], '12/8': ['D.ud.uD.ud.u']}},
    {'id': 'folk', 'family': 'strum', 'speed': 80,
     'pat': {'4/4': ['B.dUA.dU'], '3/4': ['B.dUdU', 'A.dUdU'], '2/4': ['B.dU', 'A.dU'], '6/8': ['BduAdu'],
             '12/8': ['BduAduBduAdu']},
     'cells': {4: {2: 'B.dU', 3: 'B.dUdU'}, 8: {2: 'Bu', 3: 'Bdu'}}},
    {'id': 'country', 'family': 'strum', 'speed': 92,
     'pat': {'4/4': ['B.cuA.cu'], '3/4': ['B.c.c.', 'A.c.c.'], '2/4': ['B.cu', 'A.cu'], '6/8': ['B.cA.c'],
             '12/8': ['B.cA.cB.cA.c']},
     'cells': BOOM_CELLS},
    {'id': 'waltz', 'family': 'strum', 'speed': 72,
     'pat': {'3/4': ['B.c.c.', 'A.c.c.'], '6/8': ['BccAcc'], '4/4': ['B.c.A.c.'], '2/4': ['B.c.', 'A.c.']},
     'cells': BOOM_CELLS},
    {'id': 'reggae', 'family': 'strum', 'speed': 110,
     'pat': {'4/4': ['..k...k.'], '3/4': ['..k.k.'], '2/4': ['..k.'], '6/8': ['.kk.kk'], '12/8': ['.kk.kk.kk.kk']},
     'cells': {4: {2: '..k.', 3: '..k.k.'}, 8: {2: '.k', 3: '.kk'}}, 'start': 'k'},
    {'id': 'funk', 'family': 'strum', 'speed': 110,
     'pat': {'4/4': ['D.duXudu.ud.XudU'], '3/4': ['D.duXudu.udU'], '2/4': ['D.duXudU'], '6/8': ['D.xuduX.xudu']},
     'cells': {4: {2: 'D.duXudu', 3: 'D.duXudu.udU'}, 8: {2: 'D.Xu', 3: 'D.Xudu'}}},
    {'id': 'blues', 'family': 'strum', 'speed': 88,
     'pat': {'4/4': ['d.uD.ud.uD.u'], '3/4': ['D.ud.ud.u'], '2/4': ['d.uD.u'], '6/8': ['D.ud.u'],
             '12/8': ['d.uD.ud.uD.u']},
     'cells': {4: {2: 'd.uD.u', 3: 'D.ud.ud.u'}, 8: {2: 'Du', 3: 'D.u'}}},
    {'id': 'arpeggio', 'family': 'finger', 'speed': 70,
     'pat': {'4/4': ['B123A321'], '3/4': ['B12321'], '2/4': ['B123'], '6/8': ['B12321'], '12/8': ['B12321A12321']},
     'cells': FINGER_CELLS},
    {'id': 'travis', 'family': 'finger', 'speed': 70,
     'pat': {'4/4': ['P2A1B2A1'], '3/4': ['P2A1B2'], '2/4': ['P2A1'], '6/8': ['P21A21'], '12/8': ['P21A21B21A21']},
     'cells': {4: {2: 'P2A1', 3: 'P2A1B2'}, 8: {2: 'P2', 3: 'P21'}}},
    {'id': 'bossa', 'family': 'finger', 'speed': 70,
     'pat': {'4/4': ['P.T.BT.T', 'B.T.B.T.'], '2/4': ['P.T.', 'BT.T'], '3/4': ['P.T.BT', 'B.T.B.'],
             '6/8': ['P.TBT.']},
     'cells': {4: {2: 'P.TT', 3: 'P.TBT.'}, 8: {2: 'PT', 3: 'P.T'}}},
    {'id': 'rumba', 'family': 'strum', 'speed': 104, 'chuck': 'palm',
     'pat': {'4/4': ['D.XudUXu', 'R.XudUXu'], '2/4': ['D.Xu', 'dUXu'], '3/4': ['D.XudU'], '6/8': ['D.XdUX']},
     'cells': {4: {2: 'D.Xu', 3: 'D.XudU'}, 8: {2: 'DX', 3: 'D.X'}}},
    {'id': 'rasgueado', 'family': 'strum', 'speed': 104,
     'pat': {'4/4': ['R.dUR.dU'], '3/4': ['R.dUd.'], '2/4': ['R.dU'], '6/8': ['R.uR.u'], '12/8': ['R.uR.uR.uR.u']},
     'cells': {4: {2: 'R.dU', 3: 'R.dUdU'}, 8: {2: 'Ru', 3: 'R.u'}}},
)
BY_ID = {s['id']: s for s in STYLES}
USER = {}      # valore della chiave 119 -> id dei tuoi strumming (set_user)
IDS = tuple(s['id'] for s in STYLES)
LEGACY = {16: 'rock', 32: 'folk', 48: 'pop', 64: 'rock', 80: 'reggae', 96: 'waltz', 112: 'ballad'}   # fasce di Ripeti
# lo stile della batteria (drum_patterns / drummer.STYLES) -> quello della chitarra che ci sta sopra
FROM_DRUMS = {'rock': 'rock', 'hardrock': 'rock', 'metal': 'rock', 'punk': 'rock', 'pop': 'pop', 'ballad': 'ballad',
              'dance': 'funk', 'funk': 'funk', 'soul': 'funk', 'rnb': 'ballad', 'hiphop': 'funk', 'gospel': 'ballad',
              'blues': 'blues', 'jazz': 'blues', 'country': 'country', 'neworleans': 'blues', 'reggae': 'reggae',
              'bossa': 'bossa', 'samba': 'bossa', 'afrocuban': 'rumba', 'afrobeat': 'funk', 'middleeastern': 'rumba',
              'shuffle': 'blues', 'halftime': 'blues', 'slowrock': 'ballad', 'prog': 'rock', 'disco': 'funk',
              'motown': 'pop', 'trap': 'ballad', 'dnb': 'funk', 'reggaeton': 'reggae', 'tarantella': 'folk',
              'cumbia': 'reggae', 'tango': 'rasgueado'}
DRUMS_FALLBACK = 'pop'

PACES = ('half', 'normal', 'double')
STRUM_TOKENS = frozenset('DdUuXxckR')
SOUNDING = frozenset('DdUuXxckBA123TPR')


def style_of(v, synced=False):
    """Lo stile dal valore della chiave 119 (None = nessuno: la chitarra suona ogni accordo una volta). `synced`: il
    comando "a tempo" del vecchio Ripeti e' acceso, i valori alti sono le sue fasce e non i tuoi strumming."""
    v = int(v or 0)
    if v <= 0:
        return None
    if not synced and v in USER:
        return USER[v]
    if v in LEGACY or (v >= 16 and v - v % 16 in LEGACY):
        return LEGACY[v - v % 16]
    return IDS[v - 1] if v <= len(IDS) else None


def value_of(style_id):
    """Il valore della chiave 119 per lo stile."""
    return IDS.index(style_id) + 1


def set_user(entries):
    """I tuoi strumming (strum_user), al posto di quelli di prima. Uno cancellato non si sceglie piu' ma resta in BY_ID:
    il router puo' starlo suonando."""
    global USER
    user = {}
    for e in entries:
        sid = 'u%d' % e['value']
        BY_ID[sid] = {'id': sid, 'family': strum_user.family_of(e['bars']), 'speed': e['speed'], 'meter': e['meter'],
                      'pat': {e['meter']: [b['g'] for b in e['bars']]},
                      'force': {e['meter']: [b['f'] for b in e['bars']]}}
        user[e['value']] = sid
    USER = user
    _cache.clear()


def level_of(ch):
    """La forza scritta nella riga ('1'..'9' = 20%..100%), o None = quella della lettera."""
    return (int(ch) + 1) / 10.0 if ch in '123456789' and ch else None


def forces(style_id, m, bar, pace='normal'):
    """La riga della forza della battuta, lunga come bar_tokens; '' se lo stile non ne ha in questo metro."""
    f = BY_ID[style_id].get('force')
    cyc = f.get(f'{m.num}/{m.den}') if f and not m.groups else None
    return _pick(cyc, bar, pace) if cyc else ''


def pace_of(v):
    """Andatura dalla chiave 20 (0-127, assente = 64): meta', normale, doppia."""
    v = 64 if v is None else int(v)
    return 'half' if v < 43 else 'normal' if v < 85 else 'double'


def from_drums(drum_style):
    return FROM_DRUMS.get(drum_style or '', DRUMS_FALLBACK)


def _groups(m):
    """Gruppi di pulsazioni per costruire una battuta senza schema: quelli del metro, i gruppi da 4 in 2+2."""
    if m.groups:
        gs = list(m.groups)
    elif m.den <= 4:
        n = m.num
        gs = [2] * (n // 2) if n % 2 == 0 else [2] * ((n - 3) // 2) + [3] if n >= 3 else [n]
    else:
        gs = m.effective_groups
    out = []
    for g in gs:
        while g > 3:
            out.append(2)
            g -= 2
        out.append(g)
    return out


def _built(style, m):
    cells = style.get('cells') or (FINGER_CELLS if style['family'] == 'finger' else STRUM_CELLS)
    c = cells[4 if m.den <= 4 else 8]
    out = []
    for i, g in enumerate(_groups(m)):
        cell = c.get(g) or (c[2][:len(c[2]) // 2] if g == 1 else c[3])
        if i:        # i gruppi dopo il primo: niente accento di battuta, il basso alterna
            head = {'D': 'd', 'P': 'B', 'R': 'D'}.get(cell[0], cell[0])
            if head == 'B' and i % 2:
                head = 'A'
            cell = head + cell[1:]
        out.append(cell)
    return ''.join(out)


_cache = {}


def cycle(style_id, m):
    """Le battute del giro dello stile nel metro m: [stringa per battuta]."""
    key = (style_id, m)
    got = _cache.get(key)
    if got is None:
        style = BY_ID[style_id]
        pat = style['pat'].get(f'{m.num}/{m.den}') if not m.groups else None
        got = _cache[key] = list(pat) if pat else [_built(style, m)]
    return got


def bar_tokens(style_id, m, bar, pace='normal'):
    """I passi della battuta numero `bar` (da 0): una stringa, un carattere per passo."""
    return _pick(cycle(style_id, m), bar, pace)


def _pick(cyc, bar, pace):
    nb = len(cyc)
    if pace == 'double':
        return cyc[(2 * bar) % nb] + cyc[(2 * bar + 1) % nb]
    if pace == 'half':
        s = cyc[(bar // 2) % nb]
        if len(s) % 2 == 0:
            h = len(s) // 2
            return s[:h] if bar % 2 == 0 else s[h:]
    return cyc[bar % nb]


def preview(style_id, m=meter_mod.DEFAULT):
    """Lo schema da disegnare nella scheda (prima battuta del giro, o le prime due)."""
    return cycle(style_id, m)


# ── l'accordo come lo mette un chitarrista ──

TUNING = (40, 45, 50, 55, 59, 64)   # Mi La Re Sol Si Mi
_vcache = {}


def voicing(notes):
    """Le note tenute -> l'accordo sulla chitarra, dal basso all'acuto (una nota per corda, al piu' sei).

    Il basso e' la nota piu' grave suonata (i rivolti restano); le altre corde prendono le note dell'accordo in prima
    posizione con le corde a vuoto se si puo', altrimenti in una posizione piu' su (barre'). Una o nessuna nota, o un
    accordo che non entra in una mano: le note come sono."""
    notes = sorted(set(int(n) for n in notes))
    if len(notes) < 2:
        return notes
    pcs = frozenset(n % 12 for n in notes)
    if len(pcs) < 2 or len(pcs) > 6:
        return notes
    key = (pcs, notes[0] % 12)
    if key not in _vcache:
        _vcache[key] = _best(pcs, notes[0] % 12)
    return list(_vcache[key]) if _vcache[key] else notes


def _best(pcs, bass):
    best, best_score = None, None
    for pos in range(0, 10):
        frets = range(0, 4) if pos == 0 else range(pos, pos + 4)
        for b in range(0, 3):                       # il basso sul Mi, sul La o sul Re
            opts = []
            ok = True
            for s in range(b, 6):
                o = [f for f in frets if (TUNING[s] + f) % 12 in pcs]
                if s == b:
                    o = [f for f in o if (TUNING[s] + f) % 12 == bass]
                if not o:
                    ok = False
                    break
                opts.append(o)
            if not ok:
                continue
            for combo in _product(opts):
                sc = _score(combo, b, pos, pcs)
                if sc is not None and (best_score is None or sc > best_score):
                    best, best_score = tuple(TUNING[b + i] + f for i, f in enumerate(combo)), sc
    return best


def _product(opts):
    out = [()]
    for o in opts:
        out = [p + (f,) for p in out for f in o]
    return out


def _score(combo, b, pos, pcs):
    fretted = [f for f in combo if f > 0]
    if fretted:
        lo, hi = min(fretted), max(fretted)
        if hi - lo > 3:
            return None
        if len([f for f in fretted if f > lo]) + 1 > 4:      # quattro dita (il primo puo' fare il barre')
            return None
    got = {(TUNING[b + i] + f) % 12 for i, f in enumerate(combo)}
    fifth = (TUNING[b] + combo[0] + 7) % 12          # la quinta del basso si puo' lasciare fuori (C7 = x32310)
    missing = sum(1.5 if p == fifth else 10 for p in pcs - got)
    span = max(fretted) - min(fretted) if fretted else 0
    return (-missing + 1.0 * len(combo) + 0.35 * sum(1 for f in combo if f == 0) - 0.25 * pos - 0.15 * span
            - 0.5 * max(0, span - 2) - (0.8 if combo[0] > 0 and len(combo) > 1 and combo[1] == 0 else 0))


# ── cosa suona un passo ──

# forza di ogni passo (rispetto alla velocity dell'accordo suonato)
LEVEL = {'D': 1.0, 'd': 0.8, 'U': 0.82, 'u': 0.62, 'X': 0.55, 'x': 0.4, 'c': 0.72, 'k': 0.8, 'B': 0.92, 'A': 0.8,
         '1': 0.62, '2': 0.64, '3': 0.68, 'T': 0.66, 'P': 0.92, 'R': 1.0}
SHORT_S = {'X': 0.035, 'x': 0.035, 'k': 0.09}      # quanto suona un passo corto (stoppata, skank)


def strings_of(tok, v):
    """Le note di `v` (voicing dal basso) che il passo tocca, nell'ordine in cui le prende la mano/le dita, e la
    direzione (True = giu'). Le pennate in su vanno dall'acuto, le dita insieme partono insieme."""
    n = len(v)
    if not n:
        return [], True
    if tok in 'DdXxR':
        return list(v), True
    if tok == 'U':
        return list(reversed(v[-4:])), False
    if tok == 'u':
        return list(reversed(v[-3:])), False
    if tok == 'c':
        return list(v[1:] if n > 3 else v), True
    if tok == 'k':
        return list(v[-3:]), True
    if tok == 'B':
        return [v[0]], True
    if tok == 'A':
        return [v[1] if n > 3 else v[0]], True
    if tok in '123':
        return [v[max(0, n - 4 + int(tok))]], True
    if tok == 'T':
        return list(v[-3:]), True
    if tok == 'P':
        return [v[0], v[-1]], True
    return [], True


def ghost(tok, family):
    """Il passo da suonare mentre le dita cambiano accordo (niente note tenute): col plettro la mano passa e smorza,
    con le dita si finisce il giro sull'accordo di prima."""
    if family == 'finger':
        return tok
    return 'x' if tok in STRUM_TOKENS else '.'
