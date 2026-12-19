import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import epiano_link
import epiano_params
from unittest import mock
from test_persistence_app import _AppCase


class FakeRouter:
    def __init__(self):
        self.devices = {}

    def devices_list(self):
        return [dict(d, alias=a) for a, d in self.devices.items()]

    def set_device(self, alias, desc):              # come midi_router: aggiorna solo i campi passati
        self.devices[alias] = dict(self.devices.get(alias, {}), **desc)


class EpianoLinkTest(unittest.TestCase):
    def test_ensure_device_registers_once(self):
        r = FakeRouter()
        self.assertTrue(epiano_link.ensure_device(r))
        self.assertFalse(epiano_link.ensure_device(r))
        d = r.devices['epiano']['output']['descriptor']
        self.assertEqual(d, {'client': 'EPiano', 'port': 'EPiano'})

    def test_existing_alias_is_kept(self):
        r = FakeRouter()
        r.devices['epiano'] = {'label': 'mio', 'controls': ['7', '10']}
        self.assertFalse(epiano_link.ensure_device(r))
        self.assertEqual(r.devices['epiano'], {'label': 'mio', 'controls': ['7', '10']})

    def test_old_controls_are_realigned(self):
        # una versione precedente concedeva CC71-75 alle parti: si torna a volume e pan, il resto resta com'e'
        r = FakeRouter()
        r.devices['epiano'] = {'label': 'mio', 'controls': ['7', '71', '72', '73', '74', '75']}
        self.assertFalse(epiano_link.ensure_device(r))
        self.assertEqual(r.devices['epiano'], {'label': 'mio', 'controls': ['7', '10']})

    def test_controls_match_epianod(self):
        self.assertIn('7', epiano_link.EPIANO_DEVICE['controls'])
        self.assertEqual(epiano_link.EPIANO_DEVICE['controls'], ['7', '10'])


class EpianoParamsTest(unittest.TestCase):
    def test_defaults_are_the_default_preset(self):
        self.assertEqual(epiano_params.defaults(), epiano_params.preset('default')['values'])
        self.assertEqual(epiano_params.current_preset(epiano_params.defaults()), 'default')

    def test_presets_in_range_and_distinct(self):
        ids = [p['id'] for p in epiano_params.PRESETS]
        self.assertEqual(ids, ['default', 'bright', 'mellow', 'autopan', 'tremolo'])
        for p in epiano_params.PRESETS:
            self.assertEqual(set(p['values']), set(epiano_params.CONTROLS))
            self.assertTrue(all(0 <= v <= 127 for v in p['values'].values()))
        self.assertEqual(epiano_params.preset('bright')['values']['hardness'], 127)

    def test_ccs_unique_and_known_to_epianod(self):
        ccs = [c for c, _ in epiano_params.CONTROLS.values()]
        self.assertEqual(len(ccs), len(set(ccs)))
        self.assertEqual(sorted(ccs), [70, 71, 72, 73, 74, 75, 76, 77, 79])

    def test_validation(self):
        self.assertIsNone(epiano_params.check_changes({'decay': 0, 'drive': 127}))
        for bad in ({}, None, {'decay': 128}, {'decay': True}, {'volume': 5}, {'decay': 1.5}):
            self.assertIsNotNone(epiano_params.check_changes(bad), bad)
        self.assertEqual(epiano_params.normalize({'decay': 5, 'drive': 999, 'x': 1})['decay'], 5)
        self.assertEqual(epiano_params.normalize({'drive': 999})['drive'], 0)
        self.assertEqual(epiano_params.message('tremolo', 90), (71, 90))

    def test_state_update_returns_only_changes(self):
        s = epiano_link.EpianoState({'decay': 10})
        self.assertEqual(s.values()['decay'], 10)
        self.assertEqual(s.update({'decay': 10, 'drive': 5, 'bad': 1}), {'drive': 5})
        self.assertEqual(s.values()['drive'], 5)


class EpianoAppTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        a.epiano_state = epiano_link.EpianoState()
        self.sent = []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg.bytes())) or True)
        p.start()
        self.addCleanup(p.stop)

    def test_get_lists_values_and_presets(self):
        b = self.client.get('/api/epiano').get_json()
        self.assertEqual(b['values'], epiano_params.defaults())
        self.assertEqual([p['id'] for p in b['presets']][:2], ['default', 'bright'])
        self.assertEqual(b['preset'], 'default')

    def test_post_changes_sends_cc_on_channel_1_and_keeps_values(self):
        r = self.client.post('/api/epiano', json={'changes': {'drive': 100, 'tremolo': 90}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(sorted(self.sent), [('epiano', [0xB0, 71, 90]), ('epiano', [0xB0, 79, 100])])
        b = r.get_json()
        self.assertEqual((b['values']['drive'], b['preset']), (100, None))
        self.assertEqual(self.client.get('/api/epiano').get_json()['values']['tremolo'], 90)

    def test_post_preset_sends_all_nine(self):
        r = self.client.post('/api/epiano', json={'preset': 'bright'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(len(self.sent), 9)
        self.assertEqual(r.get_json()['preset'], 'bright')

    def test_bad_requests(self):
        for body in ({'changes': {'nope': 1}}, {'changes': {'decay': 200}}, {'preset': 'x'}, {}, {'changes': {}}):
            self.assertEqual(self.client.post('/api/epiano', json=body).status_code, 400, body)
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
