"""Scrive un .mid di prova del batterista: strofa, ritornello, strofa.

    python tools/drummer_demo.py [uscita.mid] [rock|pop] [batterista] [bpm]
"""

import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import drummer  # noqa: E402

PPQ = 480


def _varlen(value):
    out = [value & 0x7F]
    while value > 0x7F:
        value >>= 7
        out.append(0x80 | (value & 0x7F))
    return bytes(reversed(out))


def write_mid(path, events, bpm):
    tempo = int(round(60_000_000 / bpm))
    track = bytearray(b'\x00\xff\x51\x03' + tempo.to_bytes(3, 'big'))
    previous = 0
    for beat, data in events:
        tick = int(round(beat * PPQ))
        track += _varlen(max(0, tick - previous)) + bytes(data)
        previous = max(previous, tick)
    track += b'\x00\xff\x2f\x00'
    with open(path, 'wb') as f:
        f.write(b'MThd' + struct.pack('>IHHH', 6, 0, 1, PPQ))
        f.write(b'MTrk' + struct.pack('>I', len(track)) + track)


def song(style, who, bpm):
    base = {'style': style, 'drummer': who}
    sections = [dict(base, loudness=0.4, complexity=0.35, fill=0.5, seed=1),
                dict(base, loudness=0.9, complexity=0.75, fill=0.8, seed=2),
                dict(base, loudness=0.45, complexity=0.5, fill=0.5, seed=3)]
    events = []
    for i, settings in enumerate(sections):
        events += drummer.generate(
            settings, i * 32, (i + 1) * 32, 4, bpm,
            prev_settings=sections[i - 1] if i else None,
            next_settings=sections[i + 1] if i + 1 < len(sections) else None)
    end = len(sections) * 32                       # colpo finale
    events += [(end, [0x99, drummer.CRASH, 115]), (end, [0x99, drummer.KICK, 115]),
               (end + 1, [0x89, drummer.CRASH, 0]), (end + 1, [0x89, drummer.KICK, 0])]
    return events


if __name__ == '__main__':
    args = sys.argv[1:]
    path = args[0] if args else 'drummer_demo.mid'
    style = args[1] if len(args) > 1 else 'rock'
    who = args[2] if len(args) > 2 else None
    bpm = float(args[3]) if len(args) > 3 else 100.0
    write_mid(path, song(style, who, bpm), bpm)
    print(f'Scritto {os.path.abspath(path)}')
