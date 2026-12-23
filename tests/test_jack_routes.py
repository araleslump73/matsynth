"""jack_routes.py: validazione, piano dei collegamenti, apply/status con un JACK finto (nessun libjack)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import fx_link  # noqa: E402
import master_link  # noqa: E402
import jack_routes as jr  # noqa: E402


def P(n):
    return f'system:playback_{n}'


class FakeJack:
    """Stesso contratto di jack_routes.Jack: porte -> insiemi di nomi di porta di destinazione. `matfx=True`:
    matfx gira (porta `alive`) e, quando riceve un grafo con `receive`, espone le porte delle sue istanze."""

    def __init__(self, outputs=18, clients=None, refuse=False, matfx=False):
        self.n = outputs
        self.matfx = matfx
        self.ports = {'matfx:alive'} if matfx else set()
        self.graph = None
        self.clients = clients if clients is not None else {
            'fluidsynth': ['fluidsynth:left', 'fluidsynth:right'], 'Mug-73': ['Mug-73:out_l', 'Mug-73:out_r']}
        self.conn = {p: set() for ports in self.clients.values() for p in ports}
        self.refuse = refuse

    def receive(self, eff, with_params=False, master=None):
        self.graph = ([dict(i) for i in eff], with_params)
        self.message = fx_link.graph_message(eff, with_params, master).decode()
        if self.matfx:
            self.ports = fx_link.expected_ports(eff, master) | {'matfx:alive'}
            for p in self.ports:
                self.conn.setdefault(p, set())
        return True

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

    def track_ports(self, track):
        left, right = f'matape:t{track}_L', f'matape:t{track}_R'
        return (left, right) if left in self.conn and right in self.conn else None

    def connections(self, port):
        return set(self.conn.get(port, set()))

    def physical(self, port):
        return {jr.playback_index(n) for n in self.conn.get(port, set()) if jr.playback_index(n)}

    def connect(self, port, dest):
        if self.refuse:
            return False
        self.conn.setdefault(port, set()).add(P(dest) if isinstance(dest, int) else dest)
        return True

    def disconnect(self, port, dest):
        self.conn[port].discard(P(dest) if isinstance(dest, int) else dest)
        return True

    def fx_ports(self):
        return set(self.ports)

    def fx_present(self):
        return 'matfx:alive' in self.ports


class MatdrumRevTest(unittest.TestCase):
    """Matdrum:rev_l/rev_r vanno al ritorno riverbero (sorgente virtuale matdrum_rev), non all'uscita principale."""

    class Jack(FakeJack):
        def port_exists(self, port):
            return port in self.conn

    def setUp(self):
        self.j = self.Jack(matfx=True, clients={'Matdrum': ['Matdrum:out_l', 'Matdrum:out_r', 'Matdrum:rev_l', 'Matdrum:rev_r']})
        self.rev = fx_link.make('rev1', 'rev', mode='send', sends={'matdrum': 0.5, 'matdrum_rev': 1.0})

    def test_aux_pattern_skips_the_send_ports(self):
        self.assertTrue(jr.AUX_PORT.match('Matdrum:rev_l'))
        self.assertFalse(jr.AUX_PORT.match('Matdrum:out_l'))

    def test_main_out_to_playback_and_rev_to_the_return(self):
        res = apply({'matdrum': ['1,2']}, self.j, fx=[self.rev])
        self.assertEqual(res['errors'], [])
        self.assertIn('matfx:rev1_matdrum_rev_L', self.j.conn['Matdrum:rev_l'])
        self.assertIn('matfx:rev1_matdrum_rev_R', self.j.conn['Matdrum:rev_r'])
        self.assertNotIn(P(1), self.j.conn['Matdrum:rev_l'])
        self.assertIn(P(1), self.j.conn['Matdrum:out_l'])
        self.assertIn('matfx:rev1_matdrum_L', self.j.conn['Matdrum:out_l'])
        # il ritorno non riceve piu' la mandata: i cavi si tolgono
        apply({'matdrum': ['1,2']}, self.j, fx=[dict(self.rev, sends={'matdrum': 0.5})])
        self.assertFalse({n for n in self.j.conn['Matdrum:rev_l'] if n.startswith('matfx:')})
        self.assertEqual(jr.SOURCES['matdrum'], ('Matdrum', 'Matdrum'))
        self.assertIn('matdrum', jr.ON_DEMAND)


