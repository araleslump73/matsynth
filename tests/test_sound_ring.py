"""Il batterista sente se l'accordo tiene o si spegne: SoundFont, Mug-73, suoni sconosciuti."""

import math
import os
import struct
import time
import tempfile
import unittest
import unittest.mock

from helpers import make_daw, wait_until

import drum_follow
import drummer
import sf2_env
import sound_ring

CH = 9


def _chunk(cid, data):
    return cid + struct.pack('<I', len(data)) + data + (b'\0' if len(data) & 1 else b'')


def make_sf2(path, presets, samples=()):
    """SF2 minimo: presets = [(banco, programma, {generatore: valore})], uno strumento per preset;
    samples = [(forma d'onda a 16 bit, frequenza)]: il generatore 53 sceglie il campione (0 se manca)."""
    phdr = pbag = pgen = inst = ibag = igen = b''
    pgen_n = igen_n = 0
    for i, (bank, program, gens) in enumerate(presets):
        phdr += struct.pack('<20sHHHIII', b'P%d' % i, program, bank, i, 0, 0, 0)
        pbag += struct.pack('<HH', pgen_n, 0)
        pgen += struct.pack('<HH', 41, i)
        pgen_n += 1
        inst += struct.pack('<20sH', b'I%d' % i, i)
        ibag += struct.pack('<HH', igen_n, 0)
        gens = dict(gens)
        sample = gens.pop(53, 0)
        for oper, value in sorted(gens.items()):
            igen += struct.pack('<Hh', oper, value)
            igen_n += 1
        igen += struct.pack('<HH', 53, sample)
        igen_n += 1
    n = len(presets)
    phdr += struct.pack('<20sHHHIII', b'EOP', 0, 0, n, 0, 0, 0)
    pbag += struct.pack('<HH', pgen_n, 0)
    pgen += struct.pack('<HH', 0, 0)
    inst += struct.pack('<20sH', b'EOI', n)
    ibag += struct.pack('<HH', igen_n, 0)
    igen += struct.pack('<HH', 0, 0)
    smpl, shdr = b'', b''
    for i, (wave, rate) in enumerate(samples):
        start = len(smpl) // 2
        smpl += struct.pack('<%dh' % len(wave), *wave) + b'\0' * 92       # 46 campioni di silenzio dopo
        shdr += struct.pack('<20sIIIIIBbHH', b'S%d' % i, start, start + len(wave), start, start + len(wave),
                            rate, 60, 0, 0, 1)
    shdr += b'EOS'.ljust(46, b'\0')
    pdta = b'pdta' + b''.join(_chunk(c, d) for c, d in (
        (b'phdr', phdr), (b'pbag', pbag), (b'pmod', b'\0' * 10), (b'pgen', pgen), (b'inst', inst),
        (b'ibag', ibag), (b'imod', b'\0' * 10), (b'igen', igen), (b'shdr', shdr)))
    body = b'sfbk' + _chunk(b'LIST', b'INFO' + _chunk(b'ifil', b'\2\0\4\0')) \
        + _chunk(b'LIST', b'sdta' + _chunk(b'smpl', smpl or b'\0' * 64)) + _chunk(b'LIST', pdta)
    with open(path, 'wb') as f:
        f.write(_chunk(b'RIFF', body))


def decaying(rate=8000, seconds=4.0, half_life=0.25):
    """Una sinusoide che si spegne: -6 dB ogni `half_life` secondi."""
    return [int(20000 * 0.5 ** (i / rate / half_life) * math.sin(2 * math.pi * 220 * i / rate))
            for i in range(int(rate * seconds))]


def wait_ready(font_path, bank, program):
    font = sf2_env.load(font_path)
    for _ in range(500):
        if font.ready(bank, program):
            return
        time.sleep(0.01)
    raise AssertionError('analisi del preset non finita')


PIANO = {36: 1200, 37: 960, 54: 1}   # decadimento 2 s, sustain -96 dB: si spegne (campione in loop)
PAD = {34: 0, 36: 1200, 37: 0, 54: 1}  # resta


