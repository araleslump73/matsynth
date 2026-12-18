#!/usr/bin/env python3
"""Banco di taratura offline degli effetti di matfx (usa fxrender, senza JACK ne' Pi). Vedi docs/taratura-effetti.md.

    python3 tools/fxtune.py build                                    compila fxrender (OUT/fxrender, default FXTUNE_DIR o /tmp)
    python3 tools/fxtune.py render --src SRC --out OUT [--chain nome=spec ...] [--chains file.json] [--only di_lead,sweep]
    python3 tools/fxtune.py measure IN.wav OUT.wav [--tech] [--png DIR] [--json FILE]
    python3 tools/fxtune.py batch --src SRC --out OUT [--png DIR] [--json FILE]    misura tutto OUT/<catena>/*.wav
    python3 tools/fxtune.py ab A.wav B.wav --out CARTELLA
    python3 tools/fxtune.py report --json FILE --md FILE.md

Da lanciare SENZA `python -I` (scipy sta nei pacchetti utente).
"""
import argparse
import glob
import json
import os
import subprocess
import sys

import numpy as np
from scipy import signal
from scipy.io import wavfile

SR = 48000
HERE = os.path.dirname(os.path.abspath(__file__))
MATEQ = os.path.join(HERE, '..', 'home', 'matteo', 'mateq')
FREQS = (100, 250, 500, 1000, 2000, 3000, 4000, 6000, 8000, 12000)

# catene di riferimento; parametri nell'ordine di FX_TYPES (comp: thresh ratio attack release makeup blend;
# amp: gain bass mid treble presence master voice cab; gate: thresh attack hold release range; drive: gain tone level type)
DEFAULT_CHAINS = {
    'clean': 'comp:0.4,0.45,0.25,0.45,0.15 > amp:0.4,0.5,0.5,0.55,0.5,0.5,0,0.25 > delay:0.3,0.3,0.6,0.25,0',
    'crunch': 'amp:0.6,0.5,0.6,0.6,0.55,0.5,0.5,0.75',
    'lead': 'gate:0.3,0.3,0.3,0.4,0.8 > drive:0.6,0.5,0.5,0.25 > amp:0.7,0.5,0.5,0.6,0.55,0.5,1,0.75 > delay:0.3,0.3,0.6,0.25,0',
}


# ---- I/O ---------------------------------------------------------------------------------------------------
def load(path):
    """-> (N,2) float64, sr. Il mono viene duplicato su L e R."""
    sr, x = wavfile.read(path)
    if x.dtype == np.int16:
        x = x / 32768.0
    elif x.dtype == np.int32:
        x = x / 2147483648.0
    else:
        x = x.astype(np.float64)
    if x.ndim == 1:
        x = np.stack([x, x], 1)
    return x.astype(np.float64), sr


def mid(x):
    return x.mean(1)


def dbf(p, floor=1e-20):
    return 10 * np.log10(np.maximum(p, floor))


def rms_db(x):
    return dbf(np.mean(x ** 2))


# ---- livello -----------------------------------------------------------------------------------------------
_K1 = ([1.53512485958697, -2.69169618940638, 1.19839281085285], [1.0, -1.69065929318241, 0.73248077421585])
_K2 = ([1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621])


def lufs(x, sr=SR):
    """Loudness BS.1770 (pesatura K a 48 kHz, blocchi da 400 ms, porta assoluta -70 e relativa -10), x (N,2)."""
    y = signal.lfilter(*_K2, signal.lfilter(*_K1, x, axis=0), axis=0)
    n = int(0.4 * sr); hop = n // 4
    if len(y) < n:
        return dbf(np.sum(np.mean(y ** 2, 0))) - 0.691
    z = np.array([np.sum(np.mean(y[i:i + n] ** 2, 0)) for i in range(0, len(y) - n + 1, hop)])
    l = -0.691 + dbf(z)
    z1 = z[l > -70]
    if not len(z1):
        return -70.0
    rel = -0.691 + dbf(z1.mean()) - 10
    z2 = z1[(-0.691 + dbf(z1)) > rel]
    return -0.691 + dbf(z2.mean())


