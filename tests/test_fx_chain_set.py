"""Vista Catene: fx_link.chain_view / drawer / edit_chain, catene tue (fx_presets) e rotte /api/fx/chain/<src>, /api/fx/chains."""
import json
import shutil
import tempfile
import unittest
from unittest import mock

import helpers

import fx_link  # noqa: E402
import fx_presets  # noqa: E402


def ins(id_, sources=(), out='1,2', on=True):
    return fx_link.make(id_, id_.rstrip('0123456789'), 'insert', on, sources=sources, out=out)


def guitar_rack():
    """comp1 > drive1 > cab1 > eq1 (eq1 condiviso con fluidsynth), delay1 nel cassetto, rev1 in send."""
    return [ins('comp1', ['cguitar'], 'fx:drive1'), ins('drive1', out='fx:cab1'), ins('cab1', out='fx:eq1'),
            ins('eq1', ['fluidsynth'], '1,2'), ins('delay1'),
            fx_link.make('rev1', 'rev', 'send', True, sends={'cguitar': 0.3})]


ROUTES = {'cguitar': ['1,2'], 'fluidsynth': ['1,2'], 'mug73': []}


def by(insts):
    return {i['id']: i for i in insts}


class ViewTest(unittest.TestCase):
    def test_private_and_shared_parts(self):
        v = fx_link.chain_view(guitar_rack(), 'cguitar')
        self.assertEqual((v['entry'], v['private'], v['shared'], v['extra'], v['pair']),
                         ('comp1', ['comp1', 'drive1', 'cab1'], ['eq1'], [], '1,2'))
        v = fx_link.chain_view(guitar_rack(), 'fluidsynth')
        self.assertEqual((v['private'], v['shared']), ([], ['eq1']))
        self.assertIsNone(fx_link.chain_view(guitar_rack(), 'dx7')['entry'])

    def test_drawer_has_only_unreached_inserts(self):
        self.assertEqual(fx_link.drawer(guitar_rack()), ['delay1'])


