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

import random
import threading

import strum_clock

# GUITAR-STRUM (come guitard.cpp)
WINDOW_MS = 30
MIN_MS = 4
MAX_MS = 160
VEL_DROP = 0.04
RESET_MS = 1000
LATE_MS = 60

STRUM_KEY = '86'
SPEED_KEY = '87'
# Comandi della forma della pennata (chiavi della parte, del router: mai a FluidSynth ne' a guitard). Chiave assente =
# il comportamento di prima (tranne la risonanza fra le pennate, `ring`, che di default e' ~150 ms).
PARAM_KEYS = ('102', '103', '104', '105', '106', '107', '108', '109', '110', '111', '112', '113', '114', '115', '116',
              '117', '118')
NAMES = ('sync', 'subdiv', 'swing', 'three', 'accel', 'force', 'up_n', 'down_n', 'up_vel', 'profile', 'acc_bar', 'acc_pulse',
         'h_time', 'h_vel', 'ring', 'damp', 'chuck')
KEY_OF = dict(zip(NAMES, PARAM_KEYS))
DEFAULTS = {'sync': 0, 'subdiv': 0, 'swing': 0, 'three': 0, 'accel': 0, 'force': 0, 'up_n': 127, 'down_n': 127,
            'up_vel': 127, 'profile': 48, 'acc_bar': 0, 'acc_pulse': 0, 'h_time': 0, 'h_vel': 0, 'ring': 48, 'damp': 127,
            'chuck': 0}
ACCEL_RATIO = 0.15      # accelerazione al massimo: ogni corda dista dalla precedente l'85% di quanto questa dalla sua
FORCE_SPEED = 0.5       # forza -> velocita': una pennata a velocity 127 col comando al massimo e' piu' rapida del 25%
BAR_ACCENT = 0.30       # accento sul battere al massimo: +30% di velocity
PULSE_ACCENT = 0.20     # accento sui tempi/gruppi al massimo: +20% (le pulsazioni deboli la meta')
HUMAN_MS = 15.0         # umanizzazione del tempo al massimo: +-15 ms
HUMAN_VEL = 0.20        # umanizzazione della forza al massimo: +-20%
RING_MAX_MS = 400.0     # risonanza fra le pennate al massimo
CHUCK_MS = 35.0         # una pennata stoppata dura cosi'
GUITAR_PROGRAMS = range(24, 32)    # GM: Nylon .. Guitar Harmonics
STEPS = {'off': 0, 'down': 40, 'alternate': 80, 'up': 112}   # come guitar_params.STRUM_STEPS


class Params:
    """I comandi della forma della pennata, letti dai CC della parte (valori 0-127) e decodificati nelle loro unita'."""
    __slots__ = NAMES

    def __init__(self, cc=None):
        cc = cc or {}
        for name in NAMES:
            v = cc.get(KEY_OF[name])
            setattr(self, name, DEFAULTS[name] if v is None else max(0, min(127, int(v))))

    # decodifiche
    @property
    def is_sync(self):
        return self.sync >= 64

    @property
    def subdivision(self):
        return strum_clock.subdiv_of(self.subdiv)

    @property
    def swing_frac(self):
        return strum_clock.swing_of(self.swing)

    @property
    def accel_ratio(self):
        return 1.0 - ACCEL_RATIO * self.accel / 127.0

    @property
    def force_gain(self):
        return FORCE_SPEED * self.force / 127.0

    @property
    def n_up(self):
        return 2 + int(round(self.up_n / 127.0 * 4))

    @property
    def n_down(self):
        return 2 + int(round(self.down_n / 127.0 * 4))

    @property
    def up_scale(self):
        return 0.5 + 0.5 * self.up_vel / 127.0

    @property
    def drop(self):
        """Calo di velocity per corda: 48 -> 4% (come prima), 0 -> 8%, 96 -> 0, oltre un crescendo."""
        return (96 - self.profile) / 96.0 * 0.08

    @property
    def human_s(self):
        return HUMAN_MS * self.h_time / 127.0 / 1000.0

    @property
    def human_vel(self):
        return HUMAN_VEL * self.h_vel / 127.0

    @property
    def ring_s(self):
        return RING_MAX_MS * self.ring / 127.0 / 1000.0

    @property
    def damp_on(self):
        return self.damp >= 64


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


