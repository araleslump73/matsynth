#!/usr/bin/env python3
"""Confronto A/B riproducibile fra due kit di batteria (SF2 con preset 128/0), con FluidSynth.

    python3 tools/ab_drum_kits.py --a MatKit_Pearl.sf2 --b MatKit_DRS.sf2 --out /tmp/ab

Cosa fa
- Lo stesso pattern del batterista automatico (drummer.generate, seed fisso) suonato da entrambi i kit.
  Il kit con giri round-robin (drum_kits.KITS[..]['rr']) passa dal vero RoundRobin del router, con seed fisso.
- I livelli si pareggiano sul pattern intero (RMS) con un solo guadagno sul kit B: si ascolta il timbro, non il volume.
- Misure, tutte su rendering, niente a orecchio:
    1. Livello: RMS dei primi 150 ms di ogni pezzo a varie velocity (la stessa misura della calibrazione).
    2. Dinamica: centroide spettrale dei primi 100 ms al crescere della velocity (un colpo forte e' anche piu' brillante).
    3. Variazione: 12 colpi identici (stessa nota, stessa velocity). Senza giri suona sempre lo stesso campione
       (la differenza residua e' solo l'allineamento ai blocchi di FluidSynth); con i giri cambia registrazione:
       si misura la differenza media fra le bande di terzo d'ottava.
- Scrive in --out i wav (pattern e colpi ripetuti, kit A e B a livelli pareggiati) e report.md.

Non sostituisce l'ascolto: dice che il campione cambia davvero e di quanto, non se suona meglio."""

import argparse
import itertools
import os
import random
import shutil
import subprocess
import sys
import tempfile
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'home', 'matteo', 'matsynth_web'))

import drum_kits  # noqa: E402
import drummer  # noqa: E402
import make_avl_kits as K  # noqa: E402

RATE = 44100
TPQ = 480
SPACING = 2.0                                   # secondi fra due colpi delle misure (la coda del precedente non sporca la finestra)
LEVEL_S, CENTROID_S = 0.150, 0.100
START_S = 20 / 960.0                            # come render_levels: dopo il program change
VELOCITIES = (20, 40, 64, 90, 110, 127)
PIECES = {'cassa': 36, 'rullante': 38, 'hi-hat chiuso': 42, 'tom basso': 41, 'ride': 51}
ENERGY_EDGES = [0, 30, 60, 250, 2000, 8000]
SAME_HIT = {'cassa': (36, 100), 'rullante': (38, 100), 'hi-hat chiuso': (42, 80)}
REPEATS = 12
BANDS = [100 * 2 ** (i / 3) for i in range(21)]  # terzi d'ottava 100 Hz - 10 kHz
SETTINGS = {'style': 'rock', 'drummer': 'steady', 'complexity': 0.6, 'loudness': 0.65, 'fill': 0.4,
            'dynamics': 0.7, 'ghosts': 0.6, 'humanizer': 0.5, 'seed': 11}


def midi_bytes(events):
    """SMF formato 0 da [(tick, [status, nota, velocity])] sul canale 10, programma 0."""
    ev = bytearray(b'\x00\xc9\x00')
    last = 0
    for tick, (status, note, vel) in sorted(events, key=lambda e: e[0]):
        ev += K._vlq(tick - last) + bytes([status, note, vel])
        last = tick
    ev += K._vlq(TPQ) + b'\xff\x2f\x00'
    return (b'MThd' + (6).to_bytes(4, 'big') + (0).to_bytes(2, 'big') + (1).to_bytes(2, 'big') + TPQ.to_bytes(2, 'big')
            + b'MTrk' + len(ev + b'').to_bytes(4, 'big') + bytes(ev))


