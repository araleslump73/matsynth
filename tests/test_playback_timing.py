"""Temporizzazione del Play: eventi puntuali anche con le attese lunghe, Stop immediato, nessun giro a vuoto."""
import time
import unittest
from unittest import mock

import mido

from helpers import make_daw

import daw_recorder


def _note_ons(sent):
    return [(t, m.note) for t, m in sent if m.type == 'note_on' and m.velocity]


class PlaybackTimingTests(unittest.TestCase):
    def setUp(self):
        self.daw, _, self.out = make_daw(bpm=120)          # 1 beat = 0,5 s
        self.log = []
        send = self.out.send
        self.out.send = lambda m: (self.log.append((time.monotonic(), m)), send(m))

    def tearDown(self):
        self.daw.stop_playback()

    def test_events_on_time_across_gaps(self):
        for note, beat in ((60, 0.0), (61, 0.5), (62, 0.52), (63, 1.4)):
            self.daw.add_note(0, note, 100, beat, 0.01)
        self.assertTrue(self.daw.start_playback())
        time.sleep(0.9)
        ons = _note_ons(self.log)
        self.assertEqual([n for _, n in ons], [60, 61, 62, 63])
        t0 = ons[0][0]
        for (t, _), want in zip(ons, (0.0, 0.25, 0.26, 0.70)):
            self.assertAlmostEqual(t - t0, want, delta=0.008)

    def test_stop_in_long_gap_is_immediate_and_position_exact(self):
        self.daw.add_note(0, 60, 100, 0.0, 0.1)
        self.daw.add_note(0, 61, 100, 100.0, 1.0)
        self.assertTrue(self.daw.start_playback())
        time.sleep(0.3)
        before = time.monotonic()
        self.daw.stop_playback()
        self.assertLess(time.monotonic() - before, 0.05)
        self.assertAlmostEqual(self.daw.timeline_position, 0.3, delta=0.05)

    def test_does_not_spin_between_events(self):
        self.daw.add_note(0, 60, 100, 0.0, 0.1)
        self.daw.add_note(0, 61, 100, 100.0, 1.0)
        waits = []
        wait = self.daw.stop_event.wait
        with mock.patch.object(self.daw.stop_event, 'wait', side_effect=lambda s=None: (waits.append(s), wait(s))[1]):
            self.assertTrue(self.daw.start_playback())
            time.sleep(0.5)
            self.daw.stop_playback()
        self.assertLess(len(waits), 60)                     # ~25 al secondo di passo massimo, non 1000
        self.assertTrue(all(s <= daw_recorder.PLAY_NAP_S for s in waits))

    def test_each_send_gets_its_own_message(self):
        for beat in (0.0, 0.2, 0.4):
            self.daw.add_note(0, 60, 100, beat, 0.05)
        self.assertTrue(self.daw.start_playback())
        time.sleep(0.4)
        ons = [m for _, m in self.log if isinstance(m, mido.Message) and m.type == 'note_on' and m.velocity]
        self.assertEqual(len(ons), 3)
        self.assertEqual(len({id(m) for m in ons}), 3)


if __name__ == '__main__':
    unittest.main()
