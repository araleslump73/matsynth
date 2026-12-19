import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import solina_link
import solina_params
from unittest import mock
from test_persistence_app import _AppCase


class FakeRouter:
    def __init__(self):
        self.devices = {}

    def devices_list(self):
        return [dict(d, alias=a) for a, d in self.devices.items()]

    def set_device(self, alias, desc):              # come midi_router: aggiorna solo i campi passati
        self.devices[alias] = dict(self.devices.get(alias, {}), **desc)


class SolinaLinkTest(unittest.TestCase):
    def test_ensure_device_registers_once(self):
        r = FakeRouter()
        self.assertTrue(solina_link.ensure_device(r))
        self.assertFalse(solina_link.ensure_device(r))
        d = r.devices['solina']['output']['descriptor']
        self.assertEqual(d, {'client': 'Solina', 'port': 'Solina'})

    def test_existing_alias_is_kept(self):
        r = FakeRouter()
        r.devices['solina'] = {'label': 'mio', 'controls': ['7', '10']}
        self.assertFalse(solina_link.ensure_device(r))
        self.assertEqual(r.devices['solina'], {'label': 'mio', 'controls': ['7', '10']})

    def test_old_controls_are_realigned(self):
        # una versione precedente concedeva CC71-75 alle parti: si torna a volume e pan, il resto resta com'e'
        r = FakeRouter()
        r.devices['solina'] = {'label': 'mio', 'controls': ['7', '71', '72', '73', '74', '75']}
        self.assertFalse(solina_link.ensure_device(r))
        self.assertEqual(r.devices['solina'], {'label': 'mio', 'controls': ['7', '10']})

    def test_controls_match_solinad(self):
        self.assertIn('7', solina_link.SOLINA_DEVICE['controls'])
        self.assertEqual(solina_link.SOLINA_DEVICE['controls'], ['7', '10'])


class SolinaParamsTest(unittest.TestCase):
    def test_defaults_are_the_default_preset(self):
        self.assertEqual(solina_params.defaults(), solina_params.preset('strings')['values'])
        self.assertEqual(solina_params.current_preset(solina_params.defaults()), 'strings')

    def test_presets_in_range_and_distinct(self):
        ids = [p['id'] for p in solina_params.PRESETS]
        self.assertEqual(ids, ['strings', 'violin', 'viola', 'cello', 'full'])
        for p in solina_params.PRESETS:
            self.assertEqual(set(p['values']), set(solina_params.CONTROLS))
            self.assertTrue(all(0 <= v <= 127 for v in p['values'].values()))
        self.assertEqual(solina_params.preset('violin')['values']['violin'], 127)

    def test_ccs_unique_and_known_to_solinad(self):
        ccs = [c for c, _ in solina_params.CONTROLS.values()]
        self.assertEqual(len(ccs), len(set(ccs)))
        self.assertEqual(sorted(ccs), [70, 71, 72, 73, 74, 75, 76, 77, 78])

    def test_validation(self):
        self.assertIsNone(solina_params.check_changes({'attack': 0, 'depth': 127}))
        for bad in ({}, None, {'attack': 128}, {'attack': True}, {'volume': 5}, {'attack': 1.5}):
            self.assertIsNotNone(solina_params.check_changes(bad), bad)
        self.assertEqual(solina_params.normalize({'attack': 5, 'depth': 999, 'x': 1})['attack'], 5)
        self.assertEqual(solina_params.normalize({'depth': 999})['depth'], 80)
        self.assertEqual(solina_params.message('viola', 90), (71, 90))

    def test_state_update_returns_only_changes(self):
        s = solina_link.SolinaState({'attack': 10})
        self.assertEqual(s.values()['attack'], 10)
        self.assertEqual(s.update({'attack': 10, 'depth': 5, 'bad': 1}), {'depth': 5})
        self.assertEqual(s.values()['depth'], 5)


class SolinaAppTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        a.solina_state = solina_link.SolinaState()
        self.sent = []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg.bytes())) or True)
        p.start()
        self.addCleanup(p.stop)

    def test_get_lists_values_and_presets(self):
        b = self.client.get('/api/solina').get_json()
        self.assertEqual(b['values'], solina_params.defaults())
        self.assertEqual([p['id'] for p in b['presets']][:2], ['strings', 'violin'])
        self.assertEqual(b['preset'], 'strings')

    def test_post_changes_sends_cc_on_channel_1_and_keeps_values(self):
        r = self.client.post('/api/solina', json={'changes': {'depth': 100, 'viola': 90}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(sorted(self.sent), [('solina', [0xB0, 71, 90]), ('solina', [0xB0, 78, 100])])
        b = r.get_json()
        self.assertEqual((b['values']['depth'], b['preset']), (100, None))
        self.assertEqual(self.client.get('/api/solina').get_json()['values']['viola'], 90)

    def test_post_preset_sends_all_nine(self):
        r = self.client.post('/api/solina', json={'preset': 'violin'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(len(self.sent), 9)
        self.assertEqual(r.get_json()['preset'], 'violin')

    def test_bad_requests(self):
        for body in ({'changes': {'nope': 1}}, {'changes': {'attack': 200}}, {'preset': 'x'}, {}, {'changes': {}}):
            self.assertEqual(self.client.post('/api/solina', json=body).status_code, 400, body)
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
