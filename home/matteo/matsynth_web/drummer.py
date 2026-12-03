"""Batterista automatico: dalle impostazioni di una clip alle note di batteria.

Funzione pura (solo libreria standard): stesse impostazioni e stesso `seed`
danno le stesse note. Il risultato ha la forma degli eventi di una traccia del
DAW, [(beat, [status, nota, velocity])], con note-on 0x9n e note-off 0x8n
ordinati per beat (a parita' di beat, prima i note-off).

Due motori: 'rules' (groove e fill scritti qui, batterista "semplice") e
'library' (esecuzioni vere di drum_library.json, 4/4; dal Groove MIDI Dataset,
(c) Google LLC, CC BY 4.0). Intro, finali, attacchi e crash sono sempre regole;
in 3/4 si usano le regole.

Attacco anticipato: una clip che comincia a meta' battuta non suona il groove
fino alla stanghetta ma un lancio (fill) che porta al primo battere.
"""

import json
import math
import os
import random

# Note GM (canale 10)
KICK, RIM, SNARE, TAMBOURINE = 36, 37, 38, 54
HAT_CLOSED, HAT_PEDAL, HAT_OPEN = 42, 44, 46
TOM_LOW, TOM_MID, TOM_HIGH = 41, 45, 48
CRASH, RIDE = 49, 51
TOM_FLOOR, RIDE_BELL, CRASH_2 = 43, 53, 57

INTROS = ('none', 'count', 'build')     # niente, quattro di bacchette, rullata che sale
ENDINGS = ('none', 'hit')               # niente, colpo secco sull'ultima battuta
KIT_PARTS = ('kick_snare', 'toms', 'hats_ride', 'percussion')
_PART_OF = {KICK: 'kick_snare', RIM: 'kick_snare', SNARE: 'kick_snare',
            TOM_LOW: 'toms', TOM_MID: 'toms', TOM_HIGH: 'toms',
            HAT_CLOSED: 'hats_ride', HAT_PEDAL: 'hats_ride', HAT_OPEN: 'hats_ride',
            RIDE: 'hats_ride', CRASH: 'hats_ride', TAMBOURINE: 'percussion',
            TOM_FLOOR: 'toms', RIDE_BELL: 'hats_ride', CRASH_2: 'hats_ride'}

STEPS_PER_BEAT = 4          # griglia a sedicesimi
NOTE_LEN = 0.125            # beat; i suoni GM di batteria ignorano il note-off
_MIN_LEN = 0.001
_SAME_HIT = 0.02            # due colpi sullo stesso pezzo piu' vicini di cosi' sono uno

# Griglie: 'X' accento, 'x' colpo, 'g' ghost, 'o' colpo a caso, '.' pausa.
# Per ogni stile e metro: 3 livelli di complessita' (semplice -> ricco).
STYLES = {
    'rock': {
        'drummer': 'sara',
        4: [
            {'kick': 'X.......X.......', 'snare': '....X.......X...', 'hat': 'x...x...x...x...'},
            {'kick': 'X.......X.x.....', 'snare': '....X.......X...', 'hat': 'X.x.X.x.X.x.X.x.'},
            {'kick': 'X.....x.X.x...o.', 'snare': '....X..g....X.g.', 'hat': 'X.x.X.xoX.x.X.xo'},
        ],
        3: [
            {'kick': 'X...........', 'snare': '....X...X...', 'hat': 'x...x...x...'},
            {'kick': 'X.........x.', 'snare': '....X...X...', 'hat': 'X.x.X.x.X.x.'},
            {'kick': 'X.....x...x.', 'snare': '....X..gX.g.', 'hat': 'X.x.X.xoX.xo'},
        ],
    },
    'pop': {
        'drummer': 'marco',
        4: [
            {'kick': 'X.......X.......', 'snare': '....X.......X...', 'hat': 'x.x.x.x.x.x.x.x.'},
            {'kick': 'X.....x.X.......', 'snare': '....X.......X...', 'hat': 'X.x.x.x.X.x.x.x.'},
            {'kick': 'X..x....X.x.....', 'snare': '....X..g.g..X..g', 'hat': 'X.x.x.x.X.xox.xo'},
        ],
        3: [
            {'kick': 'X...........', 'snare': '........X...', 'hat': 'x.x.x.x.x.x.'},
            {'kick': 'X.....x.....', 'snare': '....X...X...', 'hat': 'X.x.x.x.x.x.'},
            {'kick': 'X..x..x.....', 'snare': '....X..gX..g', 'hat': 'X.x.x.xox.xo'},
        ],
    },
}

