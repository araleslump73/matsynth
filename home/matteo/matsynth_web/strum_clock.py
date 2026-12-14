"""Griglia della mano per lo strum "a tempo" (docs: piano "strum a tempo", strum.py).

Dato un istante, dice dove cade nella battuta: lo SLOT della mano piu' vicino (croma, semicroma o terzina, con lo swing
opzionale), se la mano va giu' o su in quello slot, e che accento ha (inizio battuta, inizio gruppo, pulsazione debole,
levare). Il tempo e il metro sono quelli del brano nel punto in cui si suona: la tempo map (BPM a gradini) e la meter map
(cambi di metro battuta per battuta, gruppi come 2+2+3), quindi 4/4, 3/4, 6/8, 7/8 e i cambi a meta' brano funzionano
senza casi speciali.

Fuori dal trasporto (si suona dal vivo, Play fermo) non c'e' una posizione nel brano: la mano si ancora alla prima
pennata dopo una pausa (e' il battere) e da li' tiene la griglia al BPM e al metro del cursore.

Modulo puro: niente I/O, niente thread. Lo stato della mano per traccia e' `Hand`.
"""

import math
from collections import namedtuple

import meter as meter_mod
import meter_map as meter_map_mod
import tempo_map as tempo_map_mod

SUBDIV_AUTO, SUBDIV_EIGHTH, SUBDIV_SIXTEENTH, SUBDIV_TRIPLET = 0, 1, 2, 3
SUBDIV_NAMES = ('auto', 'eighth', 'sixteenth', 'triplet')
SWING_MAX = 0.75            # il levare cade al 75% della coppia di slot (50% = dritto)
LIVE_PAUSE_S = 2.0          # dal vivo: dopo una pausa cosi' lunga (e comunque 2 battiti) la griglia riparte da un battere

# livelli d'accento di uno slot (0-2 come meter.ACCENT_*)
ACC_BAR, ACC_GROUP, ACC_WEAK, ACC_OFF = meter_mod.ACCENT_BAR, meter_mod.ACCENT_GROUP, meter_mod.ACCENT_WEAK, 3

# bar: indice battuta (da 0); slot: indice dello slot nella battuta; n_slots: slot della battuta; down: la mano va giu';
# accent: ACC_*; err: scarto dell'istante dallo slot, in battiti (negativo = in anticipo); bpm, slot_beats: del punto
Slot = namedtuple('Slot', 'bar slot n_slots down accent err bpm slot_beats')


def subdiv_of(v):
    """Suddivisione dal comando 0-127 (fasce): auto, croma, semicroma, terzina."""
    v = v or 0
    return SUBDIV_AUTO if v < 32 else SUBDIV_EIGHTH if v < 64 else SUBDIV_SIXTEENTH if v < 96 else SUBDIV_TRIPLET


def swing_of(v):
    """Swing dal comando 0-127: 50% (dritto) .. 75%."""
    return 0.5 + (SWING_MAX - 0.5) * max(0, min(127, v or 0)) / 127.0


def slot_beats(subdiv, m):
    """Durata dello slot in quarti. Auto: la croma, ma mai piu' lunga della pulsazione (in /8 e /16 uno slot = una pulsazione)."""
    if subdiv == SUBDIV_EIGHTH:
        return 0.5
    if subdiv == SUBDIV_SIXTEENTH:
        return 0.25
    if subdiv == SUBDIV_TRIPLET:
        return 1.0 / 3.0
    return min(0.5, m.pulse_beats)


def n_slots_of(m, slot):
    return max(1, int(round(m.bar_beats / slot - 1e-6)))


def _nominal(k, slot, swing):
    """Dove cade lo slot k (in quarti dall'inizio battuta). Con lo swing i dispari si spostano in la'."""
    if swing > 0.5 and k % 2:
        return (k - 1) * slot + 2 * slot * swing
    return k * slot


def group_starts(m, slot):
    """Indici di slot dove la mano riparte da giu'. In /8 e /16 a ogni gruppo (2+2+3...), negli altri metri solo alla
    battuta: la mano non si ferma mai, una terzina o una croma non ricominciano a ogni quarto."""
    if m.den < 8:
        return [0]
    out, pos = [], 0
    for g in m.effective_groups:
        out.append(int(math.ceil(pos * m.pulse_beats / slot - 1e-6)))
        pos += g
    return sorted(set(out))


def hand_pattern(n, three):
    """Direzione della mano su n slot da giu': True = giu'. Giu'-su fino in fondo; un gruppo dispari finisce in tre,
    con `three` 0 giu'-su-su, 1 giu'-giu'-su (il 6/8 e il 7/8 "a tre")."""
    if n >= 3 and n % 2 == 1:
        return [i % 2 == 0 for i in range(n - 3)] + ([True, False, False] if not three else [True, True, False])
    return [i % 2 == 0 for i in range(n)]


def hand_down(k, m, slot, three=0):
    """True se la mano va giu' nello slot k della battuta di metro m."""
    starts = group_starts(m, slot)
    n = n_slots_of(m, slot)
    j = max(i for i, s in enumerate(starts) if s <= k) if starts[0] <= k else 0
    s0 = starts[j]
    s1 = starts[j + 1] if j + 1 < len(starts) else n
    pat = hand_pattern(max(1, s1 - s0), three)
    return pat[min(k - s0, len(pat) - 1)]


