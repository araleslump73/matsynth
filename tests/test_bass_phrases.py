"""Basso a fraseggio (bass_phrases.py, stile 'phrase' di bassist.py): libreria, metri, trasposizione, frasi,
riempimenti, non ripetizione, determinismo."""

import random
import unittest

import helpers  # noqa: F401

import bass_phrases as P
import bassist
import chord_live as C
import drummer


def chord(root, suffix=''):
    return C._make(root, C._BY_SUFFIX[suffix], root, 1.0)


METERS = {      # nome -> (beats_q, bar_q, tipi dei movimenti)
    '4/4': ([0, 1, 2, 3], 4.0, 'bbbb'),
    '3/4': ([0, 1, 2], 3.0, 'bbb'),
    '6/8': ([0, 1.5], 3.0, 'tt'),
    '7/8 2+2+3': (bassist.beat_positions(7, 8), 3.5, 'bbt'),
    '7/8 3+2+2': (bassist.beat_positions(7, 8, [3, 2, 2]), 3.5, 'tbb'),
    '5/4': ([0, 1, 2, 3, 4], 5.0, 'bbbbb'),
    '12/8': (bassist.beat_positions(12, 8), 6.0, 'tttt'),
}
TYPES = ('', 'm', '7', 'm7', 'maj7', 'dim', 'dim7', 'sus4', 'sus2', 'aug', 'm7b5', '5')


def run(style='rock', meter='4/4', bars=16, seed=3, inten=0.6, kicks=(0, 2), section='verse', hist=True,
        chords=None, nxt=None, start=0):
    beats, bar_q, _ = METERS[meter]
    h = P.History() if hist else None
    out = []
    for b in range(start, start + bars):
        c = chords[b % len(chords)] if chords else chord(0)
        ev = bassist.plan_bar('phrase', c, nxt, 4, bar_q, beats, list(kicks), None,
                              random.Random(seed * 1000 + b * 7919), inten, bar_index=b, drum_style=style,
                              section=section, history=h)
        out.append((ev, dict(h.last) if h else None, c))
    return out


class LibraryTest(unittest.TestCase):
    def test_library_valid(self):
        self.assertEqual(P.check_library(), [])

    def test_every_drum_style_has_a_family(self):
        for s in drummer.STYLES:
            self.assertIn(s, P.STYLE_FAMILY, s)
            self.assertIn(P.STYLE_FAMILY[s], P.FAMILIES)
        self.assertEqual(P.family_of('sconosciuto'), 'rock')

    def test_parse(self):
        self.assertEqual(P.parse_cell("R0:5! O6 Au9"),
                         ((0, 'root', 5, 1), (6, 'octave', None, 0), (9, 'chrom_up', None, 0)))
        self.assertEqual(P.parse_cell("-"), ())
        self.assertEqual(P.parse_cell("G3")[0][3], -1)
        for bad in ("R12", "Z0", "R6 F3", "R10:5"):
            with self.assertRaises(ValueError):
                P.parse_cell(bad)

    def test_kinds(self):
        for name, (beats, bar_q, kinds) in METERS.items():
            mv = [(beats[i + 1] if i + 1 < len(beats) else bar_q) - b for i, b in enumerate(beats)]
            self.assertEqual(''.join(P.kind_of(d) for d in mv), kinds, name)

    def test_many_variations(self):
        for style in ('rock', 'funk', 'jazz', 'reggae', 'urban', 'tango'):
            for name in ('4/4', '7/8 2+2+3', '12/8', '3/4'):
                beats, bar_q, _ = METERS[name]
                motifs, with_mut = P.count_variations(style, beats, bar_q)
                self.assertGreater(motifs, 300, (style, name))
                self.assertGreater(with_mut, 5000, (style, name))


