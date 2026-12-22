#!/usr/bin/env python3
"""Batteria della band dal vivo contro batterista del brano intero, sullo stesso pezzo.

Il batterista di una clip (drummer.py + drum_follow.build, "Segui" automatico) vede tutto il brano; la band
(band_player.py) genera la battuta b all'inizio della b-1 con un SongContext ridotto. Qui, sulla stessa tastiera:

1. il SongContext del brano intero, come lo costruisce l'app per una clip con follow 'auto' (drummer_clips:
   tutte le tracce tranne il canale 10, pedale del sustain; senza `ring` dei suoni) e la clip rigenerata
   (controllo: deve combaciare con la batteria del MIDI);
2. la band simulata DAL VIVO: BandPlayer con orologio finto, le note della tastiera date a on_input nel loro
   istante, e alla richiesta di ogni battuta (inizio della battuta prima, + --at) _auto_sections + _context +
   la batteria come in _gen_events;
3. la stessa band con band_context.LiveContext (note di tastiera e basso dal vivo, basso pianificato come
   bar_bass) che riempie il contesto: confronto campo per campo prima/dopo contro il brano intero, e la batteria
   generata (fill, crash, cassa, rullante) contro quella della clip.

Uso: python3 tools/band_vs_drummer.py [--mid F] [--state F] [--at 0.0] [--top 12] [--listen 0.5]
"""

import argparse
import copy
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'home', 'matteo', 'matsynth_web'))

import mido  # noqa: E402

import band_context  # noqa: E402
import band_player  # noqa: E402
import drum_follow  # noqa: E402
import drummer  # noqa: E402

BACKUP = os.path.expanduser('~/matsynth_claude_backup')
MID = os.path.join(BACKUP, 'jam_band_2212_salvata_da_claude.mid')
STATE = os.path.join(BACKUP, 'daw_state_2212.json')
KEYS, BASS, DRUMS = 3, 1, 9
KICK, SNARE = {35, 36}, {37, 38, 40}
CRASH = {49, 57, 55, 52}
TOMS = {41, 43, 45, 47, 48, 50}
GEN_DELAY = 0.01         # quarti: band-gen chiede la battuta poco dopo l'inizio di quella prima (mai sul bordo)


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def load_mid(path):
    """{canale: [(nota, vel, inizio, fine)]}, {canale: [(giu', su)]}, [(battito, nota, vel)] della batteria,
    [(battito, canale, genere, nota, vel)] in ordine (genere 1 on, 0 off, 2 pedale), bpm."""
    m = mido.MidiFile(path)
    tpb = m.ticks_per_beat
    bpm = 120.0
    notes, pedal, drums, raw = {}, {}, [], []
    for tr in m.tracks:
        t, on, down = 0, {}, None
        for msg in tr:
            t += msg.time
            b = t / tpb
            if msg.type == 'set_tempo':
                bpm = mido.tempo2bpm(msg.tempo)
            elif msg.type == 'note_on' and msg.velocity:
                on[(msg.channel, msg.note)] = (b, msg.velocity)
                if msg.channel == DRUMS:
                    drums.append((b, msg.note, msg.velocity))
                else:
                    raw.append((b, msg.channel, 1, msg.note, msg.velocity))
            elif msg.type in ('note_on', 'note_off'):
                k = (msg.channel, msg.note)
                if k in on:
                    s, v = on.pop(k)
                    notes.setdefault(msg.channel, []).append((msg.note, v, s, b))
                    if msg.channel != DRUMS:
                        raw.append((b, msg.channel, 0, msg.note, 0))
            elif msg.type == 'control_change' and msg.control == 64 and msg.channel != DRUMS:
                raw.append((b, msg.channel, 2, 64, msg.value))
                if msg.value >= 64 and down is None:
                    down = b
                elif msg.value < 64 and down is not None:
                    pedal.setdefault(msg.channel, []).append((down, b))
                    down = None
    raw.sort(key=lambda e: (e[0], e[2]))          # a parita' di istante prima le note-off
    return {ch: sorted(n, key=lambda x: x[2]) for ch, n in notes.items()}, pedal, sorted(drums), raw, bpm


