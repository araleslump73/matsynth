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

import meter as meter_mod
import meter_map
import strum_clock
import strum_styles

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
              '117', '118', '119')
NAMES = ('sync', 'subdiv', 'swing', 'three', 'accel', 'force', 'up_n', 'down_n', 'up_vel', 'profile', 'acc_bar', 'acc_pulse',
         'h_time', 'h_vel', 'ring', 'damp', 'chuck', 'style')
KEY_OF = dict(zip(NAMES, PARAM_KEYS))
DEFAULTS = {'sync': 0, 'subdiv': 0, 'swing': 0, 'three': 0, 'accel': 0, 'force': 0, 'up_n': 127, 'down_n': 127,
            'up_vel': 127, 'profile': 48, 'acc_bar': 0, 'acc_pulse': 0, 'h_time': 0, 'h_vel': 0, 'ring': 48, 'damp': 127,
            'chuck': 0, 'style': 0}
ACCEL_RATIO = 0.15      # accelerazione al massimo: ogni corda dista dalla precedente l'85% di quanto questa dalla sua
FORCE_SPEED = 0.5       # forza -> velocita': una pennata a velocity 127 col comando al massimo e' piu' rapida del 25%
BAR_ACCENT = 0.30       # accento sul battere al massimo: +30% di velocity
PULSE_ACCENT = 0.20     # accento sui tempi/gruppi al massimo: +20% (le pulsazioni deboli la meta')
HUMAN_MS = 15.0         # umanizzazione del tempo al massimo: +-15 ms
HUMAN_VEL = 0.20        # umanizzazione della forza al massimo: +-20%
RING_MAX_MS = 400.0     # risonanza fra le pennate al massimo
CHUCK_MS = 35.0         # una pennata stoppata dura cosi'
REPEAT_MAX_S = 600.0    # sicurezza: il Ritmo non va oltre 10 minuti di fila (un note-off perso non lo fa durare per sempre)
GUITAR_PROGRAMS = range(24, 32)    # GM: Nylon .. Guitar Harmonics
# Ritmo (stile nella chiave 119, strum_styles): andatura, intensita' e accordo da chitarra, chiavi della parte
PACE_KEY = '20'
INTENSITY_KEY = '90'
VOICING_KEY = '21'
CHUCK_LVL_KEY = '22'    # Ritmo: volume delle stoppate (0..127, 64 = 1x, da 0,25x a ~1,74x)
CHUCK_KIND_KEY = '23'   # Ritmo: stoppata 0-42 come lo stile, 43-84 sempre con la sinistra, 85-127 sempre col palmo
CHUCK_CHORD_KEY = '24'  # Ritmo: quanto accordo si sente sotto la stoppata con la sinistra (0 secca, 64 = 1x, 127 = 2x)
RHYTHM_KEYS = (PACE_KEY, VOICING_KEY, INTENSITY_KEY, CHUCK_LVL_KEY, CHUCK_KIND_KEY, CHUCK_CHORD_KEY)
GRACE_S = 0.35          # Ritmo: dita staccate per cambiare accordo per meno di cosi' -> il ritmo non si ferma
RETRIGGER_S = 0.12      # Ritmo: un accordo nuovo cosi' poco dopo un passo suonato rifa' quel passo con le note nuove
SPREAD_MAX = 0.45       # Ritmo: una pennata non dura piu' di questa frazione del passo
GHOST_S = 0.05          # Ritmo: la mano che passa a vuoto (dita staccate) aspetta cosi' poco: se arriva l'accordo, suona lui
RHYTHM_SPREAD_MS = (12.0, 70.0)   # Ritmo: durata di una pennata giu' su sei corde, velocita' 127 .. 0
DEAD_CC = 80            # guitard: stoppata (le note dei 100 ms dopo suonano con la mano sinistra appoggiata); negli
                        # eventi del Ritmo e' la "nota" -80, con la velocity come valore del CC
