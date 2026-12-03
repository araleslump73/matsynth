"""Crea home/matteo/matsynth_web/drum_library.json dal Groove MIDI Dataset.

    python -I tools/build_drum_library.py <cartella groove del dataset> <uscita.json>

Per ogni stile, solo 4/4 e un solo batterista (quello con piu' materiale):
tratti di 4 battute consecutive, divisi in 3 livelli (dal piu' scarno al piu'
pieno), e fill di una battuta. Posizioni in 1/96 di movimento.

Dati: Groove MIDI Dataset, (c) Google LLC, licenza CC BY 4.0.
"""

import collections
import csv
import json
import os
import struct
import sys

TICKS = 96                  # per movimento
BARS = 4                    # battute di un tratto
PER_LEVEL = 4               # tratti per livello
MAX_FILLS = 12
EARLY = 0.125               # un colpo appena in anticipo appartiene alla battuta dopo
CRASHES = (49, 57)
# Roland TD-11 -> General MIDI (bordi e cerchi diventano il pezzo principale)
TO_GM = {40: 38, 50: 48, 47: 45, 58: 43, 26: 46, 22: 42, 55: 49, 52: 57, 59: 51}
CREDIT = 'Groove MIDI Dataset (Google Magenta), CC BY 4.0'


def varlen(data, i):
    value = 0
    while True:
        value = (value << 7) | (data[i] & 0x7F)
        i += 1
        if not data[i - 1] & 0x80:
            return value, i


def read_hits(path):
    """[(beat, nota GM, velocity)] dei note-on di un file MIDI standard."""
    with open(path, 'rb') as f:
        data = f.read()
    if data[:4] != b'MThd':
        raise ValueError(f'non e\' un file MIDI: {path}')
    ppq = struct.unpack('>H', data[12:14])[0]
    i, hits = 14, []
    while i + 8 <= len(data):
        kind, size = data[i:i + 4], struct.unpack('>I', data[i + 4:i + 8])[0]
        i, end = i + 8, i + 8 + size
        tick, status = 0, 0
        while kind == b'MTrk' and i < end:
            delta, i = varlen(data, i)
            tick += delta
            if data[i] & 0x80:
                status = data[i]
                i += 1
            if status in (0xF0, 0xF7):
                n, i = varlen(data, i)
                i += n
            elif status == 0xFF:
                n, i = varlen(data, i + 1)
                i += n
            else:
                width = 1 if status & 0xF0 in (0xC0, 0xD0) else 2
                if status & 0xF0 == 0x90 and data[i + 1]:
                    hits.append((tick / ppq, TO_GM.get(data[i], data[i]), data[i + 1]))
                i += width
        i = end
    return sorted(hits)


def by_bar(hits):
    """{battuta: [(posizione nella battuta, nota, velocity)]} in 4/4."""
    out = collections.defaultdict(list)
    for beat, note, velocity in hits:
        bar = int((beat + EARLY) // 4)
        out[bar].append((beat - bar * 4, note, velocity))
    return out


def spread(items, count):
    """`count` elementi distribuiti su tutta la lista."""
    if len(items) <= count:
        return list(items)
    return [items[int((i + 0.5) * len(items) / count)] for i in range(count)]


def collect(data_dir):
    """{stile: {batterista: ([tratti], [fill])}} dalle esecuzioni in 4/4."""
    with open(os.path.join(data_dir, 'info.csv'), encoding='utf-8') as f:
        rows = sorted(csv.DictReader(f), key=lambda r: r['id'])
    found = collections.defaultdict(lambda: collections.defaultdict(lambda: ([], [])))
    for r in rows:
        if r['time_signature'] != '4-4':
            continue
        bars = by_bar(read_hits(os.path.join(data_dir, r['midi_filename'])))
        if not bars:
            continue
        windows, fills = found[r['style'].split('/')[0]][r['drummer']]
        if r['beat_type'] == 'fill':
            notes = bars.get(0, [])
            # Solo fill di una battuta (al piu' il colpo di chiusura sull'1 dopo).
            if len(notes) >= 6 and max(bars) <= 1 and all(p < 0.2 for p, _n, _v in bars.get(1, [])):
                fills.append([[round(p * TICKS), n, v] for p, n, v in notes])
            continue
        for first in range(0, max(bars) - BARS + 1, BARS):
            window = [bars.get(first + i, []) for i in range(BARS)]
            if min(len(b) for b in window) < 4:
                continue
            # Il crash lo mette il motore ai cambi di sezione: in un giro ripetuto tornerebbe sempre.
            windows.append([[round((i * 4 + p) * TICKS), n, v]
                            for i, b in enumerate(window) for p, n, v in b if n not in CRASHES])
    return found


def build(data_dir):
    styles = {}
    for style, drummers in sorted(collect(data_dir).items()):
        name = max(sorted(drummers), key=lambda d: (len(drummers[d][0]), len(drummers[d][1])))
        windows, fills = drummers[name]
        if not windows:
            continue
        if not fills:                                   # fill di altri batteristi dello stesso stile
            fills = [f for d in sorted(drummers) for f in drummers[d][1]]
        windows = sorted(windows, key=lambda w: sum(v for _t, _n, v in w))     # forza x densita'
        third = max(1, len(windows) // 3)
        levels = [windows[:third], windows[third:2 * third] or windows[:third],
                  windows[2 * third:] or windows[-third:]]
        styles[style] = {
            'drummer': name,
            'levels': [spread(level, PER_LEVEL) for level in levels],
            'fills': spread(sorted(fills, key=len), MAX_FILLS),
        }
    return {'credit': CREDIT, 'ticks': TICKS, 'bars': BARS, 'styles': styles}


if __name__ == '__main__':
    source, target = sys.argv[1], sys.argv[2]
    library = build(source)
    with open(target, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(library, f, separators=(',', ':'))
        f.write('\n')
    for style, s in library['styles'].items():
        print(f"{style:14} {s['drummer']:10} tratti {[len(x) for x in s['levels']]} fill {len(s['fills'])}")
    print(f'{os.path.getsize(target) // 1024} KB')