def note_ons(events, lo=None, hi=None):
    out = [(b, d[1], d[2]) for b, d in events if (d[0] & 0xF0) == 0x90 and d[2] > 0]
    if lo is not None:
        out = [e for e in out if lo - 1e-6 <= e[0] < hi - 1e-6]
    return out


def bar_stats(hits, b, L):
    """Conti della batteria nella battuta b: note, cassa, rullante forte, crash, tom, fill a fine battuta."""
    lo = b * L
    mine = [(t - lo, n, v) for t, n, v in hits if lo - 1e-6 <= t < lo + L - 1e-6]
    end = [(p, n, v) for p, n, v in mine if p >= L - 2]
    fill = any(n in TOMS for _p, n, _v in end) or sum(1 for _p, n, v in end if n in SNARE and v >= 70) >= 4
    return {'notes': len(mine), 'kick': sum(1 for _p, n, _v in mine if n in KICK),
            'snare': sum(1 for _p, n, v in mine if n in SNARE and v >= 60),
            'crash': sum(1 for _p, n, _v in mine if n in CRASH), 'toms': sum(1 for _p, n, _v in mine if n in TOMS),
            'fill': fill}


def tail_class(t):
    return 'respira' if t >= 1.5 else ('fitta' if t < 0.6 else 'media')


def freeze(ctx, b):
    """Le funzioni del contesto della band leggono lo stato vivo (pigre): per il confronto si fotografano i valori
    al momento della generazione."""
    e = {k: ctx.bar_energy(k) for k in range(b - 8, b + 6)}
    t, u, bs = ctx.bar_tail(b), ctx.bar_busy(b), ctx.bar_bass(b)
    ctx.bar_energy = lambda k: e.get(k, 0.0)                     # noqa: E731
    ctx.bar_tail = lambda k: t if k == b else 4.0                # noqa: E731
    ctx.bar_busy = lambda k: u if k == b else 0                  # noqa: E731
    ctx.bar_bass = lambda k: bs if k == b else ()                # noqa: E731
    return ctx


def ev_match(a, b, tol=0.13):
    """Quanti eventi di a hanno un compagno in b (per tempo)."""
    return sum(1 for x in a if any(abs(x - y) <= tol for y in b))


LIVE_UP, LIVE_DOWN, LIVE_INTRO_IN, LIVE_INTRO_OUT = 0.10, -0.02, -0.30, -0.15


