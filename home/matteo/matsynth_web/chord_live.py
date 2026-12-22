"""Accordo che sto suonando, dal vivo, da tutta la tastiera (melodia compresa): lo segue la band (band_player.py).

Stesse regole di sigla del Leggio (static/js/score_model.js, `chordOf`: modelli, punteggio, soglie), cosi' band e
Leggio danno lo stesso accordo; qui in semitoni (la grafia giusta, E/G# o E/Ab, la fa il Leggio).

In piu', le regole del "dal vivo" perche' la band non vada dietro a ogni nota:
- peso di ogni nota = forza; il pedale tiene; una nota lasciata cala in RELEASE_S (arpeggi), poi si ricontrolla;
  quando attacco un accordo nuovo (>= GROUP_MIN note insieme) le note di prima pesano poco (cambio legato);
  la nota alta attaccata da sola sopra l'accordo (la melodia) non conta finche' e' corta, la piu' grave ha un
  premio (fondamentale probabile);
- i colori dello stesso accordo (C, C6, Cadd9, Cmaj7) non lo cambiano: conta la famiglia (FAMILY);
- una nota sola non cambia mai l'accordo, neanche una melodia senza accordo sotto (servono 2 note tenute o col
  pedale: quelle appena lasciate aiutano soltanto); due note lo cambiano solo se sono basso + terza o quinta;
- isteresi: il nuovo accordo deve battere quello in corso di un margine, piu' basso vicino al movimento;
- la decisione si prende WINDOW_S dopo l'ultima nota attaccata (un accordo a mano sparge le note di 10-40 ms).

Accordi stabili (accordo di base + abbellimenti):
- due mani, divise da un punto stimato dal vivo (split): il basso e' la nota piu' grave della SINISTRA che suona
  davvero (tasto giu' anche se sopra la destra cambia; col pedale se attaccata da poco); la destra da' il colore;
- passa subito solo un cambio vero: basso nuovo attaccato adesso, col gruppo intero o fondamentale con almeno 3
  note giu'; oppure un gruppo pieno senza sinistra sotto. Il resto deve durare (CONFIRM_BEATS movimenti, di piu'
  sulla stessa fondamentale: SAME_ROOT_BEATS, SUS_BEATS): la destra che cambia sopra la stessa sinistra (note di
  volta, A/E sopra E), la sinistra che cammina (basso + una nota), un rivolto di passaggio, C -> C7 -> C;
- l'accordo in corso si difende col colore della sua famiglia che spiega meglio le note (9, 11, 13, 6...);
- il nome ha l'isteresi: dentro lo stesso accordo non cambia (un rivolto tiene la sigla), al cambio si preferisce
  la sigla gia' vista per quell'accordo o la piu' semplice se una nota di colore e' leggera (SUFFIX_TOL);
- i movimenti si misurano col battito che la band passa a update (stima dei secondi per movimento).
Misura sul suonato vero: tools/chord_stability.py.

Modulo puro: niente thread ne' I/O; gli istanti sono quelli che passa chi lo usa (secondi, monotonic).
"""

from collections import namedtuple

WINDOW_S = 0.03            # note attaccate entro questo tempo sono un accordo solo (come strum.WINDOW_MS)
GROUP_MIN = 3              # un gruppo nuovo di almeno tante note attaccate insieme e' un accordo nuovo...
OLD_W = 0.15               # ...e le note di prima (tenute, col pedale, appena lasciate) pesano cosi'
MELODY_S = 0.25            # nota sopra l'accordo, attaccata da sola e tenuta meno di cosi': melodia, non conta
                           # (neanche dopo, lasciata o tenuta dal pedale)
