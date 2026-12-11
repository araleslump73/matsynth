"""Record con il loop acceso (solo MIDI): le note entrano dove si sentono, dentro il loop, e dal giro dopo
si riascoltano; posizione e playback girano insieme al Record."""

import time
import unittest

import mido

import helpers


def on(note, vel=90):
    return mido.Message('note_on', channel=0, note=note, velocity=vel)


def off(note):
    return mido.Message('note_off', channel=0, note=note, velocity=0)


class LoopRecordTests(unittest.TestCase):
    def setUp(self):
        self.daw = helpers.make_daw()[0]             # 120 BPM: 1 battito = 0.5 s
        self.daw.set_loop_points(4.0, 8.0)           # 2 s .. 4 s
        self.daw.loop_enabled = True

    def fake_take(self, initial=2.0):
        daw = self.daw
        daw._rec_tracks, daw._rec_start_time, daw._rec_initial_pos = frozenset({0}), 1000.0, initial
        daw._rec_cycle = (2.0, 4.0)
        daw._recording_channels = [0]
        daw._record_start_event_index = {0: len(daw.tracks[0])}

    def stamps(self):
        return [(round(b, 4), d[0] & 0xF0, d[1]) for b, d in self.daw.tracks[0]]

    def test_place_wraps_inside_the_loop(self):
        daw = self.daw
        self.fake_take(initial=1.0)                  # parte prima del loop: il primo giro arriva da li'
        self.assertEqual(daw._rec_place(0.5), (1.5, 0))
        self.assertEqual(daw._rec_place(3.5), (2.5, 1))
        self.assertEqual(daw._rec_place(5.5), (2.5, 2))

    def test_notes_land_where_they_are_heard(self):
        daw = self.daw
        self.fake_take()
        try:
            daw._on_router_input([0], on(60), 1002.5)        # 4.5 s -> giro 1, a 2.5 s = battito 5
            daw._on_router_input([0], off(60), 1002.75)
        finally:
            daw._rec_tracks = frozenset()
        self.assertEqual(self.stamps(), [(5.0, 0x90, 60), (5.5, 0x80, 60)])

    def test_note_held_across_the_loop_end_closes_at_the_end(self):
        daw = self.daw
        self.fake_take()
        try:
            daw._on_router_input([0], on(60), 1001.5)        # 3.5 s = battito 7
            daw._on_router_input([0], off(60), 1002.5)       # giro dopo: rilascio riavvolto PRIMA della note-on
        finally:
            daw._rec_tracks = frozenset()
        (b_on, _k, _n), (b_off, k_off, _n2) = self.stamps()
        self.assertEqual((b_on, k_off), (7.0, 0x80))
        self.assertTrue(b_on < b_off < 8.0)

    def test_stop_closes_notes_of_earlier_laps_at_the_loop_end(self):
        daw = self.daw
        self.fake_take()
        try:
            daw._on_router_input([0], on(60), 1001.5)        # giro 0, battito 7
            daw._on_router_input([0], on(62), 1002.5)        # giro 1, battito 5
        finally:
            daw._rec_tracks = frozenset()
        daw._rec_lap = 1
        daw._rec_cycle_close(stop_beat=6.0)
        offs = {n: b for b, k, n in self.stamps() if k == 0x80}
        self.assertEqual(offs[62], 6.0)
        self.assertTrue(7.0 < offs[60] < 8.0)

    def test_take_is_heard_from_the_next_lap(self):
        daw = self.daw
        daw.add_note(1, 40, 100, 4.0, 0.5)                   # un'altra traccia, nel loop
        self.fake_take()
        try:
            daw._on_router_input([0], on(60), 1001.0)        # battito 6
            daw._on_router_input([0], off(60), 1001.25)
        finally:
            daw._rec_tracks = frozenset()
        base, _k = daw._playback_events()
        merged = daw._with_take(base)
        self.assertEqual(len(merged), len(base) + 2)
        self.assertEqual([round(e[0], 4) for e in merged], sorted(round(e[0], 4) for e in merged))
        self.assertIn((3.0, 0, [0x90, 60, 90]), [(round(t, 4), c, list(d)) for t, c, d in merged])

    def test_record_on_an_empty_song_loops(self):
        daw = self.daw
        daw.set_loop_points(0.0, 0.5)                        # 0.25 s
        daw.arm_track(0, True)
        self.assertTrue(daw.start_recording(return_to_start=False))
        try:
            self.assertTrue(daw.is_playing)                  # il playback gira anche senza altre tracce
            time.sleep(0.6)
            self.assertLess(daw.timeline_position, 0.26)
            self.assertGreater(daw._rec_lap, 0)
        finally:
            daw.stop_recording()
        self.assertFalse(daw.is_playing)
        self.assertIsNone(daw._rec_cycle)

    def test_record_starting_after_the_loop_starts_at_its_beginning(self):
        daw = self.daw
        daw.timeline_position = 10.0
        daw.arm_track(0, True)
        self.assertTrue(daw.start_recording(return_to_start=True))
        try:
            self.assertEqual(daw._rec_initial_pos, 2.0)
        finally:
            daw.stop_recording()
        self.assertAlmostEqual(daw.timeline_position, 2.0)


if __name__ == '__main__':
    unittest.main()
