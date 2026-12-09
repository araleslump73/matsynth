"""Riverbero dell'uscita principale: rev_link.py (parte pura, UDP) e /api/reverb (nessun JACK, nessun matrev)."""
import json
import os
import shutil
import socket
import tempfile
import unittest
from unittest import mock

import helpers

import rev_link  # noqa: E402  (helpers mette home/matteo/matsynth_web in sys.path)


class PureTest(unittest.TestCase):
    def test_view_defaults_and_cleaning(self):
        self.assertEqual(rev_link.view({}), {'enabled': False, 'mix': 0.15, 'decay': 0.5, 'damp': 0.5, 'pre': 0.25, 'lowcut': 0.55})   # spento di fabbrica
        v = rev_link.view({'reverb': {'mix': 0.3, 'decay': 'x', 'damp': 7, 'enabled': True}})
        self.assertEqual(v, {'enabled': True, 'mix': 0.3, 'decay': 0.5, 'damp': 0.5, 'pre': 0.25, 'lowcut': 0.55})       # non valido -> predefinito
        self.assertEqual(rev_link.view({'reverb': 'boh'}), rev_link.DEFAULT)

    def test_update_validation(self):
        self.assertEqual(rev_link.update({'mix': 0.2, 'decay': 1, 'damp': 0, 'save': False}),
                         ({'mix': 0.2, 'decay': 1.0, 'damp': 0.0}, None))
        self.assertEqual(rev_link.update({'pre': 0.5}), ({'pre': 0.5}, None))
        self.assertEqual(rev_link.update({'lowcut': 0.3}), ({'lowcut': 0.3}, None))
        for bad in ({}, [], {'mix': 1.1}, {'mix': -0.1}, {'mix': True}, {'decay': None}, {'damp': 'a'}, {'pre': 2}, {'lowcut': -1}, {'lowcut': 'x'}, {'enabled': 1}, {'foo': 1}, {'save': True}):
            val, msg = rev_link.update(bad)
            self.assertIsNone(val, bad)
            self.assertTrue(msg)
        self.assertEqual(rev_link.update({'enabled': True}), ({'enabled': True}, None))

    def test_message(self):
        self.assertEqual(rev_link.message({'mix': 0.15, 'decay': 0.5, 'damp': 1, 'pre': 0.25, 'lowcut': 0.6}), b'0.15 0.5 1 0.25 0.6\n')

    def test_send_udp_to_localhost_and_swallow_errors(self):
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(rx.close)
        rx.bind(('127.0.0.1', 0))
        rx.settimeout(2)
        self.assertTrue(rev_link.send({'mix': 0.1, 'decay': 0.2, 'damp': 0.3, 'pre': 0.4, 'lowcut': 0.5}, port=rx.getsockname()[1]))
        self.assertEqual(rx.recv(64), b'0.1 0.2 0.3 0.4 0.5\n')

        def boom(*a):
            raise OSError('rete')
        self.assertFalse(rev_link.send({'mix': 1}, sock_factory=boom))


class ReverbApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_rev_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.app._rev_live['view'] = None
        self.client = self.app.app.test_client()
        self.sent, self.applied = [], []
        for target, repl in ((self.app.rev_link, ('send', lambda v, **k: self.sent.append(dict(v)) or True)),
                             (self.app.jack_routes, ('module_available', lambda *a, **k: True)),
                             (self.app.jack_routes, ('apply', lambda r, **kw: self.applied.append((r, kw)) or {}))):
            p = mock.patch.object(target, *repl)
            p.start()
            self.addCleanup(p.stop)

    def _state(self):
        with open(self.app.STATE_FILE, encoding='utf-8') as f:
            return json.load(f)

    def _write(self, d):
        with open(self.app.STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(d, f)

    def test_get_defaults_and_saved(self):
        b = self.client.get('/api/reverb').get_json()
        self.assertEqual(b['reverb'], {'enabled': False, 'mix': 0.15, 'decay': 0.5, 'damp': 0.5, 'pre': 0.25, 'lowcut': 0.55})
        self.assertEqual((b['pair'], b['available']), ('1,2', True))
        self._write({'reverb': {'mix': 0.4, 'enabled': True}, 'reverb_pair': '3,4'})
        b = self.client.get('/api/reverb').get_json()
        self.assertEqual((b['reverb']['mix'], b['pair']), (0.4, '3,4'))

    def test_drag_sends_but_does_not_write_then_final_saves(self):
        self._write({'mug73': False})
        r = self.client.post('/api/reverb', json={'mix': 0.3, 'save': False})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.sent[-1], {'enabled': False, 'mix': 0.3, 'decay': 0.5, 'damp': 0.5, 'pre': 0.25, 'lowcut': 0.55})
        self.assertNotIn('reverb', self._state())
        self.assertNotIn('available', r.get_json())
        self.client.post('/api/reverb', json={'decay': 0.8})
        self.assertEqual(self._state()['reverb'], {'enabled': False, 'mix': 0.3, 'decay': 0.8, 'damp': 0.5, 'pre': 0.25, 'lowcut': 0.55})
        self.assertEqual(self.applied, [])

    def test_toggle_enabled_reroutes_live(self):
        self._write({'mug73': False})
        self.client.post('/api/reverb', json={'enabled': True})
        self.assertEqual(self._state()['reverb']['enabled'], True)
        self.assertEqual(self.applied[-1][1], {'eq_pair': '1,2', 'rev_pair': '1,2'})
        self.client.post('/api/reverb', json={'enabled': False})
        self.assertIsNone(self.applied[-1][1]['rev_pair'])

    def test_bad_body_changes_nothing(self):
        self._write({'mug73': True})
        for body in ({'mix': 2}, {'mix': 'x'}, {}, {'zzz': 1}):
            self.assertEqual(self.client.post('/api/reverb', json=body).status_code, 400)
        self.assertEqual(self._state(), {'mug73': True})
        self.assertEqual(self.sent, [])

    def test_routes_body_reports_the_reverb_module(self):
        self._write({'reverb': {'enabled': True}})
        with mock.patch.object(self.app.jack_routes, 'status', lambda **kw: {'running': True, 'outputs': 18, 'eq': {'present': False}, 'rev': {'present': True}}):
            b = self.client.get('/api/audio_routes').get_json()
        self.assertEqual(b['rev'], {'enabled': True, 'pair': '1,2', 'present': True})


if __name__ == '__main__':
    unittest.main()
