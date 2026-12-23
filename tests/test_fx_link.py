"""Effetti a istanze libere: fx_link.py (modello, validazione, migrazione, piano dei collegamenti, datagrammi)."""
import socket
import unittest

import helpers  # noqa: F401  (sys.path verso home/matteo/matsynth_web)

import fx_link  # noqa: E402
import jack_routes  # noqa: E402


class ModelTest(unittest.TestCase):
    def test_source_keys_match_jack_routes(self):
        self.assertEqual(set(fx_link.SOURCE_KEYS), set(jack_routes.SOURCES))

    def test_normalize_drops_broken_and_fixes_outs(self):
        raw = [fx_link.make('eq1', 'eq'), {'id': 'eq1', 'type': 'eq'}, {'id': 'zzz'}, 'x', {'id': 'rev1', 'type': 'eq'},
               {'id': 'rev2', 'type': 'rev', 'mode': 'send', 'out': 'fx:nope', 'sends': {'mug73': 0.5, 'xx': 1, 'organ': 9}}]
        out = fx_link.normalize(raw)
        self.assertEqual([i['id'] for i in out], ['eq1', 'rev2'])
        self.assertEqual(out[1]['out'], '1,2')                          # uscita verso un'istanza che non c'e'
        self.assertEqual(out[1]['sends'], {'mug73': 0.5})                # sorgente ignota e livello fuori scala scartati
        self.assertEqual(fx_link.normalize('boh'), [])

    def test_eq_cannot_be_a_send(self):
        self.assertEqual(fx_link.normalize([{'id': 'eq1', 'type': 'eq', 'mode': 'send'}])[0]['mode'], 'insert')
        self.assertIsNotNone(fx_link.add([], 'eq', 'send')[2])

    def test_limits(self):
        insts = []
        for _ in range(fx_link.MAX_REV):
            insts, _i, bad = fx_link.add(insts, 'rev')
            self.assertIsNone(bad)
        self.assertIn('riverber', fx_link.add(insts, 'rev')[2])
        self.assertEqual(fx_link.MAX_INSTANCES, 16)
        # fino a 16 istanze con tipi leggeri (il limite per tipo e il budget restano): la 17a e' rifiutata
        insts = []
        for t, n in (('eq', 8), ('comp', 2), ('trem', 2), ('chorus', 2), ('delay', 2)):
            for _ in range(n):
                insts, _i, bad = fx_link.add(insts, t)
                self.assertIsNone(bad)
        self.assertEqual(len(insts), fx_link.MAX_INSTANCES)
        self.assertIn('massimo', fx_link.add(insts, 'phaser')[2])
        self.assertEqual(len(fx_link.normalize(insts + [fx_link.make('eq9', 'eq')])), fx_link.MAX_INSTANCES)

    def test_add_reuses_the_lowest_free_id_and_remove_reroutes_chains(self):
        insts, a, _ = fx_link.add([], 'eq')
        insts, b, _ = fx_link.add(insts, 'eq')
        self.assertEqual((a['id'], b['id']), ('eq1', 'eq2'))
        insts, _x = fx_link.remove(insts, 'eq1')[0], None
        insts, c, _ = fx_link.add(insts, 'eq')
        self.assertEqual(c['id'], 'eq1')
        insts = fx_link.update(insts, 'eq2', {'out': 'fx:eq1'})[0]
        insts, bad = fx_link.remove(insts, 'eq1')
        self.assertIsNone(bad)
        self.assertEqual(insts[0]['out'], '1,2')                        # chi usciva nell'istanza tolta torna sulle uscite
        self.assertIsNotNone(fx_link.remove(insts, 'eq7')[1])

    def test_two_inserts_on_the_same_pair_both_take_the_source(self):
        fx = [fx_link.make('eq2', 'eq', sources=['cguitar']), fx_link.make('comp1', 'comp', sources=['cguitar'])]
        self.assertEqual(fx_link.source_plan('cguitar', ['1,2'], fx), {'direct': [], 'inserts': ['eq2', 'comp1'], 'sends': []})

    def test_bypassing_the_first_pedal_keeps_the_rest_of_the_chain(self):
        fx = [fx_link.make('comp1', 'comp', on=False, sources=['cguitar'], out='fx:drive1'), fx_link.make('drive1', 'drive')]
        self.assertEqual(fx_link.source_plan('cguitar', ['1,2'], fx), {'direct': [], 'inserts': ['drive1'], 'sends': []})
        fx[1]['on'] = False
        self.assertEqual(fx_link.source_plan('cguitar', ['1,2'], fx), {'direct': ['1,2'], 'inserts': [], 'sends': []})

    def test_removing_a_pedal_closes_the_chain(self):
        fx = [fx_link.make('comp1', 'comp', sources=['cguitar'], out='fx:cab1'), fx_link.make('cab1', 'cab', out='fx:chorus1'),
              fx_link.make('chorus1', 'chorus', out='fx:delay1'), fx_link.make('delay1', 'delay')]
        rest = {i['id']: i for i in fx_link.remove(fx, 'chorus1')[0]}
        self.assertEqual(rest['cab1']['out'], 'fx:delay1')
        rest = {i['id']: i for i in fx_link.remove(fx, 'comp1')[0]}
        self.assertEqual(rest['cab1']['sources'], ['cguitar'])

    def test_update_validation(self):
        insts = [fx_link.make('eq1', 'eq'), fx_link.make('rev1', 'rev')]
        new, inst, bad = fx_link.update(insts, 'eq1', {'params': {'b2_gain': 0.8}, 'save': False})
        self.assertEqual((bad, inst['params']['b2_gain']), (None, 0.8))
        self.assertEqual(insts[0]['params']['b2_gain'], 0.5)                  # la lista di partenza non cambia
        new, inst, bad = fx_link.update(insts, 'rev1', {'mode': 'send', 'sends': {'mug73': 0.4}, 'on': False})
        self.assertEqual((inst['mode'], inst['sends'], inst['on']), ('send', {'mug73': 0.4}, False))
        for body in ({}, [], {'params': {'mid': 13}}, {'params': {'enabled': True}}, {'on': 1}, {'mode': 'x'},
                     {'out': '2,3'}, {'out': 'fx:nope'}, {'out': 'fx:eq1'}, {'sources': ['xx']}, {'sends': {'mug73': 2}},
                     {'zzz': 1}, {'save': True}):
            self.assertIsNone(fx_link.update(insts, 'eq1', body)[0], body)
        self.assertIsNone(fx_link.update(insts, 'eq1', {'mode': 'send'})[0])         # l'EQ non e' un send
        self.assertIsNone(fx_link.update(insts, 'nope', {'on': True})[0])

    def test_cycles_are_refused(self):
        insts = [fx_link.make('eq1', 'eq', out='fx:rev1'), fx_link.make('rev1', 'rev')]
        new, _i, bad = fx_link.update(insts, 'rev1', {'out': 'fx:eq1'})
        self.assertIsNone(new)
        self.assertIn('giro', bad)
        broken = fx_link.normalize([dict(insts[0], out='fx:rev1'), dict(insts[1], out='fx:eq1')])
        self.assertIsNone(fx_link.check(broken))                        # normalize spezza il ciclo da solo
        self.assertEqual(sum(i['out'].startswith('fx:') for i in broken), 1)

    def test_block_roundtrip_is_independent_of_the_source_lists(self):
        insts = [fx_link.make('rev1', 'rev', sends={'mug73': 0.2}, mode='send')]
        blk = fx_link.block(insts)
        blk['instances'][0]['sends']['mug73'] = 1
        self.assertEqual(insts[0]['sends']['mug73'], 0.2)
        self.assertEqual(fx_link.instances({'fx': fx_link.block(insts)}), insts)


