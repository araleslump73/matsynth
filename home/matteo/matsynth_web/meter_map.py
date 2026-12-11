"""MatSynth - meter_map.py
Cambi di metro a meta' brano ("dalla battuta 17 in 6/8"). Gemello lato client: static/js/meter_map.js.

Il metro e' a SEGMENTI: il primo parte dalla battuta 1 (il metro del brano, meter.Meter), ogni cambio
dall'inizio di una battuta. I cambi sono ancorati al NUMERO di battuta, come nei DAW: se cambia un metro
prima, il cambio dopo resta "alla battuta 17" (e si sposta nei battiti).

Il motore resta in quarti (note, clip, loop, tempo map): il metro decide solo dove cadono le stanghette,
cosa suona il click e cosa suona il batterista. Con un solo segmento i conti sono quelli di meter.py.

Nel JSON (stato, progetto, API) i cambi sono [{bar, beats_per_measure, beat_unit?, beat_groups?}] con `bar`
contata da 1 come la vede il musicista (>= 2: la battuta 1 e' il metro del brano). Dentro, indice da 0.

Le istanze sono immutabili (gli snapshot dell'annulla le condividono).
"""

import bisect
import math

import meter

MAX_CHANGES = 256
MAX_BAR = 10000            # battuta (da 1) massima di un cambio


class MeterError(ValueError):
    """Cambi non validi: `path` (es. 'changes[2].bar') e il motivo, in italiano come gli altri errori."""

    def __init__(self, path, reason):
        super().__init__(f'{path}: {reason}')
        self.path = path
        self.reason = reason


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def normalize_changes(raw, path='changes'):
    """Cambi da una richiesta o da un file -> [(indice battuta da 0, Meter)] ordinati. Rifiuta (MeterError)
    invece di correggere: battute doppie, fuori 2..MAX_BAR, metri non validi, troppi cambi."""
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise MeterError(path, 'array atteso')
    if len(raw) > MAX_CHANGES:
        raise MeterError(path, f'al massimo {MAX_CHANGES} cambi')
    out = []
    for i, c in enumerate(raw):
        where = f'{path}[{i}]'
        if not isinstance(c, dict) or not {'bar', 'beats_per_measure'} <= set(c) \
                or not set(c) <= {'bar', 'beats_per_measure', 'beat_unit', 'beat_groups'}:
            raise MeterError(where, 'oggetto {bar, beats_per_measure, beat_unit?, beat_groups?} atteso')
        bar = c['bar']
        if not _int(bar) or not 2 <= bar <= MAX_BAR:
            raise MeterError(where + '.bar', f'intero 2..{MAX_BAR} atteso')
        try:
            m = meter.normalize(c['beats_per_measure'], c.get('beat_unit', 4), c.get('beat_groups'))
        except ValueError as e:
            raise MeterError(where, str(e))
        out.append((bar - 1, m))
    out.sort(key=lambda p: p[0])
    for a, b in zip(out, out[1:]):
        if a[0] == b[0]:
            raise MeterError(path, f'due cambi alla stessa battuta ({a[0] + 1})')
    return out


def change_json(bar, m):
    """Un cambio per JSON: beat_unit e beat_groups solo se diversi dal default (come project_store.meter_keys)."""
    out = {'bar': bar + 1, 'beats_per_measure': m.num}
    if m.den != 4:
        out['beat_unit'] = m.den
    if m.groups:
        out['beat_groups'] = list(m.groups)
    return out


