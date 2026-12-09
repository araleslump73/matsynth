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

    def __init__(self, outputs=18, clients=None, refuse=False, eq=False, rev=False):
        self.n = outputs
        self.eq = eq                                  # mateq presente nel grafo
        self.rev = rev                                # matrev presente nel grafo
        self.clients = clients if clients is not None else {
            'fluidsynth': ['fluidsynth:left', 'fluidsynth:right'], 'Mug-73': ['Mug-73:out_l', 'Mug-73:out_r']}
        self.conn = {p: set() for ports in self.clients.values() for p in ports}
        self.refuse = refuse
        self.conn['mateq:out_L'] = set()
        self.conn['mateq:out_R'] = set()
        self.conn['matrev:out_L'] = set()
        self.conn['matrev:out_R'] = set()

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

    def eq_present(self):
        return self.eq

    def rev_present(self):
        return self.rev

    def link_out(self, client, left, right):
        self.conn[client + ':out_L'], self.conn[client + ':out_R'] = set(left), set(right)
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
        self.assertEqual(jr.routes_view({}), {'fluidsynth': ['1,2'], 'mug73': ['1,2'], 'organ': ['1,2'], 'epiano': ['1,2'], 'solina': ['1,2'], 'matape': ['1,2']})
        self.assertEqual(jr.routes_view({'mug73_outputs': '3,4'}), {'fluidsynth': ['1,2'], 'mug73': ['3,4'], 'organ': ['1,2'], 'epiano': ['1,2'], 'solina': ['1,2'], 'matape': ['1,2']})
        v = jr.routes_view({'mug73_outputs': '3,4', 'audio_routes': {'fluidsynth': ['5,6', '1,2', '1,2'], 'mug73': ['bad']}})
        self.assertEqual(v, {'fluidsynth': ['1,2', '5,6'], 'mug73': ['3,4'], 'organ': ['1,2'], 'epiano': ['1,2'], 'solina': ['1,2'], 'matape': ['1,2']})
        self.assertEqual(jr.routes_view({'audio_routes': {'mug73': []}})['mug73'], [])

    def test_on_demand_source_absent_is_not_missing(self):
        # matape gira solo con le tracce audio: assente non e' un errore e non si aspetta all'avvio
        j = FakeJack(clients={'fluidsynth': ['fluidsynth:left', 'fluidsynth:right']})
        res = jr.apply({'fluidsynth': ['1,2'], 'matape': ['1,2']}, jack_factory=j)
        self.assertEqual((res['missing'], res['errors']), ([], []))

    def test_update_validation(self):
        self.assertEqual(jr.routes_update({'mug73': ['5,6', '3,4']}), ({'mug73': ['3,4', '5,6']}, None))
        for bad in (None, {}, [], {'xx': ['1,2']}, {'mug73': '3,4'}, {'mug73': ['2,3']}, {'mug73': ['1,2'] * 9}):
            out, e = jr.routes_update(bad)
            self.assertIsNone(out, bad)
            self.assertTrue(e)

    def test_plan_and_live_pairs(self):
        self.assertEqual(jr.plan({1, 2}, {3}), ([3], [1, 2]))
        self.assertEqual(jr.live_pairs({1, 3}, {2, 4}), (['1,2', '3,4'], False))
        self.assertEqual(jr.live_pairs({1}, {1}), (['1'], False))   # mono sull'uscita 1
        self.assertEqual(jr.live_pairs({1}, set()), ([], True))     # un canale solo
        self.assertEqual(jr.live_pairs({1, 2}, {2}), (['1,2', '2'], False))   # stereo su 1-2 piu' mono sulla 2
        self.assertEqual(jr.live_pairs({1, 3}, {2, 3}), (['1,2', '3'], False))
        self.assertEqual(jr.wanted_channels(['1,2', '3']), ({1, 3}, {2, 3}))
        self.assertEqual(jr.usable_pairs(['2', '5'], 4), (['2'], ['5']))
        self.assertTrue(jr.valid_dest('18'))
        for bad in ('0', '02', '65', '2,3', 2):
            self.assertFalse(jr.valid_dest(bad), bad)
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

    def _run(self, state, jack, *flags):
        with open(self.path, 'w') as f:
            json.dump(state, f)
        with mock.patch.object(jr, 'apply', lambda routes, **kw: jr.__dict__['_real_apply'](routes, jack_factory=jack, **kw)), \
                mock.patch.object(jr.time, 'sleep', lambda s: None):
            return jr._main(['jack_routes.py', 'apply', self.path, *flags])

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

    def test_eq_flag_inserts_mateq_even_with_nothing_saved(self):
        j = FakeJack(eq=True)
        j.conn['fluidsynth:left'], j.conn['fluidsynth:right'] = {1}, {2}      # autoconnect di FluidSynth
        self.assertEqual(self._run({'mug73': True}, j, '--eq'), 0)
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({jr.EQ_IN_L}, {jr.EQ_IN_R}))
        self.assertEqual((j.conn['mateq:out_L'], j.conn['mateq:out_R']), ({1}, {2}))

    def test_no_eq_flag_and_eq_off_in_state(self):
        j = FakeJack(eq=True)
        j.conn['fluidsynth:left'] = {jr.EQ_IN_L}
        self.assertEqual(self._run({'mug73': False, 'audio_routes': {'fluidsynth': ['1,2']}}, j, '--no-eq'), 0)
        self.assertEqual(j.conn['fluidsynth:left'], {1})                      # dopo un guasto di mateq: dritto alle uscite
        j2 = FakeJack(eq=True)
        self.assertEqual(self._run({'mug73': False, 'eq': {'enabled': False}}, j2, '--eq'), 0)   # EQ spento nello stato
        self.assertEqual(j2.conn['fluidsynth:left'], set())                    # niente da fare: restano i collegamenti di avvio


