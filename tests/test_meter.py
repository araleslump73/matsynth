"""Metro N/D (meter.py, contracts.md 1.2): validazione, durate, gruppi e accenti."""

import unittest

import helpers  # noqa: F401  (mette matsynth_web in sys.path)

import meter
from meter import Meter


class NormalizeTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(meter.normalize(4), Meter(4, 4, None))
        self.assertEqual(meter.normalize(7, 8), Meter(7, 8, None))
        self.assertEqual(meter.normalize(12, 8), Meter(12, 8, None))
        self.assertEqual(meter.normalize(2, 2), Meter(2, 2, None))
        self.assertEqual(meter.normalize(1, 16), Meter(1, 16, None))
        self.assertEqual(meter.normalize(16, 4), Meter(16, 4, None))

    def test_invalid(self):
        for args in ((0, 4), (17, 4), (4, 3), (4, 32), (4, 1), ('4', 4), (True, 4), (4, None),
                     (3.5, 4), (None, 4)):
            with self.assertRaises(ValueError, msg=args):
                meter.normalize(*args)

    def test_groups(self):
        self.assertEqual(meter.normalize(7, 8, [3, 2, 2]), Meter(7, 8, (3, 2, 2)))
        # uguali a quelli automatici -> None (non si salvano)
        self.assertEqual(meter.normalize(7, 8, [2, 2, 3]).groups, None)
        self.assertEqual(meter.normalize(4, 4, [1, 1, 1, 1]).groups, None)
        self.assertEqual(meter.normalize(4, 4, [2, 2]).groups, (2, 2))
        for bad in ([3, 3], [], [0, 7], [2.0, 5], 'abc', [True, 6], [-1, 8]):
            with self.assertRaises(ValueError, msg=bad):
                meter.normalize(7, 8, bad)


class DurationTest(unittest.TestCase):
    def test_bar_and_pulse(self):
        self.assertEqual(meter.bar_beats(4, 4), 4.0)
        self.assertEqual(meter.bar_beats(3, 4), 3.0)
        self.assertEqual(meter.bar_beats(6, 8), 3.0)
        self.assertEqual(meter.bar_beats(7, 8), 3.5)
        self.assertEqual(meter.bar_beats(12, 8), 6.0)
        self.assertEqual(meter.bar_beats(2, 2), 4.0)
        self.assertEqual(meter.pulse_beats(8), 0.5)
        self.assertEqual(meter.pulse_beats(2), 2.0)
        self.assertEqual(Meter(7, 8, None).bar_beats, 3.5)

    def test_bar_index(self):
        self.assertEqual(meter.bar_index(3.4999999999, 7, 8), 1)
        self.assertEqual(meter.bar_index(3.49, 7, 8), 0)
        self.assertEqual(meter.bar_index(7.0, 7, 8), 2)
        self.assertEqual(meter.bar_index(8, 4, 4), 2)


class GroupsAndAccentsTest(unittest.TestCase):
    def test_default_groups(self):
        self.assertEqual(meter.default_groups(4, 4), [1, 1, 1, 1])
        self.assertEqual(meter.default_groups(6, 8), [3, 3])
        self.assertEqual(meter.default_groups(9, 8), [3, 3, 3])
        self.assertEqual(meter.default_groups(12, 8), [3, 3, 3, 3])
        self.assertEqual(meter.default_groups(5, 8), [2, 3])
        self.assertEqual(meter.default_groups(7, 8), [2, 2, 3])
        self.assertEqual(meter.default_groups(8, 8), [2, 2, 2, 2])
        self.assertEqual(meter.default_groups(3, 8), [3])
        self.assertEqual(meter.default_groups(2, 8), [2])
        for n in range(1, 17):
            for d in meter.VALID_DEN:
                self.assertEqual(sum(meter.default_groups(n, d)), n)

    def _accents(self, num, den, groups=None):
        return [meter.pulse_accent(i, num, den, groups) for i in range(num)]

    def test_accents(self):
        # in /4 il click di sempre: accento sull'1, le altre piene
        self.assertEqual(self._accents(4, 4), [0, 1, 1, 1])
        self.assertEqual(self._accents(3, 4), [0, 1, 1])
        self.assertEqual(self._accents(6, 8), [0, 2, 2, 1, 2, 2])
        self.assertEqual(self._accents(7, 8), [0, 2, 1, 2, 1, 2, 2])
        self.assertEqual(self._accents(7, 8, (3, 2, 2)), [0, 2, 2, 1, 2, 1, 2])
        self.assertEqual(meter.pulse_accent(9, 6, 8), meter.pulse_accent(3, 6, 8))
        self.assertEqual(Meter(7, 8, None).accent(4), meter.ACCENT_GROUP)


if __name__ == '__main__':
    unittest.main()
