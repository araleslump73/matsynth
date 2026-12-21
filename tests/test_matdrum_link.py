import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import matdrum_link
import matdrum_params
from unittest import mock
from test_persistence_app import _AppCase


class FakeRouter:
    def __init__(self):
        self.devices = {}

    def devices_list(self):
        return [dict(d, alias=a) for a, d in self.devices.items()]

    def set_device(self, alias, desc):              # come midi_router: aggiorna solo i campi passati
        self.devices[alias] = dict(self.devices.get(alias, {}), **desc)


class MatdrumLinkTest(unittest.TestCase):
    def test_ensure_device_registers_once(self):
        r = FakeRouter()
        self.assertTrue(matdrum_link.ensure_device(r))
        self.assertFalse(matdrum_link.ensure_device(r))
        d = r.devices['matdrum']['output']['descriptor']
        self.assertEqual(d, {'client': 'Matdrum', 'port': 'Matdrum'})

    def test_existing_alias_is_kept(self):
        r = FakeRouter()
        r.devices['matdrum'] = {'label': 'mio', 'controls': ['7']}
        self.assertFalse(matdrum_link.ensure_device(r))
        self.assertEqual(r.devices['matdrum'], {'label': 'mio', 'controls': ['7']})

    def test_old_controls_are_realigned(self):
        # una versione precedente concedeva CC71-75 alle parti: si torna al solo volume, il resto resta com'e'
        r = FakeRouter()
        r.devices['matdrum'] = {'label': 'mio', 'controls': ['7', '71', '72', '73', '74', '75']}
        self.assertFalse(matdrum_link.ensure_device(r))
        self.assertEqual(r.devices['matdrum'], {'label': 'mio', 'controls': ['7']})

    def test_controls_match_matdrumd(self):
        self.assertIn('7', matdrum_link.MATDRUM_DEVICE['controls'])
        self.assertEqual(matdrum_link.MATDRUM_DEVICE['controls'], ['7'])