BASS_W = 1.5               # premio alla nota piu' grave
RELEASE_S = 0.25           # una nota lasciata (senza pedale) pesa ancora per un po', calando: arpeggi
MARGIN_ON_BEAT = 0.15      # di quanto il nuovo accordo deve battere il vecchio, sul movimento...
MARGIN_OFF_BEAT = 0.4      # ...e a meta' movimento
MIN_SCORE = 0.3            # sotto: nessun accordo (come chordOf)
# Mani e conferma (accordi stabili): la sinistra da' il basso, la destra il colore
SPLIT_LOW, SPLIT_HIGH = 43, 62   # limiti del punto di divisione fra le mani (stimato dal vivo)
SPLIT_GAP = 10.0           # distanza minima fra il centro della sinistra e quello della destra
SPLIT_RATE = 0.08          # quanto si sposta il centro di una mano a ogni nota
PEDAL_HALF_S = 1.2         # una nota tenuta dal pedale (tasto gia' lasciato) dimezza il peso in tanto: suona e cala
BASS_MEM_BEATS = 2.0       # col pedale, una nota della sinistra fa da basso per tanti movimenti dall'attacco
CONFIRM_BEATS = 0.6        # cambio senza basso nuovo (solo la destra, rivolto di passaggio): deve durare tanto
SAME_ROOT_BEATS = 0.9      # stessa fondamentale, altra famiglia (C -> C7, Cm, Csus4): conferma piu' lunga
SUS_BEATS = 1.2            # sus/7sus4 sulla stessa fondamentale: di solito e' di passaggio
SPB_DEFAULT = 0.5          # secondi per movimento finche' non si stima dal battito passato a update
SUFFIX_TOL = 0.6           # sigla piu' semplice (o quella gia' vista per l'accordo) se perde meno di tanto
                           # (una nota di colore leggera, peso <~ 0.3 della piu' forte, non cambia il nome)

