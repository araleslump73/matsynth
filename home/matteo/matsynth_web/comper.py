"""Terzo strumento della band dal vivo (comper.py): pad che tiene l'accordo o piano che accompagna a pattern.

Modulo PURO (niente I/O, niente orologio): lo chiama band_player una volta per battuta nel thread di
generazione, quindi e' leggero (poche decine di combinazioni per voicing, qualche evento per battuta).

API
---
INSTRUMENTS            ('pad', 'piano', 'guitar')
PROGRAMS[inst]         programma GM suggerito (pad: 48 String Ensemble, 89 Warm Pad come alternativa; piano: 0;
                       chitarra: 25 Steel, o 27 Clean elettrica secondo lo stile della batteria: guitar_program)
START_VELOCITY[inst]   velocity di partenza (il basso resta sotto il piano dell'utente: pad piano, piano medio)

voicing(chord, prev_voicing=None, low=48, high=72) -> tuple di note MIDI crescenti (3-4 note)
    Voicing stretto: terza (o sus) e settima se ci sono, fondamentale, quinta solo se serve (triadi);
    mai due terze, mai sotto `low` (>= 48: il basso suona fra 28 e 55). Con `prev_voicing` sceglie il voicing
    che muove meno le voci (voice leading). Senza accordo (None) -> prev_voicing (tiene cio' che c'e').

pad_change(chord, prev_voicing, low=48, high=72) -> (voicing, note_off, note_on)
    "Voicing per questo accordo adesso", legato: note_off = note del vecchio voicing che non servono piu',
    note_on = note nuove; le note in comune restano tenute (nessun ribattuto). Se l'accordo e' lo stesso
    (stesso voicing) le due tuple sono vuote. Il chiamante tiene `voicing` come prev per la volta dopo.

plan_bar(inst, chord, prev_voicing, style='rock', intensity=0.5, rng=None,
         beats_q=None, bar_q=4.0, changed=True, low=48, high=72, base_vel=None) -> (voicing, eventi)
    Eventi di UNA battuta come tuple (beat_in_bar_quarti, durata_quarti, velocity, kind),
    kind = 'chord' (tutto il voicing) | 'top' (nota piu' alta) | 'low' (nota piu' bassa); le note si ricavano
    con notes_for(kind, voicing). beats_q = inizi dei movimenti (bassist.beat_positions), bar_q = lunghezza
    battuta in quarti (meter.bar_beats): servono per i metri dispari (7/8 -> [0,1,2] e 3.5).
      - 'pad': gli eventi sono vuoti se non e' cambiato l'accordo (changed=False) o c'e' gia' il voicing tenuto;
        altrimenti un solo evento (0.0, None, vel, 'chord'): durata None = tenuto fino al prossimo cambio.
        Per il legato fra due accordi usa pad_change (note_off/note_on delle sole note che cambiano).
      - 'piano': pattern di comping per stile del batterista (rock/pop: ottavi o semiminime; funk: sedicesimi
        corti sincopati; ballad/slowrock: arpeggio o accordo sull'uno e tre; jazz/bossa/samba: sincopato).
        intensity 0-1: piu' alta = piu' eventi e piu' forti. Deterministico con `rng` (random.Random);
        senza rng un Random(0).

notes_for(kind, voicing) -> tuple di note.

Chitarra (band dal vivo 2)
--------------------------
La chitarra della band non ha pattern qui: la band TIENE l'accordo sulla sua parte (come un pad, legato) e lo strum
"Ritmo" del router (strum.py, stile "Segui la batteria", griglia della band) lo pennata a tempo. plan_bar('guitar')
restituisce sempre eventi vuoti.
guitar_chord(chord) -> tuple di note crescenti: basso (o basso dello slash) fra GTR_BASS_LOW e +11, sopra le classi
    dell'accordo (al piu' 5, quinta compresa) in un'ottava: strum_styles.voicing ne fa la forma sul manico.
guitar_program(drum_style) -> 27 (Clean elettrica) per gli stili "elettrici", altrimenti 25 (Steel acustica).

Pad che si muove (band dal vivo 2)
----------------------------------
plan_bar('pad', chord, prev_voicing, style, intensity, rng, beats_q, bar_q, changed, low, high, base_vel,
         bar_index=0, section='verse', history=None) -> (voicing, eventi)
    Per il pad gli eventi sono tuple (beat_in_bar_quarti, kind, data), ordinate; il cambio d'accordo resta a
    pad_change (deciso nel thread che suona), qui c'e' il MOVIMENTO sopra l'accordo tenuto:
      - 'move', (variante,): voicing alternativo dello stesso accordo, risolto all'invio con pad_variant
        sull'accordo e sul voicing di quel momento (l'accordo puo' cambiare fra pianificazione e invio);
      - 'hit', (dur_q, vel): riattacco leggero delle note tenute a velocity `vel`; dur_q None = restano tenute,
        un numero = si spengono dopo dur_q quarti (stab: tacciono fino al prossimo hit o cambio d'accordo).
        Un hit sul battere che arriva subito dopo un pad_change (< ~60 ms) si puo' saltare: e' gia' un attacco;
      - 'expr', (valore,): CC11 0-127 che respira con sezione, energia e posizione nella frase di 4 battute
        (al piu' 8 per battuta, solo quando il valore cambia di almeno 2).
    bar_index = numero di battuta (frasi di 4), section = intro | verse | chorus | fill | ..., history =
    PadHistory tenuta da band-gen (niente ripetizioni vicine, coerenza di frase); None = senza memoria.
    `changed` non conta per il pad; il voicing restituito e' prev_voicing (o quello di partenza se manca).

pad_variant(chord, prev_voicing, variant, low=48, high=72) -> (voicing, note_off, note_on)
    Legato come pad_change: spegne/accende solo le note che cambiano. Variante senza senso sull'accordo (o
    senza voicing tenuto) -> (prev, (), ()). Varianti: PAD_VARIANTS. Cache piccola per (accordo, voicing, variante).

pad_tensions(chord) -> frozenset delle classi di nota che le varianti possono usare (accordo + tensioni dichiarate).
"""

