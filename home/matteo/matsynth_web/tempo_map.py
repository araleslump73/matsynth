"""Tempo map del brano (traccia Tempo di Studio, docs/proposte/traccia-tempo.md).

Il tempo e' a GRADINI: una lista di punti {beat, bpm} ordinata per battito, il primo a beat 0. Dal punto in poi
il tempo e' quello del punto, fino al successivo; una rampa (accelerando, rallentando) e' una scala di gradini
fitti, come i set_tempo di un file MIDI. Cosi' battiti e secondi si convertono esattamente: secondi cumulati a
ogni punto e una ricerca binaria.

Tutto il contenuto (note, clip MIDI, loop, automazioni) e' in battiti e segue la map da solo; la map serve dove
compaiono i secondi (playback, metronomo, Record, audio). Con un solo punto le conversioni sono identiche, bit per
bit, alla formula di prima (`beat * (60.0 / bpm)`): un brano senza traccia Tempo suona come prima.

Le istanze sono immutabili: per cambiare tempo se ne crea una nuova (gli snapshot dell'annulla le condividono).
"""

import bisect
import math

BPM_MIN = 30
BPM_MAX = 300
MAX_POINTS = 1000
MAX_BEAT = 100000          # come project_store.MAX_BEAT


class TempoError(ValueError):
    """Punti non validi: `path` (es. 'points[3].bpm') e il motivo, in italiano come gli altri errori."""

    def __init__(self, path, reason):
        super().__init__(f'{path}: {reason}')
        self.path = path
        self.reason = reason


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _bpm(v):
    """BPM con due decimali; un intero resta intero (il JSON e il chip mostrano 120, non 120.0)."""
    r = round(float(v), 2)
    return int(r) if r == int(r) else r


def normalize(raw, path='points'):
    """Punti da una richiesta o da un file -> [(beat, bpm)] ordinati, primo a beat 0, senza gradini che ripetono
    il tempo del precedente. Accetta {beat, bpm} o coppie. Rifiuta (TempoError) invece di correggere: battiti
    doppi, fuori 0..MAX_BEAT, bpm fuori 30..300, troppi punti, nessun punto a beat 0."""
    if not isinstance(raw, (list, tuple)):
        raise TempoError(path, 'array atteso')
    if not raw:
        raise TempoError(path, 'almeno un punto atteso')
    if len(raw) > MAX_POINTS:
        raise TempoError(path, f'al massimo {MAX_POINTS} punti')
    pts = []
    for i, p in enumerate(raw):
        where = f'{path}[{i}]'
        if isinstance(p, dict):
            if set(p) != {'beat', 'bpm'}:
                raise TempoError(where, 'oggetto {beat, bpm} atteso')
            beat, bpm = p['beat'], p['bpm']
        elif isinstance(p, (list, tuple)) and len(p) == 2:
            beat, bpm = p
        else:
            raise TempoError(where, 'oggetto {beat, bpm} atteso')
        if not _is_num(beat) or not 0 <= beat <= MAX_BEAT:
            raise TempoError(where + '.beat', f'numero 0..{MAX_BEAT} atteso')
        if not _is_num(bpm) or not BPM_MIN <= _bpm(bpm) <= BPM_MAX:      # arrotondato prima: 300.0000001 va
            raise TempoError(where + '.bpm', f'numero {BPM_MIN}..{BPM_MAX} atteso')
        pts.append((beat, _bpm(bpm)))
    pts.sort(key=lambda p: p[0])
    if pts[0][0] != 0:
        raise TempoError(path, 'il primo punto deve essere a beat 0')
    out = [pts[0]]
    for beat, bpm in pts[1:]:
        if beat == out[-1][0]:
            raise TempoError(path, f'due punti allo stesso battito ({beat})')
        if bpm != out[-1][1]:
            out.append((beat, bpm))
    return out