NAMES = ('C', 'Db', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B')

# Come CHORD_DEFS di score_model.js, in semitoni: (sigla, intervalli, estensioni)
_DEFS = (
    ('', (0, 4, 7), ()), ('m', (0, 3, 7), ()), ('7', (0, 4, 7, 10), ()), ('maj7', (0, 4, 7, 11), ()),
    ('m7', (0, 3, 7, 10), ()), ('5', (0, 7), ()), ('dim', (0, 3, 6), ()), ('aug', (0, 4, 8), ()),
    ('sus4', (0, 5, 7), ()), ('sus2', (0, 2, 7), ()), ('6', (0, 4, 7, 9), ()), ('m6', (0, 3, 7, 9), ()),
    ('m7b5', (0, 3, 6, 10), ()), ('dim7', (0, 3, 6, 9), ()), ('m(maj7)', (0, 3, 7, 11), ()),
    ('9', (0, 4, 7, 10), (2,)), ('maj9', (0, 4, 7, 11), (2,)), ('m9', (0, 3, 7, 10), (2,)),
    ('add9', (0, 4, 7), (2,)), ('7sus4', (0, 5, 7, 10), ()), ('madd9', (0, 3, 7), (2,)), ('6/9', (0, 4, 7, 9), (2,)),
    ('13', (0, 4, 7, 10), (9,)), ('7b9', (0, 4, 7, 10), (1,)), ('7#9', (0, 4, 7, 10), (3,)),
    ('m11', (0, 3, 7, 10), (5,)), ('maj7#11', (0, 4, 7, 11), (6,)),
)


class _Def(namedtuple('_Def', 'suffix iv ext_mask miss_fifth index')):
    pass


def _build():
    out = []
    for i, (suffix, base, ext) in enumerate(_DEFS):
        iv = base + ext
        mask = 0
        for e in ext:
            mask |= 1 << e
        has7 = 10 in iv or 11 in iv or suffix == 'dim7'
        out.append(_Def(suffix, iv, mask, 0.2 if has7 else 0.7, i))
    return tuple(out)


CHORDS = _build()


def _table():
    """Per ogni fondamentale: (modello, classi, estensioni, bit della quinta, costo senza quinta, costo fisso), a
    maschere di 12 bit. Decidere un accordo prova ~150 modelli nel thread che suona: sul Pi, nota per nota,
    costava 2-9 ms (12-22); con le maschere e le somme gia' fatte costa una frazione."""
    out = []
    for root in range(12):
        row = []
        for d in CHORDS:
            mask = ext = 0
            for i in d.iv:
                mask |= 1 << ((root + i) % 12)
                if (d.ext_mask >> i) & 1:
                    ext |= 1 << ((root + i) % 12)
            fifth = 1 << ((root + 7) % 12) if 7 in d.iv else 0
            row.append((d, mask, ext, fifth, d.miss_fifth, 0.06 * len(d.iv) + 0.001 * d.index))
        out.append(tuple(row))
    return tuple(out)


_TABLE = _table()
_BY_SUFFIX = {d.suffix: d for d in CHORDS}

# root, bass: classi 0-11; tones: classi dell'accordo (fondamentale prima); score: quanto e' sicuro
Chord = namedtuple('Chord', 'root suffix bass tones score')

# Famiglia di ogni sigla: dentro la stessa famiglia l'accordo per la band non cambia (cambia il colore)
FAMILY = {'': 'M', '6': 'M', 'maj7': 'M', 'add9': 'M', '6/9': 'M', 'maj9': 'M', 'maj7#11': 'M',
          '7': '7', '9': '7', '13': '7', '7b9': '7', '7#9': '7',
          'm': 'm', 'm6': 'm', 'm7': 'm', 'm9': 'm', 'madd9': 'm', 'm11': 'm', 'm(maj7)': 'm',
          '7sus4': 'sus4', 'sus4': 'sus4', 'sus2': 'sus2', '5': '5', 'dim': 'dim', 'dim7': 'dim', 'm7b5': 'm7b5',
          'aug': 'aug'}


_FAMILY_DEFS = {f: tuple(d.index for d in CHORDS if FAMILY[d.suffix] == f) for f in set(FAMILY.values())}


def same_chord(a, b):
    """Stesso accordo per la band (stessa fondamentale e famiglia, il basso non conta)?"""
    return a is not None and b is not None and a.root == b.root and FAMILY[a.suffix] == FAMILY[b.suffix]


def chord_name(ch):
    if ch is None:
        return ''
    name = NAMES[ch.root] + ch.suffix
    return name if ch.bass == ch.root else name + '/' + NAMES[ch.bass]


def _make(root, d, bass, score):
    return Chord(root, d.suffix, bass, tuple((root + i) % 12 for i in d.iv), score)


def score_of(w, root, d, bass):
    """Punteggio di chordOf per la fondamentale `root` e il modello `d` sui pesi normalizzati `w`."""
    if not w[root]:
        return None
    if bass >= 0 and bass != root and (d.ext_mask & (1 << ((bass - root) % 12))):
        return None
    ins = miss = miss_fifth = 0.0
    mask = 0
    for i in d.iv:
        pc = (root + i) % 12
        mask |= 1 << pc
        if w[pc]:
            ins += w[pc]
        elif i == 7:
            miss_fifth += 1
        else:
            miss += 1
    slash = bass >= 0 and bass != root and not (mask & (1 << bass))
    out = 0.0
    for i in range(12):
        if w[i] and not (mask >> i) & 1 and not (slash and i == bass):
            out += w[i]
    return (ins - 1.2 * out - 0.7 * miss - d.miss_fifth * miss_fifth + (0.4 if bass == root else 0.0)
            - (0.35 if slash else 0.0) - 0.06 * len(d.iv) - 0.001 * d.index)


def _normalize(weights):
    top = max(weights)
    if top <= 0:
        return None, ()
    w = [x / top if x / top >= 0.12 else 0.0 for x in weights]
    return w, tuple(i for i in range(12) if w[i])


def _best(w, pcs, bass, roots=None, defs=None):
    """(fondamentale, modello, punteggio) migliore: lo stesso conto di score_of, con le maschere. `roots`: solo
    queste fondamentali; `defs`: solo i modelli di questi indici."""
    present = 0
    total = 0.0
    for i in pcs:
        present |= 1 << i
        total += w[i]
    sums = {}                                       # classi suonate dentro il modello -> somma dei pesi
    bb = 1 << bass if bass >= 0 else 0
    wb = w[bass] if bass >= 0 else 0.0
    top, tr, td = -1e9, -1, None
    for r in (pcs if roots is None else roots):
        if not (present >> r) & 1:
            continue
        other = bass >= 0 and bass != r
        plus = 0.4 if bass == r else 0.0
        for k in (range(len(CHORDS)) if defs is None else defs):
            d, mask, ext, fifth, miss5, fixed = _TABLE[r][k]
            if other and ext & bb:
                continue
            hit = mask & present
            ins = sums.get(hit)
            if ins is None:
                ins = 0.0
                for i in pcs:
                    if (hit >> i) & 1:
                        ins += w[i]
                sums[hit] = ins
            s = ins - 1.2 * (total - ins) + plus - fixed
            miss = mask ^ hit
            if miss:
                if miss & fifth:
                    s -= miss5
                    miss ^= fifth
                if miss:
                    s -= 0.7 * bin(miss).count('1')
            if other and not mask & bb:             # basso estraneo (slash): non conta fra le note di troppo
                s += 1.2 * wb - 0.35
            if s > top + 1e-9:                      # accordi simmetrici (aug, dim7) a pari merito: la prima
                top, tr, td = s, r, d
    return tr, td, top


def chord_of(weights, bass=-1):
    """Accordo dai 12 pesi e dal basso (classe della nota piu' grave, -1 = nessuno), come chordOf; None se non
    c'e' niente da dire. Con due sole note: quinta (power chord) come chordOf, piu' basso + terza (maggiore o
    minore), che dal vivo e' la mano sinistra che accenna l'accordo."""
    w, pcs = _normalize(weights)
    if w is None or len(pcs) < 2:
        return None
    if len(pcs) == 2:
        a, b = pcs
        d = (b - a) % 12
        if d in (7, 5):
            root = a if d == 7 else b
            return _make(root, _BY_SUFFIX['5'], bass if bass >= 0 else root, 1.0)
        if bass in pcs:
            up = (pcs[1] if bass == pcs[0] else pcs[0])
            third = (up - bass) % 12
            if third in (3, 4):
                return _make(bass, _BY_SUFFIX['m' if third == 3 else ''], bass, 0.8)
        return None
    r, d, s = _best(w, pcs, bass)
    if d is None or s <= MIN_SCORE:
        return None
    return _make(r, d, bass if bass >= 0 else r, s)


class ChordTracker:
    """Note tenute + pedale -> accordo corrente, con le regole del dal vivo. Un oggetto per la band.

    Accordi stabili: la mano sinistra (sotto il punto di divisione, stimato dalle note che arrivano) da' il basso,
    anche tenuta mentre la destra cambia; la destra da' il colore. Un cambio vero passa subito (basso nuovo
    attaccato adesso che e' la fondamentale o col gruppo intero, oppure un gruppo pieno senza sinistra sotto);
    il resto (la destra che cambia sopra la stessa sinistra, un rivolto di passaggio, la stessa fondamentale con
    un'altra famiglia) deve durare CONFIRM_BEATS / SAME_ROOT_BEATS / SUS_BEATS: abbellimenti, note di volta e sus
    di passaggio non cambiano l'accordo. La sigla mostrata ha l'isteresi: dentro lo stesso accordo non cambia,
    al cambio si preferisce la piu' semplice della famiglia o quella gia' vista per lo stesso accordo."""

    def __init__(self):
        self.held = {}          # nota -> (velocity, istante di attacco, solista)
        self.released = {}      # nota -> (velocity, attacco, solista, rilascio): calano in RELEASE_S
        self.pedal = False
        self.pedaled = {}       # nota -> (velocity, attacco, solista, rilascio): lasciata col pedale giu', suona
        self.current = None
        self.last_on = None     # istante dell'ultima nota attaccata
        self.pending = False    # c'e' qualcosa di nuovo da decidere
        self.recheck_at = None  # quando le note lasciate avranno finito di calare: si ricontrolla
        self.chord_since = None # attacco dell'accordo in corso: le note attaccate prima sono dell'accordo vecchio
        self.lead_only = False  # da decidere c'e' solo melodia (soliste attaccate o lasciate): l'accordo non cambia
        self.split = 55.0       # punto di divisione fra le mani (sotto: sinistra)
        self._lc, self._rc = 45.0, 65.0     # centri delle due mani (all'inizio: divisione al Sol3)
        self.spb = SPB_DEFAULT  # secondi per movimento (stimati dal battito passato a update)
        self._tb = None         # (istante, battito) per la stima
        self._pend = None       # cambio da confermare: (chiave, da quando)
        self._confirm_at = None # quando ricontrollarlo
        self._suffix = {}       # (fondamentale, famiglia) -> ultima sigla mostrata: isteresi del nome
        self._fresh = False     # ultima decisione: basso attaccato adesso
        self._full = False      # ...gruppo pieno che comprende il basso (o senza sinistra sotto)
        self._left = False      # ...c'e' una sinistra che suona
        self._burst = None      # attacco della prima nota del gruppo in corso (note a catena entro WINDOW_S)

    # ── ingresso ──────────────────────────────────────────────────────
    def note_on(self, note, velocity, t):
        if velocity <= 0:
            return self.note_off(note, t)
        # solista: attaccata da sola (nessun'altra nella finestra) sopra tutte le altre che suonano; se un'altra
        # arriva nella finestra, era la prima nota di un accordo e non e' piu' solista
        others = [n for n in self._sounding() if n != note]
        alone = self.last_on is None or t - self.last_on > WINDOW_S
        lead = bool(others) and alone and note > max(others)
        if not alone:
            for n, (v, on, ld) in list(self.held.items()):
                if ld and t - on <= WINDOW_S:
                    self.held[n] = (v, on, False)
        if alone:
            self._burst = t
        self.held[note] = (velocity, t, lead)
        self.released.pop(note, None)
        self.pedaled.pop(note, None)
        self.last_on = t
        self._hands(note)
        self._touch(lead)
        if not alone:
            self.lead_only = False

    def _hands(self, note):
        """Punto di divisione fra le mani: due centri che seguono le note (k-medie a due, in linea)."""
        lc, rc = self._lc, self._rc
        if note < self.split:
            lc += SPLIT_RATE * (note - lc)
        else:
            rc += SPLIT_RATE * (note - rc)
        if rc - lc < SPLIT_GAP:
            mid = (lc + rc) * 0.5
            lc, rc = mid - SPLIT_GAP * 0.5, mid + SPLIT_GAP * 0.5
        self._lc, self._rc = lc, rc
        self.split = min(SPLIT_HIGH, max(SPLIT_LOW, (lc + rc) * 0.5))

    def note_off(self, note, t):
        v = self.held.pop(note, None)
        if v is None:
            return
        if self.chord_since is not None and v[1] < self.chord_since:
            if note < self.split and self.current is not None and note % 12 == self.current.bass:
                self._touch(False)                  # lasciato il basso tenuto dall'accordo di prima: ricontrolla
            return                                  # nota dell'accordo di prima: lasciata, non fa ridecidere
        if self.pedal:
            self.pedaled[note] = (v[0], v[1], v[2], t)  # col pedale giu' suona ancora: niente da decidere
            return
        self._touch(v[2])
        self.released[note] = (v[0], v[1], v[2], t)
        self.recheck_at = t + RELEASE_S

    def _touch(self, lead):
        """Qualcosa da decidere: se e' solo melodia, finche' non arriva altro l'accordo resta quello."""
        self.lead_only = lead if not self.pending else (self.lead_only and lead)
        self.pending = True

    def set_pedal(self, down, t):
        down = bool(down)
        if down == self.pedal:
            return
        self.pedal = down
        if not down:
            for note, (vel, on, lead, _off) in self.pedaled.items():
                self.released[note] = (vel, on, lead, _off if lead else t)
            if self.pedaled:
                self.recheck_at = t + RELEASE_S
            self.pedaled.clear()
            self._touch(False)

    def reset(self):
        self.__init__()

    # ── decisione ─────────────────────────────────────────────────────
    def _sounding(self):
        return list(self.held) + list(self.pedaled)

    def weights(self, t):
        """(12 pesi, basso, quante note) dalle note che suonano ora. Lascia in self._fresh / _full / _left come
        e' fatto il basso (per update)."""
        w = [0.0] * 12
        notes = []                  # (nota, velocity, attacco, calo, durata tenuta se e' solista o None, tenuta)
        for note, (vel, on, lead) in self.held.items():
            notes.append((note, vel, on, 1.0, t - on if lead else None, True))
        for note, (vel, on, lead, off) in self.pedaled.items():
            fade = 0.5 ** ((t - off) / PEDAL_HALF_S) if t > off else 1.0
            notes.append((note, vel, on, fade, off - on if lead else None, False))
        for note, (vel, on, lead, off) in list(self.released.items()):
            fade = 1.0 - (t - off) / RELEASE_S
            if fade <= 0:
                del self.released[note]
                continue
            notes.append((note, vel, on, fade, off - on if lead else None, False))
        # la melodia (solista tenuta poco) non conta mai
        notes = [n for n in notes if n[4] is None or n[4] >= MELODY_S]
        self._fresh = self._full = self._left = False
        if not notes:
            return w, -1, 0
        win = self._burst if self._burst is not None else t
        group = {n[0] for n in notes if n[5] and n[2] >= win}
        if len(group) < GROUP_MIN:
            group = ()
        # basso = la nota piu' grave della sinistra che suona davvero: tasto giu' (anche se l'accordo sopra e'
        # cambiato) o col pedale ma attaccata da poco; senza sinistra, la piu' grave (del gruppo nuovo se c'e')
        split = self.split
        mem = BASS_MEM_BEATS * self.spb
        left = [n[0] for n in notes if n[0] < split and n[4] is None and (n[5] or t - n[2] <= mem)]
        left_group = any(n < split for n in group)
        old = ()
        if left_group:
            # anche la sinistra ha attaccato: delle note di prima resta basso solo un pedale sulla fondamentale
            # dell'accordo in corso (Mi grave tenuto, anche a ottave, sotto Si-Re ribattuti) se e' l'UNICA nota di
            # prima ancora giu'; se ce ne sono altre e' l'accordo di prima che sta per essere lasciato (legato)
            old = [n for n, x in self.held.items() if n not in group and not x[2]]
            cur = self.current
            pcs = {n % 12 for n in old}
            if not (len(pcs) == 1 and cur is not None and cur.root in pcs and min(old) < min(group)):
                old = ()
            left = [n for n in left if n in group] + [n for n in old if n < split]
        if left:
            low = min(left)
            self._left = True
        else:
            low = min(group) if group else min(n[0] for n in notes)
        on_low = self.held.get(low)
        self._fresh = on_low is not None and on_low[1] >= win
        self._full = bool(group) and (low in group or not left)
        for note, vel, on, fade, lead, _held in notes:
            x = vel / 127.0 * fade
            # gruppo nuovo: le note di prima pesano poco, tranne la sinistra tenuta sotto una destra che cambia
            if group and note not in group and ((left_group and note not in old) or note >= split or not _held):
                x *= OLD_W
            if note == low:
                x *= BASS_W
            w[note % 12] += x
        return w, low % 12, len(notes)

    def due(self):
        """Istante della prossima decisione da prendere, o None."""
        at = None
        if self.pending:
            at = self.last_on + WINDOW_S if self.last_on is not None else 0.0
        for x in (self.recheck_at, self._confirm_at):
            if x is not None and (at is None or x < at):
                at = x
        return at

    def ready(self, t):
        """C'e' una decisione da prendere ed e' passata la finestra dell'accordo?"""
        at = self.due()
        return at is not None and t >= at

    def _tempo(self, t, beat):
        """Secondi per movimento dal battito che passa la band (band_player passa il battito, non solo la fase)."""
        tb = self._tb
        if beat < 1.0 or tb is None or beat < tb[1] or t - tb[0] > 8.0:
            self._tb = (t, beat) if beat >= 1.0 else None
            return
        db = beat - tb[1]
        if db >= 0.5:
            spb = (t - tb[0]) / db
            if 0.2 < spb < 2.0:
                self.spb += 0.3 * (spb - self.spb)
            self._tb = (t, beat)

    def update(self, t, beat_phase=0.0):
        """Decide l'accordo all'istante `t`. `beat_phase`: posizione nel movimento (0 = sul movimento, 0.5 = a
        meta'; va bene anche il battito intero, serve la parte dopo la virgola), per l'isteresi. -> il nuovo Chord
        se e' cambiato, altrimenti None."""
        self._tempo(t, beat_phase)
        rechecked = False
        if self.recheck_at is not None and t >= self.recheck_at:
            self.recheck_at = None
            rechecked = True
        if self._confirm_at is not None and t >= self._confirm_at:
            self._confirm_at = None
            rechecked = True
        if self.pending and self.last_on is not None and t < self.last_on + WINDOW_S:
            return None                             # ricontrollo con un accordo ancora da chiudere: si decide dopo
        lead_only = self.lead_only and self.current is not None
        self.pending = False
        self.lead_only = False
        if lead_only and not rechecked:
            return None                             # solo melodia: l'accordo resta
        w, bass, count = self.weights(t)
        if count < 2 or len(self.held) + len(self.pedaled) < 2:
            return None                             # una nota sola (o una melodia senza accordo) non lo cambia
        base = {n % 12 for n, x in list(self.held.items()) + list(self.pedaled.items()) if not x[2]}
        if self.current is not None and len(base) < 2:
            return None                             # sotto la melodia una nota sola (anche a ottave): non basta
        cand = chord_of(w, bass)
        if cand is None:
            return None
        cur = self.current
        if cur is None:
            return self._change(cand, w, bass)      # il primo accordo: subito (la band parte li')
        fam = FAMILY[cand.suffix]
        if same_chord(cand, cur):
            if cand.bass == cur.bass:
                self._pend = self._confirm_at = None    # l'accordo in corso, magari con un colore in piu'
                return None
            # stesso accordo, altro rivolto: subito se il basso e' attaccato adesso, se no deve durare (passaggio)
            new = _make(cur.root, _BY_SUFFIX[cur.suffix], cand.bass, cand.score)
            if self._fresh and self._full:
                return self._change(new, None, -1)
            return self._confirm(('inv', cand.root, fam, cand.bass), new, None, -1, t, CONFIRM_BEATS)
        if fam == '5' and cand.root == cur.root:
            self._pend = self._confirm_at = None    # fondamentale e quinta dentro l'accordo in corso: lo conferma
            return None
        near = min(beat_phase % 1.0, 1.0 - beat_phase % 1.0)    # 0 sul movimento, 0.5 a meta'
        margin = MARGIN_ON_BEAT + (MARGIN_OFF_BEAT - MARGIN_ON_BEAT) * min(1.0, near / 0.25)
        wn, _ = _normalize(w)
        old = self._family_score(wn, cur, bass) if wn else None
        if old is not None and len(cand.tones) > 2 and cand.score - old < margin:
            self._pend = self._confirm_at = None    # l'accordo in corso spiega le note (abbellimenti): resta
            return None
        if cand.root != cur.root:
            # basso nuovo che lo conferma: subito. Non basta la sinistra che cammina (basso + una nota) ne' la
            # sinistra che ribatte lo stesso basso sotto una nota di volta della destra (A/E sopra E)
            if self._fresh and (bass != cur.bass or cand.root == bass) and (
                    self._full or (cand.root == bass and self._thick())):
                return self._change(cand, w, bass)
            if self._full and not self._left:
                return self._change(cand, w, bass)  # gruppo pieno senza sinistra sotto: subito
            beats = CONFIRM_BEATS
        else:
            beats = SUS_BEATS if fam in ('sus4', 'sus2') else SAME_ROOT_BEATS
        return self._confirm((cand.root, fam), cand, w, bass, t, beats)

    def _thick(self):
        """Almeno 3 classi di nota coi tasti giu' (non solo note che calano): un accordo, non un bicordo."""
        pcs = 0
        for n, x in self.held.items():
            if not x[2]:
                pcs |= 1 << (n % 12)
        return bin(pcs).count('1') >= 3

    def _family_score(self, wn, cur, bass):
        """Punteggio dell'accordo in corso sulle note di adesso, col colore della sua famiglia che le spiega
        meglio (C, C6, Cadd9, Cmaj7...): gli abbellimenti non lo fanno perdere."""
        _, d, s = _best(wn, [i for i in range(12) if wn[i]], bass, (cur.root,), _FAMILY_DEFS[FAMILY[cur.suffix]])
        return None if d is None else s

    def _confirm(self, key, cand, w, bass, t, beats):
        """Cambio che deve durare `beats` movimenti: il primo lo segna, un ricontrollo che lo ritrova lo fa."""
        need = beats * self.spb
        pend = self._pend
        if pend is not None and pend[0] == key:
            if t - pend[1] >= need - 1e-6:
                return self._change(cand, w, bass)
            self._confirm_at = pend[1] + need
            return None
        self._pend = (key, t)
        self._confirm_at = t + need
        return None

    def _named(self, cand, w, bass):
        """Isteresi del nome: dentro la famiglia, la sigla gia' vista per questo accordo o la piu' semplice, se
        spiegano le note quasi come quella scelta."""
        key = (cand.root, FAMILY[cand.suffix])
        if w is None:
            return cand
        wn, _ = _normalize(w)
        if wn is None:
            return cand
        best = score_of(wn, cand.root, _BY_SUFFIX[cand.suffix], bass)
        if best is None:
            return cand
        prev = self._suffix.get(key)
        if prev is not None and prev != cand.suffix:
            s = score_of(wn, cand.root, _BY_SUFFIX[prev], bass)
            if s is not None and s >= best - SUFFIX_TOL:
                return _make(cand.root, _BY_SUFFIX[prev], cand.bass, cand.score)
        pick = None
        for d in CHORDS:                            # la piu' semplice (meno note), a parita' la prima di _DEFS
            if FAMILY[d.suffix] != key[1] or len(d.iv) >= len(cand.tones):
                continue
            s = score_of(wn, cand.root, d, bass)
            if s is not None and s >= best - SUFFIX_TOL and (pick is None or len(d.iv) < len(pick.iv)):
                pick = d
        return cand if pick is None else _make(cand.root, pick, cand.bass, cand.score)

    def _change(self, cand, w, bass):
        """Accordo nuovo: le note dell'accordo di prima, lasciate o tenute dal pedale, non contano piu'."""
        cand = self._named(cand, w, bass)
        self._pend = self._confirm_at = None
        group = [on for (v, on, ld) in self.held.values() if self._burst is not None and on >= self._burst]
        since = min(group) if group else self.last_on
        if since is not None:
            # senza basso nuovo (la destra e' cambiata sopra la stessa sinistra) la sinistra di prima resta
            keep = 0 if self._fresh or not self._left else self.split
            self.chord_since = since
            self.released = {n: x for n, x in self.released.items() if x[1] >= since or n < keep}
            self.pedaled = {n: x for n, x in self.pedaled.items() if x[1] >= since or n < keep}
        self.current = cand
        if len(self._suffix) > 48:
            self._suffix.clear()
        self._suffix[(cand.root, FAMILY[cand.suffix])] = cand.suffix
        return cand
