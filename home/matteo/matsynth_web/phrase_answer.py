"""Risposta alle frasi della band dal vivo (Fase D): ascolta la melodia, riconosce la fine
di una frase e ne genera la risposta. Modulo PURO: niente thread, MIDI o orologio; solo
numeri (stdlib), cosi' si prova senza hardware e pesa pochissimo sul Pi.

Unita': tutti i tempi sono in QUARTI (movimenti) sull'orologio della band, assoluti per
l'ascolto, relativi per la risposta.

API
---
PhraseListener(rest_beats=1.0, min_notes=4)
    .note_on(note, vel, beat)  -> Phrase | None
    .note_off(note, beat)      -> Phrase | None
    .poll(now_beat)            -> Phrase | None   (da chiamare a ogni giro del thread)
    .reset()                   (se l'utente ha ricominciato / la band si ferma)
  Restituisce la frase UNA volta, quando la pausa e' >= rest_beats dopo >= min_notes note
  (con note ancora tenute non finisce mai). Pause con meno note: la mini-frase si scarta.
Phrase = lista di Ev(interval, dur, pos, vel, pitch, beat, ioi) con le proprieta'
    start_beat, end_beat (rilascio ultima nota), span, lo, hi (registro) e .pitches:
    interval = semitoni dalla nota prima (0 la prima), dur = durata in quarti, pos = posizione
    nel movimento (0..1, attacco % 1), vel, pitch/beat assoluti, ioi = distanza dall'attacco dopo.
PhraseModel(max_states=400)
    .learn(phrase)   Markov a ordine variabile 1-3 su (intervallo, durata, posizione), quantizzati;
                     parte con una tabella di base (BASE_PHRASES); i contesti piu' vecchi sono
                     scartati oltre max_states (tetto di RAM).
scale_from_chords(chords) -> set di classi di nota (0-11): unione dei toni degli accordi recenti
    (Chord di chord_live) piu' le note di passaggio tipiche della tonalita' piu' probabile.
answer_start(phrase, now_beat=None) -> beat assoluto (intero) del prossimo movimento utile
    dopo la pausa.
answer(phrase, chord_at, scale_pcs, rng, copy=0.5, length=None, model=None, start=None)
    -> [(beat_relativo, nota MIDI, durata, velocity), ...] ordinata per beat.
    beat_relativo e' contato da `start` (default answer_start(phrase)); chord_at(beat_assoluto)
    deve restituire il Chord di quel momento (o None). copy: 0 inventa (Markov), 1 ricalca ritmo e
    profilo della domanda (trasposti); in mezzo si mescolano. length: quarti (default: la domanda).
    Note forti (su movimento intero, lunghe, ultima) -> toni dell'accordo; le altre -> scala.
    Deterministico: usa solo `rng` (un random.Random).
    La band (band_player.py) lo usa legato all'accordo: `length` e' la durata che resta all'accordo della frase
    (o quella che aveva l'ultima volta, al ritorno su un accordo con frasi memorizzate) e nessuna nota esce da
    [start, start + length): ogni nota e' tagliata a fine lunghezza. `phrase` puo' essere una frase memorizzata
    molte battute prima: conta solo il suo profilo (ritmo, intervalli, registro), non quando e' stata suonata.
"""

from collections import namedtuple

Ev = namedtuple('Ev', 'interval dur pos vel pitch beat ioi')

_DURS = (0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0)     # durate/IOI quantizzate (quarti)
_MAX_NOTES = 64
_EPS = 1e-6


def _qdur(x):
    return min(_DURS, key=lambda d: abs(d - x))


def _qpos(x):
    return int(round((x % 1.0) * 4)) % 4 / 4.0


def _clip(iv, n=12):
    return max(-n, min(n, iv))


class Phrase(list):
    """Lista di Ev con qualche comodita'."""

    @property
    def start_beat(self):
        return self[0].beat if self else 0.0

    @property
    def end_beat(self):
        return max((e.beat + e.dur for e in self), default=0.0)

    @property
    def span(self):
        return max(0.25, self.end_beat - self.start_beat)

    @property
    def pitches(self):
        return [e.pitch for e in self]

    @property
    def lo(self):
        return min(self.pitches)

    @property
    def hi(self):
        return max(self.pitches)


def _build_phrase(notes):
    """notes: [(pitch, vel, on, off)] ordinate per attacco -> Phrase."""
    out = Phrase()
    for i, (p, v, on, off) in enumerate(notes):
        ioi = notes[i + 1][2] - on if i + 1 < len(notes) else off - on
        out.append(Ev(0 if i == 0 else p - notes[i - 1][0], max(0.05, off - on),
                      on % 1.0, v, p, on, max(0.05, ioi)))
    return out


