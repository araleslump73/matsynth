"""File .mid per ascoltare il batterista sul PC.

    python tools/drummer_demo.py song    [uscita.mid] [stile] [bpm]
        Un brano con band (accordi, basso, melodia) e batterista che la segue:
        intro automatica, strofa piano, ritornello forte, uno stacco, finale
        sull'accordo lungo.
    python tools/drummer_demo.py drummers [cartella] [stile] [bpm]
        Lo stesso brano con band una volta per batterista (stile-marco.mid,
        stile-sara.mid...), con le stesse impostazioni: per sentire il carattere.
    python tools/drummer_demo.py catalog [cartella] [stile|all] [bpm]
        Per ogni stile un .mid con tutto il database, in ordine, con il nome di
        ogni pezzo come marker: groove (piano, medio, forte), fill, intro, finali.
"""

import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import drum_db  # noqa: E402
import drum_follow  # noqa: E402
import drum_patterns as P  # noqa: E402
import drummer  # noqa: E402

PPQ = 480


def _varlen(value):
    out = [value & 0x7F]
    while value > 0x7F:
        value >>= 7
        out.append(0x80 | (value & 0x7F))
    return bytes(reversed(out))


def _track(events, head=b''):
    """events = [(beat, bytes)] (anche meta) -> chunk MTrk."""
    body = bytearray(head)
    previous = 0
    for beat, data in sorted(events, key=lambda e: (e[0], e[1][0] & 0xF0 != 0x80)):
        tick = int(round(beat * PPQ))
        body += _varlen(max(0, tick - previous)) + bytes(data)
        previous = max(previous, tick)
    body += b'\x00\xff\x2f\x00'
    return b'MTrk' + struct.pack('>I', len(body)) + bytes(body)


def write_mid(path, tracks, bpm):
    tempo = int(round(60_000_000 / bpm))
    chunks = [_track(t, b'\x00\xff\x51\x03' + tempo.to_bytes(3, 'big') if i == 0 else b'')
              for i, t in enumerate(tracks)]
    with open(path, 'wb') as f:
        f.write(b'MThd' + struct.pack('>IHHH', 6, 1, len(chunks), PPQ))
        for chunk in chunks:
            f.write(chunk)


def marker(beat, text):
    data = text.encode('utf-8')[:120]
    return (beat, b'\xff\x06' + _varlen(len(data)) + data)


def _notes_to_events(notes, channel):
    out = []
    for pitch, vel, start, end in notes:
        out += [(start, bytes([0x90 | channel, pitch, vel])), (end - 0.01, bytes([0x80 | channel, pitch, 0]))]
    return out


def _bytes(events):
    return [(b, bytes(d)) for b, d in events]


# ── brano con band ─────────────────────────────────────────────────────────

def band_song():
    """Una band di 34 battute (4/4), con la musica che parte alla battuta 2:
    strofa piano (2-9), ritornello pieno (10-17) con uno stacco alla 17,
    strofa (18-25), ritornello (26-31) e accordo finale lungo alla 32."""
    prog = [(48, 52, 55), (45, 48, 52), (41, 45, 48), (43, 47, 50)]       # C Am F G
    chords, bass, melody = [], [], []
    scale = [60, 62, 64, 65, 67, 69, 71, 72]

    def section(first, bars, loud):
        for b in range(first, first + bars):
            root = prog[(b - first) % 4]
            at = b * 4
            if loud:
                for beat in range(4):
                    chords.extend([(p + 12, 96, at + beat, at + beat + 0.9) for p in root])
                bass.extend([(root[0] - 12, 108, at + x, at + x + 0.45) for x in (0, 0.75, 1.5, 2, 2.75, 3.5)])
            else:
                chords.extend([(p + 12, 70, at, at + 3.9) for p in root])
                bass.extend([(root[0] - 12, 84, at, at + 1.9), (root[0] - 12, 80, at + 2, at + 3.9)])
            # Melodia: frasi di 2 battute, la seconda respira negli ultimi 2 movimenti.
            if (b - first) % 2 == 0:
                melody.extend([(scale[(b + i) % 8], 100 if loud else 80, at + i * 0.5, at + i * 0.5 + 0.45)
                               for i in range(8)])
            else:
                melody.extend([(scale[(b + i * 3) % 8], 100 if loud else 80, at + i, at + i + 0.9) for i in range(2)])

    section(2, 8, False)
    section(10, 7, True)
    at = 17 * 4                                                            # stacco
    chords.extend([(p + 12, 124, at, at + 0.5) for p in prog[0]])
    bass.append((36, 124, at, at + 0.5))
    section(18, 8, False)
    section(26, 6, True)
    at = 32 * 4                                                            # accordo finale
    chords.extend([(p + 12, 118, at, at + 7.5) for p in prog[0]])
    bass.append((36, 118, at, at + 7.5))
    melody.append((72, 118, at, at + 7.5))
    return {0: chords, 1: bass, 2: melody}


