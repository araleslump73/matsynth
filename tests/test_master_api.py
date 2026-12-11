"""API del volume generale (/api/master): stadio Master di matfx, nessun JACK e nessun matfx veri."""
import json
import shutil
import tempfile
import unittest
from unittest import mock

import helpers


class MasterApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_master_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.app._fx_live['list'] = None
        self.client = self.app.app.test_client()
        self.levels, self.applied, self.clicks = [], [], []
        self.master_ok = True
        for target, name, repl in (
                (self.app.master_link, 'send_level', lambda m, **k: self.levels.append(dict(m)) or True),
                (self.app.master_link, 'query', lambda **k: {'on': True, 'peak': [-6.0, -7.5], 'gr': -1.2}),
                (self.app.jack_routes, 'fx_available', lambda *a, **k: True),
                (self.app.jack_routes, 'apply', self._apply),
                (self.app, '_link_click', lambda: self.clicks.append(1))):
            p = mock.patch.object(target, name, repl)
            p.start()
            self.addCleanup(p.stop)

    def _apply(self, routes, **kw):
        self.applied.append(kw)
        return {'master': bool(kw.get('master', {}).get('on')) and self.master_ok}

    def _state(self):
        with open(self.app.STATE_FILE, encoding='utf-8') as f:
            return json.load(f)

    def _write(self, d):
        with open(self.app.STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(d, f)

    def test_get_defaults(self):
        b = self.client.get('/api/master').get_json()
        self.assertEqual(b['master'], {'on': False, 'db': 0.0, 'limit': True})
        self.assertTrue(b['available'])
        self.assertEqual((b['db_min'], b['db_max']), (-40.0, 18.0))

    def test_switch_on_saves_and_reroutes_with_the_master(self):
        self._write({'mug73': False})
        r = self.client.post('/api/master', json={'on': True})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()['applied'])
        self.assertEqual(self._state()['master'], {'on': True, 'db': 0.0, 'limit': True})
        self.assertEqual(len(self.applied), 1)
        self.assertTrue(self.applied[0]['master']['on'])
        self.assertTrue(self.applied[0]['with_params'])
        self.assertEqual(self.clicks, [1])                                  # anche il click passa dal Master
        self.client.post('/api/master', json={'on': False})
        self.assertFalse(self.applied[-1]['master']['on'])

    def test_drag_sends_only_a_datagram_then_final_saves(self):
        self._write({'master': {'on': True, 'db': 0}})
        r = self.client.post('/api/master', json={'db': 7.25, 'save': False})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.levels[-1]['db'], 7.2)
        self.assertEqual(self._state()['master']['db'], 0)                  # niente scrittura durante il trascinamento
        self.assertNotIn('available', r.get_json())
        self.client.post('/api/master', json={'db': 8})
        self.assertEqual(self._state()['master']['db'], 8.0)
        self.assertEqual(self.applied, [])                                  # collegamenti intatti
        self.client.post('/api/master', json={'limit': False})
        self.assertEqual(self.levels[-1], {'on': True, 'db': 8.0, 'limit': False})

    def test_volume_while_off_is_saved_but_not_sent(self):
        self.client.post('/api/master', json={'db': -6})
        self.assertEqual(self.levels, [])
        self.assertEqual(self._state()['master']['db'], -6.0)

    def test_on_without_matfx_says_so(self):
        self.master_ok = False
        b = self.client.post('/api/master', json={'on': True}).get_json()
        self.assertFalse(b['applied'])
        self.assertFalse(b['available'])
        self.assertIn('matfx', b['message'])

    def test_bad_requests(self):
        for body in ({}, {'on': 'si'}, {'db': 'forte'}, {'volume': 3}):
            r = self.client.post('/api/master', json=body)
            self.assertEqual(r.status_code, 400, body)
        r = self.client.post('/api/master', data='x', content_type='text/plain')
        self.assertEqual(r.status_code, 400)

    def test_meter(self):
        b = self.client.get('/api/master/meter').get_json()
        self.assertEqual(b['meter'], {'on': True, 'peak': [-6.0, -7.5], 'gr': -1.2})


if __name__ == '__main__':
    unittest.main()