class LegacyTest(unittest.TestCase):
    ROUTES = {k: ['1,2'] for k in fx_link.SOURCE_KEYS}

    def test_defaults_are_the_old_behaviour(self):
        eq, rev = fx_link.instances({}, self.ROUTES)
        self.assertEqual((eq['id'], eq['on'], eq['out']), ('eq1', True, 'fx:rev1'))
        self.assertEqual((rev['id'], rev['on'], rev['out'], rev['sources']), ('rev1', False, '1,2', []))
        self.assertEqual(sorted(eq['sources']), sorted(fx_link.SOURCE_KEYS))

    def test_saved_values_and_pairs(self):
        state = {'eq': {'low': 4, 'enabled': False}, 'eq_pair': '3,4', 'reverb': {'enabled': True, 'mix': 0.4},
                 'reverb_pair': '5,6'}
        routes = dict(self.ROUTES, mug73=['3,4', '5,6'], fluidsynth=['5,6'])
        eq, rev = fx_link.instances(state, routes)
        self.assertEqual((eq['on'], eq['params']['b1_gain'], eq['out'], eq['sources']), (False, 0.5, '3,4', ['mug73']))
        self.assertEqual((rev['on'], rev['params']['mix'], rev['out'], rev['sources']), (True, 0.4, '5,6', ['fluidsynth', 'mug73']))

    def test_fx_key_wins_over_legacy_keys(self):
        state = {'eq': {'low': 4}, 'fx': {'v': 2, 'instances': [fx_link.make('rev1', 'rev')]}}
        self.assertEqual([i['id'] for i in fx_link.instances(state, self.ROUTES)], ['rev1'])


