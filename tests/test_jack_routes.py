"""jack_routes.py: validazione, piano dei collegamenti, apply/status con un JACK finto (nessun libjack)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import jack_routes as jr  # noqa: E402


class FakeJack:
    """Stesso contratto di jack_routes.Jack: porte -> insiemi di uscite fisiche."""

    def __init__(self, outputs=18, clients=None, refuse=False):
        self.n = outputs
        self.clients = clients if clients is not None else {
            'fluidsynth': ['fluidsynth:left', 'fluidsynth:right'], 'Mug-73': ['Mug-73:out_l', 'Mug-73:out_r']}
        self.conn = {p: set() for ports in self.clients.values() for p in ports}
        self.refuse = refuse

    def __call__(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def rate(self):
        return 48000

    def buffer(self):
        return 128

    def outputs(self):
        return self.n

    def source_ports(self, client):
        p = self.clients.get(client)
        return (p[0], p[1]) if p else None

    def connections(self, port):
        return set(self.conn.get(port, set()))

    def connect(self, port, n):
        if self.refuse:
            return False
        self.conn[port].add(n)
        return True

    def disconnect(self, port, n):
        self.conn[port].discard(n)
        return True


def down():
    raise jr.JackUnavailable('JACK non attivo')


class PureTest(unittest.TestCase):
    def test_valid_pair(self):
        for p in ('1,2', '3,4', '17,18', '63,64'):
            self.assertTrue(jr.valid_pair(p), p)
        for p in ('2,3', '1,3', '0,1', '65,66', '1, 2', 3, None, '3,4,5'):
            self.assertFalse(jr.valid_pair(p), p)

    def test_view_migrates_old_key_and_keeps_saved(self):
        self.assertEqual(jr.routes_view({}), {'fluidsynth': ['1,2'], 'mug73': ['1,2']})
        self.assertEqual(jr.routes_view({'mug73_outputs': '3,4'}), {'fluidsynth': ['1,2'], 'mug73': ['3,4']})
        v = jr.routes_view({'mug73_outputs': '3,4', 'audio_routes': {'fluidsynth': ['5,6', '1,2', '1,2'], 'mug73': ['bad']}})
        self.assertEqual(v, {'fluidsynth': ['1,2', '5,6'], 'mug73': ['3,4']})
        self.assertEqual(jr.routes_view({'audio_routes': {'mug73': []}})['mug73'], [])

    def test_update_validation(self):
        self.assertEqual(jr.routes_update({'mug73': ['5,6', '3,4']}), ({'mug73': ['3,4', '5,6']}, None))
        for bad in (None, {}, [], {'xx': ['1,2']}, {'mug73': '3,4'}, {'mug73': ['2,3']}, {'mug73': ['1,2'] * 9}):
            out, e = jr.routes_update(bad)
            self.assertIsNone(out, bad)
            self.assertTrue(e)

    def test_plan_and_live_pairs(self):
        self.assertEqual(jr.plan({1, 2}, {3}), ([3], [1, 2]))
        self.assertEqual(jr.live_pairs({1, 3}, {2, 4}), (['1,2', '3,4'], False))
        self.assertEqual(jr.live_pairs({1}, {1}), ([], True))       # entrambi i canali sull'uscita 1
        self.assertEqual(jr.live_pairs(set(), set()), ([], False))
        self.assertEqual(jr.playback_index('system:playback_12'), 12)
        self.assertIsNone(jr.playback_index('system:capture_1'))


class JackTest(unittest.TestCase):
    def test_apply_moves_only_physical_connections_of_listed_sources(self):
        j = FakeJack()
        j.conn['fluidsynth:left'] = {1}
        j.conn['fluidsynth:right'] = {2}
        res = jr.apply({'fluidsynth': ['3,4', '5,6']}, jack_factory=j)
        self.assertEqual(res['applied'], ['fluidsynth'])
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({3, 5}, {4, 6}))
        self.assertEqual(j.conn['Mug-73:out_l'], set())             # non elencata: non toccata

    def test_apply_reports_missing_client_and_too_few_outputs(self):
        j = FakeJack(outputs=2, clients={'fluidsynth': ['fluidsynth:left', 'fluidsynth:right']})
        res = jr.apply({'fluidsynth': ['1,2', '3,4'], 'mug73': ['1,2']}, jack_factory=j)
        self.assertEqual(res['missing'], ['mug73'])
        self.assertEqual(j.conn['fluidsynth:left'], {1})
        self.assertTrue(any('2 uscite' in e for e in res['errors']))

    def test_pairs_missing_on_this_card_fall_back_to_1_2(self):
        # misurato sul Pi: Fantom con 4 uscite, Mug-73 chiesto su 5-6 restava muto
        j = FakeJack(outputs=4)
        j.conn['Mug-73:out_l'] = {3}
        res = jr.apply({'mug73': ['5,6']}, jack_factory=j)
        self.assertEqual((j.conn['Mug-73:out_l'], j.conn['Mug-73:out_r']), ({1}, {2}))
        self.assertEqual(len(res['errors']), 1)
        self.assertIn('resta su 1-2', res['errors'][0])
        self.assertEqual(jr.usable_pairs(['3,4', '17,18'], 4), (['3,4'], ['17,18']))
        self.assertEqual(jr.usable_pairs([], 4), ([], []))            # muto voluto resta muto

    def test_apply_refused_and_jack_down(self):
        res = jr.apply({'mug73': ['1,2']}, jack_factory=FakeJack(refuse=True))
        self.assertEqual(res['applied'], [])
        self.assertTrue(res['errors'])
        res = jr.apply({'mug73': ['1,2']}, jack_factory=down)
        self.assertFalse(res['running'])

    def test_status(self):
        j = FakeJack(clients={'fluidsynth': ['fluidsynth:left', 'fluidsynth:right']})
        j.conn['fluidsynth:left'] = {1}
        j.conn['fluidsynth:right'] = {2}
        s = jr.status(jack_factory=j)
        self.assertEqual((s['running'], s['rate'], s['outputs']), (True, 48000, 18))
        self.assertEqual(s['live']['fluidsynth'], {'present': True, 'pairs': ['1,2'], 'irregular': False})
        self.assertFalse(s['live']['mug73']['present'])
        self.assertFalse(jr.status(jack_factory=down)['running'])

    def test_status_without_libjack(self):
        # su Windows/CI libjack non c'e': JACK risulta spento, nessuna eccezione
        with mock.patch.object(jr.ctypes, 'CDLL', side_effect=OSError('no lib')), mock.patch.object(jr, '_lib', None):
            self.assertFalse(jr.status()['running'])


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, 'last_state.json')

    def _run(self, state, jack):
        with open(self.path, 'w') as f:
            json.dump(state, f)
        with mock.patch.object(jr, 'apply', lambda routes: jr.__dict__['_real_apply'](routes, jack_factory=jack)), \
                mock.patch.object(jr.time, 'sleep', lambda s: None):
            return jr._main(['jack_routes.py', 'apply', self.path])

    @classmethod
    def setUpClass(cls):
        jr._real_apply = jr.apply

    def test_nothing_saved_leaves_startup_connections(self):
        j = FakeJack()
        j.conn['fluidsynth:left'] = {1}
        self.assertEqual(self._run({'mug73': True}, j), 0)
        self.assertEqual(j.conn['fluidsynth:left'], {1})

    def test_saved_routes_applied_and_mug73_skipped_when_off(self):
        j = FakeJack()
        j.conn['Mug-73:out_l'] = {1}
        rc = self._run({'mug73': False, 'audio_routes': {'fluidsynth': ['3,4'], 'mug73': ['5,6']}}, j)
        self.assertEqual(rc, 0)
        self.assertEqual(j.conn['fluidsynth:left'], {3})
        self.assertEqual(j.conn['Mug-73:out_l'], {1})


if __name__ == '__main__':
    unittest.main()