class MeterTest(unittest.TestCase):
    def test_meters_register_and_shape(self):
        for style in ('rock', 'funk', 'jazz', 'bossa', 'reggae', 'prog', 'dance', 'slowrock', 'hiphop',
                      'country', 'tarantella'):
            for name, (beats, bar_q, kinds) in METERS.items():
                for inten in (0.1, 0.9):
                    prev = None
                    for ev, info, c in run(style, name, bars=8, inten=inten, chords=[chord(0), chord(9, 'm7')]):
                        self.assertTrue(ev, (style, name))
                        last_end = -1
                        for pos, role, dur, vel in ev:
                            self.assertIn(role, P.ROLES)
                            self.assertTrue(0 <= pos < bar_q and dur > 0 and pos + dur <= bar_q + 1e-9,
                                            (style, name, pos, dur))
                            self.assertTrue(1 <= vel <= 127)
                            self.assertGreaterEqual(pos, last_end - 1e-9, (style, name, ev))   # monofonico
                            last_end = pos + dur
                            n = bassist.resolve(role, c, None, prev)
                            self.assertTrue(bassist.LOW <= n <= bassist.HIGH, (style, name, role, n))
                            prev = n

    def test_strong_notes_in_chord(self):
        """Sull'inizio della battuta e dei movimenti (tranne l'ultimo, dove il walking puo' passare) solo note
        dell'accordo, per ogni tipo di accordo e metro."""
        for style in ('rock', 'jazz', 'funk', 'soul', 'blues', 'prog', 'latin', 'country'):
            for name, (beats, bar_q, _) in METERS.items():
                strong = set(beats[:-1]) | {0}
                for t in TYPES:
                    c = chord(5, t)
                    prev = None
                    for ev, info, _ in run(style, name, bars=8, chords=[c], seed=len(t)):
                        for pos, role, dur, vel in ev:
                            n = bassist.resolve(role, c, None, prev)
                            prev = n
                            if any(abs(pos - s) < 1e-6 for s in strong):
                                self.assertIn(n % 12, c.tones, (style, name, t, pos, role))

    def test_swing_families_triplet(self):
        poss = {round(p % 1, 3) for ev, _, _ in run('jazz', bars=32, inten=1) for p, *_ in ev}
        self.assertTrue(poss & {0.667, 0.833}, poss)
        self.assertNotIn(0.5, poss)
        poss = {round(p % 1, 3) for ev, _, _ in run('rock', bars=32, inten=1) for p, *_ in ev}
        self.assertIn(0.5, poss)


class TransposeTest(unittest.TestCase):
    def test_roles_do_not_depend_on_chord(self):
        a = [[e[:2] for e in ev] for ev, _, _ in run('soul', chords=[chord(0)])]
        b = [[e[:2] for e in ev] for ev, _, _ in run('soul', chords=[chord(6, 'm7')])]
        self.assertEqual(a, b)

    def test_transposed_pitch_classes(self):
        for t in TYPES:
            for k in (1, 5, 7):
                prev_a = prev_b = None
                for ev, _, _ in run('jazz', bars=8, chords=[chord(0, t)]):
                    for pos, role, dur, vel in ev:
                        na = bassist.resolve(role, chord(0, t), None, prev_a)
                        nb = bassist.resolve(role, chord(k, t), None, prev_b)
                        self.assertEqual((na + k) % 12, nb % 12, (t, k, role))
                        prev_a, prev_b = na, nb


