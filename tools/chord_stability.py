#!/usr/bin/env python3
"""Stabilita' degli accordi dal vivo (chord_live.ChordTracker) sul suonato VERO dell'utente.

Fa scorrere la traccia della tastiera di un MIDI salvato dalla band (jam) nel ChordTracker con un orologio
simulato, come band_player._decide: update(t, beat_phase) appena ready(t) e' vero (al `due()` esatto o alla nota
dopo), beat_phase dalla griglia del tempo del file. Riporta:
- cambi d'accordo al minuto (quelli che update restituisce, come li conta la band, e quelli del nome mostrato);
- sfarfallii: nome mostrato che dura meno di un movimento;
- cambi di solo suffisso (stessa fondamentale, stesso basso);
- cambi che durano >= 2 movimenti (i "veri"), da confrontare fra due versioni;
- istogramma degli accordi (nome mostrato, pesato col tempo).

Con --module si prova un'altra copia di chord_live.py (per il confronto prima/dopo); con --dump la sequenza.

Uso:  python3 tools/chord_stability.py [--midi FILE] [--module chord_live.py] [--dump] [--json]
"""

import argparse
import importlib.util
import json
import os
import sys
from collections import Counter

import mido

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, '..', 'home', 'matteo', 'matsynth_web')
DEFAULT_MIDI = os.path.expanduser('~/matsynth_claude_backup/jam_band_2212_salvata_da_claude.mid')