import math
import random
from collections import deque
from itertools import product

INSTRUMENTS = ('pad', 'piano', 'guitar')
PROGRAMS = {'pad': 48, 'piano': 0, 'guitar': 25}
ALT_PROGRAMS = {'pad': (48, 89), 'piano': (0,), 'guitar': (25, 27)}
# misurate su MatSynth_Eq.sf2 (12-22): pad -9 dB, piano -6 dB dal piano dell'utente a v80. Chitarra: forza dell'accordo
# tenuto, che il Ritmo scala per passo (D 1.0, u 0.62...): da tarare a orecchio come gli altri (tools/engine_levels.py)
START_VELOCITY = {'pad': 40, 'piano': 44, 'guitar': 56}
GTR_BASS_LOW = 40               # Mi basso della chitarra: il basso dell'accordo sta fra 40 e 51
GTR_ELECTRIC = frozenset(('rock', 'hardrock', 'metal', 'punk', 'prog', 'funk', 'soul', 'rnb', 'hiphop', 'dance', 'disco',
                          'motown', 'reggae', 'reggaeton', 'jazz', 'blues', 'shuffle', 'neworleans', 'afrobeat', 'dnb',
                          'trap', 'halftime', 'gospel'))

_CENTER = 60


# ---------------------------------------------------------------------------- voicing

def _roles(chord):
    """Classi di nota nell'ordine di importanza: terza/sus, settima, fondamentale, quinta (se serve), estensioni."""
    root = chord.root % 12
    ivs = sorted({(t - root) % 12 for t in chord.tones})
    third = next((i for i in (3, 4) if i in ivs), None)
    if third is None:
        third = next((i for i in (2, 5) if i in ivs), None)          # sus2 / sus4
    seventh = next((i for i in (10, 11, 9) if i in ivs and (i != 9 or 6 in ivs)), None)   # 9 solo in dim7
    fifth = next((i for i in (7, 6, 8) if i in ivs), None)
    out = []
    for i in (third, seventh, 0):
        if i is not None and i not in out:
            out.append(i)
    ext = [i for i in ivs if i not in out and i != fifth]
    if seventh is not None and ext and len(out) < 4:
        out.append(ext[0])                                            # 9a/13a/11a come quarta nota
    elif seventh is None and fifth is not None:
        out.append(fifth)                                             # triade: serve la quinta
    elif seventh is not None and len(out) < 3 and fifth is not None:
        out.append(fifth)
    return [(root + i) % 12 for i in out]


def _candidates(pcs, low, high):
    notes = [[n for n in range(low, high + 1) if n % 12 == pc] for pc in pcs]
    out = [()]
    for opts in notes:
        out = [c + (n,) for c in out for n in opts]
    res = []
    for c in out:
        s = tuple(sorted(c))
        if len(set(s)) == len(s) and s[-1] - s[0] <= 14:
            res.append(s)
    return res


def _cost(v, prev):
    span = (v[-1] - v[0]) * 0.1
    if not prev:
        return span + abs(sum(v) / len(v) - _CENTER) * 0.5
    if len(prev) == len(v):
        move = sum(abs(a - b) for a, b in zip(v, prev))
    else:
        move = sum(min(abs(a - b) for b in prev) for a in v)
    return move + span


def voicing(chord, prev_voicing=None, low=48, high=72):
    if chord is None:
        return tuple(prev_voicing) if prev_voicing else ()
    low = max(low, 48)
    pcs = _roles(chord)
    cands = _candidates(pcs, low, high)
    if not cands:
        cands = _candidates(pcs, low, high + 12)
    if len(pcs) < 3 and cands:                                        # power chord: fondamentale + quinta + ottava
        extra = []
        for c in cands:
            for n in range(low, high + 1):
                if n % 12 == pcs[0] and n not in c and abs(n - c[0]) >= 12 and n - c[0] <= 14:
                    extra.append(tuple(sorted(c + (n,))))
        cands = extra or cands
    if not cands:
        return ()
    prev = tuple(prev_voicing) if prev_voicing else None
    return min(cands, key=lambda v: (_cost(v, prev), v))


def notes_for(kind, v):
    if not v:
        return ()
    if kind == 'top':
        return (v[-1],)
    if kind == 'low':
        return (v[0],)
    return tuple(v)


def pad_change(chord, prev_voicing, low=48, high=72):
    prev = tuple(prev_voicing) if prev_voicing else ()
    v = voicing(chord, prev or None, low, high)
    if not v or v == prev:
        return (v or prev), (), ()
    return v, tuple(n for n in prev if n not in v), tuple(n for n in v if n not in prev)


# ---------------------------------------------------------------------------- piano

# (stile del batterista -> famiglia di pattern)
_FAMILY = {'funk': 'funk', 'soul': 'funk', 'rnb': 'funk', 'afrobeat': 'funk', 'hiphop': 'funk', 'reggaeton': 'funk',
           'ballad': 'ballad', 'slowrock': 'ballad', 'halftime': 'ballad', 'blues': 'ballad', 'gospel': 'ballad',
           'jazz': 'jazz', 'bossa': 'jazz', 'samba': 'jazz', 'afrocuban': 'jazz', 'tango': 'jazz', 'cumbia': 'jazz'}