def down():
    raise jr.JackUnavailable('JACK non attivo')


def apply(routes, j, fx=None, **kw):
    """jr.apply con il grafo mandato al matfx finto e senza attese."""
    return jr.apply(routes, j, fx=fx, send=j.receive, fx_wait=0, **kw)


class PureTest(unittest.TestCase):
    def test_valid_pair(self):
        for p in ('1,2', '3,4', '17,18', '63,64'):
            self.assertTrue(jr.valid_pair(p), p)
        for p in ('2,3', '1,3', '0,1', '65,66', '1, 2', 3, None, '3,4,5'):
            self.assertFalse(jr.valid_pair(p), p)

    def test_view_migrates_old_key_and_keeps_saved(self):
        self.assertEqual(jr.routes_view({}), {'fluidsynth': ['1,2'], 'mug73': ['1,2'], 'organ': ['1,2'], 'epiano': ['1,2'], 'solina': ['1,2'], 'mellotron': ['1,2'], 'dx7': ['1,2'], 'matdrum': ['1,2'], 'amsynth': ['1,2'], 'cguitar': ['1,2'], 'matape': ['1,2']})
        self.assertEqual(jr.routes_view({'mug73_outputs': '3,4'}), {'fluidsynth': ['1,2'], 'mug73': ['3,4'], 'organ': ['1,2'], 'epiano': ['1,2'], 'solina': ['1,2'], 'mellotron': ['1,2'], 'dx7': ['1,2'], 'matdrum': ['1,2'], 'amsynth': ['1,2'], 'cguitar': ['1,2'], 'matape': ['1,2']})
        v = jr.routes_view({'mug73_outputs': '3,4', 'audio_routes': {'fluidsynth': ['5,6', '1,2', '1,2'], 'mug73': ['bad']}})
        self.assertEqual(v, {'fluidsynth': ['1,2', '5,6'], 'mug73': ['3,4'], 'organ': ['1,2'], 'epiano': ['1,2'], 'solina': ['1,2'], 'mellotron': ['1,2'], 'dx7': ['1,2'], 'matdrum': ['1,2'], 'amsynth': ['1,2'], 'cguitar': ['1,2'], 'matape': ['1,2']})
        self.assertEqual(jr.routes_view({'audio_routes': {'mug73': []}})['mug73'], [])

    def test_on_demand_source_absent_is_not_missing(self):
        # matape gira solo con le tracce audio: assente non e' un errore e non si aspetta all'avvio
        j = FakeJack(clients={'fluidsynth': ['fluidsynth:left', 'fluidsynth:right']})
        res = jr.apply({'fluidsynth': ['1,2'], 'matape': ['1,2']}, jack_factory=j)
        self.assertEqual((res['missing'], res['errors']), ([], []))

    def test_track_with_direct_output_goes_only_through_its_effects(self):
        # traccia 1 di matape ha l'uscita diretta (matape:t1_L/R) e un compressore solo suo; il resto resta nel mix
        j = FakeJack(matfx=True, clients={'matape': ['matape:out_L', 'matape:out_R']})
        j.conn.update({'matape:t1_L': set(), 'matape:t1_R': set()})
        comp = fx_link.make('comp1', 'comp', 'insert', True, sources=['matape_t1'], out='3,4')
        res = apply({'matape': ['1,2']}, j, fx=[comp])
        self.assertEqual(res['errors'], [])
        self.assertEqual(j.conn['matape:t1_L'], {'matfx:comp1_in_L'})          # solo nell'effetto, mai dritta
        self.assertEqual(j.conn['matape:t1_R'], {'matfx:comp1_in_R'})
        self.assertEqual(j.conn['matape:out_L'], {P(1)})                       # il resto: la matrice di sempre
        self.assertEqual(j.conn['matfx:comp1_out_L'], {P(3)})                  # e l'effetto esce dove dice lui
        comp = dict(comp, on=False)                                            # effetto spento: la traccia va dritta come matape
        apply({'matape': ['1,2']}, j, fx=[comp])
        self.assertEqual(j.conn['matape:t1_L'], {P(1)})
        res = apply({'matape': ['1,2']}, j, fx=[fx_link.make('comp1', 'comp', 'insert', True, sources=['matape_t1'])])
        j2 = FakeJack(matfx=True, clients={'matape': ['matape:out_L', 'matape:out_R']})            # porte dirette non ancora nate
        self.assertEqual(apply({'matape': ['1,2']}, j2, fx=[comp])['errors'], [])

    def test_track_with_its_own_output_leaves_the_mix(self):
        got = []
        old, jr.on_direct = jr.on_direct, got.append
        old_out, jr.track_outputs = jr.track_outputs, lambda: {2: '5,6'}
        self.addCleanup(setattr, jr, 'on_direct', old)
        self.addCleanup(setattr, jr, 'track_outputs', old_out)
        j = FakeJack(matfx=True, clients={'matape': ['matape:out_L', 'matape:out_R']})
        j.conn.update({'matape:t2_L': set(), 'matape:t2_R': set()})
        res = apply({'matape': ['1,2']}, j, fx=[])
        self.assertEqual(res['errors'], [])
        self.assertEqual(got, [[2]])
        self.assertEqual(j.conn['matape:t2_L'], {P(5)})
        self.assertEqual(j.conn['matape:t2_R'], {P(6)})
        self.assertEqual(j.conn['matape:out_L'], {P(1)})

    def test_two_track_inserts_remain_independent_through_edits_and_bypass(self):
        routes = {'matape': ['1,2']}
        rack = [
            fx_link.make('comp1', 'comp', sources=['matape_t0'], out='fx:delay1'),
            fx_link.make('delay1', 'delay', out='3,4'),
            fx_link.make('eq1', 'eq', sources=['matape_t1'], out='5,6'),
        ]
        j = FakeJack(matfx=True, clients={'matape': ['matape:out_L', 'matape:out_R']})
        j.conn.update({f'matape:t{n}_{ch}': set() for n in (0, 1) for ch in ('L', 'R')})
        with mock.patch.object(jr, 'track_outputs', lambda: {0: '3,4', 1: '5,6'}), \
                mock.patch.object(jr, 'on_direct', None):
            apply(routes, j, fx=rack)
            self.assertEqual(j.conn['matape:t0_L'], {'matfx:comp1_in_L'})
            self.assertEqual(j.conn['matape:t1_L'], {'matfx:eq1_in_L'})
            rack, _, _, bad = fx_link.edit_chain(rack, routes, 'matape_t0', ['delay1', 'comp1'])
            self.assertIsNone(bad)
            apply(routes, j, fx=rack)
            self.assertEqual(j.conn['matape:t0_L'], {'matfx:delay1_in_L'})
            self.assertEqual(j.conn['matape:t1_L'], {'matfx:eq1_in_L'})
            rack, _, _, bad = fx_link.edit_chain(rack, routes, 'matape_t0', ['comp1'])
            self.assertIsNone(bad)
            rack, _, bad = fx_link.update(rack, 'comp1', {'on': False})
            self.assertIsNone(bad)
            apply(routes, j, fx=rack)
            self.assertEqual(j.conn['matape:t0_L'], {P(3)})
            self.assertEqual(j.conn['matape:t1_L'], {'matfx:eq1_in_L'})
            self.assertEqual(j.conn['matape:out_L'], {P(1)})

    def test_direct_hook_gets_the_tracks_that_have_effects(self):
        got = []
        old, jr.on_direct = jr.on_direct, got.append
        self.addCleanup(setattr, jr, 'on_direct', old)
        j = FakeJack(matfx=True)
        apply({}, j, fx=[fx_link.make('eq1', 'eq', sources=['matape_t3', 'matape_t0'])])
        apply({}, j, fx=None)                                                   # senza effetti non si tocca matape
        self.assertEqual(got, [[0, 3]])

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
        j.conn['fluidsynth:left'] = {P(1)}
        j.conn['fluidsynth:right'] = {P(2)}
        res = jr.apply({'fluidsynth': ['3,4', '5,6']}, jack_factory=j)
        self.assertEqual(res['applied'], ['fluidsynth'])
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({P(3), P(5)}, {P(4), P(6)}))
        self.assertEqual(j.conn['Mug-73:out_l'], set())             # non elencata: non toccata

    def test_apply_reports_missing_client_and_too_few_outputs(self):
        j = FakeJack(outputs=2, clients={'fluidsynth': ['fluidsynth:left', 'fluidsynth:right']})
        res = jr.apply({'fluidsynth': ['1,2', '3,4'], 'mug73': ['1,2']}, jack_factory=j)
        self.assertEqual(res['missing'], [])                  # motore spento: e' normale
        self.assertEqual(jr.apply({'fluidsynth': ['1,2']}, jack_factory=FakeJack(clients={}))['missing'], ['fluidsynth'])
        self.assertEqual(j.conn['fluidsynth:left'], {P(1)})
        self.assertTrue(any('2 uscite' in e for e in res['errors']))

    def test_pairs_missing_on_this_card_fall_back_to_1_2(self):
        # misurato sul Pi: Fantom con 4 uscite, Mug-73 chiesto su 5-6 restava muto
        j = FakeJack(outputs=4)
        j.conn['Mug-73:out_l'] = {P(3)}
        res = jr.apply({'mug73': ['5,6']}, jack_factory=j)
        self.assertEqual((j.conn['Mug-73:out_l'], j.conn['Mug-73:out_r']), ({P(1)}, {P(2)}))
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
        j.conn['fluidsynth:left'] = {P(1)}
        j.conn['fluidsynth:right'] = {P(2)}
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
        with mock.patch.object(jr, 'apply', lambda routes, **kw: jr.__dict__['_real_apply'](routes, jack_factory=jack, send=jack.receive, fx_wait=0, **{k: v for k, v in kw.items() if k not in ('send', 'fx_wait')})), \
                mock.patch.object(jr.time, 'sleep', lambda s: None):
            return jr._main(['jack_routes.py', 'apply', self.path, *flags])

    @classmethod
    def setUpClass(cls):
        jr._real_apply = jr.apply

    def test_nothing_saved_leaves_startup_connections(self):
        j = FakeJack()
        j.conn['fluidsynth:left'] = {P(1)}
        self.assertEqual(self._run({'mug73': True, 'fx': {'v': 2, 'instances': []}}, j), 0)
        self.assertEqual(j.conn['fluidsynth:left'], {P(1)})

    def test_saved_routes_applied_to_every_engine_that_is_running(self):
        j = FakeJack()
        j.conn['Mug-73:out_l'] = {P(1)}
        rc = self._run({'mug73': False, 'audio_routes': {'fluidsynth': ['3,4'], 'mug73': ['5,6']}}, j)
        self.assertEqual(rc, 0)
        self.assertEqual(j.conn['fluidsynth:left'], {P(3)})
        self.assertEqual(j.conn['Mug-73:out_l'], {P(5)})

    def test_default_fx_is_the_old_eq_on_every_source_and_is_applied_with_nothing_saved(self):
        j = FakeJack(matfx=True)
        j.conn['fluidsynth:left'], j.conn['fluidsynth:right'] = {P(1)}, {P(2)}      # autoconnect di FluidSynth
        self.assertEqual(self._run({'mug73': True}, j), 0)
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({'matfx:eq1_in_L'}, {'matfx:eq1_in_R'}))
        self.assertEqual((j.conn['matfx:eq1_out_L'], j.conn['matfx:eq1_out_R']), ({P(1)}, {P(2)}))
        self.assertTrue(j.graph[1])                                                  # con i valori delle manopole

    def test_no_fx_flag_puts_the_sources_straight_on_the_card(self):
        j = FakeJack(matfx=True)
        j.conn['fluidsynth:left'] = {'matfx:eq1_in_L'}
        self.assertEqual(self._run({'mug73': False, 'audio_routes': {'fluidsynth': ['1,2']}}, j, '--no-fx'), 0)
        self.assertEqual(j.conn['fluidsynth:left'], {P(1)})                          # dopo un guasto di matfx
        self.assertIsNone(j.graph)                                                   # e a matfx non si manda niente