class EditTest(unittest.TestCase):
    def edit(self, order, **kw):
        insts, routes, added, bad = fx_link.edit_chain(guitar_rack(), ROUTES, 'cguitar', order, **kw)
        self.assertIsNone(bad)
        return by(insts), routes, added

    def test_reorder(self):
        b, routes, _ = self.edit(['drive1', 'comp1', 'cab1'])
        self.assertEqual((b['drive1']['sources'], b['comp1']['sources']), (['cguitar'], []))
        self.assertEqual((b['drive1']['out'], b['comp1']['out'], b['cab1']['out']), ('fx:comp1', 'fx:cab1', 'fx:eq1'))
        self.assertEqual(routes['cguitar'], ['1,2'])
        self.assertEqual(b['eq1']['sources'], ['fluidsynth'])            # il condiviso non cambia

    def test_insert_new_in_the_middle(self):
        b, _r, added = self.edit(['comp1', 'drive1', 'cab1'], insert={'type': 'phaser', 'at': 2})
        self.assertEqual(added, 'phaser1')
        self.assertEqual((b['drive1']['out'], b['phaser1']['out']), ('fx:phaser1', 'fx:cab1'))

    def test_take_from_drawer_and_send_one_back(self):
        b, _r, _a = self.edit(['comp1', 'delay1'])
        self.assertEqual((b['comp1']['out'], b['delay1']['out']), ('fx:delay1', 'fx:eq1'))
        self.assertEqual(fx_link.drawer(list(b.values())), ['drive1', 'cab1'])
        self.assertNotIn('cguitar', b['drive1']['sources'])

    def test_empty_chain_enters_the_shared_tail(self):
        b, routes, _ = self.edit([])
        self.assertEqual(b['eq1']['sources'], ['fluidsynth', 'cguitar'])
        self.assertEqual(routes['cguitar'], ['1,2'])

    def test_out_only_without_shared_tail(self):
        _i, _r, _a, bad = fx_link.edit_chain(guitar_rack(), ROUTES, 'cguitar', ['comp1'], out='3,4')
        self.assertIn('condiviso', bad)
        rack = [ins('comp1', ['dx7'], '1,2'), ins('drive1')]
        insts, routes, _a, bad = fx_link.edit_chain(rack, {'dx7': ['1,2', '5,6']}, 'dx7', ['comp1', 'drive1'], out='3,4')
        self.assertIsNone(bad)
        self.assertEqual(by(insts)['drive1']['out'], '3,4')
        self.assertEqual(sorted(routes['dx7']), ['3,4', '5,6'])          # la diretta su 5-6 resta

    def test_first_pedal_takes_over_the_direct_pair(self):
        insts, routes, added, bad = fx_link.edit_chain([], {'dx7': ['1,2']}, 'dx7', [], insert={'type': 'chorus', 'at': 0})
        self.assertIsNone(bad)
        self.assertEqual((by(insts)[added]['sources'], by(insts)[added]['out'], routes['dx7']), (['dx7'], '1,2', ['1,2']))
        insts, routes, _a, bad = fx_link.edit_chain(insts, routes, 'dx7', [])
        self.assertIsNone(bad)
        self.assertEqual((by(insts)[added]['sources'], routes['dx7']), ([], ['1,2']))     # di nuovo dritta

    def test_refusals(self):
        for order, msg in ((['eq1'], 'non si puo'), (['rev1'], 'non si puo'), (['nope'], 'non si puo'),
                           (['comp1', 'comp1'], 'doppioni'), ('comp1', 'doppioni')):
            self.assertIn(msg, fx_link.edit_chain(guitar_rack(), ROUTES, 'cguitar', order)[3])
        self.assertIn('sorgente', fx_link.edit_chain(guitar_rack(), ROUTES, 'boh', [])[3])
        self.assertIn('insert.at', fx_link.edit_chain(guitar_rack(), ROUTES, 'cguitar', [], insert={'type': 'comp', 'at': 3})[3])
        two = guitar_rack() + [ins('trem1', ['cguitar'], '3,4')]
        self.assertIn('Patchbay', fx_link.edit_chain(two, ROUTES, 'cguitar', [])[3])