# Celle di 4 quarti per il comping sincopato: (inizio, durata, forza relativa, priorita' 0/1/2, kind)
_SYNC = {
    'jazz': [(0.0, 1.5, 1.0, 0, 'chord'), (1.5, 0.5, 0.85, 1, 'chord'), (2.5, 1.0, 0.9, 0, 'chord'),
             (3.5, 0.5, 0.75, 2, 'top')],
    'bossa': [(0.0, 1.0, 1.0, 0, 'chord'), (1.5, 0.75, 0.85, 0, 'chord'), (2.5, 0.5, 0.8, 1, 'chord'),
              (3.0, 0.5, 0.8, 1, 'chord'), (3.5, 0.5, 0.7, 2, 'top')],
    'samba': [(0.0, 0.5, 0.95, 0, 'chord'), (0.75, 0.25, 0.75, 2, 'top'), (1.5, 0.5, 0.85, 0, 'chord'),
              (2.0, 0.5, 0.9, 1, 'chord'), (2.75, 0.25, 0.75, 2, 'top'), (3.5, 0.5, 0.85, 1, 'chord')],
}


def _movements(beats_q, bar_q):
    b = sorted(set(round(x, 6) for x in (beats_q or [])))
    if not b or b[0] > 1e-6:
        b = [0.0] + b
    ends = b[1:] + [bar_q]
    return [(s, e - s) for s, e in zip(b, ends) if e - s > 1e-6]


def _vel(base, scale, rng, jitter=4):
    return max(1, min(127, int(round(base * scale)) + rng.randint(-jitter, jitter)))


def _piano(style, intensity, rng, beats_q, bar_q, base):
    fam = _FAMILY.get(style, 'rock')
    scale = 0.62 + 0.66 * intensity
    ev = []
    mov = _movements(beats_q, bar_q)
    if fam == 'jazz':
        cell = _SYNC.get(style if style in _SYNC else 'jazz')
        thr = 0 if intensity < 0.35 else (1 if intensity < 0.65 else 2)
        k = 0
        while k * 4.0 < bar_q - 1e-6:
            for (s, d, f, pr, kind) in cell:
                if pr <= thr and k * 4.0 + s < bar_q - 1e-6:
                    ev.append((k * 4.0 + s, d, _vel(base, scale * f, rng), kind))
            k += 1
    elif fam == 'funk':
        p_off = 0.2 + 0.5 * intensity
        for (s, L) in mov:
            n = max(1, int(L * 4 + 1e-6))
            for i in range(n):
                t = s + i * 0.25
                if i == 0:
                    if rng.random() < 0.75 or s == 0:
                        ev.append((t, 0.25, _vel(base, scale * 1.05, rng), 'chord'))
                elif i % 2 == 0:
                    if rng.random() < p_off * 0.7:
                        ev.append((t, 0.2, _vel(base, scale * 0.8, rng), 'chord'))
                elif rng.random() < p_off:
                    ev.append((t, 0.15, _vel(base, scale * 0.6, rng), rng.choice(('top', 'chord'))))
    elif fam == 'ballad':
        if intensity < 0.5:                                           # accordo sull'uno e sul "tre"
            half = len(mov) // 2
            for j, (s, L) in enumerate(mov):
                if j == 0 or (len(mov) >= 4 and j == half):
                    end = mov[half][0] if (j == 0 and len(mov) >= 4) else bar_q
                    ev.append((s, end - s, _vel(base, scale * (1.0 if j == 0 else 0.85), rng), 'chord'))
        else:                                                         # arpeggio
            seq = ('low', 'chord', 'top', 'chord')
            step = 0.5 if intensity > 0.75 else 1.0
            i = 0
            for (s, L) in mov:
                for t in _frange(s, s + L, step):
                    ev.append((t, step * 1.5, _vel(base, scale * (1.0 if i % 4 == 0 else 0.75), rng),
                               seq[i % 4]))
                    i += 1
    else:                                                             # rock/pop
        step = 0.5 if intensity >= 0.45 else 1.0
        for (s, L) in mov:
            for i, t in enumerate(_frange(s, s + L, step)):
                strong = abs(t - s) < 1e-6
                if not strong and step == 0.5 and abs((t - s) % 1.0) > 1e-6 and intensity < 0.7 and rng.random() < 0.3:
                    continue
                ev.append((t, step * 0.9, _vel(base, scale * (1.0 if strong else 0.75), rng), 'chord'))
    out = []
    for (t, d, v, k) in ev:
        if t < bar_q - 1e-6:
            out.append((round(t, 6), round(min(d, bar_q - t), 6), v, k))
    return sorted(out, key=lambda e: (e[0], e[3]))


def _frange(a, b, step):
    t = a
    while t < b - 1e-6:
        yield t
        t += step


# ---------------------------------------------------------------------------- pad che si muove: varianti

PAD_VARIANTS = ('home', 'sus4', 'sus2', 'add9', 'six', 'line7', 'lineb7', 'line6',
                'top_up', 'top_down', 'inv_up', 'inv_down', 'open', 'close')
_RESOLVING = frozenset(('sus4', 'sus2', 'add9', 'six', 'line7', 'lineb7', 'line6'))   # chiedono di tornare a casa

_TOP_LEAP = 5          # semitoni: la voce in cima si muove al piu' di una quarta (cantabile)
_SEMI_LOW = 67         # sotto questa nota niente seconde minori fra voci vicine (impasto torbido)
_MAX_SPAN = 19
_STEP = 4             # semitoni: piu' in la' una nota interna non "si sposta", salta (allora niente)


