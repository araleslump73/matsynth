import os
import shutil
import tempfile
import sys
import unittest
from unittest import mock

import mido

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import audio_cards
import jack_routes
import midi_router
import organ_link
import organ_params as op
import project_store as ps
from helpers import wait_until
from test_persistence_app import _AppCase, _external_part


class FakeRouter:
    def __init__(self):
        self.devices = {}

    def devices_list(self):
        return [dict(d, alias=a) for a, d in self.devices.items()]

    def set_device(self, alias, doc):
        self.devices[alias] = doc


class OrganTest(unittest.TestCase):
    def test_device_registered_once_and_gets_only_volume(self):
        r = FakeRouter()
        self.assertTrue(organ_link.ensure_device(r))
        self.assertFalse(organ_link.ensure_device(r))
        d = r.devices['organ']
        self.assertEqual(d['controls'], ['7'])     # CC71-75 sono drawbar su setBfree
        self.assertEqual(midi_router.normalize_port_name('Midi Through:Midi Through Port-0 14:0'),
                         d['output']['descriptor'])

    def test_organ_is_saved(self):
        self.assertEqual(audio_cards.engine_update({'organ': True}), ({'organ': True}, None))
        self.assertEqual(audio_cards.engine_update({'organ': 1})[1][0], 'organ')

    def test_disabled_engines_are_not_routed(self):
        routes = jack_routes.routes_view({})
        self.assertNotIn('organ', jack_routes.enabled_routes(routes, {}))
        self.assertIn('organ', jack_routes.enabled_routes(routes, {'organ': True}))


