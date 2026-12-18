#!/usr/bin/env python3
"""Sorgenti di prova per il banco di taratura degli effetti (tools/fxtune.py).

    python3 tools/fxtune_sources.py --out DIR [--guitar-test BIN]

Scrive in DIR WAV mono 48 kHz float32:
  DI di chitarra (picco a -6 dBFS): di_single (E2..E5), di_strum (E A D G), di_power (power chord bassi),
  di_palm (ottavi smorzati), di_lead (fino a E6 = 1318 Hz).
  Tecnici: sweep (log 20-20k, 10 s, -12 dBFS), sine1318 e sine220 (-6 dBFS), noise (bianco, -20 dBFS RMS),
  impulse, decay (sinusoide 220 Hz con tau = 1 s), silence (fruscio a -70 dBFS RMS).
Le DI usano il sintetizzatore del progetto offline (guitard.cpp con -DGUITAR_OFFLINE, modo `note`): ogni nota e' un
processo che dura pochi ms, poi le note si sommano a mano. Se il binario non si compila, ripiega su Karplus-Strong
(con --ks lo si forza) e lo dichiara su stdout.
"""
import argparse
import os
import subprocess
import sys
import tempfile

import numpy as np
from scipy.io import wavfile

SR = 48000
HERE = os.path.dirname(os.path.abspath(__file__))
GUITARD = os.path.join(HERE, '..', 'home', 'matteo', 'guitar', 'guitard.cpp')


def db(x):
    return 10 ** (x / 20)


def save(path, x):
    wavfile.write(path, SR, x.astype(np.float32))


def peak_norm(x, dbfs=-6.0):
    return x * (db(dbfs) / max(np.max(np.abs(x)), 1e-9))


# ---- sintesi delle note ------------------------------------------------------------------------------------
class Offline:
    name = 'guitard offline (classical)'

    def __init__(self, binary, work):
        self.bin, self.work, self.cache = binary, work, {}

    def note(self, midi, vel, hold):
        k = (midi, vel, round(hold, 3))
        if k not in self.cache:
            p = os.path.join(self.work, 'n%d_%d_%d.wav' % (midi, vel, int(hold * 1000)))
            subprocess.run([self.bin, 'note', 'classical', p, str(midi), str(vel), '%.3f' % hold], check=True,
                           stdout=subprocess.DEVNULL)
            sr, x = wavfile.read(p)
            self.cache[k] = x.astype(np.float32) / 32768.0
        return self.cache[k]


class KarplusStrong:
    name = 'Karplus-Strong (ripiego)'

    def __init__(self):
        self.cache = {}

    def note(self, midi, vel, hold):
        k = (midi, vel, round(hold, 3))
        if k in self.cache:
            return self.cache[k]
        rng = np.random.default_rng(midi * 131 + vel)
        f0 = 440 * 2 ** ((midi - 69) / 12)
        n = int((hold + 0.5) * SR)
        N = int(SR / f0 - 0.5)
        frac = SR / f0 - 0.5 - N
        buf = rng.uniform(-1, 1, N + 1)
        buf = np.convolve(buf, np.ones(3) / 3, 'same') * (vel / 127)      # plettro: attacco smussato
        out = np.zeros(n)
        a = (1 - frac) / (1 + frac)
        y1 = 0.0
        decay = 0.9965 - 0.0005 * (midi - 40) / 40
        i = 0
        ring = list(buf[:N])
        prev = 0.0
        ap = 0.0
        for t in range(n):
            v = ring[i]
            nxt = ring[(i + 1) % N]
            s = decay * 0.5 * (v + nxt)
            ap_out = a * (s - ap) + prev
            prev, ap = s, ap_out
            ring[i] = ap_out
            out[t] = v
            i = (i + 1) % N
        env = np.ones(n)
        r = int(0.5 * SR)
        env[int(hold * SR):] = np.linspace(1, 0, n - int(hold * SR)) ** 2 if n > int(hold * SR) else 1
        out *= env
        body = np.zeros(int(0.03 * SR)); body[0] = 1
        for fc, g in ((110, .5), (220, .35)):
            t = np.arange(len(body)) / SR
            body += g * np.sin(2 * np.pi * fc * t) * np.exp(-t * 120) * 0.2
        out = np.convolve(out, body)[:n]
        self.cache[k] = out.astype(np.float32)
        return self.cache[k]


def place(mix, x, t0):
    i = int(t0 * SR)
    j = min(len(mix), i + len(x))
    if j > i:
        mix[i:j] += x[:j - i]