# Personalita': le stesse regole, pesate in modo diverso.
#   humanize  scarto massimo dalla griglia (ms)     ghost   quante ghost notes
#   dynamics  variazione casuale della velocity     fill    moltiplicatore dei fill
#   ride      voglia di passare dall'hat al ride    swing   swing di base (0-1)
#   power     forza generale dei colpi
DRUMMERS = {
    'marco': {'humanize': 4, 'ghost': 0.35, 'dynamics': 6, 'fill': 0.8, 'ride': 0.3, 'swing': 0.0, 'power': 1.0},
    'sara': {'humanize': 6, 'ghost': 0.5, 'dynamics': 8, 'fill': 1.3, 'ride': 0.6, 'swing': 0.0, 'power': 1.08},
    'luca': {'humanize': 9, 'ghost': 1.0, 'dynamics': 12, 'fill': 1.0, 'ride': 0.2, 'swing': 0.35, 'power': 0.96},
    'anna': {'humanize': 7, 'ghost': 0.7, 'dynamics': 10, 'fill': 0.6, 'ride': 0.8, 'swing': 0.1, 'power': 0.86},
}

_BASE_VELOCITY = {'X': 108, 'x': 84, 'g': 34, 'o': 66}


ENGINES = ('rules', 'library')
LIBRARY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'drum_library.json')
_library = None


def library():
    """Le esecuzioni registrate, lette al primo uso. Senza file: vuota."""
    global _library
    if _library is None:
        try:
            with open(LIBRARY_PATH, encoding='utf-8') as f:
                _library = json.load(f)
        except (OSError, ValueError) as e:
            print(f"[Drummer] libreria non letta: {e}")
            _library = {'styles': {}}
    return _library


def _unit(value, default):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    return min(1.0, max(0.0, value)) if math.isfinite(value) else default


def normalize_settings(settings=None):
    """Impostazioni complete e nei limiti, a partire da un dict anche parziale."""
    settings = settings or {}
    engine = settings.get('engine')
    engine = engine if engine in ENGINES else 'rules'
    style = settings.get('style')
    styles = library()['styles'] if engine == 'library' else STYLES
    style = style if style in styles else 'rock'
    drummer = settings.get('drummer')
    drummer = drummer if drummer in DRUMMERS else STYLES.get(style, STYLES['rock'])['drummer']
    kit = settings.get('kit') or {}
    try:
        seed = int(settings.get('seed', 1))
    except (TypeError, ValueError, OverflowError):
        seed = 1
    swing = settings.get('swing')
    intro, ending = settings.get('intro'), settings.get('ending')
    return {
        'engine': engine,
        'intro': intro if intro in INTROS else 'none',
        'ending': ending if ending in ENDINGS else 'none',
        'drummer': drummer,
        'style': style,
        'complexity': _unit(settings.get('complexity'), 0.5),
        'loudness': _unit(settings.get('loudness'), 0.6),
        'fill': _unit(settings.get('fill'), 0.5),
        'swing': _unit(swing, DRUMMERS[drummer]['swing']),
        'kit': {part: bool(kit.get(part, part != 'percussion')) for part in KIT_PARTS},
        'seed': seed,
    }


