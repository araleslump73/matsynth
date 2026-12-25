"""Convertitore dei nastri del Mellotron (tools/make_mellotron_tapes.py) su un SoundFont sintetico: zone, accordatura,
livelli, silenzio iniziale, loop e formato dei file."""

import os
import re
import sys
import tempfile
import unittest

try:
    import numpy as np
except ImportError:                                             # pragma: no cover
    np = None

ROOT = os.path.join(os.path.dirname(__file__), '..')
sys.path.insert(0, os.path.join(ROOT, 'tools'))

if np is not None:
    import make_avl_kits as K  # noqa: E402
    import make_mellotron_tapes as M  # noqa: E402

RATE = 22050


def _tone(key, cents=0.0, amp=0.3, secs=3.0, silence=0):
    f = 440.0 * 2 ** ((key - 69 + cents / 100.0) / 12)
    t = np.arange(int(secs * RATE)) / RATE
    x = sum(np.sin(2 * np.pi * f * h * t) / h for h in (1, 2, 3)) * amp * 0.6
    return np.concatenate([np.zeros(silence), x])


def _font(path, specs):
    """specs: [(tasto, campioni float, generatori, root del campione, pitchCorrection)]"""
    b = K.KitBuilder()
    zones = []
    for key, x, gens, root, corr in specs:
        data = np.rint(x * 32767).astype('<i2').tobytes()
        n = len(data) // 2
        b.samples.append(((b's%d' % key, 0, n, 0, n, RATE, root, corr, 0, 1), data))
        zones.append(K.Zone({K.G_KEY_RANGE: (key, key), **gens, K.G_SAMPLE_ID: len(b.samples) - 1}))
    b.instruments.append(('tiny', zones))
    b.preset_zones.append(K.Zone({K.G_INSTRUMENT: 0}))
    b.write(path, 'Tiny', 'Nastro di prova', bank=0, program=8)
    return K.SoundFont(path)


