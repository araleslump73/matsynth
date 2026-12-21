"""Generatore del kit DRS (tools/make_drs_kit.py): scelta dei colpi, zone di velocity, giri
round-robin sugli alias, mix dei microfoni, calibrazione. Dati sintetici, niente rete."""

import io
import math
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile
from array import array

try:
    import numpy as np
except ImportError:                                             # pragma: no cover
    np = None

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))

if np is not None:
    import make_avl_kits as K  # noqa: E402
    import make_drs_kit as D  # noqa: E402
    import drum_kits  # noqa: E402

MOD = struct.pack('<HHhHH', 0x0502, 48, 600, 0, 0)      # velocity -> attenuazione


def _donor(path):
    """Kit Jazz finto 128/32: percussioni GM 27..87, classe esclusiva 2 su 42/44/46."""
    b = K.KitBuilder()
    zones = [K.Zone({K.G_ATTENUATION: 20}, [MOD])]
    for key in range(27, 88):
        data = array('h', (int(3000 * math.sin(2 * math.pi * 220 * i / 44100)) for i in range(13230))).tobytes()
        b.samples.append(((f'{key}-jazz'.encode(), 0, 13230, 0, 13230, 44100, key, 0, 0, 1), data))
        g = {K.G_KEY_RANGE: (key, key), K.G_ROOT_KEY: key, K.G_SAMPLE_ID: len(b.samples) - 1}
        if key in (42, 44, 46):
            g[K.G_EXCLUSIVE] = 2
        zones.append(K.Zone(g))
    b.instruments.append(('jazz', zones))
    b.preset_zones.append(K.Zone({K.G_KEY_RANGE: (27, 87), K.G_INSTRUMENT: 0}))
    b.write(path, 'Jazz', '', bank=128, program=32)


def _takes(n=12):
    """Colpi sintetici: potenze crescenti a passi uguali (rapporto 1,5)."""
    return [D.Take(0.05 * 1.5 ** i, f'S-{i + 1}', f'S-{i + 1}.wav', {'Main': 0}) for i in range(n)]


def _pcm(piece, take):
    amp = 3000 + 2000 * math.log(take.power / 0.05, 1.5)
    n = int(0.2 * D.RATE)
    t = np.arange(n) / D.RATE
    return np.round(amp * np.sin(2 * np.pi * 180 * t) * np.exp(-8 * t)).astype(np.int16)


@unittest.skipIf(np is None, 'numpy non installato')
class SelectionTest(unittest.TestCase):
    def test_velocity_of_follows_the_amplitude_curve(self):
        self.assertEqual(D.velocity_of(49.0, 49.0), 127)
        self.assertEqual(D.velocity_of(49.0 / 16, 49.0), 64)                # un sedicesimo di energia = meta' velocity
        self.assertEqual(D.velocity_of(0.0, 49.0), 1)

    def test_zones_cover_every_velocity_once(self):
        for powers in ([1.0], [0.1, 0.5, 4.0, 30.0, 49.0], [0.0, 0.0, 49.0], [49.0] * 3):
            zones = D.velocity_zones(powers, 49.0)
            self.assertEqual(zones[0][1], 1)
            self.assertEqual(zones[-1][2], 127)
            for (_i, _lo, hi), (_j, lo2, _hi2) in zip(zones, zones[1:]):
                self.assertEqual(lo2, hi + 1)
            self.assertTrue(all(lo <= hi for _i, lo, hi in zones))

    def test_each_take_covers_the_velocity_nearest_to_its_force(self):
        zones = D.velocity_zones([0.1, 2.0, 8.0, 49.0], 49.0)
        for i, lo, hi in zones:
            vel = D.velocity_of([0.1, 2.0, 8.0, 49.0][i], 49.0)
            self.assertTrue(lo <= vel <= hi, (i, lo, vel, hi))

    def test_pools_interleave_and_cover_the_whole_range(self):
        takes = _takes(10)
        pools = D.split_pools(takes, 3)
        self.assertEqual([[t.name for t in p] for p in pools],
                         [['S-1', 'S-4', 'S-7', 'S-10'], ['S-2', 'S-5', 'S-8'], ['S-3', 'S-6', 'S-9']])
        self.assertEqual(sorted(t.name for p in pools for t in p), sorted(t.name for t in takes))
        with self.assertRaises(D.DrsError):
            D.split_pools(takes[:2], 3)

    def test_thin_keeps_softest_and_strongest(self):
        takes = _takes(11)
        thin = D.thin(takes, 2)
        self.assertEqual((thin[0], thin[-1]), (takes[0], takes[-1]))
        self.assertEqual(len(thin), 6)
        self.assertEqual(D.thin(takes, 1), takes)


