"""Chitarra classica (guitard): comandi, preset, allineamento con guitard.cpp, stato, preset tuoi e API."""
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import guitar_link
import guitar_params
import guitar_presets
import project_store as ps
from test_persistence_app import _AppCase

CPP = os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'guitar', 'guitard.cpp')
C = guitar_params.CLASSICAL


def _cpp():
    with open(CPP, encoding='utf-8') as f:
        return f.read()


def _cpp_table(tag):
    """Righe di numeri dopo il commento `// <tag>` di guitard.cpp, fino a `};`."""
    src = _cpp()
    body = src.split('// ' + tag, 1)[1]
    body = body.split('};', 1)[0]
    return [[int(x) for x in re.findall(r'\d+', row.split('//')[0])] for row in re.findall(r'\{([^{}]*)\}', body)]


class FakeRouter:
    def __init__(self):
        self.devices = {}

    def devices_list(self):
        return [dict(d, alias=a) for a, d in self.devices.items()]

    def set_device(self, alias, desc):
        self.devices[alias] = dict(self.devices.get(alias, {}), **desc)


class GuitarParamsTest(unittest.TestCase):
    def test_keys_are_valid_router_aliases(self):
        self.assertEqual(guitar_params.KEYS, ('cguitar',))
        for k in guitar_params.KEYS:
            self.assertRegex(k, r'^[a-z0-9][a-z0-9-]{0,31}$')

    def test_ccs_match_guitard(self):
        src = _cpp()
        m = re.search(r'kCcClassical\[\] = \{([^}]*)\}', src)
        self.assertEqual([int(x) for x in m.group(1).split(',')], [c for c, _ in C.CONTROLS.values()])
        self.assertNotIn('kElectric', src)

    def test_presets_match_guitard(self):
        rows = _cpp_table('GUITAR-PRESETS-CLASSICAL')
        self.assertEqual(rows, [[p['values'][k] for k in C.ORDER] for p in C.PRESETS])

    def test_defaults_are_the_first_preset(self):
        self.assertEqual(C.current_preset(C.defaults()), 'nylon')

    def test_presets_in_range_distinct(self):
        for model in (C,):
            ids = [p['id'] for p in model.PRESETS]
            self.assertEqual(len(ids), len(set(ids)))
            vals = [tuple(p['values'].values()) for p in model.PRESETS]
            self.assertEqual(len(vals), len(set(vals)))
            for p in model.PRESETS:
                self.assertTrue(all(0 <= v <= 127 for v in p['values'].values()))

    def test_ccs_unique_and_not_volume_or_modwheel(self):
        for model in (C,):
            ccs = [c for c, _ in model.CONTROLS.values()]
            self.assertEqual(len(ccs), len(set(ccs)))
            self.assertTrue(set(ccs).isdisjoint({1, 7, 64}))

    def test_validation(self):
        self.assertIsNone(C.check_changes({'body': 5, 'touch': 110}))
        for bad in ({}, None, {'body': 128}, {'body': True}, {'drive': 5}, {'body': 1.5}):
            self.assertIsNotNone(C.check_changes(bad), bad)
        self.assertEqual(C.normalize({'body': 5, 'decay': 999})['decay'], 64)
        self.assertEqual(C.message('touch', 20), (82, 20))

    def test_step_values_fall_in_the_right_band(self):
        # stesse fasce di guitard.cpp: strum <32/<64/<96, pickup e bend <43/<86
        self.assertEqual([v < 32 for v in guitar_params.STRUM_STEPS.values()], [True, False, False, False])
        bands = lambda v: 0 if v < 32 else 1 if v < 64 else 2 if v < 96 else 3
        self.assertEqual([bands(v) for v in guitar_params.STRUM_STEPS.values()], [0, 1, 2, 3])
        b3 = lambda v: 0 if v < 43 else 1 if v < 86 else 2
        self.assertEqual([b3(v) for v in guitar_params.TOUCH_STEPS.values()], [0, 1, 2])
        self.assertEqual([b3(v) for v in guitar_params.BEND_STEPS.values()], [0, 1, 2])


class GuitarStoreTest(unittest.TestCase):
    def test_validate_block_per_model(self):
        ps.validate_guitar('cguitar', {'body': 3, 'touch': 20})
        for bad in ({'drive': 3}, {}, {'decay': 300}, []):
            with self.assertRaises(ps.ContractError):
                ps.validate_guitar('cguitar', bad)
        self.assertIn('cguitar', ps.SCENE_OPTIONAL_KEYS)
        self.assertNotIn('eguitar', ps.SCENE_OPTIONAL_KEYS)


