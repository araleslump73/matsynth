"""Tempo map a gradini (tempo_map.py): conversioni esatte, validazione, map nuove."""

import random
import unittest

import helpers  # noqa: F401  (mette matsynth_web in sys.path)

import tempo_map
from tempo_map import TempoError, TempoMap


class ConstantTest(unittest.TestCase):
    def test_single_point_is_bit_exact_with_the_old_formula(self):
        for bpm in (30, 60, 97, 120, 133.33, 300):
            m = TempoMap.constant(bpm)
            bd = 60.0 / m.bpm
            for beat in (0, 0.25, 1, 3.7, 16, 1234.5678):
                self.assertEqual(m.b2s(beat), beat * bd)
                self.assertEqual(m.s2b(beat), beat / bd)

    def test_constant_clamps(self):
        self.assertEqual(TempoMap.constant(10).bpm, 30)
        self.assertEqual(TempoMap.constant(999).bpm, 300)

    def test_points_and_key(self):
        m = TempoMap.constant(120)
        self.assertTrue(m.is_constant())
        self.assertEqual(m.points(), [{'beat': 0, 'bpm': 120}])
        self.assertEqual(m.key, ((0, 120),))
        self.assertEqual(m, TempoMap([{'beat': 0, 'bpm': 120.0}]))


class StepsTest(unittest.TestCase):
    def setUp(self):
        # 120 per 4 battiti (2 s), poi 60 per 4 battiti (4 s), poi 240
        self.m = TempoMap([{'beat': 0, 'bpm': 120}, {'beat': 4, 'bpm': 60}, {'beat': 8, 'bpm': 240}])

    def test_b2s(self):
        m = self.m
        self.assertAlmostEqual(m.b2s(0), 0)
        self.assertAlmostEqual(m.b2s(2), 1.0)
        self.assertAlmostEqual(m.b2s(4), 2.0)
        self.assertAlmostEqual(m.b2s(5), 3.0)
        self.assertAlmostEqual(m.b2s(8), 6.0)
        self.assertAlmostEqual(m.b2s(12), 7.0)

    def test_s2b(self):
        m = self.m
        self.assertAlmostEqual(m.s2b(1.0), 2)
        self.assertAlmostEqual(m.s2b(3.0), 5)
        self.assertAlmostEqual(m.s2b(6.5), 10)

    def test_before_zero_continues_with_the_first_tempo(self):
        self.assertAlmostEqual(self.m.b2s(-2), -1.0)
        self.assertAlmostEqual(self.m.s2b(-1.0), -2)

    def test_round_trip(self):
        rnd = random.Random(7)
        pts = [(0, 120)] + [(i * 0.25, rnd.uniform(30, 300)) for i in range(1, 200)]
        m = TempoMap(pts)
        for _ in range(500):
            b = rnd.uniform(0, 80)
            self.assertAlmostEqual(m.s2b(m.b2s(b)), b, places=9)

    def test_bpm_at(self):
        m = self.m
        self.assertEqual(m.bpm_at(0), 120)
        self.assertEqual(m.bpm_at(3.999), 120)
        self.assertEqual(m.bpm_at(4), 60)
        self.assertEqual(m.bpm_at(100), 240)
        self.assertEqual(m.bpm_at_seconds(2.5), 60)
        self.assertAlmostEqual(m.spb_at(5), 1.0)

    def test_breaks(self):
        self.assertEqual(self.m.breaks(0, 4), [])
        self.assertEqual(self.m.breaks(0, 4.01), [4])
        self.assertEqual(self.m.breaks(3, 9), [4, 8])
        self.assertEqual(self.m.breaks(4, 8), [])

    def test_first_difference(self):
        other = TempoMap([{'beat': 0, 'bpm': 120}, {'beat': 4, 'bpm': 60}, {'beat': 10, 'bpm': 240}])
        self.assertEqual(self.m.first_difference(other), 8)
        self.assertIsNone(self.m.first_difference(TempoMap(self.m.points())))
        self.assertEqual(TempoMap.constant(120).first_difference(TempoMap.constant(100)), 0)

    def test_scaled_and_with_base(self):
        s = self.m.with_base(60)
        self.assertEqual(s.key, ((0, 60), (4, 30), (8, 120)))
        with self.assertRaises(TempoError):
            self.m.scaled(0.2)      # 60 * 0.2 = 12 BPM

    def test_ramp(self):
        # 120 -> 100 in una battuta, a sedicesimi
        pts = [(0, 120)] + [(4 + i * 0.25, 120 - (i + 1) * 20 / 16) for i in range(16)]
        m = TempoMap(pts)
        self.assertEqual(len(m), 17)
        self.assertEqual(m.bpm_at(8), 100)
        expected = 2.0 + sum(0.25 * 60.0 / (120 - (i + 1) * 20 / 16) for i in range(16))
        self.assertAlmostEqual(m.b2s(8), expected)


class NormalizeTest(unittest.TestCase):
    def test_sorts_and_drops_repeated_steps(self):
        self.assertEqual(tempo_map.normalize([[8, 100], [0, 120], [4, 120], [6, 100.004]]),
                         [(0, 120), (6, 100)])

    def test_rounds_bpm_to_two_decimals(self):
        self.assertEqual(tempo_map.normalize([{'beat': 0, 'bpm': 133.3333}]), [(0, 133.33)])
        self.assertEqual(tempo_map.normalize([{'beat': 0, 'bpm': 300.000001}]), [(0, 300)])

    def test_refusals(self):
        bad = [
            ('x', 'points'),
            ([], 'points'),
            ([{'beat': 1, 'bpm': 120}], 'points'),
            ([{'beat': 0, 'bpm': 120}, {'beat': 0, 'bpm': 100}], 'points'),
            ([{'beat': 0, 'bpm': 20}], 'points[0].bpm'),
            ([{'beat': 0, 'bpm': True}], 'points[0].bpm'),
            ([{'beat': -1, 'bpm': 120}], 'points[0].beat'),
            ([{'beat': 0, 'bpm': 120, 'x': 1}], 'points[0]'),
            ([{'beat': float('nan'), 'bpm': 120}], 'points[0].beat'),
            ([(0, 120)] + [(i, 100 + i % 2) for i in range(1, 1001)], 'points'),
        ]
        for raw, path in bad:
            with self.assertRaises(TempoError, msg=repr(raw)[:60]) as cm:
                tempo_map.normalize(raw)
            self.assertEqual(cm.exception.path, path)


if __name__ == '__main__':
    unittest.main()
