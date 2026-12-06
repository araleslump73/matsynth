"""Metro N/D nella DAW e nelle route (meter.py, contracts.md 1.2): stato, annulla, clip, click,
preconteggio, progetto, MIDI."""

import unittest

import helpers
from test_persistence_app import _AppCase


class MeterDawTests(unittest.TestCase):
    def setUp(self):
        self.daw = helpers.make_daw()[0]

    def test_default_is_four_four(self):
        st = self.daw.get_state()
        self.assertEqual((st['beats_per_measure'], st['beat_unit'], st['beat_groups'], st['bar_beats']),
                         (4, 4, None, 4.0))

    def test_set_and_reject(self):
        daw = self.daw
        self.assertTrue(daw.set_time_signature(7, 8))
        st = daw.get_state()
        self.assertEqual((st['beats_per_measure'], st['beat_unit'], st['beat_groups'], st['bar_beats']),
                         (7, 8, None, 3.5))
        self.assertTrue(daw.set_time_signature(7, 8, [3, 2, 2]))
        self.assertEqual(daw.get_state()['beat_groups'], [3, 2, 2])
        for args in ((0,), (17,), (4, 3), (7, 8, [3, 3])):
            self.assertFalse(daw.set_time_signature(*args), args)
        self.assertEqual((daw.beats_per_measure, daw.beat_unit, daw.beat_groups), (7, 8, (3, 2, 2)))
        self.assertTrue(daw.set_time_signature(3))            # il vecchio richiamo: 3/4
        self.assertEqual((daw.beats_per_measure, daw.beat_unit, daw.beat_groups), (3, 4, None))

    def test_undo_restores_the_whole_meter(self):
        daw = self.daw
        daw.add_note(0, 60, 100, 0.0, 1.0)
        daw.set_time_signature(7, 8, [3, 2, 2])
        daw.set_bpm(90)                                      # passa dallo snapshot transport
        daw.undo()
        self.assertEqual((daw.beats_per_measure, daw.beat_unit, daw.beat_groups), (7, 8, (3, 2, 2)))

    def test_note_map_density_and_editor_carry_the_meter(self):
        daw = self.daw
        daw.set_time_signature(7, 8)
        nm = daw.get_full_note_map()
        self.assertEqual((nm['beat_unit'], nm['bar_beats'], nm['total_beats']), (8, 3.5, 14.0))
        dm = daw._density_map()[0]
        self.assertEqual((dm['beat_unit'], dm['bar_beats'], dm['total_beats']), (8, 3.5, 14.0))
        daw.add_note(0, 60, 100, 0.0, 1.0)
        tn = daw.get_track_notes(0)[0]
        self.assertEqual((tn['beats_per_measure'], tn['beat_unit'], tn['bar_beats']), (7, 8, 3.5))

    def test_free_note_clip_uses_the_bar_length(self):
        daw = self.daw
        daw.set_time_signature(7, 8)
        with daw._edit():
            daw._push_undo()
            daw.add_note(0, 60, 100, 4.0, 0.5)
            daw._clip_free_notes(0)
        self.assertEqual([(c['start_beat'], c['end_beat']) for c in daw.get_clips(0)], [(3.5, 7.0)])


class MeterRouteTests(_AppCase):
    def post(self, path, **body):
        return self.client.post(path, json=body)

    def test_old_client_and_new_fields(self):
        r = self.post('/api/daw/time_signature', beats_per_measure=3)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual((r.get_json()['beats_per_measure'], r.get_json()['beat_unit']), (3, 4))
        r = self.post('/api/daw/time_signature', beats_per_measure=7, beat_unit=8, groups=[3, 2, 2])
        body = r.get_json()
        self.assertEqual(r.status_code, 200, body)
        self.assertEqual((body['beats_per_measure'], body['beat_unit'], body['beat_groups'], body['bar_beats']),
                         (7, 8, [3, 2, 2], 3.5))
        self.assertEqual(self.app.daw.meter.text(), '7/8')

    def test_rejects(self):
        for body, field in (({'beats_per_measure': 17}, 'beats_per_measure'),
                            ({'beats_per_measure': 4, 'beat_unit': 3}, 'beat_unit'),
                            ({'beats_per_measure': 7, 'beat_unit': 8, 'groups': [3, 3]}, 'groups')):
            r = self.post('/api/daw/time_signature', **body)
            self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'), body)
            self.assertEqual(r.get_json()['error']['details']['field'], field, body)
        self.assertEqual(self.app.daw.meter.text(), '4/4')


if __name__ == '__main__':
    unittest.main()
