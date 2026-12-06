"""MatSynth - meter.py
Modello UNICO del metro (tempo musicale N/D), contracts.md 1.2. Gemello lato client: static/js/units.js.

Tutto il motore conta in quarti (1 beat = 1 semiminima) e il BPM resta "quarti al minuto" anche in 6/8
o 7/8: il metro decide solo dove cadono le stanghette, cosa suona il click e cosa suona il batterista.

- N (num): pulsazioni per battuta, 1..16.
- D (den): durata della pulsazione, 2/4/8/16 (4 = quarto, 8 = ottavo).
- groups: raggruppamento delle pulsazioni (7/8 = 2+2+3), somma N. None = automatico (default_groups).

Durata battuta in quarti = N * 4 / D. Modulo puro, senza dipendenze.
"""
from collections import namedtuple

NUM_MIN, NUM_MAX = 1, 16
VALID_DEN = (2, 4, 8, 16)

# Livelli d'accento di una pulsazione (pulse_accent)
ACCENT_BAR, ACCENT_GROUP, ACCENT_WEAK = 0, 1, 2


class Meter(namedtuple('Meter', 'num den groups')):
    """Metro normalizzato. `groups` e' None quando coincide con quello automatico."""
    __slots__ = ()

    @property
    def bar_beats(self):
        return bar_beats(self.num, self.den)

    @property
    def pulse_beats(self):
        return pulse_beats(self.den)

    @property
    def effective_groups(self):
        return list(self.groups) if self.groups else default_groups(self.num, self.den)

    def accent(self, i):
        return pulse_accent(i, self.num, self.den, self.groups)

    def text(self):
        return f"{self.num}/{self.den}"


DEFAULT = Meter(4, 4, None)


def default_groups(num, den):
    """Raggruppamento automatico. In /2 e /4 ogni pulsazione e' un gruppo (il click di oggi: accento
    sull'1, tutte le altre piene). In /8 e /16: multipli di 3 -> gruppi da 3 (6/8, 9/8, 12/8);
    fino a 3 -> un solo gruppo; altrimenti gruppi da 2 con un 3 in fondo se N e' dispari
    (5/8 = 2+3, 7/8 = 2+2+3, 8/8 = 2+2+2+2)."""
    num = int(num)
    if den <= 4:
        return [1] * num
    if num <= 3:
        return [num]
    if num % 3 == 0:
        return [3] * (num // 3)
    if num % 2 == 0:
        return [2] * (num // 2)
    return [2] * ((num - 3) // 2) + [3]


def normalize(num, den=4, groups=None):
    """Valida e restituisce un Meter. ValueError se non valido. I gruppi uguali a quelli automatici
    diventano None (cosi' non si salvano: i progetti restano identici)."""
    if isinstance(num, bool) or isinstance(den, bool):
        raise ValueError('metro non valido')
    try:
        n, d = int(num), int(den)
    except (TypeError, ValueError):
        raise ValueError('metro non valido')
    if n != num or d != den:
        raise ValueError('metro non valido: interi attesi')
    if not NUM_MIN <= n <= NUM_MAX:
        raise ValueError(f'numeratore {NUM_MIN}-{NUM_MAX} atteso')
    if d not in VALID_DEN:
        raise ValueError('denominatore 2, 4, 8 o 16 atteso')
    if groups is None:
        return Meter(n, d, None)
    if not isinstance(groups, (list, tuple)) or not groups:
        raise ValueError('gruppi: lista di interi attesa')
    g = []
    for x in groups:
        if isinstance(x, bool) or not isinstance(x, int) or x < 1:
            raise ValueError('gruppi: interi positivi attesi')
        g.append(x)
    if sum(g) != n:
        raise ValueError('gruppi: la somma deve essere uguale al numeratore')
    if g == default_groups(n, d):
        return Meter(n, d, None)
    return Meter(n, d, tuple(g))


def bar_beats(num, den=4):
    """Durata della battuta in quarti: N * 4 / D (7/8 -> 3.5)."""
    return int(num) * 4.0 / int(den)


def pulse_beats(den=4):
    """Durata di una pulsazione in quarti: 4 / D."""
    return 4.0 / int(den)


def pulse_accent(i, num, den=4, groups=None):
    """Accento della pulsazione `i` (da 0) della battuta: 0 = inizio battuta, 1 = inizio gruppo,
    2 = altra pulsazione. `i` fuori battuta si riporta dentro (modulo N)."""
    num = int(num)
    i = int(i) % num
    if i == 0:
        return ACCENT_BAR
    pos = 0
    for g in (groups or default_groups(num, den)):
        if pos == i:
            return ACCENT_GROUP
        pos += g
        if pos > i:
            break
    return ACCENT_WEAK


def bar_index(beat, num, den=4):
    """Indice (da 0) della battuta che contiene `beat` (quarti). Epsilon contro 3.4999999."""
    return int((float(beat) + 1e-9) // bar_beats(num, den))