class PhraseTest(unittest.TestCase):
    def test_fill_on_last_bar_of_phrase(self):
        for style in ('rock', 'funk', 'jazz', 'reggae', 'prog'):
            for name in ('4/4', '7/8 2+2+3', '12/8'):
                bars = run(style, name, bars=64, kicks=())
                ends = 0
                for ev, info, _ in bars:
                    self.assertLess(info['pos'], info['len'])
                    self.assertEqual(info['start'] % 4 + info['len'] <= 4, True)
                    if info['pos'] == info['len'] - 1:
                        ends += 1
                        self.assertEqual(info['part'], 'F', (style, name, info))
                        self.assertIn(ev[-1][1], P.APPROACH_ROLES, (style, name, ev))
                    else:
                        self.assertNotEqual(info['part'], 'F')
                self.assertGreaterEqual(ends, 16)

    def test_phrases_aligned_to_four(self):
        for ev, info, _ in run('rock', bars=64):
            self.assertLessEqual(info['start'] % 4 + info['len'], 4)
            self.assertIn(info['len'], (2, 4))

    def test_no_repetition(self):
        for style in ('rock', 'funk', 'jazz', 'pop', 'ballad', 'dance', 'reggae', 'metal'):
            bars = run(style, bars=64, seed=11)
            sigs = [info['sig'] for _, info, _ in bars]
            evs = [tuple((e[0], e[1]) for e in ev) for ev, _, _ in bars]
            for i in range(1, 64):
                self.assertNotEqual(sigs[i], sigs[i - 1], (style, i))
                self.assertNotEqual(evs[i], evs[i - 1], (style, i))
            phrases = {}
            for (ev, info, _), s in zip(bars, evs):
                phrases.setdefault(info['start'], []).append(s)
            seq = [tuple(v) for k, v in sorted(phrases.items())]
            for i in range(1, len(seq)):
                self.assertNotEqual(seq[i], seq[i - 1], style)
            self.assertGreater(len(set(evs)), 48, style)          # varieta' alta
            self.assertGreater(len(set(seq)), len(seq) - 2, style)

    def test_phrase_coherence(self):
        """A' e' A mutato: stesse celle."""
        found = 0
        for ev, info, _ in run('rock', bars=64, seed=5):
            if info['part'] == 'A':
                a = info['cells']
            elif info['part'] in ('A1', 'A2') and info['pos'] > 0:
                diff = sum(1 for x, y in zip(a, info['cells']) if x != y)
                self.assertLessEqual(diff, 1)
                found += 1
        self.assertGreater(found, 5)

    def test_deterministic(self):
        for style in ('rock', 'jazz', 'prog'):
            self.assertEqual([ev for ev, _, _ in run(style, '7/8 3+2+2', seed=4)],
                             [ev for ev, _, _ in run(style, '7/8 3+2+2', seed=4)])
            self.assertNotEqual([ev for ev, _, _ in run(style, seed=4)], [ev for ev, _, _ in run(style, seed=5)])

    def test_without_history(self):
        a = [ev for ev, _, _ in run('funk', hist=False)]
        self.assertEqual(a, [ev for ev, _, _ in run('funk', hist=False)])
        self.assertTrue(all(a))
        for i in (3, 7, 11):          # il riempimento resta sull'ultima battuta di ogni 4
            self.assertIn(a[i][-1][1], P.APPROACH_ROLES)

    def test_restart_and_meter_change(self):
        h = P.History()
        beats, bar_q, _ = METERS['4/4']
        for b in range(6):
            bassist.plan_bar('phrase', chord(0), None, 4, bar_q, beats, [], None, random.Random(b), 0.5,
                             bar_index=b, history=h)
        b7, q7, _ = METERS['7/8 2+2+3']
        bassist.plan_bar('phrase', chord(0), None, 4, q7, b7, [], None, random.Random(9), 0.5, bar_index=6,
                         history=h)
        self.assertEqual((h.last['start'], h.last['len'], h.last['pos']), (6, 2, 0))
        bassist.plan_bar('phrase', chord(0), None, 4, q7, b7, [], None, random.Random(9), 0.5, bar_index=0,
                         history=h)
        self.assertEqual(h.last['start'], 0)

    def test_intensity_and_section(self):
        def notes(**kw):
            return sum(len(ev) for ev, _, _ in run(bars=32, **kw))
        self.assertGreater(notes(inten=1.0), notes(inten=0.0) * 1.3)
        self.assertGreater(notes(section='chorus'), notes(section='intro'))
        vel = lambda **kw: sum(e[3] for ev, _, _ in run(bars=16, **kw) for e in ev) / sum(
            len(ev) for ev, _, _ in run(bars=16, **kw))
        self.assertGreater(vel(inten=1.0), vel(inten=0.0) + 15)

    def test_kick_lock(self):
        """Con la cassa su un sedicesimo il basso la raddoppia (note vere, non ghost) molto piu' spesso."""
        def hits(kicks):
            return sum(1 for s in range(30) for ev, _, _ in run('rock', bars=4, seed=s, kicks=kicks, inten=0.6)
                       for e in ev if abs(e[0] - 1.25) < 1e-6 and e[3] >= 60)
        self.assertGreater(hits((0, 1.25)), hits((0,)) + 30)

    def test_house_avoids_kick(self):
        for ev, _, _ in run('dance', bars=16, kicks=(0, 1, 2, 3)):
            hits = [e for e in ev if e[0] > 0 and any(abs(e[0] - k) < 0.1 for k in (1, 2, 3))]
            self.assertLessEqual(len(hits), 2)

    def test_end_with_next_chord(self):
        """Con l'accordo dopo noto e diverso, l'ultima nota della battuta e' un approccio a lui."""
        c, g = chord(0), chord(7)
        for ev, info, _ in run('pop', bars=16, nxt=g, kicks=()):
            self.assertIn(ev[-1][1], P.APPROACH_ROLES)
            n = bassist.resolve(ev[-1][1], c, g, 40)
            self.assertLessEqual(min(abs(n - r) for r in range(bassist.LOW, bassist.HIGH + 1) if r % 12 == 7), 7)


class RegisterTest(unittest.TestCase):
    def test_stays_low(self):
        """L'utente sentiva il basso un'ottava troppo alto (12-22): sopra il Do3 solo qualche nota."""
        prog = [chord(4, '7'), chord(9, '7'), chord(11, '7'), chord(0), chord(7), chord(5), chord(2, 'm')]
        for style in ('rock', 'funk', 'jazz'):
            rng, hist, prev, notes = random.Random(3), P.History(), None, []
            for bar in range(210):
                c = prog[bar % len(prog)]
                for _b, role, _d, _v in bassist.plan_bar('phrase', c, None, 4, 4.0, [0, 1, 2, 3], [0, 2], prev, rng, 0.6,
                                                         bar_index=bar, drum_style=style, section='verse', history=hist):
                    prev = bassist.resolve(role, c, None, prev)
                    notes.append(prev)
            self.assertLess(sum(n >= 48 for n in notes) / len(notes), 0.07, style)
            self.assertLess(sum(notes) / len(notes), 38.5, style)
            self.assertLessEqual(max(notes), bassist.HIGH)


if __name__ == '__main__':
    unittest.main()
