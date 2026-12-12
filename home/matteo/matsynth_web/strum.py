"""Strum (pennata da accordo) per le chitarre del SoundFont: le stesse regole di guitard (home/matteo/guitar/guitard.cpp,
costanti GUITAR-STRUM; lo controlla tests/test_strum.py), applicate dal router alle parti interne che suonano una
chitarra (GM 24-31) con lo strum acceso.

Le note che arrivano insieme (entro WINDOW_MS) formano un accordo: partono ordinate per altezza (giu' dal grave,
su dall'acuto, alternato giu'/su, che riparte giu' dopo RESET_MS di pausa), sfalsate di MIN_MS..MAX_MS secondo la
velocita' e con la velocity che cala di VEL_DROP per nota. Un note-off di una nota non ancora partita la chiude subito
dopo il suo note-on.

Comandi della parte (chiavi CC di midi_router, mai mandate cosi' a FluidSynth): STRUM_KEY = modo a fasce
(0-31 spento, 32-63 giu', 64-95 alternato, 96-127 su), SPEED_KEY = velocita' 0..127.
`Strummer` tiene lo stato per traccia; non spedisce nulla: dice al router cosa mandare e quando.
"""

import threading

# GUITAR-STRUM (come guitard.cpp)
WINDOW_MS = 8
MIN_MS = 4
MAX_MS = 40
VEL_DROP = 0.04
RESET_MS = 1000

STRUM_KEY = '86'
SPEED_KEY = '87'
GUITAR_PROGRAMS = range(24, 32)    # GM: Nylon .. Guitar Harmonics
STEPS = {'off': 0, 'down': 40, 'alternate': 80, 'up': 112}   # come guitar_params.STRUM_STEPS


def mode_of(v):
    """0 spento, 1 giu', 2 alternato, 3 su."""
    v = v or 0
    return 0 if v < 32 else 1 if v < 64 else 2 if v < 96 else 3


def spacing_s(speed):
    return (MIN_MS + (MAX_MS - MIN_MS) * (1 - (speed or 0) / 127.0)) / 1000.0


def is_guitar_part(part):
    """Parte interna con un suono di chitarra del SoundFont (banco 0, GM 24-31)."""
    d, s = part.get('destination') or {}, part.get('sound') or {}
    return d.get('kind') == 'internal' and s.get('bank') == 0 and s.get('program') in GUITAR_PROGRAMS


def active_for(part):
    """Modo dello strum della parte (0 = spento o non e' una chitarra)."""
    return mode_of((part.get('cc') or {}).get(STRUM_KEY)) if is_guitar_part(part) else 0


def plan(notes, mode, speed, now, last, down_next):
    """Un accordo raccolto -> ([(ritardo_s, nota, velocity, chiudi_subito)], nuovo down_next).

    notes: [(nota, velocity, chiusa)] nell'ordine d'arrivo; now/last in secondi (last = ultimo strum o None)."""
    ordered = sorted(notes, key=lambda n: n[0])
    if last is None or now - last > RESET_MS / 1000.0:
        down_next = True
    down = True if mode == 1 else False if mode == 3 else down_next
    if not down:
        ordered.reverse()
    gap = spacing_s(speed)
    out = [(i * gap, n, max(1, int(v * (1 - VEL_DROP * i) + 0.5)), off) for i, (n, v, off) in enumerate(ordered)]
    return out, not down


class Strummer:
    """Stato dello strum per traccia. Thread-safe: lo usano il callback MIDI, il playback e il thread differito."""

    def __init__(self, clock):
        self._clock = clock
        self._lock = threading.Lock()
        self._pending = {}     # t -> [[nota, velocity, chiusa, ctx]] in raccolta
        self._queued = {}      # t -> {nota: chiusa} partite in coda (note-on non ancora mandato)
        self._last = {}        # t -> istante dell'ultimo strum
        self._down = {}        # t -> prossimo alternato giu'
        self._gen = {}         # t -> generazione: clear() la cambia e gli invii in volo si perdono

    def generation(self, t):
        with self._lock:
            return self._gen.get(t, 0)

    def note_on(self, t, note, vel, ctx):
        """Raccoglie la nota. -> True se apre un nuovo accordo (il router deve chiamare collect() fra WINDOW_MS)."""
        with self._lock:
            group = self._pending.get(t)
            first = group is None
            if first:
                group = self._pending[t] = []
            group.append([note, vel, False, ctx])
            return first

    def note_off(self, t, note):
        """-> True se il note-off riguarda una nota trattenuta (la chiude lo strum subito dopo il suo note-on)."""
        with self._lock:
            for e in self._pending.get(t) or ():
                if e[0] == note and not e[2]:
                    e[2] = True
                    return True
            q = self._queued.get(t)
            if q and note in q and not q[note]:
                q[note] = True
                return True
            return False

    def collect(self, t, mode, speed):
        """Chiude l'accordo in raccolta. -> (generazione, [(ritardo_s, nota, velocity, ctx)])."""
        with self._lock:
            group = self._pending.pop(t, None)
            if not group:
                return self._gen.get(t, 0), []
            now = self._clock()
            ctxs = {}
            for n, _v, _off, ctx in group:
                ctxs.setdefault(n, ctx)
            events, self._down[t] = plan([(n, v, off) for n, v, off, _c in group], mode or 1, speed, now,
                                         self._last.get(t), self._down.get(t, True))
            self._last[t] = now
            q = self._queued.setdefault(t, {})
            for _d, n, _v, off in events:
                q[n] = q.get(n, False) or off
            return self._gen.get(t, 0), [(d, n, v, ctxs[n]) for d, n, v, _off in events]

    def fired(self, t, note, gen):
        """Il note-on in coda sta per partire. -> (valido, chiudi_subito)."""
        with self._lock:
            if self._gen.get(t, 0) != gen:
                return False, False
            q = self._queued.get(t) or {}
            if note not in q:
                return False, False
            return True, q.pop(note)

    def clear(self, t=None):
        """Panic, stop, cambio di parte: niente piu' note trattenute o in coda (le note gia' partite le spegne il router)."""
        with self._lock:
            for k in ([t] if t is not None else list(set(self._pending) | set(self._queued) | set(self._gen))):
                self._pending.pop(k, None)
                self._queued.pop(k, None)
                self._gen[k] = self._gen.get(k, 0) + 1