class _Info:
    """Cosa si puo' fare su un accordo: tensioni ammesse, voci di colore, pcs di casa. Precalcolato per accordo."""
    __slots__ = ('root', 'ivs', 'tones', 'third', 'sus', 'ok', 'allowed', 'top_allowed', 'color', 'home',
                 'min_pcs')

    def __init__(self, chord):
        r = self.root = chord.root % 12
        ivs = self.ivs = frozenset((t - r) % 12 for t in chord.tones)
        self.tones = frozenset(t % 12 for t in chord.tones)
        self.third = third = 4 if 4 in ivs else (3 if 3 in ivs else None)
        self.sus = sus = None if third is not None else (5 if 5 in ivs else (2 if 2 in ivs else None))
        has7 = bool(ivs & {10, 11}) or (9 in ivs and 6 in ivs)
        bad9 = 1 in ivs or (3 in ivs and 4 in ivs)                   # b9 / #9: niente 9 naturale ne' sus
        plain = 7 in ivs and not bad9 and 6 not in ivs and 8 not in ivs
        colored = third is not None or sus is not None               # power chord (5): solo rivolti e cima
        ok = self.ok = {
            'sus4': plain and (third is not None or sus == 2),
            'sus2': plain and (third is not None or sus == 5),
            'add9': colored and not bad9,
            'six': plain and third is not None and not has7,
            'line7': plain and third is not None and not has7 and 9 not in ivs,
        }
        ok['lineb7'] = ok['line6'] = ok['line7']
        al = set(ivs)
        if ok['sus4']:
            al.add(5)
        if ok['sus2'] or ok['add9']:
            al.add(2)
        if ok['six'] or ok['line7']:
            al.add(9)
        if ok['line7']:
            al.update((10, 11))
        self.allowed = frozenset((r + i) % 12 for i in al)
        top = set(ivs)
        if ok['add9']:
            top.add(2)
        if ok['six']:
            top.add(9)
        self.top_allowed = frozenset((r + i) % 12 for i in top)
        col = set()
        if third is not None:
            col.add(third)
        if sus is not None:
            col.add(sus)
        if ok['sus4']:
            col.add(5)
        if ok['sus2']:
            col.add(2)
        self.color = frozenset((r + i) % 12 for i in col)            # almeno una deve restare (terza o sus)
        self.home = _roles(chord)
        self.min_pcs = min(3, len(set(self.home)))


_INFO = {}
_VAR_CACHE = {}
_CACHE_MAX = 512


def _info(chord):
    key = (chord.root, chord.tones)
    inf = _INFO.get(key)
    if inf is None:
        if len(_INFO) >= _CACHE_MAX:
            _INFO.clear()
        inf = _INFO[key] = _Info(chord)
    return inf


def pad_tensions(chord):
    return _info(chord).allowed


def _sane(v, low, high):
    if not v or v[0] < low or v[-1] > high or v[-1] - v[0] > _MAX_SPAN:
        return False
    a = v[0]
    for b in v[1:]:
        if b <= a or (b - a == 1 and a < _SEMI_LOW):
            return False
        a = b
    if v[-1] - v[0] >= 13:
        for i, a in enumerate(v):
            if a + 13 in v:                                          # nona minore fra due voci: stride
                return False
    return True


def _vcost(c, prev):
    ps = set(prev)
    ons = [n for n in c if n not in ps]
    cost = 3.0 * len(ons) + 0.5 * abs(c[-1] - prev[-1]) + 0.2 * abs(len(c) - len(prev))
    for n in ons:
        cost += min(abs(n - o) for o in prev)
    return cost


def _pick(pcs, prev, low, high, pred=None, leap=_TOP_LEAP):
    """Il voicing di `pcs` (lista, anche con raddoppi) che muove meno da `prev`, nel registro, sensato."""
    opts = [range(low + (pc - low) % 12, high + 1, 12) for pc in pcs]
    best = None
    for combo in product(*opts):
        c = tuple(sorted(combo))
        if len(set(c)) != len(c) or not _sane(c, low, high) or abs(c[-1] - prev[-1]) > leap:
            continue
        if pred is not None and not pred(c):
            continue
        k = (_vcost(c, prev), c)
        if best is None or k < best:
            best = k
    return best[1] if best else None


def _swap(pcs, inf, froms, to):
    """Sposta una voce: la prima classe di `froms` (intervalli) presente va a `to`. None se non si puo'."""
    r = inf.root
    new = (r + to) % 12
    if new in pcs:
        return None
    for f in froms:
        pc = (r + f) % 12
        if pc in pcs:
            out = list(pcs)
            out[out.index(pc)] = new
            return out
    return None


def _steps(prev, c):
    """Le voci che cambiano si muovono di un passo (la nota che entra vicino a quella che esce)."""
    offs = sorted(n for n in prev if n not in c)
    ons = sorted(n for n in c if n not in prev)
    return len(offs) == len(ons) and all(abs(a - b) <= _STEP for a, b in zip(offs, ons))


def _has_color(pcs, inf):
    return not inf.color or any(p in inf.color for p in pcs)


def _variant(chord, prev, variant, low, high):
    inf = _info(chord)
    ppcs = [n % 12 for n in prev]
    if set(ppcs) <= inf.allowed and _has_color(ppcs, inf) and len(set(ppcs) & inf.tones) >= 2:
        base = prev                                                  # il voicing tenuto e' di questo accordo
    else:
        base = voicing(chord, prev, low, high) or prev
    bpcs = [n % 12 for n in base]
    ok = inf.ok
    if variant == 'home':
        return _pick(inf.home, prev, low, high)
    if variant in _RESOLVING:
        if not ok[variant]:
            return None
        th = inf.third
        if variant == 'sus4':
            pcs = _swap(bpcs, inf, (th, 2) if th is not None else (2,), 5)
        elif variant == 'sus2':
            pcs = _swap(bpcs, inf, (th, 5) if th is not None else (5,), 2)
        elif variant == 'add9':
            pcs = _swap(bpcs, inf, (0,), 2)
        elif variant == 'six':
            pcs = _swap(bpcs, inf, (7,), 9)
        elif variant == 'line7':
            pcs = _swap(bpcs, inf, (0,), 11)
        elif variant == 'lineb7':
            pcs = _swap(bpcs, inf, (11, 0), 10)
        else:
            pcs = _swap(bpcs, inf, (10, 11, 0), 9)
        if pcs is None:
            return None
        if base is prev:                                             # nota interna che si sposta: un passo, non un salto
            return _pick(pcs, prev, low, high, lambda c: _steps(prev, c))
        return _pick(pcs, prev, low, high)
    if variant in ('top_up', 'top_down'):
        t, rest = base[-1], base[:-1]
        if not rest:
            return None
        rng_ = range(t + 1, min(high, t + _TOP_LEAP) + 1) if variant == 'top_up' else \
            range(t - 1, max(low, t - _TOP_LEAP, rest[-1] + 1) - 1, -1)
        for n in rng_:
            if n % 12 not in inf.top_allowed:
                continue
            if n > rest[-1]:                                         # la cima va su/giu', le altre ferme
                c = rest + (n,)
                cp = [x % 12 for x in c]
                if len(set(cp)) >= inf.min_pcs and _has_color(cp, inf) and _sane(c, low, high):
                    return c
            if n % 12 in bpcs:                                       # nota gia' nel voicing: si rivolta sotto
                c = _pick(bpcs, prev, low, high, lambda v, n=n: v[-1] == n)
                if c:
                    return c
        return None
    if variant == 'inv_up':
        c = base[1:] + (base[0] + 12,)
    elif variant == 'inv_down':
        c = (base[-1] - 12,) + base[:-1]
    else:                                                            # open / close: stesse note, altra apertura
        span = base[-1] - base[0]
        if variant == 'open':
            return _pick(bpcs, prev, low, high, lambda v: v[-1] - v[0] >= span + 3, leap=_TOP_LEAP + 2)
        return _pick(bpcs, prev, low, high, lambda v: v[-1] - v[0] <= span - 3)
    if not _sane(c, low, high) or abs(c[-1] - prev[-1]) > _TOP_LEAP + 2:
        return None
    return c