class GuitarLinkTest(unittest.TestCase):
    def test_ensure_device_registers_once(self):
        r = FakeRouter()
        self.assertTrue(guitar_link.ensure_device(r, 'cguitar'))
        self.assertFalse(guitar_link.ensure_device(r, 'cguitar'))
        self.assertEqual(r.devices['cguitar']['output']['descriptor'], {'client': 'Classica', 'port': 'Classica'})
        self.assertEqual(r.devices['cguitar']['controls'], ['7', '10'])

    def test_existing_alias_realigned(self):
        r = FakeRouter()
        r.devices['cguitar'] = {'label': 'mia', 'controls': ['7', '71']}
        self.assertFalse(guitar_link.ensure_device(r, 'cguitar'))
        self.assertEqual(r.devices['cguitar'], {'label': 'mia', 'controls': ['7', '10']})

    def test_state_update_returns_only_changes(self):
        s = guitar_link.GuitarState('cguitar', {'body': 10, 'drive': 3})
        self.assertEqual(s.values()['body'], 10)
        self.assertNotIn('drive', s.values())
        self.assertEqual(s.update({'body': 10, 'touch': 5, 'bad': 1}), {'touch': 5})


class GuitarPresetsTest(unittest.TestCase):
    def test_save_replace_delete_and_resolve(self):
        items, nxt, e1, bad = guitar_presets.save_user(C, [], 1, '  Mio   suono ', C.defaults())
        self.assertIsNone(bad)
        self.assertEqual((e1['name'], nxt), ('Mio suono', 2))
        items, nxt, e2, _ = guitar_presets.save_user(C, items, nxt, 'MIO SUONO', dict(C.defaults(), body=1))
        self.assertEqual((len(items), e2['id'], nxt), (1, 1, 2))
        self.assertEqual(guitar_presets.current(C, dict(C.defaults(), body=1), items), 'u:1')
        self.assertEqual(guitar_presets.resolve(C, 'u:1', items)['values']['body'], 1)
        self.assertEqual(guitar_presets.resolve(C, 'flamenco', items)['name'], 'Flamenco')
        self.assertIsNone(guitar_presets.delete_user(items, 'u:9'))
        self.assertEqual(guitar_presets.delete_user(items, 'u:1'), [])

    def test_file_round_trip_and_old_electric_file_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'p.json')
            items, nxt, _e, _b = guitar_presets.save_user(C, [], 1, 'Mia', C.defaults())
            guitar_presets.write_user(C, path, items, nxt)
            self.assertEqual(guitar_presets.read_user(C, path)[0][0]['name'], 'Mia')
            with open(path, 'w') as f:
                f.write('{"format": "matsynth-guitar-presets", "model": "eguitar", "presets": []}')
            self.assertEqual(guitar_presets.read_user(C, path), ([], 1))


class GuitarAppTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        for k in guitar_params.KEYS:
            a.guitar_state[k] = guitar_link.GuitarState(k)
        self.sent = []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg.bytes())) or True)
        p.start()
        self.addCleanup(p.stop)

    def test_get_lists_values_and_presets(self):
        b = self.client.get('/api/cguitar').get_json()
        self.assertEqual(b['values'], C.defaults())
        self.assertEqual([p['id'] for p in b['presets']][:2], ['nylon', 'dark'])
        self.assertEqual(b['preset'], 'nylon')
        self.assertEqual(self.client.get('/api/eguitar').status_code, 404)

    def test_post_changes_goes_to_guitard(self):
        r = self.client.post('/api/cguitar', json={'changes': {'touch': 110}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.sent, [('cguitar', [0xB0, 82, 110])])
        self.assertEqual(r.get_json()['preset'], None)

    def test_post_preset_and_user_presets(self):
        r = self.client.post('/api/cguitar', json={'preset': 'flamenco'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(len(self.sent), len(C.ORDER))
        r = self.client.post('/api/cguitar/presets', json={'name': 'Mia'})
        self.assertEqual(r.get_json()['id'], 'u:1')
        self.assertEqual(self.client.get('/api/cguitar').get_json()['presets'][-1]['user'], True)
        self.assertEqual(self.client.delete('/api/cguitar/presets/u:1').status_code, 200)

    def test_classical_on_one_track_only(self):
        a = self.app
        a.daw.track_active[0] = a.daw.track_active[1] = True
        a.router.set_device('cguitar', guitar_link.device('cguitar'))
        dest = {'destination': {'kind': 'external', 'device_alias': 'cguitar', 'channel': 0}}
        self.assertEqual(self.client.patch('/api/parts/0', json=dest).status_code, 200)
        r = self.client.patch('/api/parts/1', json=dest)
        self.assertEqual(r.status_code, 409, r.get_json())
        self.assertEqual(r.get_json()['error']['code'], 'GUITAR_BUSY')
        self.assertEqual(r.get_json()['error']['details']['track'], 0)
        a.daw.track_active[0] = False                     # traccia spenta: la Classica e' libera
        self.assertEqual(self.client.patch('/api/parts/1', json=dest).status_code, 200)

    def test_bad_requests(self):
        for body in ({'changes': {'nope': 1}}, {'changes': {'body': 200}}, {'preset': 'x'}, {}, {'changes': {}},
                     {'changes': {'drive': 3}}):
            self.assertEqual(self.client.post('/api/cguitar', json=body).status_code, 400, body)
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