class MatdrumParamsTest(unittest.TestCase):
    def test_defaults_are_neutral_and_complete(self):
        d = matdrum_params.defaults()
        self.assertEqual(list(d['pieces']), ['kick', 'snare', 'hihat', 'toms', 'cymbals', 'perc'])
        self.assertEqual((d['kit'], d['mode']), (0, 'live'))
        for node in d['pieces'].values():
            for stage, (_idx, n) in matdrum_params.STAGES.items():
                self.assertFalse(node[stage]['on'])
                self.assertEqual(len(node[stage]['p']), n)
                self.assertTrue(all(0 <= v <= 1 for v in node[stage]['p']))
            self.assertEqual((node['pan'], node['send'], node['tune'], node['mute'], node['solo']), (0.5, 0, 0.5, False, False))
            self.assertAlmostEqual(matdrum_params.vol_db(node['vol']), 0.0, places=2)
        self.assertEqual(list(d['bus']), ['comp'])
        self.assertEqual(matdrum_params.normalize(d), d)

    def test_factory_presets(self):
        ids = [p['id'] for p in matdrum_params.PRESETS]
        self.assertEqual(ids, ['naturale', 'rock', 'jazz', 'pop_secco', 'parallela_ny'])
        for p in matdrum_params.PRESETS:
            self.assertEqual(set(p['values']), {'pieces', 'bus'})
            self.assertIsNone(matdrum_params.check_changes(matdrum_params.preset_changes(p['values'])), p['id'])
        self.assertEqual(matdrum_params.PRESETS[0]['values'], matdrum_params.snapshot(matdrum_params.defaults()))
        self.assertEqual(matdrum_params.current_preset(matdrum_params.defaults()), 'naturale')
        self.assertTrue(matdrum_params.preset('rock')['values']['pieces']['snare']['eq']['on'])
        self.assertNotEqual(matdrum_params.preset('rock')['values'], matdrum_params.preset('jazz')['values'])

    def test_validation(self):
        ok = {'kit': 2, 'mode': 'static', 'pieces': {'kick': {'vol': 0.5, 'mute': True, 'eq': {'on': True, 'p': [0.5] * 18}}},
              'bus': {'comp': {'on': True}}}
        self.assertIsNone(matdrum_params.check_changes(ok))
        for bad in ({}, None, {'kit': -1}, {'kit': True}, {'mode': 'x'}, {'x': 1}, {'pieces': {'bongo': {}}},
                    {'pieces': {'kick': {'vol': 2}}}, {'pieces': {'kick': {'mute': 1}}},
                    {'pieces': {'kick': {'eq': {'p': [0.5] * 17}}}}, {'pieces': {'kick': {'gate': {'on': 1}}}},
                    {'pieces': {'kick': {'zzz': 1}}}, {'bus': {'eq': {'on': True}}}, {'bus': {'vol': 1}},
                    {'pieces': {'kick': {'tune': float('nan')}}}):
            self.assertIsNotNone(matdrum_params.check_changes(bad), bad)
        n = matdrum_params.normalize({'kit': 3, 'pieces': {'snare': {'vol': 7, 'pan': 0.2}}, 'junk': 1})
        self.assertEqual((n['kit'], n['pieces']['snare']['pan'], n['pieces']['snare']['vol']),
                         (3, 0.2, matdrum_params.defaults()['pieces']['snare']['vol']))

    def test_diff_and_live_static_mirror(self):
        s = matdrum_link.MatdrumState({'kit': 1})
        self.assertEqual(s.values()['kit'], 1)
        self.assertEqual(s.update({'kit': 1, 'pieces': {'kick': {'pan': 0.5, 'send': 0.3}}}),
                         {'pieces': {'kick': {'send': 0.3}}})
        self.assertEqual(s.update({'mode': 'static'}), {'mode': 'static'})
        # il compressore e il mixer non toccano i campioni: la modalita' resta
        s.update({'pieces': {'kick': {'comp': {'on': True}, 'vol': 0.5}}})
        self.assertEqual(s.values()['mode'], 'static')
        # EQ o intonazione: il daemon torna in Live e il server lo rispecchia
        self.assertEqual(s.update({'pieces': {'snare': {'tune': 0.6}}}), {'pieces': {'snare': {'tune': 0.6}}, 'mode': 'live'})
        self.assertEqual(s.values()['mode'], 'live')
        # Statica insieme all'EQ: la modalita' viene per ultima, si riapplica
        s.update({'mode': 'static'})
        d = s.update({'mode': 'static', 'pieces': {'snare': {'eq': {'on': True}}}})
        self.assertEqual((d['mode'], s.values()['mode']), ('static', 'static'))
        self.assertEqual(s.plan({'pieces': {'snare': {'tune': 0.6}}}), {})
        self.assertEqual(s.values()['pieces']['snare']['tune'], 0.6)

    def test_scene_block_replaces_everything(self):
        s = matdrum_link.MatdrumState()
        block = matdrum_params.normalize({'kit': 2, 'mode': 'static', 'pieces': {'kick': {'vol': 0.4}}})
        s.update(block)
        self.assertEqual(s.values(), block)

    def test_preset_keeps_kit_and_mode(self):
        # bug 12-19: un preset (tutti i pezzi, senza kit) riportava il kit a 0 nello stato ma non nel daemon
        s = matdrum_link.MatdrumState()
        s.update({'kit': 2})
        changes = matdrum_params.preset_changes(matdrum_params.preset('jazz')['values'])
        self.assertNotIn('kit', s.plan(changes))
        s.update(changes)
        self.assertEqual(s.values()['kit'], 2)
        self.assertEqual(s.values()['mode'], 'live')


