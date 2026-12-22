"""Prova della band dal vivo con accordi "umani" finti (fase A del piano "Band dal vivo").

Usata da tools/band_bench.py (fuori dall'app) e da /api/band/bench (dentro l'app, per misurare la band mentre
Flask, router e meter si contendono Python). Gli invii sono finti: registra l'istante, non suona niente.
"""

import gc
import random
import threading
import time

import mido

import band_player as bp_mod


# ── 2. band che suona su accordi finti ───────────────────────────────
# (note, basso atteso come classe): rivolti, settime, sus
PROGRESSION = [
    ((48, 52, 55), 0), ((45, 48, 52), 9), ((41, 45, 48), 5), ((43, 47, 50), 7),            # C Am F G
    ((40, 48, 55), 4), ((45, 48, 52, 55), 9), ((50, 53, 57, 60), 2), ((43, 47, 50, 53), 7),  # C/E Am7 Dm7 G7
    ((41, 45, 48, 52), 5), ((40, 44, 47), 4), ((45, 48, 52), 9), ((43, 48, 50), 7),        # Fmaj7 E Am Gsus4
    ((38, 45, 50, 54), 2), ((43, 47, 50), 7), ((48, 52, 55, 58), 0), ((41, 45, 48), 5),    # D G C7 F
]


def feeder(bp, mido, seconds, beats_per_chord, rng, stop, expect):
    """Suona come una persona: accordo a cavallo del movimento, legato o staccato, melodia sopra."""
    on = lambda n, v: bp.on_input(mido.Message('note_on', note=n, velocity=v))   # noqa: E731
    off = lambda n: bp.on_input(mido.Message('note_off', note=n))                 # noqa: E731
    first = PROGRESSION[0][0]
    for n in first:
        on(n, 90)
    while bp.anchor is None and not stop.is_set():
        time.sleep(0.005)
    anchor, q = bp.anchor, bp.q
    held = list(first)
    expect.append((0, PROGRESSION[0][1]))
    k = 1
    end = time.monotonic() + seconds
    while time.monotonic() < end and not stop.is_set():
        beat = k * beats_per_chord
        notes, bass = PROGRESSION[k % len(PROGRESSION)]
        # melodia sopra, fra un accordo e l'altro
        t_beat = anchor + beat * q
        m_at = t_beat - beats_per_chord * q + 0.6 * q
        # un accordo ogni tre senza melodia: la pausa lascia rispondere la band (e si misura anche l'invio)
        while m_at < t_beat - 0.25 * q and k % 3 != 0:
            time.sleep(max(0.0, m_at - time.monotonic()))
            m = 72 + rng.choice((0, 2, 4, 5, 7, 9, 11, 12))
            on(m, rng.randint(60, 110))
            time.sleep(rng.uniform(0.08, 0.2))
            off(m)
            m_at += rng.choice((0.5, 1.0)) * q
        # l'accordo: da 60 ms prima a 90 ms dopo il movimento
        dt = max(-0.06, min(0.09, rng.gauss(0.01, 0.035)))
        time.sleep(max(0.0, t_beat + dt - time.monotonic()))
        legato = rng.random() < 0.5
        if not legato:
            for n in held:
                off(n)
        for n in notes:
            on(n, rng.randint(70, 105))
            time.sleep(rng.uniform(0.0, 0.012))
        if legato:
            time.sleep(rng.uniform(0.02, 0.08))
            for n in held:
                if n not in notes:
                    off(n)
        held = list(notes)
        expect.append((beat, bass))
        k += 1
    for n in held:
        off(n)