class Sf2Test(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, 'test.sf2')
        make_sf2(self.path, [(0, 0, PIANO), (0, 89, PAD), (0, 5, {36: 1200, 37: 960, 40: 100, 54: 1}),
                             (0, 1, {37: 0}), (0, 2, {37: 0, 54: 1})], samples=[(decaying(), 8000)])

    def tearDown(self):
        self.dir.cleanup()

    def test_ring_from_the_volume_envelope(self):
        font = sf2_env.SoundFont(self.path)
        self.assertAlmostEqual(font.ring(0, 0), 2.0 * sf2_env.RING_DB / 96.0, places=3)
        self.assertEqual(font.ring(0, 89), sf2_env.SUSTAINED)
        self.assertIsNone(font.ring(0, 42))                                  # preset assente
        # keynumToVolEnvDecay: le note acute si spengono prima.
        self.assertLess(font.ring(0, 5, key=84), font.ring(0, 5, key=36))

    def test_ring_from_the_sample(self):
        """Inviluppo aperto ma campione senza loop che si spegne (pianoforte campionato)."""
        font = sf2_env.SoundFont(self.path)
        # -12 dB = due tempi di dimezzamento: 0,5 s (a finestre di 50 ms).
        self.assertAlmostEqual(font.ring(0, 1, key=60), 0.5, delta=0.06)
        self.assertLess(font.ring(0, 1, key=72), font.ring(0, 1, key=60))  # piu' acuta = piu' veloce
        self.assertEqual(font.ring(0, 2), sf2_env.SUSTAINED)                # in loop: conta l'inviluppo
        self.assertAlmostEqual(sf2_env.ring_from_waveform([1000] * 800, 8000), 0.1)  # finisce prima

    def test_unreadable_file_is_unknown(self):
        bad = os.path.join(self.dir.name, 'bad.sf2')
        with open(bad, 'wb') as f:
            f.write(b'not a soundfont')
        self.assertIsNone(sf2_env.load(bad))
        self.assertIsNone(sf2_env.load(os.path.join(self.dir.name, 'missing.sf2')))
        self.assertIsNone(sound_ring.ring_for({'destination': {'kind': 'internal'},
                                               'sound': {'bank': 0, 'program': 0}}, bad))

    def test_parts(self):
        internal = lambda program: {'destination': {'kind': 'internal'},  # noqa: E731
                                    'sound': {'bank': 0, 'program': program}}
        self.assertIsNone(sound_ring.ring_for(internal(0), self.path))     # prima si analizza, in un thread
        self.assertIsNone(sound_ring.ring_for(internal(89), self.path))
        wait_ready(self.path, 0, 0)
        wait_ready(self.path, 0, 89)
        key, fn = sound_ring.ring_for(internal(0), self.path)
        self.assertLess(fn(60), 1.0)
        self.assertEqual(sound_ring.ring_for(internal(89), self.path)[1](60), sf2_env.SUSTAINED)
        self.assertNotEqual(key, sound_ring.ring_for(internal(89), self.path)[0])
        self.assertIsNone(sound_ring.ring_for(internal(0), None))
        fantom = {'destination': {'kind': 'external', 'device_alias': 'fantom'},
                  'sound': {'bank_msb': 0, 'bank_lsb': 0, 'program': 3}}
        self.assertIsNone(sound_ring.ring_for(fantom, self.path))
        self.assertEqual(sound_ring.in_beats(fn, 120)(60), fn(60) * 2)

    def test_mug73_envelope(self):
        self.assertEqual(sound_ring.mug73_ring({'aA': 0.7, 'aD': 0.7, 'aS': 10}), sf2_env.SUSTAINED)
        pluck = sound_ring.mug73_ring({'aA': 0, 'aD': 0.55, 'aS': 0})
        self.assertGreater(pluck, 0.0)
        self.assertLess(pluck, sound_ring.mug73_ring({'aA': 0, 'aD': 0.8, 'aS': 2}))
        self.assertIsNone(sound_ring.mug73_ring({'aA': None, 'aD': None, 'aS': None}))


def song(pedal_last=False, hold_keys=0.5):
    """Melodia di 6 battute, poi un accordo a battuta 7: tasti tenuti `hold_keys`, col pedale per 6."""
    notes = [(60 + b % 5, 90, float(b), b + 1.0) for b in range(0, 24)]
    notes += [(p, 100, 24.0, 24.0 + hold_keys) for p in (48, 55, 60, 64)]
    pedal = {0: [(24.1, 30.0)]} if pedal_last else None
    return {0: notes}, pedal