DEAD_VAR_CC = 86        # guitard: quanto cambia una stoppata dall'altra (= Umanizza); guitard non usa 86 per altro
RASG_FINGERS = (0.55, 0.65, 0.78, 1.0)   # rasgueado: forza delle quattro dita (e, a, m, i)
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



def _cc(cc, key, default):
    v = cc.get(key)
    return default if v is None else max(0, min(127, int(v)))


class Rhythm:
    """Il Ritmo di una parte: stile (strum_styles), andatura, intensita', swing, umanizzazione, accordo da chitarra.
    `style` e' gia' risolto (con "Segui la batteria" e' lo stile che corrisponde alla batteria in quel punto)."""
    __slots__ = ('style', 'family', 'pace', 'intensity', 'swing', 'human', 'voicing', 'speed', 'classical', 'prm',
                 'chosen', 'palm', 'chuck_lvl', 'chuck_chord', 'meter')

    def __init__(self, style, cc, speed, classical=False, chosen=None, meter=None):
        cc = cc or {}
        self.meter = meter              # anteprima dell'editor: il metro dello schema, non quello del brano
        self.style = style
        self.chosen = chosen or style
        self.family = strum_styles.BY_ID[style]['family']
        kind = _cc(cc, CHUCK_KIND_KEY, 0)          # stoppata col palmo della destra (apagado) o con la sinistra
        self.palm = strum_styles.BY_ID[style].get('chuck') == 'palm' if kind < 43 else kind >= 85
        self.chuck_lvl = 0.25 + 0.75 * _cc(cc, CHUCK_LVL_KEY, 64) / 64.0
        self.chuck_chord = _cc(cc, CHUCK_CHORD_KEY, 64) / 64.0
        self.pace = strum_styles.pace_of(cc.get(PACE_KEY))
        iv = cc.get(INTENSITY_KEY)
        self.intensity = 0.55 + 0.9 * (64 if iv is None else max(0, min(127, int(iv)))) / 127.0
        self.prm = Params(cc)
        self.swing = self.prm.swing_frac
        self.human = (self.prm.h_time + self.prm.h_vel) / 254.0
        vv = cc.get(VOICING_KEY)
        self.voicing = vv is None or int(vv) >= 64
        self.speed = speed
        self.classical = classical

    def tokens(self, m, bar):
        return strum_styles.bar_tokens(self.style, m, bar, self.pace)

    def forces(self, m, bar):
        return strum_styles.forces(self.style, m, bar, self.pace)

    def slots(self, m, bar):
        return len(self.tokens(m, bar))


def audition_rhythm(part, value):
    """Il Ritmo dell'anteprima dell'editor: il tuo stile `value` com'e' scritto (metro, velocita'), con intensita', swing
    e stoppate della parte. None se lo stile non c'e'."""
    style = strum_styles.USER.get(value)
    if style is None:
        return None
    d = strum_styles.BY_ID[style]
    cc = {k: v for k, v in (part.get('cc') or {}).items() if k != PACE_KEY}
    num, den = d['meter'].split('/')
    return Rhythm(style, cc, d['speed'], classical=is_classical_part(part), meter=meter_mod.normalize(int(num), int(den)))


def rhythm_of(part, classical=None, drum_style=None):
    """Il Ritmo della parte, o None (strum spento, non e' una chitarra, nessuno stile: ogni accordo una pennata).
    `drum_style()`: lo stile della batteria qui (per "Segui la batteria")."""
    mode, speed = cfg_of(part, classical)
    if not mode:
        return None
    cc = part.get('cc') or {}
    v = cc.get(strum_styles.STYLE_KEY)
    synced = cc.get(KEY_OF['sync'], 0) >= 64
    chosen = strum_styles.style_of(v, synced)
    if chosen is None:
        return None
    if int(v) >= 16 and not synced and int(v) not in strum_styles.USER:     # Ripeti di prima: valeva solo col comando a tempo
        return None
    style = chosen
    if chosen == 'drums':
        style = strum_styles.from_drums(drum_style() if drum_style else None)
    return Rhythm(style, cc, speed, classical=is_classical_part(part), chosen=chosen)