def song(style, bpm, who=None):
    """Il brano con band; `who` = il batterista (None = quello di base dello stile)."""
    music = band_song()
    ctx = drum_follow.build(music, 4)
    settings = {'v': 2, 'style': style, 'loudness': 0.6, 'complexity': 0.55, 'fill': 0.6, 'seed': 3}
    if who:
        settings['drummer'] = who
    drums = drummer.generate(settings, 0, 40 * 4, 4, bpm, context=ctx)
    programs = [(0, 4), (1, 33), (2, 81)]                                  # piano elettrico, basso, synth lead
    head = [(0, bytes([0xC0 | ch, prog])) for ch, prog in programs]
    title = f'MatSynth batterista - {style}' + (f' - {who}' if who else '')
    tracks = [[marker(0, title)] + head]
    tracks += [_notes_to_events(music[ch], ch) for ch in (0, 1, 2)]
    tracks.append(_bytes(drums))
    return tracks


# ── catalogo ───────────────────────────────────────────────────────────────

def _place(hits, at):
    """Colpi del database (pos, corsia, vel, abbellimento) -> eventi canale 10."""
    out = []
    for pos, lane, vel, grace in hits:
        if lane.startswith('!'):                   # choke di un piatto (aftertouch polifonico)
            out.append((at + pos, bytes([0xA9, P.VOICES[lane[1:]], 100])))
            continue
        note, beat = P.VOICES[lane], at + pos
        out += [(beat, bytes([0x99, note, vel])), (beat + 0.1, bytes([0x89, note, 0]))]
        if grace:
            out += [(beat - 0.05, bytes([0x99, note, vel // 2])), (beat - 0.01, bytes([0x89, note, 0]))]
    return out


def catalog(style, bpm):
    db = drum_db.style_db(style, 4)
    events, marks, at = [], [], 0.0
    names = ('piano', 'medio', 'forte')
    for level, grooves in enumerate(db['levels']):
        for i, groove in enumerate(grooves):
            marks.append(marker(at, f'groove {names[level]} {i + 1}'))
            for rep in range(2):
                for bar in range(groove['bars']):
                    events += _place([(p, lane, v, 0) for p, lane, v, _o in groove['hits'][bar]], at)
                    at += 4
    base = db['levels'][1][0]
    for fill in db['fills']:
        marks.append(marker(at, f"fill {fill['name']} ({fill['beats']} mov.)"))
        groove = [(p, lane, v, 0) for p, lane, v, _o in base['hits'][0] if p < 4 - fill['beats']]
        events += _place(groove, at) + _place(fill['hits'], at + 4 - fill['beats'])
        events += _place([(0, 'c', 110, 0), (0, 'k', 110, 0)], at + 4)
        at += 6
    for i, intro in enumerate(db['intros']):
        marks.append(marker(at, f'intro {intro[0]}'))
        events += _place(drum_db.render_intro(db, i, 2, 4), at)
        events += _place([(0, 'c', 112, 0), (0, 'k', 112, 0)], at + 8)
        at += 11
    for i, ending in enumerate(db['endings']):
        marks.append(marker(at, f'finale {ending[0]}'))
        groove = [(p, lane, v, 0) for p, lane, v, _o in base['hits'][0]]
        events += _place(groove, at) + _place(groove, at + 4)
        rel = drum_db.render_ending(db, i, 4, 4.0)
        events = [e for e in events if e[0] < at + 8 + min(p for p, *_r in rel)]
        events += _place(rel, at + 8)
        at += 17
    return [marks, events]


if __name__ == '__main__':
    args = sys.argv[1:]
    mode = args[0] if args else 'song'
    if mode == 'catalog':
        folder = args[1] if len(args) > 1 else 'drum_catalog'
        which = args[2] if len(args) > 2 else 'all'
        bpm = float(args[3]) if len(args) > 3 else 100.0
        os.makedirs(folder, exist_ok=True)
        for style in (drummer.STYLES if which == 'all' else [which]):
            path = os.path.join(folder, f'{style}.mid')
            write_mid(path, catalog(style, bpm), bpm)
            print(f'{style}: {drum_db.catalog(style)} -> {os.path.abspath(path)}')
    elif mode == 'drummers':
        folder = args[1] if len(args) > 1 else 'drummers_demo'
        style = args[2] if len(args) > 2 else 'rock'
        bpm = float(args[3]) if len(args) > 3 else 100.0
        os.makedirs(folder, exist_ok=True)
        for who in drummer.DRUMMERS:
            path = os.path.join(folder, f'{style}-{who}.mid')
            write_mid(path, song(style, bpm, who), bpm)
            print(f'Scritto {os.path.abspath(path)}')
    else:
        path = args[1] if len(args) > 1 else 'drummer_demo.mid'
        style = args[2] if len(args) > 2 else 'rock'
        bpm = float(args[3]) if len(args) > 3 else 100.0
        write_mid(path, song(style, bpm), bpm)
        print(f'Scritto {os.path.abspath(path)}')
