"""Confronto nota per nota fra la classica di guitard e i campioni veri Meta Nylon (CC0), solo sul PC.

    python3 tools/guitar_meta_compare.py --guitar-test BINARIO --meta CARTELLA_META_NYLON --out CARTELLA [--tag prima]
        [--tune "indice=valore,..."] [--layers 0,1,2] [--vels 30,64,110] [--notes 40,45,...]

Per ogni nota campionata (E2-B5, una corda per nota, prima posizione) e per ogni strato (Vel01Finger, Vel02Pick, Vel03Pick) rende
la stessa nota con guitard (CC82 = tocco dello strato, velocity dentro la fascia dello strato) e la misura con le stesse funzioni di
tools/guitar_compare.py (attacco allineato, volume normalizzato sui primi 300 ms):
  decadimento delle parziali 1-6 (dB/s), centroide a 0,05/0,5/1/2 s, spettro dei primi 30 ms (attacco), spettro del primo secondo
  80 Hz-1 kHz (cassa), livello (RMS dei primi 300 ms, col guadagno-velocity dei campioni Meta), inarmonicita'.
Uscita: tabella per nota (scarti ours/meta) e riepilogo per strato e per corda, JSON con tutto, PNG degli scarti.
"""

import argparse
import json
import os
import re
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guitar_compare as gc   # noqa: E402

SR = gc.SR
NAMES = {'C': 0, 'Cs': 1, 'D': 2, 'Ds': 3, 'E': 4, 'F': 5, 'Fs': 6, 'G': 7, 'Gs': 8, 'A': 9, 'As': 10, 'B': 11}
LAYERS = ('Vel01Finger', 'Vel02Pick', 'Vel03Pick')
CC82 = (20, 64, 110)
VELS = (30, 64, 110)
SPLITS = (42, 85)


def meta_gain(vel):
    return 0.4 + 0.6 * (vel / 127.0) ** 2   # amp_veltrack=60 della .sfz nylon


def meta_files(folder):
    out = {}   # nota -> {strato: file}
    for fn in os.listdir(folder):
        m = re.match(r'INSGuitarNylon_String\w+?_(Vel0\d)\w*?_([A-G]s?)(\d)_01\.ogg$', fn)
        if not m:
            continue
        layer = int(m.group(1)[-1]) - 1
        note = 12 * (int(m.group(3)) + 1) + NAMES[m.group(2)]
        out.setdefault(note, {})[layer] = os.path.join(folder, fn)
    return out


def read_meta(path, work):
    wav = os.path.join(work, os.path.basename(path)[:-4] + '.wav')
    if not os.path.exists(wav):
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-i', path, '-ac', '1', '-ar', str(SR), '-sample_fmt', 's16', wav], check=True)
    return gc.read_wav(wav)


def render_ours(binary, note, vel, cc82, work, tag, tune):
    wav = os.path.join(work, f'o_{tag}_{note}_{vel}_{cc82}.wav')
    env = dict(os.environ)
    if tune:
        env['GUITAR_TUNE'] = tune
    subprocess.run([binary, 'note', 'classical', wav, str(note), str(vel), str(gc.HOLD_S), f'82={cc82}'],
                   check=True, stdout=subprocess.DEVNULL, env=env)
    return gc.read_wav(wav)


def level_db(x):
    x = gc.align(x)
    return 20 * np.log10(np.sqrt(np.mean(x[:int(0.3 * SR)] ** 2)) + 1e-12)


def compare(ours, meta, note):
    a, b = gc.analyse(ours, note), gc.analyse(meta, note)
    cen = (np.array(a['centroid']) - b['centroid']) / np.array(b['centroid'])
    dec = (np.array(a['decay']) - b['decay']) / np.maximum(np.abs(b['decay']), 1.0)
    att = np.array(a['attack']) - np.array(b['attack'])
    body = np.array(a['body']) - np.array(b['body'])
    body = body - np.nanmean(body)
    return {'cen': cen.tolist(), 'dec': dec.tolist(), 'att_rms': float(np.sqrt(np.nanmean(att ** 2))),
            'att': att.tolist(), 'body': body.tolist(), 'body_max': float(np.nanmax(np.abs(body))),
            'B_ours': a['B'], 'B_meta': b['B'], 'decay_ours': a['decay'], 'decay_meta': b['decay'],
            'cen_ours': a['centroid'], 'cen_meta': b['centroid']}