def _in_meter(rh, info):
    """L'anteprima conta nel metro dello schema, a mano libera (senza la griglia del brano)."""
    if rh.meter is None:
        return info
    return None, info[1], meter_map.MeterMap(rh.meter), 0.0


def rhythm_events(tok, chord, vel, rh, slot_s, rng, sounding=(), index=None, level=None):
    """Un passo del Ritmo -> [(ritardo_s, nota, velocity)] (velocity 0 = note-off; nota negativa = CC -nota di valore
    velocity, solo DEAD_CC per la Classica), in ordine di tempo.

    chord: l'accordo (dal basso, gia' messo sulla chitarra se serve); vel: la forza dell'accordo suonato; slot_s: durata
    del passo (la pennata ci deve stare); sounding: note che suonano ancora (una stoppata le smorza, un accordo nuovo
    smorza quelle che non ci sono piu' quando la mano ci passa sopra); index: il passo nella battuta (la mano va giu' sui
    passi pari e su su quelli dispari: una stoppata su un passo dispari e' in su)."""
    if tok == '.' or not chord:
        return []
    if tok == 'X' and rh.palm:
        if level is not None:
            vel *= level / strum_styles.LEVEL['X']
        return _palm_events(chord, vel, rh, slot_s, rng, sounding, index)
    notes, down = strum_styles.strings_of(tok, chord)
    prm = rh.prm
    base = strum_styles.LEVEL.get(tok, 0.8)
    lvl = (base if level is None else level) * rh.intensity
    human = 0.25 + 0.75 * rh.human            # un po' di mano umana c'e' sempre; la manopola Umanizza ne aggiunge
    # durata della pennata: dalla manopola (a tempo una pennata e' rapida: 12-70 ms su sei corde), piu' morbida sulla
    # classica, piu' svelta in su, sempre dentro il passo
    lo, hi = RHYTHM_SPREAD_MS
    total = (hi - (hi - lo) * max(0, min(127, rh.speed or 0)) / 127.0) / 1000.0 * (1.25 if rh.classical else 1.0)
    if not down:
        total *= 0.75
    if level is not None:       # forza scritta: un colpo piu' forte del solito passa le corde piu' svelto
        total *= max(0.75, min(1.3, 1 - FORCE_SPEED * (level - base)))
    gap = total / 5.0
    if tok in 'T123P':
        gap = 0.004 if tok in 'TP' else 0.0
    chuck = tok in 'Xx'
    short = strum_styles.SHORT_S.get(tok)
    press = 127
    if chuck and index is not None and index % 2 and len(notes) > 3:
        notes, down = list(reversed(notes[-4:])), False  # stoppata in su: la mano torna dall'acuto, 4 corde, piu' leggera
        lvl *= 0.85
    if chuck:     # la stoppata non e' mai uguale: la mano prende 4-6 corde, passa piu' o meno svelta, preme piu' o meno
        if len(notes) > 4 and rng.random() < 0.35 * human:
            notes = notes[1:] if down else notes[:-1]      # manca la corda piu' grave (in giu') o l'ultima in su
        if len(notes) > 4 and rng.random() < 0.25 * human:
            notes = notes[:-1] if down else notes[1:]      # o non arriva fino in fondo
        # la mano che stoppa passa le corde in 16-30 ms qualunque sia la manopola (nei campioni veri il colpo sale
        # in 25-38 ms): una stoppata istantanea suona finta
        gap = rng.uniform(0.016, 0.030) * (1.2 if rh.classical else 1.0) / 5.0 * rng.uniform(1 - 0.3 * human, 1 + 0.4 * human)
        lvl *= (1 + rng.uniform(-0.25, 0.25) * human) * rh.chuck_lvl
        # CC80 per guitard: quanto preme la mano sinistra. Mai del tutto: sotto il colpo si sente un'ombra dell'accordo
        # (127 ~28% di accordo dopo 30 ms, 108 ~50%), che cambia da un colpo all'altro
        press = 127 - int(min(63, (rng.uniform(12, 26) + rng.uniform(0, 20) * human) * rh.chuck_chord))
    if short:
        short *= rng.uniform(1 - 0.3 * human, 1 + 0.4 * human)
    n = len(notes)
    if n > 1:
        gap = min(gap, SPREAD_MAX * slot_s / (n - 1))
    out = []
    base_t = rng.uniform(0, (0.014 if chuck else 0.008) * human) + (0.004 if not down and tok in 'Uu' else 0.0)
    vel_j = 1 + rng.uniform(-0.08, 0.08) * human
    # la mano smorza: la stoppata tutte le corde, gli altri passi le note dell'accordo di prima che non ci sono piu'
    for x in sorted(sounding):
        if tok in 'Xx' or x not in chord:
            out.append((base_t, x, 0))
    strokes = [(0.0, 1.0)]
    if tok == 'R':                                 # quattro dita in fila, l'ultima la piu' forte
        step = min(0.6 * slot_s, 0.16) / 4
        strokes = [(i * step, f) for i, f in enumerate(RASG_FINGERS)]
        gap = min(gap, 0.006)
    r = prm.accel_ratio
    for st, force in strokes:
        d = 0.0
        for i, note in enumerate(notes):
            x = vel * lvl * force * (1 - prm.drop * i) * (prm.up_scale if not down else 1.0) * vel_j
            if rh.human > 0:
                x *= 1 + rng.uniform(-0.05, 0.05) * rh.human
            t = base_t + st + d + (rng.uniform(0, 0.002 * human) if i else 0.0)
            out.append((t, note, max(1, min(127, int(x + 0.5)))))
            d += gap * (r ** i if r != 1.0 else 1.0)
            if short:
                out.append((t + short, note, 0))
    if rh.classical and tok in 'Xx' and out:     # guitard: CC80 = queste note sono stoppate (mano sinistra appoggiata)
        last = max(e[0] for e in out)
        out.insert(0, (max(0.0, base_t - 0.001), -DEAD_CC, press))
        out.insert(0, (max(0.0, base_t - 0.001), -DEAD_VAR_CC, int(round(127 * rh.human))))
        out.append((last + 0.02, -DEAD_CC, 0))
    out.sort(key=lambda e: (e[0], e[2] != 0))
    return out