class FxRoutingTest(unittest.TestCase):
    ROUTES = {'fluidsynth': ['1,2'], 'mug73': ['1,2', '5,6']}

    def inst(self, *specs):
        out = []
        for id_, kw in specs:
            out.append(fx_link.make(id_, id_.rstrip('0123456789'), **kw))
        return out

    def test_insert_takes_the_source_and_replaces_only_its_final_pair(self):
        fx = self.inst(('eq1', dict(sources=['fluidsynth', 'mug73'], out='1,2')))
        j = FakeJack(matfx=True)
        res = apply(self.ROUTES, j, fx)
        self.assertEqual((res['fx'], res['errors']), (True, []))
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({'matfx:eq1_in_L'}, {'matfx:eq1_in_R'}))
        self.assertEqual(j.conn['Mug-73:out_l'], {'matfx:eq1_in_L', P(5)})          # l'altra coppia resta diretta
        self.assertEqual(j.conn['Mug-73:out_r'], {'matfx:eq1_in_R', P(6)})
        self.assertEqual((j.conn['matfx:eq1_out_L'], j.conn['matfx:eq1_out_R']), ({P(1)}, {P(2)}))

    def test_source_not_listed_stays_direct_and_effect_can_exit_elsewhere(self):
        fx = self.inst(('eq1', dict(sources=['mug73'], out='3,4')))
        j = FakeJack(matfx=True)
        apply(self.ROUTES, j, fx)
        self.assertEqual(j.conn['fluidsynth:left'], {P(1)})
        self.assertEqual(j.conn['Mug-73:out_l'], {'matfx:eq1_in_L', P(1), P(5)})   # 1-2 non e' la coppia dell'effetto: resta
        self.assertEqual((j.conn['matfx:eq1_out_L'], j.conn['matfx:eq1_out_R']), ({P(3)}, {P(4)}))

    def test_chain_is_internal_and_only_the_last_instance_reaches_the_card(self):
        fx = self.inst(('eq1', dict(sources=['fluidsynth'], out='fx:rev1')), ('rev1', dict(out='1,2')))
        j = FakeJack(matfx=True)
        apply(self.ROUTES, j, fx)
        self.assertEqual(j.conn['fluidsynth:left'], {'matfx:eq1_in_L'})
        self.assertEqual(j.conn['matfx:eq1_out_L'], set())                         # esce dentro matfx
        self.assertEqual((j.conn['matfx:rev1_out_L'], j.conn['matfx:rev1_out_R']), ({P(1)}, {P(2)}))
        graph = fx_link.graph_message(j.graph[0]).decode()
        self.assertIn('S eq1 eq insert 1 rev1', graph)
        self.assertIn('S rev1 rev insert 1 -', graph)

    def test_off_instance_in_the_chain_is_bypassed(self):
        fx = self.inst(('eq1', dict(sources=['fluidsynth'], out='fx:rev1')), ('rev1', dict(on=False, out='1,2')))
        j = FakeJack(matfx=True)
        apply(self.ROUTES, j, fx)
        self.assertEqual((j.conn['matfx:eq1_out_L'], j.conn['matfx:eq1_out_R']), ({P(1)}, {P(2)}))
        self.assertIn('S eq1 eq insert 1 -', fx_link.graph_message(j.graph[0]).decode())
        self.assertNotIn('rev1', fx_link.graph_message(j.graph[0]).decode())

    def test_send_adds_a_connection_and_keeps_the_direct_one(self):
        fx = self.inst(('rev1', dict(mode='send', sends={'mug73': 0.4, 'fluidsynth': 0}, out='1,2')))
        j = FakeJack(matfx=True)
        apply(self.ROUTES, j, fx)
        self.assertEqual(j.conn['Mug-73:out_l'], {P(1), P(5), 'matfx:rev1_mug73_L'})
        self.assertEqual(j.conn['fluidsynth:left'], {P(1)})                        # livello 0: nessuna porta
        self.assertIn('N rev1 mug73 0.4', fx_link.graph_message(j.graph[0]).decode())
        self.assertEqual(j.conn['matfx:rev1_out_L'], {P(1)})

    def test_without_matfx_sources_go_straight(self):
        fx = self.inst(('eq1', dict(sources=['fluidsynth'], out='1,2')))
        j = FakeJack(matfx=False)                                                   # caduto o non installato
        res = apply(self.ROUTES, j, fx)
        self.assertFalse(res['fx'])
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({P(1)}, {P(2)}))
        res = jr.apply(self.ROUTES, FakeJack(matfx=True), fx=None)                  # --no-fx: stesso risultato, senza toccare matfx
        self.assertFalse(res['fx'])

    def test_effect_switched_off_live_returns_sources_to_the_card(self):
        fx = self.inst(('eq1', dict(sources=['fluidsynth'], out='1,2')))
        j = FakeJack(matfx=True)
        apply(self.ROUTES, j, fx)
        fx[0]['on'] = False
        apply(self.ROUTES, j, fx)
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({P(1)}, {P(2)}))

    def test_pair_not_on_this_card_is_ignored(self):
        fx = self.inst(('eq1', dict(sources=['fluidsynth'], out='3,4')))
        j = FakeJack(outputs=2, matfx=True)
        res = apply({'fluidsynth': ['1,2']}, j, fx)
        self.assertFalse(res['fx'])
        self.assertEqual(j.conn['fluidsynth:left'], {P(1)})

    def test_instance_whose_ports_never_show_up_counts_as_absent(self):
        fx = self.inst(('eq1', dict(sources=['fluidsynth'], out='1,2')))
        j = FakeJack(matfx=True)
        j.receive = lambda eff, wp=False: True                                      # il datagramma e' andato perso
        res = jr.apply(self.ROUTES, j, fx=fx, send=j.receive, fx_wait=0)
        self.assertFalse(res['fx'])
        self.assertEqual(j.conn['fluidsynth:left'], {P(1)})

    def test_status_reads_insert_as_its_final_pair_and_ignores_sends(self):
        fx = self.inst(('eq1', dict(sources=['mug73'], out='fx:rev1')), ('rev1', dict(out='5,6')))
        j = FakeJack(matfx=True)
        apply(self.ROUTES, j, fx)
        st = jr.status(j, fx=fx)
        self.assertTrue(st['fx']['present'])
        self.assertEqual(st['live']['mug73']['pairs'], ['1,2', '5,6'])             # 1-2 diretto, 5-6 via la catena
        self.assertFalse(st['live']['mug73']['irregular'])
        self.assertFalse(jr.status(FakeJack())['fx']['present'])

    def test_fx_of_migrates_legacy_state(self):
        fx = jr.fx_of({})
        self.assertEqual([i['id'] for i in fx], ['eq1', 'rev1'])
        self.assertTrue(fx[0]['on'] and not fx[1]['on'])                            # EQ acceso, riverbero spento di fabbrica
        self.assertEqual(fx[0]['out'], 'fx:rev1')                                   # stessa coppia: l'EQ esce nel riverbero
        self.assertEqual(sorted(fx[0]['sources']), sorted(jr.SOURCES))              # tutte le sorgenti erano su 1-2
        fx = jr.fx_of({'reverb': {'enabled': True}, 'reverb_pair': '3,4', 'eq_pair': '1,2',
                       'audio_routes': {'mug73': ['3,4']}})
        self.assertEqual((fx[0]['out'], fx[1]['out']), ('1,2', '3,4'))
        self.assertEqual(fx[1]['sources'], ['mug73'])
        self.assertNotIn('mug73', fx[0]['sources'])



