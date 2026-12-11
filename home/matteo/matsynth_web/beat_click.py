"""Il click del sequencer, in un posto solo: QUANDO cade (metro, traccia Tempo, loop, preconteggio) e DOVE va.

Ogni click e' (istante di time.monotonic, accento di meter.pulse_accent). Lo suona matape (uscita JACK "click",
al campione esatto, su qualsiasi uscita della scheda); senza matape (JACK spento, programma assente o vecchio)
diventa la nota MIDI di sempre su FluidSynth. Mai registrato, mai verso strumenti esterni.
"""

import heapq
import math
import threading
import time

from meter_map import MeterMap

SOUNDS = ('beep', 'wood', 'cowbell', 'tick', 'sticks')    # stesso ordine di click.h CLICK_SOUNDS
DEFAULTS = {'outputs': [1, 2], 'volume': 1.0, 'sound': 'beep'}
MAX_OUTPUTS = 64

LOOKAHEAD = 0.2         # s di click preparati in anticipo: copre un Python occupato, e un salto si corregge subito
TICK = 0.05             # s tra due giri del thread
LATE = 0.03             # s: un click appena passato (partenza, giro di loop) si suona comunque
SAME = 0.04             # s: due istanti cosi' vicini sono lo stesso click
NOTE_SECONDS = 0.05     # durata della nota MIDI di riserva


def settings(saved):
    """Impostazioni salvate (last_state.json, chiave `click`) -> complete e valide."""
    out = dict(DEFAULTS, outputs=list(DEFAULTS['outputs']))
    if isinstance(saved, dict):
        for key, value in saved.items():
            if valid(key, value):
                out[key] = sorted(set(value)) if key == 'outputs' else value
    return out


def valid(key, value):
    if key == 'outputs':            # uscite della scheda, da 1; lista vuota = non esce dal vivo
        return (isinstance(value, list) and len(value) <= MAX_OUTPUTS
                and all(type(n) is int and 1 <= n <= MAX_OUTPUTS for n in value))
    if key == 'volume':
        return type(value) in (int, float) and 0 <= value <= 1
    return key == 'sound' and value in SOUNDS


def pulses(tempo, meter, start_s, end_s):
    """Pulsazioni della timeline in [start_s, end_s) -> [(secondi, accento)]. `meter` = meter.Meter (uno solo)
    o meter_map.MeterMap (coi cambi: l'accento conta dall'inizio di ogni battuta)."""
    if isinstance(meter, MeterMap):
        b0 = tempo.s2b(start_s)
        out = []
        for b, accent in meter.pulses(b0 - 1e-6, tempo.s2b(end_s) + 1e-6):
            s = tempo.b2s(b)
            if start_s - 1e-6 <= s < end_s - 1e-9:
                out.append((s, accent))
        return out
    pulse = meter.pulse_beats
    k = int(math.ceil(tempo.s2b(start_s) / pulse - 1e-6))
    out = []
    while True:
        s = tempo.b2s(k * pulse)
        if s >= end_s - 1e-9:
            return out
        if s >= start_s - 1e-6:
            out.append((s, meter.accent(k)))
        k += 1


def _meter_key(m):
    """Chiave confrontabile del metro (Meter o MeterMap): se cambia, i click gia' calcolati si rifanno."""
    return m.key if isinstance(m, MeterMap) else (str(m), tuple(m.effective_groups))


def window(tempo, meter, ref, loop, t0, t1):
    """Click tra gli istanti t0 e t1. `ref` = (istante, posizione): a quell'istante suona quella posizione della
    timeline. `loop` = (inizio, fine) in secondi o None: dopo la fine si riparte dall'inizio.
    -> [(istante, accento)] in ordine."""
    anchor, position = ref
    t0 = max(t0, anchor - 1e-6)
    out = []
    at, pos = anchor, position              # tratto corrente: dall'istante `at` suona da `pos`
    looping = bool(loop) and loop[1] - loop[0] > 0.05 and position < loop[1]
    if looping and t0 >= anchor + (loop[1] - position):
        length = loop[1] - loop[0]
        first = anchor + (loop[1] - position)
        at, pos = first + math.floor((t0 - first) / length) * length, loop[0]
    while at < t1:
        end = loop[1] if looping else pos + (t1 - at)
        a, b = max(pos, pos + (t0 - at)), min(end, pos + (t1 - at))
        if b > a:
            out.extend((at + (s - pos), accent) for s, accent in pulses(tempo, meter, a, b))
        if not looping:
            break
        at, pos = at + (end - pos), loop[0]
    return out