class PhraseListener:
    """Raccoglie le note della melodia e dice quando una frase e' finita."""

    def __init__(self, rest_beats=1.0, min_notes=4):
        self.rest_beats = rest_beats
        self.min_notes = min_notes
        self.reset()

    def reset(self):
        self._done = []            # (pitch, vel, on, off)
        self._held = {}            # pitch -> (vel, on)
        self._last_off = None

    def _check(self, beat):
        if self._held or not self._done or beat - self._last_off < self.rest_beats - _EPS:
            return None
        notes = sorted(self._done, key=lambda n: n[2])
        self._done = []
        self._last_off = None
        return _build_phrase(notes) if len(notes) >= self.min_notes else None

    def note_on(self, note, vel, beat):
        ph = self._check(beat)
        self._held[note] = (vel, beat)
        return ph

    def note_off(self, note, beat):
        h = self._held.pop(note, None)
        if h is None:
            return None
        self._done.append((note, h[0], h[1], max(beat, h[1] + 0.05)))
        self._last_off = max(self._last_off or 0.0, beat)
        return None

    def poll(self, now_beat):
        return self._check(now_beat)


# Frasi tipiche di base: (intervallo, durata/IOI, posizione). Servono solo a non partire vuoti.
BASE_PHRASES = (
    ((0, 1.0, 0.0), (2, 0.5, 0.0), (2, 0.5, 0.5), (-1, 1.0, 0.0), (-3, 2.0, 0.0)),
    ((0, 0.5, 0.0), (2, 0.5, 0.5), (3, 0.5, 0.0), (2, 0.5, 0.5), (-2, 1.0, 0.0), (-3, 1.0, 0.0)),
    ((0, 1.0, 0.0), (4, 1.0, 0.0), (-2, 0.5, 0.0), (-2, 0.5, 0.5), (-3, 2.0, 0.0)),
    ((0, 0.5, 0.5), (3, 0.5, 0.0), (2, 1.0, 0.5), (-5, 1.5, 0.0), (2, 0.5, 0.5), (-2, 1.0, 0.0)),
    ((0, 1.5, 0.0), (-2, 0.5, 0.5), (-1, 1.0, 0.0), (-2, 1.0, 0.0), (5, 2.0, 0.0)),
    ((0, 0.5, 0.0), (-2, 0.5, 0.5), (-2, 0.5, 0.0), (-1, 0.5, 0.5), (4, 1.0, 0.0), (-4, 1.0, 0.0)),
    ((0, 1.0, 0.0), (7, 1.0, 0.0), (-2, 0.5, 0.0), (-1, 0.5, 0.5), (-4, 2.0, 0.0)),
    ((0, 0.25, 0.0), (2, 0.25, 0.25), (1, 0.25, 0.5), (2, 0.25, 0.75), (3, 1.0, 0.0), (-5, 1.0, 0.0)),
)


def seed_phrase(rng, center=72, vel=80):
    """Una frase di partenza (da una delle frasi tipiche) nel registro `center`, per INVENTARE senza una domanda
    suonata: answer(seed_phrase(...), ..., copy=0) pesca dal modello restando in quel registro."""
    base = BASE_PHRASES[rng.randrange(len(BASE_PHRASES))]
    out, pitch, beat = Phrase(), int(center), 0.0
    for i, (iv, ioi, _pos) in enumerate(base):
        pitch += 0 if i == 0 else iv
        out.append(Ev(0 if i == 0 else iv, max(0.05, ioi * 0.85), beat % 1.0, vel, pitch, beat, max(0.05, ioi)))
        beat += ioi
    return out


def _symbols(phrase):
    return [(_clip(e.interval), _qdur(e.ioi), _qpos(e.pos)) for e in phrase]


class PhraseModel:
    """Markov a ordine variabile 1-3; contesto () = distribuzione iniziale/di ripiego."""

    ORDER = 3
    MAX_NEXT = 8

    def __init__(self, max_states=400, base=BASE_PHRASES):
        self.max_states = max_states
        self.table = {}            # contesto (tuple di simboli) -> {simbolo: conteggio}
        for ph in base or ():
            self._learn_symbols(self._base_symbols(ph))

    @staticmethod
    def _base_symbols(ph):
        return [(_clip(i), _qdur(d), _qpos(p)) for i, d, p in ph]

    def __len__(self):
        return len(self.table)

    def learn(self, phrase):
        if len(phrase) >= 2:
            self._learn_symbols(_symbols(phrase))

    def _learn_symbols(self, syms):
        for i, s in enumerate(syms):
            for k in range(0, min(self.ORDER, i) + 1):
                ctx = tuple(syms[i - k:i])
                nxt = self.table.pop(ctx, None) or {}      # pop+reinserimento: il piu' vecchio resta in testa
                nxt[s] = nxt.get(s, 0) + 1
                if len(nxt) > self.MAX_NEXT:
                    del nxt[min(nxt, key=nxt.get)]
                self.table[ctx] = nxt
        while len(self.table) > self.max_states:
            for key in self.table:
                if key:                                    # il contesto () non si scarta mai
                    del self.table[key]
                    break
            else:
                break

    def sample(self, history, rng, pos=None):
        """Prossimo simbolo dato lo storico; se `pos` e' dato preferisce simboli con quella posizione."""
        for k in range(min(self.ORDER, len(history)), -1, -1):
            nxt = self.table.get(tuple(history[len(history) - k:]) if k else ())
            if not nxt:
                continue
            items = sorted(nxt.items())
            if pos is not None:
                match = [it for it in items if it[0][2] == pos]
                if match:
                    items = match
            return _weighted(items, rng)
        return (0, 1.0, 0.0)


