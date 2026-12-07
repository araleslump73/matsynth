"""Route del batterista: traccia, clip, conversione, rifiuti."""

import unittest

import helpers  # noqa: F401  (percorsi di import)
import drummer  # noqa: E402
from test_persistence_app import _AppCase


class DrummerRouteTests(_AppCase):

    def setUp(self):
        super().setUp()
        self.daw = self.app.daw

    def post(self, path, **body):
        return self.client.post(path, json=body)

    def add_drummer(self):
        r = self.post('/api/daw/drummer/track', name='Batterista', expected_revision=self.daw.revision)
        self.assertEqual(r.status_code, 201, r.get_json())
        return r.get_json()

    def test_options(self):
        body = self.client.get('/api/daw/drummer/options').get_json()
        self.assertEqual({s['id'] for s in body['styles']}, set(drummer.STYLES))
        self.assertTrue(all(s['fills'] >= 30 and s['intros'] >= 20 and s['endings'] >= 10 for s in body['styles']))
        self.assertIn('always', body['intros'])
        self.assertIn('luca', body['drummers'])

    def test_track_uses_slot_ten_then_appends_a_second_clip(self):
        first = self.add_drummer()
        self.assertEqual(first['channel'], 9)
        self.assertEqual((first['clip']['start_beat'], first['clip']['end_beat']), (0.0, 32.0))
        self.assertEqual(first['part']['destination'], {'kind': 'internal', 'device_alias': None, 'channel': 9})
        self.assertEqual(first['part']['sound']['bank'], 128)
        second = self.add_drummer()
        self.assertEqual((second['channel'], second['clip']['start_beat']), (9, 32.0))
        self.assertTrue(self.daw.tracks[9])

    def test_change_convert_and_refusals(self):
        clip = self.add_drummer()['clip']
        r = self.post('/api/daw/drummer/clip', channel=9, clip_id=clip['id'],
                      drums={'style': 'pop', 'complexity': 0.9}, expected_revision=self.daw.revision)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()['clip']['drums']['style'], 'pop')
        r = self.post('/api/daw/clip/transpose', channel=9, clip_id=clip['id'], semitones=1)
        self.assertEqual((r.status_code, self._code(r)), (409, 'DRUM_CLIP'))
        r = self.post('/api/daw/drummer/clip', channel=9, clip_id=clip['id'], drums='x')
        self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'))
        r = self.post('/api/daw/drummer/convert', channel=9, clip_id=clip['id'])
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertNotIn('drums', r.get_json()['clip'])
        r = self.post('/api/daw/drummer/clip', channel=9, clip_id=clip['id'], drums={})
        self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'))

    def test_lock_refuses_changes_then_unlock(self):
        clip = self.add_drummer()['clip']
        r = self.post('/api/daw/drummer/clip', channel=9, clip_id=clip['id'], drums={'locked': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertTrue(r.get_json()['clip']['drums']['locked'])
        r = self.post('/api/daw/drummer/clip', channel=9, clip_id=clip['id'], drums={'style': 'funk'})
        self.assertEqual((r.status_code, self._code(r)), (409, 'DRUM_LOCKED'))
        r = self.post('/api/daw/drummer/clip', channel=9, clip_id=clip['id'], reroll=True)
        self.assertEqual((r.status_code, self._code(r)), (409, 'DRUM_LOCKED'))
        r = self.post('/api/daw/drummer/clip', channel=9, clip_id=clip['id'], drums={'locked': False, 'style': 'funk'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual((r.get_json()['clip']['drums']['locked'], r.get_json()['clip']['drums']['style']),
                         (False, 'funk'))

    def test_create_a_clip_over_a_range(self):
        r = self.post('/api/daw/drummer/clip', channel=9, start_beat=8, end_beat=16)
        self.assertEqual(r.status_code, 201, r.get_json())
        self.assertIn('drums', r.get_json()['clip'])


if __name__ == '__main__':
    unittest.main()
