"""fx_types.py e i pedali da chitarra dentro fx_link / fx_presets (nessuna rete, nessun JACK)."""
import os
import re
import unittest

import helpers  # noqa: F401  (sys.path verso home/matteo/matsynth_web)
import fx_link
import fx_presets
import fx_types

FXGRAPH_H = os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'mateq', 'fxgraph.h')


class TableTest(unittest.TestCase):
    def test_matches_fxgraph_h(self):
        """L'ordine, il numero di parametri e i send ammessi di FX_TYPES (C) e di fx_types.py devono coincidere."""
        with open(FXGRAPH_H, encoding='utf-8') as f:
            src = f.read()
        block = src[src.index('FX_TYPES[] = {'):src.index('#define FX_NTYPES')]
        rows = re.findall(r'\{ "(\w+)", (\d+), (\d+), (\d)', block)
        self.assertEqual([r[0] for r in rows], list(fx_types.ORDER))
        for name, npmin, npmax, send in rows:
            t = fx_types.FX_TYPES[name]
            self.assertEqual(bool(int(send)), t['send'], name)
            n = len(t['params']) or (3 if name == 'eq' else 5)
            self.assertEqual(int(npmax), n, name)
            self.assertLessEqual(int(npmin), n, name)

    def test_defaults_are_valid_and_unit(self):
        for t in fx_types.NEW_TYPES:
            d = fx_types.defaults(t)
            self.assertEqual(tuple(d), fx_types.keys(t))
            self.assertTrue(all(0 <= v <= 1 for v in d.values()), t)
            self.assertLessEqual(len(d), 8)

    def test_update_and_clean(self):
        self.assertEqual(fx_types.update('drive', {'gain': 0.7}), ({'gain': 0.7}, None))
        for bad in ({'gain': 2}, {'gain': -0.1}, {'gain': True}, {'gain': None}, {'pippo': 0.5}, {}, 5):
            self.assertIsNone(fx_types.update('drive', bad)[0], bad)
        c = fx_types.clean('delay', {'time': 0.5, 'feedback': 9, 'x': 1})
        self.assertEqual(c['time'], 0.5)
        self.assertEqual(c['feedback'], fx_types.defaults('delay')['feedback'])
        self.assertNotIn('x', c)

    def test_schema(self):
        sc = fx_types.schema()
        self.assertEqual(list(sc), list(fx_types.ORDER))
        self.assertEqual([p['key'] for p in sc['comp']['params']], ['thresh', 'ratio', 'attack', 'release', 'makeup'])