def render(sf2, events, workdir, fluidsynth='fluidsynth', bpm=120.0):
    """Mono float [-1, 1] del rendering. Riverbero e chorus spenti: il confronto e' sui campioni."""
    tempo = round(60e6 / bpm)
    head = b'\x00\xff\x51\x03' + tempo.to_bytes(3, 'big')
    data = midi_bytes(events)
    # il tempo va dentro la traccia: dopo l'intestazione MTrk
    pos = data.index(b'MTrk') + 8
    body = head + data[pos:]
    data = data[:data.index(b'MTrk') + 4] + len(body).to_bytes(4, 'big') + body
    mid, wav = os.path.join(workdir, 'ab.mid'), os.path.join(workdir, 'ab.wav')
    with open(mid, 'wb') as f:
        f.write(data)
    subprocess.run([fluidsynth, '-ni', '-q', '-R', '0', '-C', '0', '-g', '0.2', '-r', str(RATE),
                    '-o', 'synth.verbose=0', '-T', 'wav', '-F', wav, sf2, mid],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with wave.open(wav, 'rb') as w:
        ch = w.getnchannels()
        pcm = np.frombuffer(w.readframes(w.getnframes()), '<i2').astype(np.float32) / 32768
    return pcm.reshape(-1, ch).mean(axis=1)


def rr_for(sf2, seed):
    """RoundRobin del kit (None se il file non e' un kit con giri): lo stesso oggetto del router."""
    name = os.path.basename(sf2)
    for kit, d in drum_kits.KITS.items():
        if d['file'] == name and d.get('rr'):
            return drum_kits.RoundRobin(d['rr'], random.Random(seed))
    return None


def pattern_events(rr, bars, bpm):
    """[(tick, [status, nota, vel])] del batterista; con `rr` le note passano dai giri come nel router."""
    notes = drummer.generate(SETTINGS, 0, 4 * bars, 4, bpm, channel=9)
    out = []
    for beat, (status, note, vel) in notes:
        if rr is not None:
            note = rr.note_on(0, note) if status & 0xF0 == 0x90 and vel else rr.note_off(0, note)
        out.append((round(beat * TPQ), [status, note, vel]))
    return out


def hits_events(hits, rr, bpm):
    """Un colpo al secondo (+ note-off dopo 100 ms): [(nota, velocity)] -> eventi."""
    step = int(SPACING * bpm / 60 * TPQ)
    out = []
    for i, (note, vel) in enumerate(hits):
        sent = rr.note_on(0, note) if rr is not None else note
        out.append((i * step + 10, [0x99, sent, vel]))
        out.append((i * step + 10 + TPQ // 8, [0x89, rr.note_off(0, note) if rr is not None else note, 0]))
    return out


def window(pcm, i, seconds):
    a = int((i * SPACING + START_S) * RATE)
    return pcm[a:a + int(seconds * RATE)]


def level_db(seg):
    p = float(np.mean(seg.astype(np.float64) ** 2))
    return 10 * np.log10(p) if p > 0 else -200.0


def centroid(seg):
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    freq = np.fft.rfftfreq(len(seg), 1 / RATE)
    return float((spec * freq).sum() / max(spec.sum(), 1e-12))


def band_levels(seg):
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) ** 2
    freq = np.fft.rfftfreq(len(seg), 1 / RATE)
    out = []
    for lo, hi in zip(BANDS, BANDS[1:]):
        p = float(spec[(freq >= lo) & (freq < hi)].sum())
        out.append(10 * np.log10(p + 1e-12))
    return np.array(out)


def energy_split(pcm):
    """Quota di energia del pattern nelle fasce [0-30 Hz, 30-60, 60-250, 250-2k, 2k-8k, 8k+], in %, e fattore di cresta in dB."""
    spec = np.abs(np.fft.rfft(pcm.astype(np.float64))) ** 2
    freq = np.fft.rfftfreq(len(pcm), 1 / RATE)
    edges = ENERGY_EDGES + [RATE]
    parts = [100.0 * spec[(freq >= lo) & (freq < hi)].sum() / spec.sum() for lo, hi in zip(edges, edges[1:])]
    crest = 20 * np.log10(np.abs(pcm).max() / np.sqrt(np.mean(pcm.astype(np.float64) ** 2)))
    return parts, float(crest)


def variation(pcm, n):
    """(differenza media fra le bande in dB, deviazione del livello in dB) di n colpi uguali."""
    segs = [window(pcm, i, LEVEL_S) for i in range(n)]
    bands = [band_levels(s) for s in segs]
    diff = float(np.mean([np.mean(np.abs(bands[i] - bands[j])) for i, j in itertools.combinations(range(n), 2)]))
    return diff, float(np.std([level_db(s) for s in segs]))


def measure(sf2, workdir, fluidsynth, seed):
    """{'level': {(pezzo, vel): dB}, 'centroid': {...}, 'variation': {pezzo: (...)}, 'wavs': {...}}"""
    bpm = 120.0
    rr = rr_for(sf2, seed)
    order = [(p, v) for v in VELOCITIES for p in PIECES]           # per velocity crescente: dopo un colpo forte non ne segue uno piano
    sweep = [(PIECES[p], v) for p, v in order for _ in range(3)]
    pcm = render(sf2, hits_events(sweep, rr, bpm), workdir, fluidsynth, bpm)
    level, cent = {}, {}
    for idx, (p, v) in enumerate(order):
        wins = [window(pcm, idx * 3 + r, LEVEL_S) for r in range(3)]
        level[(p, v)] = level_db(np.concatenate(wins))
        cent[(p, v)] = float(np.mean([centroid(window(pcm, idx * 3 + r, CENTROID_S)) for r in range(3)]))
    var, wavs = {}, {}
    for piece, (note, vel) in SAME_HIT.items():
        rr = rr_for(sf2, seed)
        pcm_same = render(sf2, hits_events([(note, vel)] * REPEATS, rr, bpm), workdir, fluidsynth, bpm)
        var[piece] = variation(pcm_same, REPEATS)
        wavs[f'colpi_uguali_{piece.replace(" ", "_")}'] = pcm_same
    rr = rr_for(sf2, seed)
    wavs['pattern'] = render(sf2, pattern_events(rr, 8, 112.0), workdir, fluidsynth, 112.0)
    return {'level': level, 'centroid': cent, 'variation': var, 'wavs': wavs}


def write_wav(path, x):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.round(np.clip(x, -1, 1) * 32767).astype('<i2').tobytes())


def samples_per_note(sf2):
    """{nota: campioni distinti} nel preset 128/0 (con i giri: la nota piu' i suoi alias)."""
    font = K.SoundFont(sf2)
    _n, zones = font.preset(128, 0)
    per_key = {}
    for pz in K.split_global(zones, K.G_INSTRUMENT)[1]:
        lo, hi = pz.key_range()
        _i, izones = font.instruments[pz.gens[K.G_INSTRUMENT]]
        sids = {z.gens[K.G_SAMPLE_ID] for z in izones if K.G_SAMPLE_ID in z.gens}
        for key in range(lo, hi + 1):
            per_key.setdefault(key, set()).update(sids)
    kit = next((d for d in drum_kits.KITS.values() if d['file'] == os.path.basename(sf2)), {})
    out = {}
    for note, sids in per_key.items():
        pool = (kit.get('rr') or {}).get(note, (note,))
        out[note] = len(set().union(*(per_key.get(k, set()) for k in pool)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--a', required=True, help='kit di riferimento (es. MatKit_Pearl.sf2)')
    ap.add_argument('--b', required=True, help='kit nuovo (es. MatKit_DRS.sf2)')
    ap.add_argument('--out', required=True)
    ap.add_argument('--seed', type=int, default=5, help='seed dei giri round-robin')
    ap.add_argument('--fluidsynth', default='fluidsynth')
    a = ap.parse_args(argv)
    if not shutil.which(a.fluidsynth):
        ap.error('serve fluidsynth')
    os.makedirs(a.out, exist_ok=True)
    work = tempfile.mkdtemp()
    try:
        ra, rb = (measure(p, work, a.fluidsynth, a.seed) for p in (a.a, a.b))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    name_a, name_b = (os.path.splitext(os.path.basename(p))[0] for p in (a.a, a.b))

    rms_a, rms_b = (level_db(r['wavs']['pattern']) for r in (ra, rb))
    gain_db = rms_a - rms_b
    gain = 10 ** (gain_db / 20)
    peak = max(np.abs(ra['wavs']['pattern']).max(), np.abs(rb['wavs']['pattern']).max() * gain)
    scale = 0.9 / peak                                 # stesso scalamento per A e B: i wav si ascoltano a un volume comodo
    for key in ra['wavs']:
        write_wav(os.path.join(a.out, f'{key}_A.wav'), ra['wavs'][key] * scale)
        write_wav(os.path.join(a.out, f'{key}_B.wav'), rb['wavs'][key] * gain * scale)

    lines = [f'# A/B: A = {name_a}, B = {name_b}', '',
             f'Pattern: drummer.generate({SETTINGS}), 8 battute a 112 BPM. Giri B: seed {a.seed}.', '',
             '## Livello', '',
             f'RMS del pattern intero: A {rms_a:.1f} dB, B {rms_b:.1f} dB prima del pareggio; ai wav `_B` e\' applicato '
             f'{gain_db:+.2f} dB (poi A e B hanno lo stesso scalamento).', '',
             'Livello dei primi 150 ms per pezzo e velocity (dB, kit come sono, senza pareggio):', '',
             '| pezzo | vel | A | B | B-A |', '|---|---:|---:|---:|---:|']
    diffs = []
    for key in sorted(ra['level'], key=lambda k: (list(PIECES).index(k[0]), k[1])):
        d = rb['level'][key] - ra['level'][key]
        diffs.append(d)
        lines.append(f'| {key[0]} | {key[1]} | {ra["level"][key]:.1f} | {rb["level"][key]:.1f} | {d:+.1f} |')
    lines += ['', f'Differenza media B-A {np.mean(diffs):+.1f} dB, scarto massimo {max(map(abs, diffs)):.1f} dB, '
              f'deviazione {np.std(diffs):.1f} dB.', '',
              '## Distribuzione dell\'energia del pattern (% per fascia) e fattore di cresta', '',
              'Una quota alta sotto i 30 Hz e\' continua o deriva: sprecherebbe margine e farebbe lavorare male gli altoparlanti piccoli.', '',
              '| kit | <30 Hz | 30-60 | 60-250 | 250-2k | 2k-8k | >8k | cresta dB |', '|---|---:|---:|---:|---:|---:|---:|---:|']
    for tag, name, r in (('A', name_a, ra), ('B', name_b, rb)):
        parts, crest = energy_split(r['wavs']['pattern'])
        lines.append(f'| {tag} {name} | ' + ' | '.join(f'{x:.1f}' for x in parts) + f' | {crest:.1f} |')
    lines += ['',
              '## Dinamica timbrica (centroide spettrale dei primi 100 ms, Hz)', '',
              '| pezzo | kit | ' + ' | '.join(f'v{v}' for v in VELOCITIES) + ' |', '|---|---|' + '---:|' * len(VELOCITIES)]
    for p in PIECES:
        for tag, r in (('A', ra), ('B', rb)):
            lines.append(f'| {p} | {tag} | ' + ' | '.join(f'{r["centroid"][(p, v)]:.0f}' for v in VELOCITIES) + ' |')
    lines += ['', '## Variazione fra colpi identici', '',
              f'{REPEATS} colpi con stessa nota e stessa velocity; "bande" = differenza media fra i livelli per terzo '
              'd\'ottava (100 Hz-10 kHz) fra due colpi, "livello" = deviazione standard del livello dei colpi.', '',
              '| pezzo | A bande dB | A livello dB | B bande dB | B livello dB |', '|---|---:|---:|---:|---:|']
    for p in SAME_HIT:
        va, vb = ra['variation'][p], rb['variation'][p]
        lines.append(f'| {p} | {va[0]:.2f} | {va[1]:.2f} | {vb[0]:.2f} | {vb[1]:.2f} |')
    sa, sb = samples_per_note(a.a), samples_per_note(a.b)
    lines += ['', '## Campioni distinti per nota (tutte le velocity, giri compresi)', '',
              '| nota | A | B |', '|---|---:|---:|']
    for label, note in (('cassa 36', 36), ('rullante 38', 38), ('hi-hat chiuso 42', 42), ('hi-hat aperto 46', 46),
                        ('tom basso 41', 41), ('ride 51', 51), ('crash 49', 49)):
        lines.append(f'| {label} | {sa.get(note, 0)} | {sb.get(note, 0)} |')
    report = '\n'.join(lines) + '\n'
    with open(os.path.join(a.out, 'report.md'), 'w', encoding='utf-8') as f:
        f.write(report)
    print(report)


if __name__ == '__main__':
    main()