class MeterMap:
    """Metro del brano a segmenti. `MeterMap.constant(Meter)` = un solo metro (nessun cambio)."""

    __slots__ = ('_bars', '_meters', '_starts', '_key')

    def __init__(self, first, changes=()):
        """`first` = Meter della battuta 1; `changes` = [(indice da 0 >= 1, Meter)] ordinati (normalize_changes).
        I cambi che ripetono il metro precedente spariscono."""
        bars, meters = [0], [first]
        for bar, m in changes:
            if bar <= bars[-1]:
                raise MeterError('changes', 'cambi non ordinati')
            if m != meters[-1]:
                bars.append(int(bar))
                meters.append(m)
        starts = [0.0]
        for i in range(1, len(bars)):
            starts.append(starts[-1] + (bars[i] - bars[i - 1]) * meters[i - 1].bar_beats)
        self._bars, self._meters, self._starts = tuple(bars), tuple(meters), tuple(starts)
        self._key = tuple(zip(self._bars, self._meters))

    @classmethod
    def constant(cls, m=meter.DEFAULT):
        return cls(m)

    @classmethod
    def from_json(cls, first, raw, path='changes'):
        return cls(first, normalize_changes(raw, path))

    # ── lettura ──

    @property
    def first(self):
        return self._meters[0]

    @property
    def key(self):
        """Tupla hashable ((indice battuta, Meter), ...): chiavi di cache, firme, confronti."""
        return self._key

    def is_constant(self):
        return len(self._bars) == 1

    def __len__(self):
        return len(self._bars)

    def __eq__(self, other):
        return isinstance(other, MeterMap) and self._key == other._key

    def __hash__(self):
        return hash(self._key)

    def changes(self):
        """[{bar, beats_per_measure, ...}] dei cambi dopo la battuta 1 (JSON)."""
        return [change_json(b, m) for b, m in self._key[1:]]

    def with_first(self, m):
        """Stessa mappa con un altro metro alla battuta 1 (i cambi restano alle loro battute)."""
        return MeterMap(m, self._key[1:])

    def _seg_beat(self, beat):
        return max(0, bisect.bisect_right(self._starts, float(beat) + 1e-9) - 1)

    def meter_at(self, beat):
        """Il Meter della battuta che contiene `beat` (quarti)."""
        return self._meters[self._seg_beat(beat)]

    def bar_at(self, beat):
        """(indice battuta da 0, inizio in quarti, durata in quarti) della battuta che contiene `beat`."""
        b = max(0.0, float(beat))
        i = self._seg_beat(b)
        m, s0 = self._meters[i], self._starts[i]
        k = int((b - s0 + 1e-9) // m.bar_beats)
        return self._bars[i] + k, s0 + k * m.bar_beats, m.bar_beats

    def bar_to_beat(self, bar):
        """Inizio (quarti) della battuta di indice `bar` (da 0)."""
        bar = max(0, int(bar))
        i = max(0, bisect.bisect_right(self._bars, bar) - 1)
        return self._starts[i] + (bar - self._bars[i]) * self._meters[i].bar_beats

    def bar_floor(self, beat):
        """Inizio della battuta che contiene `beat`."""
        return self.bar_at(beat)[1]

    def bar_ceil(self, beat):
        """Inizio della prima battuta che comincia a `beat` o dopo."""
        bar, start, length = self.bar_at(beat)
        return start if float(beat) - start < 1e-9 else start + length

    def add_bars(self, beat, bars):
        """Il battito `bars` battute dopo `beat` (che deve essere un inizio battuta)."""
        return self.bar_to_beat(self.bar_at(beat)[0] + int(bars))

    def segments(self, b0, b1):
        """[(inizio, fine, indice battuta d'inizio, Meter)] dei tratti a metro costante che coprono [b0, b1).
        Inizio e fine sono quelli del segmento intero (l'ultimo finisce a +inf): chi li usa ritaglia."""
        b0, b1 = float(b0), float(b1)
        out = []
        i = self._seg_beat(b0)
        while i < len(self._bars):
            s = self._starts[i]
            if s >= b1 - 1e-9 and out:
                break
            e = self._starts[i + 1] if i + 1 < len(self._bars) else math.inf
            out.append((s, e, self._bars[i], self._meters[i]))
            i += 1
        return out

    def pulses(self, b0, b1):
        """[(battito, accento)] delle pulsazioni in [b0, b1): l'accento conta dall'inizio battuta."""
        out = []
        for s, e, _bar, m in self.segments(b0, b1):
            p = m.pulse_beats
            k = max(0, int(math.ceil((b0 - s) / p - 1e-6)))
            while True:
                b = s + k * p
                if b >= min(e, b1) - 1e-9:
                    break
                out.append((b, m.accent(k)))
                k += 1
        return out