def _groove(bar_len, s, who, rng):
    """Colpi di una battuta normale: [(step, nota, velocity)]."""
    levels = STYLES[s['style']][bar_len]
    grid = levels[min(2, int(s['complexity'] * 3))]
    loud = s['loudness']
    snare = RIM if loud < 0.25 else SNARE
    # Piu' la sezione e' forte, piu' si passa al ride (o all'hat aperto).
    if loud >= 0.95 - 0.3 * who['ride']:
        timekeeper = RIDE
    elif loud >= 0.85:
        timekeeper = HAT_OPEN
    else:
        timekeeper = HAT_CLOSED
    hits = []
    for lane, note in (('kick', KICK), ('snare', snare), ('hat', timekeeper)):
        for step, symbol in enumerate(grid[lane]):
            if symbol == '.':
                continue
            if symbol == 'g' and rng.random() > who['ghost']:
                continue
            if symbol == 'o' and rng.random() > s['complexity'] * 0.7:
                continue
            hits.append((step, note, _BASE_VELOCITY[symbol]))
    if s['complexity'] > 0.45:
        for step in range(2, bar_len * STEPS_PER_BEAT, 4):       # levare
            if timekeeper == HAT_CLOSED and rng.random() < (s['complexity'] - 0.45) * 0.2:
                hits = [h for h in hits if not (h[0] == step and h[1] == timekeeper)]
                hits.append((step, HAT_OPEN, 80))
    if loud > 0.5:
        hits += [(beat * STEPS_PER_BEAT, TAMBOURINE, 70) for beat in range(1, bar_len, 2)]
    return hits


def _variation(hits, bar_len, s, rng):
    """Piccolo abbellimento in chiusura di una frase di 4 battute."""
    last = bar_len * STEPS_PER_BEAT - 1
    choice = rng.choice(('kick', 'open', 'ghosts'))
    if choice == 'kick':
        hits.append((last - 1, KICK, 88))
    elif choice == 'open':
        hits = [h for h in hits if not (h[0] == last - 1 and _PART_OF[h[1]] == 'hats_ride')]
        hits.append((last - 1, HAT_OPEN, 90))
    else:
        hits += [(last - 2, SNARE, 36), (last, SNARE, 46)]
    return hits