def build_di(syn):
    out = {}
    # E2 A2 D3 G3 B3 E4 E5, una ogni 2,5 s
    notes = (40, 45, 50, 55, 59, 64, 76)
    m = np.zeros(int((len(notes) * 2.5 + 1) * SR), np.float32)
    for k, n in enumerate(notes):
        place(m, syn.note(n, 100, 2.0), 0.2 + 2.5 * k)
    out['di_single'] = m
    # E A D G aperti: 6 corde con sfasamento di 14 ms, giu', 2 s l'uno
    chords = [(40, 47, 52, 56, 59, 64), (45, 52, 57, 61, 64), (50, 57, 62, 66), (43, 47, 50, 55, 59, 67)]
    m = np.zeros(int((len(chords) * 2.5 + 1) * SR), np.float32)
    for c, ch in enumerate(chords):
        for s, n in enumerate(ch):
            place(m, syn.note(n, 105 - 4 * s, 2.2), 0.2 + 2.5 * c + 0.014 * s)
    out['di_strum'] = m
    # power chord: fondamentale, quinta, ottava su 4 accordi, 8 ottavi a 100 bpm (0,3 s)
    roots = [40, 45, 43, 38]
    m = np.zeros(int((len(roots) * 2.4 + 1.5) * SR), np.float32)
    for c, r in enumerate(roots):
        for k, n in enumerate((r, r + 7, r + 12)):
            place(m, syn.note(n, 110, 1.0), 0.2 + 2.4 * c + 0.008 * k)
            place(m, syn.note(n, 110, 0.9), 0.2 + 2.4 * c + 1.2 + 0.008 * k)
    out['di_power'] = m
    # palm mute: E2 in ottavi a 120 bpm, nota corta (smorzata) con qualche cambio
    seq = [40] * 6 + [43, 45] + [40] * 6 + [47, 45]
    m = np.zeros(int((len(seq) * 0.25 + 1.5) * SR), np.float32)
    for k, n in enumerate(seq):
        place(m, syn.note(n, 110 if k % 2 == 0 else 95, 0.11), 0.2 + 0.25 * k)
    out['di_palm'] = m
    # lead: pentatonica minore di E, sale fino a E6 (MIDI 88 = 1318 Hz)
    seq = [(64, .3), (67, .3), (69, .3), (71, .3), (74, .3), (76, .3), (79, .3), (81, .3), (83, .3), (86, .3),
           (88, 1.6), (86, .3), (83, .3), (79, .3), (76, 1.0)]
    total = sum(d for _, d in seq)
    m = np.zeros(int((total + 2) * SR), np.float32)
    t = 0.2
    for n, d in seq:
        place(m, syn.note(n, 100, d * 0.95), t)
        t += d
    out['di_lead'] = m
    return {k: peak_norm(v) for k, v in out.items()}


def build_tech():
    out = {}
    t = np.arange(int(10 * SR)) / SR
    f0, f1, T = 20.0, 20000.0, 10.0
    k = np.log(f1 / f0)
    sw = np.sin(2 * np.pi * f0 * T / k * (np.exp(t / T * k) - 1))
    fade = int(0.01 * SR)
    sw[:fade] *= np.linspace(0, 1, fade); sw[-fade:] *= np.linspace(1, 0, fade)
    out['sweep'] = db(-12) * sw
    for f in (1318, 220):
        t = np.arange(int(4 * SR)) / SR
        s = np.sin(2 * np.pi * f * t)
        s[:fade] *= np.linspace(0, 1, fade)
        out['sine%d' % f] = db(-6) * s
    rng = np.random.default_rng(1)
    out['noise'] = db(-20) * rng.standard_normal(4 * SR)            # RMS -20 dBFS
    imp = np.zeros(2 * SR); imp[SR // 2] = 0.5
    out['impulse'] = imp
    t = np.arange(int(6 * SR)) / SR
    d = np.sin(2 * np.pi * 220 * t) * np.exp(-t / 1.0) * db(-6)
    out['decay'] = np.concatenate([np.zeros(int(0.3 * SR)), d])
    out['silence'] = db(-70) * rng.standard_normal(4 * SR)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--guitar-test', help='binario guitard -DGUITAR_OFFLINE (se manca lo compila in OUT/_guitar_test)')
    ap.add_argument('--ks', action='store_true', help='forza Karplus-Strong')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    syn = None
    if not a.ks:
        binary = a.guitar_test or os.path.join(a.out, '_guitar_test')
        if not os.path.exists(binary):
            r = subprocess.run(['g++', '-O2', '-DGUITAR_OFFLINE', GUITARD, '-o', binary], capture_output=True, text=True)
            if r.returncode:
                print('compilazione guitard fallita, ripiego su Karplus-Strong:\n' + r.stderr[-500:])
        if os.path.exists(binary):
            work = os.path.join(a.out, '_notes'); os.makedirs(work, exist_ok=True)
            syn = Offline(binary, work)
    if syn is None:
        syn = KarplusStrong()
    print('sorgente chitarra:', syn.name)
    for name, x in {**build_di(syn), **build_tech()}.items():
        save(os.path.join(a.out, name + '.wav'), x)
        print('%-12s %6.2f s  picco %6.1f dBFS' % (name, len(x) / SR, 20 * np.log10(max(np.max(np.abs(x)), 1e-9))))


if __name__ == '__main__':
    main()
