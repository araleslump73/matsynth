#!/usr/bin/env python3
"""Misura il batterista automatico (drummer.py) fuori dal Pi: genera il MIDI con impostazioni diverse e ne
stampa le metriche, per vedere se uno slider fa davvero qualcosa e quanto.

  python3 tools/drummer_metrics.py [sezione ...]   sezioni: kit ghost human fill drummers pad dyn simple (default tutte)
  python3 tools/drummer_metrics.py --json out.json  le stesse misure in un file, per confrontare prima/dopo

Senza contesto (nessun brano da seguire): si misura il batterista da solo, 16 battute di 4/4 a 100 BPM.
"""
import argparse
import json
import os
import statistics
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import drummer  # noqa: E402
import drum_patterns as P  # noqa: E402

BARS = 16
BPM = 100.0
NAMES = {36: 'cassa', 35: 'cassa2', 38: 'rullante', 37: 'xstick', 40: 'rull.rim', 39: 'clap', 42: 'hh chiuso',
         44: 'hh pedale', 46: 'hh aperto', 51: 'ride', 53: 'campana', 49: 'crash', 57: 'crash2', 55: 'splash',
         52: 'china', 48: 'tom alto', 45: 'tom medio', 41: 'tom basso', 43: 'timpano', 47: 'tom m-b', 50: 'tom alto2'}
DRUMMERS = tuple(drummer.DRUMMERS)
STYLES = tuple(P.STYLES)
TOMS = {41, 43, 45, 47, 48, 50}
GHOST_TOP = drummer.GHOST_VEL[1] + 3      # la ghost piu' forte, con la mano dell'umanizzatore


def base(**kw):
    s = {'style': 'rock', 'drummer': 'marco', 'complexity': 0.5, 'loudness': 0.6, 'fill': 0.5, 'ghosts': 0.5,
         'humanizer': 0.5, 'dynamics': 0.5, 'intro': 'none', 'ending': 'none', 'seed': 7}
    s.update(kw)
    return s


def notes(settings, bars=BARS):
    """[(beat, nota, velocity)] dei note-on."""
    ev = drummer.generate(settings, 0, bars * 4, 4, BPM)
    return [(b, d[1], d[2]) for b, d in ev if d[0] & 0xF0 == 0x90]


def fills(settings, bars=BARS):
    """Battute con un fill (contate dal piano di fill del batterista, senza contesto)."""
    got = []
    orig = drummer._apply_fill

    def spy(hits, fill, first, last):
        got.append((fill['name'], fill['beats']))
        return orig(hits, fill, first, last)
    drummer._apply_fill = spy
    try:
        drummer.generate(settings, 0, bars * 4, 4, BPM)
    finally:
        drummer._apply_fill = orig
    return got


def grid_ms(beat, grid=4):
    """Scarto in ms dalla griglia (sedicesimi; lo swing qui e' 0 per lo stile misurato)."""
    q = round(beat * grid) / grid
    return (beat - q) * 60000.0 / BPM