def ending(ctx, end=40):
    events = drummer.generate({'style': 'rock', 'loudness': 0.8, 'seed': 3}, 0, end, context=ctx)
    return [b for b, d in events if d[0] & 0xF0 == 0x90 and b > 24.5]


class FinalChordTest(unittest.TestCase):
    def test_decaying_sound_with_pedal_is_a_tail(self):
        notes, pedal = song(pedal_last=True)
        piano = drum_follow.build(notes, 4, None, pedal, {0: lambda p: 3.0})
        self.assertFalse(piano.final_held)
        self.assertFalse(ending(piano))                       # colpo sull'accordo, poi lascia suonare

    def test_sustaining_sound_with_pedal_is_held(self):
        notes, pedal = song(pedal_last=True)
        pad = drum_follow.build(notes, 4, None, pedal, {0: lambda p: sf2_env.SUSTAINED})
        self.assertTrue(pad.final_held)
        self.assertAlmostEqual(pad.final_release, 30.0)
        late = ending(pad)
        self.assertTrue(late)                                 # rullo finche' l'accordo suona
        self.assertLess(max(late), 30.5)

    def test_unknown_sound_counts_the_fingers(self):
        notes, pedal = song(pedal_last=True)
        only_pedal = drum_follow.build(notes, 4, None, pedal)
        self.assertFalse(only_pedal.final_held)
        self.assertFalse(ending(only_pedal))
        notes, _ = song(hold_keys=6.0)
        fingers = drum_follow.build(notes, 4)
        self.assertTrue(fingers.final_held)
        self.assertTrue(ending(fingers))

    def test_a_decaying_sound_does_not_fill_a_gap(self):
        """Una nota lunga di pianoforte che si e' gia' spenta: il buco dopo e' un vuoto vero."""
        notes = [(60, 90, float(b), b + 0.9) for b in range(0, 16)] + [(60, 90, 16.0, 24.0)] \
            + [(60, 90, float(b), b + 0.9) for b in range(24, 40)]
        self.assertFalse(drum_follow.build({0: notes}, 4).gaps)
        self.assertTrue(drum_follow.build({0: notes}, 4, ring={0: lambda p: 2.0}).gaps)


class DawTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, 'test.sf2')
        make_sf2(self.path, [(0, 0, PIANO), (0, 89, PAD)])
        self.daw = make_daw()[0]

    def tearDown(self):
        self.dir.cleanup()

    def test_changing_sound_regenerates_the_drummer(self):
        daw = self.daw
        res = daw.set_drum_clip(CH, start_beat=0, end_beat=40, drums={'style': 'rock', 'loudness': 0.8, 'seed': 3})
        cid = res['clip']['id']
        for b in range(0, 24):
            daw.add_note(0, 60 + b % 5, 90, float(b), 1.0)
        for p in (48, 55, 60, 64):
            daw.add_note(0, p, 100, 24.0, 6.0)               # accordo finale tenuto con le dita
        tail = lambda: [b for (b, d), c in zip(daw.tracks[CH], daw.event_clips[CH])  # noqa: E731
                        if c == cid and d[0] & 0xF0 == 0x90 and b > 24.5]
        self.assertTrue(tail())                                # sconosciuto: le dita lo tengono
        undo = daw.get_state()['undo_label']
        parts = daw.router.get_parts()
        parts[0] = dict(parts[0], destination={'kind': 'internal', 'channel': 0, 'device_alias': None},
                        sound={'bank': 0, 'program': 0, 'name': 'Piano'})
        daw.soundfont_path = lambda: self.path
        with unittest.mock.patch.object(daw.router, 'get_parts', return_value=parts):
            daw.refresh_drums_for_sound()                      # analisi in un thread, poi si rigenera da solo
            self.assertTrue(wait_until(lambda: not tail(), timeout=5))   # pianoforte: niente rullo
            parts[0] = dict(parts[0], sound={'bank': 0, 'program': 89, 'name': 'Pad'})
            daw.refresh_drums_for_sound()
            self.assertTrue(wait_until(tail, timeout=5))       # pad: tiene
        self.assertEqual(daw.get_state()['undo_label'], undo)  # non e' una modifica del brano


if __name__ == '__main__':
    unittest.main()
