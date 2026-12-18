import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import amsynth_bank
import amsynth_link
import amsynth_params
from unittest import mock
from test_persistence_app import _AppCase

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'amsynth_mini.bank')


def _use_fixture_bank(case):
    amsynth_params.set_factory(amsynth_bank.read(FIXTURE))
    case.addCleanup(amsynth_params.set_factory, [])


class FakeRouter:
    def __init__(self):
        self.devices = {}

    def devices_list(self):
        return [dict(d, alias=a) for a, d in self.devices.items()]

    def set_device(self, alias, desc):              # come midi_router: aggiorna solo i campi passati
        self.devices[alias] = dict(self.devices.get(alias, {}), **desc)


class AmsynthLinkTest(unittest.TestCase):
    def test_ensure_device_registers_once(self):
        r = FakeRouter()
        self.assertTrue(amsynth_link.ensure_device(r))
        self.assertFalse(amsynth_link.ensure_device(r))
        d = r.devices['amsynth']['output']['descriptor']
        self.assertEqual(d, {'client': 'Amsynth', 'port': 'MIDI IN'})

    def test_existing_alias_is_kept(self):
        r = FakeRouter()
        r.devices['amsynth'] = {'label': 'mio', 'controls': ['7']}
        self.assertFalse(amsynth_link.ensure_device(r))
        self.assertEqual(r.devices['amsynth'], {'label': 'mio', 'controls': ['7']})

    def test_old_controls_are_realigned(self):
        # una versione precedente concedeva CC71-75 alle parti: si torna al solo volume, il resto resta com'e'
        r = FakeRouter()
        r.devices['amsynth'] = {'label': 'mio', 'controls': ['7', '71', '72', '73', '74', '75']}
        self.assertFalse(amsynth_link.ensure_device(r))
        self.assertEqual(r.devices['amsynth'], {'label': 'mio', 'controls': ['7']})

    def test_controls_are_volume_only(self):
        self.assertIn('7', amsynth_link.AMSYNTH_DEVICE['controls'])
        self.assertEqual(amsynth_link.AMSYNTH_DEVICE['controls'], ['7'])