# ---- spettro -----------------------------------------------------------------------------------------------
def smooth16(f, p, frac=6):
    """Potenza media in bande di 1/6 d'ottava centrate su 1/6-ottava a partire da 1 kHz: -> (centri, dB)."""
    c = 1000.0 * 2 ** (np.arange(-34, 26) / frac)
    c = c[(c >= 40) & (c <= 20000)]
    out = []
    for fc in c:
        m = (f >= fc * 2 ** (-1 / (2 * frac))) & (f < fc * 2 ** (1 / (2 * frac)))
        out.append(p[m].mean() if m.any() else np.nan)
    return c, dbf(np.array(out), 1e-30)


def psd(x):
    return signal.welch(x, SR, window='hann', nperseg=16384, noverlap=8192)


def interp_at(c, d, f):
    ok = ~np.isnan(d)
    return float(np.interp(np.log2(f), np.log2(c[ok]), d[ok]))


# ---- analisi dei seni --------------------------------------------------------------------------------------
def sine_analysis(xin, xout, fmax=16000.0):
    N = 1 << 17
    a = int(0.8 * SR)
    if len(xin) < a + N:
        a = max(0, (len(xin) - N) // 2); N = min(N, len(xin) - a)
    w = signal.windows.blackmanharris(N)

    def spec(x):
        return np.abs(np.fft.rfft(x[a:a + N] * w)) ** 2

    si, so = spec(xin), spec(xout)
    k = int(np.argmax(si[5:])) + 5
    y0, y1, y2 = np.log(si[k - 1] + 1e-30), np.log(si[k] + 1e-30), np.log(si[k + 1] + 1e-30)
    f0 = (k + 0.5 * (y0 - y2) / (y0 - 2 * y1 + y2)) * SR / N
    binw = SR / N
    hb = 5
    pw = lambda f: so[max(0, int(round(f / binw)) - hb):int(round(f / binw)) + hb + 1].sum()
    nmax = int(fmax / f0)
    harm = np.array([pw(f0 * n) for n in range(1, nmax + 1)])
    mask = np.ones(len(so), bool)
    mask[:int(20 / binw)] = False
    mask[int(fmax / binw):] = False
    for n in range(1, nmax + 1):
        c = int(round(f0 * n / binw))
        mask[max(0, c - hb):c + hb + 1] = False
    inh = so[mask].sum()
    h1 = max(harm[0], 1e-30)
    thd = np.sqrt(harm[1:9].sum() / h1)
    return {
        'f0': f0, 'thd_pct': 100 * thd, 'H': [dbf(h / h1) for h in harm[1:9]],
        'h1_db': dbf(h1) - dbf(pw_in(si, f0, binw, hb)),
        'alias_db': dbf(inh) - dbf(harm.sum()),
    }


def pw_in(si, f0, binw, hb):
    c = int(round(f0 / binw))
    return si[c - hb:c + hb + 1].sum()


# ---- click -------------------------------------------------------------------------------------------------
def click_ratio(x, win=96):
    d = np.abs(np.diff(x, prepend=x[0]))
    from scipy.ndimage import uniform_filter1d
    m = uniform_filter1d(d ** 2, win, mode='nearest')
    loc = np.sqrt(np.maximum((m * win - d ** 2) / (win - 1), 0)) + 1e-5
    return d / loc


def clicks(xin, xout, thr=8.0, rel=3.0):
    n = len(xout)
    xi = np.zeros(n); xi[:min(n, len(xin))] = xin[:n]
    ro, ri = click_ratio(xout), click_ratio(xi)
    from scipy.ndimage import maximum_filter1d
    ri_loc = maximum_filter1d(ri, 9)
    bad = np.where((ro > thr) & (ro > rel * ri_loc))[0]
    ev = []
    for i in bad:
        if not ev or i - ev[-1][0] > 0.01 * SR:
            ev.append([i, ro[i]])
        elif ro[i] > ev[-1][1]:
            ev[-1][1] = ro[i]
    return {'max_out': float(ro.max()), 'max_in': float(ri.max()), 'n': len(ev),
            'at': [(round(i / SR, 3), round(float(r), 1)) for i, r in ev[:6]]}


# ---- chatter del gate --------------------------------------------------------------------------------------
def gate_transitions(xin, xout, win_ms=10, close_db=6.0, open_db=3.0):
    L = len(xin)
    w = int(win_ms * 1e-3 * SR)
    n = L // w
    ei = np.sqrt(np.mean(xin[:n * w].reshape(n, w) ** 2, 1)) + 1e-12
    eo = np.sqrt(np.mean(xout[:n * w].reshape(n, w) ** 2, 1)) + 1e-12
    use = ei > 10 ** (-100 / 20)
    g = 20 * np.log10(eo / ei)
    ok = np.where(use)[0]
    if len(ok) < 10:
        return {'n': 0, 'min_db': 0.0, 'first_close': None}
    # riferimento: gain mediano dei primi 300 ms del tratto con segnale (il gate e' aperto)
    start = ok[0]
    ref = np.median(g[start:start + 30])
    state, tr, first = 1, 0, None
    for i in ok:
        if state and g[i] < ref - close_db:
            state, tr = 0, tr + 1
            first = first if first is not None else i * w / SR
        elif not state and g[i] > ref - open_db:
            state, tr = 1, tr + 1
    return {'n': tr, 'min_db': float(np.min(g[ok]) - ref), 'first_close': first}


# ---- measure -----------------------------------------------------------------------------------------------
def measure(inp, outp, tech=False, png=None):
    xi, sri = load(inp)
    xo, sro = load(outp)
    name = os.path.splitext(os.path.basename(inp))[0]
    chain = os.path.basename(os.path.dirname(os.path.abspath(outp)))
    r = {'src': name, 'chain': chain}
    r['nan'] = int((~np.isfinite(xo)).sum())
    xo = np.nan_to_num(xo, nan=0.0, posinf=0.0, neginf=0.0)
    n = len(xi)
    xo_in = xo[:n]
    r['rms_in'] = rms_db(xi)
    r['rms_out'] = rms_db(xo_in)
    r['d_rms'] = r['rms_out'] - r['rms_in']
    r['lufs_in'] = lufs(xi)
    r['lufs_out'] = lufs(xo)
    r['d_lufs'] = r['lufs_out'] - r['lufs_in']
    r['peak_out'] = dbf(np.max(np.abs(xo)) ** 2)
    mi, mo = mid(xi), mid(xo)
    is_sine = name.startswith('sine')
    is_silence = name.startswith('silence')
    mi_p = np.zeros(len(mo)); mi_p[:len(mi)] = mi
    if not is_sine and not is_silence:
        f, pi_ = psd(mi_p)
        f, po_ = psd(mo)
        c, di = smooth16(f, pi_)
        c, do = smooth16(f, po_)
        diff = do - di
        r['spec'] = {str(fq): interp_at(c, diff, fq) for fq in FREQS}
        if png:
            os.makedirs(png, exist_ok=True)
            import matplotlib
            matplotlib.use('Agg')
            import matplotlib.pyplot as plt
            fig, ax = plt.subplots(2, 1, figsize=(8, 6), sharex=True)
            ax[0].semilogx(c, di, label='in'); ax[0].semilogx(c, do, label='out')
            ax[0].legend(); ax[0].set_ylabel('dB (1/6 ott.)'); ax[0].grid(True, which='both', alpha=.3)
            ax[1].semilogx(c, diff, 'r'); ax[1].axhline(0, color='k', lw=.5)
            ax[1].set_ylabel('out - in [dB]'); ax[1].set_xlabel('Hz'); ax[1].grid(True, which='both', alpha=.3)
            ax[0].set_title('%s / %s' % (chain, name))
            fig.tight_layout()
            fn = os.path.join(png, '%s__%s.png' % (chain, name))
            fig.savefig(fn, dpi=90); plt.close(fig)
            r['png'] = fn
    r['clicks'] = clicks(mi, mo)
    if tech or is_sine:
        if is_sine:
            r['sine'] = sine_analysis(mi, mo)
    if tech or is_silence:
        if is_silence:
            r['floor_out_dbfs'] = rms_db(mo[int(len(mo) * .5):])
            r['floor_in_dbfs'] = rms_db(mi[int(len(mi) * .5):])
    if tech or name.startswith('decay'):
        if name.startswith('decay'):
            r['gate'] = gate_transitions(mi, mo[:len(mi)])
    return r


def fmt(r):
    L = []
    s = '%-18s' % ('%s/%s' % (r['chain'], r['src']))
    L.append('%s rms %6.1f -> %6.1f (%+5.1f dB)  lufs %6.1f -> %6.1f (%+5.1f)  peak %5.1f  nan %d' % (
        s, r['rms_in'], r['rms_out'], r['d_rms'], r['lufs_in'], r['lufs_out'], r['d_lufs'], r['peak_out'], r['nan']))
    if 'spec' in r:
        L.append('  spec out-in dB: ' + ' '.join('%s:%+.1f' % (('%gk' % (int(k) / 1000) if int(k) >= 1000 else k), v)
                                                 for k, v in r['spec'].items()))
    c = r['clicks']
    L.append('  clicks: max %.0f (in %.0f) flagged %d %s' % (c['max_out'], c['max_in'], c['n'],
                                                             ' '.join('%.3fs(x%.0f)' % t for t in c['at'])))
    if 'sine' in r:
        a = r['sine']
        L.append('  sine %.1f Hz: THD %.2f%% H1 %+.1f dB  H2..H9 rel H1: %s  alias/inharm %.1f dB below harmonics' % (
            a['f0'], a['thd_pct'], a['h1_db'], ' '.join('%.0f' % h for h in a['H']), -a['alias_db']))
    if 'floor_out_dbfs' in r:
        L.append('  noise floor: in %.1f -> out %.1f dBFS (%+.1f dB)' % (
            r['floor_in_dbfs'], r['floor_out_dbfs'], r['floor_out_dbfs'] - r['floor_in_dbfs']))
    if 'gate' in r:
        g = r['gate']
        L.append('  gate: %d transitions, min gain %.1f dB, first close %s' % (
            g['n'], g['min_db'], 'n/a' if g['first_close'] is None else '%.2fs' % g['first_close']))
    return '\n'.join(L)


# ---- render ------------------------------------------------------------------------------------------------
def find_fxrender(a):
    cand = [getattr(a, 'fxrender', None), os.environ.get('FXRENDER'), os.path.join(os.environ.get('FXTUNE_DIR', ''), 'fxrender'),
            '/tmp/fxrender']
    for c in cand:
        if c and os.path.isfile(c):
            return c
    sys.exit('fxrender non trovato: lancia `fxtune.py build` o passa --fxrender / FXRENDER')


def cmd_build(a):
    out = a.bin or os.path.join(os.environ.get('FXTUNE_DIR', '/tmp'), 'fxrender')
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    subprocess.run(['gcc', '-O2', '-I', MATEQ, os.path.join(MATEQ, 'fxrender.c'), '-o', out, '-lm'], check=True)
    print(out)


def cmd_render(a):
    fx = find_fxrender(a)
    chains = {}
    if a.chains:
        chains.update(json.load(open(a.chains)))
    for c in a.chain or []:
        k, v = c.split('=', 1)
        chains[k] = v
    if not chains:
        chains = dict(DEFAULT_CHAINS)
    only = set(a.only.split(',')) if a.only else None
    srcs = sorted(glob.glob(os.path.join(a.src, '*.wav')))
    for ch, spec in [('bypass', None)] + list(chains.items()):
        d = os.path.join(a.out, ch)
        os.makedirs(d, exist_ok=True)
        for s in srcs:
            nm = os.path.splitext(os.path.basename(s))[0]
            if only and nm not in only:
                continue
            o = os.path.join(d, nm + '.wav')
            cmd = [fx, '--bypass', s, o] if spec is None else [fx, s, o, spec] + sum([['--param-change', p] for p in a.param_change or []], [])
            r = subprocess.run(cmd, capture_output=True, text=True)
            cpu = ' '.join(l.strip() for l in r.stdout.splitlines()[1:] if l.strip()) if spec else ''
            print('%-8s %-12s rc=%d %s' % (ch, nm, r.returncode, cpu if nm == 'di_lead' or r.returncode else ''))
            if r.returncode and r.stderr:
                print(r.stderr.strip())


def cmd_measure(a):
    r = measure(a.inp, a.out, a.tech, a.png)
    print(fmt(r))
    if a.json:
        json.dump([r], open(a.json, 'w'), indent=1)


def cmd_batch(a):
    res = []
    for d in sorted(glob.glob(os.path.join(a.out, '*'))):
        if not os.path.isdir(d) or os.path.basename(d) == 'ab':
            continue
        for o in sorted(glob.glob(os.path.join(d, '*.wav'))):
            s = os.path.join(a.src, os.path.basename(o))
            if os.path.exists(s):
                r = measure(s, o, True, a.png)
                res.append(r)
                print(fmt(r))
    if a.json:
        json.dump(res, open(a.json, 'w'), indent=1)


# ---- A/B ---------------------------------------------------------------------------------------------------
def cmd_ab(a):
    xa, _ = load(a.A)
    xb, _ = load(a.B)
    la, lb = lufs(xa), lufs(xb)
    off = la - lb
    gb = 10 ** (off / 20)
    xb = xb * gb
    pk = max(np.abs(xa).max(), np.abs(xb).max())
    g = min(1.0, 0.98 / pk)
    os.makedirs(a.out, exist_ok=True)
    outs = []
    for tag, x in (('A', xa), ('B', xb)):
        w = os.path.join(a.out, tag + '.wav')
        wavfile.write(w, SR, (x * g).astype(np.float32))
        o = os.path.join(a.out, tag + '.ogg')
        subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', w, '-c:a', 'libvorbis', '-q:a', '6', o], check=True)
        os.remove(w)
        outs.append(o)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    f, pa = psd(mid(xa)); f, pb = psd(mid(xb))
    c, da = smooth16(f, pa); c, db_ = smooth16(f, pb)
    fig, ax = plt.subplots(2, 1, figsize=(8, 5), sharex=True, gridspec_kw={'height_ratios': [3, 1]})
    ax[0].semilogx(c, da, label='A'); ax[0].semilogx(c, db_, label='B (pari volume)')
    ax[0].legend(); ax[0].grid(True, which='both', alpha=.3); ax[0].set_ylabel('dB (1/6 ott.)')
    ax[1].semilogx(c, db_ - da, 'r'); ax[1].axhline(0, color='k', lw=.5); ax[1].grid(True, which='both', alpha=.3)
    ax[1].set_ylabel('B - A [dB]'); ax[1].set_xlabel('Hz')
    fig.tight_layout()
    png = os.path.join(a.out, 'ab_spectrum.png')
    fig.savefig(png, dpi=90); plt.close(fig)
    print('A lufs %.1f, B lufs %.1f: B portato di %+.2f dB (guadagno comune %.2f) -> %s %s %s' % (la, lb, off, g, outs[0], outs[1], png))


# ---- report ------------------------------------------------------------------------------------------------
def cmd_report(a):
    res = json.load(open(a.json))
    L = ['| catena | sorgente | d RMS dB | d LUFS | picco dBFS | click | NaN | THD % | alias dB sotto | gate trans. | note |',
         '|---|---|---|---|---|---|---|---|---|---|---|']
    for r in res:
        if r['chain'] == 'bypass' and not a.all:
            continue
        s = r.get('sine')
        g = r.get('gate')
        L.append('| %s | %s | %+.1f | %+.1f | %.1f | %d | %d | %s | %s | %s | %s |' % (
            r['chain'], r['src'], r['d_rms'], r['d_lufs'], r['peak_out'], r['clicks']['n'], r['nan'],
            '%.2f' % s['thd_pct'] if s else '', '%.0f' % -s['alias_db'] if s else '',
            g['n'] if g else '', ('rumore %+.1f dB' % (r['floor_out_dbfs'] - r['floor_in_dbfs'])) if 'floor_out_dbfs' in r else ''))
    open(a.md, 'w').write('\n'.join(L) + '\n')
    print(a.md)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest='cmd', required=True)
    p = sp.add_parser('build'); p.add_argument('--bin'); p.set_defaults(f=cmd_build)
    p = sp.add_parser('render')
    p.add_argument('--src', required=True); p.add_argument('--out', required=True)
    p.add_argument('--chain', action='append', help='nome=spec (es. crunch="amp:0.6,0.5,0.6,0.6,0.55,0.5,0.5,0.75")')
    p.add_argument('--chains', help='JSON {nome: spec}'); p.add_argument('--only'); p.add_argument('--fxrender')
    p.add_argument('--param-change', action='append', help='SEC:ID:v1,v2 (passato a fxrender)')
    p.set_defaults(f=cmd_render)
    p = sp.add_parser('measure'); p.add_argument('inp'); p.add_argument('out'); p.add_argument('--tech', action='store_true')
    p.add_argument('--png'); p.add_argument('--json'); p.set_defaults(f=cmd_measure)
    p = sp.add_parser('batch'); p.add_argument('--src', required=True); p.add_argument('--out', required=True)
    p.add_argument('--png'); p.add_argument('--json'); p.set_defaults(f=cmd_batch)
    p = sp.add_parser('ab'); p.add_argument('A'); p.add_argument('B'); p.add_argument('--out', required=True); p.set_defaults(f=cmd_ab)
    p = sp.add_parser('report'); p.add_argument('--json', required=True); p.add_argument('--md', required=True)
    p.add_argument('--all', action='store_true', help='include anche bypass'); p.set_defaults(f=cmd_report)
    a = ap.parse_args()
    a.f(a)


if __name__ == '__main__':
    main()
