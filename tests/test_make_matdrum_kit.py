"""Convertitore di kit per Matdrum (tools/make_matdrum_kit.py): scelta degli strati, pan/mono, formato dei file e
confronto col rendering di FluidSynth. Usa un SoundFont sintetico; le prove col render richiedono fluidsynth."""

import os
import shutil
import sys
import tempfile
import unittest

try:
    import numpy as np
except ImportError:                                             # pragma: no cover
    np = None

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

if np is not None:
    import make_avl_kits as K  # noqa: E402
    import make_matdrum_kit as M  # noqa: E402
    import drum_eq  # noqa: E402

HAVE_FLUID = shutil.which('fluidsynth') is not None


def _tiny_kit(path):
    """Kit 128/0: 36 con due strati (1..60, 61..127), 38 con una coppia pan -500/+500 (stereo vera),
    42 con classe esclusiva 1 e pan a sinistra (mono con gl/gr)."""
    rng = np.random.RandomState(3)
    b = K.KitBuilder()
    izs = []

    def add(gens, amp, n=22050):
        data = np.rint(rng.uniform(-1, 1, n) * np.exp(-np.arange(n) / 4000.0) * amp).astype('<i2').tobytes()
        b.samples.append(((f's{len(b.samples)}'.encode(), 0, n, 0, n, 44100, 60, 0, 0, 1), data))
        g = {K.G_ROOT_KEY: 60, K.G_SAMPLE_ID: len(b.samples) - 1}
        g.update(gens)
        izs.append(g)

    add({K.G_KEY_RANGE: (36, 36), K.G_VEL_RANGE: (1, 60), K.G_ATTENUATION: 100}, 4000)
    add({K.G_KEY_RANGE: (36, 36), K.G_VEL_RANGE: (61, 127)}, 12000)
    add({K.G_KEY_RANGE: (38, 38), 17: -500}, 9000)
    add({K.G_KEY_RANGE: (38, 38), 17: 500}, 5000)
    add({K.G_KEY_RANGE: (42, 42), 17: -300, K.G_EXCLUSIVE: 1}, 8000)
    b.instruments.append(('tiny', [K.Zone(g) for g in izs]))
    b.preset_zones.append(K.Zone({K.G_KEY_RANGE: (27, 60), K.G_INSTRUMENT: 0}))
    b.write(path, 'Tiny', 'Kit di prova', bank=128, program=0)


@unittest.skipIf(np is None, 'numpy non installato')
class PureTest(unittest.TestCase):
    def test_pieces_and_alignment_come_from_drum_eq(self):
        self.assertEqual(drum_eq.piece_of(36), drum_eq.KICK)
        self.assertEqual(drum_eq.piece_of(80), drum_eq.PERC)

    def test_attenuation_model_clamps_at_zero(self):
        self.assertAlmostEqual(M.att_db(0.0, 127, 127), 0.0)
        self.assertAlmostEqual(M.att_db(0.0, 64, 127), 40 * np.log10(127 / 64))
        self.assertAlmostEqual(M.att_db(-5.2, 127, 100), max(0.0, -5.2 + 40 * np.log10(1.27)))
        self.assertEqual(M.att_db(-30.0, 127, 127), 0.0)                      # kit alzato: mai guadagno > 1
        self.assertAlmostEqual(M.att_db(0.0, 64, 127, velcb=800), 800 / 960 * 40 * np.log10(127 / 64))
        self.assertAlmostEqual(M.hit_gain(6.0, 127), 10 ** (-6.0 / 20))

    def test_layers_split_overlapping_zones(self):
        table = {60: [(0, 70), (0, 101)], 61: [(1, 40), (41, 127)], 62: [(0, 127)]}
        self.assertEqual(M.layers_of(60, table), [(0, 70), (71, 101)])
        self.assertEqual(M.layers_of(61, table), [(1, 40), (41, 127)])
        self.assertEqual(M.layers_of(62, table), [(0, 127)])

    def test_center_never_zero(self):
        self.assertEqual(M.center((0, 0)), 1)
        self.assertEqual(M.center((0, 127)), 64)
        self.assertEqual(M.center((103, 127)), 115)

    def test_pan_and_mono_detect_scaled_copies(self):
        rng = np.random.RandomState(1)
        m = rng.uniform(-1, 1, 2000)
        x = np.stack([m * 0.25, m], axis=1)
        gl, gr = M.pan_of(x)
        self.assertAlmostEqual(gl, 0.25)
        self.assertEqual(gr, 1.0)
        mono, ok = M.mono_of(x, gl, gr)
        self.assertTrue(ok)
        self.assertTrue(np.allclose(mono, m))
        y = np.stack([m, rng.uniform(-1, 1, 2000)], axis=1)
        self.assertFalse(M.mono_of(y, *M.pan_of(y))[1])

    def test_trim_hit_cuts_silence_and_tail(self):
        x = np.zeros((48000, 2), dtype=np.float32)
        x[100:600] = 0.5
        x[600:700] = 1e-6                                       # sotto -90 dBFS
        h = M.trim_hit(x, 48000)
        self.assertEqual(len(h), 500)
        self.assertIsNone(M.trim_hit(np.zeros((100, 2), dtype=np.float32), 100))
        self.assertEqual(len(M.trim_hit(x, 300)), 300)          # lunghezza massima

    def test_trim_hit_keeps_short_clicks_unfaded(self):
        x = np.zeros((4800, 2), dtype=np.float32)
        x[:141] = 0.3 * np.linspace(1.0, 1e-4, 141)[:, None]      # finisce a -90 dBFS: coda naturale
        h = M.trim_hit(x, 4800)
        self.assertEqual(len(h), 140)
        self.assertAlmostEqual(float(h[70, 0]), float(x[70, 0]), places=6)   # niente dissolvenza