def is_classical_part(part):
    """Parte che suona la Classica (guitard, destinazione esterna `cguitar`)."""
    d = part.get('destination') or {}
    return d.get('kind') == 'external' and d.get('device_alias') == CLASSICAL_ALIAS


def cfg_of(part, classical=None):
    """(modo, velocita') dello strum della parte, 0 se spento o non e' una chitarra. Le chitarre del SoundFont li hanno
    come CC della parte (86/87); la Classica come comandi dello strumento (`classical` = {'strum', 'strum_speed'}, i
    valori del pannello/preset): guitard non pennata piu' da se', lo fa il router per tutte."""
    cc = part.get('cc') or {}
    if is_guitar_part(part):
        return mode_of(cc.get(STRUM_KEY)), cc.get(SPEED_KEY, 64)
    if classical is not None and is_classical_part(part):
        return mode_of(classical.get('strum')), classical.get('strum_speed', 64)
    return 0, 64


def active_for(part, classical=None):
    """Modo dello strum della parte (0 = spento o non e' una chitarra)."""
    return cfg_of(part, classical)[0]


def guitard_msg(msg):
    """Il messaggio per guitard: il suo strum interno resta spento (CC74 = 0), lo strum e' del router."""
    if msg.type == 'control_change' and msg.control == 74 and msg.value:
        return msg.copy(value=0)
    return msg


def plan(notes, mode, speed, now, last, down_next, params=None, slot=None, rng=None, ringing=()):
    """Un accordo raccolto -> ([(ritardo_s, nota, velocity, chiudi_subito)], nuovo down_next).

    notes: [(nota, velocity, chiusa)] nell'ordine d'arrivo; now/last in secondi (last = ultimo strum o None).
    params: `Params` della forma della pennata (None = quella di prima). slot: `strum_clock.Slot` dove cade la pennata
    (col comando "a tempo" acceso: accenti, e in alternato la direzione). rng: per l'umanizzazione. ringing: note che
    suonano ancora dalla pennata prima (una su/giu' che non le prende le lascia suonare)."""
    prm = params or Params()
    sync = prm.is_sync and slot is not None
    ordered = sorted(notes, key=lambda n: n[0])
    if last is None or now - last > RESET_MS / 1000.0:
        down_next = True
    if mode == 2 and sync:
        down = bool(slot.down)
    else:
        down = True if mode == 1 else False if mode == 3 else down_next
    keep = prm.n_down if down else prm.n_up           # None = tutte
    soft = set()
    if keep is not None and len(ordered) > keep:
        extra = ordered[keep:] if down else ordered[:len(ordered) - keep]
        ordered = [n for n in ordered if n not in extra]
        # una nota che non entra nella pennata e suona gia' resta li'; una nuova si suona lo stesso, piano, in coda
        tail = [n for n in extra if n[0] not in ringing]
        soft = {n[0] for n in tail}
        ordered = ordered + tail if down else tail + ordered
    if not down:
        ordered.reverse()
    n = len(ordered)
    strongest = max((v for _n, v, _o in ordered), default=64)
    gap = spacing_s(speed) / (1.0 + prm.force_gain * (strongest - 64) / 64.0)
    r = prm.accel_ratio
    c = 1.0 if r == 1.0 or n < 3 else (n - 1) / sum(r ** j for j in range(n - 1))
    rng = rng or random
    delays, d = [], 0.0
    for i in range(n):
        delays.append(i * gap if r == 1.0 else d)
        d += gap * c * r ** i
    if prm.human_s > 0:
        delays = [x + rng.uniform(0, prm.human_s) for x in delays]
        for i in range(1, n):
            delays[i] = max(delays[i], delays[i - 1] + 0.001)
    mult = _accent_mult(prm, slot) if sync else 1.0
    if not down:
        mult *= prm.up_scale
    close_all = prm.chuck > 0 and strongest <= prm.chuck
    out = []
    for i, (note, v, off) in enumerate(ordered):
        x = v * (1 - prm.drop * i) * mult * (0.5 if note in soft else 1.0)
        if prm.human_vel > 0:
            x *= 1 + rng.uniform(-prm.human_vel, prm.human_vel)
        out.append((delays[i], note, max(1, min(127, int(x + 0.5))), off or close_all))
    return out, not down