def _fill(hits, first, last, s, rng, trend):
    """Sostituisce i sedicesimi [first, last) della battuta con un fill.
    `trend` > 0 se la sezione che segue e' piu' forte, < 0 se piu' piano."""
    hits = [h for h in hits if not first <= h[0] < last]
    span = last - first
    if trend < 0:
        kinds = ['simple']
    else:
        kinds = ['simple', 'snare']
        if s['kit']['toms']:
            kinds += ['toms', 'toms']
        if s['complexity'] > 0.4:
            kinds.append('triplets')
    kind = rng.choice(kinds)
    if kind == 'simple':
        positions = [float(p) for p in range(first, last, 2)]
    elif kind == 'triplets':
        positions = [first + i * STEPS_PER_BEAT / 3.0
                     for i in range(int(math.ceil(span * 3 / STEPS_PER_BEAT)))]
    else:
        positions = [float(p) for p in range(first, last)]
        if s['complexity'] < 0.35:
            positions = positions[::2]
    toms = (SNARE, TOM_HIGH, TOM_MID, TOM_LOW)
    rise = 40 if trend > 0 else 24
    for i, position in enumerate(positions):
        progress = i / max(1, len(positions) - 1)
        note = toms[min(3, i * 4 // len(positions))] if kind == 'toms' else SNARE
        hits.append((position, note, int(68 + rise * progress)))
    for step in range(first, last):                              # la cassa tiene il tempo
        if step % STEPS_PER_BEAT == 0:
            hits.append((step, KICK, 78))
    return hits


def _recorded(hits, ticks_per_step, offset=0):
    """Da [tick, nota, velocity] della libreria a [(step, nota, velocity)]."""
    return [((tick - offset) / ticks_per_step, note, velocity) for tick, note, velocity in hits]


def _arrival(hits):
    """Crash e cassa sul primo battere, al posto di quel che tiene il tempo."""
    hits = [h for h in hits if not (abs(h[0]) < 0.5 and _PART_OF[h[1]] == 'hats_ride')]
    return hits + [(0, CRASH, 112), (0, KICK, 112)]


def generate(settings, start_beat, end_beat, beats_per_measure=4, bpm=120.0,
             channel=9, prev_settings=None, next_settings=None, end_fill=True):
    """Note di una clip batterista nell'intervallo [start_beat, end_beat).

    Le battute sono quelle del brano (non contate dall'inizio della clip). Se la
    clip comincia a meta' battuta, quel pezzo e' un lancio verso il primo battere
    pieno, dove arrivano crash e cassa. Il crash d'attacco c'e' anche quando
    esiste una clip batterista precedente (`prev_settings`). Il fill finale sta
    negli ultimi movimenti della clip e cambia se la successiva
    (`next_settings`) e' piu' forte o piu' piano; `end_fill=False` lo toglie,
    quando la clip successiva ha un suo attacco anticipato.
    """
    s = normalize_settings(settings)
    who = DRUMMERS[s['drummer']]
    bar_len = 3 if beats_per_measure == 3 else 4
    # Le esecuzioni registrate sono in 4/4: negli altri metri suonano le regole.
    recorded = s['engine'] == 'library' and bar_len == 4 and s['style'] in library()['styles']
    if s['engine'] == 'library' and not recorded:
        s = dict(s, style=s['style'] if s['style'] in STYLES else 'rock')
    steps = bar_len * STEPS_PER_BEAT
    start, end = float(start_beat), float(end_beat)
    if not end > start:
        return []
    first_full = int(math.ceil(start / bar_len - 1e-9))         # prima battuta che parte intera
    last_bar = int(math.ceil(end / bar_len - 1e-9)) - 1
    trend = 0.0
    if next_settings is not None:
        diff = normalize_settings(next_settings)['loudness'] - s['loudness']
        trend = diff if abs(diff) > 0.1 else 0.0
    max_jitter = who['humanize'] / 1000.0 * float(bpm) / 60.0
    gain = (0.68 + 0.45 * s['loudness']) * who['power']
    fill_beats = max(1, min(bar_len, 1 + int(s['fill'] * who['fill'] * (bar_len - 1) + 0.5)))
    if trend < 0:
        fill_beats = 1
    elif trend > 0:
        fill_beats = min(bar_len, fill_beats + 1)
    end_step = int(math.ceil((end - last_bar * bar_len) * STEPS_PER_BEAT - 1e-6))
    # L'ultima battuta contata e' quella del colpo finale (se c'e').
    hit_bar = last_bar if s['ending'] == 'hit' and last_bar >= first_full else None
    fill_bar, fill_end = (last_bar, end_step) if hit_bar is None else (last_bar - 1, steps)

    notes = []                                                   # [beat, nota, velocity]
    jitter_velocity = who['dynamics']
    if recorded:                       # tempo e dinamica sono gia' quelli suonati
        lib = library()
        data = lib['styles'][s['style']]
        ticks_per_step = lib['ticks'] / STEPS_PER_BEAT
        bar_ticks = lib['ticks'] * bar_len
        level = data['levels'][min(2, int(s['complexity'] * 3))]
        window = level[random.Random(f"{s['seed']}:window").randrange(len(level))]
        who = DRUMMERS['marco']        # per i fill: senza il carattere scelto per le regole
        fill_beats = max(1, min(bar_len, 1 + int(s['fill'] * (bar_len - 1) + 0.5)))
        fill_beats = 1 if trend < 0 else min(bar_len, fill_beats + (trend > 0))
        max_jitter, jitter_velocity, gain = 0.0, 0, 0.72 + 0.47 * s['loudness']
        s = dict(s, swing=0.0)

    def groove(index, rng):
        if not recorded:
            return _groove(bar_len, s, who, rng)
        offset = (index % lib['bars']) * bar_ticks
        # Un colpo appena in anticipo sulla stanghetta appartiene alla battuta dopo.
        early = bar_ticks // 32
        return _recorded([h for h in window if offset - early <= h[0] < offset + bar_ticks - early],
                         ticks_per_step, offset)

    def fill(hits, first, last, rng, toward):
        if not recorded or not data['fills']:
            return _fill(hits, first, last, s, rng, toward)
        played = _recorded(rng.choice(data['fills']), ticks_per_step)
        # Gli ultimi movimenti del fill suonato, spostati dove serve.
        shift = steps - last
        taken = [(step - shift, note, velocity) for step, note, velocity in played
                 if first + shift - 0.5 <= step]
        return [h for h in hits if not first - 0.5 <= h[0] < last] + taken

    def place(bar, hits, rng):
        for step, note, velocity in hits:
            offset = step / STEPS_PER_BEAT
            if step % 2 == 1:                    # swing: ritarda i sedicesimi in levare
                offset += s['swing'] / 12.0
            beat = bar * bar_len + offset
            if start - 0.125 <= beat < start:    # primo colpo suonato un filo in anticipo
                beat = start
            if beat < start - 1e-9 or beat >= end - 2 * _MIN_LEN:
                continue
            if not s['kit'][_PART_OF[note]]:
                continue
            beat += rng.uniform(-max_jitter, max_jitter)
            beat = min(end - 2 * _MIN_LEN, max(start, beat))
            velocity = int(velocity * gain + rng.uniform(-jitter_velocity, jitter_velocity))
            notes.append([round(beat, 6), note, min(127, max(1, velocity))])

    pickup = start < first_full * bar_len - 1e-9
    if pickup:                                                   # lancio in levare
        rng = random.Random(f"{s['seed']}:pickup")
        bar = first_full - 1
        first = int(math.ceil((start - bar * bar_len) * STEPS_PER_BEAT - 1e-6))
        last = min(steps, int(math.ceil((end - bar * bar_len) * STEPS_PER_BEAT - 1e-6)))
        if last > first:
            place(bar, fill([], first, last, rng, 1.0), rng)

    for bar in range(first_full, last_bar + 1):
        index = bar - first_full
        # Un generatore per battuta: allungare la clip, o anticiparne l'inizio,
        # non rimescola le altre.
        rng = random.Random(f"{s['seed']}:{index}")
        if bar == hit_bar:
            place(bar, [(0, CRASH, 118), (0, KICK, 118)], rng)
            continue
        counting = index == 0 and s['intro'] == 'count'
        building = index == 0 and s['intro'] == 'build'
        if counting:
            hits = [(beat * STEPS_PER_BEAT, RIM, 92) for beat in range(bar_len)]
        elif building:
            hits = fill([], 0, steps, rng, 1.0)
        else:
            hits = groove(index, rng)
            if bar == fill_bar and end_fill:
                first = max(0, fill_end - fill_beats * STEPS_PER_BEAT)
                hits = fill(hits, first, fill_end, rng, trend)
            elif index % 8 == 7 and rng.random() < s['fill'] * who['fill']:
                hits = fill(hits, steps - min(2, fill_beats) * STEPS_PER_BEAT, steps, rng, 0.0)
            elif not recorded and index % 4 == 3 and rng.random() < 0.35 + 0.5 * s['complexity']:
                hits = _variation(hits, bar_len, s, rng)
        # Arrivo: dopo un lancio, all'inizio di una nuova sezione, o dopo l'intro.
        arrives = (index == 0 and (pickup or prev_settings is not None)
                   and not (counting or building))
        if arrives or (index == 1 and s['intro'] != 'none'):
            hits = _arrival(hits)
        place(bar, hits, rng)

    return _to_events(notes, end, channel)


def _to_events(notes, end, channel):
    """Da colpi a coppie note-on/note-off senza sovrapposizioni per pezzo."""
    by_note = {}
    for beat, note, velocity in sorted(notes):
        hits = by_note.setdefault(note, [])
        if hits and beat - hits[-1][0] < _SAME_HIT:
            hits[-1][1] = max(hits[-1][1], velocity)
        else:
            hits.append([beat, velocity])
    events = []
    for note, hits in by_note.items():
        for i, (beat, velocity) in enumerate(hits):
            off = min(beat + NOTE_LEN, end - _MIN_LEN)
            if i + 1 < len(hits):
                off = min(off, hits[i + 1][0] - _MIN_LEN)
            events.append((beat, 1, [0x90 | channel, note, velocity]))
            events.append((round(off, 6), 0, [0x80 | channel, note, 0]))
    events.sort(key=lambda e: (e[0], e[1], e[2][1]))
    return [(beat, data) for beat, _order, data in events]