class PlanTest(unittest.TestCase):
    def test_source_plan(self):
        fx = [fx_link.make('eq1', 'eq', sources=['mug73'], out='fx:rev1'), fx_link.make('rev1', 'rev', out='5,6'),
              fx_link.make('rev2', 'rev', mode='send', sends={'mug73': 0.5, 'organ': 0}, out='1,2')]
        p = fx_link.source_plan('mug73', ['1,2', '5,6'], fx)
        self.assertEqual(p, {'direct': ['1,2'], 'inserts': ['eq1'], 'sends': [('rev2', 0.5)]})   # 5-6 e' dove esce la catena
        self.assertEqual(fx_link.source_plan('organ', ['1,2'], fx), {'direct': ['1,2'], 'inserts': [], 'sends': []})
        self.assertEqual(fx_link.source_plan('mug73', [], fx), {'direct': [], 'inserts': [], 'sends': [('rev2', 0.5)]})   # solo send: 100% effetto
        self.assertEqual(fx_link.source_plan('organ', [], fx), {'direct': [], 'inserts': [], 'sends': []})   # muta: nessun collegamento

    def test_off_instances_are_bypassed_in_the_chain(self):
        fx = [fx_link.make('eq1', 'eq', out='fx:rev1'), fx_link.make('rev1', 'rev', on=False, out='fx:eq2'),
              fx_link.make('eq2', 'eq', out='3,4')]
        self.assertEqual(fx_link.resolve_out(fx, fx[0]), ('fx', 'eq2'))
        self.assertEqual(fx_link.final_pair(fx, fx[0]), '3,4')
        fx[2]['on'] = False
        self.assertEqual(fx_link.resolve_out(fx, fx[0]), ('pair', '3,4'))

    def test_expected_ports(self):
        fx = [fx_link.make('eq1', 'eq'), fx_link.make('rev1', 'rev', mode='send', sends={'epiano': 0.3, 'solina': 0, 'mellotron': 0}),
              fx_link.make('rev2', 'rev', on=False)]
        self.assertEqual(fx_link.expected_ports(fx),
                         {'matfx:eq1_in_L', 'matfx:eq1_in_R', 'matfx:eq1_out_L', 'matfx:eq1_out_R',
                          'matfx:rev1_epiano_L', 'matfx:rev1_epiano_R', 'matfx:rev1_out_L', 'matfx:rev1_out_R'})