@unittest.skipIf(np is None, 'numpy non installato')
class SourceTest(unittest.TestCase):
    XML = b"""<instrument name="Kick"><samples>
      <sample name="Kick-2" power="4.5"><audiofile file="samples/2-Kick.wav" filechannel="2" channel="Back"/>
        <audiofile file="samples/2-Kick.wav" filechannel="1" channel="Front"/></sample>
      <sample name="Kick-1" power="0.5"><audiofile file="samples/1-Kick.wav" filechannel="2" channel="Back"/>
        <audiofile file="samples/1-Kick.wav" filechannel="1" channel="Front"/></sample></samples></instrument>"""

    def test_instrument_takes_sorted_by_power(self):
        takes = D.parse_instrument(self.XML)
        self.assertEqual([(t.name, t.power) for t in takes], [('Kick-1', 0.5), ('Kick-2', 4.5)])
        self.assertEqual(takes[0].wav, 'samples/1-Kick.wav')
        self.assertEqual(takes[0].channels, {'Back': 1, 'Front': 0})
        with self.assertRaises(D.DrsError):
            D.parse_instrument(b'<instrument/>')

    @staticmethod
    def wav(frames, tag, bits, rate=44100):
        ch = frames.shape[1]
        if tag == 3:
            raw = frames.astype('<f4').tobytes()
        else:
            raw = np.round(frames * 32767).astype('<i2').tobytes()
        fmt = struct.pack('<HHIIHH', tag, ch, rate, rate * ch * bits // 8, ch * bits // 8, bits)
        return (b'RIFF' + struct.pack('<I', 36 + len(raw)) + b'WAVE' + b'fmt ' + struct.pack('<I', 16) + fmt +
                b'LIST' + struct.pack('<I', 4) + b'abcd' + b'data' + struct.pack('<I', len(raw)) + raw)

    def test_read_wav_streams_the_first_frames(self):
        x = (np.arange(3000 * 3, dtype=np.float32).reshape(3000, 3) % 100) / 200 - 0.25
        for tag, bits in ((3, 32), (1, 16)):
            got, rate = D.read_wav(io.BytesIO(self.wav(x, tag, bits)), 1000)
            self.assertEqual((got.shape, rate), ((1000, 3), 44100))
            np.testing.assert_allclose(got, x[:1000], atol=1e-4)
        with self.assertRaises(D.DrsError):
            D.read_wav(io.BytesIO(b'RIFX0000'), 10)

    def test_zip_source_and_range_free_reading(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('DRSKit/Kick/Kick.xml', self.XML)
        path = os.path.join(tempfile.mkdtemp(), 'k.zip')
        self.addCleanup(shutil.rmtree, os.path.dirname(path), True)
        with open(path, 'wb') as f:
            f.write(buf.getvalue())
        with D.open_source(path) as zf:
            self.assertEqual(len(D.parse_instrument(zf.read('DRSKit/Kick/Kick.xml'))), 2)


@unittest.skipIf(np is None, 'numpy non installato')
class MixTest(unittest.TestCase):
    @staticmethod
    def click(n=4000, at=300):
        x = np.zeros(n, np.float32)
        x[at:at + 200] = np.sin(np.arange(200) * 0.35) * np.hanning(200)
        return x

    def test_inverted_and_delayed_channel_is_realigned(self):
        ref = self.click()
        x = -np.roll(ref, 40)
        sign, lag = D.align_to(ref, x, 600)
        self.assertEqual((sign, lag), (-1.0, 40))
        np.testing.assert_allclose(sign * D.shifted(x, lag)[:3900], ref[:3900], atol=1e-6)

    def test_uncorrelated_channel_left_alone(self):
        rng = np.random.default_rng(3)
        self.assertEqual(D.align_to(self.click(), rng.normal(size=4000).astype(np.float32), 600), (1.0, 0))

    def test_mix_adds_in_phase(self):
        ref = self.click()
        frames = np.stack([ref, -np.roll(ref, 25), np.zeros_like(ref)], axis=1)
        recipe = {'main': {'A': 1.0, 'B': 1.0}, 'room': {'C': 1.0}}
        mono = D.mix_mono(frames, {'A': 0, 'B': 1, 'C': 2}, recipe)
        self.assertAlmostEqual(float(np.max(np.abs(mono))), 2 * float(np.max(np.abs(ref))), delta=0.02)
        with self.assertRaises(D.DrsError):
            D.mix_mono(frames, {'Z': 0}, recipe)

    def test_main_mics_are_never_aligned_beyond_one_ms(self):
        # fronte/retro della cassa: un ritardo di 13 ms (un periodo del corpo) e' un aggancio sbagliato, non fisica
        t = np.arange(8000) / 44100
        ref = (np.sin(2 * np.pi * 80 * t) * np.exp(-15 * t)).astype(np.float32)
        frames = np.stack([ref, np.roll(ref, 580), np.zeros_like(ref)], axis=1)
        mono = D.mix_mono(frames, {'A': 0, 'B': 1, 'C': 2}, {'main': {'A': 1.0, 'B': 1.0}, 'room': {}})
        sign, lag = D.align_to(ref, frames[:, 1], int(D.MAX_MAIN_LAG_S * 44100))
        self.assertLessEqual(abs(lag), int(D.MAX_MAIN_LAG_S * 44100))
        np.testing.assert_allclose(mono, ref + sign * D.shifted(frames[:, 1], lag), atol=1e-5)

    def test_finish_does_not_invent_dc_when_the_hit_starts_at_the_first_sample(self):
        t = np.arange(44100) / 44100
        x = (0.5 * np.sin(2 * np.pi * 60 * t) * np.exp(-6 * t)).astype(np.float32)      # senza continua, attacco subito
        pcm = D.finish(x, 0.6)
        self.assertLess(abs(float(np.mean(pcm))) / int(np.max(np.abs(pcm))), 0.03)

    def test_finish_trims_silence_dc_tail_and_levels(self):
        x = np.zeros(44100, np.float32) + 0.05
        x[8000:8000 + 500] += self.click(500, 0)[:500] * 0.5
        pcm = D.finish(x, 0.3)
        self.assertEqual(pcm.dtype, np.int16)
        self.assertLessEqual(len(pcm), int(0.3 * D.RATE) + D.PRE_ROLL)
        self.assertLess(int(np.argmax(np.abs(pcm) > 0.05 * np.max(np.abs(pcm)))), D.PRE_ROLL + 100)
        self.assertAlmostEqual(int(np.max(np.abs(pcm))) / 32767, 0.9, delta=0.01)
        self.assertEqual(int(pcm[-1]), 0)                                 # coda dissolta
        with self.assertRaises(D.DrsError):
            D.finish(np.zeros(1000, np.float32), 0.3)


@unittest.skipIf(np is None, 'numpy non installato')
class KitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.donor = os.path.join(cls.tmp, 'donor.sf2')
        _donor(cls.donor)
        cls.takes = {p.instrument: _takes() for p in D.PIECES}
        cls.b, cls.alias = D.build_kit(cls.takes, _pcm, K.SoundFont(cls.donor))
        cls.path = os.path.join(cls.tmp, 'kit.sf2')
        cls.b.write(cls.path, 'DRS', 'test', bank=128, program=0)
        cls.font = K.SoundFont(cls.path)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def zones(self, key):
        _n, zones = self.font.preset(128, 0)
        out = []
        for pz in K.split_global(zones, K.G_INSTRUMENT)[1]:
            if pz.has_key(key):
                _i, izones = self.font.instruments[pz.gens[K.G_INSTRUMENT]]
                out += [iz for iz in izones if K.G_SAMPLE_ID in iz.gens and iz.has_key(key)]
        return out

    def names(self, key):
        return {self.font.samples[z.gens[K.G_SAMPLE_ID]][0].split(b'\0')[0].decode() for z in self.zones(key)}

    def test_one_preset_128_0(self):
        self.assertEqual(list(self.font.presets), [(128, 0)])

    def test_alias_map_matches_the_kit_pools(self):
        pools = drum_kits.rr_pools('drs')
        expect = {a: pool[0] for pool in pools.values() for a in pool[1:]}
        self.assertEqual(self.alias, expect)
        self.assertTrue(self.alias)

    def test_every_pool_covers_all_velocities_with_its_own_recordings(self):
        for kick in ((36, 26, 25), (38, 24, 23)):
            seen = []
            for key in kick:
                ranges = sorted(z.gens[K.G_VEL_RANGE] for z in self.zones(key))
                self.assertEqual(ranges[0][0], 1)
                self.assertEqual(ranges[-1][1], 127)
                self.assertTrue(all(b[0] == a[1] + 1 for a, b in zip(ranges, ranges[1:])), ranges)
                seen.append(self.names(key))
            self.assertEqual(len(seen[0] & seen[1] & seen[2]), 0, 'i giri non condividono campioni')
            self.assertEqual(len(set().union(*seen)), sum(map(len, seen)))

    def test_gm_notes_share_the_pool_samples(self):
        self.assertEqual(self.names(35), self.names(36))
        self.assertEqual(self.names(40), self.names(38))

    def test_hihat_pieces_and_aliases_choke_together(self):
        classes = {k: {z.gens.get(K.G_EXCLUSIVE) for z in self.zones(k)} for k in (42, 21, 20, 44, 19, 46, 18)}
        hat = classes[42]
        self.assertEqual(len(hat), 1)
        self.assertNotIn(None, hat)
        self.assertTrue(all(c == hat for c in classes.values()), classes)
        for key in (36, 38, 51, 71):
            self.assertTrue(hat.isdisjoint({z.gens.get(K.G_EXCLUSIVE) for z in self.zones(key)}), key)

    def test_notes_are_not_cut_by_note_off(self):
        for key in (36, 26, 42, 46):
            for z in self.zones(key):
                self.assertGreaterEqual(z.gens[D.G_RELEASE], 7000)
                self.assertGreaterEqual(z.gens[D.G_HOLD], 7000)

    def test_missing_percussion_comes_from_the_donor(self):
        self.assertEqual(self.names(39), {'39-jazz'})                     # battito di mani
        self.assertNotIn('36-jazz', self.names(36))

    def test_all_samples_registered_for_calibration(self):
        used = {z.gens[K.G_SAMPLE_ID] for k in self.b.avl_layers for _vr, where in self.b.avl_layers[k].items()
                for idx, pos in where for z in [self.b.instruments[idx][1][pos]]}
        self.assertEqual(used, self.b.avl_samples)
        self.assertIn(26, self.b.avl_layers)                              # anche gli alias si calibrano


@unittest.skipIf(np is None or not shutil.which('fluidsynth'), 'servono numpy e fluidsynth')
class CalibrationTest(unittest.TestCase):
    def test_alias_keys_calibrated_against_their_gm_key(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        donor = os.path.join(tmp, 'donor.sf2')
        _donor(donor)
        b, alias = D.build_kit({p.instrument: _takes() for p in D.PIECES}, _pcm, K.SoundFont(donor))
        lines = []
        K.calibrate(b, 'drs', tmp, 'fluidsynth', donor, log=lines.append, alias=alias, label='DRS')
        self.assertTrue(any(' DRS ' in line for line in lines))
        probes = sorted(p for p in K.layer_probes(b) if p[0] in (36, 26, 25))
        self.assertTrue({26, 25} <= {k for k, _v in probes})
        ref = K.render_levels(donor, K.DONOR_PROGRAM, sorted({(alias.get(k, k), v) for k, v in probes}), tmp)
        got = K.render_levels(os.path.join(tmp, 'kit.sf2'), K.OUT_PROGRAM, probes, tmp)
        offsets = [got[(k, v)] - ref[(alias.get(k, k), v)] for k, v in probes]
        self.assertLess(max(offsets) - min(offsets), 1.5, offsets)        # gli alias suonano come il pezzo primario


if __name__ == '__main__':
    unittest.main()