def bass_accuracy(bass_log, anchor, q, expect, beats_per_chord, late_s):
    """% dei movimenti in cui il basso suona la nota giusta (entro `late_s` dal movimento).

    Con gli stili il basso non suona sempre la fondamentale (quinte, passaggi, note fantasma): si misurano solo i
    movimenti il cui evento pianificato ha il ruolo 'root' (la nota decisa all'invio, piu' le correzioni per
    l'accordo in ritardo), che e' dove "la nota giusta" e' la fondamentale/il basso dell'accordo. `bass_log` =
    BandPlayer.bass_log: (istante, ruolo, nota)."""
    log = list(bass_log)
    if not log or not expect:
        return None, 0
    good = total = 0
    for i, (beat, pc) in enumerate(expect):
        last = expect[i + 1][0] if i + 1 < len(expect) else beat + beats_per_chord
        for b in range(beat, last):
            t0 = anchor + b * q
            # il ruolo del movimento: l'evento piu' vicino al movimento (entro 80 ms prima .. 90 ms dopo)
            ev = [e for e in log if t0 - 0.08 <= e[0] <= t0 + 0.09]
            if not ev or ev[0][1] != 'root':
                continue
            at = t0 + late_s
            upto = [e for e in log if e[0] <= at]
            if not upto:
                continue
            total += 1
            good += upto[-1][2] % 12 == pc
    return (100.0 * good / total if total else None), total


def run_band(seconds, bpm, style, gil_load=False, bass_style='root5', instrument='pad', answer=True):
    sent = []
    lock = threading.Lock()

    def send(track, msg):
        with lock:
            sent.append((time.monotonic(), track, msg.type == 'note_on' and msg.velocity > 0,
                         getattr(msg, 'note', -1)))

    stop = threading.Event()
    busy = None
    if gil_load:
        def spin():
            x = 0
            while not stop.is_set():
                for i in range(20000):
                    x += i * i
        busy = threading.Thread(target=spin, daemon=True)
        busy.start()

    gc_log = []
    gc_t = [0.0]

    def on_gc(phase, info):
        if phase == 'start':
            gc_t[0] = time.perf_counter()
        else:
            gc_log.append((info.get('generation'), (time.perf_counter() - gc_t[0]) * 1000.0, time.monotonic()))
    gc.callbacks.append(on_gc)
    bp = bp_mod.BandPlayer(send)
    # caso pieno: basso con stile (parte 1), pad (parte 2), risposta alle frasi (parte 3)
    bp.configure(bpm=bpm, drum_track=9, bass_track=1, drum_settings={'style': style, 'complexity': 0.6},
                 bass_style=bass_style, instrument=instrument, inst_track=2, answer=answer, answer_copy=0.5,
                 answer_track=3)
    rng = random.Random(7)
    expect = []
    cpu0, wall0 = time.process_time(), time.monotonic()
    bp.start()
    fd = threading.Thread(target=feeder, args=(bp, mido, seconds, 4, rng, stop, expect), daemon=True)
    fd.start()
    fd.join(seconds + 30)
    st = bp.stats()
    anchor, q = bp.anchor, bp.q
    bp.stop()
    stop.set()
    cpu = (time.process_time() - cpu0) / (time.monotonic() - wall0) * 100.0
    gc.callbacks.remove(on_gc)
    j = [x * 1000.0 for x in bp.jitter]
    st['over_3ms'] = sum(1 for x in j if abs(x) > 3)
    st['over_8ms'] = sum(1 for x in j if abs(x) > 8)
    st['gc'] = {'n': len(gc_log), 'max_ms': round(max((g[1] for g in gc_log), default=0), 2),
                'gen2': sum(1 for g in gc_log if g[0] == 2),
                'top': [(g[0], round(g[1], 1)) for g in sorted(gc_log, key=lambda g: -g[1])[:5]],
                'enabled_after': gc.isenabled()}
    j_t = sorted(((abs(x), i) for i, x in enumerate(bp.jitter)), reverse=True)[:5]
    st['worst_ms'] = [round(v * 1000.0, 1) for v, _ in j_t]
    acc, n = bass_accuracy(bp.bass_log, anchor, q, expect[:-1], 4, 0.15)   # l'ultimo accordo cade sullo stop: fuori
    st['cpu_pct'] = None if gil_load else round(cpu, 2)
    st['accuracy_pct'] = None if acc is None else round(acc, 1)
    st['beats_checked'] = n
    st['sent_by_part'] = {tr: sum(1 for x in sent if x[1] == tr and x[2]) for tr in (9, 1, 2, 3)}
    return st
