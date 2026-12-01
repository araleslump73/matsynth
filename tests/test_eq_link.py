"""Equalizzatore dell'uscita principale: eq_link.py (parte pura, UDP) e /api/eq (nessun JACK, nessun mateq)."""
import json
import os
import shutil
import socket
import tempfile
import unittest
from unittest import mock

import helpers

import eq_link  # noqa: E402  (helpers mette home/matteo/matsynth_web in sys.path)


class PureTest(unittest.TestCase):
    def test_view_defaults_and_cleaning(self):
        self.assertEqual(eq_link.view({}), {'enabled': True, 'low': 0, 'mid': 0, 'high': 0})
        v = eq_link.view({'eq': {'low': 3, 'mid': 'x', 'high': 99, 'enabled': False}})
        self.assertEqual(v, {'enabled': False, 'low': 3, 'mid': 0, 'high': 0})       # valori non validi -> predefinito
        self.assertEqual(eq_link.view({'eq': {'low': -2.55}})['low'], -2.5)           # una cifra decimale
        self.assertEqual(eq_link.view({'eq': 'boh'}), eq_link.DEFAULT)

    def test_update_validation(self):
        self.assertEqual(eq_link.update({'low': 3, 'mid': -12, 'high': 12.0, 'save': False}),
                         ({'low': 3, 'mid': -12, 'high': 12}, None))
        for bad in ({}, [], {'low': 13}, {'low': True}, {'mid': None}, {'high': 'a'}, {'enabled': 1}, {'foo': 1}, {'save': True}):
            val, msg = eq_link.update(bad)
            self.assertIsNone(val, bad)
            self.assertTrue(msg)
        self.assertEqual(eq_link.update({'enabled': False}), ({'enabled': False}, None))

    def test_message_and_flat(self):
        self.assertEqual(eq_link.message({'low': 3, 'mid': -2.5, 'high': 0}), b'3 -2.5 0\n')
        self.assertTrue(eq_link.is_flat({'low': 0, 'mid': 0.02, 'high': 0}))
        self.assertFalse(eq_link.is_flat({'low': 1, 'mid': 0, 'high': 0}))

    def test_send_udp_to_localhost_and_swallow_errors(self):
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(rx.close)
        rx.bind(('127.0.0.1', 0))
        rx.settimeout(2)
        self.assertTrue(eq_link.send({'low': 1, 'mid': 2, 'high': 3}, port=rx.getsockname()[1]))
        self.assertEqual(rx.recv(64), b'1 2 3\n')

        def boom(*a):
            raise OSError('rete')
        self.assertFalse(eq_link.send({'low': 1}, sock_factory=boom))


class EqApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_eq_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.app._eq_live['view'] = None
        self.client = self.app.app.test_client()
        self.sent = []
        for target, repl in ((self.app.eq_link, ('send', lambda v, **k: self.sent.append(dict(v)) or True)),
                             (self.app.jack_routes, ('eq_available', lambda: True)),
                             (self.app.jack_routes, ('apply', lambda r, **kw: self.applied.append((r, kw)) or {}))):
            p = mock.patch.object(target, *repl)
            p.start()
            self.addCleanup(p.stop)
        self.applied = []

    def _state(self):
        with open(self.app.STATE_FILE, encoding='utf-8') as f:
            return json.load(f)

    def _write(self, d):
        with open(self.app.STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(d, f)

    def test_get_defaults_and_saved(self):
        b = self.client.get('/api/eq').get_json()
        self.assertEqual(b['eq'], {'enabled': True, 'low': 0, 'mid': 0, 'high': 0})
        self.assertEqual((b['pair'], b['available'], b['max_db']), ('1,2', True, 12))
        self._write({'eq': {'low': 4}, 'eq_pair': '3,4'})
        b = self.client.get('/api/eq').get_json()
        self.assertEqual((b['eq']['low'], b['pair']), (4, '3,4'))

    def test_drag_sends_but_does_not_write_then_final_saves(self):
        self._write({'mug73': False})
        r = self.client.post('/api/eq', json={'low': 5, 'save': False})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.sent[-1], {'enabled': True, 'low': 5, 'mid': 0, 'high': 0})
        self.assertNotIn('eq', self._state())                          # nessuna scrittura durante il trascinamento
        self.assertNotIn('available', r.get_json())                    # e nessun client JACK aperto a ogni passo
        self.client.post('/api/eq', json={'mid': -3})
        self.assertEqual(self._state()['eq'], {'enabled': True, 'low': 5, 'mid': -3, 'high': 0})   # il valore finale salva tutto
        self.assertEqual(self.sent[-1]['low'], 5)                      # le bande non toccate restano
        self.assertEqual(self.applied, [])                             # collegamenti JACK intatti

    def test_toggle_enabled_reroutes_live(self):
        self._write({'mug73': False})
        r = self.client.post('/api/eq', json={'enabled': False})
        self.assertEqual(self._state()['eq']['enabled'], False)
        self.assertEqual(len(self.applied), 1)
        self.assertIsNone(self.applied[0][1]['eq_pair'])               # spento: le sorgenti tornano alla scheda
        self.assertIn('available', r.get_json())
        self.client.post('/api/eq', json={'enabled': True})
        self.assertEqual(self.applied[-1][1]['eq_pair'], '1,2')

    def test_bad_body_changes_nothing(self):
        self._write({'mug73': True})
        for body in ({'low': 13}, {'low': 'x'}, {}, {'zzz': 1}):
            self.assertEqual(self.client.post('/api/eq', json=body).status_code, 400)
        self.assertEqual(self._state(), {'mug73': True})
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
