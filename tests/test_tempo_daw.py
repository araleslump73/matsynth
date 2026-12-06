"""Traccia Tempo nella DAW: playback, seek, loop, Record, metronomo, BPM, annulla e progetto con una tempo map."""

import json
import threading
import time
import unittest
import unittest.mock

import mido

import helpers
import midi_router
import project_store as ps
from tempo_map import TempoMap


class TempoDawTests(unittest.TestCase):
    def setUp(self):
        self.daw = helpers.make_daw()[0]
        self.ramp = TempoMap([(0, 120), (4, 60)])           # battiti 0..4 = 2 s, poi 1 s per battito

    def test_playback_events_follow_the_map(self):
        daw = self.daw
        for b in (0, 2, 4, 6):
            daw.add_note(0, 60, 100, b, 0.5)
        _a, ka = daw._playback_events()
        daw.tempo = self.ramp
        b, kb = daw._playback_events()
        self.assertNotEqual(ka, kb)                         # la map e' nella chiave della cache
        ons = [e[0] for e in b if e[2][0] & 0xF0 == 0x90]
        self.assertEqual(ons, [0.0, 1.0, 2.0, 4.0])

    def test_seek_loop_and_durations_use_the_map(self):
        daw = self.daw
        daw.tempo = self.ramp
        daw.add_note(0, 60, 100, 6.0, 1.0)                  # finisce al battito 7 = 5 s
        self.assertTrue(daw.seek_to_beat(6))
        self.assertEqual(daw.timeline_position, 4.0)
        daw.set_loop_points(2.0, 6.0)
        daw.loop_enabled = True
        self.assertEqual(daw.audio_loop(), (1.0, 4.0))
        self.assertEqual(daw.get_state()['max_duration'], 5.0)
        self.assertEqual(daw.song_end_seconds(), 5.0)

    def test_record_stamps_beats_with_the_map(self):
        daw = self.daw
        daw.tempo = self.ramp
        daw._rec_tracks, daw._rec_start_time, daw._rec_initial_pos = frozenset({0}), 1000.0, 1.0
        try:
            daw._on_router_input([0], mido.Message('note_on', channel=0, note=60, velocity=90), 1002.0)   # a 3 s
        finally:
            daw._rec_tracks = frozenset()
        self.assertAlmostEqual(daw.tracks[0][-1][0], 5.0)      # 2 s = 4 battiti, poi 1 s = 1 battito

    def test_metronome_counts_beats_with_the_map(self):
        daw = self.daw
        daw.tempo = TempoMap([(0, 120), (2, 60)])
        daw.timeline_position = 2.0                         # a 120 fisso sarebbe il battito 4 (accento): qui e' il 3
        sent = []
        with unittest.mock.patch.object(daw.router, 'internal_available', return_value=True), \
                unittest.mock.patch.object(daw.router, 'send_internal', side_effect=sent.append):
            daw.metronome_stop_event.clear()
            daw.last_beat = -1
            th = threading.Thread(target=daw._metronome_loop)
            th.start()
            helpers.wait_until(lambda: sent, timeout=2)
            daw.metronome_stop_event.set()
            th.join(2)
        self.assertEqual(sent[0].note, midi_router.CLICK_NOTE)
        self.assertEqual(daw.last_beat, 3)

    def test_set_bpm_scales_the_tempo_track(self):
        daw = self.daw
        daw.tempo_track, daw.tempo = True, self.ramp
        self.assertTrue(daw.set_bpm(60))
        self.assertEqual(daw.tempo.key, ((0, 60), (4, 30)))
        self.assertFalse(daw.set_bpm(40))                   # il secondo gradino andrebbe a 20 BPM
        self.assertEqual(daw.tempo.key, ((0, 60), (4, 30)))
        daw.tempo_track = False
        self.assertTrue(daw.set_bpm(100))
        self.assertEqual(daw.tempo.key, ((0, 100),))

    def test_set_tempo_map_is_one_undo_step_and_waits_for_stop(self):
        daw = self.daw
        rev = daw.revision
        res = daw.set_tempo_map(self.ramp, True, expected_revision=rev)
        self.assertEqual(res['tempo'], self.ramp.points())
        self.assertGreater(daw.revision, rev)
        self.assertEqual(daw.get_state()['tempo'], self.ramp.points())
        self.assertEqual(daw.set_tempo_map(self.ramp, True)['changed'], 0)       # uguale: nessun livello in piu'
        self.assertTrue(daw.undo())
        self.assertEqual((daw.tempo_track, daw.tempo.key, daw.get_state()['tempo']), (False, ((0, 120),), None))
        self.assertTrue(daw.redo())
        self.assertEqual(daw.tempo, self.ramp)
        self.assertIsNone(daw.set_tempo_map(TempoMap.constant(90), True, expected_revision=rev))
        self.assertEqual(daw.last_error['code'], 'REVISION_CONFLICT')
        daw.is_playing = True
        try:
            self.assertIsNone(daw.set_tempo_map(TempoMap.constant(90), True))
            self.assertEqual(daw.last_error['code'], 'TRANSPORT_ACTIVE')
        finally:
            daw.is_playing = False

    def test_tempo_audio_affected(self):
        daw = self.daw
        tid = daw.audio_add_track('Voce')['id']
        daw.audio_add_clip(tid, 'a' * 32 + '.wav', 'a', 1, 2.0, beat=8)           # 4 s .. 6 s
        self.assertFalse(daw.tempo_audio_affected(daw.tempo))
        self.assertTrue(daw.tempo_audio_affected(self.ramp))
        self.assertFalse(daw.tempo_audio_affected(TempoMap([(0, 120), (12, 60)])))  # dopo la clip

    def _doc(self, daw):
        sound = {'soundfont': {'file': 'X.sf2'}, 'globals': dict(ps.DEFAULT_GLOBALS),
                 'parts': [ps.default_part(n) for n in range(16)]}
        return json.loads(json.dumps(ps.build_project_doc(daw.snapshot_session(), sound,
                                                          {'id': 'p-000000000001', 'name': 'T'})))

    def test_project_round_trip(self):
        daw = self.daw
        self.assertNotIn('tempo', self._doc(daw)['transport'])                   # senza traccia: niente chiave
        daw.set_tempo_map(self.ramp, True)
        doc = self._doc(daw)
        self.assertEqual(doc['transport']['tempo'], self.ramp.points())
        self.assertEqual(ps.validate_project(doc), [])
        other = helpers.make_daw()[0]
        other.load_session(ps.project_to_session(doc))
        self.assertEqual((other.tempo, other.tempo_track), (self.ramp, True))
        for tempo, path in (([{'beat': 0, 'bpm': 100}], 'transport.tempo'),
                            ([{'beat': 1, 'bpm': 120}], 'transport.tempo'),
                            ([{'beat': 0, 'bpm': 120}, {'beat': 2, 'bpm': 500}], 'transport.tempo[1].bpm'),
                            ('x', 'transport.tempo')):
            bad = json.loads(json.dumps(doc))
            bad['transport']['tempo'] = tempo
            with self.assertRaises(ps.ContractError, msg=tempo) as cm:
                ps.validate_project(bad)
            self.assertEqual(cm.exception.path, path)


if __name__ == '__main__':
    unittest.main()
