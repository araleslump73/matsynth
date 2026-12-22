"""Note registrate mostrate in Studio durante il Record: raggruppate nel daw_tick (campo `rec`), niente
evento per nota; i vecchi eventi senza ascoltatori (midi_event_new, record_activity, midi_playback_beat)
non partono piu'."""
import time
import unittest

import mido

import helpers
from helpers import wait_until


class FakeSocket:
    def __init__(self):
        self.sent = []

    def emit(self, event, data=None, **kw):
        self.sent.append((event, data))


class RecViewTest(unittest.TestCase):
    def test_notes_ride_in_the_tick(self):
        sock = FakeSocket()
        daw, fi, _ = helpers.make_daw(socketio=sock)
        self.addCleanup(daw.stop_all)
        daw.arm_track(3, True)
        self.assertTrue(daw.start_recording(3))
        time.sleep(0.03)
        fi.feed(mido.Message('note_on', channel=3, note=50, velocity=80))
        fi.feed(mido.Message('control_change', channel=3, control=1, value=10))
        fi.feed(mido.Message('note_off', channel=3, note=50, velocity=0))
        self.assertTrue(wait_until(lambda: len(daw.tracks[3]) == 3))
        ticks = lambda: [d for e, d in sock.sent if e == 'daw_tick' and 'rec' in d]
        self.assertTrue(wait_until(lambda: ticks(), timeout=2))
        rec = [r for d in ticks() for r in d['rec']]
        self.assertEqual([(r[0], r[2], r[3]) for r in rec], [(3, 50, 80), (3, 50, 0)])      # il CC non si mostra
        daw.stop_recording()
        names = {e for e, _ in sock.sent}
        self.assertFalse(names & {'midi_event_new', 'record_activity', 'midi_playback_beat'})

    def test_tick_carries_pi_clock_and_loop(self):
        # `pm` = ora monotonica del Pi in cui `t` valeva (la pagina stima da sola il ritardo di rete); `loop` solo col loop acceso.
        sock = FakeSocket()
        daw, fi, _ = helpers.make_daw(socketio=sock)
        self.addCleanup(daw.stop_all)
        daw.arm_track(3, True)
        self.assertTrue(daw.start_recording(3))
        ticks = lambda: [d for e, d in sock.sent if e == 'daw_tick']
        self.assertTrue(wait_until(lambda: ticks(), timeout=2))
        t0 = time.monotonic()
        tick = ticks()[-1]
        self.assertIn('pm', tick)
        self.assertLessEqual(tick['pm'], t0)
        self.assertGreater(tick['pm'], t0 - 1.0)
        self.assertNotIn('loop', tick)
        daw.stop_recording()

    def test_tick_rate(self):
        import daw_recorder
        self.assertGreaterEqual(daw_recorder.TICK_S, 0.2)


if __name__ == '__main__':
    unittest.main()