class WireTest(unittest.TestCase):
    def test_graph_message(self):
        fx = [fx_link.make('eq1', 'eq', params={'b2_gain': 0.25}, out='fx:rev1'),
              fx_link.make('rev1', 'rev', params={'mix': 0.5}, out='1,2'),
              fx_link.make('rev2', 'rev', mode='send', sends={'mug73': 0.4, 'organ': 0}),
              fx_link.make('rev3', 'rev', on=False)]
        text = fx_link.graph_message(fx).decode()
        self.assertEqual(text.splitlines(), ['G', 'S eq1 eq insert 1 rev1', 'S rev1 rev insert 1 -',
                                              'S rev2 rev send 1 -', 'N rev2 mug73 0.4'])
        full = fx_link.graph_message(fx, with_params=True).decode()
        self.assertIn('P eq1 0 0.463 0.25 0.231 0.5 0.333 0.5 0.466 0.25 0.4 0.5 0.699 0.5 0.4 0.75 0.8 0.5 0.333', full)
        self.assertIn('P rev1 0.5 0.5 0.5 0.25 0.55', full)
        self.assertEqual(fx_link.graph_message([]), b'G\n')

    def test_send_over_udp_and_swallow_errors(self):
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(('127.0.0.1', 0))
        rx.settimeout(2)
        port = rx.getsockname()[1]
        inst = fx_link.make('rev1', 'rev', params={'mix': 0.25})
        self.assertTrue(fx_link.send_graph([inst], port=port))
        self.assertTrue(rx.recv(2048).startswith(b'G\nS rev1'))
        self.assertTrue(fx_link.send_params(inst, port=port))
        self.assertEqual(rx.recv(2048), b'p rev1 0.25 0.5 0.5 0.25 0.55\n')
        self.assertTrue(fx_link.send_level('rev1', 'mug73', 0.7, port=port))
        self.assertEqual(rx.recv(2048), b'l rev1 mug73 0.7\n')
        rx.close()

        def boom(*a, **k):
            raise OSError('rete giu')
        self.assertFalse(fx_link.send_graph([inst], sock_factory=boom))


