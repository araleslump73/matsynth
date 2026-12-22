"""Basso della band dal vivo (bassist.py), prima versione: nota del basso dell'accordo, nel registro, vicina."""

import unittest

import helpers  # noqa: F401

import bassist
import chord_live as C


def chord(root, suffix='', bass=None):
    d = C._BY_SUFFIX[suffix]
    return C._make(root, d, root if bass is None else bass, 1.0)


class BassistTest(unittest.TestCase):
    def test_root_in_register(self):
        n = bassist.note_for(chord(0))
        self.assertEqual(n % 12, 0)
        self.assertTrue(bassist.LOW <= n <= bassist.HIGH)

    def test_slash_plays_bass(self):
        self.assertEqual(bassist.note_for(chord(0, '', 4)) % 12, 4)

    def test_nearest_to_previous(self):
        self.assertEqual(bassist.note_for(chord(7), prev=36), 31)     # G sotto il C2, non 43
        self.assertEqual(bassist.note_for(chord(5), prev=36), 41)     # F: 41 (5 sopra) contro 29 (7 sotto)

    def test_none(self):
        self.assertIsNone(bassist.note_for(None))

    def test_always_in_register(self):
        for root in range(12):
            for prev in (None, 28, 40, 55):
                n = bassist.note_for(chord(root), prev)
                self.assertTrue(bassist.LOW <= n <= bassist.HIGH, (root, prev, n))

    def test_beat_positions(self):
        self.assertEqual(bassist.beat_positions(4, 4), [0, 1, 2, 3])
        self.assertEqual(bassist.beat_positions(3, 4), [0, 1, 2])
        self.assertEqual(bassist.beat_positions(7, 8), [0, 1.0, 2.0])       # 2+2+3
        self.assertEqual(bassist.beat_positions(6, 8), [0, 1.5])


if __name__ == '__main__':
    unittest.main()


import random


def seq(style, ch, nxt=None, age=4, bar=4.0, beats=None, kicks=(), prev=None, seed=1, inten=0.7):
    beats = beats if beats is not None else [0, 1, 2, 3]
    return bassist.plan_bar(style, ch, nxt, age, bar, beats, kicks, prev, random.Random(seed), inten)