class ReverbRoutingTest(unittest.TestCase):
    ROUTES = {'fluidsynth': ['1,2'], 'mug73': ['1,2', '5,6']}
    EQ = (jr.EQ_IN_L, jr.EQ_IN_R)
    REV = (jr.REV_IN_L, jr.REV_IN_R)

    def test_pair_of(self):
        self.assertIsNone(jr.rev_pair_of({}))                                   # spento di fabbrica
        self.assertIsNone(jr.rev_pair_of({'reverb': {'enabled': False}}))
        self.assertEqual(jr.rev_pair_of({'reverb': {'enabled': True}}), '1,2')
        self.assertEqual(jr.rev_pair_of({'reverb': {'enabled': True}, 'reverb_pair': '3,4'}), '3,4')
        self.assertEqual(jr.rev_pair_of({'reverb': {'enabled': True}, 'reverb_pair': 'x'}), '1,2')

    def test_chain_eq_then_reverb_on_the_same_pair(self):
        j = FakeJack(eq=True, rev=True)
        res = jr.apply(self.ROUTES, j, eq_pair='1,2', rev_pair='1,2')
        self.assertEqual((res['eq'], res['rev'], res['errors']), (True, True, []))
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({jr.EQ_IN_L}, {jr.EQ_IN_R}))
        self.assertEqual(j.conn['Mug-73:out_l'], {jr.EQ_IN_L, 5})
        self.assertEqual((j.conn['mateq:out_L'], j.conn['mateq:out_R']), ({jr.REV_IN_L}, {jr.REV_IN_R}))
        self.assertEqual((j.conn['matrev:out_L'], j.conn['matrev:out_R']), ({1}, {2}))

    def test_reverb_alone_takes_the_sources_and_goes_to_the_card(self):
        j = FakeJack(rev=True)
        res = jr.apply(self.ROUTES, j, rev_pair='1,2')
        self.assertEqual((res['eq'], res['rev']), (False, True))
        self.assertEqual(j.conn['fluidsynth:left'], {jr.REV_IN_L})
        self.assertEqual((j.conn['matrev:out_L'], j.conn['matrev:out_R']), ({1}, {2}))

    def test_reverb_on_another_pair_than_the_eq(self):
        j = FakeJack(eq=True, rev=True)
        jr.apply(self.ROUTES, j, eq_pair='1,2', rev_pair='5,6')
        self.assertEqual(j.conn['fluidsynth:left'], {jr.EQ_IN_L})
        self.assertEqual(j.conn['Mug-73:out_l'], {jr.EQ_IN_L, jr.REV_IN_L})
        self.assertEqual((j.conn['mateq:out_L'], j.conn['mateq:out_R']), ({1}, {2}))
        self.assertEqual((j.conn['matrev:out_L'], j.conn['matrev:out_R']), ({5}, {6}))

    def test_missing_or_off_reverb_shortens_the_chain(self):
        j = FakeJack(eq=True, rev=False)                                        # matrev caduto: resta l'EQ
        jr.apply(self.ROUTES, j, eq_pair='1,2', rev_pair='1,2')
        self.assertEqual(j.conn['fluidsynth:left'], {jr.EQ_IN_L})
        self.assertEqual((j.conn['mateq:out_L'], j.conn['mateq:out_R']), ({1}, {2}))
        j = FakeJack(eq=False, rev=False)                                       # niente moduli: dritte alla scheda
        jr.apply(self.ROUTES, j, eq_pair='1,2', rev_pair='1,2')
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({1}, {2}))

    def test_reverb_switched_off_live_returns_to_eq_then_to_the_card(self):
        j = FakeJack(eq=True, rev=True)
        jr.apply(self.ROUTES, j, eq_pair='1,2', rev_pair='1,2')
        jr.apply(self.ROUTES, j, eq_pair='1,2', rev_pair=None)
        self.assertEqual((j.conn['mateq:out_L'], j.conn['mateq:out_R']), ({1}, {2}))
        self.assertEqual(j.conn['fluidsynth:left'], {jr.EQ_IN_L})
        jr.apply(self.ROUTES, j, eq_pair=None, rev_pair=None)
        self.assertEqual(j.conn['fluidsynth:left'], {1})

    def test_status_reads_modules_as_their_pair(self):
        j = FakeJack(eq=True, rev=True)
        jr.apply(self.ROUTES, j, eq_pair='1,2', rev_pair='5,6')
        st = jr.status(j, eq_pair='1,2', rev_pair='5,6')
        self.assertTrue(st['eq']['present'] and st['rev']['present'])
        self.assertEqual(st['live']['mug73']['pairs'], ['1,2', '5,6'])
        self.assertFalse(st['live']['mug73']['irregular'])
        self.assertFalse(jr.status(FakeJack())['rev']['present'])

    def test_expand_maps_module_inputs_to_pairs(self):
        self.assertEqual(jr.expand_eq({jr.REV_IN_L, 3}, '1,2', 0, '5,6'), {3, 5})
        self.assertEqual(jr.expand_eq({jr.EQ_IN_R}, '1,2', 1, '5,6'), {2})

    def test_cli_rev_flags(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, 's.json')
        with open(path, 'w') as f:
            json.dump({'mug73': False, 'reverb': {'enabled': True}}, f)
        j = FakeJack(rev=True)
        j.conn['fluidsynth:left'], j.conn['fluidsynth:right'] = {1}, {2}
        real = jr.apply
        with mock.patch.object(jr, 'apply', lambda routes, **kw: real(routes, jack_factory=j, **kw)), \
                mock.patch.object(jr.time, 'sleep', lambda s: None):
            self.assertEqual(jr._main(['x', 'apply', path, '--rev']), 0)
            self.assertEqual(j.conn['fluidsynth:left'], {jr.REV_IN_L})
            self.assertEqual(jr._main(['x', 'apply', path, '--no-rev']), 0)     # guasto: dritte alla scheda
            self.assertEqual(j.conn['fluidsynth:left'], {1})