def _weighted(items, rng):
    tot = sum(c for _, c in items)
    r = rng.random() * tot
    for s, c in items:
        r -= c
        if r < 0:
            return s
    return items[-1][0]


_DEFAULT = None


def default_model():
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = PhraseModel()
    return _DEFAULT


_MAJOR = (0, 2, 4, 5, 7, 9, 11)


def scale_from_chords(chords):
    """Classi di nota (set 0-11) adatte agli accordi recenti: i loro toni piu' le note della
    scala maggiore (di una fondamentale possibile) che li contiene tutti, scegliendo la migliore."""
    chords = [c for c in chords if c is not None]
    if not chords:
        return set(_MAJOR)
    tones = set()
    for c in chords:
        tones.update(c.tones)
    best, best_sc = 0, None
    for k in range(12):
        sc = {(k + i) % 12 for i in _MAJOR}
        cover = sum(1 for c in chords for t in c.tones if t in sc)
        rootfit = sum(1 for c in chords if c.root in sc)
        key = (cover, rootfit, k == chords[-1].root)
        if best_sc is None or key > best_sc:
            best, best_sc = k, key
    return tones | {(best + i) % 12 for i in _MAJOR}


def answer_start(phrase, now_beat=None):
    t = phrase.end_beat if now_beat is None else max(now_beat, phrase.end_beat)
    n = int(t)
    return float(n if t - n < _EPS else n + 1)


def _snap(pitch, pcs, lo, hi, toward=0):
    """Nota piu' vicina a `pitch` con classe in pcs dentro [lo, hi]; a parita' vince la direzione `toward`."""
    if not pcs:
        return max(lo, min(hi, pitch))
    best, bk = None, None
    for d in range(0, 7):
        for sgn in (1, -1):
            n = pitch + sgn * d
            if lo <= n <= hi and n % 12 in pcs:
                k = (d, 0 if (sgn == (1 if toward >= 0 else -1)) else 1)
                if bk is None or k < bk:
                    best, bk = n, k
        if best is not None:
            return best
    return max(lo, min(hi, pitch))


def answer(phrase, chord_at, scale_pcs, rng, copy=0.5, length=None, model=None, start=None):
    if not phrase:
        return []
    model = model or default_model()
    start = answer_start(phrase) if start is None else start
    length = phrase.span if length is None else length
    qsyms = _symbols(phrase)
    lo, hi = phrase.lo, phrase.hi
    mid = (lo + hi) / 2.0
    lo_lim, hi_lim = max(0, lo - 3), min(127, hi + 3)
    scale = set(scale_pcs) if scale_pcs else set(range(12))
    vmean = sum(e.vel for e in phrase) / len(phrase)

    # trasposizione della copia: sempre un po' variata, ma nel registro della domanda
    shift = rng.choice((-5, -3, -2, 0, 0, 2, 3, 5))
    pitch = phrase[0].pitch + shift
    if abs(pitch - mid) > (hi - lo) / 2.0 + 4:
        pitch = phrase[0].pitch

    out, hist = [], []
    cursor, j = 0.0, 0
    while cursor < length - 0.12 and len(out) < _MAX_NOTES:
        frac = cursor % 1.0
        if rng.random() < copy:
            e = phrase[j % len(phrase)]
            sym, dur, vel = qsyms[j % len(phrase)], e.dur, e.vel
            ioi, iv = e.ioi, e.interval
            if j % len(phrase) == 0:
                iv = 0 if not out else _clip(phrase[0].pitch - phrase[-1].pitch)
            j += 1
            if copy < 1.0 and rng.random() < (1.0 - copy) * 0.5:
                iv += rng.choice((-2, -1, 1, 2))
        else:
            sym = model.sample(hist, rng, _qpos(frac))
            iv, ioi = sym[0], sym[1]
            dur = ioi * 0.85
            vel = vmean * (0.9 + 0.2 * rng.random())
            if not out:
                iv = 0
        hist.append(sym)
        hist = hist[-model.ORDER:]
        ioi = max(0.25, ioi)
        # il registro: se la nota esce dal registro della domanda, rimbalza
        cand = pitch + iv if out else pitch
        if cand > hi_lim or cand < lo_lim:
            cand = pitch - iv
        if cand > hi_lim or cand < lo_lim:
            cand = int(mid)
        d = min(dur, length - cursor)
        strong = frac < _EPS or ioi >= 1.0 or cursor + ioi >= length - 0.12
        if strong:
            ch = chord_at(start + cursor)
            pcs = set(ch.tones) if ch is not None else scale
        else:
            pcs = scale
        pitch = cand                  # il profilo prosegue dalla nota ideale, non da quella agganciata
        n = _snap(int(round(cand)), pcs, lo_lim, hi_lim, iv)
        v = int(max(1, min(127, vel * (1.0 if strong else 0.88))))
        out.append((cursor, n, max(0.1, d), v))
        cursor += ioi
    return out
