"""Il database del batterista, pronto per il motore: da drum_patterns.py
ricava per ogni stile e metro i groove, i fill (con le varianti), le intro e i
finali. Tutto deterministico e in cache: si calcola al primo uso di uno stile.

Un colpo e' (posizione in movimenti, corsia, velocity, abbellimento) dove
abbellimento e' 0, 'flam' o 'drag'. Le corsie sono quelle di
drum_patterns.VOICES.
"""

import math

import drum_patterns as P

GRACE = {'L': 'flam', 'D': 'drag'}
_TOMS_UP = {'s': 'h', 'S': 'H', 'L': 'H', 'D': 'H'}
_TO_SNARE = {'h': 's', 'm': 's', 'f': 's', 'H': 'S', 'M': 'S', 'F': 'S', 'T': 'S'}
_SNARE_TOKENS = set('sSgGLD-.')
# Vocabolario a terzine -> dritto, per gli stili ternari nelle famiglie dritte del 3/4.
STRAIGHT_TAG = {'tcore': 'core', 'tsoft': 'soft', 'ttoms': 'toms', 'tpower': 'power'}
_GENERIC = {'core', 'soft', 'toms', 'power', 'tcore', 'tsoft', 'ttoms', 'tpower'}
TIMEKEEPERS = ('h', 'o', 'p', 'r', 'b', 'c', 'ch')
PERCUSSION = ('tb', 'sh', 'cb', 'cv', 'cgh', 'cgm', 'cgl', 'bgh', 'bgl', 'tlh', 'tll', 'agh', 'agl')
CONTOURS = {'cres': (0.7, 1.04), 'flat': (0.95, 0.95), 'dim': (1.0, 0.72), 'swell': (0.42, 1.05)}


def _clean(text):
    return text.replace(' ', '').replace('|', '')


# ── groove ─────────────────────────────────────────────────────────────────