class EqRoutingTest(unittest.TestCase):
    ROUTES = {'fluidsynth': ['1,2'], 'mug73': ['1,2', '5,6']}

    def test_pair_of(self):
        self.assertEqual(jr.eq_pair_of({}), '1,2')
        self.assertEqual(jr.eq_pair_of({'eq_pair': '3,4'}), '3,4')
        self.assertEqual(jr.eq_pair_of({'eq_pair': 'x'}), '1,2')
        self.assertIsNone(jr.eq_pair_of({'eq': {'enabled': False}}))
        self.assertEqual(jr.eq_pair_of({'eq': {'enabled': True, 'low': 3}}), '1,2')

    def test_sources_on_eq_pair_go_through_mateq(self):
        j = FakeJack(eq=True)
        res = jr.apply(self.ROUTES, j, eq_pair='1,2')
        self.assertTrue(res['eq'])
        self.assertEqual(res['errors'], [])
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({jr.EQ_IN_L}, {jr.EQ_IN_R}))
        self.assertEqual(j.conn['Mug-73:out_l'], {jr.EQ_IN_L, 5})            # l'altra coppia resta diretta
        self.assertEqual(j.conn['Mug-73:out_r'], {jr.EQ_IN_R, 6})
        self.assertEqual((j.conn['mateq:out_L'], j.conn['mateq:out_R']), ({1}, {2}))

    def test_missing_mateq_is_failsafe_direct(self):
        j = FakeJack(eq=False)
        res = jr.apply(self.ROUTES, j, eq_pair='1,2')
        self.assertFalse(res['eq'])
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({1}, {2}))
        self.assertEqual(j.conn['Mug-73:out_l'], {1, 5})

    def test_eq_off_takes_sources_back_to_the_card(self):
        j = FakeJack(eq=True)
        jr.apply(self.ROUTES, j, eq_pair='1,2')
        jr.apply(self.ROUTES, j, eq_pair=None)                                # EQ spento dal vivo
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({1}, {2}))
        self.assertEqual(j.conn['Mug-73:out_l'], {1, 5})

    def test_other_pair_and_pair_not_on_card(self):
        j = FakeJack(eq=True)
        jr.apply(self.ROUTES, j, eq_pair='3,4')                                # nessuna sorgente la usa
        self.assertEqual(j.conn['fluidsynth:left'], {1})
        self.assertEqual((j.conn['mateq:out_L'], j.conn['mateq:out_R']), ({3}, {4}))
        j2 = FakeJack(outputs=2, eq=True)
        res = jr.apply({'fluidsynth': ['1,2']}, j2, eq_pair='3,4')             # scheda a due uscite: EQ ignorato
        self.assertFalse(res['eq'])
        self.assertEqual(j2.conn['fluidsynth:left'], {1})

    def test_status_reads_mateq_as_the_eq_pair(self):
        j = FakeJack(eq=True)
        jr.apply(self.ROUTES, j, eq_pair='1,2')
        st = jr.status(j, eq_pair='1,2')
        self.assertTrue(st['eq']['present'])
        self.assertEqual(st['live']['fluidsynth'], {'present': True, 'pairs': ['1,2'], 'irregular': False})
        self.assertEqual(st['live']['mug73']['pairs'], ['1,2', '5,6'])
        self.assertFalse(st['live']['mug73']['irregular'])
        self.assertFalse(jr.status(FakeJack(eq=False))['eq']['present'])


if __name__ == '__main__':
    unittest.main()