class MatdrumMessagesTest(unittest.TestCase):
    def test_v14(self):
        self.assertEqual(matdrum_link.v14(0), (0, 0))
        self.assertEqual(matdrum_link.v14(1), (127, 127))
        self.assertEqual(matdrum_link.v14(0.5), (64, 0))
        self.assertEqual(matdrum_link.v14(7), (127, 127))

    def test_minimal_change_messages(self):
        sx = lambda *a: ('sysex', [0x7D, 0x4D, 0x44, *a])
        self.assertEqual(matdrum_link.messages({'pieces': {'snare': {'mute': True, 'tune': 0.5}}}),
                         [sx(3, 1, 5, 64, 0), sx(3, 1, 3, 127, 127)])
        self.assertEqual(matdrum_link.messages({'kit': 3, 'mode': 'static'}), [('program', 3), sx(4, 1)])
        self.assertEqual(matdrum_link.messages({'bus': {'comp': {'on': True, 'p': [0.5] * 6}}}),
                         [sx(1, 6, 3, 6, *([64, 0] * 6)), sx(2, 6, 3, 1)])
        # i parametri prima dell'interruttore, le liste intere
        m = matdrum_link.messages({'pieces': {'kick': {'eq': {'on': True, 'p': [0.0] * 18}}}})
        self.assertEqual((m[0][1][3:7], len(m[0][1]), m[1]), ([1, 0, 2, 18], 7 + 36, sx(2, 0, 2, 1)))
        self.assertEqual(matdrum_link.messages({}), [])
        self.assertEqual(matdrum_link.factory_message(), sx(5))

    def test_all_messages_cover_the_whole_state(self):
        msgs = matdrum_link.all_messages(matdrum_params.defaults())
        self.assertEqual(msgs[0], ('program', 0))
        # 6 pezzi x (5 stadi x 2 + 6 mixer) + bus (2) + programma + modalita'
        self.assertEqual(len(msgs), 1 + 6 * 16 + 2 + 1)
        self.assertEqual(msgs[-1], ('sysex', [0x7D, 0x4D, 0x44, 4, 0]))
        st = matdrum_params.normalize({'mode': 'static', 'kit': 4})
        msgs = matdrum_link.all_messages(st)
        self.assertEqual((msgs[0], msgs[-1][1][3:]), (('program', 4), [4, 1]))
        for kind, arg in msgs:                                  # solo byte di dati MIDI
            if kind == 'sysex':
                self.assertTrue(all(0 <= b < 128 for b in arg), arg)

    def test_state_file_parser(self):
        txt = "mode static\nprogress 0.50\nkit Gran Cassa\npiece 0 0.2 -1.5 -3.0\npiece 9 1 1 1\nrotto\npiece 1 x\nbus -2.5\n"
        s = matdrum_link.parse_state(txt)
        self.assertEqual((s['mode'], s['progress'], s['kit'], s['bus']), ('static', 0.5, 'Gran Cassa', -2.5))
        self.assertEqual(s['pieces'][0], {'act': 0.2, 'gate': -1.5, 'comp': -3.0})
        self.assertEqual(len(s['pieces']), 6)
        self.assertEqual(s['pieces'][5], {'act': 0.0, 'gate': 0.0, 'comp': 0.0})

    def test_read_state_needs_a_fresh_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'matdrum.state')
            self.assertIsNone(matdrum_link.read_state(path))
            with open(path, 'w') as f:
                f.write('mode live\nbus -1.0\n')
            self.assertEqual(matdrum_link.read_state(path)['bus'], -1.0)
            self.assertIsNone(matdrum_link.read_state(path, now=time.time() + 60))

    def test_kits_follow_the_daemon_numbering(self):
        with tempfile.TemporaryDirectory() as d:
            for name, info in (('zeta', {'name': 'Zeta', 'license': 'CC0'}), ('alfa', None), ('beta', 'rotto')):
                os.makedirs(os.path.join(d, name))
                open(os.path.join(d, name, 'kit.idx'), 'w').close()
                if info is not None:
                    with open(os.path.join(d, name, 'kit.json'), 'w') as f:
                        json.dump(info, f)
            open(os.path.join(d, 'file.txt'), 'w').close()
            ks = matdrum_link.kits(d)
            self.assertEqual([(k['index'], k['id'], k['name'], k['license']) for k in ks],
                             [(0, 'alfa', 'alfa', ''), (1, 'beta', 'beta', ''), (2, 'zeta', 'Zeta', 'CC0')])
            # come il daemon: senza kit.idx o nascosta non conta; i composti vanno dopo quelli di fabbrica
            os.makedirs(os.path.join(d, 'vuota'))
            os.makedirs(os.path.join(d, '.derived-zeta'))
            open(os.path.join(d, '.derived-zeta', 'kit.idx'), 'w').close()
            os.makedirs(os.path.join(d, 'aaa-mio'))
            open(os.path.join(d, 'aaa-mio', 'kit.idx'), 'w').close()
            open(os.path.join(d, 'aaa-mio', 'composed'), 'w').close()
            self.assertEqual([(k['id'], k['composed']) for k in matdrum_link.kits(d)],
                             [('alfa', False), ('beta', False), ('zeta', False), ('aaa-mio', True)])
            self.assertTrue(matdrum_link.available(d))
        self.assertEqual(matdrum_link.kits('/nonexistent/kits'), [])
        self.assertFalse(matdrum_link.available('/nonexistent/kits'))


class MatdrumAppTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        a.matdrum_state = matdrum_link.MatdrumState()
        self.sent = []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg)) or True)
        p.start()
        self.addCleanup(p.stop)

    def test_get_lists_values_kits_and_presets(self):
        b = self.client.get('/api/matdrum').get_json()
        self.assertEqual(b['values'], matdrum_params.defaults())
        self.assertEqual([p['id'] for p in b['presets']][:2], ['naturale', 'rock'])
        self.assertEqual(b['preset'], 'naturale')
        self.assertIn('kits', b)

    def test_post_changes_sends_sysex_and_keeps_values(self):
        r = self.client.post('/api/matdrum', json={'changes': {'kit': 2, 'pieces': {'snare': {'vol': 0.5, 'mute': True}}}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual([(a, m.type) for a, m in self.sent], [('matdrum', 'program_change')] + [('matdrum', 'sysex')] * 2)
        self.assertEqual(self.sent[0][1].program, 2)
        self.assertEqual(list(self.sent[1][1].data), [0x7D, 0x4D, 0x44, 3, 1, 0, 64, 0])
        b = r.get_json()
        self.assertEqual((b['values']['kit'], b['values']['pieces']['snare']['mute'], b['preset']), (2, True, None))
        self.sent.clear()
        self.client.post('/api/matdrum', json={'changes': {'pieces': {'snare': {'mute': True}}}})
        self.assertEqual(self.sent, [])                      # invariato: niente da mandare

    def test_post_preset_and_reset(self):
        r = self.client.post('/api/matdrum', json={'preset': 'rock'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()['preset'], 'rock')
        self.assertTrue(self.sent)
        self.assertTrue(all(m.type == 'sysex' for _a, m in self.sent))
        r = self.client.post('/api/matdrum', json={'reset': True})
        self.assertEqual(r.get_json()['preset'], 'naturale')
        self.client.post('/api/matdrum', json={'changes': {'kit': 1}})
        r = self.client.post('/api/matdrum', json={'preset': 'jazz'})
        self.assertEqual(r.get_json()['values']['kit'], 1)

    def test_mode_endpoint_and_live_mirror(self):
        r = self.client.post('/api/matdrum/mode', json={'mode': 'static'})
        self.assertEqual((r.status_code, r.get_json()['values']['mode']), (200, 'static'))
        self.assertEqual(list(self.sent[-1][1].data), [0x7D, 0x4D, 0x44, 4, 1])
        self.client.post('/api/matdrum', json={'changes': {'pieces': {'kick': {'tune': 0.7}}}})
        self.assertEqual(self.client.get('/api/matdrum').get_json()['values']['mode'], 'live')
        self.assertEqual(self.client.post('/api/matdrum/mode', json={'mode': 'boh'}).status_code, 400)
        self.sent.clear()
        self.client.post('/api/matdrum/mode', json={'mode': 'static'})
        self.client.post('/api/matdrum/mode', json={'mode': 'static'})      # Applica di nuovo: si rimanda
        self.assertEqual(len(self.sent), 2)

    def test_unreachable_leaves_state_alone(self):
        with mock.patch.object(self.app.router, 'send_device', lambda alias, msg: False):
            r = self.client.post('/api/matdrum', json={'changes': {'pieces': {'kick': {'vol': 0.2}}}})
        self.assertEqual(r.get_json()['error']['code'], 'SYNTH_UNAVAILABLE')
        self.assertEqual(self.app.matdrum_state.values(), matdrum_params.defaults())

    def test_bad_requests(self):
        for body in ({'changes': {'nope': 1}}, {'changes': {'pieces': {'kick': {'vol': 3}}}}, {'preset': 'x'}, {}, {'changes': {}}):
            self.assertEqual(self.client.post('/api/matdrum', json=body).status_code, 400, body)
        self.assertEqual(self.sent, [])

    def test_meter_payload_only_with_the_engine_running(self):
        with mock.patch.object(matdrum_link, 'read_state', lambda: {'mode': 'live'}), \
                mock.patch.object(self.app, 'matdrum_enabled', True), \
                mock.patch.object(self.app.engine_hub, 'is_ready', lambda key: True):
            self.assertEqual(self.app._meter_values(['matdrum'])['matdrum'], {'mode': 'live'})
        with mock.patch.object(self.app, 'matdrum_enabled', False):
            self.assertIsNone(self.app._meter_values(['matdrum'])['matdrum'])

    def test_drummer_track_defaults_to_matdrum_when_kits_exist(self):
        a = self.app
        with mock.patch.object(a, 'matdrum_enabled', True), mock.patch.object(matdrum_link, 'available', lambda root=None: True):
            r = self.client.post('/api/daw/drummer/track', json={})
        self.assertEqual(r.status_code, 201, r.get_json())
        d = r.get_json()['part']['destination']
        self.assertEqual((d['kind'], d['device_alias']), ('external', 'matdrum'))

    def test_drummer_track_stays_on_fluidsynth_without_matdrum(self):
        with mock.patch.object(self.app, 'matdrum_enabled', False):
            r = self.client.post('/api/daw/drummer/track', json={})
        self.assertEqual(r.status_code, 201, r.get_json())
        d = r.get_json()['part']['destination']
        self.assertEqual((d['kind'], d['channel']), ('internal', 9))

    def test_round_robin_is_not_applied_to_matdrum(self):
        import midi_router
        r = midi_router.MidiRouter.__new__(midi_router.MidiRouter)
        r._parts = [midi_router.default_part(t) for t in range(16)]
        r._parts[9]['destination'] = {'kind': 'external', 'device_alias': 'matdrum', 'channel': 9}
        r._drum_rr = lambda: {'pool': 1}
        self.assertIsNone(r._round_robin(9))


if __name__ == '__main__':
    unittest.main()