class UserChainsTest(unittest.TestCase):
    def test_save_replace_delete_listing(self):
        links = [{'type': 'comp', 'on': True, 'params': {}}, {'type': 'delay', 'on': False, 'params': {}}]
        self.assertIsNone(fx_presets.clean_links(links))                 # parametri incompleti
        links = [{'type': t, 'on': t == 'comp', 'params': fx_link.default_params(t)} for t in ('comp', 'delay')]
        items, nxt, e, bad = fx_presets.save_chain([], 1, ' Mio  clean ', links)
        self.assertIsNone(bad)
        self.assertEqual((e['name'], nxt), ('Mio clean', 2))
        items, nxt, e2, _ = fx_presets.save_chain(items, nxt, 'mio CLEAN', links[:1])
        self.assertEqual((len(items), e2['id'], nxt), (1, 1, 2))
        lst = fx_presets.chains_listing(items)
        self.assertEqual(lst[-1], {'id': 'c:1', 'name': 'mio CLEAN', 'types': ['comp'], 'on': ['comp'], 'user': True})
        self.assertFalse(lst[0]['user'])
        self.assertEqual(fx_presets.delete_chain(items, 'c:1'), [])
        self.assertIsNone(fx_presets.delete_chain(items, 'c:9'))
        self.assertIsNotNone(fx_presets.save_chain([], 1, 'x', [])[3])
        self.assertIsNotNone(fx_presets.save_chain([], 1, 'x', [{'type': 'rev', 'params': fx_link.default_params('rev')}])[3])


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_chain_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.app._fx_live['list'] = None
        self.client = self.app.app.test_client()
        self.applied = []
        for target, name, repl in ((self.app.fx_link, 'send_params', lambda *a, **k: True),
                                   (self.app.fx_link, 'send_level', lambda *a, **k: True),
                                   (self.app.jack_routes, 'fx_available', lambda *a, **k: True),
                                   (self.app.jack_routes, 'apply', lambda r, **kw: self.applied.append(r) or {})):
            p = mock.patch.object(target, name, repl)
            p.start()
            self.addCleanup(p.stop)
        with open(self.app.STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump({'cguitar': True, 'audio_routes': {'cguitar': ['1,2']},
                       'fx': fx_link.block([ins('comp1', ['cguitar'], 'fx:drive1'), ins('drive1')])}, f)

    def test_edit_insert_save_and_load(self):
        r = self.client.post('/api/fx/chain/cguitar', json={'order': ['drive1', 'comp1'], 'insert': {'type': 'cab', 'at': 2}})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual(body['added'], 'cab1')
        b = by(body['fx']['instances'])
        self.assertEqual((b['drive1']['sources'], b['drive1']['out'], b['comp1']['out'], b['cab1']['out']),
                         (['cguitar'], 'fx:comp1', 'fx:cab1', '1,2'))
        self.assertEqual(body['routes']['cguitar'], ['1,2'])
        self.assertEqual(len(self.applied), 1)                           # un solo invio
        self.assertEqual(self.client.post('/api/fx/chain/cguitar', json={'order': ['zzz']}).status_code, 400)
        self.assertEqual(self.client.post('/api/fx/chain/cguitar', json=[]).status_code, 400)

        r = self.client.post('/api/fx/chains', json={'src': 'cguitar', 'name': 'Mia'})
        self.assertEqual(r.status_code, 200, r.get_json())
        mine = r.get_json()['chains'][-1]
        self.assertEqual((mine['id'], mine['types']), ('c:1', ['drive', 'comp', 'cab']))
        self.assertEqual(self.client.post('/api/fx/chains', json={'src': 'dx7', 'name': 'Vuota'}).status_code, 400)
        self.assertEqual(self.client.get('/api/fx/chains').get_json()['chains'][-1]['id'], 'c:1')

        r = self.client.post('/api/fx/chain', json={'chain': 'c:1', 'src': 'cguitar'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()['added'], ['drive2', 'comp2', 'cab2'])
        self.assertEqual(self.client.post('/api/fx/chain', json={'chain': 'c:7'}).status_code, 404)
        self.assertEqual(self.client.delete('/api/fx/chains/c:1').get_json()['chains'][-1]['user'], False)
        self.assertEqual(self.client.delete('/api/fx/chains/c:1').status_code, 404)

    def test_copy_chain_from_another_source(self):
        r = self.client.post('/api/fx/chain', json={'copy_from': 'cguitar', 'src': 'dx7'})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual(body['added'], ['comp2', 'drive2'])
        b = by(body['fx']['instances'])
        self.assertEqual([b[i]['type'] for i in body['added']], ['comp', 'drive'])
        self.assertEqual(b['comp2']['params'], b['comp1']['params'])
        self.assertEqual(b['comp2']['sources'], ['dx7'])
        self.assertEqual(b['comp2']['out'], 'fx:drive2')
        # la sorgente copiata resta com'era
        self.assertEqual((b['comp1']['sources'], b['comp1']['out'], b['drive1']['out']), (['cguitar'], 'fx:drive1', '1,2'))
        self.assertEqual(len(self.applied), 1)

    def test_copy_chain_refusals(self):
        self.assertEqual(self.client.post('/api/fx/chain', json={'copy_from': 'dx7', 'src': 'cguitar'}).status_code, 400)
        self.assertEqual(self.client.post('/api/fx/chain', json={'copy_from': 'zzz', 'src': 'cguitar'}).status_code, 400)


class TrackChainTest(unittest.TestCase):
    """Catena di una sola traccia audio: sorgente virtuale `matape_t<id>` (uscita diretta di matape)."""
    ROUTES = {'matape': ['3,4'], 'cguitar': ['1,2']}

    def test_chain_view_and_drawer_see_track_sources(self):
        rack = [ins('comp1', ['matape_t1'], 'fx:eq1'), ins('eq1', ['matape_t2'], '3,4'), ins('delay1')]
        v = fx_link.chain_view(rack, 'matape_t1')
        self.assertEqual((v['private'], v['shared'], v['pair']), (['comp1'], ['eq1'], '3,4'))     # eq1 e' anche della traccia 2
        self.assertEqual(fx_link.drawer(rack), ['delay1'])
        self.assertEqual(fx_link.separate_tracks(rack), [1, 2])

    def test_edit_chain_of_a_track_never_saves_a_route_for_it(self):
        insts, routes, added, bad = fx_link.edit_chain([], self.ROUTES, 'matape_t0', [], insert={'type': 'comp', 'at': 0})
        self.assertIsNone(bad)
        self.assertEqual((added, insts[0]['sources'], insts[0]['out']), ('comp1', ['matape_t0'], '3,4'))   # esce dove esce matape
        self.assertEqual(sorted(routes), ['cguitar', 'matape'])
        self.assertEqual(routes['matape'], ['3,4'])
        insts, routes, _a, bad = fx_link.edit_chain(insts, self.ROUTES, 'matape_t0', [])                  # tolta: torna nel mix
        self.assertIsNone(bad)
        self.assertEqual(fx_link.separate_tracks(insts), [])
        self.assertIsNotNone(fx_link.edit_chain([], self.ROUTES, 'matape_t9', [])[3])

    def test_track_plan_goes_only_through_its_chain(self):
        rack = [ins('comp1', ['matape_t0'], '3,4')]
        self.assertEqual(fx_link.track_plan('matape_t0', ['3,4'], rack), {'direct': [], 'inserts': ['comp1'], 'sends': []})
        self.assertEqual(fx_link.track_plan('matape_t0', ['3,4'], [ins('comp1', ['matape_t0'], '1,2')])['direct'], [])
        off = [ins('comp1', ['matape_t0'], '1,2', on=False)]
        self.assertEqual(fx_link.track_plan('matape_t0', ['3,4'], off), {'direct': ['3,4'], 'inserts': [], 'sends': []})  # spento: dritta
        self.assertEqual(fx_link.track_plan('matape_t5', ['3,4'], rack)['direct'], ['3,4'])

    def test_sources_validation_and_prune(self):
        self.assertEqual(fx_link.make('eq1', 'eq', sources=['matape_t3', 'matape', 'matape_t9'])['sources'], ['matape', 'matape_t3'])
        rack = [ins('comp1', ['matape_t0', 'matape_t4'], '1,2')]
        self.assertIs(fx_link.prune_tracks(rack, [0, 4]), rack)
        self.assertEqual(fx_link.prune_tracks(rack, [4])[0]['sources'], ['matape_t4'])
        new, _i, bad = fx_link.update(rack, 'comp1', {'sources': ['matape_t2']})
        self.assertIsNone(bad)
        self.assertEqual(new[0]['sources'], ['matape_t2'])
        self.assertIsNotNone(fx_link.update(rack, 'comp1', {'sources': ['matape_t8']})[2])

    def test_graph_edit_connect_track_to_effect(self):
        rack = [ins('eq1', [], '3,4')]
        routes, insts, note, bad = fx_link.graph_edit(self.ROUTES, rack, 'connect', 'src:matape_t2', 'fx:eq1')
        self.assertIsNone(bad)
        self.assertEqual(insts[0]['sources'], ['matape_t2'])
        self.assertNotIn('matape_t2', routes)


if __name__ == '__main__':
    unittest.main()