class StylesTest(unittest.TestCase):
    def test_notes_in_register_all_styles(self):
        c, g = chord(0, 'maj7'), chord(7, '7')
        for style in bassist.STYLES:
            for bar, beats in ((4.0, [0, 1, 2, 3]), (3.5, [0, 1, 2]), (3.0, [0, 1, 2])):
                for seed in range(15):
                    prev = None
                    for e in seq(style, c, g, 4, bar, beats, [0, 1.5], seed=seed, inten=seed / 14):
                        self.assertTrue(0 <= e[0] < bar and e[2] > 0 and 1 <= e[3] <= 127)
                        n = bassist.resolve(e[1], c, g, prev)
                        self.assertTrue(bassist.LOW <= n <= bassist.HIGH, (style, e, n))
                        prev = n

    def test_roles_on_chord_tones(self):
        c, g = chord(9, 'm7'), chord(2, '7')
        prev = None
        for role in ('root', 'fifth', 'third', 'seventh', 'octave', 'ghost'):
            n = bassist.resolve(role, c, g, prev)
            self.assertIn(n % 12, c.tones, role)
        self.assertEqual(bassist.resolve('third', chord(0), None, 36) % 12, 4)
        self.assertEqual(bassist.resolve('third', c, None, 36) % 12, 0)
        self.assertEqual(bassist.resolve('root', chord(0, '', 4), None, 36) % 12, 4)

    def test_octave_is_12_from_root(self):
        r = bassist.resolve('root', chord(2), None, 36)
        self.assertEqual(abs(bassist.resolve('octave', chord(2), None, 36) - r), 12)
        self.assertEqual(bassist.resolve('root', chord(2), None, 38 + 12), r)

    def test_root_and_root5(self):
        self.assertEqual([e[1] for e in seq('root', chord(0))], ['root'] * 4)
        self.assertEqual([e[1] for e in seq('root5', chord(0))], ['root', 'fifth', 'root', 'fifth'])

    def test_octaves_eighths(self):
        ev = seq('octaves', chord(0))
        self.assertEqual(len(ev), 8)
        self.assertEqual([e[1] for e in ev[:4]], ['root', 'octave', 'root', 'octave'])

    def test_passing_only_when_stable(self):
        c, g = chord(0), chord(7)
        for age in (0, 1):
            for s in range(20):
                self.assertNotIn('approach', [e[1] for e in seq('walking', c, g, age, seed=s, inten=1)])
        for s in range(20):
            self.assertNotIn('approach', [e[1] for e in seq('walking', c, None, 4, seed=s, inten=1)])
            self.assertNotIn('approach', [e[1] for e in seq('walking', c, c, 4, seed=s, inten=1)])
        ev = seq('walking', c, g, 4, inten=1)
        self.assertEqual(ev[-1][1], 'approach')
        n = bassist.resolve('approach', c, g, 36)
        self.assertEqual(abs(n - bassist.note_for(g, 36)), 1)

    def test_approach_without_next_falls_back(self):
        self.assertIn(bassist.resolve('approach', chord(0), None, 36) % 12, chord(0).tones)

    def test_walking_starts_on_root(self):
        ev = seq('walking', chord(0), chord(5))
        self.assertEqual(ev[0][1], 'root')
        self.assertEqual(len(ev), 4)

    def test_pedal_long(self):
        ev = seq('pedal', chord(0), inten=0.2)
        self.assertEqual(len(ev), 1)
        self.assertGreater(ev[0][2], 3.5)

    def test_funk_follows_kick(self):
        kicks = [0, 1.75]
        with_k = without = 0
        for s in range(300):
            with_k += sum(1 for e in seq('funk', chord(0), kicks=kicks, seed=s) if e[0] == 1.75)
            without += sum(1 for e in seq('funk', chord(0), kicks=[], seed=s) if e[0] == 1.75)
        self.assertGreater(with_k, without * 2)
        ev = seq('funk', chord(0), kicks=[0])
        self.assertEqual(ev[0][0], 0)
        ghosts = [e for e in seq('funk', chord(0), seed=3, inten=1) if e[1] == 'ghost']
        for e in ghosts:
            self.assertLess(e[3], 60)

    def test_ballad(self):
        ev = seq('ballad', chord(0), inten=0.2)
        self.assertEqual([e[0] for e in ev], [0, 2])
        self.assertGreater(ev[0][2], 1.5)

    def test_intensity(self):
        lo = sum(e[3] for e in seq('root', chord(0), inten=0.0, seed=2))
        hi = sum(e[3] for e in seq('root', chord(0), inten=1.0, seed=2))
        self.assertGreater(hi, lo + 60)
        self.assertGreater(len(seq('funk', chord(0), seed=5, inten=1)), len(seq('funk', chord(0), seed=5, inten=0)))

    def test_odd_meter_7_8(self):
        ev = seq('root5', chord(0), bar=3.5, beats=[0, 1, 2])
        self.assertEqual([e[0] for e in ev], [0, 1, 2])
        self.assertAlmostEqual(ev[2][2], 1.5 * 0.9)
        ev = seq('walking', chord(0), chord(7), bar=3.5, beats=[0, 1, 2], inten=1)
        self.assertEqual(len(ev), 3)
        self.assertTrue(all(e[0] + e[2] <= 3.5 + 1e-9 for e in seq('funk', chord(0), bar=3.5, beats=[0, 1, 2])))

    def test_deterministic(self):
        for style in bassist.STYLES:
            self.assertEqual(seq(style, chord(0), chord(7), seed=9), seq(style, chord(0), chord(7), seed=9))

    def test_no_chord(self):
        self.assertEqual(seq('walking', None), [])
        self.assertIsNone(bassist.resolve('root', None, None, 36))


