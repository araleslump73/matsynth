"""Generatore delle batterie AVL (tools/make_avl_kits.py): mappa GM, hi-hat che si
ferma, percussioni del kit Jazz, calibrazione dei volumi. SoundFont sintetici."""

import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))

import make_avl_kits as M  # noqa: E402

RATE = 22050


def _tone(seconds, freq=220.0, amp=8000):
    n = int(seconds * RATE)
    return array('h', (int(amp * math.sin(2 * math.pi * freq * i / RATE)) for i in range(n))).tobytes()


def _sample(b, name, seconds, amp=8000, pitch=60):
    data = _tone(seconds, amp=amp)
    n = len(data) // 2
    b.samples.append(((name.encode()[:20], 0, n, 0, n, RATE, pitch, 0, 0, 1), data))
    return len(b.samples) - 1


def make_avl(path, open_hat_s=1.0):
    """Come i kit AVL: banco 0 programma 0, una zona preset per nota 36..64, due strati di velocity.
    Alcuni strumenti hanno la nota d'intonazione nella zona globale, altri usano quella del campione."""
    b = M.KitBuilder()
    for key in range(36, 65):
        seconds = open_hat_s if key == 46 else 0.3
        zones = []
        if key % 2:
            zones.append(M.Zone({M.G_ROOT_KEY: key}))
        for lo, hi, amp in ((1, 77, 4000), (78, 127, 8000)):
            sid = _sample(b, f'{key}-avl-{lo}', seconds, amp, pitch=key)   # suona alla sua altezza
            zones.append(M.Zone({M.G_KEY_RANGE: (0, 127), M.G_VEL_RANGE: (lo, hi), 38: 7973, M.G_SAMPLE_ID: sid}))
        b.instruments.append((f'avl-{key}', zones))
        b.preset_zones.append(M.Zone({M.G_KEY_RANGE: (key, key), M.G_INSTRUMENT: len(b.instruments) - 1}))
    b.write(path, 'Fake AVL', '', bank=0, program=0)


MOD = struct.pack('<HHhHH', 0x0502, 48, 600, 0, 0)      # velocity -> attenuazione


def make_donor(path):
    """Come il kit Jazz di MatSynth.sf2 (128/32): zona preset globale, uno strumento per
    tutte le note 24..87 con modulatori, classe esclusiva 1 su 71/72 (fischietti)."""
    b = M.KitBuilder()
    zones = [M.Zone({M.G_ATTENUATION: 20}, [MOD])]
    for key in range(24, 88):
        sid = _sample(b, f'{key}-jazz', 0.3, 3000)
        g = {M.G_KEY_RANGE: (key, key), M.G_ROOT_KEY: key, M.G_SAMPLE_ID: sid}
        if key in (71, 72):
            g[M.G_EXCLUSIVE] = 1
        if key in (42, 44, 46):
            g[M.G_EXCLUSIVE] = 2
        zones.append(M.Zone(g, [MOD] if key == 80 else []))
    b.instruments.append(('jazz', zones))
    b.preset_zones.append(M.Zone({16: 30}))                             # globale: mandata riverbero
    b.preset_zones.append(M.Zone({M.G_KEY_RANGE: (24, 87), 8: 9000, M.G_INSTRUMENT: 0}))
    b.write(path, 'Jazz', '', bank=128, program=32)


def _key_zones(font, key):
    """[(zona preset, zona strumento, zona globale strumento)] che suonano `key` nel preset 128/0."""
    _n, zones = font.preset(128, 0)
    pglob, plocal = M.split_global(zones, M.G_INSTRUMENT)
    out = []
    for pz in plocal:
        if pz.has_key(key):
            _i, izones = font.instruments[pz.gens[M.G_INSTRUMENT]]
            ig, il = M.split_global(izones, M.G_SAMPLE_ID)
            out += [(pz, iz, ig) for iz in il if iz.has_key(key)]
    return out


class AvlKitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.avl_path = os.path.join(cls.tmp, 'avl.sf2')
        cls.donor_path = os.path.join(cls.tmp, 'donor.sf2')
        make_avl(cls.avl_path)
        make_donor(cls.donor_path)
        cls.out = {}
        for kit in ('pearl', 'zeppelin'):
            path = os.path.join(cls.tmp, kit + '.sf2')
            M.build_kit(kit, M.SoundFont(cls.avl_path), M.SoundFont(cls.donor_path)).write(path, kit, 'test')
            cls.out[kit] = M.SoundFont(path)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def sample_name(self, font, iz):
        return font.samples[iz.gens[M.G_SAMPLE_ID]][0].split(b'\0')[0].decode()

    def test_one_preset_bank_128_program_0(self):
        for font in self.out.values():
            self.assertEqual(list(font.presets), [(128, 0)])

    def test_gm_notes_come_from_avl_pieces(self):
        for kit, font in self.out.items():
            for gm, (src, _shift) in M.AVL_MAP[kit].items():
                names = {self.sample_name(font, iz) for _p, iz, _g in _key_zones(font, gm)}
                self.assertEqual(names, {f'{src}-avl-1', f'{src}-avl-78'}, (kit, gm))

    def test_velocity_layers_kept(self):
        zones = _key_zones(self.out['pearl'], 38)
        self.assertEqual(sorted(iz.gens[M.G_VEL_RANGE] for _p, iz, _g in zones), [(1, 77), (78, 127)])

    def test_pitch_follows_the_new_note(self):
        """Suonata sulla nota GM, ogni zona da' l'altezza che aveva sulla nota AVL (piu' lo spostamento)."""
        avl = M.SoundFont(self.avl_path)
        for kit, font in self.out.items():
            for gm, (src, shift) in M.AVL_MAP[kit].items():
                _n, pz = avl.preset(0, 0)
                inst = [z for z in pz if z.has_key(src)][0].gens[M.G_INSTRUMENT]
                ig, _l = M.split_global(avl.instruments[inst][1], M.G_SAMPLE_ID)
                src_root = ig.gens[M.G_ROOT_KEY] if ig else src            # altezza del campione
                for _p, iz, _g in _key_zones(font, gm):
                    self.assertEqual(gm - iz.gens[M.G_ROOT_KEY], src - src_root + shift, (kit, gm))

    def test_hihat_choke_class(self):
        for font in self.out.values():
            classes = {k: {iz.gens.get(M.G_EXCLUSIVE) for _p, iz, _g in _key_zones(font, k)} for k in range(24, 88)}
            hat = classes[42]
            self.assertEqual(len(hat), 1)
            self.assertEqual(classes[44], hat)
            self.assertEqual(classes[46], hat)
            self.assertNotIn(None, hat)
            self.assertEqual(classes[71], {1})                    # classe del donatore conservata
            others = [k for k in classes if k not in M.HIHAT_KEYS]
            self.assertTrue(all(classes[k] != hat for k in others))

    def test_missing_percussion_from_donor_with_generators_and_modulators(self):
        font = self.out['pearl']
        for key in (24, 52, 60, 75, 87):
            zones = _key_zones(font, key)
            self.assertEqual([self.sample_name(font, iz) for _p, iz, _g in zones], [f'{key}-jazz'])
            pz, _iz, ig = zones[0]
            self.assertEqual(pz.gens[16], 30)                     # zona globale del preset unita
            self.assertEqual(pz.gens[8], 9000)
            self.assertEqual(ig.mods, [MOD])                      # zona globale dello strumento
        _p, iz, _g = _key_zones(font, 80)[0]
        self.assertEqual(iz.mods, [MOD])

    def test_only_needed_samples_are_copied(self):
        font = self.out['zeppelin']
        names = {s[0].split(b'\0')[0].decode() for s in font.samples}
        self.assertNotIn('36-jazz', names)                        # sostituito dalla cassa AVL
        self.assertNotIn('48-avl-1', names)                       # nota AVL non usata
        self.assertIn('45-avl-1', names)

    def test_samples_are_padded_and_loops_relative(self):
        font = self.out['pearl']
        for i, s in enumerate(font.samples):
            nxt = font.samples[i + 1][1] if i + 1 < len(font.samples) else len(font.smpl) // 2
            self.assertGreaterEqual(nxt - s[2], 46)
            self.assertEqual(font.smpl[2 * s[2]:2 * s[2] + 92], bytes(92))
            self.assertTrue(s[1] <= s[3] <= s[4] <= s[2])

    def test_missing_avl_note_is_an_error(self):
        avl = M.SoundFont(self.avl_path)
        avl.presets[(0, 0)][1][:] = [z for z in avl.presets[(0, 0)][1] if not z.has_key(64)]
        with self.assertRaises(M.Sf2Error):
            M.build_kit('pearl', avl, M.SoundFont(self.donor_path))

    def test_attenuation_added_on_top_of_source(self):
        b = M.build_kit('pearl', M.SoundFont(self.avl_path), M.SoundFont(self.donor_path))
        b.set_attenuation({38: 50, 60: 25})
        b.set_attenuation({38: 100})                               # si riparte dalla sorgente
        by_key = {z.key_range()[0]: z for z in b.preset_zones}
        self.assertEqual(by_key[38].gens[M.G_ATTENUATION], 100)
        self.assertNotIn(M.G_ATTENUATION, by_key[60].gens)
        self.assertNotIn(M.G_ATTENUATION, by_key[36].gens)