# se il registro non lascia fare il movimento, uno vicino nella stessa direzione (altrimenti niente)
_FALLBACK = {'top_up': ('inv_up',), 'top_down': ('inv_down', 'close'), 'inv_up': ('top_up',),
             'inv_down': ('top_down', 'close'), 'close': ('inv_down',)}


def pad_variant(chord, prev_voicing, variant, low=48, high=72):
    prev = tuple(prev_voicing) if prev_voicing else ()
    if chord is None or not prev or variant not in PAD_VARIANTS:
        return prev, (), ()
    key = (chord.root, chord.tones, prev, variant, low, high)
    res = _VAR_CACHE.get(key)
    if res is None:
        v = _variant(chord, prev, variant, low, high)
        for alt in _FALLBACK.get(variant, ()):
            if v and v != prev:
                break
            v = _variant(chord, prev, alt, low, high)
        if not v or v == prev:
            res = (prev, (), ())
        else:
            res = (v, tuple(n for n in prev if n not in v), tuple(n for n in v if n not in prev))
        if len(_VAR_CACHE) >= _CACHE_MAX:
            _VAR_CACHE.clear()
        _VAR_CACHE[key] = res
    return res


# ---------------------------------------------------------------------------- pad che si muove: la battuta

# Figure di movimento: passi (posto, variante). Posti: 'm1' secondo movimento, 'mid' meta' battuta, 'last'
# ultimo movimento, 'late' ultimo ottavo. Mai sul battere: li' arriva il cambio d'accordo (pad_change).
_FIGURES = {
    'sus': (('mid', 'sus4'), ('last', 'home')),
    'sus_late': (('last', 'sus4'), ('late', 'home')),
    'sus_hang': (('late', 'sus4'),),
    'two': (('m1', 'sus2'), ('mid', 'home')),
    'two_late': (('last', 'sus2'), ('late', 'home')),
    'nine': (('mid', 'add9'), ('last', 'home')),
    'nine_hang': (('last', 'add9'),),
    'six': (('mid', 'six'), ('last', 'home')),
    'six_hang': (('late', 'six'),),
    'lead': (('mid', 'line7'), ('last', 'home')),
    'cliche': (('m1', 'line7'), ('mid', 'lineb7'), ('last', 'line6')),
    'cliche_up': (('mid', 'line6'), ('last', 'lineb7'), ('late', 'line7')),
    'rise': (('mid', 'top_up'),),
    'fall': (('mid', 'top_down'),),
    'rise2': (('m1', 'top_up'), ('last', 'top_up')),
    'fall2': (('m1', 'top_down'), ('last', 'top_down')),
    'turn': (('mid', 'top_up'), ('last', 'top_down')),
    'dip': (('mid', 'top_down'), ('last', 'top_up')),
    'nine_top': (('m1', 'add9'), ('mid', 'top_up'), ('last', 'home')),
    'inv': (('mid', 'inv_up'),),
    'inv_down': (('mid', 'inv_down'),),
    'roll': (('m1', 'inv_up'), ('last', 'inv_down')),
    'open': (('mid', 'open'),),
    'close': (('mid', 'close'),),
    'open_sus': (('m1', 'open'), ('last', 'sus4'), ('late', 'home')),
}
# preferenze per posto nella frase (0 = prima battuta, 3 = l'ultima, che chiama la frase dopo)
_FIG_START = ('open', 'close', 'inv', 'inv_down', 'sus', 'two', 'nine', 'six', 'open_sus')
_FIG_END = ('cliche', 'cliche_up', 'rise2', 'fall2', 'turn', 'dip', 'roll', 'sus_hang', 'nine_hang', 'six_hang',
            'sus_late', 'two_late', 'nine_top')

_PAD_FAMILY = {'reggae': 'reggae',
               'funk': 'funk', 'soul': 'funk', 'rnb': 'funk', 'afrobeat': 'funk', 'hiphop': 'funk',
               'neworleans': 'funk', 'motown': 'funk',
               'ballad': 'ballad', 'slowrock': 'ballad', 'halftime': 'ballad', 'gospel': 'ballad', 'blues': 'ballad',
               'bossa': 'latin', 'samba': 'latin', 'afrocuban': 'latin', 'cumbia': 'latin', 'tango': 'latin',
               'reggaeton': 'latin', 'middleeastern': 'latin',
               'dance': 'electro', 'disco': 'electro', 'trap': 'electro', 'dnb': 'electro',
               'jazz': 'jazz', 'tarantella': 'compound'}