def auto_sections(shifts, n_bars, min_bars=4):
    """Le sezioni automatiche di band_player._auto_eval (follow) con `shifts[b]` = band_context.shift() alla
    richiesta della battuta b: l'ingresso e si decide alla richiesta di e-2."""
    changes, hist = [(0, 'verse')], []
    for e in range(1, n_bars):
        sh = shifts.get(e - 2)
        if sh is None:
            continue
        hist = (hist + [sh])[-2:]
        last, sec = changes[-1]
        new = None
        if e % min_bars == 0 and e - last >= min_bars:
            if sec == 'verse':
                if len(hist) == 2 and min(hist) > LIVE_UP:
                    new = 'chorus'
                elif sh < LIVE_INTRO_IN:
                    new = 'intro'
            elif sec == 'chorus':
                if sh < LIVE_DOWN:
                    new = 'verse'
            elif sh > LIVE_INTRO_OUT:
                new = 'verse'
        if new is not None and new != sec:
            changes.append((e, new))
    return changes


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--mid', default=MID)
    ap.add_argument('--state', default=STATE)
    ap.add_argument('--at', type=float, default=0.0, help='quando band-gen genera, frazione della battuta prima')
    ap.add_argument('--listen', type=float, default=0.5)
    ap.add_argument('--top', type=int, default=12)
    args = ap.parse_args()

    notes, pedal, ref_drums, raw, bpm = load_mid(args.mid)
    clip = json.load(open(args.state))['data']['clips'][str(DRUMS)][0]
    s = {k: v for k, v in clip['drums'].items() if k != 'locked'}
    shape = drummer.drum_meter(4, 4)
    L = shape.bar
    q = float(L * shape.scale)

    # ── 1. il brano intero ──
    source = {ch: n for ch, n in notes.items() if ch != DRUMS}
    t0 = time.perf_counter()
    full = drum_follow.build(source, L, None, pedal, None)
    t_build = time.perf_counter() - t0
    clip_ev = drummer.generate_in(shape, s, clip['start_beat'], clip['end_beat'], bpm, DRUMS, None, None, True, full)
    clip_hits = note_ons(clip_ev)
    ref_set = {(round(t, 1), n) for t, n, _v in ref_drums}
    got_set = {(round(t, 1), n) for t, n, _v in clip_hits}
    n_bars = len(full.energy) - 1
    print(f'Brano: {bpm:.0f} BPM, {n_bars} battute, tastiera {len(notes.get(KEYS, []))} note, '
          f'basso {len(notes.get(BASS, []))}, batteria nel MIDI {len(ref_drums)}')
    print(f'Clip rigenerata: {len(clip_hits)} note, combaciano con il MIDI {len(ref_set & got_set)}/{len(ref_set)} '
          f'(build del brano intero {t_build * 1000:.1f} ms)')
    print(f'Brano intero: media energia {full.mean_energy:.2f}, cambi {len(full.changes)}, ritornelli '
          f'{len(full.lifted)} battute, colpi d\'insieme {len(full.hits)}, stacchi {len(full.stops)}, '
          f'vuoti {len(full.gaps)}')

    # basso per battuta (passi da sedicesimo), come drum_follow
    bass_steps = {}
    for n, v, st, e in notes.get(BASS, []):
        b = int(st // L)
        bass_steps.setdefault(b, set()).add(int(round((st - b * L) * 4)))

    # ── 2-3. la band dal vivo, prima e dopo ──
    clock = Clock()
    bp = band_player.BandPlayer(lambda tr, m: None, clock=clock)
    bp.configure(bpm=bpm, drum_settings=s, listen=args.listen, drum_mode='follow')
    bp.anchor = clock.t
    lc = band_context.LiveContext(L, shape.scale)
    base_ctx, live_ctx, base_drums, live_drums, live_flat, oracle = {}, {}, {}, {}, {}, {}
    gen_at = {b: (b - 1 + args.at) * q + GEN_DELAY for b in range(1, n_bars)}
    stops_fired, shifts = [], {}
    timeline = [(t, 0, e) for e in raw for t in (e[0],)]
    timeline += [(t, 1, b) for b, t in gen_at.items()]
    poll = 0.0
    end_t = n_bars * q
    while poll < end_t:
        timeline.append((poll, 2, None))
        poll += 0.125
    timeline.sort(key=lambda x: (x[0], x[1]))
    msg_of = {1: lambda e: mido.Message('note_on', note=e[3], velocity=e[4]),
              0: lambda e: mido.Message('note_off', note=e[3]),
              2: lambda e: mido.Message('control_change', control=64, value=e[4])}
    note_cost = []
    for t, kind, e in timeline:
        clock.t = bp.anchor + t * bp.q
        if kind == 0:
            ch, typ = e[1], e[2]
            if ch == KEYS:
                bp.on_input(msg_of[typ](e))
                bp._take_input()
            part = 'keys' if ch == KEYS else 'bass'
            c0 = time.perf_counter()
            if typ == 1:
                lc.note_on(t, e[3], e[4], part)
            elif typ == 0:
                lc.note_off(t, e[3], part)
            elif ch == KEYS:
                lc.pedal(t, e[4] >= 64)
            note_cost.append(time.perf_counter() - c0)
        elif kind == 2:
            got = lc.stop_poll(t)
            if got:
                stops_fired.append((t, got))
        else:
            b = e
            bp._auto_sections(b, clock.t)
            ctx = bp._context(b)
            st, prev, nxt = bp._bar_settings(b), bp._bar_settings(b - 1), bp._bar_settings(b + 1)
            base_drums[b] = note_ons(drummer.generate_in(shape, st, b * q, (b + 1) * q, bpm, DRUMS, prev, nxt,
                                                         True, ctx))
            base_ctx[b] = freeze(ctx, b)
            ctx2 = bp._context(b)
            lc.fill_context(ctx2, b, t)
            shifts[b] = lc.shift()
            live_drums[b] = note_ons(drummer.generate_in(shape, st, b * q, (b + 1) * q, bpm, DRUMS, prev, nxt,
                                                         True, ctx2))
            live_ctx[b] = freeze(ctx2, b)
            # dopo, senza le sezioni della band (forza solo dal contesto, come il batterista)
            ctx3 = drum_follow.SongContext(L)
            ctx3.first_onset = 0.0
            lc.fill_context(ctx3, b, t)
            live_flat[b] = note_ons(drummer.generate_in(shape, s, b * q, (b + 1) * q, bpm, DRUMS, s, s, True, ctx3))
            oracle[b] = note_ons(drummer.generate_in(shape, s, b * q, (b + 1) * q, bpm, DRUMS, s, s, True, full))
            lc.bar_bass(b, bass_steps.get(b, ()))     # il basso della battuta, pianificato dopo la batteria

    bars = sorted(base_ctx)
    sections = list(bp._changes)

    # ── confronto del contesto ──
    def player(ctx, sett=s):
        return drummer._Player(drummer.normalize_settings(sett), L, ctx, shape.feel, shape)

    pf = player(full)
    rows = {}
    for name, ctxs in (('prima', base_ctx), ('dopo', live_ctx)):
        r = {'E': [], 'loud': [], 'lev': 0, 'tail': [], 'tailc': 0, 'chg_tp': 0, 'chg_fp': 0, 'chg_fn': 0,
             'lift': 0, 'hit_tp': 0, 'hit_fp': 0, 'hit_fn': 0, 'bass': [], 'mean': []}
        for b in bars:
            c = ctxs[b]
            r['E'].append(abs(c.bar_energy(b) - full.bar_energy(b)))
            r['mean'].append(abs(c.mean_energy - full.mean_energy))
            lo_b = player(c).loudness(b)
            r['loud'].append(abs(lo_b - pf.loudness(b)))
            r['lev'] += drummer.loud_step(lo_b) == pf.ld(b)
            r['tail'].append(abs(c.bar_tail(b) - full.bar_tail(b)))
            r['tailc'] += tail_class(c.bar_tail(b)) == tail_class(full.bar_tail(b))
            fc, lcg = (b + 1) in full.changes, (b + 1) in c.changes
            r['chg_tp'] += fc and lcg
            r['chg_fp'] += lcg and not fc
            r['chg_fn'] += fc and not lcg
            r['lift'] += (b in c.lifted) == (b in full.lifted)
            fh = [h[0] for h in full.hits if b * L <= h[0] < (b + 1) * L]
            lh = [h[0] for h in c.hits if b * L <= h[0] < (b + 1) * L]
            tp = ev_match(lh, fh)
            r['hit_tp'] += tp
            r['hit_fp'] += len(lh) - tp
            r['hit_fn'] += len(fh) - ev_match(fh, lh)
            a, bb = set(c.bar_bass(b)) if c.has_bass else set(), set(full.bar_bass(b))
            r['bass'].append(len(a & bb) / len(a | bb) if a | bb else 1.0)
        rows[name] = r
    n = len(bars)
    print(f'\nContesto, battute {bars[0]}-{bars[-1]} ({n}), generazione a {args.at:.2f} della battuta prima, '
          f'listen {args.listen}:')
    print(f"{'campo':34s} {'prima':>10s} {'dopo':>10s}")

    def line(label, f, fmt='{:.3f}'):
        print(f'{label:34s} {fmt.format(f(rows["prima"])):>10s} {fmt.format(f(rows["dopo"])):>10s}')
    line('energia battuta |errore| medio', lambda r: statistics.mean(r['E']))
    line('energia media |errore|', lambda r: statistics.mean(r['mean']))
    line('forza batterista |errore| medio', lambda r: statistics.mean(r['loud']))
    line('livello forza (pp..ff) uguale %', lambda r: 100.0 * r['lev'] / n, '{:.0f}')
    line('tail |errore| medio (movimenti)', lambda r: statistics.mean(r['tail']))
    line('tail classe uguale %', lambda r: 100.0 * r['tailc'] / n, '{:.0f}')
    line('cambi b+1 presi/falsi/persi', lambda r: f"{r['chg_tp']}/{r['chg_fp']}/{r['chg_fn']}", '{}')
    line('ritornello (lifted) uguale %', lambda r: 100.0 * r['lift'] / n, '{:.0f}')
    line('colpi d\'insieme presi/falsi/persi', lambda r: f"{r['hit_tp']}/{r['hit_fp']}/{r['hit_fn']}", '{}')
    line('basso (Jaccard passi) medio', lambda r: statistics.mean(r['bass']))

    # ── confronto della batteria ──
    clip_bar = {b: bar_stats(clip_hits, b, L) for b in bars}
    print('\nBatteria per battuta contro la clip del batterista (media |differenza|, fill/crash: battute uguali %):')
    print(f"{'':22s} {'note':>6s} {'cassa':>6s} {'rull.':>6s} {'crash':>6s} {'fill%':>6s} {'crash%':>7s} "
          f"{'fill tot':>8s} {'crash tot':>9s}")
    tot = lambda st, k: sum(st[b][k] for b in bars)     # noqa: E731
    print(f"{'clip (brano intero)':22s} {'':>6s} {'':>6s} {'':>6s} {'':>6s} {'':>6s} {'':>7s} "
          f"{tot(clip_bar, 'fill'):8d} {tot(clip_bar, 'crash'):9d}")
    for label, src in (('oracolo per battuta', oracle), ('band prima', base_drums), ('band dopo', live_drums),
                       ('band dopo, senza sez.', live_flat)):
        st = {b: bar_stats(src[b], b, L) for b in bars}
        d = {k: statistics.mean(abs(st[b][k] - clip_bar[b][k]) for b in bars) for k in ('notes', 'kick', 'snare',
                                                                                         'crash')}
        fill_eq = 100.0 * sum(st[b]['fill'] == clip_bar[b]['fill'] for b in bars) / n
        crash_eq = 100.0 * sum((st[b]['crash'] > 0) == (clip_bar[b]['crash'] > 0) for b in bars) / n
        print(f"{label:22s} {d['notes']:6.1f} {d['kick']:6.2f} {d['snare']:6.2f} {d['crash']:6.2f} {fill_eq:6.0f} "
              f"{crash_eq:7.0f} {tot(st, 'fill'):8d} {tot(st, 'crash'):9d}")

    # ── dove divergono di piu' (band prima contro clip) e perche' ──
    def dist(a, b2):
        sa = {(round(t * 4) / 4, n) for t, n, _v in a}
        sb = {(round(t * 4) / 4, n) for t, n, _v in b2}
        return len(sa ^ sb) / max(1, len(sa | sb))
    clip_in = {b: [h for h in clip_hits if b * L <= h[0] < (b + 1) * L] for b in bars}
    print('\nDistanza media dalla clip (note diverse / note, 0 = uguali) per battuta:')
    for label, src in (('oracolo per battuta', oracle), ('band prima', base_drums), ('band dopo', live_drums),
                       ('band dopo, senza sez.', live_flat)):
        print(f'  {label:24s} {statistics.mean(dist(src[b], clip_in[b]) for b in bars):.3f}')
    # Cosa pesa: il contesto del brano intero con UN campo preso dal vivo (stime di band_context) o tolto.
    fields = {
        'energia + media': ('bar_energy', 'mean_energy'),
        'tail': ('bar_tail',),
        'basso': ('bar_bass', 'has_bass'),
        'colpi d\'insieme': ('hits',),
        'cambi di sezione': ('changes',),
        'ritornelli (lifted)': ('lifted',),
    }
    print('Il brano intero con UN campo come lo vede la band (distanza dalla clip; oracolo = '
          f'{statistics.mean(dist(oracle[b], clip_in[b]) for b in bars):.3f}):')
    print(f"  {'campo':24s} {'prima':>7s} {'dopo':>7s}")
    for label, names in fields.items():
        d = {}
        for tag, ctxs in (('prima', base_ctx), ('dopo', live_ctx)):
            d[tag] = []
            for b in bars:
                c = copy.copy(full)
                for nm in names:
                    setattr(c, nm, getattr(ctxs[b], nm))
                ev = note_ons(drummer.generate_in(shape, s, b * q, (b + 1) * q, bpm, DRUMS, s, s, True, c))
                d[tag].append(dist(ev, clip_in[b]))
        print(f"  {label:24s} {statistics.mean(d['prima']):7.3f} {statistics.mean(d['dopo']):7.3f}")
    worst = sorted(bars, key=lambda b: -dist(base_drums[b], [h for h in clip_hits if b * L <= h[0] < (b + 1) * L]))
    print(f'\nLe {args.top} battute piu\' diverse (band prima contro clip) e perche\':')
    for b in worst[:args.top]:
        cb = base_ctx[b]
        why = []
        if abs(player(cb).loudness(b) - pf.loudness(b)) > 0.12:
            why.append(f'forza {player(cb).loudness(b):.2f} contro {pf.loudness(b):.2f}')
        if (b + 1) in full.changes and (b + 1) not in cb.changes:
            why.append(f'cambio di sezione a {b + 1} ({full.changes[b + 1]:+d}): fill d\'ingresso perso')
        if (b + 1) in cb.changes and (b + 1) not in full.changes:
            why.append(f'sezione della band a {b + 1} non nel brano')
        fh = [h for h in full.hits if b * L <= h[0] < (b + 1) * L]
        if fh:
            why.append(f'{len(fh)} colpi d\'insieme (crash+cassa) che la band non sa')
        if (b in full.lifted) != (b in cb.lifted):
            why.append('ride/ritornello diverso')
        if tail_class(cb.bar_tail(b)) != tail_class(full.bar_tail(b)):
            why.append(f'tail {cb.bar_tail(b):.1f} contro {full.bar_tail(b):.1f}')
        if len(set(full.bar_bass(b))) >= 2 and not cb.has_bass:
            why.append('cassa non segue il basso')
        cs, bs = clip_bar[b], bar_stats(base_drums[b], b, L)
        print(f"  battuta {b:3d}: distanza {dist(base_drums[b], [h for h in clip_hits if b * L <= h[0] < (b + 1) * L]):.2f} "
              f"(clip fill {int(cs['fill'])} crash {cs['crash']}, band fill {int(bs['fill'])} crash {bs['crash']}) "
              f"- {'; '.join(why) or 'scelte casuali diverse (stesso contesto)'}")

    # sezioni automatiche con lo spostamento di band_context (energia prevista - media) al posto di _live_shift
    live_secs = auto_sections(shifts, n_bars)

    def chorus_bars(changes):
        out, cur = set(), 'verse'
        ch = dict(changes)
        for b in range(n_bars):
            cur = ch.get(b, cur)
            if cur == 'chorus':
                out.add(b)
        return out
    for label, chg in (('band (_live_shift)', sections), ('band_context.shift()', live_secs)):
        cb = chorus_bars(chg)
        agree = 100.0 * sum((b in cb) == (b in full.lifted) for b in bars) / n
        print(f'Sezioni {label}: ritornello = sezione sollevata del brano intero nel {agree:.0f}% delle battute; '
              f'{chg}')
    print(f'\nSezioni decise dalla band (follow): {sections}')
    print(f'Stacchi suonati adesso segnalati da stop_poll (falsi: il brano non ne ha): {len(stops_fired)} '
          f'{[round(x[0], 2) for x in stops_fired[:8]]}')
    cost = sorted(lc.cost)
    print(f'Costo fill_context: mediana {statistics.median(cost) * 1e3:.3f} ms, p99 '
          f'{cost[int(0.99 * (len(cost) - 1))] * 1e3:.3f} ms, max {cost[-1] * 1e3:.3f} ms '
          f'({len(cost)} chiamate); note_on/off/pedal mediana {statistics.median(note_cost) * 1e6:.1f} us')


if __name__ == '__main__':
    main()