def count_in(meter, pulse_seconds, count):
    """Preconteggio di `count` pulsazioni, contate a ritroso dalla partenza -> [(secondi dall'inizio, accento)]."""
    return [(i * pulse_seconds, meter.accent(i - count)) for i in range(count)]


class ClickPlayer:
    """Un thread solo per preconteggio, Play e Record. Vive finche' serve, poi esce.

    `source()` -> None (niente click ora) oppure {'ref', 'loop', 'tempo', 'meter'} come per `window`.
    `jack(istante, accento)` -> True se lo suona matape; `jack_clear()` toglie quelli non ancora suonati.
    `midi(accento, acceso)` e' la riserva."""

    def __init__(self, source, jack, jack_clear, midi, clock=time.monotonic):
        self._source, self._jack, self._jack_clear, self._midi = source, jack, jack_clear, midi
        self._clock = clock
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._thread = None
        self._queue = []            # riserva MIDI: (istante, ordine, accento, acceso)
        self._n = 0
        self._sent = []             # istanti gia' mandati: dopo un cambio non si ripetono
        self._key = None            # riferimento in uso; None = trasporto senza click
        self._until = 0.0

    def emit(self, t, accent):
        """Un click all'istante `t`."""
        with self._lock:
            if not self._jack(t, accent):
                for when, on in ((t, True), (t + NOTE_SECONDS, False)):
                    self._n += 1
                    heapq.heappush(self._queue, (when, self._n, accent, on))
            self._sent.append(t)
        self.wake()

    def flush(self):
        """Toglie tutto quello che non e' ancora suonato (Stop, click spento, preconteggio annullato)."""
        with self._lock:
            self._jack_clear()
            for _t, _n, accent, on in self._queue:
                if not on:
                    self._midi(accent, False)       # nessuna nota resta accesa
            self._queue, self._sent, self._key = [], [], None

    def wake(self):
        """Il trasporto e' partito o c'e' un click in coda."""
        with self._lock:
            self._wake.set()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()

    def running(self):
        return self._thread is not None

    def step(self):
        """Un giro: programma i prossimi click del trasporto e suona quelli della riserva MIDI arrivati.
        -> secondi da aspettare, o None se non c'e' niente da fare."""
        with self._lock:
            now = self._clock()
            src = self._source()
            if src is None:
                if self._key is not None:
                    self.flush()
            else:
                key = (src['ref'], src['loop'], src['tempo'].key, _meter_key(src['meter']))
                if key != self._key:
                    if self._key is not None:              # salto, giro di loop, tempo cambiato: si rifa'
                        self._jack_clear()
                        self._queue = [q for q in self._queue if not q[3]]
                        self._sent = [t for t in self._sent if t <= now]
                    self._key, self._until = key, now - LATE
                end = now + LOOKAHEAD
                for t, accent in window(src['tempo'], src['meter'], src['ref'], src['loop'], self._until, end):
                    if not any(abs(t - done) < SAME for done in self._sent):
                        self.emit(t, accent)
                self._until = end
                self._sent = [t for t in self._sent if t > now - 1.0]
            while self._queue and self._queue[0][0] <= now:
                _t, _n, accent, on = heapq.heappop(self._queue)
                self._midi(accent, on)
            wait = TICK if src is not None else None
            if self._queue:
                due = max(0.0, self._queue[0][0] - self._clock())
                wait = due if wait is None else min(wait, due)
            return wait

    def _run(self):
        try:
            while True:
                self._wake.clear()
                wait = self.step()
                if wait is None:
                    with self._lock:
                        if not self._wake.is_set() and not self._queue:
                            self._thread = None
                            return
                    continue
                self._wake.wait(wait)
        except Exception as e:
            print(f'[click] errore: {e}')
            with self._lock:
                self._thread = None
