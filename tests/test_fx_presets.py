"""Preset degli effetti (fx_presets.py, /api/fx/presets) e nome delle istanze (fx_link `name`)."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

import helpers

import fx_link  # noqa: E402
import fx_presets  # noqa: E402


class PresetsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_fxp_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, 'fx_presets.json')

    def test_factory_presets_are_valid(self):
        for t in fx_presets.TYPES:
            for p in fx_presets.FACTORY[t]:
                self.assertEqual(fx_presets.clean_params(t, p['params']), p['params'], p['id'])

    def test_guitar_reverb_preset(self):
        g = next(p for p in fx_presets.FACTORY['rev'] if p['id'] == 'guitar')
        self.assertEqual(g['name'], 'Chitarra')
        self.assertLess(g['params']['decay'], 0.5)       # stanza, non sala: la chitarra resta definita

    def test_save_replace_delete_roundtrip(self):
        user, nxt = fx_presets.read_user(self.path)
        self.assertEqual((user, nxt), ({t: [] for t in fx_presets.TYPES}, 1))
        user, nxt, e, bad = fx_presets.save_user(user, nxt, 'eq', '  Mio   EQ ', {'low': 2, 'mid': -1.5, 'high': 0})
        self.assertIsNone(bad)
        self.assertEqual((e['name'], e['id']), ('Mio EQ', 1))
        user, nxt, e2, _ = fx_presets.save_user(user, nxt, 'eq', 'mio eq', {'low': 3, 'mid': 0, 'high': 0})
        self.assertEqual((e2['id'], len(user['eq']), nxt), (1, 1, 2))            # stesso nome = sostituito
        fx_presets.write_user(self.path, user, nxt)
        back, n2 = fx_presets.read_user(self.path)
        self.assertEqual((back, n2), (user, 2))
        self.assertEqual([p['id'] for p in fx_presets.listing(back)['eq']][-1], 'u:1')
        self.assertEqual(fx_presets.resolve('eq', 'u:1', back)['params']['low'], 3)
        self.assertEqual(fx_presets.resolve('rev', 'hall', back)['name'], 'Sala')
        self.assertIsNone(fx_presets.delete_user(back, 'u:9'))
        self.assertEqual(fx_presets.delete_user(back, 'u:1'), {t: [] for t in fx_presets.TYPES})

    def test_bad_input(self):
        user = {t: [] for t in fx_presets.TYPES}
        for t, name, params in (('x', 'a', {}), ('eq', ' ', {'low': 0, 'mid': 0, 'high': 0}), ('eq', 'a', {'low': 13, 'mid': 0, 'high': 0}),
                                ('rev', 'a', {'mix': 0.2}), ('eq', 'a', {'low': True, 'mid': 0, 'high': 0})):
            self.assertIsNotNone(fx_presets.save_user(user, 1, t, name, params)[3], (t, name, params))
        with open(self.path, 'w') as f:
            f.write('{rotto')
        self.assertEqual(fx_presets.read_user(self.path), ({t: [] for t in fx_presets.TYPES}, 1))


class NameTest(unittest.TestCase):
    def test_name_is_kept_cleaned_and_updatable(self):
        insts = fx_link.normalize([{'id': 'rev1', 'type': 'rev', 'name': '  Riv   piano  ' + 'x' * 40}, {'id': 'eq1', 'type': 'eq', 'name': 5}])
        self.assertEqual(insts[0]['name'], ('Riv piano ' + 'x' * 40)[:fx_link.MAX_NAME])
        self.assertEqual(insts[1]['name'], '')
        new, inst, bad = fx_link.update(insts, 'eq1', {'name': 'Voce'})
        self.assertEqual((bad, inst['name']), (None, 'Voce'))
        self.assertIsNotNone(fx_link.update(insts, 'eq1', {'name': 3})[2])
        self.assertEqual(fx_link.block(new)['instances'][1]['name'], 'Voce')


class PresetApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_fxpa_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.app._fx_live['list'] = None
        self.client = self.app.app.test_client()
        for target, name, repl in ((self.app.fx_link, 'send_params', lambda *a, **k: True),
                                   (self.app.jack_routes, 'fx_available', lambda *a, **k: True),
                                   (self.app.jack_routes, 'apply', lambda *a, **k: {})):
            p = mock.patch.object(target, name, repl)
            p.start()
            self.addCleanup(p.stop)

    def test_save_list_delete(self):
        b = self.client.get('/api/fx/presets').get_json()
        self.assertEqual([p['id'] for p in b['presets']['rev']][:2], ['room', 'plate'])
        self.client.post('/api/fx/eq1', json={'params': {'low': 5}})
        r = self.client.post('/api/fx/presets', json={'fx_id': 'eq1', 'name': 'Basso su'})
        self.assertEqual(r.status_code, 200)
        b = r.get_json()
        self.assertEqual(b['id'], 'u:1')
        self.assertEqual(b['presets']['eq'][-1]['params'], {'low': 5, 'mid': 0, 'high': 0})
        self.assertTrue(os.path.exists(self.app.FX_PRESETS_FILE))
        self.assertEqual(self.client.post('/api/fx/presets', json={'fx_id': 'eq9', 'name': 'x'}).status_code, 404)
        self.assertEqual(self.client.post('/api/fx/presets', json={'fx_id': 'eq1', 'name': ''}).status_code, 400)
        self.assertEqual(self.client.delete('/api/fx/presets/u:1').status_code, 200)
        self.assertEqual(self.client.delete('/api/fx/presets/u:1').status_code, 404)

    def test_rename_saves_without_rerouting(self):
        applied = []
        with mock.patch.object(self.app.jack_routes, 'apply', lambda *a, **k: applied.append(1) or {}):
            r = self.client.post('/api/fx/rev1', json={'name': 'Riv voce'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(applied, [])
        self.assertEqual(r.get_json()['instances'][1]['name'], 'Riv voce')


if __name__ == '__main__':
    unittest.main()
