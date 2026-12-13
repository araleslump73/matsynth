"""Taratura automatica di guitard sui campioni Meta Nylon (solo PC): ricerca a coordinate sui float della struct Tune.

    python3 tools/guitar_meta_tune.py --guitar-test BINARIO --meta CARTELLA_META_NYLON --out CARTELLA [--passes 3] [--start "i=v,..."]

Obiettivo (piu' basso = meglio) per ogni coppia strato x corda: |mediana dello scarto del centroide| a 0,05/0,5/1/2 s +
|mediana dello scarto di decadimento| + media degli scarti di decadimento per parziale (mediane) + attacco rms/20. La mediana per
corda toglie la variabilita' da presa a presa dei campioni veri (+-40% da una nota all'altra) e lascia l'errore sistematico.
Parametri e passi: PARAMS. Ogni valutazione rende le ~130 note in parallelo. Scrive OUT/tune_best.txt (stringa GUITAR_TUNE) e il log.
Non tocca la dinamica: dopo la taratura rifare tools/guitar_meta_compare.py e controllare a orecchio.
"""

import argparse
import json
import os
import sys
from multiprocessing import Pool

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guitar_compare as gc          # noqa: E402
import guitar_meta_compare as mc     # noqa: E402

# indice nella struct Tune -> (nome, minimo, massimo, valore iniziale letto dal binario di base)
BASE = {}
for a, nm in enumerate(('fing', 'plet1', 'plet2')):
    o = 9 * (a + 1)
    BASE[o + 0] = f'{nm}.tau'
    BASE[o + 1] = f'{nm}.gN'
    BASE[o + 3] = f'{nm}.nFc'
    BASE[o + 4] = f'{nm}.fc'
    BASE[o + 5] = f'{nm}.click'
    BASE[o + 6] = f'{nm}.body'
for i in range(6):
    BASE[49 + i] = f't60[{i}]'
BASE[55] = 'fret'
BASE[57] = 'slope'
BASE[58] = 'fm0'
BASE[59] = 'fm1'
BASE[62] = 'tilt.fc'
BASE[63] = 'tilt.nFc'
BASE[64] = 'slopeTilt'
ADDITIVE = {62, 63, 64}      # partono da 0: passo additivo
STRINGS = ('E2', 'A', 'D', 'G', 'B', 'E')

_G = {}


def init(binary, meta, work):
    _G.update(binary=binary, work=work, files=mc.meta_files(meta))


def one(args):
    L, n, tune, tag = args
    meta = mc.read_meta(_G['files'][n][L], _G['work'])
    ours = mc.render_ours(_G['binary'], n, mc.VELS[L], mc.CC82[L], _G['work'], tag, tune)
    r = mc.compare(ours, meta, n)
    return (L, n, r)


def cache_meta(pool_args):
    pass


def objective(results):
    j, parts = 0.0, {}
    for L in (0, 1, 2):
        for s in STRINGS:
            rs = [r for (l, n, r) in results if l == L and mc.string_of(n) == s]
            if not rs:
                continue
            cen = np.median([r['cen'] for r in rs], axis=0)
            dec = np.nanmedian([np.nanmedian(r['dec']) for r in rs])
            dp = np.nanmedian([r['dec'] for r in rs], axis=0)
            att = np.median([r['att_rms'] for r in rs])
            v = np.mean(np.abs(cen)) + abs(dec) + 0.5 * np.mean(np.minimum(np.abs(dp), 1.5)) + att / 20
            parts[f'{L}{s}'] = round(float(v), 3)
            j += v
    return j, parts


def evaluate(pool, jobs_base, tune):
    res = pool.map(one, [(L, n, tune, 'tn') for (L, n) in jobs_base])
    return objective(res)


def tune_str(vals):
    return ','.join(f'{i}={v:.6g}' for i, v in sorted(vals.items()))


def read_base(binary):
    """Valori attuali dei float della Tune: li stampa guitar_test (modo `dump`) o, se manca, si usano i letti dal sorgente."""
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--guitar-test', required=True)
    ap.add_argument('--meta', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--passes', type=int, default=3)
    ap.add_argument('--start', default='')
    ap.add_argument('--only', default='', help='indici da tarare, separati da virgola (default tutti)')
    ap.add_argument('--base-values', required=True, help='JSON {indice: valore} dei float da tarare (da tools/guitar_meta_tune.py --dump)')
    a = ap.parse_args()
    os.makedirs(os.path.join(a.out, 'render'), exist_ok=True)
    work = os.path.join(a.out, 'render')
    base = {int(k): float(v) for k, v in json.load(open(a.base_values)).items()}
    if a.start:
        for kv in a.start.split(','):
            i, v = kv.split('=')
            base[int(i)] = float(v)
    files = mc.meta_files(a.meta)
    jobs = [(L, n) for L in (0, 1, 2) for n in sorted(files) if L in files[n]]
    log = open(os.path.join(a.out, 'tune_log.txt'), 'a')
    with Pool(8, initializer=init, initargs=(a.guitar_test, a.meta, work)) as pool:
        cur = dict(base)
        best, parts = evaluate(pool, jobs, tune_str(cur))
        print(f'inizio: J={best:.3f}', parts, flush=True)
        only = [int(x) for x in a.only.split(',')] if a.only else list(BASE)
        step = {i: (0.25 if i not in ADDITIVE else 0.15) for i in only}
        for ps in range(a.passes):
            improved = 0
            for i in only:
                for sgn in (+1, -1):
                    trial = dict(cur)
                    if i in ADDITIVE:
                        trial[i] = cur.get(i, 0.0) + sgn * step[i]
                    else:
                        trial[i] = cur[i] * (1 + step[i]) ** sgn
                    j, pp = evaluate(pool, jobs, tune_str(trial))
                    if j < best - 1e-4:
                        msg = f'passo {ps} {BASE[i]} ({i}) {cur.get(i, 0):.4g} -> {trial[i]:.4g}  J {best:.3f} -> {j:.3f}'
                        print(msg, flush=True)
                        log.write(msg + '\n'); log.flush()
                        cur, best, parts = trial, j, pp
                        improved += 1
                        break
            for i in step:
                step[i] *= 0.6
            print(f'-- fine passo {ps}: {improved} miglioramenti, J={best:.3f}', flush=True)
            open(os.path.join(a.out, 'tune_best.txt'), 'w').write(tune_str(cur) + '\n')
            if not improved:
                break
        print('FINALE', best, parts)
        print(tune_str(cur))


if __name__ == '__main__':
    main()
