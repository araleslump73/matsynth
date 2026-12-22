"""Quanto la band dal vivo segue la forza con cui suono: pianissimo, medio, fortissimo, e i cambi improvvisi.

Suona accordi e melodia finti (8 battute per livello, in tempo reale con invio finto) e stampa la velocity media di
ogni parte per livello, piu' quante battute servono perche' arrivi (la forza della prima meta' battuta dopo il cambio).
Uso: python3 tools/band_dynamics.py [--style rock] [--listen 0.5] [--instrument pad|piano] [--bpm 200] [--json F]"""
import argparse
import json
import math
import os
import random
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'home', 'matteo', 'matsynth_web'))
import mido  # noqa: E402

import band_player  # noqa: E402

CHORDS = ((45, 60, 64, 69), (41, 60, 65, 69), (48, 60, 64, 67), (43, 59, 62, 67))
LEVELS = (('mf', 70), ('pp', 38), ('ff', 108), ('pp', 38), ('mf', 70))
PARTS = {9: 'batteria', 1: 'basso', 2: 'strumento', 3: 'risposta'}


def run(style='rock', listen=0.5, instrument='pad', bpm=200.0, bars=8, bass='phrase', drum_mode='follow', human=False):
    rnd = random.Random(5)
    sent = []
    expr = [127]

    def send(track, msg):
        if track == 2 and msg.type == 'control_change' and msg.control == 11:
            expr[0] = msg.value
        if msg.type == 'note_on' and msg.velocity:
            sent.append((time.monotonic(), track, msg.note, msg.velocity * (expr[0] / 127.0 if track == 2 else 1.0)))
    bp = band_player.BandPlayer(send)
    bp.configure(bpm=bpm, drum_settings={'style': style, 'complexity': 0.6}, listen=listen, bass_style=bass,
                 instrument=instrument, answer=True, answer_mode='free', answer_every=1, drum_mode=drum_mode)
    bp.start()
    q = 60.0 / bpm
    t0 = time.monotonic() + 0.1
    on = lambda n, v: bp.on_input(mido.Message('note_on', note=n, velocity=v))       # noqa: E731
    off = lambda n: bp.on_input(mido.Message('note_off', note=n))                     # noqa: E731
    for b in range(bars * len(LEVELS)):
        vel, ch = (rnd.randint(52, 92) if human else LEVELS[b // bars][1]), CHORDS[b % 4]
        for beat in range(4):
            time.sleep(max(0.0, t0 + (b * 4 + beat) * q - time.monotonic()))
            if beat in (0, 2):
                for n in ch:
                    on(n, vel)
            else:
                on(72 + beat, vel)
                time.sleep(q * 0.4)
                off(72 + beat)
            if beat in (1, 3):
                for n in ch:
                    off(n)
    time.sleep(0.05)
    anchor = bp.anchor
    bp.stop()
    if human:                                    # quanto va su e giu' il livello (dB) da una battuta all'altra
        res = {}
        for tr, name in PARTS.items():
            lv = []
            for b in range(4, bars * len(LEVELS)):
                v = [x for t, k, n, x in sent if k == tr and b <= (t - anchor) / q / 4 < b + 1 and not (tr == 9 and x < 30)]
                if v:
                    lv.append(20 * math.log10(sum(x ** 4 for x in v) / len(v)) / 2)      # ampiezza ~ velocity^2
            res[name] = (round(statistics.pstdev(lv), 1), round(max(lv) - min(lv), 1)) if len(lv) > 1 else None
        return res
    out = {}
    for tr, name in PARTS.items():
        rows = []
        for i, (lab, _v) in enumerate(LEVELS):
            seg = [(((t - anchor) / q / 4) - i * bars, v) for t, k, n, v in sent if k == tr
                   and i * bars <= (t - anchor) / q / 4 < (i + 1) * bars and not (tr == 9 and v < 30 and _v > 60)]
            mean = lambda a, z: (lambda x: round(statistics.mean(x)) if x else None)([v for b, v in seg if a <= b < z])  # noqa: E731
            rows.append({'livello': lab, 'prima mezza': mean(0, .5), 'battuta 1': mean(0, 1), '3-8': mean(2, bars),
                         'colpi': len(seg)})
        out[name] = rows
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--style', default='rock')
    ap.add_argument('--listen', type=float, default=0.5)
    ap.add_argument('--instrument', default='pad')
    ap.add_argument('--bpm', type=float, default=200.0)
    ap.add_argument('--json')
    ap.add_argument('--umano', action='store_true', help='suonato normale (forza 52-92 a caso): oscillazione in dB')
    a = ap.parse_args()
    r = run(a.style, a.listen, a.instrument, a.bpm, human=a.umano)
    if a.umano:
        print(f'{a.style}, ascolto {a.listen}, suonato normale: (scarto tipico, dal minimo al massimo) in dB', r)
        sys.exit()
    print(f'{a.style}, ascolto {a.listen}: velocity media (prima mezza battuta / prima battuta / battute 3-8) per livello')
    for name, rows in r.items():
        print(f'{name:10}', '  '.join(f"{x['livello']} {x['prima mezza']}/{x['battuta 1']}/{x['3-8']}" for x in rows))
    if a.json:
        json.dump(r, open(a.json, 'w'))