# Schemi di riattacco: (nome, intensita' minima, peso, regole); regola = (movimenti, posto, durata, forza).
# movimenti: all | first | second | mid | last | even | odd | notfirst; posto in quarti dall'inizio del
# movimento o 'and' (ultimo ottavo del movimento), 'e' (+1/16), 'a' (ultimo sedicesimo). Valgono in ogni metro.
_HIT_SCHEMES = {
    'rock': (('held', 0.0, 4, ()),
             ('restrike', 0.0, 3, (('first', 0, None, 0.9),)),
             ('halves', 0.35, 3, (('first', 0, None, 0.95), ('mid', 0, None, 0.8))),
             ('push', 0.3, 2, (('first', 0, None, 0.85), ('last', 'and', None, 0.85))),
             ('pulse', 0.65, 2, (('all', 0, None, 0.7),))),
    'ballad': (('held', 0.0, 6, ()),
               ('breath', 0.0, 3, (('first', 0, None, 0.85),)),
               ('halves', 0.4, 2, (('first', 0, None, 0.9), ('mid', 0, None, 0.75))),
               ('lift', 0.3, 2, (('last', 'and', None, 0.75),))),
    'reggae': (('skank', 0.0, 4, (('all', 'and', 0.3, 0.85),)),
               ('one_drop', 0.0, 3, (('odd', 0, 0.35, 0.85),)),
               ('bubble', 0.55, 2, (('all', 'and', 0.25, 0.85), ('all', 'a', 0.15, 0.6))),
               ('skank_held', 0.0, 2, (('first', 0, None, 0.7), ('notfirst', 'and', 0.3, 0.75)))),
    'funk': (('backbeat', 0.0, 3, (('odd', 0, 0.3, 0.9),)),
             ('stab', 0.2, 3, (('first', 0, 0.3, 1.0), ('odd', 'and', 0.2, 0.75))),
             ('syncop', 0.4, 3, (('first', 0, 0.25, 1.0), ('even', 'a', 0.2, 0.7), ('odd', 'and', 0.2, 0.8))),
             ('push16', 0.6, 2, (('first', 0, 0.25, 0.95), ('mid', 'e', 0.2, 0.7), ('last', 'and', 0.25, 0.85))),
             ('held_stab', 0.0, 2, (('first', 0, None, 0.8), ('last', 'a', 0.2, 0.7)))),
    'latin': (('anticip', 0.0, 4, (('first', 0, None, 0.9), ('last', 'and', None, 0.85))),
              ('bossa', 0.3, 3, (('first', 0, None, 0.9), ('odd', 'and', 0.45, 0.8))),
              ('tresillo', 0.35, 3, (('first', 0, 0.6, 0.9), ('second', 'and', 0.6, 0.8), ('last', 0, None, 0.8))),
              ('montuno', 0.6, 2, (('first', 0, 0.4, 0.9), ('all', 'and', 0.3, 0.7)))),
    'compound': (('held', 0.0, 4, ()),
                 ('pulse', 0.0, 3, (('all', 0, None, 0.8),)),
                 ('rocking', 0.3, 3, (('all', 0, None, 0.85), ('all', 'and', 0.4, 0.65))),
                 ('swell', 0.0, 2, (('first', 0, None, 0.9),)),
                 ('lilt', 0.7, 1, (('all', 0, 0.4, 0.8), ('all', 0.5, 0.3, 0.6), ('all', 'and', 0.4, 0.7)))),
    'electro': (('held', 0.0, 4, ()),
                ('stab_one', 0.0, 2, (('first', 0, None, 0.9),)),
                ('offbeat', 0.45, 3, (('all', 'and', 0.3, 0.8),)),
                ('gate8', 0.7, 2, (('all', 0, 0.35, 0.85), ('all', 'and', 0.35, 0.7)))),
    'jazz': (('held', 0.0, 4, ()),
             ('charleston', 0.3, 3, (('first', 0, 0.9, 0.9), ('second', 'and', None, 0.8))),
             ('anticip', 0.4, 2, (('last', 'and', None, 0.85),)),
             ('two', 0.5, 2, (('first', 0, None, 0.85), ('mid', 0, None, 0.75)))),
}
_STYLE_SCHEMES = {     # schemi in piu', solo per quello stile
    'reggaeton': (('dembow', 0.0, 5, (('even', 0, 0.25, 0.8), ('even', 'a', 0.2, 0.6), ('odd', 0, 0.25, 0.7),
                                      ('odd', 'and', 0.2, 0.65))),),
    'tango': (('marcato', 0.0, 5, (('all', 0, 0.4, 0.8),)),),
    'disco': (('octave_pump', 0.3, 4, (('all', 'and', 0.25, 0.75),)),),
}

# Respiro (CC11): livello per sezione, profondita' per famiglia, forme di frase (x = 0..4 battute -> -1..1)
_SECTION_EXPR = {'intro': 82, 'verse': 88, 'chorus': 95, 'fill': 92, 'bridge': 90, 'break': 78,
                 'ending': 86, 'outro': 82}       # stretti: il volume del pad non deve pompare (l'utente, 12-22)
_FIG_DENSITY = {'intro': 0.3, 'verse': 0.5, 'chorus': 0.68, 'fill': 0.75, 'bridge': 0.6, 'break': 0.25}
_SECTION_VEL = {'intro': 0.85, 'chorus': 1.08, 'fill': 1.05}
_EXPR_DEPTH = {'ballad': 8, 'rock': 5, 'funk': 4, 'reggae': 4, 'latin': 5, 'compound': 6, 'electro': 4,
               'jazz': 6}