class MasterRoutingTest(unittest.TestCase):
    ROUTES = {'fluidsynth': ['1,2'], 'mug73': ['3,4']}
    ON = {'on': True, 'db': 6.0, 'limit': True}
    MI, MO = master_link.IN_PORTS, master_link.OUT_PORTS

    def test_master_takes_outputs_1_2_and_leaves_the_others(self):
        j = FakeJack(matfx=True)
        res = apply(self.ROUTES, j, [], master=self.ON)
        self.assertTrue(res['master'])
        self.assertIn('M 1 6 1', j.message)
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({self.MI[0]}, {self.MI[1]}))
        self.assertEqual(j.conn['Mug-73:out_l'], {P(3)})
        self.assertEqual((j.conn[self.MO[0]], j.conn[self.MO[1]]), ({P(1)}, {P(2)}))
        st = jr.status(j, fx=[])
        self.assertEqual(st['live']['fluidsynth']['pairs'], ['1,2'])              # nel Master = su 1-2
        self.assertTrue(st['fx']['master'])

    def test_effect_on_1_2_exits_inside_the_master(self):
        fx = [fx_link.make('eq1', 'eq', sources=['fluidsynth']), fx_link.make('rev1', 'rev', sources=['mug73'], out='3,4')]
        j = FakeJack(matfx=True)
        apply(self.ROUTES, j, fx, master=self.ON)
        self.assertIn('S eq1 eq insert 1 ^', j.message)
        self.assertIn('S rev1 rev insert 1 -', j.message)
        self.assertEqual(j.conn['matfx:eq1_out_L'], set())                         # dentro matfx, nessun cavo
        self.assertEqual(j.conn['matfx:rev1_out_L'], {P(3)})
        self.assertEqual(j.conn['fluidsynth:left'], {'matfx:eq1_in_L'})

    def test_master_switched_off_puts_everything_back(self):
        j = FakeJack(matfx=True)
        apply(self.ROUTES, j, [], master=self.ON)
        res = apply(self.ROUTES, j, [], master=dict(self.ON, on=False))
        self.assertFalse(res['master'])
        self.assertNotIn('M ', j.message)
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({P(1)}, {P(2)}))

    def test_master_needs_matfx(self):
        j = FakeJack(matfx=False)
        res = apply(self.ROUTES, j, [], master=self.ON)
        self.assertFalse(res['master'])
        self.assertEqual(j.conn['fluidsynth:left'], {P(1)})
        j = FakeJack(matfx=True)
        res = jr.apply(self.ROUTES, j, fx=None, master=self.ON)                    # --no-fx: niente matfx, niente Master
        self.assertFalse(res['master'])
        self.assertEqual(j.conn['fluidsynth:left'], {P(1)})

    def test_mono_output_goes_into_the_master_channel(self):
        j = FakeJack(matfx=True)
        apply({'fluidsynth': ['2']}, j, [], master=self.ON)
        self.assertEqual((j.conn['fluidsynth:left'], j.conn['fluidsynth:right']), ({self.MI[1]}, {self.MI[1]}))


if __name__ == '__main__':
    unittest.main()