def quant(ns, grid=4):
    return {(round(b * grid) % (4 * grid * 1) + 16 * int(b // 4) * 0, n) for b, n, _v in ns}


def pattern_set(ns, grid=12):
    """Insieme dei colpi (passo nella battuta, battuta, nota) su griglia fine: per la distanza fra pattern."""
    return {(int(b // 4), round((b % 4) * grid), n) for b, n, _v in ns}


def distance(a, b):
    sa, sb = pattern_set(a), pattern_set(b)
    return 1 - len(sa & sb) / max(1, len(sa | sb))


def rhythm(ns):
    """Profilo ritmico, solo le note che contano (cassa, rullante pieno, piatti del tempo): la suddivisione piu'
    fitta dei piatti, le ghost, le sincopi di cassa/rullante, colpi per battuta."""
    hats = sorted({round(b % 4 * 4) for b, n, _v in ns if n in (42, 46, 51, 53, 44)})
    sub_hats = 16 if any(x % 2 for x in hats) else (8 if any(x % 4 for x in hats) else 4)
    # Ghost = rullante fino a GHOST_TOP (le ghost stanno in drummer.GHOST_VEL a ogni forza, +-3 di mano); le sincopi
    # contano cassa e rullante (anche cross-stick e clap, che a forza bassa prendono il posto del rullante) fuori
    # dagli ottavi, ghost escluse (le ghost restano sul rullante: cross-stick e clap contano sempre, anche piano).
    ghosts = sum(1 for b, n, v in ns if n == 38 and v <= GHOST_TOP)
    synco = sum(1 for b, n, v in ns if (n in (36, 37, 39) or (n in (38, 40) and v > GHOST_TOP)) and round(b * 4) % 2 == 1)
    kick_off = sum(1 for b, n, v in ns if n == 36 and round(b * 4) % 4 != 0)
    return {'hats_sub': sub_hats, 'ghosts_per_bar': round(ghosts / BARS, 2), 'synco_per_bar': round(synco / BARS, 2),
            'kick_off_per_bar': round(kick_off / BARS, 2), 'notes_per_bar': round(len(ns) / BARS, 1)}


# ── sezioni ─────────────────────────────────────────────────────────────
def sec_kit(out):
    print('\n== 1. pezzi del kit usati (tutti gli stili, tutti i batteristi, pad a 9 punti, fill 1) ==')
    used = Counter()
    for st in STYLES:
        for d in DRUMMERS:
            for cx in (0, 0.5, 1):
                for ld in (0.1, 0.6, 1.0):
                    for b, n, v in notes(base(style=st, drummer=d, complexity=cx, loudness=ld, fill=1.0), 8):
                        used[n] += 1
    tot = sum(used.values())
    rows = {NAMES.get(n, str(n)): round(100 * c / tot, 2) for n, c in sorted(used.items())}
    for n in sorted(NAMES):
        print(f'  {n:3d} {NAMES[n]:10s} {rows.get(NAMES[n], 0):6.2f}%')
    out['kit'] = rows


def sec_ghost(out):
    print('\n== 2. ghost: velocity del rullante (rock/funk/pop, ghost 0.5 e 1) ==')
    out['ghost'] = {}
    for st, d in (('rock', 'sara'), ('funk', 'luca'), ('pop', 'marco'), ('ballad', 'anna')):
        for g in (0.5, 1.0):  # noqa: B007
            ns = notes(base(style=st, drummer=d, ghosts=g, complexity=0.8, loudness=0.6))
            sn = [v for b, n, v in ns if n == 38]
            back = [v for b, n, v in ns if n == 38 and abs(b % 1) < 0.02 and round(b) % 2 == 1]
            gh = [v for b, n, v in ns if n == 38 and v <= GHOST_TOP]
            mid = [v for b, n, v in ns if n == 38 and GHOST_TOP < v < 60]   # comping, drag, accenti medi: non ghost
            row = {'backbeat_med': statistics.median(back) if back else None,
                   'ghost_med': statistics.median(gh) if gh else None, 'ghost_n': len(gh),
                   'ghost_max': max(gh) if gh else None, 'medi_n': len(mid), 'snare_n': len(sn)}
            out['ghost'][f'{st}/{d}/g{g}'] = row
            print(f'  {st:7s} {d:6s} ghosts={g:.1f}  {row}')


def sec_human(out):
    print('\n== 3. humanize: scarto dalla griglia in ms (|media| e max), velocity std sui hh ==')
    out['human'] = {}
    for d in DRUMMERS:
        for h in (0.0, 0.5, 1.0):
            ns = notes(base(style='rock', drummer=d, humanizer=h, fill=0.0, ghosts=0, complexity=0.0, loudness=0.6))
            dev = [abs(grid_ms(b)) for b, n, v in ns]
            hh = [v for b, n, v in ns if n in (42, 51)]
            row = {'mean_ms': round(statistics.mean(dev), 2), 'max_ms': round(max(dev), 2),
                   'hh_vel_std': round(statistics.pstdev(hh), 2) if hh else None}
            out['human'][f'{d}/h{h}'] = row
            print(f'  {d:6s} humanize={h:.1f}  {row}')


def sec_fill(out):
    print('\n== 4. fill: quanti in 16 battute e movimenti totali (rock e funk) ==')
    out['fill'] = {}
    for st in ('rock', 'funk'):
        for d in DRUMMERS:
            for f in (0.0, 0.25, 0.5, 0.75, 1.0):
                got = []
                for seed in range(1, 9):
                    got.append(fills(base(style=st, drummer=d, fill=f, seed=seed)))
                n = statistics.mean(len(g) for g in got)
                beats = statistics.mean(sum(x[1] for x in g) for g in got)
                out['fill'][f'{st}/{d}/f{f}'] = {'fills': round(n, 2), 'beats': round(beats, 2)}
            print(f'  {st:5s} {d:6s} ' + '  '.join(
                f"f{f}:{out['fill'][f'{st}/{d}/f{f}']['fills']:.1f}({out['fill'][f'{st}/{d}/f{f}']['beats']:.1f}mv)"
                for f in (0.0, 0.25, 0.5, 0.75, 1.0)))


def sec_drummers(out):
    print('\n== 5. distanza fra batteristi (0 = identici, 1 = niente in comune), stesse impostazioni ==')
    out['drummers'] = {}
    for st in ('rock', 'pop', 'funk', 'ballad', 'hiphop'):
        gen = {d: notes(base(style=st, drummer=d, humanizer=0.0, fill=0.5)) for d in DRUMMERS}
        ds = [distance(gen[a], gen[b]) for i, a in enumerate(DRUMMERS) for b in DRUMMERS[i + 1:]]
        out['drummers'][st] = {'min': round(min(ds), 3), 'mean': round(statistics.mean(ds), 3)}
        prof = {d: rhythm(gen[d]) for d in DRUMMERS}
        print(f'  {st:7s} distanza min {min(ds):.2f} media {statistics.mean(ds):.2f}')
        for d in DRUMMERS:
            print(f'      {d:6s} {prof[d]}')


def pad_grid(st, d, bars=16):
    """I 30 punti del pad (6 gradini x 5 forze) -> insieme dei colpi, senza fill ne' umanizzazione."""
    return {(i, j): frozenset(pattern_set(notes(base(style=st, drummer=d, complexity=i / (drummer.RUNGS - 1),
                                                     loudness=j / (drummer.LOUD_STEPS - 1), fill=0.0, humanizer=0.0),
                                                bars)))
            for i in range(drummer.RUNGS) for j in range(drummer.LOUD_STEPS)}


def sec_pad(out):
    print(f'\n== 6. pad: pattern davvero diversi sui {drummer.RUNGS}x{drummer.LOUD_STEPS} punti ==')
    out['pad'] = {}
    for st, d in (('rock', 'marco'), ('funk', 'anna'), ('pop', 'nico'), ('metal', 'sara'), ('afrobeat', 'luca')):
        grid = pad_grid(st, d)
        distinct = len(set(grid.values()))
        steps = sum(1 for i in range(drummer.RUNGS - 1) if grid[(i, 2)] != grid[(i + 1, 2)])
        vsteps = sum(1 for j in range(drummer.LOUD_STEPS - 1) if grid[(2, j)] != grid[(2, j + 1)])
        n = drummer.RUNGS * drummer.LOUD_STEPS
        out['pad'][f'{st}/{d}'] = {'distinct': distinct, 'points': n, 'cx_changes': steps, 'ld_changes': vsteps}
        print(f'  {st:8s} {d:6s} pattern diversi {distinct}/{n}, cambi lungo complessita\' {steps}/{drummer.RUNGS - 1}, '
              f'lungo forza {vsteps}/{drummer.LOUD_STEPS - 1}')


def sec_dyn(out):
    print('\n== 7. dinamica: velocity (min-max, std) e contrasto accento/debole sui piatti ==')
    out['dyn'] = {}
    for dyn in (0.0, 0.5, 1.0):
        for ld in (0.2, 0.6, 1.0):
            ns = notes(base(style='rock', drummer='marco', dynamics=dyn, loudness=ld, humanizer=0.0, ghosts=0,
                            complexity=0.0, fill=0.0))
            vs = [v for b, n, v in ns]
            hh = [(b, v) for b, n, v in ns if n in (42, 51, 46)]
            on = [v for b, v in hh if abs(b % 1) < 0.02]
            off = [v for b, v in hh if abs(b % 1 - 0.5) < 0.02]
            row = {'vel_min': min(vs), 'vel_max': max(vs), 'mean': round(statistics.mean(vs), 1),
                   'hh_on_off': round(statistics.mean(on) - statistics.mean(off), 1) if on and off else None}
            out['dyn'][f'd{dyn}/l{ld}'] = row
            print(f'  dinamica={dyn:.1f} forza={ld:.1f}  {row}')


def sec_simple(out):
    print('\n== 8. complessita\' 0 a ogni forza: profilo ritmico (tutti gli stili 4/4, batterista dello stile) ==')
    out['simple'] = {}
    for st in STYLES:
        rows = []
        for ld in (0.0, 0.5, 1.0):
            ns = notes(base(style=st, drummer=P.STYLES[st]['drummer'], complexity=0.0, loudness=ld, fill=0.0,
                            humanizer=0.0, ghosts=0.5))
            rows.append(rhythm(ns))
        out['simple'][st] = rows
        print(f'  {st:13s} ' + ' | '.join(
            f"hh{r['hats_sub']} gh{r['ghosts_per_bar']} syn{r['synco_per_bar']} kOff{r['kick_off_per_bar']} n{r['notes_per_bar']}"
            for r in rows))


SECTIONS = {'kit': sec_kit, 'ghost': sec_ghost, 'human': sec_human, 'fill': sec_fill, 'drummers': sec_drummers,
            'pad': sec_pad, 'dyn': sec_dyn, 'simple': sec_simple}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('sections', nargs='*', default=list(SECTIONS))
    ap.add_argument('--json')
    a = ap.parse_args()
    out = {}
    for name in a.sections:
        SECTIONS[name](out)
    if a.json:
        with open(a.json, 'w') as f:
            json.dump(out, f, indent=1)


if __name__ == '__main__':
    main()