class PhraseRolesTest(unittest.TestCase):
    """Stile 'phrase' e ruoli nuovi di resolve (gradi e approcci relativi a qualunque tipo di accordo)."""
    # tipo -> (deg2, deg4, deg6, b7) in semitoni dalla fondamentale
    DEGREES = {'': (2, 5, 9, 10), 'm': (2, 5, 9, 10), '7': (2, 5, 9, 10), 'm7': (2, 5, 9, 10),
               'maj7': (2, 5, 9, 11), 'dim': (2, 5, 8, 10), 'dim7': (2, 5, 9, 9), 'm7b5': (2, 5, 8, 10),
               'sus4': (2, 5, 9, 10), 'sus2': (2, 5, 9, 10), 'aug': (2, 5, 8, 10), '7b9': (1, 5, 9, 10),
               'maj7#11': (2, 6, 9, 11)}
    NEW = ('fifth_up', 'fifth_low', 'deg2', 'deg4', 'deg6', 'b7', 'chrom', 'chrom_up', 'chrom_down', 'diat',
           'diat_up', 'diat_down', 'passing', 'approach5')

    def test_phrase_style_listed(self):
        self.assertIn('phrase', bassist.STYLES)
        ev = bassist.plan_bar('phrase', chord(0), None, 4, 4.0, [0, 1, 2, 3], [0, 2], None, random.Random(1), 0.5)
        self.assertTrue(ev and ev[0][0] == 0)

    def test_degrees_transposed_on_every_type(self):
        for suffix, (d2, d4, d6, b7) in self.DEGREES.items():
            for root in range(12):
                c = chord(root, suffix)
                got = [(bassist.resolve(r, c, None, 40) - root) % 12 for r in ('deg2', 'deg4', 'deg6', 'b7')]
                self.assertEqual(got, [d2, d4, d6, b7], (suffix, root))

    def test_fifth_up_and_low(self):
        for suffix, fifth in (('', 7), ('m', 7), ('dim', 6), ('aug', 8), ('7', 7)):
            for root in range(12):
                c = chord(root, suffix)
                for prev in (30, 36, 44, 52):
                    r = bassist.resolve('root', c, None, prev)
                    up = bassist.resolve('fifth_up', c, None, prev)
                    lo = bassist.resolve('fifth_low', c, None, prev)
                    self.assertEqual((up - root) % 12, fifth)
                    self.assertEqual((lo - root) % 12, fifth)
                    self.assertTrue(up == r + fifth or up == r + fifth - 12)
                    self.assertTrue(lo == r - (12 - fifth) or lo == r + fifth)

    def test_approaches_lead_to_root(self):
        for suffix in ('', 'm7', '7', 'dim', 'sus4'):
            for root in range(12):
                c = chord(root, suffix)
                for prev in range(bassist.LOW, bassist.HIGH + 1, 3):
                    for role in ('chrom', 'chrom_up', 'chrom_down'):
                        n = bassist.resolve(role, c, None, prev)
                        t = bassist.resolve('root', c, None, n)      # la nota dopo, sul ruolo 'root'
                        self.assertEqual(abs(n - t), 1, (suffix, root, prev, role, n, t))
                        if role == 'chrom_up':
                            self.assertEqual(t - n, 1)
                        if role == 'chrom_down':
                            self.assertEqual(n - t, 1)
                    for role in ('diat', 'diat_up', 'diat_down', 'approach5'):
                        n = bassist.resolve(role, c, None, prev)
                        t = bassist.resolve('root', c, None, n)
                        self.assertLessEqual(abs(n - t), 7, (suffix, root, prev, role))
                        self.assertNotEqual(n, t)
                    n = bassist.resolve('passing', c, None, prev)        # fra la nota di prima e la fondamentale
                    t = bassist.resolve('root', c, None, n)
                    self.assertTrue(min(prev, t) <= n <= max(prev, t) or abs(n - t) == 1, (suffix, root, prev, n, t))
                    self.assertNotEqual(n, t)

    def test_approach_to_next_chord(self):
        c, g = chord(0), chord(7, 'm')
        for prev in (30, 36, 45, 52):
            n = bassist.resolve('chrom_up', c, g, prev)
            self.assertEqual((n + 1) % 12, 7)
            n = bassist.resolve('diat_down', c, g, prev)
            self.assertEqual((n - 2) % 12, 7)
            n = bassist.resolve('passing', c, g, prev)
            self.assertTrue(bassist.LOW <= n <= bassist.HIGH)

    def test_new_roles_in_register(self):
        for suffix in ('', 'm', '7', 'm7', 'maj7', 'dim', 'dim7', 'sus4', 'sus2', 'aug', 'm7b5', '5'):
            for root in range(12):
                c = chord(root, suffix)
                for prev in (None, bassist.LOW, 33, 40, 47, bassist.HIGH):
                    for role in self.NEW:
                        n = bassist.resolve(role, c, chord((root + 5) % 12), prev)
                        self.assertTrue(bassist.LOW <= n <= bassist.HIGH, (suffix, root, prev, role, n))
                        if prev is not None and 34 <= prev <= 49 and role in ('deg2', 'deg4', 'deg6', 'b7'):
                            # in alto la GRAVITY puo' farlo scendere con un salto piu' grande; in salita mai
                            self.assertLessEqual(n - prev, 6)
                            self.assertLessEqual(prev - n, 8 if prev <= bassist.REST else 10)

    def test_old_call_still_works(self):
        """La firma vecchia (10 argomenti) resta valida per tutti gli stili, 'phrase' compreso."""
        for style in bassist.STYLES:
            ev = bassist.plan_bar(style, chord(0), chord(7), 4, 4.0, [0, 1, 2, 3], [0], 40, random.Random(2), 0.5)
            self.assertTrue(ev)