def string_of(note):
    for lo, name in ((64, 'E'), (59, 'B'), (55, 'G'), (50, 'D'), (45, 'A'), (40, 'E2')):
        if note >= lo:
            return name


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--guitar-test', required=True)
    ap.add_argument('--meta', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--tag', default='ours')
    ap.add_argument('--tune', default='')
    ap.add_argument('--layers', default='0,1,2')
    ap.add_argument('--vels', default=','.join(map(str, VELS)))
    ap.add_argument('--notes', default='')
    a = ap.parse_args()
    layers = [int(x) for x in a.layers.split(',')]
    vels = [int(x) for x in a.vels.split(',')]
    os.makedirs(os.path.join(a.out, 'render'), exist_ok=True)
    work = os.path.join(a.out, 'render')
    files = meta_files(a.meta)
    notes = sorted(files) if not a.notes else [int(n) for n in a.notes.split(',')]

    res = {}   # (strato, nota) -> dict
    lines = []

    def p(s=''):
        lines.append(s)
        print(s)

    for L in layers:
        for n in notes:
            if L not in files.get(n, {}):
                continue
            meta = read_meta(files[n][L], work)
            ours = render_ours(a.guitar_test, n, vels[L], CC82[L], work, a.tag, a.tune)
            r = compare(ours, meta, n)
            r['lvl'] = level_db(ours) - (level_db(meta) + 20 * np.log10(meta_gain(vels[L])))
            res[(L, n)] = r

    p(f'Confronto guitard ({a.tag}) contro Meta Nylon  -  scarti ours - meta')
    p('colonne: centroide % a 0,05/0,5/1/2 s | decadimento % parz. 1-6 (media) | attacco dB rms | cassa dB max | livello dB')
    for L in layers:
        p()
        p(f'== {LAYERS[L]} (CC82={CC82[L]}, velocity {vels[L]}) ==')
        for n in notes:
            r = res.get((L, n))
            if not r:
                continue
            p(f'  nota {n:3d} {string_of(n):>2}  cen ' + ' '.join(f'{c*100:+5.0f}' for c in r['cen'])
              + f'  | dec {np.nanmean(r["dec"])*100:+5.0f}  | att {r["att_rms"]:4.1f}  | cassa {r["body_max"]:4.1f}  | liv {r["lvl"]:+5.1f}')
    p()
    p('== Riepilogo (media assoluta) ==')
    summary = {}
    for L in layers:
        rs = [res[(L, n)] for n in notes if (L, n) in res]
        if not rs:
            continue
        s = {'cen': float(np.mean([np.mean(np.abs(r['cen'])) for r in rs])),
             'cen_signed': float(np.mean([np.mean(r['cen']) for r in rs])),
             'dec': float(np.nanmean([np.nanmean(np.abs(r['dec'])) for r in rs])),
             'dec_signed': float(np.nanmean([np.nanmean(r['dec']) for r in rs])),
             'att': float(np.mean([r['att_rms'] for r in rs])),
             'body': float(np.mean([r['body_max'] for r in rs])),
             'lvl': float(np.mean([r['lvl'] for r in rs])),
             'lvl_abs': float(np.mean([abs(r['lvl']) for r in rs]))}
        summary[LAYERS[L]] = s
        p(f'  {LAYERS[L]:12s} centroide {s["cen"]*100:4.0f}% (segno {s["cen_signed"]*100:+4.0f}%)  decadimento {s["dec"]*100:4.0f}% '
          f'(segno {s["dec_signed"]*100:+4.0f}%)  attacco {s["att"]:4.1f} dB  cassa {s["body"]:4.1f} dB  livello {s["lvl"]:+5.1f} dB '
          f'(|{s["lvl_abs"]:.1f}|)')
    p()
    p('== Per corda (centroide % / decadimento % con segno, media sugli strati) ==')
    for st in ('E2', 'A', 'D', 'G', 'B', 'E'):
        rs = [r for (L, n), r in res.items() if string_of(n) == st]
        if rs:
            p(f'  corda {st:>2}: centroide {np.mean([np.mean(r["cen"]) for r in rs])*100:+4.0f}%  '
              f'decadimento {np.nanmean([np.nanmean(r["dec"]) for r in rs])*100:+4.0f}%  attacco {np.mean([r["att_rms"] for r in rs]):.1f} dB  '
              f'livello {np.mean([r["lvl"] for r in rs]):+.1f} dB   (n={len(rs)})')
    score = sum(s['cen'] + s['dec'] + s['att'] / 10 for s in summary.values())
    p()
    p(f'PUNTEGGIO (centroide+decadimento+attacco/10, somma sugli strati, piu basso = meglio): {score:.3f}')
    open(os.path.join(a.out, f'meta_report_{a.tag}.txt'), 'w').write('\n'.join(lines) + '\n')
    json.dump({f'{L}_{n}': r for (L, n), r in res.items()} | {'summary': summary, 'score': score},
              open(os.path.join(a.out, f'meta_data_{a.tag}.json'), 'w'))
    plots(res, notes, layers, a.out, a.tag)


def plots(res, notes, layers, out, tag):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(3, 1, figsize=(13, 10), sharex=True)
    for L in layers:
        ns = [n for n in notes if (L, n) in res]
        ax[0].plot(ns, [np.mean(res[(L, n)]['cen']) * 100 for n in ns], marker='o', label=LAYERS[L])
        ax[1].plot(ns, [np.nanmean(res[(L, n)]['dec']) * 100 for n in ns], marker='o', label=LAYERS[L])
        ax[2].plot(ns, [res[(L, n)]['lvl'] for n in ns], marker='o', label=LAYERS[L])
    ax[0].set_ylabel('centroide %'); ax[1].set_ylabel('decadimento %'); ax[2].set_ylabel('livello dB')
    ax[2].set_xlabel('nota MIDI')
    for x in ax:
        x.axhline(0, color='k', lw=.6); x.legend(); x.grid(alpha=.3)
    fig.suptitle(f'guitard ({tag}) contro Meta Nylon: scarti per nota')
    fig.tight_layout()
    fig.savefig(os.path.join(out, f'meta_{tag}.png'), dpi=90)


if __name__ == '__main__':
    main()
