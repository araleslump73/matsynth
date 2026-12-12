"""Tocco della chitarra classica (guitard, CC82): polpastrello, unghia e plettro contro chitarre campionate.

    python3 tools/guitar_touch.py --guitar-test BINARIO --work CARTELLA [--ref NOME=FILE.sf2:PROGRAMMA ...]

Gira solo sul PC (come tools/guitar_compare.py, di cui usa le misure). Per ogni tocco, mediando note 45/55/64 a velocity
80 e 120: spettro dei primi 30 ms a terzi d'ottava (relativo al totale) e centroide spettrale a 0,05 / 0,5 / 1 s.
Il centroide a 0,5 s e' il timbro che resta all'orecchio: obiettivo polpastrello ~0,7-0,9x e plettro ~1,1-1,4x l'unghia
(due nylon vere differiscono gia' del 30%, sotto quella soglia il tocco non si sente; sui campioni CC0 di Meta-open-sound
a 0,5 s: dito 470 Hz, plettro leggero 590, plettro forte 690). Volumi: guitar_test level.
"""

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guitar_compare as G  # noqa: E402

NOTES, VELS = (45, 55, 64), (80, 120)
TOUCHES = (('polpastrello', 20), ('unghia', 64), ('plettro', 110))
DEFAULT_REFS = ('nylon=/usr/share/sounds/sf2/FluidR3_GM.sf2:24', 'acciaio=/usr/share/sounds/sf2/FluidR3_GM.sf2:25')


def summary(render):
    att, cen = [], []
    for n in NOTES:
        for v in VELS:
            r = G.analyse(render(n, v), n)
            a = np.array(r['attack'])
            att.append(a - 10 * np.log10(np.sum(10 ** (a / 10))))
            cen.append(r['centroid'])
    return np.mean(att, 0), np.mean(cen, 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--guitar-test', required=True)
    ap.add_argument('--work', required=True)
    ap.add_argument('--ref', action='append')
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    rows = {}
    for spec in a.ref or DEFAULT_REFS:
        name, rest = spec.split('=', 1)
        sf2, prog = rest.rsplit(':', 1)
        rows[name] = summary(lambda n, v: G.render_ref(name, sf2, int(prog), n, v, a.work))
    for name, val in TOUCHES:
        rows[name] = summary(lambda n, v: G.render_ours(a.guitar_test, n, v, [f'82={val}'], a.work, 'touch' + name))
    sel = range(0, len(G.ATT_BANDS), 3)
    print('%-14s' % 'attacco (dB)' + ''.join('%7.0f' % G.ATT_BANDS[i] for i in sel) + '   centroide 0,05 / 0,5 / 1 s')
    for k, (att, c) in rows.items():
        print('%-14s' % k + ''.join('%7.1f' % att[i] for i in sel) + '   %5.0f %5.0f %5.0f' % tuple(c[:3]))
    nail = rows['unghia'][1]
    for k in ('polpastrello', 'plettro'):
        print(f'{k}: centroide {rows[k][1][0] / nail[0]:.2f}x / {rows[k][1][1] / nail[1]:.2f}x l\'unghia')


if __name__ == '__main__':
    main()