class TempoMap:
    """Tempo map immutabile. `TempoMap.constant(120)` e' il tempo unico di un brano senza traccia Tempo."""

    __slots__ = ('_beats', '_bpms', '_spb', '_secs', '_key')

    def __init__(self, points):
        pts = normalize(points)
        self._beats = tuple(p[0] for p in pts)
        self._bpms = tuple(p[1] for p in pts)
        self._spb = tuple(60.0 / b for b in self._bpms)          # secondi per battito di ogni gradino
        secs = [0.0]
        for i in range(1, len(pts)):
            secs.append(secs[-1] + (self._beats[i] - self._beats[i - 1]) * self._spb[i - 1])
        self._secs = tuple(secs)
        self._key = tuple(pts)

    @classmethod
    def constant(cls, bpm):
        return cls([(0, max(BPM_MIN, min(BPM_MAX, bpm)))])

    # ── lettura ──

    @property
    def bpm(self):
        """Il tempo a beat 0 (il BPM "del brano" di prima)."""
        return self._bpms[0]

    @property
    def key(self):
        """Tupla confrontabile e hashable ((beat, bpm), ...): chiavi di cache e controllo dei conflitti."""
        return self._key

    def is_constant(self):
        return len(self._beats) == 1

    def points(self):
        """[{beat, bpm}] per JSON (stato, progetto, risposte)."""
        return [{'beat': b, 'bpm': t} for b, t in self._key]

    def __len__(self):
        return len(self._beats)

    def __eq__(self, other):
        return isinstance(other, TempoMap) and self._key == other._key

    def __hash__(self):
        return hash(self._key)

    def __repr__(self):
        return f'TempoMap({list(self._key)!r})'

    def _at_beat(self, beat):
        i = bisect.bisect_right(self._beats, beat) - 1
        return i if i > 0 else 0

    def _at_sec(self, seconds):
        i = bisect.bisect_right(self._secs, seconds) - 1
        return i if i > 0 else 0

    def bpm_at(self, beat):
        """Il tempo in vigore al battito `beat` (prima di 0: quello del primo punto)."""
        return self._bpms[self._at_beat(beat)]

    def spb_at(self, beat):
        """Secondi per battito al battito `beat`."""
        return self._spb[self._at_beat(beat)]

    def bpm_at_seconds(self, seconds):
        return self._bpms[self._at_sec(seconds)]

    # ── conversioni ──

    def b2s(self, beat):
        """Battiti -> secondi dall'inizio del brano. Prima di 0 prosegue con il primo tempo (preconteggio)."""
        if len(self._beats) == 1:
            return beat * self._spb[0]
        i = self._at_beat(beat)
        return self._secs[i] + (beat - self._beats[i]) * self._spb[i]

    def s2b(self, seconds):
        """Secondi -> battiti (inversa esatta di b2s)."""
        if len(self._beats) == 1:
            return seconds / self._spb[0]
        i = self._at_sec(seconds)
        return self._beats[i] + (seconds - self._secs[i]) / self._spb[i]

    def breaks(self, b0, b1):
        """I battiti dei cambi di tempo strettamente dentro (b0, b1)."""
        lo = bisect.bisect_right(self._beats, b0)
        hi = bisect.bisect_left(self._beats, b1)
        return list(self._beats[lo:hi])

    def first_difference(self, other):
        """Il primo battito da cui le due map danno tempi diversi, None se uguali."""
        if self._key == other._key:
            return None
        beats = sorted(set(self._beats) | set(other._beats))
        for b in beats:
            if self.bpm_at(b) != other.bpm_at(b):
                return b
        return None

    # ── nuove map ──

    def scaled(self, factor):
        """Ogni gradino moltiplicato per `factor` (cambio di BPM di tutto il brano). TempoError se un gradino
        uscirebbe da 30..300."""
        return TempoMap([(b, t * factor) for b, t in self._key])

    def with_base(self, bpm):
        """La map scalata in modo che il tempo a beat 0 diventi `bpm`."""
        return self.scaled(bpm / self._bpms[0])