def parse_groove(lanes, grid, beats):
    """{corsia: stringa} -> {'bars': n, 'hits': [[(pos, corsia, velocity, ornamento)] per battuta]}."""
    steps = grid * beats
    parsed, length = [], None
    for key, text in lanes.items():
        text = _clean(text)
        lane, ornament = (key[:-1], True) if key.endswith('_') else (key, False)
        if lane not in P.VOICES:
            raise ValueError(f'corsia sconosciuta: {key}')
        if len(text) % steps:
            raise ValueError(f'corsia {key}: {len(text)} passi, attesi multipli di {steps}')
        length = len(text) if length is None else length
        if len(text) != length:
            raise ValueError(f'corsia {key}: lunghezza diversa dalle altre')
        for i, ch in enumerate(text):
            if ch == '.':
                continue
            if ch not in P.DIGIT_VELOCITY:
                raise ValueError(f'corsia {key}: carattere {ch!r}')
            parsed.append((i, lane, P.DIGIT_VELOCITY[ch], ornament))
    bars = max(1, (length or steps) // steps)
    out = [[] for _ in range(bars)]
    for i, lane, velocity, ornament in sorted(parsed):
        out[i // steps].append(((i % steps) / grid, lane, velocity, ornament))
    return {'bars': bars, 'hits': out}


# ── fill ───────────────────────────────────────────────────────────────────

# Colpi normali (minuscole) dentro il movimento: pieno sul battere, meno sul levare, meno ancora
# sulle suddivisioni piccole. Accenti (maiuscole) e ghost restano come scritti.
_PLAIN = frozenset('shmfkxqjnaeb<')


def _metric(i, div):
    if i % div == 0:
        return 1.0
    if div % 2 == 0 and (2 * i) % div == 0:
        return 0.9
    if div == 6 and i % 2 == 0:
        return 0.9
    return 0.8


def parse_fill(name, score, div, energy, tags, contour):
    tokens = _clean(score)
    if len(tokens) % div:
        raise ValueError(f'fill {name}: {len(tokens)} colpi non stanno in movimenti interi a div {div}')
    if contour not in CONTOURS:
        raise ValueError(f'fill {name}: contorno {contour!r}')
    beats = len(tokens) // div
    lo, hi = CONTOURS[contour]
    hits = []
    for i, token in enumerate(tokens):
        if token not in P.FILL_TOKENS:
            raise ValueError(f'fill {name}: carattere {token!r}')
        progress = i / max(1, len(tokens) - 1)
        scale = (lo + (hi - lo) * progress) * (_metric(i, div) if token in _PLAIN else 1.0)
        for lane, digit in P.FILL_TOKENS[token]:
            velocity = int(min(127, P.DIGIT_VELOCITY[str(digit)] * scale))
            hits.append((i / div, lane, max(1, velocity), 'ghost' if token == 'g' else GRACE.get(token, 0)))
    count = sum(1 for t in tokens if P.FILL_TOKENS[t])
    return {'name': name, 'beats': beats, 'energy': energy, 'tags': frozenset(tags.split()),
            'contour': contour, 'div': div, 'hits': hits, 'score': tokens,
            'density': count / beats}


def _derived(entry):
    """Le orchestrazioni alternative di un fill generico: tutto rullante -> giro
    di tom, giro di tom -> tutto rullante."""
    name, score, div, energy, tags, contour = entry
    tagset = set(tags.split())
    if not tagset & _GENERIC:
        return []
    tokens = _clean(score)
    hits = [i for i, t in enumerate(tokens) if P.FILL_TOKENS.get(t)]
    out = []
    triplet = any(t.startswith('t') for t in tagset)
    if set(tokens) <= _SNARE_TOKENS and len(hits) >= 3:
        chars = list(tokens)
        for rank, i in enumerate(hits):
            p = rank / (len(hits) - 1)
            t = chars[i]
            if p < 0.25 or t in 'gG':
                continue
            tom = 'h' if p < 0.5 else ('m' if p < 0.75 else 'f')
            chars[i] = tom.upper() if t.isupper() else tom
        moved = ''.join(chars)
        if moved != tokens:
            out.append((name + '~tom', moved, div, energy,
                        ' '.join(sorted(tagset | {'ttoms' if triplet else 'toms'})), contour))
    if set(tokens) & set(_TO_SNARE):
        snare = ''.join(_TO_SNARE.get(t, t) for t in tokens)
        if snare != tokens:
            plain = (tagset - {'toms', 'ttoms'}) | {'tcore' if triplet else 'core'}
            out.append((name + '~sn', snare, div, energy, ' '.join(sorted(plain)), contour))
    return out


_ALL_FILLS = None


def all_fills():
    """Tutti i fill (scritti + derivati), una volta sola."""
    global _ALL_FILLS
    if _ALL_FILLS is None:
        entries = []
        for entry in P.FILLS + P.TRIPLET_FILLS:
            entries.append(entry)
            entries += _derived(entry)
        seen, fills = set(), []
        for entry in entries:
            fill = parse_fill(*entry)
            key = (fill['score'], fill['div'])
            if key in seen:
                continue
            seen.add(key)
            fill['triplet'] = entry in P.TRIPLET_FILLS or any(t.startswith('t') for t in fill['tags'])
            fills.append(fill)
        _ALL_FILLS = fills
    return _ALL_FILLS


def fill_pool(vocab, grid, bar_len):
    """I fill con almeno un'etichetta di `vocab` che stanno in battute da `bar_len` movimenti a griglia `grid`."""
    return _fill_pool(vocab, grid, bar_len)


def _fill_pool(vocab, grid, bar_len):
    vocab = set(vocab.split())
    if grid == 4:
        vocab |= {STRAIGHT_TAG[t] for t in vocab if t in STRAIGHT_TAG}
    elif grid == 3:
        # Uno stile dritto suonato in terzine (12/8, 9/8): i fill generici nella loro versione in terzine.
        vocab |= {t for t, straight in STRAIGHT_TAG.items() if straight in vocab}
    pool = []
    for fill in all_fills():
        if fill['beats'] > bar_len or not fill['tags'] & vocab:
            continue
        if grid == 3 and fill['div'] not in (3, 6):
            continue
        if grid == 4 and fill['triplet'] and not fill['tags'] & vocab - set(STRAIGHT_TAG):
            continue
        pool.append(fill)
    return pool


# ── intro e finali ────────────────────────────────────────────────────────
# (nome, accompagnamento, movimenti del fill finale, energia)
INTROS = [
    ('count', 'count', 0, 1), ('count2', 'count2', 0, 1), ('count_fill', 'count', 1, 2),
    ('hatq_fill1', 'hatq', 1, 1), ('hat8_fill1', 'hat8', 1, 2), ('hat8_fill2', 'hat8', 2, 2),
    ('kickhat_fill1', 'kickhat', 1, 2), ('kickhat_fill2', 'kickhat', 2, 2),
    ('halftime_fill2', 'halftime', 2, 2), ('toms_fill2', 'toms', 2, 3), ('bell_fill1', 'bell', 1, 2),
    ('xstick_fill1', 'xstick', 1, 1), ('heartbeat_fill2', 'heartbeat', 2, 2), ('roll', 'roll', 0, 3),
    ('tomroll', 'tomroll', 0, 3), ('cymswell_fill1', 'cymswell', 1, 2), ('stabs_fill2', 'stabs', 2, 3),
    ('groove_fill4', 'groove', 4, 3), ('pickup1', 'silence', 1, 1), ('pickup2', 'silence', 2, 2),
    ('pickup4', 'silence', 4, 3), ('perc_fill1', 'perc', 1, 1), ('groove_fill2', 'groove', 2, 2),
    ('build', 'build', 0, 3),
]

# (nome, tipo, movimenti del fill che porta al colpo, energia)
ENDINGS = [
    ('hit1', 'hit', 1, 2), ('hit2', 'hit', 2, 3), ('hit4', 'hit', 4, 3), ('dry', 'dry', 1, 2),
    ('push', 'push', 1, 3), ('chacha', 'chacha', 0, 2), ('stabs', 'stabs', 0, 3),
    ('rumble', 'rumble', 0, 3), ('soft', 'soft', 1, 1), ('roll', 'roll', 1, 2),
    ('troll', 'troll', 1, 2), ('big', 'big', 2, 3), ('fade', 'fade', 0, 1),
    ('splash', 'splash', 0, 1), ('unison', 'unison', 2, 3), ('swell', 'swell', 0, 1),
    ('ring', 'ring', 0, 2),
]


def stretch_fill(fill, stretch):
    """Il fill suonato `stretch` volte piu' lento (2 = meta' velocita', 0.5 = doppia)."""
    if stretch == 1:
        return fill
    return dict(fill, beats=fill['beats'] * stretch,
                hits=[(pos * stretch, lane, vel, grace) for pos, lane, vel, grace in fill['hits']])


def _pick_fill(db, beats, energy, salt, stretch=1):
    """Un fill di `beats` movimenti adatto a chiudere (niente pause ne' anticipi).
    Con `stretch` != 1 il fill e' un altro, scritto piu' corto o piu' lungo, che una volta
    disteso occupa al piu' `beats` movimenti; se non ce n'e' nessuno, None."""
    if stretch != 1:
        fit = [f['beats'] for f in db['fills'] if f['beats'] * stretch <= beats + 1e-9]
        if not fit:
            return None
        beats = max(fit)
    pool = [f for f in db['fills'] if f['beats'] == beats and not f['tags'] & {'drop', 'push'}
            and (f['energy'] >= 2 if energy >= 2 else f['energy'] <= 2)]
    if not pool:
        pool = [f for f in db['fills'] if f['beats'] <= beats and not f['tags'] & {'drop', 'push'}] or db['fills']
    pool = sorted(pool, key=lambda f: f['name'])
    return stretch_fill(pool[(salt * 7 + 3) % len(pool)], stretch)


def _fill_hits(fill, at):
    """I colpi di un fill che comincia al movimento `at`."""
    return [(at + pos, lane, vel, grace) for pos, lane, vel, grace in fill['hits']]


def _groove_bar(db, rung, index=0, lanes=None):
    """Una battuta del gradino `rung` della scala (limitato a quelli che ci sono), senza ornamenti."""
    ladder = db['ladder']
    groove = ladder[max(0, min(len(ladder) - 1, rung))]
    hits = groove['hits'][index % groove['bars']]
    return [(pos, lane, vel, 0) for pos, lane, vel, orn in hits
            if not orn and (lanes is None or lane in lanes)]


def _lead_bar(db, lead, bar_len, bar, bars, rung=1):
    """Una battuta dell'accompagnamento d'intro (`bar` da 0 a bars-1); `rung`: il gradino di complessita' del groove."""
    v = P.DIGIT_VELOCITY
    last = bar == bars - 1
    if lead == 'silence':
        return []
    if lead == 'count':
        return [(b, 'x', v['7'] if b else v['8'], 0) for b in range(bar_len)] if last else []
    if lead == 'count2':
        if last:
            return [(b, 'x', v['7'] if b else v['8'], 0) for b in range(bar_len)]
        if bar == bars - 2:
            return [(b, 'x', v['7'], 0) for b in range(0, bar_len, 2)]
        return []
    if lead == 'hatq':
        return [(b, 'p', v['6'] if b else v['7'], 0) for b in range(bar_len)]
    if lead == 'hat8':
        return [(i / 2, 'h', v['6'] if i % 2 == 0 else v['4'], 0) for i in range(bar_len * 2)]
    if lead == 'kickhat':
        return _groove_bar(db, min(rung, 1), bar, set(TIMEKEEPERS) | {'k'} | set(PERCUSSION))
    if lead == 'halftime':
        bricks = db.get('bricks')
        if bricks:
            middle = bricks[0] if len(bricks) > 1 else bar_len / 2.0     # il rullante sul secondo mattoncino
        else:
            middle = 2 if bar_len == 4 else 1.5
        hits = [h for h in _groove_bar(db, min(rung, 1), bar, set(TIMEKEEPERS)) if h[0] == int(h[0])]
        return hits + [(0, 'k', v['8'], 0), (middle, 's', v['8'], 0)]
    if lead == 'toms':
        out = [(i / 2, 't3', v['6'] if i % 2 else v['7'], 0) for i in range(bar_len * 2)]
        snares = [h for h in _groove_bar(db, min(rung, 1), bar, {'s', 'x', 'cl'}) if h[2] > v['3']]
        return out + [(p, 't2', v['8'], 0) for p, _l, _v, _g in snares] + _groove_bar(db, min(rung, 1), bar, {'k'})
    if lead == 'bell':
        return [(b, 'b', v['8'] if b == 0 else v['6'], 0) for b in range(bar_len)] + [(0, 'k', v['7'], 0)]
    if lead == 'xstick':
        return [(p, 'x' if lane in ('s', 'cl') else lane, vel, 0) for p, lane, vel, _g in _groove_bar(db, 0, bar)
                if not (lane == 's' and vel <= v['3'])]
    if lead == 'heartbeat':
        half = bar_len / 2
        out = [(0, 'k', v['8'], 0), (0.5, 'k', v['5'], 0)]
        if db.get('bricks'):
            for at in brick_starts(db['bricks'])[1:]:             # un battito a ogni mattoncino
                out += [(at, 'k', v['7'], 0), (at + 0.5, 'k', v['5'], 0)]
        elif bar_len == 4:
            out += [(half, 'k', v['7'], 0), (half + 0.5, 'k', v['5'], 0)]
        return out + [(b, 'p', v['5'], 0) for b in range(1, bar_len, 2)]
    if lead in ('roll', 'tomroll', 'cymswell', 'build'):
        lane = {'roll': 's', 'tomroll': 't3', 'cymswell': 'r', 'build': 's'}[lead]
        per_beat = 2 if lead == 'tomroll' else 4
        out = []
        total = bars * bar_len * per_beat
        for i in range(bar_len * per_beat):
            if lead == 'build' and bar < bars - 1 and i % 2:
                continue                                   # crome, poi sedicesimi nell'ultima battuta
            n = bar * bar_len * per_beat + i
            scale = 0.3 + 0.75 * n / max(1, total - 1)
            out.append((i / per_beat, lane, max(1, int(v['8'] * scale)), 0))
        if lead == 'tomroll':
            out.append((0, 'k', v['7'], 0))
        return out
    if lead == 'stabs':
        return [(0, 'c', v['8'], 0), (0, 'k', v['8'], 0), (1.5, 'c', v['8'], 0), (1.5, 'k', v['8'], 0),
                (1.5, 's', v['7'], 0)]
    if lead == 'groove':
        return _groove_bar(db, rung, bar)
    if lead == 'perc':
        hits = _groove_bar(db, rung, bar, set(PERCUSSION)) or _groove_bar(db, len(db['ladder']) - 1, bar, set(PERCUSSION))
        return hits or [(i / 4, 'h', v['4'] if i % 2 else v['5'], 0) for i in range(bar_len * 4)]
    raise ValueError(f'intro sconosciuta: {lead}')


def render_intro(db, index, bars, bar_len, stretch=1, ghosts=True, rung=1, fills=True):
    """Colpi dell'intro numero `index`, lunga `bars` battute, dall'inizio dell'intro.
    `stretch`: 2 la suona a meta' velocita', 0.5 al doppio (l'intro dura sempre `bars`).
    `ghosts` False: via le ghost scritte nel groove che fa da intro. `rung`: il gradino di complessita'
    del groove d'accompagnamento. `fills` False (slider dei fill a 0): niente fill in coda."""
    name, lead, fill_beats, energy = db['intros'][index]
    out = []
    total = bars * bar_len
    # Il disegno e' scritto a una battuta alla volta: a velocita' diversa servono altre battute di
    # disegno, allineate alla fine dell'intro (a meta' velocita' si perde l'inizio).
    pattern_bars = bars if stretch == 1 else max(1, math.ceil(bars / stretch - 1e-9))
    offset = total - pattern_bars * bar_len * stretch
    for bar in range(pattern_bars):
        out += [((bar * bar_len + p) * stretch + offset, lane, vel, g)
                for p, lane, vel, g in _lead_bar(db, lead, bar_len, bar, pattern_bars, rung)]
    if not ghosts and lead in ('groove', 'xstick'):
        out = [h for h in out if h[1] not in ('s', 'x') or h[2] > P.DIGIT_VELOCITY['3']]
    out = _in_triplets(db, [h for h in out if h[0] > -1e-9])
    fill_beats = min(fill_beats, bar_len) if fills else 0
    if fill_beats:
        fill = _pick_fill(db, fill_beats, energy, index, stretch)
        if fill is not None:
            start = total - fill['beats'] if stretch != 1 else total - fill_beats
            out = [h for h in out if h[0] < start - 1e-9]
            out += _fill_hits(fill, start)
    return out


# Finali che seguono la musica (accordo tenuto, dissolvenza su due battute) o un anticipo di mezzo
# movimento: non cambiano con l'andatura (il loro fill si).
_HELD_ENDINGS = ('rumble', 'swell', 'fade', 'push', 'ring')


def render_ending(db, index, bar_len, hold=None, stretch=1, at=0.0, fills=True):
    """Colpi del finale numero `index`, con le posizioni relative al colpo finale
    (0 = il colpo, negative prima). `hold`: quanto dura l'ultimo accordo.
    `stretch`: 2 lo prepara a meta' velocita', 0.5 al doppio. `at`: dove cade il colpo nel brano
    (in movimenti): il rullo sull'accordo tenuto va sulla griglia del brano, non su quella dell'accordo.
    `fills` False (slider dei fill a 0): il finale arriva al colpo senza il fill che lo prepara."""
    name, kind, fill_beats, energy = db['endings'][index]
    v = P.DIGIT_VELOCITY
    big = [(0, 'c', v['9'], 0), (0, 'k', v['9'], 0)]
    out = []
    fill_hits = set()
    if fills and fill_beats and kind in ('hit', 'dry', 'soft', 'push'):
        beats = min(fill_beats, bar_len)
        fill = _pick_fill(db, beats, energy, index + 11, stretch)
        shift = -0.5 if kind == 'push' else 0.0
        if fill is not None:
            out += _fill_hits(fill, -(fill['beats'] if stretch != 1 else beats) + shift)
            fill_hits = set(out)
    if kind == 'hit':
        out += big
    elif kind == 'dry':
        out += [(0, 's', v['9'], 0), (0, 'k', v['9'], 0)]
    elif kind == 'push':
        out = [h for h in out if h[0] < -0.5 - 1e-9] + [(-0.5, 'c', v['9'], 0), (-0.5, 'k', v['9'], 0)]
    elif kind == 'chacha':
        out += [(-1, 's', v['8'], 0), (-1, 'k', v['8'], 0), (-0.5, 's', v['8'], 0), (-0.5, 'k', v['8'], 0),
                (0, 's', v['9'], 0)] + big
    elif kind == 'stabs':
        for p, nxt in ((-2, -1.25), (-1.25, -0.5), (-0.5, 0)):
            # colpi secchi: la mano ferma il piatto prima del colpo dopo (choke, corsia '!c' del batterista)
            out += [(p, 'c', v['8'], 0), (p, 'k', v['8'], 0), (p, 's', v['7'], 0), (p + (nxt - p) * 0.6, '!c', 0, 0)]
        out += big + [(0, 's', v['9'], 0)]
    elif kind == 'rumble':
        # Il rullo e' in sedicesimi veri: nei metri in ottavi (stretch 2) un sedicesimo e' mezzo movimento,
        # non un quarto (prima suonava in biscrome, una mitragliatrice). La durata resta quella dell'accordo.
        length = hold if hold and hold >= 1 else bar_len
        out += big
        for p in _held_grid(at, length, 0.25 * stretch):
            scale = 0.35 + 0.65 * p / length
            out += [(p, 't3', max(1, int(v['7'] * scale)), 0), (p, 'r', max(1, int(v['6'] * scale)), 0)]
        out += [(length, 'c', v['9'], 0), (length, 's', v['9'], 0), (length, 'k', v['9'], 0)]
    elif kind == 'swell':
        # Accordo tenuto piano: colpo leggero, ride in crescendo finche' l'accordo suona, piatto alla fine.
        length = hold if hold and hold >= 1 else bar_len
        out += [(0, 'c', v['5'], 0), (0, 'k', v['5'], 0)]
        for p in _held_grid(at, length, 0.5 * stretch):       # ottavi veri, come il rullo del rumble
            out.append((p, 'r', max(1, int(v['3'] + (v['6'] - v['3']) * p / length)), 0))
        out += [(length, 'c', v['7'], 0), (length, 'k', v['6'], 0)]
    elif kind == 'ring':
        # Crash con l'accordo e poi niente: il piatto si spegne con l'accordo, la melodia sopra resta sola.
        out += [(0, 'c', v['8'], 0), (0, 'k', v['8'], 0)]
    elif kind == 'soft':
        out += [(0, 'b', v['6'], 0), (0, 'k', v['6'], 0)]
    elif kind == 'roll':
        out += [(-1 + i / 4, 's', int(v['8'] * (0.45 + 0.15 * i)), 0) for i in range(4)] + big
    elif kind == 'troll':
        out += [(-1, 't1', v['7'], 0), (-2 / 3, 't2', v['8'], 0), (-1 / 3, 't3', v['8'], 0)] + big
    elif kind == 'big':
        out = [h for h in out if h[0] < -2]
        out += [(-2 + i / 2, 's', int(v['8'] * (0.85 + 0.05 * i)), 0) for i in range(2)]
        out += [(-1 + i / 4, lane, int(v['8'] * (0.85 + 0.05 * i)), 0) for i in range(4) for lane in ('s', 'k')]
        out += big + [(0, 's', v['9'], 0)]
    elif kind == 'fade':
        for bar in range(2):
            for p, lane, vel, g in _groove_bar(db, 0, bar, set(TIMEKEEPERS) | {'k'}):
                at = (bar - 2) * bar_len + p
                out.append((at, lane, max(1, int(vel * (1 - 0.6 * (at + 2 * bar_len) / (2 * bar_len)))), g))
        out += [(0, 'c', v['5'], 0), (0, 'k', v['5'], 0)]
    elif kind == 'splash':
        out += [(-0.5, 's', v['3'], 'ghost'), (-0.25, 's', v['4'], 0), (0, 'sp', v['8'], 0), (0, 'k', v['7'], 0)]
    elif kind == 'unison':
        out += [(-2 + i / 2, lane, int(v['8'] * (0.8 + 0.06 * i)), 0) for i in range(4) for lane in ('s', 'k')]
        out += big + [(0, 's', v['9'], 0)]
    if stretch != 1 and kind not in _HELD_ENDINGS:
        # I gesti prima del colpo (il fill gia' scelto a parte) si stendono o si stringono.
        out = [h if h in fill_hits or h[0] >= 0 else (h[0] * stretch,) + h[1:] for h in out]
    return [h for h in out if h in fill_hits] + _in_triplets(db, [h for h in out if h not in fill_hits])


def _held_grid(at, length, step):
    """Le posizioni (relative ad `at`) del rullo su un accordo tenuto da `at` per `length` movimenti: i passi
    `step` della griglia del brano, lontani almeno mezzo passo dal colpo d'attacco e da quello finale (che
    seguono l'accordo, anche suonato fuori griglia). Con l'attacco sulla griglia sono step, 2*step..."""
    out = []
    k = math.floor((at + step * 0.5) / step + 1e-9) + 1
    while k * step - at < length - step * 0.5 + 1e-9:
        out.append(round(k * step - at, 9))
        k += 1
    return out


def _in_triplets(db, hits):
    """In terzine (12/8, 9/8 contati a tre crome) i gesti scritti dritti di intro e finali vanno sulla croma
    piu' vicina: la croma dritta (0.5) diventa l'ultima della terzina, come nello shuffle. I fill no: sono
    gia' in terzine."""
    if db.get('mode') != 'compound':
        return hits
    return [(round(h[0] * 3) / 3.0,) + h[1:] for h in hits]


# ── stili ──────────────────────────────────────────────────────────────────

_CACHE = {}


def family3(style, feel=None):
    """La famiglia in 3 di `style` (WALTZ_FAMILIES): quella dello stile in 3/4, una famiglia in 6/8 con
    feel '68' (afro68 per gli stili afro, sixeight per gli altri)."""
    own = P.STYLES[style]['meter3']
    if feel == '68':
        return own if own in ('sixeight', 'afro68') else 'sixeight'
    return own


def brick_starts(bricks):
    """Dove comincia ogni mattoncino della battuta (in movimenti)."""
    out, at = [], 0
    for b in bricks:
        out.append(at)
        at += b
    return out


def _halves(groove):
    """Un groove in 4 diviso in battute da 2: prima e seconda meta' di ogni battuta."""
    bars = []
    for hits in groove['hits']:
        bars.append([h for h in hits if h[0] < 2 - 1e-9])
        bars.append([(h[0] - 2,) + h[1:] for h in hits if h[0] >= 2 - 1e-9])
    return {'bars': len(bars), 'hits': bars}


def _as_triplets(groove):
    """Un groove in 6/8 (battute da 3 quarti a crome) contato a tre crome per movimento: ogni battuta diventa
    2 movimenti in terzine. I colpi fra una croma e l'altra (poche ghost) si lasciano."""
    return {'bars': groove['bars'],
            'hits': [[(round(h[0] / 1.5, 9),) + h[1:] for h in hits if abs(h[0] * 2 - round(h[0] * 2)) < 1e-6]
                     for hits in groove['hits']]}


def _span(groove, size, beats):
    """Battute da `beats` movimenti ritagliate dal groove (battute da `size`) suonato di seguito."""
    n, per = groove['bars'], math.ceil(beats / size - 1e-9)
    bars = []
    for j in range(n):
        hits = []
        for k in range(per):
            hits += [(h[0] + k * size,) + h[1:] for h in groove['hits'][(j * per + k) % n]
                     if h[0] + k * size < beats - 1e-9]
        bars.append(hits)
    return {'bars': n, 'hits': bars}


def _brick_levels(style, size, triplet):
    """I groove (la scala, gradino per gradino) di un mattoncino da `size` movimenti (2, 3 o 4).

    Dritto: 4 = il groove in 4 dello stile, 3 = i suoi primi tre movimenti (non il valzer: in 7/4 il
    rock resta rock), 2 = mezzo groove in 4 (le due meta' a turno). In terzine (`triplet`, 12/8 e 9/8
    contati a tre crome) gli stili in terzine fanno lo stesso, gli altri suonano di seguito la loro
    famiglia in 6/8."""
    st = P.STYLES[style]
    if triplet and st['grid'] != 3:
        family = P.WALTZ_FAMILIES[family3(style, '68')]
        return [_span(_as_triplets(parse_groove(g['lanes'], family['grid'], 3)), 2, size) for g in family['ladder']]
    own = [parse_groove(g['lanes'], st['grid'], 4) for g in st['ladder']]
    if size == 3:
        return [{'bars': g['bars'], 'hits': [[h for h in bar if h[0] < 3 - 1e-9] for bar in g['hits']]} for g in own]
    if size == 4:
        return own
    if size == 2:
        return [_halves(g) for g in own]
    raise ValueError(f'mattoncino da {size}: attesi 2, 3 o 4')


_TAIL_LANES = frozenset(TIMEKEEPERS) | frozenset(PERCUSSION)


def _quarter(hits, q, lo=0.0, hi=1.0):
    """I colpi del movimento `q` di una battuta in 4 fra `lo` e `hi` (in movimenti), contati dal suo inizio."""
    return [(h[0] - q,) + h[1:] for h in hits if q + lo - 1e-9 <= h[0] < q + hi - 1e-9]


def _pulse_bar(hits, bricks):
    """Una battuta in crome (un movimento = una croma) dalla battuta in 4 `hits` dello stile, alla velocita'
    vera: ogni quarto del groove diventa due crome, e i quarti si susseguono di mattoncino in mattoncino
    (cassa, rullante, cassa, rullante...). Un mattoncino da 2 e' un quarto, da 4 due quarti, da 3 un quarto
    piu' una croma di coda: se chiude la battuta e tocca a un backbeat, la prima croma di quel quarto (il
    rullante di ripresa: 7/8 = K . S . K . S); se no la seconda croma del quarto appena suonato, solo
    piatti e percussioni (5/8 3+2 = K . . S .)."""
    out, at, q = [], 0, 0
    for i, size in enumerate(bricks):
        for _ in range(size // 2):
            out += [(at + h[0] * 2,) + h[1:] for h in _quarter(hits, q % 4)]
            at, q = at + 2, q + 1
        if size % 2:
            if i == len(bricks) - 1 and q % 2:
                tail = _quarter(hits, q % 4, 0.0, 0.5)
            else:
                tail = [(h[0] - 0.5,) + h[1:] for h in _quarter(hits, (q - 1) % 4, 0.5, 1.0) if h[1] in _TAIL_LANES]
            out += [(at + h[0] * 2,) + h[1:] for h in tail]
            at += 1
    return out


def _pulse_grooves(style, bricks):
    """La scala di groove di una battuta in crome (mode 'straight': 5/8, 7/8, 11/8, 7/16...): i groove in 4
    dello stile suonati a impulsi (_pulse_bar), cosi' ogni stile porta il suo materiale."""
    st = P.STYLES[style]
    return [{'bars': g['bars'], 'hits': [_pulse_bar(bar, bricks) for bar in g['hits']]}
            for g in (parse_groove(x['lanes'], st['grid'], 4) for x in st['ladder'])]


def _brick_grooves(style, bricks, triplet):
    """La scala di groove di una battuta fatta di mattoncini: il gradino i-esimo mette in fila
    l'i-esimo gradino di ogni mattoncino. Due mattoncini uguali nella stessa battuta suonano battute
    diverse del loro groove."""
    sources = {size: _brick_levels(style, size, triplet) for size in set(bricks)}
    starts = brick_starts(bricks)
    ladder = []
    for i in range(max(len(sources[b]) for b in bricks)):
        parts = [sources[b][min(i, len(sources[b]) - 1)] for b in bricks]
        total = 1
        for p in parts:
            total = total * p['bars'] // math.gcd(total, p['bars'])
        bars = []
        for m in range(total):
            hits, seen = [], {}
            for b, at, p in zip(bricks, starts, parts):
                occ = seen[b] = seen.get(b, -1) + 1
                src = p['hits'][(m * bricks.count(b) + occ) % p['bars']]
                hits += [(h[0] + at,) + h[1:] for h in src]
            bars.append(hits)
        ladder.append({'bars': total, 'hits': bars})
    return ladder


def style_db(style, bar_len, feel=None, bricks=None, mode='plain'):
    """Tutto quel che serve per suonare `style` in battute da `bar_len` movimenti.

    Senza `bricks`: battute da 3 o 4 col materiale scritto (`feel` '68' = in 6/8). Con `bricks` la
    battuta e' fatta di mattoncini da 2, 3 e 4 (_brick_levels); `mode` come drummer.DrumShape:
    'plain' (movimenti = quarti), 'straight' (movimenti = ottavi o sedicesimi: niente swing),
    'compound' (movimenti da tre crome: in terzine)."""
    bricks = tuple(bricks) if bricks else None
    feel = feel if bar_len == 3 and not bricks else None
    mode = mode if bricks else 'plain'
    key = (style, bar_len, feel, bricks, mode)
    db = _CACHE.get(key)
    if db is not None:
        return db
    st = P.STYLES[style]
    if bricks:
        if sum(bricks) != bar_len:
            raise ValueError('i mattoncini devono riempire la battuta')
        grid = 3 if mode == 'compound' else st['grid']
        ladder = (_pulse_grooves(style, bricks) if mode == 'straight'
                  else _brick_grooves(style, bricks, mode == 'compound'))
        swing_unit = st['swing_unit'] if grid == 4 and mode == 'plain' else None
    else:
        family = P.WALTZ_FAMILIES[family3(style, feel)] if bar_len == 3 else st
        grid = family['grid']
        ladder = [parse_groove(g['lanes'], grid, bar_len) for g in family['ladder']]
        swing_unit = st['swing_unit'] if grid == 4 else None
    db = {
        'style': style, 'grid': grid, 'bar_len': bar_len, 'ladder': ladder, 'bricks': bricks, 'mode': mode,
        'labels': [g['label'] for g in st['ladder']], 'soft': st['soft'],
        'swing': st['swing'] if swing_unit and bar_len == 4 else 0.0,
        'swing_unit': swing_unit,
        'drummer': st['drummer'],
        'fills': _fill_pool(st['vocab'], grid, bar_len),
        'intros': INTROS, 'endings': ENDINGS,
    }
    _CACHE[key] = db
    return db


def catalog(style, bar_len=4):
    """Quanti groove, fill, intro e finali ci sono per uno stile."""
    db = style_db(style, bar_len)
    return {'grooves': len(db['ladder']), 'fills': len(db['fills']),
            'intros': len(db['intros']), 'endings': len(db['endings'])}
