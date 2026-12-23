import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import mellotron_link
import mellotron_params
from unittest import mock
from test_persistence_app import _AppCase


class FakeRouter:
    def __init__(self):
        self.devices = {}

    def devices_list(self):
        return [dict(d, alias=a) for a, d in self.devices.items()]

    def set_device(self, alias, desc):              # come midi_router: aggiorna solo i campi passati
        self.devices[alias] = dict(self.devices.get(alias, {}), **desc)


class MellotronLinkTest(unittest.TestCase):
    def test_ensure_device_registers_once(self):
        r = FakeRouter()
        self.assertTrue(mellotron_link.ensure_device(r))
        self.assertFalse(mellotron_link.ensure_device(r))
        d = r.devices['mellotron']['output']['descriptor']
        self.assertEqual(d, {'client': 'Mellotron', 'port': 'Mellotron'})

    def test_existing_alias_is_kept(self):
        r = FakeRouter()
        r.devices['mellotron'] = {'label': 'mio', 'controls': ['7', '10']}
        self.assertFalse(mellotron_link.ensure_device(r))
        self.assertEqual(r.devices['mellotron'], {'label': 'mio', 'controls': ['7', '10']})

    def test_old_controls_are_realigned(self):
        # controlli concessi in piu' alle parti: si torna al solo volume, il resto resta com'e'
        r = FakeRouter()
        r.devices['mellotron'] = {'label': 'mio', 'controls': ['7', '10', '71']}
        self.assertFalse(mellotron_link.ensure_device(r))
        self.assertEqual(r.devices['mellotron'], {'label': 'mio', 'controls': ['7', '10']})

    def test_parts_get_only_volume(self):
        self.assertEqual(mellotron_link.MELLOTRON_DEVICE['controls'], ['7', '10'])


class MellotronParamsTest(unittest.TestCase):
    def test_defaults_are_the_default_preset(self):
        self.assertEqual(mellotron_params.defaults(), mellotron_params.preset('violins')['values'])
        self.assertEqual(mellotron_params.current_preset(mellotron_params.defaults()), 'violins')

    def test_presets_in_range_and_distinct(self):
        ids = [p['id'] for p in mellotron_params.PRESETS]
        self.assertEqual(ids, ['violins', 'flute', 'choir', 'stchoir', 'brass', 'worn'])
        for p in mellotron_params.PRESETS:
            self.assertEqual(tuple(p['values']), mellotron_params.ORDER)
            self.assertIsNone(mellotron_params.check_changes(p['values']))
        rows = [tuple(p['values'].values()) for p in mellotron_params.PRESETS]
        self.assertEqual(len(rows), len(set(rows)))
        self.assertEqual(mellotron_params.preset('brass')['values']['tape_a'], 5)

    def test_ccs_as_in_the_contract(self):
        self.assertEqual({k: v[0] for k, v in mellotron_params.CONTROLS.items()},
                         {'tape_a': 75, 'tape_b': 76, 'tape_c': 77, 'mix': 71, 'tone': 74, 'pitch': 70, 'attack': 73,
                          'release': 72, 'wow': 78, 'age': 79, 'click': 80, 'dyn': 81, 'loop': 82, 'half': 83,
                          'extend': 84})

    def test_tapes(self):
        self.assertEqual(len(mellotron_params.TAPES), 10)
        self.assertEqual(mellotron_params.TAPES[0], {'id': 'mk2_violins', 'name': '3 Violins MkII'})
        self.assertEqual(mellotron_params.TAPES[9]['id'], 'm300b_violin')
        self.assertIsNone(mellotron_params.check_changes({'tape_a': 9, 'tape_b': 0, 'mix': 127}))
        for name in mellotron_params.TAPE_CONTROLS:
            self.assertIsNotNone(mellotron_params.check_changes({name: 10}), name)

    def test_validation(self):
        self.assertIsNone(mellotron_params.check_changes({'attack': 0, 'age': 127}))
        for bad in ({}, None, {'attack': 128}, {'attack': True}, {'volume': 5}, {'attack': 1.5}):
            self.assertIsNotNone(mellotron_params.check_changes(bad), bad)
        self.assertEqual(mellotron_params.normalize({'attack': 5, 'age': 999, 'x': 1})['attack'], 5)
        self.assertEqual(mellotron_params.normalize({'tape_a': 50})['tape_a'], 0)
        self.assertEqual(mellotron_params.message('mix', 90), (71, 90))

    def test_state_update_returns_only_changes(self):
        s = mellotron_link.MellotronState({'attack': 10})
        self.assertEqual(s.values()['attack'], 10)
        self.assertEqual(s.update({'attack': 10, 'age': 5, 'bad': 1}), {'age': 5})
        self.assertEqual(s.values()['age'], 5)


class MellotronAppTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        a.mellotron_state = mellotron_link.MellotronState()
        self.sent = []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg.bytes())) or True)
        p.start()
        self.addCleanup(p.stop)

    def test_get_lists_values_presets_and_tapes(self):
        b = self.client.get('/api/mellotron').get_json()
        self.assertEqual(b['values'], mellotron_params.defaults())
        self.assertEqual([p['id'] for p in b['presets']][:2], ['violins', 'flute'])
        self.assertEqual(b['preset'], 'violins')
        self.assertEqual(b['tapes'], list(mellotron_params.TAPES))

    def test_post_changes_sends_cc_on_channel_1_and_keeps_values(self):
        r = self.client.post('/api/mellotron', json={'changes': {'age': 100, 'tape_a': 4}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(sorted(self.sent), [('mellotron', [0xB0, 75, 4]), ('mellotron', [0xB0, 79, 100])])
        b = r.get_json()
        self.assertEqual((b['values']['age'], b['preset']), (100, None))
        self.assertEqual(self.client.get('/api/mellotron').get_json()['values']['tape_a'], 4)

    def test_post_preset_sends_every_control(self):
        r = self.client.post('/api/mellotron', json={'preset': 'brass'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(len(self.sent), len(mellotron_params.ORDER))
        self.assertEqual(r.get_json()['preset'], 'brass')

    def test_bad_requests(self):
        for body in ({'changes': {'nope': 1}}, {'changes': {'attack': 200}}, {'changes': {'tape_a': 10}},
                     {'preset': 'x'}, {}, {'changes': {}}):
            self.assertEqual(self.client.post('/api/mellotron', json=body).status_code, 400, body)
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