class CalibrationStepTest(unittest.TestCase):
    def test_louder_piece_is_lowered(self):
        att, g = M.calibration_step({}, {36: 50.0, 60: 40.0}, {36: 44.0, 60: 40.0}, 0.0, {36}, {})
        self.assertAlmostEqual(att[36], 6.0)
        self.assertEqual(g, 0.0)
        self.assertEqual(att[60], 0.0)

    def test_quieter_piece_lowers_everything_else(self):
        att, g = M.calibration_step({}, {36: 50.0, 38: 40.0, 60: 40.0}, {36: 44.0, 38: 43.0, 60: 40.0},
                                    0.0, {36, 38}, {})
        self.assertAlmostEqual(g, 3.0)
        self.assertEqual(att[38], 0.0)
        self.assertEqual(att[60], 3.0)
        # al passo dopo la cassa scende anche dei 3 dB comuni
        att2, g2 = M.calibration_step(att, {36: 44.0, 38: 43.0, 60: 37.0}, {36: 44.0, 38: 43.0, 60: 40.0},
                                      g, {36, 38}, {})
        self.assertAlmostEqual(att2[36], 6.0 + 3.0)
        self.assertAlmostEqual(g2, 3.0)

    def test_soft_layer_short_does_not_lower_the_kit(self):
        att, g = M.calibration_step({}, {(36, 13): 20.0, (36, 90): 50.0, (60, 100): 40.0},
                                    {(36, 13): 28.0, (36, 90): 44.0, (60, 100): 40.0},
                                    0.0, {(36, 13), (36, 90)}, {}, soft={(36, 13)})
        self.assertEqual(g, 0.0)
        self.assertEqual(att[(36, 13)], 0.0)
        self.assertAlmostEqual(att[(36, 90)], 6.0)

    def test_trim(self):
        att, _g = M.calibration_step({}, {36: 50.0}, {36: 44.0}, 0.0, {36}, {36: 2.0})
        self.assertAlmostEqual(att[36], 4.0)                        # 2 dB piu' forte del riferimento