_SHAPES = {
    'swell': lambda x: x / 2.0 - 1.0,
    'arch': lambda x: math.sin(math.pi * x / 4.0) * 1.6 - 0.6,
    'breath': lambda x: 0.4 - 0.8 * math.sin(math.pi * (x % 1.0)) + 0.15 * x,
    'wave2': lambda x: 0.8 * math.sin(math.pi * x),
    'lift_end': lambda x: -0.3 + (0.0 if x < 3.0 else (x - 3.0) * 1.1) + 0.05 * x,
    'fall_rise': lambda x: 0.8 * math.cos(math.pi * x / 2.0),
    'terrace': lambda x: -0.6 + 0.4 * int(min(x, 3.999)) + 0.1 * (x % 1.0),
    'sigh': lambda x: 0.6 - 0.5 * x / 4.0 - 0.5 * math.sin(math.pi * (x % 2.0) / 2.0),
}
_SHAPE_NAMES = tuple(_SHAPES)


class PadHistory:
    """Memoria del pad in band-gen: figure recenti, schemi e forme di respiro delle ultime frasi, il piano
    della frase di 4 battute in corso, l'ultimo CC11 e la sezione (per raccordare i cambi)."""

    def __init__(self):
        self.figures = deque(maxlen=10)     # figure usate di recente (mai di nuovo finche' ci sono)
        self.schemes = deque(maxlen=2)
        self.shapes = deque(maxlen=3)
        self.phrase = None                  # (indice frase, [4 figure o None], schema, forma)
        self.expr = None                    # ultimo CC11 mandato
        self.section = None
        self.hanging = False                # l'ultima battuta e' finita su una variante da risolvere
        self.last = None                    # (figura, schema, forma) dell'ultima battuta (diagnostica, test)


def _wchoice(rng, items, weights):
    tot = sum(weights)
    x = rng.random() * tot
    for it, w in zip(items, weights):
        x -= w
        if x < 0:
            return it
    return items[-1]


def _pad_family(style, mov):
    if style == 'tarantella' or (mov and sum(1 for _, L in mov if abs(L - 1.5) < 1e-6) * 2 > len(mov)):
        return 'compound'
    return _PAD_FAMILY.get(style, 'rock')


def _new_phrase(h, idx, fam, style, intensity, section, rng):
    schemes = _HIT_SCHEMES[fam] + _STYLE_SCHEMES.get(style, ())
    usable = [s for s in schemes if s[1] <= intensity + 1e-9]
    if section in ('intro', 'break'):
        usable = [s for s in usable if len(s[3]) <= 1] or usable
    fresh = [s for s in usable if s[0] not in h.schemes] or usable
    sch = _wchoice(rng, fresh, [s[2] for s in fresh])
    shapes = [n for n in _SHAPE_NAMES if n not in h.shapes]
    if section == 'intro':
        shapes = [n for n in shapes if n in ('swell', 'lift_end', 'terrace', 'arch')] or shapes
    shape = rng.choice(shapes)
    dens = _FIG_DENSITY.get(section, 0.5) + 0.25 * (intensity - 0.5)
    want = [rng.random() < dens - 0.1, rng.random() < dens, rng.random() < dens, rng.random() < dens + 0.25]
    need = 1 if section in ('intro', 'break') else 2
    order = [3, 1, 2, 0]
    for i in order:
        if sum(want) >= need:
            break
        want[i] = True
    figs, used = [], set(h.figures)
    names = tuple(_FIGURES)
    for slot in range(4):
        if not want[slot]:
            figs.append(None)
            continue
        cand = [n for n in names if n not in used]
        if not cand:                                                 # tutte usate: la meno recente
            cand = [h.figures[0]] if h.figures else list(names)
        pref = _FIG_START if slot == 0 else (_FIG_END if slot == 3 else ())
        w = [3.0 if n in pref else 1.0 for n in cand]
        f = _wchoice(rng, cand, w)
        figs.append(f)
        used.add(f)
        h.figures.append(f)
    h.schemes.append(sch[0])
    h.shapes.append(shape)
    h.phrase = (idx, figs, sch, shape)
    return h.phrase