def _palm_events(chord, vel, rh, slot_s, rng, sounding, index):
    """Stoppata col palmo (apagado, rumba): la mano pennata l'accordo e il palmo lo spegne 30-60 ms dopo battendo
    sulle corde. Per la Classica il colpo del palmo sono le corde ripizzicate piano e stoppate (CC80); per il SoundFont
    l'accordo tagliato."""
    human = 0.25 + 0.75 * rh.human
    out = rhythm_events('D', chord, vel * 0.92, rh, slot_s, rng, sounding, index)
    ons = [(d, n, v) for d, n, v in out if n > 0 and v]
    if not ons:
        return out
    cut = max(d for d, _n, _v in ons) + rng.uniform(0.03, 0.03 + 0.03 * human)
    cut = min(cut, max(ons[0][0] + 0.02, 0.6 * slot_s))
    notes = sorted({n for _d, n, _v in ons})
    out += [(cut, n, 0) for n in notes]
    if rh.classical:
        slap = vel * rh.intensity * rng.uniform(0.3, 0.3 + 0.15 * human) * rh.chuck_lvl
        out.append((cut - 0.001, -DEAD_VAR_CC, int(round(127 * rh.human))))
        out.append((cut - 0.001, -DEAD_CC, 127 - int(rng.uniform(0, 15) * human)))
        for j, n in enumerate(notes):
            out.append((cut + j * 0.0015 + rng.uniform(0, 0.001 * human), n, max(1, min(127, int(slap + 0.5)))))
            out.append((cut + 0.035, n, 0))
        out.append((cut + 0.05, -DEAD_CC, 0))
    out.sort(key=lambda e: (e[0], e[2] != 0))
    return out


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
        self._held = {}        # t -> {nota: (velocity, ctx)}: note premute adesso (il Ritmo le suona a ogni passo)
        self._rep = {}         # t -> (gettone, istante di partenza) del Ritmo in corso
        self._hand = {}        # t -> strum_clock.Hand
        self.last_slot = {}    # t -> ultimo Slot (per chi vuole vedere dove cade la mano)
        # Ritmo
        self._rmode = {}       # t -> True: la traccia suona col Ritmo (i note-off dei tasti non vanno allo strumento)
        self._rkeys = {}       # t -> {nota: velocity} dell'ultimo accordo tenuto
        self._rctx = {}        # t -> ctx (gate, live) delle note del Ritmo
        self._rsound = {}      # t -> {nota} note del Ritmo che suonano (le spegne il Ritmo stesso)
        self._released = {}    # t -> istante in cui si sono staccate tutte le dita
        self._rplayed = {}     # t -> (istante, battuta, slot) dell'ultimo passo suonato
        self._rforce = {}      # (t, battuta) -> (passi, riga della forza)
        self._rvel = {}        # t -> deriva lenta della forza, battuta per battuta
        self._rdefer = {}      # t -> (istante, passo, durata, slot): passo arrivato mentre si premeva l'accordo
        self._rghost = {}      # t -> (id, note accese, note spente): passata a vuoto in attesa (annullata dall'accordo)
        self._ghost_id = 0
        self._gfired = []      # id delle ultime passate partite (i loro eventi dopo il primo passano sempre)
        self._stroke = 0       # numero dell'ultimo colpo dato (new_stroke)
        self._owner = {}       # t -> {nota: colpo che l'ha toccata per ultimo}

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
            self._held.setdefault(t, {})[note] = (vel, ctx)
            self._released.pop(t, None)
            group = self._pending.get(t)
            if group is None:
                last, chord = self._last.get(t), self._chord.get(t)
                now = self._clock()
                if not self._rmode.get(t) and last is not None and chord is not None and now - last <= LATE_MS / 1000.0:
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
            held = self._held.get(t) or {}
            held.pop(note, None)
            if not held:
                self._released[t] = self._clock()
            if self._rmode.get(t):                 # Ritmo: suonano le note dell'accordo, non i tasti
                for e in self._pending.get(t) or ():
                    if e[0] == note:
                        e[2] = True
                return True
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
            return self._emit(t, [(n, v, off) for n, v, off, _c in group], ctxs, mode, speed, prm, slot, now)

    def _emit(self, t, notes, ctxs, mode, speed, prm, slot, now, repeat=False):
        """(con il lock) Mette in coda una pennata: -> (generazione, [(ritardo_s, nota, velocity, ctx)], smorzamenti).
        `repeat`: e' una ripetizione dell'accordo tenuto, non una pennata suonata (non tocca direzione e ritardatarie)."""
        ring = self._ring.setdefault(t, {})
        sounding = self._sounding.get(t) or {}
        events, nxt = plan(notes, mode or 1, speed, now, self._last.get(t), self._down.get(t, True), prm, slot, self._rng,
                           ringing=set(sounding))
        down = not nxt
        if not repeat:
            self._down[t] = nxt
            self._last[t] = now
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

    # ── Ritmo: la chitarra accompagna a tempo finche' tieni l'accordo (strum_styles) ──

    def rhythm_sounding(self, t):
        """Le note del Ritmo che suonano (il router le spegne quando cambia strumento o si spegne il Ritmo)."""
        with self._lock:
            return sorted(self._rsound.get(t) or ())

    def rhythm_collect(self, t, rh):
        """Chiude l'accordo in raccolta col Ritmo acceso. -> (generazione, eventi, avvio, passo):
        eventi [(ritardo_s, nota, velocity, ctx)] (velocity 0 = note-off); avvio = (gettone, secondi al prossimo passo) se
        il Ritmo parte adesso, None se gira gia' (l'accordo nuovo entra al passo dopo, o rifa' quello appena suonato);
        passo = (battuta, slot, passi, pulsazioni della battuta) per chi disegna, o None."""
        with self._lock:
            group = self._pending.pop(t, None)
            opened = self._opened.pop(t, None)
            gen = self._gen.get(t, 0)
            if not group:
                return gen, [], None, None
            now = self._clock()
            at = opened if opened is not None else now
            held = self._held.get(t) or {}
            keys = {n: v for n, (v, _c) in held.items()}
            for n, v, _off, _c in group:
                keys.setdefault(n, v)
            self._rkeys[t] = keys
            self._rctx[t] = group[0][3]
            self._rmode[t] = True
            info = self._grid(at) if self._grid is not None else None
            if info is None:
                return gen, [], None, None
            info = _in_meter(rh, info)
            hand = self._hand.setdefault(t, strum_clock.Hand())
            slot = hand.slot_at(at, info, swing=rh.swing, slots_fn=rh.slots)
            toks, pulses = self._bar_tokens(t, rh, info, slot)
            tok = toks[slot.slot] if slot.slot < len(toks) else '.'
            spb = 60.0 / slot.bpm
            slot_s = slot.slot_beats * spb
            if t in self._rep:                       # gira gia': cambio d'accordo
                self._rghost.pop(t, None)            # la passata a vuoto non serve piu'
                dfr = self._rdefer.pop(t, None)
                if dfr is not None and now - dfr[0] <= 2 * WINDOW_MS / 1000.0:
                    _at, dtok, dslot_s, dslot = dfr      # il passo e' caduto mentre si premeva: suona adesso, con tutto l'accordo
                    return (gen, self._strike(t, dtok, rh, dslot_s, now, dslot, level=self._level(t, dtok, dslot)), None,
                            (dslot.bar, dslot.slot, toks, pulses))
                played = self._rplayed.get(t)
                late = slot.err * spb
                if played and played[1:] == (slot.bar, slot.slot) and 0 <= late <= RETRIGGER_S and tok in strum_styles.SOUNDING:
                    return (gen, self._strike(t, tok, rh, slot_s, now, slot, level=self._level(t, tok, slot)), None,
                            (slot.bar, slot.slot, toks, pulses))
                return gen, [], None, None
            if tok not in strum_styles.SOUNDING:
                # si attacca su una pausa: suona subito il passo d'inizio dello stile
                tok = strum_styles.BY_ID[rh.style].get('start') or ('B' if rh.family == 'finger' else 'D')
            events = self._strike(t, tok, rh, slot_s, now, slot, level=self._level(t, tok, slot))
            # il passo dopo si conta da adesso: la griglia letta all'attacco (`at`, una finestra fa) lo farebbe partire
            # in ritardo di quanto e' durata la raccolta (col brano o la band, il primo passo cadeva ~30 ms dopo)
            info_now = self._grid(now) if info[0] is not None else None
            dt, _nxt = hand.next_slot(now, _in_meter(rh, info_now) if info_now is not None else info,
                                      swing=rh.swing, slots_fn=rh.slots)
            self._token += 1
            self._rep[t] = (self._token, now)
            return gen, events, (self._token, dt), (slot.bar, slot.slot, toks, pulses)

    def rhythm_tick(self, t, token, rh):
        """E' l'ora di un passo. -> None se il Ritmo e' finito (gettone vecchio, panic), altrimenti
        (generazione, eventi, secondi al prossimo passo | None se si ferma qui, passo per chi disegna)."""
        with self._lock:
            cur = self._rep.get(t)
            if cur is None or cur[0] != token:
                return None
            gen = self._gen.get(t, 0)
            now = self._clock()
            held = self._held.get(t)
            rel = self._released.get(t)
            info = self._grid(now) if (rh is not None and self._grid is not None) else None
            if (rh is None or info is None or now - cur[1] > REPEAT_MAX_S
                    or (not held and (rel is None or now - rel > GRACE_S))):
                return gen, self._rhythm_stop(t, rh), None, None
            if held:
                self._rkeys[t] = {n: v for n, (v, _c) in held.items()}
            info = _in_meter(rh, info)
            hand = self._hand.setdefault(t, strum_clock.Hand())
            slot = hand.slot_at(now, info, swing=rh.swing, slots_fn=rh.slots)
            dt, _nxt = hand.next_slot(now, info, swing=rh.swing, slots_fn=rh.slots)
            toks, pulses = self._bar_tokens(t, rh, info, slot)
            tok = toks[slot.slot] if slot.slot < len(toks) else '.'
            self.last_slot[t] = slot
            spb = 60.0 / slot.bpm
            slot_s = slot.slot_beats * spb
            step = (slot.bar, slot.slot, toks, pulses)
            if self._pending.get(t) and tok in strum_styles.SOUNDING:   # si sta premendo un accordo: lo aspetta
                self._rdefer[t] = (now, tok, slot_s, slot)
                return gen, [], dt, step
            if not held and rh.family != 'finger':
                # dita staccate: la mano passa e smorza, ma un attimo dopo; se intanto arriva l'accordo, suona lui
                tok = strum_styles.ghost(tok, rh.family)
                before = set(self._rsound.get(t) or ())
                events = self._strike(t, tok, rh, slot_s, now, slot, quiet=True)
                after = self._rsound.setdefault(t, set())
                self._ghost_id += 1
                self._rghost[t] = (self._ghost_id, after - before, before - after)
                self._rsound[t] = before             # si applica solo se la passata parte davvero (ghost_fire)
                return gen, [(d + GHOST_S, n, v, c, self._ghost_id) for d, n, v, c in events], dt, step
            events = self._strike(t, tok, rh, slot_s, now, slot, level=self._level(t, tok, slot))
            return gen, events, dt, step

    def ghost_fire(self, t, gid):
        """La passata a vuoto `gid` sta per suonare: -> False se un accordo l'ha annullata."""
        with self._lock:
            if gid in self._gfired:
                return True
            g = self._rghost.get(t)
            if g is None or g[0] != gid:
                return False
            del self._rghost[t]
            snd = self._rsound.setdefault(t, set())
            snd |= g[1]
            snd -= g[2]
            self._gfired = self._gfired[-15:] + [gid]
            return True

    def new_stroke(self):
        with self._lock:
            self._stroke += 1
            return self._stroke

    def stroke_owns(self, t, note, stroke):
        """Un evento del colpo `stroke` sulla nota sta per partire. -> False se un colpo piu' nuovo l'ha gia' toccata: le
        sue corde non ancora partite non suonano piu' (partendo dopo il suo note-off resterebbero accese sotto), e i suoi
        note-off in ritardo non troncano la nota nuova."""
        with self._lock:
            owner = self._owner.setdefault(t, {})
            if owner.get(note, 0) > stroke:
                return False
            owner[note] = stroke
            return True

    def _bar_tokens(self, t, rh, info, slot):
        beat, _tempo, meters, cursor = info
        m = meters.meter_at(max(0.0, beat if beat is not None else (cursor or 0.0)))
        if beat is not None:                        # dal vivo invece la battuta e' contata dalla mano
            _bar, start, _len = meters.bar_at(max(0.0, beat - slot.err) + 1e-6)
            m = meters.meter_at(start)
        toks = rh.tokens(m, slot.bar)
        self._rforce[(t, slot.bar)] = (toks, rh.forces(m, slot.bar))
        if len(self._rforce) > 32:
            del self._rforce[next(iter(self._rforce))]
        return toks, m.num

    def _level(self, t, tok, slot):
        """La forza scritta per il passo, se `tok` e' proprio quello dello schema (non il passo d'inizio o a vuoto)."""
        toks, f = self._rforce.get((t, slot.bar), ('', ''))
        i = slot.slot
        return strum_styles.level_of(f[i]) if i < len(f) and i < len(toks) and toks[i] == tok else None

    def rhythm_running(self, t):
        with self._lock:
            return t in self._rep or t in self._pending

    def rhythm_release(self, t, notes, rh):
        """Lascia `notes` (l'anteprima dell'editor). Se non resta altro tenuto il Ritmo si ferma subito.
        -> (generazione, eventi)."""
        with self._lock:
            held = self._held.get(t) or {}
            for n in notes:
                held.pop(n, None)
            gen = self._gen.get(t, 0)
            if held:
                return gen, []
            self._released[t] = self._clock()
            self._pending.pop(t, None)
            self._opened.pop(t, None)
            self._rkeys.pop(t, None)
            if t not in self._rep:
                return gen, []
            return gen, self._rhythm_stop(t, rh)

    def _strike(self, t, tok, rh, slot_s, now, slot, quiet=False, level=None):
        """(con il lock) Gli eventi di un passo, e lo stato delle note che suonano."""
        keys = self._rkeys.get(t) or {}
        if tok == '.' or not keys:
            return []
        chord = strum_styles.voicing(keys) if rh.voicing else sorted(keys)
        vel = sum(keys.values()) / len(keys)
        drift = self._rvel.get(t)
        if drift is None or drift[0] != slot.bar:   # la forza cambia un poco da una battuta all'altra
            drift = (slot.bar, 1 + self._rng.uniform(-0.06, 0.06) * (0.3 + rh.human))
            self._rvel[t] = drift
        vel *= drift[1] * (0.5 if quiet else 1.0)
        sounding = self._rsound.setdefault(t, set())
        ev = rhythm_events(tok, chord, vel, rh, slot_s, self._rng, sounding, index=slot.slot, level=level)
        for _d, n, v in ev:
            if n < 0:
                continue
            if v:
                sounding.add(n)
            else:
                sounding.discard(n)
        self._rplayed[t] = (now, slot.bar, slot.slot)
        ctx = self._rctx.get(t, (None, False))
        return [(d, n, v, ctx) for d, n, v in ev]

    def _rhythm_stop(self, t, rh):
        """(con il lock) Fine del Ritmo: le corde suonano ancora un attimo, poi la mano le ferma."""
        self._rep.pop(t, None)
        self._rmode.pop(t, None)
        ring = max(0.08, rh.prm.ring_s) if rh is not None else 0.0
        ctx = self._rctx.get(t, (None, False))
        notes = sorted(self._rsound.pop(t, ()))
        return [(ring, n, 0, ctx) for n in notes]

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
            for k in ([t] if t is not None else list(set(self._pending) | set(self._queued) | set(self._gen) | set(self._held) | set(self._rep)
                                                      | set(self._rmode))):
                self._pending.pop(k, None)
                self._opened.pop(k, None)
                self._queued.pop(k, None)
                self._chord.pop(k, None)
                self._sounding.pop(k, None)
                self._ring.pop(k, None)
                self._held.pop(k, None)
                self._rep.pop(k, None)
                for d in (self._rmode, self._rkeys, self._rctx, self._rsound, self._released, self._rplayed, self._rvel,
                          self._rdefer, self._rghost):
                    d.pop(k, None)
                if k in self._hand:
                    self._hand[k].reset()
                self._gen[k] = self._gen.get(k, 0) + 1


def _reach(events, note, down):
    """Quando il plettro passa sulla corda `note`: la prima nota della pennata che la raggiunge (giu' sale, su scende)."""
    for d, n, _v, _o in events:
        if (n >= note) if down else (n <= note):
            return d
    return events[-1][0]