def accent_of(k, m, slot):
    """Accento dello slot k: della pulsazione se ci cade sopra, altrimenti levare (ACC_OFF)."""
    pos = k * slot / m.pulse_beats
    i = int(round(pos))
    if abs(pos - i) < 1e-6:
        return m.accent(i)
    return ACC_OFF


def _grid(m, bar, subdiv, swing, slots_fn):
    """(durata dello slot, slot della battuta, swing) della battuta `bar` di metro m. Con `slots_fn(m, bar)` il numero di
    slot lo decide lo schema dello stile (strum_styles): lo swing vale solo se ogni pulsazione ha un numero pari di slot."""
    if slots_fn is not None:
        n = max(1, int(slots_fn(m, bar)))
        k = n / m.num
        return m.bar_beats / n, n, swing if k == int(k) and int(k) % 2 == 0 else 0.5
    slot = slot_beats(subdiv, m)
    return slot, n_slots_of(m, slot), swing if subdiv != SUBDIV_TRIPLET else 0.5


def locate(beat, tempo, meters, subdiv=SUBDIV_AUTO, swing=0.5, three=0, slots_fn=None):
    """Lo slot della mano piu' vicino al battito `beat` del brano. tempo: TempoMap, meters: MeterMap.
    `slots_fn(meter, battuta) -> numero di slot`: la griglia la da' lo schema (Ritmo), non la suddivisione."""
    orig = beat = max(0.0, float(beat))
    for _ in range(2):          # una nota un attimo prima del battere e' del battere dopo: si rifa' sulla battuta nuova
        bar, start, length = meters.bar_at(beat)
        m = meters.meter_at(start)
        slot, n, sw = _grid(m, bar, subdiv, swing, slots_fn)
        off = orig - start
        k0 = int(round(off / slot))
        best = min(range(max(0, k0 - 1), k0 + 2), key=lambda k: abs(off - (_nominal(k, slot, sw) if k < n else n * slot)))
        if best >= n:
            beat = start + length
            continue
        return Slot(bar, best, n, hand_down(best, m, slot, three), accent_of(best, m, slot),
                    off - _nominal(best, slot, sw), tempo.bpm_at(start + best * slot), slot)
    return Slot(bar, 0, n, True, ACC_BAR, 0.0, tempo.bpm_at(orig), slot)


class Hand:
    """Stato della mano di una traccia: serve solo dal vivo (senza trasporto) per ancorare la griglia."""

    def __init__(self):
        self._anchor = None      # istante (monotonic) del battere a cui si e' ancorata la griglia
        self._last = None        # istante dell'ultima pennata

    def reset(self):
        self._anchor = self._last = None

    def next_slot(self, now, info, subdiv=SUBDIV_AUTO, swing=0.5, three=0, slots_fn=None):
        """Lo slot dopo quello in cui siamo: (secondi da `now`, Slot). Per la ripetizione dell'accordo tenuto."""
        beat, tempo, meters, cursor = info
        if beat is None:
            if self._anchor is None:
                self._anchor = now
            bpm = tempo.bpm_at(max(0.0, cursor or 0.0))
            spb = 60.0 / bpm
            beat = (now - self._anchor) / spb
            tempo = tempo_map_mod.TempoMap.constant(bpm)
            meters = meter_map_mod.MeterMap.constant(meters.meter_at(max(0.0, cursor or 0.0)))
            live = spb
        else:
            live = None
        s = locate(beat, tempo, meters, subdiv, swing, three, slots_fn)
        b0 = beat - s.err
        bar, start, length = meters.bar_at(b0 + 1e-6)
        m = meters.meter_at(start)
        _slot, _n, sw = _grid(m, bar, subdiv, swing, slots_fn)
        nb = start + _nominal(s.slot + 1, s.slot_beats, sw) if s.slot + 1 < s.n_slots else start + length
        nxt = locate(nb, tempo, meters, subdiv, swing, three, slots_fn)
        dt = (nb - beat) * live if live else tempo.b2s(nb) - tempo.b2s(beat)
        return max(0.005, dt), nxt

    def slot_at(self, now, info, subdiv=SUBDIV_AUTO, swing=0.5, three=0, slots_fn=None):
        """Lo Slot per la pennata all'istante `now`. info = (beat | None, TempoMap, MeterMap, battito del cursore):
        con `beat` il trasporto suona (posizione nel brano), senza si suona dal vivo."""
        beat, tempo, meters, cursor = info
        if beat is not None:
            self._anchor = self._last = None
            return locate(beat, tempo, meters, subdiv, swing, three, slots_fn)
        # dal vivo: BPM e metro sotto il cursore, battere = prima pennata dopo una pausa
        cursor = max(0.0, cursor or 0.0)
        bpm = tempo.bpm_at(cursor)
        spb = 60.0 / bpm
        if self._anchor is None or now - self._last > max(LIVE_PAUSE_S, 2 * spb):
            self._anchor = now
        self._last = now
        m = meters.meter_at(cursor)
        return locate((now - self._anchor) / spb, tempo_map_mod.TempoMap.constant(bpm), meter_map_mod.MeterMap.constant(m),
                      subdiv, swing, three, slots_fn)