class PatchbayTest(unittest.TestCase):
    """fx_link.graph_edit: un cavo tirato o tolto nella patchbay diventa collegamenti + istanze, e si vede cio' che si e' disegnato."""
    def setUp(self):
        self.insts = [fx_link.make('eq1', 'eq', sources=['mug73'], out='fx:rev1'), fx_link.make('rev1', 'rev', out='1,2'),
                      fx_link.make('rev2', 'rev', 'send', out='3,4')]
        self.routes = {'fluidsynth': ['1,2'], 'mug73': ['1,2', '3,4'], 'organ': [], 'epiano': [], 'solina': [], 'mellotron': [], 'matape': ['1,2']}

    def edit(self, *a, **k):
        return fx_link.graph_edit(self.routes, self.insts, *a, **k)

    def wires(self, routes, insts, src):
        plan = fx_link.source_plan(src, routes[src], insts)
        return sorted(plan['direct']), sorted(plan['inserts'])

    def test_source_to_output_and_back(self):
        r, i, note, bad = self.edit('connect', 'src:fluidsynth', 'out:5,6')
        self.assertIsNone(bad)
        self.assertEqual(self.wires(r, i, 'fluidsynth'), (['1,2', '5,6'], []))
        r, i, note, bad = fx_link.graph_edit(r, i, 'disconnect', 'src:fluidsynth', 'out:1,2')
        self.assertEqual(r['fluidsynth'], ['5,6'])
        self.assertEqual(self.routes['fluidsynth'], ['1,2'])             # le liste di partenza non cambiano
        self.assertIn('inesistente', self.edit('disconnect', 'src:fluidsynth', 'out:3,4')[3])

    def test_insert_takes_over_the_direct_cable_to_the_same_pair(self):
        r, i, note, bad = self.edit('connect', 'src:fluidsynth', 'fx:eq1')
        self.assertIsNone(bad)
        self.assertIn('passa dall', note)
        self.assertEqual(self.wires(r, i, 'fluidsynth'), ([], ['eq1']))
        r, i, note, bad = fx_link.graph_edit(r, i, 'disconnect', 'src:fluidsynth', 'fx:eq1')
        self.assertEqual((r['fluidsynth'], i[0]['sources']), ([], ['mug73']))   # tolto il cavo, non ricompare il diretto

    def test_insert_to_another_pair_keeps_the_direct(self):
        r, i, _n, bad = self.edit('connect', 'src:matape', 'fx:eq1')
        self.insts[1]['out'] = '1,2'
        r, i, _n, bad = fx_link.graph_edit({'matape': ['3,4']}, self.insts, 'connect', 'src:matape', 'fx:eq1')
        self.assertEqual(self.wires(r, i, 'matape'), (['3,4'], ['eq1']))

    def test_no_double_path_to_the_same_pair(self):
        self.assertIn('passando da eq1', self.edit('connect', 'src:mug73', 'out:1,2')[3] or self.edit('connect', 'src:mug73', 'out:1,2')[3])

    def test_moving_an_effect_output_moves_its_sources_too(self):
        r, i, _n, bad = self.edit('connect', 'fx:rev1', 'out:5,6')
        self.assertIsNone(bad)
        self.assertEqual(self.wires(r, i, 'mug73'), (['3,4'], ['eq1']))
        self.assertEqual(r['mug73'], ['3,4', '5,6'])
        self.assertEqual(r['fluidsynth'], ['1,2'])                       # chi non passa dagli effetti non cambia
        self.assertIn('giro', self.edit('connect', 'fx:rev1', 'fx:eq1')[3])
        self.assertIn('stereo', self.edit('connect', 'fx:rev1', 'out:3')[3])
        self.assertIn('sempre', self.edit('disconnect', 'fx:rev1', 'out:1,2')[3])

    def test_detaching_an_effect_from_the_next_one_skips_it(self):
        r, i, note, bad = self.edit('disconnect', 'fx:eq1', 'fx:rev1')
        self.assertIsNone(bad)
        self.assertEqual((i[0]['out'], i[1]['out']), ('1,2', '1,2'))   # esce dove usciva il riverbero, che resta li'
        self.assertIn('1-2', note)
        self.assertEqual(sorted(r['mug73']), ['1,2', '3,4'])
        self.assertEqual(self.wires(r, i, 'mug73'), (['3,4'], ['eq1']))
        self.assertIn('inesistente', self.edit('disconnect', 'fx:rev2', 'fx:rev1')[3])

    def test_sends(self):
        r, i, _n, bad = self.edit('connect', 'src:fluidsynth', 'fx:rev2', level=0.3)
        self.assertEqual((bad, i[2]['sends']), (None, {'fluidsynth': 0.3}))
        self.assertEqual(r, self.routes)
        r, i, _n, bad = fx_link.graph_edit(r, i, 'connect', 'src:organ', 'fx:rev2')
        self.assertEqual(i[2]['sends']['organ'], 0.5)
        r, i, _n, bad = fx_link.graph_edit(r, i, 'disconnect', 'src:fluidsynth', 'fx:rev2')
        self.assertEqual(i[2]['sends'], {'organ': 0.5})

    def test_bad_requests(self):
        for a in (('x', 'src:mug73', 'out:1,2'), ('connect', 'out:1,2', 'fx:eq1'), ('connect', 'src:nope', 'out:1,2'),
                  ('connect', 'src:mug73', 'src:organ'), ('connect', 'src:mug73', 'fx:eq9'), ('connect', 'src:mug73', 'out:2,3')):
            self.assertIsNotNone(self.edit(*a)[3], a)
        self.assertIsNotNone(self.edit('connect', 'src:organ', 'fx:rev2', level=2)[3])


if __name__ == '__main__':
    unittest.main()
