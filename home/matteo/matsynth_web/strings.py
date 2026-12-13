"""Corde reali delle chitarre del SoundFont (stesse regole di guitard.cpp, `play()` e `pick()`; lo controlla tests/test_strum.py).

Una chitarra vera ha sei corde e una nota per corda: le note tenute stanno ognuna sulla sua corda (accordatura E2 A2 D3
G3 B3 E4, 19 tasti, la corda acuta 24), la stessa nota ripizzica la sua corda, una nota nuova su una corda occupata
ferma quella che c'era. Il router usa `Strings.note_on()` per sapere quali note spegnere prima di mandare il nuovo
note-on a FluidSynth. Comando della parte: REAL_KEY (CC88 della parte, da 64 acceso, default acceso).
"""
import threading

REAL_KEY = '88'
OPEN = (40, 45, 50, 55, 59, 64)          # E2 A2 D3 G3 B3 E4
FRETS = (19, 19, 19, 19, 19, 24)
LOW, HIGH = OPEN[0], OPEN[-1] + 24


def fold(note):
    """La nota portata nell'estensione della chitarra (come guitard: per ottave)."""
    while note < LOW:
        note += 12
    while note > HIGH:
        note -= 12
    return note


def on(cc):
    """Corde reali accese nei comandi `cc` della parte."""
    v = (cc or {}).get(REAL_KEY)
    return True if v is None else v >= 64


def pick(base, held):
    """Corda per la nota `base` (gia' nell'estensione). `held`: per corda None (libera) o l'eta' della nota tenuta.
    Libera e piu' acuta, altrimenti la piu' vecchia fra quelle che la raggiungono."""
    best = None
    for s in range(len(OPEN) - 1, -1, -1):
        if not OPEN[s] <= base <= OPEN[s] + FRETS[s]:
            continue
        if held[s] is None:
            return s
        if best is None or held[s] < held[best]:
            best = s
    return best


class Strings:
    """Stato delle corde per traccia. Thread-safe (callback MIDI, playback e thread differito)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._held = {}        # t -> [corda -> (nota suonata, nota mandata, eta')] o None
        self._age = 0

    def note_on(self, t, note):
        """Un note-on sta per partire. -> (nota da mandare, note da spegnere subito prima). La nota mandata e' quella
        piegata per ottave nell'estensione della chitarra (come guitard: sotto il Mi basso suona un'ottava sopra);
        da spegnere: la stessa nota (ripizzicata) o quella che occupava la corda presa."""
        with self._lock:
            strings = self._held.setdefault(t, [None] * len(OPEN))
            sent = fold(note)
            for s, e in enumerate(strings):
                if e is not None and e[0] == note:          # stessa nota: ripizzica la sua corda
                    self._age += 1
                    strings[s] = (note, sent, self._age)
                    return sent, [e[1]]
            s = pick(sent, [e[2] if e else None for e in strings])
            cut = [strings[s][1]] if strings[s] else []
            self._age += 1
            strings[s] = (note, sent, self._age)
            return sent, cut

    def note_off(self, t, note):
        """-> nota mandata per quella suonata (la stessa se non la conosce)."""
        with self._lock:
            strings = self._held.get(t)
            if strings:
                for s, e in enumerate(strings):
                    if e is not None and e[0] == note:
                        strings[s] = None
                        return e[1]
            return note

    def clear(self, t=None):
        with self._lock:
            if t is None:
                self._held.clear()
            else:
                self._held.pop(t, None)