class AmsynthParamsTest(unittest.TestCase):
    def setUp(self):
        _use_fixture_bank(self)

    def test_defaults_are_the_init_preset(self):
        self.assertEqual(amsynth_params.defaults(), amsynth_params.preset('init')['values'])
        self.assertEqual(amsynth_params.current_preset(amsynth_params.defaults()), 'init')

    def test_factory_presets_come_from_the_bank(self):
        self.assertEqual([p['id'] for p in amsynth_params.PRESETS], ['init', 'f0', 'f1'])
        self.assertEqual([p['name'] for p in amsynth_params.PRESETS], ['Init', 'Bass Test', 'Lead Test'])
        for p in amsynth_params.PRESETS:
            self.assertEqual(set(p['values']), set(amsynth_params.CONTROLS))
            self.assertTrue(all(0 <= v <= 127 for v in p['values'].values()))
        bass = amsynth_params.preset('f0')['values']
        self.assertEqual(bass['filter_cutoff'], 32)                       # raw 0 su -0.5..1.5
        self.assertEqual(bass['amp_sustain'], 64)                         # 0.5 su 0..1
        self.assertEqual(bass['osc2_range'], amsynth_params.position_cc('osc2_range', 2))     # -1 = terzo posto di 8
        self.assertEqual(bass['amp_decay'], amsynth_params.defaults()['amp_decay'])           # mancante: iniziale

    def test_ccs_unique_and_free(self):
        ccs = [c for c, _ in amsynth_params.CONTROLS.values()]
        self.assertEqual(len(ccs), len(set(ccs)))
        self.assertEqual(len(ccs), 36)
        for reserved in (0, 1, 6, 7, 10, 32, 38, 64, 98, 99, 100, 101, 120, 121, 123):
            self.assertNotIn(reserved, ccs)
        self.assertTrue(all(0 <= c <= 127 for c in ccs))

    def test_controllers_file_matches_controls(self):
        lines = amsynth_params.controllers_file().split('\n')
        self.assertEqual(len(lines), 129)                  # 128 righe + il ritorno a capo finale
        self.assertEqual(lines[7], 'master_vol')
        for name, (cc, _d) in amsynth_params.CONTROLS.items():
            self.assertEqual(lines[cc], name)
        self.assertEqual(sum(1 for x in lines[:128] if x != 'null'), 37)
        self.assertNotIn('reverb_wet', lines)               # il riverbero e' di matfx

    def test_choices_round_trip_through_cc(self):
        for name in amsynth_params.ORDER:
            n = amsynth_params.options(name)
            if n is None:
                continue
            for i in range(n):
                cc = amsynth_params.position_cc(name, i)
                self.assertEqual(amsynth_params.position_of(name, cc), i, name)
                lo = amsynth_params.SPECS[name][1]
                self.assertEqual(amsynth_params.to_raw(name, cc), lo + i, name)     # come lo arrotonda amsynth

    def test_validation(self):
        self.assertIsNone(amsynth_params.check_changes({'amp_attack': 0, 'filter_cutoff': 127}))
        for bad in ({}, None, {'amp_attack': 128}, {'amp_attack': True}, {'volume': 5}, {'amp_attack': 1.5}, {'attack': 1}):
            self.assertIsNotNone(amsynth_params.check_changes(bad), bad)
        self.assertEqual(amsynth_params.normalize({'amp_attack': 5, 'filter_cutoff': 999, 'x': 1})['amp_attack'], 5)
        self.assertEqual(amsynth_params.normalize({'filter_cutoff': 999})['filter_cutoff'], 127)
        cc, _d = amsynth_params.CONTROLS['filter_resonance']
        self.assertEqual(amsynth_params.message('filter_resonance', 90), (cc, 90))

    def test_state_update_returns_only_changes(self):
        s = amsynth_link.AmsynthState({'amp_attack': 10})
        self.assertEqual(s.values()['amp_attack'], 10)
        self.assertEqual(s.update({'amp_attack': 10, 'amp_decay': 5, 'bad': 1}), {'amp_decay': 5})
        self.assertEqual(s.values()['amp_decay'], 5)


class AmsynthAppTest(_AppCase):
    def setUp(self):
        super().setUp()
        _use_fixture_bank(self)
        a = self.app
        a.amsynth_state = amsynth_link.AmsynthState()
        self.sent = []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg.bytes())) or True)
        p.start()
        self.addCleanup(p.stop)

    def test_get_lists_values_and_presets(self):
        b = self.client.get('/api/amsynth').get_json()
        self.assertEqual(b['values'], amsynth_params.defaults())
        self.assertEqual([p['id'] for p in b['presets']][:3], ['init', 'f0', 'f1'])
        self.assertEqual(b['preset'], 'init')

    def test_post_changes_sends_cc_on_channel_1_and_keeps_values(self):
        r = self.client.post('/api/amsynth', json={'changes': {'filter_resonance': 100, 'amp_attack': 90}})
        self.assertEqual(r.status_code, 200, r.get_json())
        cc = amsynth_params.CONTROLS
        self.assertEqual(sorted(self.sent), sorted([('amsynth', [0xB0, cc['filter_resonance'][0], 100]),
                                                    ('amsynth', [0xB0, cc['amp_attack'][0], 90])]))
        b = r.get_json()
        self.assertEqual((b['values']['filter_resonance'], b['preset']), (100, None))
        self.assertEqual(self.client.get('/api/amsynth').get_json()['values']['amp_attack'], 90)

    def test_post_preset_sends_every_command(self):
        r = self.client.post('/api/amsynth', json={'preset': 'f1'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(len(self.sent), len(amsynth_params.ORDER))
        self.assertEqual(r.get_json()['preset'], 'f1')

    def test_bad_requests(self):
        for body in ({'changes': {'nope': 1}}, {'changes': {'amp_attack': 200}}, {'preset': 'x'}, {}, {'changes': {}}):
            self.assertEqual(self.client.post('/api/amsynth', json=body).status_code, 400, body)
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
