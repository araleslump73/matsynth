#!/usr/bin/env python3
"""Banco di prova della band dal vivo (fase A del piano "Band dal vivo"): si puo' fare bene sul Pi Zero 2 W?

Non suona niente e non tocca l'app: importa band_player & co. da --app-dir (una copia di matsynth_web) e misura
1. il costo di drummer.generate_in per UNA battuta, per stile, in 4/4 e 7/8;
2. una band che suona --seconds secondi su accordi "umani" finti (in anticipo/ritardo sul movimento, legati,
   rivolti, settime, melodia sopra): scarto degli invii dalla griglia, accordo in ritardo -> basso, accordi
   giusti sul movimento, CPU (% di un core) e RAM in piu';
3. con --gil-load, le stesse misure con un thread Python sempre occupato nello stesso processo (il caso peggiore
   della band dentro l'app, dove Flask e il resto si contendono il GIL);
4. con --xrun-url, gli xrun di JACK prima e dopo (es. http://localhost:5000/api/fx/load).

Uscita: una tabella con i limiti del piano e PASSA/NON PASSA, piu' --json per i numeri grezzi.

Uso sul Pi:  python3 band_bench.py --app-dir /tmp/bandbench --seconds 600 [--gil-load] [--xrun-url URL]
"""

import argparse
import json
import os
import sys
import time
import urllib.request

LIMITS = {
    'gen_p99_ms': 25.0,
    'jitter_p99_ms': 3.0,
    'jitter_max_ms': 8.0,
    'late_fix_max_ms': 15.0,
    'cpu_pct': 5.0,
    'ram_mb': 10.0,
    'accuracy_pct': 90.0,
}


def rss_kb():
    with open('/proc/self/status') as f:
        for line in f:
            if line.startswith('VmRSS:'):
                return int(line.split()[1])
    return 0


def pct(values, p):
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(round(p / 100.0 * (len(v) - 1))))]


def xruns(url):
    if not url:
        return None
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            return json.loads(r.read().decode()).get('xruns')
    except Exception:
        return None


# ── 1. costo della batteria ───────────────────────────────────────────
def bench_generate(drummer, P, bars=24):
    out = {}
    worst = []
    for num, den in ((4, 4), (7, 8)):
        shape = drummer.drum_meter(num, den)
        bar_q = num * 4.0 / den
        for style in sorted(P.STYLES):
            s = drummer.normalize_settings({'style': style, 'follow': 'none', 'intro': 'none', 'ending': 'none',
                                            'complexity': 0.7, 'fill': 0.7})
            times = []
            for bar in range(bars):
                t0 = time.perf_counter()
                drummer.generate_in(shape, s, bar * bar_q, (bar + 1) * bar_q, 120.0, 9, s, s, False, None)
                times.append(time.perf_counter() - t0)
            times = times[1:]                       # la prima carica il database
            out[f'{style} {num}/{den}'] = (pct(times, 50) * 1000, pct(times, 99) * 1000, max(times) * 1000)
            worst.extend(times)
    return out, worst