@unittest.skipUnless(shutil.which('fluidsynth'), 'fluidsynth non installato')
class FluidSynthTest(unittest.TestCase):
    """Con FluidSynth vero: il chiuso ferma l'aperto; la calibrazione allinea i livelli."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.avl = os.path.join(self.tmp, 'avl.sf2')
        self.donor = os.path.join(self.tmp, 'donor.sf2')
        make_avl(self.avl, open_hat_s=2.0)
        make_donor(self.donor)
        self.b = M.build_kit('zeppelin', M.SoundFont(self.avl), M.SoundFont(self.donor))
        self.kit = os.path.join(self.tmp, 'kit.sf2')

    def tail_db(self, notes):
        """Livello fra 0,5 e 1 s di un rendering con `notes` [(secondi, nota)] sul canale 10."""
        ev = bytearray(b'\x00\xc9\x00')
        last = 0
        for t, key in notes:
            tick = int(t * 960)
            ev += M._vlq(tick - last) + bytes([0x99, key, 100])
            last = tick
        ev += M._vlq(960 * 2 - last) + b'\xff\x2f\x00'
        mid = os.path.join(self.tmp, 't.mid')
        with open(mid, 'wb') as f:
            f.write(b'MThd' + struct.pack('>IHHH', 6, 0, 1, 480) + b'MTrk' + struct.pack('>I', len(ev)) + bytes(ev))
        wav = os.path.join(self.tmp, 't.wav')
        subprocess.run(['fluidsynth', '-ni', '-q', '-R', '0', '-C', '0', '-T', 'wav', '-F', wav, self.kit, mid],
                       check=True, capture_output=True)
        with wave.open(wav) as w:
            rate = w.getframerate()
            pcm = array('h')
            pcm.frombytes(w.readframes(w.getnframes()))
        seg = pcm[int(0.5 * rate) * 2:int(1.0 * rate) * 2]
        p = sum(x * x for x in seg) / max(1, len(seg))
        return 10 * math.log10(p) if p else -200.0

    def test_closed_hat_chokes_open(self):
        self.b.write(self.kit, 'kit', '')
        # FluidSynth ferma la nota con un rilascio rapido (circa 100 dB/s), non di colpo
        alone = self.tail_db([(0, 46)])
        self.assertLess(self.tail_db([(0, 46), (0.2, 42)]), alone - 20)
        self.assertLess(self.tail_db([(0, 46), (0.2, 44)]), alone - 20)
        self.assertGreater(self.tail_db([(0, 46), (0.2, 38)]), alone - 3)   # il rullante non la ferma

    def test_calibration_matches_reference(self):
        """Ogni strato di velocity di ogni pezzo AVL suona come il Jazz alla sua velocity centrale."""
        att, g = M.calibrate(self.b, 'zeppelin', self.tmp, 'fluidsynth', self.donor, log=lambda *_: None)
        probes = sorted(M.layer_probes(self.b))
        self.assertEqual({v for _k, v in probes}, {39, 103})               # strati 1-77 e 78-127
        donor_keys = [(k, M.REF_VELOCITY) for k in (52, 60, 75)]
        ref = M.render_levels(self.donor, M.DONOR_PROGRAM, probes + donor_keys, self.tmp)
        got = M.render_levels(os.path.join(self.tmp, 'kit.sf2'), M.OUT_PROGRAM, probes + donor_keys, self.tmp)
        for p in probes + donor_keys:
            self.assertAlmostEqual(got[p] - ref[p], -g, delta=1.0, msg=p)

    def test_samples_normalized_only_avl(self):
        gains = self.b.normalize_avl_samples(-1.0)
        self.assertTrue(gains)
        names = {self.b.samples[s][0][0].split(b'\0')[0].decode() for s in gains}
        self.assertTrue(all('-avl-' in n for n in names), names)
        for s in gains:
            a = array('h', self.b.samples[s][1])
            self.assertAlmostEqual(20 * math.log10(max(map(abs, a)) / 32767), -1.0, delta=0.05)
        self.assertEqual(self.b.normalize_avl_samples(-1.0), {})             # gia' a posto

    def test_layer_attenuation_on_instrument_zones(self):
        self.b.set_layer_attenuation({(38, (1, 77)): 50})
        self.b.set_layer_attenuation({(38, (1, 77)): 80})                    # si riparte dalla sorgente
        for vr, where in self.b.avl_layers[38].items():
            for idx, pos in where:
                z = self.b.instruments[idx][1][pos]
                self.assertEqual(z.gens.get(M.G_ATTENUATION), 80 if vr == (1, 77) else None)

if __name__ == '__main__':
    unittest.main()
