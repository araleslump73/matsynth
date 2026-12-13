"""Strum (pennata da accordo) per le chitarre del SoundFont: le stesse regole di guitard (home/matteo/guitar/guitard.cpp,
costanti GUITAR-STRUM; lo controlla tests/test_strum.py), applicate dal router alle parti interne che suonano una
chitarra (GM 24-31) con lo strum acceso.

Le note che arrivano insieme (entro WINDOW_MS dalla prima: un accordo suonato a mano sparge le note di 10-40 ms)
formano un accordo: partono ordinate per altezza (giu' dal grave, su dall'acuto, alternato giu'/su, che riparte giu'
dopo RESET_MS di pausa), sfalsate di MIN_MS..MAX_MS secondo la velocita' (scala esponenziale) e con la velocity che
cala di VEL_DROP per nota. Una nota che arriva entro LATE_MS dalla chiusura dell'accordo e' una ritardataria dello
stesso accordo: prende il suo posto nella pennata in corso (stessa direzione), non apre una pennata nuova.
Un note-off di una nota non ancora partita la chiude subito dopo il suo note-on.

Comandi della parte (chiavi CC di midi_router, mai mandate cosi' a FluidSynth): STRUM_KEY = modo a fasce
(0-31 spento, 32-63 giu', 64-95 alternato, 96-127 su), SPEED_KEY = velocita' 0..127.
`Strummer` tiene lo stato per traccia; non spedisce nulla: dice al router cosa mandare e quando.
"""

import threading

# GUITAR-STRUM (come guitard.cpp)
WINDOW_MS = 30
MIN_MS = 4
MAX_MS = 160
VEL_DROP = 0.04
RESET_MS = 1000
LATE_MS = 60

STRUM_KEY = '86'
SPEED_KEY = '87'
GUITAR_PROGRAMS = range(24, 32)    # GM: Nylon .. Guitar Harmonics
STEPS = {'off': 0, 'down': 40, 'alternate': 80, 'up': 112}   # come guitar_params.STRUM_STEPS


def mode_of(v):
    """0 spento, 1 giu', 2 alternato, 3 su."""
    v = v or 0
    return 0 if v < 32 else 1 if v < 64 else 2 if v < 96 else 3


def spacing_ms(speed):
    """Tempo fra una corda e l'altra: 127 -> MIN_MS, 0 -> MAX_MS, esponenziale (64 ~ 25 ms)."""
    return MIN_MS * (MAX_MS / MIN_MS) ** (1 - (speed or 0) / 127.0)


def spacing_s(speed):
    return spacing_ms(speed) / 1000.0


def is_guitar_part(part):
    """Parte interna con un suono di chitarra del SoundFont (banco 0, GM 24-31)."""
    d, s = part.get('destination') or {}, part.get('sound') or {}
    return d.get('kind') == 'internal' and s.get('bank') == 0 and s.get('program') in GUITAR_PROGRAMS


CLASSICAL_ALIAS = 'cguitar'           # guitard, il modello Classica (guitar_models.js)


def is_any_guitar(part):
    """Parte che suona una chitarra: del SoundFont o la Classica (guitard). Le sue note vanno al manico disegnato."""
    if is_guitar_part(part):
        return True
    d = part.get('destination') or {}
    return d.get('kind') == 'external' and d.get('device_alias') == CLASSICAL_ALIAS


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
    out = [(i * gap, n, _vel(v, i), off) for i, (n, v, off) in enumerate(ordered)]
    return out, not down


def _vel(v, i):
    return max(1, int(v * (1 - VEL_DROP * i) + 0.5))


def late_rank(chord, down, note):
    """Posto di una ritardataria nella pennata: quante note dell'accordo (altezze) la precedono nella direzione."""
    return sum(1 for n in chord if (n < note if down else n > note))


class Strummer:
    """Stato dello strum per traccia. Thread-safe: lo usano il callback MIDI, il playback e il thread differito."""

    def __init__(self, clock):
        self._clock = clock
        self._lock = threading.Lock()
        self._pending = {}     # t -> [[nota, velocity, chiusa, ctx]] in raccolta
        self._queued = {}      # t -> {nota: [chiusa, istante]} in coda (note-on non ancora mandato)
        self._last = {}        # t -> istante dell'ultimo strum
        self._down = {}        # t -> prossimo alternato giu'
        self._gen = {}         # t -> generazione: clear() la cambia e gli invii in volo si perdono
        self._chord = {}       # t -> (altezze, giu', velocita' della pennata) dell'ultimo accordo, per le ritardatarie

    def generation(self, t):
        with self._lock:
            return self._gen.get(t, 0)

    def note_on(self, t, note, vel, ctx):
        """Raccoglie la nota. -> True se apre un nuovo accordo (il router deve chiamare collect() fra WINDOW_MS),
        False se si aggiunge all'accordo in raccolta, (generazione, ritardo_s, nota, velocity, ctx) se e' una
        ritardataria dell'accordo appena pennato (il router la manda dopo il ritardo, poi chiama fired())."""
        with self._lock:
            group = self._pending.get(t)
            if group is None:
                last, chord = self._last.get(t), self._chord.get(t)
                now = self._clock()
                if last is not None and chord is not None and now - last <= LATE_MS / 1000.0:
                    notes, down, speed = chord
                    rank = late_rank(notes, down, note)
                    notes.append(note)
                    gap = spacing_s(speed)
                    due = max(now, last + rank * gap)
                    q = self._queued.setdefault(t, {})
                    for e in q.values():           # le note della pennata non ancora partite slittano di un passo
                        if e[1] >= due:
                            e[1] += gap
                    q[note] = [q[note][0] if note in q else False, due]
                    return self._gen.get(t, 0), due - now, note, _vel(vel, rank), ctx
                group = self._pending[t] = []
                group.append([note, vel, False, ctx])
                return True
            group.append([note, vel, False, ctx])
            return False

    def note_off(self, t, note):
        """-> True se il note-off riguarda una nota trattenuta (la chiude lo strum subito dopo il suo note-on)."""
        with self._lock:
            for e in self._pending.get(t) or ():
                if e[0] == note and not e[2]:
                    e[2] = True
                    return True
            q = self._queued.get(t)
            if q and note in q and not q[note][0]:
                q[note][0] = True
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
            self._chord[t] = ([n for _d, n, _v, _o in events], not self._down[t], speed)
            q = self._queued.setdefault(t, {})
            for d, n, _v, off in events:
                q[n] = [(n in q and q[n][0]) or off, now + d]
            return self._gen.get(t, 0), [(d, n, v, ctxs[n]) for d, n, v, _off in events]

    def fired(self, t, note, gen):
        """Il note-on in coda sta per partire. -> (valido, chiudi_subito, attesa_s): con attesa > 0 la nota e' slittata
        (e' arrivata una ritardataria prima di lei): il router la riprova fra attesa_s."""
        with self._lock:
            if self._gen.get(t, 0) != gen:
                return False, False, 0.0
            q = self._queued.get(t) or {}
            if note not in q:
                return False, False, 0.0
            wait = q[note][1] - self._clock()
            if wait > 0.0005:
                return False, False, wait
            return True, q.pop(note)[0], 0.0

    def clear(self, t=None):
        """Panic, stop, cambio di parte: niente piu' note trattenute o in coda (le note gia' partite le spegne il router)."""
        with self._lock:
            for k in ([t] if t is not None else list(set(self._pending) | set(self._queued) | set(self._gen))):
                self._pending.pop(k, None)
                self._queued.pop(k, None)
                self._chord.pop(k, None)
                self._gen[k] = self._gen.get(k, 0) + 1