def verdict(value, limit, lower_is_better=True):
    if value is None:
        return '—'
    ok = value <= limit if lower_is_better else value >= limit
    return 'PASSA' if ok else 'NON PASSA'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--app-dir', default=os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo',
                                                      'matsynth_web'))
    ap.add_argument('--seconds', type=float, default=120.0)
    ap.add_argument('--bpm', type=float, default=110.0)
    ap.add_argument('--style', default='rock')
    ap.add_argument('--bass-style', default='root5')
    ap.add_argument('--instrument', default='pad', help="pad | piano | none")
    ap.add_argument('--no-answer', action='store_true', help="senza risposta alle frasi")
    ap.add_argument('--gil-load', action='store_true')
    ap.add_argument('--xrun-url', default='')
    ap.add_argument('--json', default='')
    ap.add_argument('--skip-gen', action='store_true')
    a = ap.parse_args()

    sys.path.insert(0, os.path.abspath(a.app_dir))
    import mido
    import drummer
    import drum_patterns as P
    # quello che l'app ha gia' in memoria (mido, batterista col suo database) non conta come RAM della band
    s0 = drummer.normalize_settings({'style': 'rock'})
    drummer.generate_in(drummer.drum_meter(4, 4), s0, 0, 4, 120.0)
    rss0 = rss_kb()
    import band_player
    from band_diag import run_band

    x0 = xruns(a.xrun_url)
    if a.skip_gen:
        gen, worst = {}, [0.0]
    else:
        gen, worst = bench_generate(drummer, P)
    gen_p99 = pct(worst, 99) * 1000
    print(f'Batteria, 1 battuta: p50 {pct(worst, 50) * 1000:.2f} ms  p99 {gen_p99:.2f} ms  '
          f'max {max(worst) * 1000:.2f} ms  ({len(worst)} battute, {len(gen)} stili x metro)')
    slow = sorted(gen.items(), key=lambda kv: -kv[1][1])[:5]
    for name, (p50, p99, mx) in slow:
        print(f'   piu\' lenti: {name:24s} p50 {p50:6.2f}  p99 {p99:6.2f}  max {mx:6.2f} ms')

    res = {'generate': {'p99_ms': round(gen_p99, 2), 'per_style': gen}}
    runs = [('normale', False)] + ([('GIL occupato', True)] if a.gil_load else [])
    for label, gl in runs:
        print(f'\nBand {a.seconds:.0f} s a {a.bpm:.0f} BPM ({label})...', flush=True)
        st = run_band(a.seconds, a.bpm, a.style, gl, a.bass_style,
                      None if a.instrument == 'none' else a.instrument, not a.no_answer)
        res[label] = st
    ram_mb = (rss_kb() - rss0) / 1024.0
    x1 = xruns(a.xrun_url)
    res['ram_mb'] = round(ram_mb, 1)
    res['xruns'] = None if x0 is None or x1 is None else x1 - x0

    st = res['normale']
    rows = [
        ('Batteria 1 battuta p99 (ms)', round(gen_p99, 2), LIMITS['gen_p99_ms'], True),
        ('Scarto invii p99 (ms)', st['jitter_ms']['p99'], LIMITS['jitter_p99_ms'], True),
        ('Scarto invii max (ms)', st['jitter_ms']['max'], LIMITS['jitter_max_ms'], True),
        ('Accordo in ritardo -> basso max (ms)', st['late_fix_ms']['max'], LIMITS['late_fix_max_ms'], True),
        ('CPU in piu\' (% di un core)', st['cpu_pct'], LIMITS['cpu_pct'], True),
        ('RAM in piu\' (MB)', res['ram_mb'], LIMITS['ram_mb'], True),
        ('Basso giusto sul movimento, ruolo root (%)', st['accuracy_pct'], LIMITS['accuracy_pct'], False),
    ]
    if a.gil_load:
        g = res['GIL occupato']
        rows += [('Scarto p99 col GIL occupato (ms)', g['jitter_ms']['p99'], LIMITS['jitter_p99_ms'], True),
                 ('Scarto max col GIL occupato (ms)', g['jitter_ms']['max'], LIMITS['jitter_max_ms'], True)]
    print('\n| Misura | Valore | Limite | Esito |\n| --- | --- | --- | --- |')
    for name, v, lim, low in rows:
        print(f'| {name} | {v} | {"≤" if low else "≥"} {lim} | {verdict(v, lim, low)} |')
    print(f'| xrun JACK durante la prova | {res["xruns"]} | 0 | '
          f'{"—" if res["xruns"] is None else ("PASSA" if res["xruns"] == 0 else "NON PASSA")} |')
    for label, _ in runs:
        r = res[label]
        print(f'{label}: invii oltre 3 ms {r["over_3ms"]}, oltre 8 ms {r["over_8ms"]} su {r["events"]}; '
              f'GC {r["gc"]["n"]} raccolte (gen2 {r["gc"]["gen2"]}), la piu\' lunga {r["gc"]["max_ms"]} ms')
    print(f'\nBasso {a.bass_style}, strumento {a.instrument}, risposta {"no" if a.no_answer else "si"}; '
          f'piano basso+strumento per battuta p99 {st["plan_ms"]["p99"]} ms, risposte {st["answers"]}, '
          f'messaggi per parte {st["sent_by_part"]}')
    print(f'Accordi decisi: {st["chords"]}, correzioni in ritardo: {st["late_fix_ms"]["n"]}, '
          f'colpi di batteria arrivati tardi: {st["stale_gen"]}, movimenti controllati: {st["beats_checked"]}')
    print(f'Contesto batteria dal vivo (band_context) per battuta p99 {st["context_ms"]["p99"]} ms, '
          f'max {st["context_ms"]["max"]} ms; stacchi riconosciuti {st["stops"]}')
    if a.json:
        with open(a.json, 'w') as f:
            json.dump(res, f, indent=1, default=str)


if __name__ == '__main__':
    main()