@unittest.skipIf(np is None, 'numpy non installato')
class TapeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.sf2 = os.path.join(self.dir.name, 't.sf2')

    def test_zone_tuning_and_attenuation(self):
        x = _tone(60)
        font = _font(self.sf2, [(60, x, {}, 60, 0), (61, x, {M.G_FINE: 7, K.G_ATTENUATION: 100}, 60, -5),
                                (62, x, {K.G_ROOT_KEY: 61, M.G_COARSE: 1}, 60, 0)])
        self.assertEqual(M.find_zone(font, 8, 60)[1:], (RATE, 0.0, 0.0))
        _pcm, _r, cents, att = M.find_zone(font, 8, 61)
        self.assertEqual(cents, 102.0)                          # un tasto sopra la root, +7 fine, -5 del campione
        self.assertAlmostEqual(att, -4.0)
        self.assertEqual(M.find_zone(font, 8, 62)[2], 200.0)
        with self.assertRaises(M.TapeError):
            M.find_zone(font, 8, 70)

    def test_measures(self):
        self.assertAlmostEqual(M.measure_cents(_tone(57, 18), RATE, 57), 18, delta=2)
        self.assertAlmostEqual(M.measure_cents(_tone(57, -40), RATE, 57), -40, delta=2)
        d = M.k_loudness(_tone(60, amp=0.4), RATE) - M.k_loudness(_tone(60, amp=0.2), RATE)
        self.assertAlmostEqual(d, 6.02, delta=0.05)

    def test_silence_removed_only_when_long(self):
        self.assertEqual(M.lead_silence(_tone(60, silence=60), RATE), 0)             # 3 ms: resta
        cut = M.lead_silence(_tone(60, silence=2205), RATE)                          # 100 ms: via
        self.assertTrue(2205 - 60 <= cut <= 2205)

    def test_corrections_keep_small_differences(self):
        c = M.tune_offsets([10, 12, 8, 10, 55, 10, 10])
        self.assertAlmostEqual(c[0], -10)
        self.assertAlmostEqual(c[1], -10)                        # +2 rispetto alla mediana: resta
        self.assertAlmostEqual(c[4], -10 - 25)                   # +45: resta stonato di KEEP_CENTS
        g = M.level_gains([-12, -13, -11, -12, -2, -12, -12, -12, -12])
        self.assertAlmostEqual(g[1], g[0])
        self.assertAlmostEqual(-2 + g[4], M.TARGET_DB + M.KEEP_DB)

    def test_loop_joins_similar_points(self):
        rng = np.random.RandomState(1)
        t = np.arange(8 * RATE) / RATE
        x = 0.3 * np.sin(2 * np.pi * 220 * t) * (1 + 0.2 * np.sin(2 * np.pi * 0.7 * t)) + 0.002 * rng.randn(len(t))
        x[int(6.8 * RATE):] *= np.linspace(1, 0, len(x) - int(6.8 * RATE))
        s, e, xf, corr = M.find_loop(x, RATE)
        self.assertGreater(corr, 0.98)
        self.assertGreaterEqual(s, xf)
        self.assertTrue(M.LOOP_MIN_S <= (e - s) / RATE <= M.LOOP_MAX_S)
        a, b = x[s - xf:s], x[e - xf:e]                          # le due parti che si dissolvono: stesso livello
        self.assertLess(abs(20 * np.log10(np.std(a) / np.std(b))), 1.0)

    def test_files(self):
        specs = [(k, _tone(k, cents=5, amp=0.1 + 0.02 * (k - 43), silence=2205 if k == 44 else 0), {}, k, 0)
                 for k in range(43, 48)]
        font = _font(self.sf2, specs)
        M.build_tape(font, 'mk2_violins', '3 Violins MkII', 8, self.dir.name, keys=range(43, 48))
        folder = os.path.join(self.dir.name, 'mk2_violins')
        idx = M.read_idx(os.path.join(folder, 'tape.idx'))
        raw = np.fromfile(os.path.join(folder, 'tape.raw'), '<i2')
        self.assertEqual((idx['id'], idx['rate'], idx['samples']), ('mk2_violins', RATE, len(raw)))
        self.assertEqual([n['key'] for n in idx['notes']], [43, 44, 45, 46, 47])
        end = 0
        for n, (_k, x, _g, _r, _c) in zip(idx['notes'], specs):
            self.assertEqual(n['offset'], end + M.PAD)           # margine muto prima di ogni tasto
            self.assertFalse(raw[end:n['offset']].any())
            end = n['offset'] + n['length']
            self.assertAlmostEqual(n['cents'], -5, delta=2)
            self.assertTrue(n['xfade'] <= n['loop_start'] < n['loop_end'] <= n['length'])
            self.assertGreaterEqual(n['loop_end'] - n['loop_start'], n['xfade'] + M.PAD)
            pcm = np.rint(x * 32767).astype('<i2')               # campioni copiati tali e quali
            np.testing.assert_array_equal(raw[n['offset']:end], pcm[len(pcm) - n['length']:])
        self.assertLess(idx['notes'][1]['length'], len(specs[1][1]) - 2000)
        self.assertFalse(raw[end:].any())
        self.assertEqual(len(raw) - end, M.PAD)

    def test_wider_vibrato(self):
        t = np.arange(4 * RATE) / RATE
        cents = 4.0 * np.sin(2 * np.pi * 5.3 * t) * np.clip(t / 0.5, 0, 1)
        phase = 2 * np.pi * np.cumsum(440.0 * 2 ** (cents / 1200)) / RATE
        x = 0.3 * np.sin(phase) + 0.1 * np.sin(2 * phase)
        mid = slice(RATE, 3 * RATE)
        self.assertAlmostEqual(np.ptp(M.vibrato_curve(x, RATE, 69)[mid]) / 2, 4.0, delta=0.3)
        y = M.widen_vibrato(x, RATE, 69, 1.6)
        self.assertEqual(len(y), len(x))
        wide = M.vibrato_curve(y, RATE, 69)[mid]
        self.assertAlmostEqual(np.ptp(wide) / 2, 6.4, delta=0.5)
        self.assertAlmostEqual(M.measure_cents(y, RATE, 69), M.measure_cents(x, RATE, 69), delta=1.0)
        self.assertGreater(np.corrcoef(wide, cents[mid])[0, 1], 0.98)    # stessi tempi, solo piu' largo
        np.testing.assert_allclose(M.widen_vibrato(x, RATE, 69, 1.0), x, atol=1e-3)
        steady = _tone(69, secs=4.0)
        np.testing.assert_allclose(M.widen_vibrato(steady, RATE, 69, 1.6)[mid], steady[mid], atol=5e-3)

    def test_same_tapes_as_the_daemon(self):
        with open(os.path.join(ROOT, 'home/matteo/mellotron/mellotrond.cpp'), encoding='utf-8') as f:
            src = f.read()
        ids = re.search(r'kTapeIds\[kTapes\] = \{(.*?)\}', src, re.S).group(1)
        self.assertEqual(re.findall(r'"(\w+)"', ids), [t[0] for t in M.TAPES])
        self.assertEqual(int(re.search(r'kPad = (\d+)', src).group(1)), M.PAD)


if __name__ == '__main__':
    unittest.main()