def load_module(path):
    spec = importlib.util.spec_from_file_location('chord_live_under_test', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_midi(path, track_name=None):
    """-> (eventi della tastiera [(t, tipo, a, b)], secondi per movimento, note del basso della band [(t, nota)])."""
    mf = mido.MidiFile(path)
    tempo = 500000
    for tr in mf.tracks:
        for m in tr:
            if m.type == 'set_tempo':
                tempo = m.tempo
                break
    spb = tempo / 1e6

    def abs_events(tr):
        tick = 0
        for m in tr:
            tick += m.time
            yield tick * spb / mf.ticks_per_beat, m

    def notes(tr):
        return sum(1 for m in tr if m.type == 'note_on' and m.velocity)

    def is_drum(tr):
        return any(getattr(m, 'channel', None) == 9 for m in tr)

    keys = bass = None
    if track_name:
        keys = next(tr for tr in mf.tracks if tr.name == track_name)
    for tr in mf.tracks:
        if tr.name.lower().startswith(('bass', 'basso')):
            bass = tr
    if keys is None:
        cands = [tr for tr in mf.tracks if not is_drum(tr) and tr is not bass]
        keys = max(cands, key=notes)
    ev = []
    for t, m in abs_events(keys):
        if m.type == 'note_on' and m.velocity:
            ev.append((t, 'on', m.note, m.velocity))
        elif m.type in ('note_on', 'note_off'):
            ev.append((t, 'off', m.note, 0))
        elif m.type == 'control_change' and m.control == 64:
            ev.append((t, 'ped', m.value >= 64, 0))
    bass_notes = [(t, m.note) for t, m in abs_events(bass) if m.type == 'note_on' and m.velocity] if bass else []
    return ev, spb, bass_notes


def simulate(C, ev, spb):
    """-> lista dei cambi [(t, Chord)] restituiti da update, e durata del brano."""
    tr = C.ChordTracker()
    out = []
    now = [0.0]                 # orologio: non torna indietro (una nota lasciata fa decidere subito, non nel passato)

    def run_until(limit):
        # strettamente prima: le note dello stesso istante (stesso tick) la band le prende insieme dall'inbox
        while True:
            at = tr.due()
            if at is None or at >= limit:
                return
            t = max(at, now[0])
            now[0] = t
            ch = tr.update(t, t / spb)   # come band_player: il battito dalla griglia (la fase e' % 1)
            if ch is not None:
                out.append((t, ch))

    for t, kind, a, b in ev:
        run_until(t)
        now[0] = max(now[0], t)
        if kind == 'on':
            tr.note_on(a, b, t)
        elif kind == 'off':
            tr.note_off(a, t)
        else:
            tr.set_pedal(a, t)
    end = ev[-1][0] + 2.0 if ev else 0.0
    run_until(end + 1.0)
    return out, end


def analyse(C, changes, end, spb, bass_notes):
    # nome mostrato: chord_name(current) dopo ogni cambio; si tengono solo i cambi di nome
    shown = []
    for t, ch in changes:
        name = C.chord_name(ch)
        if not shown or shown[-1][1] != name:
            shown.append((t, name, ch))
    minutes = end / 60.0
    durs = [(shown[i + 1][0] if i + 1 < len(shown) else end) - shown[i][0] for i in range(len(shown))]
    flicker = sum(1 for d in durs[:-1] if d < spb)
    suffix_only = 0
    for i in range(1, len(shown)):
        a, b = shown[i - 1][2], shown[i][2]
        if a.root == b.root and a.bass == b.bass and a.suffix != b.suffix:
            suffix_only += 1
    hist = Counter()
    for (t, name, ch), d in zip(shown, durs):
        hist[name] += d
    # cambi "veri": l'accordo per la band (fondamentale + famiglia) che resta >= 2 movimenti
    keyed = []
    for t, ch in changes:
        k = (ch.root, C.FAMILY[ch.suffix])
        if not keyed or keyed[-1][1] != k:
            keyed.append((t, k))
    kd = [(keyed[i + 1][0] if i + 1 < len(keyed) else end) - keyed[i][0] for i in range(len(keyed))]
    real = [(t, k) for (t, k), d in zip(keyed, kd) if d >= 2 * spb]
    key_flicker = sum(1 for d in kd[:-1] if d < spb)
    # basso della band (registrato dal vivo con la versione di allora): quanti suoi colpi cadono su una nota
    # dell'accordo mostrato in quell'istante (indicativo, non e' la verita')
    agree = tot = 0
    j = -1
    for t, n in bass_notes:
        while j + 1 < len(shown) and shown[j + 1][0] <= t:
            j += 1
        if j < 0:
            continue
        tot += 1
        ch = shown[j][2]
        if n % 12 in ch.tones or n % 12 == ch.bass:
            agree += 1
    return {
        'minutes': round(minutes, 2),
        'updates': len(changes),
        'updates_per_min': round(len(changes) / minutes, 1),
        'name_changes': len(shown) - 1,
        'name_changes_per_min': round((len(shown) - 1) / minutes, 1),
        'flicker_lt_1_beat': flicker,
        'suffix_only': suffix_only,
        'band_changes': len(keyed) - 1,
        'band_flicker_lt_1_beat': key_flicker,
        'real_ge_2_beats': len(real),
        'bass_agree_pct': round(100.0 * agree / tot, 1) if tot else None,
        'hist': [(n, round(s, 1)) for n, s in hist.most_common(20)],
        '_shown': shown, '_real': real, '_durs': durs,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--midi', default=DEFAULT_MIDI)
    ap.add_argument('--track', default=None, help='nome della traccia della tastiera (predefinito: la piu\' piena)')
    ap.add_argument('--module', default=os.path.join(APP, 'chord_live.py'))
    ap.add_argument('--against', default=None, help='altra copia di chord_live.py: cambi veri persi/nuovi')
    ap.add_argument('--dump', action='store_true')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()

    ev, spb, bass_notes = read_midi(args.midi, args.track)
    C = load_module(args.module)
    changes, end = simulate(C, ev, spb)
    r = analyse(C, changes, end, spb, bass_notes)
    if args.dump:
        for (t, name, ch), d in zip(r['_shown'], r['_durs']):
            print('%7.2fs  batt %6.2f  %-10s %5.2f mov%s' % (t, t / spb / 4 + 1, name, d / spb, '  <' if d < spb else ''))
    if args.json:
        print(json.dumps({k: v for k, v in r.items() if not k.startswith('_')}, indent=1))
    else:
        print('%s: %d note, %.1f min' % (os.path.basename(args.module), sum(1 for e in ev if e[1] == 'on'), r['minutes']))
        for k in ('updates_per_min', 'name_changes_per_min', 'flicker_lt_1_beat', 'suffix_only', 'band_changes',
                  'band_flicker_lt_1_beat', 'real_ge_2_beats', 'bass_agree_pct'):
            print('  %-24s %s' % (k, r[k]))
        print('  accordi (secondi):', ', '.join('%s %.0f' % h for h in r['hist']))
    if args.against:
        O = load_module(args.against)
        oc, oend = simulate(O, ev, spb)
        ro = analyse(O, oc, oend, spb, bass_notes)
        # un cambio vero della versione di confronto e' "tenuto" se qui, un movimento dopo, suona lo stesso accordo
        # (fondamentale + famiglia); "fondamentale" se qui un movimento dopo c'e' un'altra fondamentale
        keyed = []
        for t2, ch in changes:
            keyed.append((t2, (ch.root, C.FAMILY[ch.suffix])))

        def key_at(x):
            k = None
            for t2, k2 in keyed:
                if t2 > x:
                    break
                k = k2
            return k
        lost = [(t, k) for t, k in ro['_real'] if key_at(t + spb) != k]
        lost_root = [(t, k) for t, k in lost if (key_at(t + spb) or (None,))[0] != k[0]]
        print('  cambi veri (>=2 mov) di %s diversi qui un movimento dopo: %d su %d, con un\'altra fondamentale'
              ' (il basso della band): %d' % (os.path.basename(args.against), len(lost), len(ro['_real']), len(lost_root)))
        for t, k in lost[:40]:
            m = key_at(t + spb)
            print('    %7.2fs batt %6.2f  %s%s  qui %s%s' % (t, t / spb / 4 + 1, C.NAMES[k[0]], k[1],
                                                       C.NAMES[m[0]] + m[1] if m else '-',
                                                       '  <- fondamentale' if (t, k) in lost_root else ''))


if __name__ == '__main__':
    sys.exit(main())