def _slot_pos(slot, mov, bar_q):
    n = len(mov)
    half = math.floor(bar_q) / 2.0 if bar_q >= 1 else 0.0
    if slot == 'm1':
        return mov[1][0] if n > 1 else half
    if slot == 'mid':
        return mov[n // 2][0] if n > 1 else half
    s, L = mov[-1]
    if slot == 'last':
        return s if n >= 3 else s + 0.5
    return s + max(0.5, L - 0.5)                                     # 'late': ultimo ottavo


def _offset(pos, L):
    if pos == 'and':
        return L - 0.5 if L >= 1.0 else None
    if pos == 'e':
        return 0.25
    if pos == 'a':
        return L - 0.25
    return float(pos)


def _sel(which, i, n):
    return (which == 'all' or (which == 'first' and i == 0) or (which == 'second' and i == 1)
            or (which == 'mid' and n > 1 and i == n // 2) or (which == 'last' and n > 1 and i == n - 1)
            or (which == 'even' and i % 2 == 0) or (which == 'odd' and i % 2 == 1)
            or (which == 'notfirst' and i > 0))


def _pad_bar(style, intensity, rng, beats_q, bar_q, base, bar_index, section, h):
    mov = _movements(beats_q, bar_q)
    fam = _pad_family(style, mov)
    idx = bar_index // 4
    pos = bar_index % 4
    if h.phrase is None or h.phrase[0] != idx:
        _new_phrase(h, idx, fam, style, intensity, section, rng)
    _, figs, sch, shape = h.phrase
    ev = []
    # movimento: risolve la battuta prima rimasta sospesa, poi la figura del posto
    t_last = -1.0
    if h.hanging:
        ev.append((0.0, 'move', ('home',)))
        t_last = 0.0
        h.hanging = False
    fig = figs[pos]
    if fig is not None:
        last_var = None
        for slot, var in _FIGURES[fig]:
            t = _slot_pos(slot, mov, bar_q)
            if t <= t_last + 1e-6:
                t = t_last + 0.5
            if t >= bar_q - 1e-6:
                continue
            ev.append((float(round(t, 6)), 'move', (var,)))
            t_last = t
            last_var = var
        h.hanging = last_var is not None and last_var != 'home' and (
            last_var in _RESOLVING or pos == 3 and rng.random() < 0.5)
    # ritmo: lo schema della frase, coerente; respira un po' (qualche colpo saltato) e spinge a fine frase
    scale = (0.7 + 0.5 * intensity) * _SECTION_VEL.get(section, 1.0)
    n = len(mov)
    drop = 0.12 * (1.0 - intensity) + (0.25 if section in ('intro', 'break') else 0.0)
    rules = list(sch[3])
    if pos == 3 and fam in ('rock', 'ballad', 'jazz', 'latin', 'compound') and rng.random() < 0.5 \
            and not any(r[0] == 'last' and r[1] == 'and' for r in rules):
        rules.append(('last', 'and', None, 0.8))                     # anticipo che chiama la frase dopo
    hits = {}
    for i, (s, L) in enumerate(mov):
        for (which, p, dur, f) in rules:
            if not _sel(which, i, n):
                continue
            off = _offset(p, L)
            if off is None or off < 0 or off >= L - 1e-6:
                continue
            t = float(round(s + off, 6))
            if t >= bar_q - 1e-6 or t in hits:
                continue
            if (i > 0 or off > 0) and rng.random() < drop:
                continue
            d = None if dur is None else round(min(dur, bar_q - t), 6)
            hits[t] = (d, max(1, min(127, int(round(base * scale * (0.5 + 0.5 * f))) + rng.randint(-3, 3))))
    for t, data in hits.items():
        ev.append((t, 'hit', data))
    # respiro
    ev += _pad_expr(fam, intensity, section, pos, shape, mov, bar_q, h, rng)
    h.last = (fig, sch[0], shape)
    order = {'expr': 0, 'move': 1, 'hit': 2}
    return sorted(ev, key=lambda e: (e[0], order[e[1]]))


def _pad_expr(fam, intensity, section, pos, shape, mov, bar_q, h, rng):
    level = _SECTION_EXPR.get(section, 84) + (intensity - 0.5) * 24.0
    depth = _EXPR_DEPTH.get(fam, 10) * (0.7 + 0.5 * intensity)
    fn = _SHAPES[shape]
    start = h.expr
    ramp = start is not None and h.section is not None and h.section != section
    out = []
    last = start

    def val(t):
        v = level + depth * fn(pos + t / bar_q)
        if ramp:                                                     # cambio di sezione: raccordo sulla battuta
            k = min(1.0, 1.5 * t / bar_q)
            v = start + (v - start) * k
        return max(30, min(120, int(round(v))))

    if fam == 'electro' and intensity >= 0.3:                        # finto sidechain: buco sul movimento
        dip = 1.0 - (0.15 + 0.2 * intensity)
        step = 2 if len(mov) > 4 else 1
        for (s, L) in mov[::step]:
            v = val(s)
            for t, x in ((s, int(round(v * dip))), (s + min(0.5, L / 2.0), v)):
                if t < bar_q - 1e-6 and len(out) < 8:
                    out.append((float(round(t, 6)), 'expr', (max(0, min(127, x)),)))
                    last = x
    else:
        n8 = max(1, int(round(bar_q * 2)))
        stride = max(1, -(-n8 // 8))
        for k in range(0, n8, stride):
            t = k * 0.5
            v = val(t)
            if last is None or abs(v - last) >= 2 or (k == 0 and v != last):
                if len(out) < 8:
                    out.append((float(round(t, 6)), 'expr', (v,)))
                    last = v
    h.expr = last if last is not None else h.expr
    h.section = section
    return out


# ---------------------------------------------------------------------------- API di battuta

def guitar_program(drum_style):
    return 27 if drum_style in GTR_ELECTRIC else 25


def guitar_chord(chord):
    if chord is None:
        return ()
    root = chord.root % 12
    bass = chord.bass % 12 if getattr(chord, 'bass', None) is not None and chord.bass >= 0 else root
    pcs = _roles(chord)
    fifth = next(((root + i) % 12 for i in (7, 6, 8) if (root + i) % 12 in chord.tones), None)
    if fifth is not None and fifth not in pcs:
        pcs.append(fifth)                # sulla chitarra la quinta c'e' quasi sempre (la forma la sceglie voicing)
    pcs = [pc for pc in pcs if pc != bass][:5]
    low = GTR_BASS_LOW + (bass - GTR_BASS_LOW) % 12
    top = low + 12
    return tuple([low] + sorted(top + (pc - top) % 12 for pc in pcs))


def plan_bar(inst, chord, prev_voicing, style='rock', intensity=0.5, rng=None, beats_q=None, bar_q=4.0,
             changed=True, low=48, high=72, base_vel=None, bar_index=0, section='verse', history=None):
    if inst not in INSTRUMENTS:
        raise ValueError(inst)
    if inst == 'guitar':                 # la pennata la fa il Ritmo del router sull'accordo tenuto
        return guitar_chord(chord), []
    rng = rng or random.Random(0)
    intensity = max(0.0, min(1.0, float(intensity)))
    base = base_vel if base_vel is not None else START_VELOCITY[inst]
    prev = tuple(prev_voicing) if prev_voicing else ()
    if inst == 'pad':                    # il voicing lo decidono pad_change/pad_variant all'invio: qui solo il piano
        v = prev or voicing(chord, None, low, high)
        if not v:
            return v, []
        h = history if history is not None else PadHistory()
        return v, _pad_bar(style, intensity, rng, beats_q, bar_q, base, int(bar_index), section, h)
    v = voicing(chord, prev or None, low, high)
    if not v:
        return v, []
    return v, _piano(style, intensity, rng, beats_q, bar_q, base)