@unittest.skipIf(np is None or not HAVE_FLUID, 'servono numpy e fluidsynth')
class KitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.sf2 = os.path.join(cls.tmp, 'tiny.sf2')
        _tiny_kit(cls.sf2)
        cls.out = os.path.join(cls.tmp, 'kit')
        b = M.build(cls.sf2, 'pearl', cls.tmp, log=lambda *_: None)
        cls.stats = M.write_kit(b, cls.sf2, cls.out, 'Tiny')
        cls.kit = M.load_kit(cls.out)
        cls.b = b

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_layer_attenuation_from_generators(self):
        self.assertAlmostEqual(self.b['params'][(36, (1, 60))][0], 100 * 0.04 + M.A_OFFSET)   # 100 cB x 0,4 / 10 + offset
        self.assertEqual(self.b['params'][(36, (61, 127))][1], 960)

    def test_files_are_consistent(self):
        k = self.kit
        self.assertEqual(sorted(k['notes']), [36, 38, 42])
        self.assertEqual([(l['vmin'], l['vmax']) for l in k['notes'][36]['layers']][:1], [(1, 60)])
        total = len(k['pcm'])
        for no in k['notes'].values():
            for ly in no['layers']:
                for off, ln, ch, sc in ly['hits']:
                    self.assertGreater(sc, 0.0)
                    self.assertEqual(off % drum_eq.ALIGN, 0)
                    self.assertLessEqual(off + ln * ch, total)
        self.assertEqual(self.stats['clipped'], 0)

    def test_pan_exclusive_and_stereo(self):
        k = self.kit
        self.assertGreater(k['notes'][42]['gr'], 0.0)
        self.assertEqual(k['notes'][42]['gl'], 1.0)                       # pan a sinistra: gl > gr
        self.assertLess(k['notes'][42]['gr'], 1.0)
        self.assertTrue(all(h[2] == 1 for ly in k['notes'][42]['layers'] for h in ly['hits']))
        self.assertTrue(all(h[2] == 2 for ly in k['notes'][38]['layers'] for h in ly['hits']))
        with open(os.path.join(self.out, 'kit.idx')) as f:
            lines = f.read().split('\n')
        self.assertEqual(lines[0], 'matdrum 2')
        self.assertIn('note 42 %d %s %s 1' % (drum_eq.HIHAT, '1', '%.9g' % k['notes'][42]['gr']), lines)

    def test_layer_centre_matches_fluidsynth_level(self):
        for n, v, cc in ((36, 30, 127), (36, 94, 127), (38, 64, 127), (42, 64, 127), (36, 127, 64), (36, 94, 20)):
            ref = M.render_notes(self.sf2, [(n, v, cc, 1.0)], self.tmp)[0]
            mine = M.play_hit(self.kit, n, v, cc)
            got = M._db(M._rms(mine, 1.0), M._rms(ref, 1.0))
            self.assertAlmostEqual(got, 0.0, delta=0.3, msg=(n, v, cc))

    def test_verify_reports_small_errors(self):
        r = M.verify(self.sf2, self.out, self.tmp, 'fluidsynth', M.DEFAULT_GAIN, log=lambda *_: None)
        self.assertLess(r['max_abs'], 0.3)

    def test_kit_json(self):
        import json
        with open(os.path.join(self.out, 'kit.json')) as f:
            j = json.load(f)
        self.assertEqual(j['name'], 'Tiny')
        self.assertEqual(j['fluidsynth_gain'], M.DEFAULT_GAIN)
        self.assertIn('Kit di prova', j['license'])
        self.assertEqual(set(j['notes']), {'36', '38', '42'})


if __name__ == '__main__':
    unittest.main()
