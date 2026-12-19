#!/usr/bin/env python3
"""Misura i preset di Matdrum fuori dal Pi: rende il groove di prova del daemon offline con ogni preset (kit intero e
ogni pezzo in solo) e stampa loudness (BS.1770, gated no), fattore di cresta e ripartizione in bande.

  g++ -O2 -DMATDRUM_OFFLINE -I home/matteo/mateq home/matteo/matdrum/matdrumd.cpp fx.o -o mdoff
  python3 tools/matdrum_render.py --bin ./mdoff --kit KIT_DIR [--presets naturale,rock] [--json valori.json] [--wav DIR]

--json: file con {"name": ..., "values": {...}} (es. un preset utente letto da /api/matdrum) da misurare insieme.
I numeri sono relativi: servono a confrontare i preset con Naturale (livello per pezzo, tono), non sostituiscono
l'orecchio.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import wave

import numpy as np
from scipy.signal import lfilter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import drum_eq  # noqa: E402
import matdrum_link  # noqa: E402
import matdrum_params  # noqa: E402

GROOVE_S = 8.4      # il groove dura 16 battiti a 120 BPM; dopo c'e' la raffica di prova (esclusa)
BANDS = ((20, 100, 'sub'), (100, 300, 'corpo'), (300, 800, 'scatola'), (800, 3000, 'attacco'),
         (3000, 8000, 'presenza'), (8000, 20000, 'aria'))


def k_weight(x, sr=48000):
    """Filtri K di BS.1770 (coefficienti a 48 kHz)."""
    assert sr == 48000
    b1, a1 = [1.53512485958697, -2.69169618940638, 1.19839281085285], [1.0, -1.69065929318241, 0.73248077421585]
    b2, a2 = [1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621]
    return lfilter(b2, a2, lfilter(b1, a1, x, axis=0), axis=0)


def lufs(st):
    k = k_weight(st)
    ms = np.mean(k ** 2, axis=0).sum()
    return -0.691 + 10 * np.log10(ms + 1e-20)


def bands(st, sr=48000):
    m = st.mean(axis=1)
    spec = np.abs(np.fft.rfft(m * np.hanning(len(m)))) ** 2
    f = np.fft.rfftfreq(len(m), 1 / sr)
    tot = spec[(f >= 20)].sum() + 1e-20
    return {name: 10 * np.log10(spec[(f >= lo) & (f < hi)].sum() / tot + 1e-20) for lo, hi, name in BANDS}


def render(binary, kit, lines, wav_out=None):
    with tempfile.TemporaryDirectory() as d:
        pf, wf = os.path.join(d, 'p.syx'), wav_out or os.path.join(d, 'o.wav')
        with open(pf, 'w') as f:
            f.write('\n'.join(lines) + '\n')
        r = subprocess.run([binary, kit, wf, '48000', pf], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(r.stderr + r.stdout)
        with wave.open(wf) as w:
            a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, 2) / 32768.0
    return a[:int(GROOVE_S * 48000)]


def sysex_lines(values):
    return [' '.join('%02X' % b for b in data) for kind, data in matdrum_link.all_messages(values) if kind == 'sysex']


def solo_line(piece):
    i = drum_eq.PIECES.index(piece)
    return '7D 4D 44 03 %02X 04 7F 7F' % i


def measure(binary, kit, values, wav_dir=None, tag='x'):
    base = sysex_lines(values)
    full = render(binary, kit, base, wav_dir and os.path.join(wav_dir, tag + '.wav'))
    out = {'kit': (lufs(full), 20 * np.log10(np.abs(full).max() + 1e-12) - lufs(full), bands(full))}
    for p in drum_eq.PIECES[:5]:
        a = render(binary, kit, base + [solo_line(p)])
        out[p] = (lufs(a), 20 * np.log10(np.abs(a).max() + 1e-12) - lufs(a), bands(a))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--bin', required=True)
    ap.add_argument('--kit', required=True)
    ap.add_argument('--presets', default=','.join(p['id'] for p in matdrum_params.PRESETS))
    ap.add_argument('--json', action='append', default=[])
    ap.add_argument('--wav')
    a = ap.parse_args()
    todo = [(pid, matdrum_params.preset(pid)['values']) for pid in a.presets.split(',') if pid]
    for j in a.json:
        with open(j) as f:
            d = json.load(f)
        todo.append((d.get('name', j), matdrum_params.normalize(d['values'])))
    ref = None
    for name, values in todo:
        values = dict(values, mode=values.get('mode', 'live'), kit=values.get('kit', 0))
        m = measure(a.bin, a.kit, values, a.wav, name)
        ref = ref or m
        print(f'== {name}')
        for part, (l, crest, b) in m.items():
            d = l - ref[part][0]
            print(f'  {part:8s} {l:6.1f} LUFS ({d:+5.1f})  cresta {crest:4.1f} dB  ' +
                  ' '.join(f'{k} {v:5.1f}' for k, v in b.items()))


if __name__ == '__main__':
    main()
