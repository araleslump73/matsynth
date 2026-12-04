"""Modifica delle automazioni: PUT /api/daw/track/<t>/automation/<ctrl> (sostituisci un tratto)."""

from array import array

import helpers  # noqa: F401  (percorsi di import)
import mug73_params as mp
from test_persistence_app import _AppCase


def cc(beat, num, val, ch=0):
    return (float(beat), [0xB0 | ch, num, val])


class AutomationEditTests(_AppCase):

    def setup_track(self, events, owners, clips=((5, 0.0, 8.0),)):
        daw = self.app.daw
        with daw._edit():
            daw.clips[0] = [{'id': cid, 'start_beat': s, 'end_beat': e, 'name': f'C{cid}', 'created_at': 0}
                            for cid, s, e in clips]
            daw._next_clip_id = max([daw._next_clip_id] + [c[0] + 1 for c in clips])
            daw._set_sorted(0, events, array('H', owners))

    def put(self, ctrl, body, rev=True):
        if rev:
            body = dict(body, expected_revision=self.app.daw.revision)
        return self.client.put(f'/api/daw/track/0/automation/{ctrl}', json=body)

    def points(self, ctrl):
        b = self.client.get(f'/api/daw/track/0/automation/{ctrl}').get_json()
        return [(p['beat'], p['value'], p['clip']) for p in b['points']]

    def test_replace_range_keeps_other_controllers_and_notes(self):
        evs = [cc(0, 74, 10), (0.5, [0x90, 60, 100]), cc(1, 74, 20), cc(1, 7, 99), cc(2, 74, 30),
               (2.5, [0x80, 60, 0]), cc(4, 74, 40)]
        self.setup_track(evs, [5] * len(evs))
        r = self.put('cc:74', {'from_beat': 1, 'to_beat': 3,
                               'points': [{'beat': 1, 'value': 50}, {'beat': 2, 'value': 60}]})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual((body['removed'], body['added']), (2, 3))   # + ripristino a 3.0
        self.assertEqual(body['revision'], self.app.daw.revision)
        # a 3.0 torna il valore che c'era (30): il resto della curva non cambia
        self.assertEqual(self.points('cc:74'), [(0.0, 10, 5), (1.0, 50, 5), (2.0, 60, 5), (3.0, 30, 5), (4.0, 40, 5)])
        self.assertEqual(self.points('cc:7'), [(1.0, 99, 5)])
        kinds = [d[0] & 0xF0 for _b, d in self.app.daw.tracks[0]]
        self.assertEqual(kinds.count(0x90) + kinds.count(0x80), 2)

    def test_no_restore_point_when_value_unchanged_or_event_at_end(self):
        self.setup_track([cc(0, 74, 10), cc(1, 74, 20), cc(3, 74, 30)], [5, 5, 5])
        self.put('cc:74', {'from_beat': 1, 'to_beat': 3, 'points': [{'beat': 1.5, 'value': 70}]})
        self.assertEqual(self.points('cc:74'), [(0.0, 10, 5), (1.5, 70, 5), (3.0, 30, 5)])
        self.put('cc:74', {'from_beat': 0, 'to_beat': 1, 'points': [{'beat': 0, 'value': 10}]})
        self.assertEqual(self.points('cc:74'), [(0.0, 10, 5), (1.5, 70, 5), (3.0, 30, 5)])

    def test_delete_restores_previous_value_after_range(self):
        self.setup_track([cc(0, 74, 10), cc(1, 74, 90), cc(2, 74, 80)], [5, 5, 5])
        r = self.put('cc:74', {'from_beat': 1, 'to_beat': 1.5, 'points': []})
        self.assertEqual(r.status_code, 200, r.get_json())
        # tolto 90; a 1.5 si ripristina 90 (era in vigore): resta il valore di prima solo nel tratto
        self.assertEqual(self.points('cc:74'), [(0.0, 10, 5), (1.5, 90, 5), (2.0, 80, 5)])

    def test_undo_restores(self):
        self.setup_track([cc(0, 74, 10), cc(1, 74, 20)], [5, 5])
        before = list(self.app.daw.tracks[0])
        self.put('cc:74', {'from_beat': 0, 'to_beat': 2, 'points': [{'beat': 0.5, 'value': 1}]})
        self.assertNotEqual(self.app.daw.tracks[0], before)
        self.assertEqual(self.app.daw._undo_stack[-1]['label'], 'Modifica automazione')
        self.assertTrue(self.app.daw.undo())
        self.assertEqual(self.app.daw.tracks[0], before)

    def test_point_outside_clips_refused(self):
        self.setup_track([cc(0, 74, 10)], [5], clips=((5, 0.0, 4.0),))
        r = self.put('cc:74', {'from_beat': 3, 'to_beat': 6, 'points': [{'beat': 3, 'value': 1}, {'beat': 5, 'value': 2}]})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.get_json()['error']['details']['reason'], 'fuori clip')
        self.assertEqual(self.points('cc:74'), [(0.0, 10, 5)])

    def test_clip_param_restricts_to_that_clip(self):
        self.setup_track([cc(0, 74, 10), cc(5, 74, 20)], [5, 6], clips=((5, 0.0, 4.0), (6, 4.0, 8.0)))
        r = self.put('cc:74', {'clip': 6, 'from_beat': 0, 'to_beat': 8, 'points': []})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.points('cc:74'), [(0.0, 10, 5)])
        r = self.put('cc:74', {'clip': 6, 'from_beat': 0, 'to_beat': 8, 'points': [{'beat': 1, 'value': 3}]})
        self.assertEqual(r.status_code, 422)

    def test_refused_while_playing(self):
        self.setup_track([cc(0, 74, 10)], [5])
        self.app.daw.is_playing = True
        try:
            r = self.put('cc:74', {'from_beat': 0, 'to_beat': 1, 'points': []})
        finally:
            self.app.daw.is_playing = False
        self.assertEqual(r.get_json()['error']['code'], 'TRANSPORT_ACTIVE')
        self.assertEqual(self.points('cc:74'), [(0.0, 10, 5)])

    def test_validation(self):
        self.setup_track([cc(0, 74, 10)], [5])
        bad = [
            ('cc:74', {'from_beat': 1, 'to_beat': 1, 'points': []}),
            ('cc:74', {'from_beat': 0, 'to_beat': 2, 'points': [{'beat': 1, 'value': 128}]}),
            ('cc:74', {'from_beat': 0, 'to_beat': 2, 'points': [{'beat': 1, 'value': 1.5}]}),
            ('cc:74', {'from_beat': 0, 'to_beat': 2, 'points': [{'beat': 1, 'value': 1}, {'beat': 1, 'value': 2}]}),
            ('cc:74', {'from_beat': 0, 'to_beat': 2, 'points': [{'beat': 2, 'value': 1}]}),
            ('cc:200', {'from_beat': 0, 'to_beat': 2, 'points': []}),
            ('m73:nope', {'from_beat': 0, 'to_beat': 2, 'points': []}),
        ]
        for ctrl, body in bad:
            r = self.put(ctrl, body)
            self.assertIn(r.status_code, (400, 422), (ctrl, body, r.get_json()))
        r = self.put('cc:74', {'from_beat': 0, 'to_beat': 2, 'points': []}, rev=False)
        self.assertEqual(r.status_code, 400)
        r = self.client.put('/api/daw/track/0/automation/cc:74',
                            json={'from_beat': 0, 'to_beat': 2, 'points': [], 'expected_revision': -5})
        self.assertEqual(r.get_json()['error']['code'], 'REVISION_CONFLICT')

    def test_pitch_bend_and_mug73(self):
        self.setup_track([], [])
        r = self.put('pb', {'from_beat': 0, 'to_beat': 4, 'points': [{'beat': 0, 'value': -8192}, {'beat': 1, 'value': 8191}]})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual([v for _b, v, _c in self.points('pb')], [-8192, 8191])
        r = self.put('m73:cutoff', {'from_beat': 0, 'to_beat': 4, 'points': [{'beat': 2, 'value': mp.PARAMS[mp.INDEX['cutoff']][2]}]})
        self.assertEqual(r.status_code, 200, r.get_json())
        got = self.points('m73:cutoff')
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0], 2.0)
        self.assertAlmostEqual(got[0][1], mp.PARAMS[mp.INDEX['cutoff']][2], places=3)
        # il gruppo e' completo e contiguo: 4 eventi CC allo stesso beat
        evs = [e for e in self.app.daw.tracks[0] if e[0] == 2.0]
        self.assertEqual([d[1] for _b, d in evs], [99, 98, 6, 38])
        # un secondo replace lo toglie tutto (nessun CC orfano)
        self.put('m73:cutoff', {'from_beat': 0, 'to_beat': 4, 'points': []})
        self.assertEqual([e for e in self.app.daw.tracks[0] if e[0] == 2.0], [])