class ParamsTest(unittest.TestCase):
    def test_drawbars_are_inverted_and_round_trip(self):
        self.assertEqual([op.cc_value('upper.0', v) for v in (0, 8)], [127, 0])
        for v in range(9):
            msg = op.message('lower.2', v)
            self.assertEqual(msg[:2], (1, 72))
            self.assertEqual(op.from_cc(*msg, state=op.defaults()), {'lower.2': v})

    def test_every_control_round_trips_through_its_cc(self):
        for name, (_cc, top, _d, _ch) in op.CONTROLS.items():
            for v in range(0, top + 1, max(1, top // 8)):
                self.assertEqual(op.from_cc(*op.message(name, v), state=op.defaults()), {name: v}, (name, v))

    def test_mod_wheel_and_pedal(self):
        st = op.defaults()
        self.assertEqual([op.from_cc(0, 1, v, st)['leslie'] for v in (0, 64, 127)], [0, 1, 2])
        self.assertEqual(op.from_cc(0, 64, 127, st), {'leslie': op.LESLIE_FAST})
        self.assertEqual(op.from_cc(0, 64, 127, dict(st, leslie=op.LESLIE_FAST)), {'leslie': op.LESLIE_SLOW})
        self.assertEqual(op.from_cc(0, 64, 0, st), {})
        self.assertEqual(op.from_cc(5, 70, 0, st), {})

    def test_controls_per_manual(self):
        self.assertIsNone(op.check_changes({'lower.0': 8, 'leslie': 2, 'od_on': 1}, 1))
        self.assertIsNotNone(op.check_changes({'perc_on': 1}, 1))
        self.assertIsNotNone(op.check_changes({'upper.0': 8}, 1))
        self.assertIsNotNone(op.check_changes({'upper.0': 9}, 0))
        self.assertIsNotNone(op.check_changes({}, 0))

    def test_saved_block_is_validated(self):
        ps.validate_organ(op.defaults())
        for bad in ({}, {'x': 1}, {'leslie': 3}, []):
            self.assertRaises(ps.ContractError, ps.validate_organ, bad)


class OrganAppTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        a.organ_state = organ_link.OrganState()
        p = mock.patch.object(a, 'organ_enabled', True)
        p.start()
        self.addCleanup(p.stop)
        self.sent, self.all_sent = [], []
        for target, name, fn in ((a.router, 'send_track', lambda t, msg, **kw: self.sent.append((t, msg.bytes())) or object()),
                                 (a.router, 'send_device', lambda alias, msg: self.all_sent.append(msg.bytes()) or True)):
            p = mock.patch.object(target, name, fn)
            p.start()
            self.addCleanup(p.stop)
        a.router.apply_part(_external_part(2, 0, alias='organ'), send='none')

    def test_volume_is_one_for_all_organ_parts(self):
        a = self.app
        a.router.apply_part(_external_part(3, 1, alias='organ'), send='none')
        a.router.apply_part(_external_part(4, 2, alias='mug73'), send='none')
        before = a.router.get_part(4)['cc'].get('7')
        self.assertEqual(self.client.get('/cc/3/7/40').status_code, 200)
        self.assertEqual([a.router.get_part(t)['cc']['7'] for t in (2, 3)], [40, 40])
        self.assertEqual(a.router.get_part(4)['cc'].get('7'), before)        # altro strumento: non c'entra
        self.assertEqual(a.router.cc_siblings(2, 7), [3])
        self.assertEqual(a.router.cc_siblings(2, 10), [])                     # il pan resta per parte

    def test_post_sends_stores_and_records(self):
        taken = []
        with mock.patch.object(self.app.daw, 'record_organ_cc', lambda t, m: taken.append((t, m))):
            r = self.client.post('/api/organ', json={'part': 2, 'changes': {'upper.3': 8, 'leslie': 2}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(sorted(self.sent), [(2, [0xB0, 1, 127]), (2, [0xB0, 73, 0])])
        self.assertEqual([(t, sorted(m)) for t, m in taken], [(2, [(1, 127), (73, 0)])])
        self.assertEqual(self.client.get('/api/organ').get_json()['values']['upper.3'], 8)
        self.assertEqual(self.client.post('/api/organ', json={'part': 0, 'changes': {'leslie': 1}}).status_code, 400)
        self.assertEqual(self.client.post('/api/organ', json={'part': 2, 'changes': {'nope': 1}}).status_code, 400)

    def test_console_sends_each_command_to_its_manual(self):
        a = self.app
        taken, direct = [], []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: direct.append(msg.bytes()) or True)
        p.start()
        self.addCleanup(p.stop)
        # nessuna traccia sulla pedaliera: si manda allo strumento, sul canale 3, e non si registra
        with mock.patch.object(a.daw, 'record_organ_cc', lambda t, m: taken.append((t, m))):
            r = self.client.post('/api/organ', json={'part': 2, 'changes': {'pedal.0': 8}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual((self.sent, direct, taken), ([], [[0xB2, 70, 0]], []))
        # traccia attiva sul manuale inferiore: il drawbar parte da li' ed entra nel suo take
        a.router.apply_part(_external_part(5, 1, alias='organ'), send='none')
        active = a.daw.track_active[5]
        a.daw.track_active[5] = True
        self.addCleanup(lambda: a.daw.track_active.__setitem__(5, active))
        with mock.patch.object(a.daw, 'record_organ_cc', lambda t, m: taken.append((t, m))):
            self.client.post('/api/organ', json={'part': 2, 'changes': {'lower.1': 8, 'leslie': 2}})
        self.assertEqual(sorted(self.sent), [(2, [0xB0, 1, 127]), (5, [0xB1, 71, 0])])
        self.assertEqual(sorted(taken), [(2, [(1, 127)]), (5, [(71, 0)])])
        self.assertEqual(a.organ_state.values()['lower.1'], 8)

    def test_scene_saves_and_restores_the_organ(self):
        self._load_sf()
        self.client.post('/api/organ', json={'part': 2, 'changes': {'upper.8': 5}})
        r = self.client.post('/api/scenes', json={'name': 'Organo'})
        self.assertEqual(r.status_code, 201, r.get_json())
        scene = r.get_json()['scene']
        self.assertEqual(scene['organ']['upper.8'], 5)
        self.client.post('/api/organ', json={'part': 2, 'changes': {'upper.8': 1}})
        del self.all_sent[:]
        r = self.client.post(f"/api/scenes/{scene['id']}/recall", json={'discard_changes': True, 'allow_partial': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.app.organ_state.values()['upper.8'], 5)
        self.assertIn([0xB0, 78, op.cc_value('upper.8', 5)], self.all_sent)

    def test_keyboard_controls_update_the_state(self):
        self.app._organ_from_keyboard([(0, 1, 127), (0, 70, 127)])
        v = self.app.organ_state.values()
        self.assertEqual((v['leslie'], v['upper.0']), (2, 0))

    def test_record_puts_cc_on_the_recording_track(self):
        daw = self.app.daw
        daw._rec_tracks, daw._rec_start_time, daw._rec_initial_pos = frozenset((2,)), 0.0, 0.0
        daw._rec_touched = {}
        try:
            daw.record_organ_cc(2, [(70, 0)])
            daw.record_organ_cc(3, [(70, 0)])
            self.assertEqual([d for _b, d in daw.tracks[2]], [[0xB2, 70, 0]])
            self.assertEqual(len(daw.tracks[3]), 0)
        finally:
            daw._rec_tracks = None


class TapTest(_AppCase):
    def test_tap_sees_all_controllers_of_organ_parts_only(self):
        r = self.app.router
        part = _external_part(2, 1, alias='organ')
        part['monitor'] = True
        r.apply_part(part, send='none')
        got = []
        r.set_input_tap('organ', got.extend)
        self.addCleanup(r.set_input_tap, None, None)
        for msg in (mido.Message('control_change', control=1, value=127), mido.Message('control_change', control=64, value=127),
                    mido.Message('control_change', control=64, value=0)):
            r._note_input_state((2, 3), msg)
        self.assertTrue(wait_until(lambda: len(got) == 2))
        self.assertEqual(sorted(got), [(1, 1, 127), (1, 64, 127)])


class LearnTest(unittest.TestCase):
    def setUp(self):
        self.state = organ_link.OrganState()
        self.changed, self.maps, self.clock = [], [], [0.0]
        self.midi = organ_link.OrganMidi(self.state, None, self.changed.append, lambda: self.maps.append(1),
                                         now=lambda: self.clock[0])

    def test_default_fantom_map(self):
        self.assertEqual({cc: e['target'] for cc, e in self.midi.mapping().items()},
                         {'80': 'leslie', '81': 'perc_on', '17': 'od_on', '91': 'vib_upper', '93': 'perc_third'})
        self.assertEqual(self.midi.translate(0, 80, 127), (1, 127))   # S1: Leslie veloce...
        self.assertEqual(self.midi.translate(0, 80, 127), (1, 0))     # ...e di nuovo lento
        self.assertEqual(self.changed, [{'leslie': 2}, {'leslie': 0}])
        self.assertEqual(self.midi.translate(0, 93, 127), (83, 0))    # terza armonica
        self.assertIs(self.midi.translate(0, 1, 127), False)          # la leva passa com'e' a setBfree

    def test_learn_takes_the_next_controller_once(self):
        self.midi.learn('drawbar.2')
        self.assertIsNone(self.midi.translate(0, 17, 127))
        self.assertIsNone(self.midi.learning())
        self.assertEqual(self.midi.translate(1, 17, 127), (72, 0))    # drawbar del manuale della parte, tutto fuori
        self.assertEqual(self.state.values()['lower.2'], 8)
        self.assertEqual(len(self.maps), 1)

    def test_press_mode_and_unavailable_manual(self):
        self.midi.assign('perc_on', 80, 'press')
        self.assertEqual(self.midi.translate(0, 80, 127), (80, 127))
        self.assertEqual(self.midi.translate(0, 80, 127), (80, 0))
        self.assertIsNone(self.midi.translate(0, 80, 0))
        self.assertIsNone(self.midi.translate(1, 80, 127))

    def test_learn_expires(self):
        self.midi.learn('reverb')
        self.clock[0] = organ_link.LEARN_TIMEOUT_S + 1
        self.assertIs(self.midi.translate(0, 20, 64), False)
        self.assertEqual(self.maps, [])

    def test_saved_map(self):
        self.assertEqual(op.normalize_map({}), {})
        self.assertEqual(op.normalize_map({'17': {'target': 'leslie', 'mode': 'press'}, '0': {'target': 'leslie', 'mode': 'abs'},
                                           'x': 1}), {17: {'target': 'leslie', 'mode': 'press'}})


class TranslateRoutingTest(_AppCase):
    def test_assigned_controller_is_replaced_for_organ_parts_only(self):
        r = self.app.router
        r.apply_part(_external_part(2, 1, alias='organ'), send='none')
        r.set_input_transform('organ', lambda ch, cc, v: (1, 127) if cc == 17 else None if cc == 80 else False)
        self.addCleanup(r.set_input_transform, 'organ', None)
        msg = mido.Message('control_change', control=17, value=5)
        out = r._translate_cc((0, 2), msg, {})
        self.assertEqual([(m.control, m.value, tuple(p)) for m, p in out], [(1, 127, (2,)), (17, 5, (0,))])
        self.assertEqual(r._translate_cc((2,), msg.copy(control=80), {}), [])

    def test_midi_route_validates(self):
        a = self.app
        self.addCleanup(a.organ_midi.reset)
        r = self.client.post('/api/organ/midi', json={'learn': 'leslie'})
        self.assertEqual(r.get_json()['learning'], 'leslie')
        r = self.client.post('/api/organ/midi', json={'target': 'reverb', 'cc': 20, 'mode': 'abs'})
        self.assertEqual(r.get_json()['midi_map']['20']['target'], 'reverb')
        for bad in ({'learn': 'x'}, {'target': 'reverb', 'cc': 0}, {'target': 'reverb', 'cc': 5, 'mode': 'z'}):
            self.assertEqual(self.client.post('/api/organ/midi', json=bad).status_code, 400, bad)


if __name__ == '__main__':
    unittest.main()


import organ_setup as osu


class SetupParamsTest(unittest.TestCase):
    def test_live_params_have_their_own_cc_and_grid(self):
        ccs = [p['cc'] for p in osu.LIVE]
        self.assertEqual(sorted(ccs), [21, 22, 23] + list(range(102, 118)))
        for p in osu.LIVE:
            self.assertIn(len(p['grid']), (9, 128))
            self.assertTrue(0 <= osu.to_cc(p['key'], p['default']) <= 127)
        # formule di setBfree (whirl.c): 0.01 + cc/80 per la tromba, 0.01 + cc/14 per il tamburo
        self.assertEqual(osu.to_cc('whirl.horn.acceleration', 0.5), 39)
        self.assertEqual(osu.to_cc('whirl.drum.acceleration', 4.127), 58)
        self.assertEqual(osu.to_cc('whirl.horn.filter.b.type', 7), 105)

    def test_defaults_stay_exact_and_values_snap(self):
        self.assertEqual(osu.normalize(osu.defaults()), osu.defaults())
        self.assertEqual(osu.check({'whirl.horn.acceleration': 0.16})[0], {'whirl.horn.acceleration': 0.161})
        self.assertEqual(osu.check({'whirl.horn.acceleration': 0.5})[0], {'whirl.horn.acceleration': 0.4975})
        self.assertEqual(osu.check({'whirl.horn.slowrpm': 60.2})[0], {'whirl.horn.slowrpm': 60.0})
        self.assertEqual(osu.check({'osc.wave': 'square'})[0], {'osc.wave': 'square'})
        for bad in ({'whirl.horn.slowrpm': 1000}, {'whirl.bypass': True}, {'nope': 1}, {'osc.wave': 'x'}, {},
                    {'osc.tuning': float('nan')}):
            self.assertIsNone(osu.check(bad)[0], bad)
        self.assertEqual(osu.normalize({'whirl.horn.slowrpm': 'x', 'osc.tuning': 442})['osc.tuning'], 442.0)

    def test_config_file_has_map_and_only_changed_startup_values(self):
        v = osu.defaults()
        text = osu.config_text(v)
        self.assertIn('midi.controller.upper.102=whirl.horn.acceleration', text)
        self.assertNotIn('\nwhirl.horn.slowrpm=', text)
        v.update({'whirl.horn.slowrpm': 60.0, 'osc.wave': 'square', 'whirl.horn.acceleration': 0.4975})
        text = osu.config_text(v)
        self.assertIn('\nwhirl.horn.slowrpm=60.0\n', text)
        self.assertIn('\nosc.harmonic.3=0.333333\n', text)
        self.assertNotIn('\nwhirl.horn.acceleration=', text)        # dal vivo: via CC, non nel file
        running, ready = osu.parse_running(text)
        self.assertTrue(ready)
        self.assertEqual(osu.pending(v, running), [])
        v['osc.tuning'] = 442.0
        self.assertEqual(osu.pending(v, running), ['osc.tuning'])

    def test_unknown_running_file_counts_every_changed_value(self):
        self.assertEqual(osu.parse_running(None), (None, False))
        self.assertEqual(osu.parse_running('whirl.horn.slowrpm=50\n'), (None, False))
        v = dict(osu.defaults(), **{'osc.tuning': 442.0, 'whirl.horn.acceleration': 0.4975})
        self.assertEqual(osu.pending(v, None), ['osc.tuning'])

    def test_presets_are_valid(self):
        for group, names in osu.PRESETS.items():
            for name in names:
                ch = osu.preset_changes(group, name)
                self.assertTrue(ch and all(v is not None for v in ch.values()), (group, name))
        self.assertIsNone(osu.preset_changes('eq', 'nope'))
        # "Nessuno" cambia anche il modello: con 'click' l'attacco schiocca pure a livello 0
        self.assertEqual(osu.preset_changes('click', 'none')['osc.attack.model'], 'cosine')
        self.assertEqual(osu.preset_changes('click', 'standard')['osc.attack.model'], 'click')
        self.assertIn('osc.attack.model=cosine',
                      osu.config_text(osu.normalize(osu.preset_changes('click', 'none'))))
        self.assertEqual(osu.preset_changes('horn_tone', 'sharp')['whirl.horn.filter.b.gain'], -48.0)

    def test_live_messages_at_boot_only_for_changed_values(self):
        v = osu.defaults()
        self.assertEqual(osu.live_messages(v, True), [])
        v['whirl.drum.deceleration'] = osu.check({'whirl.drum.deceleration': 3.0})[0]['whirl.drum.deceleration']
        self.assertEqual(osu.live_messages(v, True), [(105, 42)])
        self.assertEqual(len(osu.live_messages(v)), 19)

    def test_old_overdrive_values_go_back_to_the_defaults(self):
        old = {'overdrive.inputgain': 0.1496, 'overdrive.outputgain': 0.5, 'xov.ctl_sagtobias': 0.36, 'xov.ctl_biased': 0.488189}
        self.assertEqual(osu.migrate(old, None), {'xov.ctl_biased': 0.488189})
        self.assertEqual(osu.migrate(old, osu.VERSION), old)
        self.assertIsNone(osu.migrate(None, None))

    def test_overdrive_follows_setbfree_formulas(self):
        # overdrive.c: ingresso 0.001 + 9.999 cc/127, uscita 0.1 + 9.9 cc/127; iniziali compilati 3.5675 e 0.8795
        self.assertEqual(osu.to_cc('overdrive.inputgain', 3.5675), 45)
        self.assertEqual(osu.to_cc('overdrive.outputgain', 0.8795), 10)
        self.assertEqual(osu.grid_value('overdrive.inputgain', 127), 10.0)
        # bias = 0.7 u^2: l'iniziale 0.5347 corrisponde a u = 0.874 (CC 111), non a 0.5347
        self.assertEqual(osu.to_cc('xov.ctl_biased', osu.BY_KEY['xov.ctl_biased']['default']), 111)
        self.assertAlmostEqual(0.7 * osu.BY_KEY['xov.ctl_biased']['default'] ** 2, 0.5347, places=4)
        v = dict(osu.defaults(), **{'overdrive.inputgain': osu.grid_value('overdrive.inputgain', 60),
                                     'xov.ctl_sagtobias': osu.grid_value('xov.ctl_sagtobias', 50)})
        text = osu.config_text(v)
        # nel file di setBfree questi parametri hanno un altro significato: solo CC
        for key in ('overdrive.inputgain', 'overdrive.outputgain', 'xov.ctl_sagtobias'):
            self.assertNotIn('\n%s=' % key, text)
            self.assertIn('=%s\n' % key, text)
        self.assertEqual(sorted(osu.live_messages(v, True)), [(21, 60), (23, 50)])


class FakeChild:
    def __init__(self, exit_code=None):
        self.code = exit_code

    def poll(self):
        return self.code


class OrganProcessTest(unittest.TestCase):
    def make(self, ready_after=2, child=None, pids=(42,)):
        self.clock = [0.0]
        self.alive = set(pids)
        self.killed, self.started, self.phases, self.after = [], [], [], []
        polls = [0]

        def ready():
            polls[0] += 1
            return polls[0] > ready_after

        def kill(pid, sig):
            self.killed.append((pid, sig))
            self.alive.discard(pid)

        def sleep(s):
            self.clock[0] += s

        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        return organ_link.OrganProcess(
            ready, lambda: self.after.append(True), lambda ph, info: self.phases.append((ph, info)),
            pids=lambda: sorted(self.alive),
            popen=lambda argv, **kw: self.started.append(argv) or (child or FakeChild()),
            kill=kill, now=lambda: self.clock[0], sleep=sleep, log_path=os.path.join(tmp, 'log'))

    def test_restarts_with_the_startup_line(self):
        # setBfree riscrive la propria riga di comando ("midi.port" e il valore separati): non va riletta da /proc
        p = self.make()
        p.run()
        self.assertEqual(self.killed, [(42, organ_link.signal.SIGTERM)])
        self.assertEqual(self.started, [organ_link.DEFAULT_ARGV])
        self.assertIn('midi.port=a2j:Midi Through.*capture.*', organ_link.DEFAULT_ARGV)
        startup = open(os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'startfluid.sh')).read()
        self.assertIn('"$SETBFREE_BIN" "midi.port=a2j:Midi Through.*capture.*" jack.out.left=system:playback_1 '
                      'jack.out.right=system:playback_2', startup)
        self.assertIn('SETBFREE_BIN=' + organ_link.OWN_BINARY, startup)      # stesso setBfree di MatSynth
        self.assertEqual([ph for ph, _i in self.phases], ['stopping', 'starting', 'connecting', 'done'])
        self.assertEqual(self.after, [True])
        self.assertFalse(p.busy())

    def test_not_running_uses_the_startup_line(self):
        p = self.make(pids=())
        p.run()
        self.assertEqual(self.started, [organ_link.DEFAULT_ARGV])

    def test_failures_end_the_wait(self):
        p = self.make(ready_after=10 ** 6, child=FakeChild(exit_code=1))
        p.run()
        self.assertEqual(self.phases[-1][0], 'failed')
        p = self.make(ready_after=10 ** 6)
        p.run()
        self.assertEqual(self.phases[-1][0], 'failed')
        self.assertIn('porte', self.phases[-1][1]['message'])

    def test_setup_state_knows_what_is_running(self):
        s = organ_link.OrganSetup({'osc.tuning': 442.0}, None)
        self.assertEqual(s.status(), {'pending': ['osc.tuning'], 'map_ready': False})
        s.started_with(osu.config_text(s.values()))
        self.assertEqual(s.status(), {'pending': [], 'map_ready': True})
        self.assertEqual(s.update({'osc.tuning': 442.0, 'scanner.hz': 8.0}), {'scanner.hz': 8.0})


class OrganSetupAppTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        a.organ_setup_state = organ_link.OrganSetup(None, None)
        p = mock.patch.object(a, 'organ_enabled', True)
        p.start()
        self.addCleanup(p.stop)
        self.sent = []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append(msg.bytes()) or True)
        p.start()
        self.addCleanup(p.stop)

    def cfg(self):
        return organ_link.read_text(self.app.ORGAN_CFG) or ''

    def test_catalog_and_values(self):
        body = self.client.get('/api/organ/setup').get_json()
        keys = {p['key'] for p in body['params']}
        self.assertIn('whirl.horn.acceleration', keys)
        self.assertEqual(set(body['sections']), {p['section'] for p in body['params']})
        self.assertIn('lazy', body['presets']['ramps'])
        self.assertEqual(body['values']['whirl.horn.slowrpm'], 40.32)
        self.assertFalse(body['map_ready'])

    def test_live_change_goes_out_as_cc_startup_change_goes_to_the_file(self):
        r = self.client.post('/api/organ/setup', json={'changes': {'whirl.drum.acceleration': 7.0}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.sent, [[0xB0, 104, 98]])
        self.assertEqual(r.get_json()['pending'], [])
        del self.sent[:]
        r = self.client.post('/api/organ/setup', json={'changes': {'whirl.horn.fastrpm': 380.0}})
        self.assertEqual(self.sent, [])
        self.assertEqual(r.get_json()['pending'], ['whirl.horn.fastrpm'])
        self.assertIn('\nwhirl.horn.fastrpm=380.0\n', self.cfg())
        self.assertEqual(self.client.post('/api/organ/setup', json={'changes': {'whirl.horn.fastrpm': 5}}).status_code, 400)

    def test_presets_and_reset(self):
        r = self.client.post('/api/organ/setup', json={'preset': {'group': 'ramps', 'name': 'lazy'}})
        self.assertEqual(r.get_json()['values']['whirl.drum.acceleration'], osu.check({'whirl.drum.acceleration': 7.0})[0]['whirl.drum.acceleration'])
        self.assertEqual(len(self.sent), 4)
        r = self.client.post('/api/organ/setup', json={'reset': 'leslie'})
        self.assertEqual(r.get_json()['values']['whirl.drum.acceleration'], 4.127)
        self.assertEqual(self.client.post('/api/organ/setup', json={'reset': 'x'}).status_code, 400)
        self.assertEqual(self.client.post('/api/organ/setup', json={'preset': {'group': 'eq', 'name': 'x'}}).status_code, 400)

    def test_restart_writes_the_file_and_starts_once(self):
        started = []
        with mock.patch.object(self.app.organ_process, 'start', lambda: started.append(1) or len(started) == 1):
            self.assertEqual(self.client.post('/api/organ/restart').status_code, 200)
            self.assertIn('midi.controller.upper.117=xov.ctl_biased_gfb', self.cfg())
            self.assertNotEqual(self.client.post('/api/organ/restart').status_code, 200)
            with mock.patch.object(self.app, 'organ_enabled', False):
                self.assertNotEqual(self.client.post('/api/organ/restart').status_code, 200)
        self.assertEqual(len(started), 2)


import organ_presets as opr


class PresetsTest(unittest.TestCase):
    def test_factory_presets_are_valid_on_every_manual(self):
        self.assertGreater(len(opr.FACTORY), 50)
        for pid, p in opr.FACTORY.items():
            for ch in (0, 1, 2):
                ch_changes = opr.factory_changes(p, ch)
                self.assertIsNone(op.check_changes(ch_changes, ch), (pid, ch))
        jimmy = next(p for p in opr.FACTORY.values() if p['name'] == 'Jimmy Smith')
        up = opr.factory_changes(jimmy, 0)
        self.assertEqual([up['upper.%d' % i] for i in range(9)], [8, 8, 8, 0, 0, 0, 0, 0, 0])
        self.assertEqual((up['perc_on'], up['perc_third'], up['vib_upper'], up['vib_mode']), (1, 1, 1, 5))
        low = opr.factory_changes(jimmy, 1)
        self.assertEqual(set(low), {'lower.%d' % i for i in range(9)})      # percussione e vibrato: solo superiore

    def test_drive_presets_are_level_matched_values_on_the_grid(self):
        self.assertEqual(list(opr.DRIVE), ['light', 'medium', 'heavy'])
        for name, d in opr.DRIVE.items():
            self.assertEqual(d['settings'], {'od_on': 1, 'od_char': 0})
            self.assertEqual(osu.check(d['setup'])[0], d['setup'], name)
        ins = [opr.DRIVE[n]['setup']['overdrive.inputgain'] for n in ('light', 'medium', 'heavy')]
        self.assertEqual(ins, sorted(ins))
        settings = dict(op.defaults(), od_on=1)
        setup = dict(osu.defaults(), **opr.DRIVE['medium']['setup'])
        self.assertEqual(opr.drive_match(settings, setup), 'medium')
        self.assertIsNone(opr.drive_match(dict(settings, od_on=0), setup))

    def test_user_presets_keep_their_number(self):
        st, su = op.defaults(), osu.defaults()
        items, nxt, a, bad = opr.save_user([], 1, '  Il mio  jazz ', st, su)
        self.assertIsNone(bad)
        self.assertEqual((a['id'], a['name'], nxt), (1, 'Il mio jazz', 2))
        self.assertNotIn('leslie', a['settings'])
        self.assertNotIn('expression', a['settings'])            # si suona dal vivo, come il Leslie
        self.assertIsNone(opr.clean_user(dict(a, settings={'expression': 40})))
        self.assertEqual(set(a['setup']), set(opr.DRIVE_KEYS))
        items, nxt, b, _ = opr.save_user(items, nxt, 'Rock', st, su)
        items, nxt, c, _ = opr.save_user(items, nxt, 'il mio JAZZ', dict(st, **{'upper.8': 8}), su)
        self.assertEqual((c['id'], len(items), nxt), (1, 2, 3))        # stesso nome: sostituito, stesso numero
        self.assertEqual(opr.save_user(items, nxt, ' ', st, su)[3], 'name: nome del preset atteso')
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, 'p.json')
        opr.write_user(path, [e for e in items if e['id'] != 1], nxt)
        self.assertEqual(opr.read_user(path), ([b], 3))
        self.assertEqual(opr.read_user(os.path.join(tmp, 'nope.json')), ([], 1))
        self.assertEqual([x['id'] for x in opr.listing([b]) if x['user']], ['u:2'])

    def test_current_preset_knows_when_it_was_changed(self):
        st, su = op.defaults(), osu.defaults()
        cur = {'id': 'f:1', 'name': 'X', 'settings': {'upper.0': 8}, 'setup': {}}
        self.assertFalse(opr.current_view(cur, dict(st, **{'upper.0': 8}), su)['modified'])
        self.assertTrue(opr.current_view(cur, dict(st, **{'upper.0': 7}), su)['modified'])
        self.assertIsNone(opr.current_view(None, st, su))
        self.assertIsNone(opr.resolve('f:9999', [], 0))
        self.assertIsNone(opr.resolve('drive:nope', [], 0))
        self.assertIsNone(opr.resolve(3, [], 0))


class PresetAppTest(OrganAppTest):
    def setUp(self):
        super().setUp()
        self.app.organ_setup_state = organ_link.OrganSetup(None, None)

    def test_apply_factory_and_drive_presets(self):
        pid = next(k for k, p in opr.FACTORY.items() if p['name'] == 'Jimmy Smith')
        r = self.client.post('/api/organ/presets/apply', json={'part': 2, 'id': pid})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual(body['current'], {'id': pid, 'name': 'Jimmy Smith', 'modified': False})
        self.assertEqual(body['values']['perc_third'], 1)
        self.assertIn([0xB0, 72, 0], self.all_sent)                   # drawbar 8' tutto fuori, canale 1
        del self.all_sent[:]
        r = self.client.post('/api/organ/presets/apply', json={'part': 2, 'id': 'drive:heavy'})
        body = r.get_json()
        self.assertEqual((body['drive'], body['current']['id']), ('heavy', pid))   # l'overdrive non cambia il suono
        self.assertIn([0xB0, 21, 127], self.all_sent)                 # ingresso dell'overdrive al massimo, CC 21
        self.assertIn([0xB0, 65, 127], self.all_sent)                 # overdrive acceso
        self.client.post('/api/organ', json={'part': 2, 'changes': {'upper.8': 8}})
        self.assertTrue(self.client.get('/api/organ/presets').get_json()['current']['modified'])
        self.assertEqual(self.client.post('/api/organ/presets/apply', json={'part': 2, 'id': 'f:0'}).status_code, 404)
        self.assertEqual(self.client.post('/api/organ/presets/apply', json={'part': 0, 'id': pid}).status_code, 400)
        with mock.patch.object(self.app, 'organ_enabled', False):
            self.assertEqual(self.client.post('/api/organ/presets/apply', json={'part': 2, 'id': pid}).status_code, 503)

    def test_save_apply_and_delete_your_preset(self):
        self.client.post('/api/organ', json={'part': 2, 'changes': {'upper.4': 6}})
        r = self.client.post('/api/organ/presets', json={'name': 'Mio'})
        self.assertEqual(r.status_code, 200, r.get_json())
        uid = r.get_json()['id']
        self.assertEqual(r.get_json()['current'], {'id': uid, 'name': 'Mio', 'modified': False})
        self.assertIn({'id': uid, 'name': 'Mio', 'group': 'mine', 'user': True}, r.get_json()['presets'])
        self.client.post('/api/organ', json={'part': 2, 'changes': {'upper.4': 0}})
        r = self.client.post('/api/organ/presets/apply', json={'part': 2, 'id': uid})
        self.assertEqual(r.get_json()['values']['upper.4'], 6)
        self.assertEqual(self.client.delete('/api/organ/presets/' + uid).get_json()['current'], None)
        self.assertEqual(self.client.delete('/api/organ/presets/' + uid).status_code, 404)
        self.assertEqual(self.client.post('/api/organ/presets', json={'name': ''}).status_code, 400)