class FxLinkTest(unittest.TestCase):
    def test_add_each_type(self):
        for t in fx_types.NEW_TYPES:
            new, inst, bad = fx_link.add([], t)
            self.assertIsNone(bad, t)
            self.assertEqual(inst['id'], t + '1')
            self.assertEqual(inst['params'], fx_types.defaults(t))
            self.assertEqual(inst['mode'], 'insert')

    def test_send_only_for_send_types(self):
        for t in fx_types.ORDER:
            new, inst, bad = fx_link.add([], t, 'send')
            self.assertEqual(bad is None, fx_types.send_ok(t), t)
        self.assertEqual({t for t in fx_types.ORDER if fx_types.send_ok(t)}, {'rev', 'chorus', 'delay'})
        inst = fx_link.make('drive1', 'drive')
        self.assertIsNone(fx_link.update([inst], 'drive1', {'mode': 'send'})[0])
        self.assertEqual(fx_link._clean(dict(inst, mode='send'))['mode'], 'insert')

    def test_update_params_and_graph_text(self):
        inst = fx_link.make('delay1', 'delay')
        new, got, bad = fx_link.update([inst], 'delay1', {'params': {'time': 0.5, 'pingpong': 1}})
        self.assertIsNone(bad)
        self.assertEqual(fx_link.params_text(got), '0.5 0.35 0.6 0.3 1')
        self.assertIsNotNone(fx_link.update([inst], 'delay1', {'params': {'enabled': True}})[2])
        self.assertIsNotNone(fx_link.update([inst], 'delay1', {'params': {'time': 3}})[2])
        msg = fx_link.graph_message([got], with_params=True).decode()
        self.assertIn('S delay1 delay insert 1 -', msg)
        self.assertIn('P delay1 0.5 0.35 0.6 0.3 1', msg)

    def test_graph_message_chain(self):
        chain = [fx_link.make('comp1', 'comp', sources=['cguitar'], out='fx:drive1'),
                 fx_link.make('drive1', 'drive', out='fx:cab1'),
                 fx_link.make('cab1', 'cab', out='fx:chorus1'),
                 fx_link.make('chorus1', 'chorus', out='fx:delay1'),
                 fx_link.make('delay1', 'delay', out='1,2')]
        self.assertIsNone(fx_link.check(chain))
        lines = fx_link.graph_message(chain, with_params=True).decode().splitlines()
        self.assertEqual(lines[1], 'S comp1 comp insert 1 drive1')
        self.assertEqual(lines[-1], 'P delay1 0.3 0.35 0.6 0.3 0')
        plan = fx_link.source_plan('cguitar', ['1,2'], chain)
        self.assertEqual((plan['direct'], plan['inserts']), ([], ['comp1']))

    def test_ids_per_type(self):
        for t in fx_types.ORDER:
            self.assertTrue(fx_link._ID.match(t + '1'))
        self.assertIsNone(fx_link._ID.match('flanger1'))
        self.assertIsNone(fx_link._ID.match('drive0'))
        self.assertIsNone(fx_link._clean({'id': 'drive1', 'type': 'cab'}))

    def test_limits_per_type_and_budget(self):
        lst = []
        for _ in range(fx_types.max_of('drive')):
            lst, _i, bad = fx_link.add(lst, 'drive')
            self.assertIsNone(bad)
        self.assertIn('drive', fx_link.add(lst, 'drive')[2])
        # normalize scarta in silenzio quello che sfora
        raw = [fx_link.make('drive%d' % n, 'drive') for n in (1, 2, 3)]
        self.assertEqual(len(fx_link.normalize(raw)), fx_types.max_of('drive'))
        # budget: quattro riverberi + quattro EQ stanno ancora, un pedale pesante in piu' no
        heavy = [fx_link.make('rev%d' % n, 'rev') for n in (1, 2, 3, 4)] + [fx_link.make('eq%d' % n, 'eq') for n in (1, 2, 3, 4)]
        self.assertIsNone(fx_link.check(heavy))
        self.assertEqual(fx_link.normalize(heavy), heavy)
        full = [fx_link.make('rev%d' % n, 'rev') for n in (1, 2, 3, 4)] + [fx_link.make('drive1', 'drive'), fx_link.make('drive2', 'drive'),
                                                                        fx_link.make('cab1', 'cab'), fx_link.make('cab2', 'cab')]
        self.assertIn('rack pieno', fx_link.check(full))
        self.assertEqual(len(fx_link.normalize(full)), 7)          # il secondo cab non entra nel budget

    def test_guitar_chain_fits(self):
        chain = [fx_link.make(i, t) for i, t in (('comp1', 'comp'), ('drive1', 'drive'), ('cab1', 'cab'),
                                                 ('chorus1', 'chorus'), ('delay1', 'delay'), ('rev1', 'rev'))]
        self.assertIsNone(fx_link.check(chain))
        self.assertLess(fx_types.load(chain), fx_types.BUDGET)

    def test_block_roundtrip(self):
        lst = [fx_link.make('phaser1', 'phaser', params={'rate': 0.9}, sources=['cguitar'])]
        back = fx_link.normalize(fx_link.block(lst)['instances'])
        self.assertEqual(back, lst)


class MeterTest(unittest.TestCase):
    def test_parse_gr(self):
        self.assertEqual(fx_link.parse_gr(b'r comp1 -3.25\n'), ('comp1', -3.25))
        for bad in (b'', b'r comp1', b'r comp1 nan', b'r comp1 5', b'r comp1 -99', b'm 1 0 0 1', b'\xff'):
            self.assertIsNone(fx_link.parse_gr(bad), bad)

    def test_query_gr_rejects_bad_id(self):
        self.assertIsNone(fx_link.query_gr('../x'))
        self.assertIsNone(fx_link.query_gr(None))


class PresetsTest(unittest.TestCase):
    def test_every_factory_preset_is_complete(self):
        for t in fx_types.NEW_TYPES:
            self.assertGreaterEqual(len(fx_presets.FACTORY[t]), 3, t)
            ids = [p['id'] for p in fx_presets.FACTORY[t]]
            self.assertEqual(len(ids), len(set(ids)), t)
            for p in fx_presets.FACTORY[t]:
                self.assertEqual(fx_presets.clean_params(t, p['params']), p['params'], (t, p['id']))

    def test_save_user_preset_for_new_type(self):
        user = {t: [] for t in fx_presets.TYPES}
        user, nxt, entry, bad = fx_presets.save_user(user, 1, 'drive', 'Mio', fx_types.defaults('drive'))
        self.assertIsNone(bad)
        self.assertEqual(entry['params'], fx_types.defaults('drive'))
        self.assertIsNotNone(fx_presets.save_user(user, nxt, 'drive', 'X', {'gain': 1})[3])


if __name__ == '__main__':
    unittest.main()
