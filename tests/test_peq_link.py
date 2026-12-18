import math
import unittest

import helpers  # noqa: F401  (mette matsynth_web nel percorso)
import peq_link


def biquad_gain_db(v_band, hz, fs=48000.0):
    """Guadagno in dB a `hz` di una banda campana/shelf descritta da 4 valori (RBJ, come peq.h)."""
    kind = int(v_band[0] * 4 + 0.5)
    f0 = 20.0 * 1000.0 ** v_band[1]
    db = (v_band[2] - 0.5) * 30.0
    q = 0.3 * (10.0 / 0.3) ** v_band[3]
    A = 10 ** (db / 40.0)
    w = 2 * math.pi * f0 / fs
    cs, sn = math.cos(w), math.sin(w)
    al = sn / (2 * q)
    if kind == 2:
        b = (1 + al * A, -2 * cs, 1 - al * A)
        a = (1 + al / A, -2 * cs, 1 - al / A)
    else:
        sa = 2 * math.sqrt(A) * al
        if kind == 1:
            b = (A * ((A + 1) - (A - 1) * cs + sa), 2 * A * ((A - 1) - (A + 1) * cs), A * ((A + 1) - (A - 1) * cs - sa))
            a = ((A + 1) + (A - 1) * cs + sa, -2 * ((A - 1) + (A + 1) * cs), (A + 1) + (A - 1) * cs - sa)
        else:
            b = (A * ((A + 1) + (A - 1) * cs + sa), -2 * A * ((A - 1) + (A + 1) * cs), A * ((A + 1) + (A - 1) * cs - sa))
            a = ((A + 1) - (A - 1) * cs + sa, 2 * ((A - 1) - (A + 1) * cs), (A + 1) - (A - 1) * cs - sa)
    z = complex(math.cos(2 * math.pi * hz / fs), math.sin(2 * math.pi * hz / fs))
    num = b[0] + b[1] / z + b[2] / z ** 2
    den = a[0] + a[1] / z + a[2] / z ** 2
    return 20 * math.log10(abs(num / den))


class PeqLinkTest(unittest.TestCase):
    def test_defaults_are_flat_and_a_copy(self):
        d = peq_link.defaults()
        self.assertEqual(len(d), 18)
        self.assertTrue(peq_link.is_flat(d))
        d[0] = 1
        self.assertEqual(peq_link.defaults()[0], 0.0)

    def test_clean(self):
        self.assertEqual(peq_link.clean([]), peq_link.defaults())
        got = peq_link.clean([1.5, -1, 0.25])
        self.assertEqual(got[:3], [1.0, 0.0, 0.25])
        self.assertEqual(got[3:], peq_link.defaults()[3:])
        for bad in (None, 'x', {}, [0.5] * 19, [True], ['a'], [float('nan')], [float('inf')]):
            self.assertIsNone(peq_link.clean(bad))

    def test_is_flat(self):
        v = peq_link.defaults()
        v[4] = 0.7                                  # banda 1 a +6 dB
        self.assertFalse(peq_link.is_flat(v))
        v = peq_link.defaults()
        v[0] = 1.0                                  # low cut acceso
        self.assertFalse(peq_link.is_flat(v))
        v = peq_link.defaults()
        v[2] = 1.0                                  # un taglio e' sempre attivo
        self.assertFalse(peq_link.is_flat(v))
        self.assertFalse(peq_link.is_flat('x'))

    def test_from_legacy(self):
        self.assertTrue(peq_link.is_flat(peq_link.from_legacy(0, 0, 0)))
        v = peq_link.from_legacy(6, -12, 12)
        self.assertEqual(len(v), 18)
        self.assertAlmostEqual(v[4], 0.7, places=3)
        self.assertAlmostEqual(v[8], 0.1, places=3)
        self.assertAlmostEqual(v[16], 0.9, places=3)
        self.assertAlmostEqual(20.0 * 1000 ** v[3], 100, delta=0.1)
        self.assertAlmostEqual(20.0 * 1000 ** v[7], 1000, delta=0.5)
        self.assertAlmostEqual(20.0 * 1000 ** v[15], 8000, delta=4)
        self.assertAlmostEqual(0.3 * (10 / 0.3) ** v[5], 0.7071, places=2)
        self.assertAlmostEqual(0.3 * (10 / 0.3) ** v[9], 0.7, places=2)
        self.assertEqual((v[2], v[6], v[14]), (0.25, 0.5, 0.75))
        self.assertEqual(v[10:14], [0.5, peq_link.DEFAULT[11], 0.5, peq_link.DEFAULT[13]])
        # la campana a 1 kHz da +6 dB (legacy) a 1 kHz fa +6 dB
        m = peq_link.from_legacy(0, 6, 0)
        self.assertAlmostEqual(biquad_gain_db(m[6:10], 1000.0), 6.0, delta=0.1)

    def test_command(self):
        line = peq_link.command(3, peq_link.defaults())
        self.assertTrue(line.startswith('peq 3 0.0000 0.4628 '))
        self.assertEqual(len(line.split()), 20)


if __name__ == '__main__':
    unittest.main()