def _accent_mult(prm, slot):
    """Moltiplicatore di velocity dell'accento dello slot: battere, inizio gruppo, pulsazione debole, levare."""
    a = slot.accent
    if a == strum_clock.ACC_BAR:
        return 1.0 + BAR_ACCENT * prm.acc_bar / 127.0
    if a == strum_clock.ACC_GROUP:
        return 1.0 + PULSE_ACCENT * prm.acc_pulse / 127.0
    if a == strum_clock.ACC_WEAK:
        return 1.0 + 0.5 * PULSE_ACCENT * prm.acc_pulse / 127.0
    return 1.0


def _vel(v, i, drop=VEL_DROP):
    return max(1, int(v * (1 - drop * i) + 0.5))


def late_rank(chord, down, note):
    """Posto di una ritardataria nella pennata: quante note dell'accordo (altezze) la precedono nella direzione."""
    return sum(1 for n in chord if (n < note if down else n > note))


class Strummer:
    """Stato dello strum per traccia. Thread-safe: lo usano il callback MIDI, il playback e il thread differito.

    `grid`: callable(istante) -> (battito | None, TempoMap, MeterMap, battito del cursore) o None: dove siamo nel brano
    (per il comando "a tempo"). `seed`: per l'umanizzazione (test)."""

    def __init__(self, clock, grid=None, seed=None):
        self._clock = clock
        self._grid = grid
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self._pending = {}     # t -> [[nota, velocity, chiusa, ctx]] in raccolta
        self._opened = {}      # t -> istante della prima nota dell'accordo in raccolta
        self._queued = {}      # t -> {nota: [chiusa, istante]} in coda (note-on non ancora mandato)
        self._last = {}        # t -> istante dell'ultimo strum
        self._down = {}        # t -> prossimo alternato giu'
        self._gen = {}         # t -> generazione: clear() la cambia e gli invii in volo si perdono
        self._chord = {}       # t -> (altezze, giu', velocita', calo) dell'ultimo accordo, per le ritardatarie
        self._sounding = {}    # t -> {nota: True}: note partite dallo strum e non ancora chiuse
        self._ring = {}        # t -> {nota: gettone}: note-off rimandato (la corda suona fino alla pennata dopo)
        self._token = 0
        self._hand = {}        # t -> strum_clock.Hand
        self.last_slot = {}    # t -> ultimo Slot (per chi vuole vedere dove cade la mano)

    def set_grid(self, grid):
        self._grid = grid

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
                    notes, down, speed, drop = chord
                    rank = late_rank(notes, down, note)
                    notes.append(note)
                    gap = spacing_s(speed)
                    due = max(now, last + rank * gap)
                    q = self._queued.setdefault(t, {})
                    for e in q.values():           # le note della pennata non ancora partite slittano di un passo
                        if e[1] >= due:
                            e[1] += gap
                    q[note] = [q[note][0] if note in q else False, due]
                    (self._ring.get(t) or {}).pop(note, None)      # la corda e' ripizzicata: il suo note-off rimandato cade
                    return self._gen.get(t, 0), due - now, note, _vel(vel, rank, drop), ctx
                group = self._pending[t] = []
                self._opened[t] = now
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

    def defer_off(self, t, note, ring_s):
        """Il note-off di una nota gia' partita: -> None se va mandato subito, altrimenti (generazione, gettone): la
        corda suona ancora `ring_s` (o fino alla pennata dopo), il router chiama ring_end() quando scade."""
        with self._lock:
            sounding = self._sounding.get(t)
            if not sounding or note not in sounding:
                return None
            if ring_s <= 0:
                del sounding[note]
                return None
            self._token += 1
            self._ring.setdefault(t, {})[note] = self._token
            return self._gen.get(t, 0), self._token

    def ring_end(self, t, note, gen, token):
        """Scaduto (o anticipato dalla pennata) il tempo di risonanza. -> True se il router deve mandare il note-off."""
        with self._lock:
            ring = self._ring.get(t)
            if self._gen.get(t, 0) != gen or not ring or ring.get(note) != token:
                return False
            del ring[note]
            (self._sounding.get(t) or {}).pop(note, None)
            return True

    def collect(self, t, mode, speed, params=None):
        """Chiude l'accordo in raccolta. -> (generazione, [(ritardo_s, nota, velocity, ctx)], [(ritardo_s, nota, gettone)]):
        gli eventi da mandare e, in coda, le corde che suonavano e che il plettro smorza passandoci sopra."""
        prm = params or Params()
        with self._lock:
            group = self._pending.pop(t, None)
            opened = self._opened.pop(t, None)
            if not group:
                return self._gen.get(t, 0), [], []
            now = self._clock()
            slot = None
            if prm.is_sync and self._grid is not None:
                info = self._grid(opened if opened is not None else now)
                if info is not None:
                    slot = self._hand.setdefault(t, strum_clock.Hand()).slot_at(
                        opened if opened is not None else now, info, prm.subdivision, prm.swing_frac, prm.three)
                    self.last_slot[t] = slot
            ctxs = {}
            for n, _v, _off, ctx in group:
                ctxs.setdefault(n, ctx)
            ring = self._ring.setdefault(t, {})
            sounding = self._sounding.get(t) or {}
            events, self._down[t] = plan([(n, v, off) for n, v, off, _c in group], mode or 1, speed, now,
                                         self._last.get(t), self._down.get(t, True), prm, slot, self._rng,
                                         ringing=set(sounding))
            self._last[t] = now
            down = not self._down[t]
            self._chord[t] = ([n for _d, n, _v, _o in events], down, speed, prm.drop)
            q = self._queued.setdefault(t, {})
            for d, n, _v, off in events:
                q[n] = [(n in q and q[n][0]) or off, now + d]
            # corde rilasciate che suonavano: nell'accordo nuovo le ripizzica il plettro; le altre il plettro le smorza
            damps = []
            played = {n for _d, n, _v, _o in events}
            for n in list(ring):
                if n in played:
                    del ring[n]
                elif prm.damp_on and events:
                    damps.append((_reach(events, n, down), n, ring[n]))
            return self._gen.get(t, 0), [(d, n, v, ctxs[n]) for d, n, v, _off in events], damps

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
            close = q.pop(note)[0]
            if not close:
                self._sounding.setdefault(t, {})[note] = True
            else:
                (self._sounding.get(t) or {}).pop(note, None)
            return True, close, 0.0

    def clear(self, t=None):
        """Panic, stop, cambio di parte: niente piu' note trattenute o in coda (le note gia' partite le spegne il router)."""
        with self._lock:
            for k in ([t] if t is not None else list(set(self._pending) | set(self._queued) | set(self._gen))):
                self._pending.pop(k, None)
                self._opened.pop(k, None)
                self._queued.pop(k, None)
                self._chord.pop(k, None)
                self._sounding.pop(k, None)
                self._ring.pop(k, None)
                if k in self._hand:
                    self._hand[k].reset()
                self._gen[k] = self._gen.get(k, 0) + 1


def _reach(events, note, down):
    """Quando il plettro passa sulla corda `note`: la prima nota della pennata che la raggiunge (giu' sale, su scende)."""
    for d, n, _v, _o in events:
        if (n >= note) if down else (n <= note):
            return d
    return events[-1][0]
