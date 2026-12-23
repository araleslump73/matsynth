import os
import sys
import unittest

import mido

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import cc_learn
import dx7_link
import dx7_params
import mug73_link
import solina_link
import solina_params
import mellotron_link
import mellotron_params
from test_persistence_app import _AppCase, _external_part


def _dx7(saved=None):
    state = dx7_link.DX7State()
    changed, maps, clock = [], [], [0.0]
    native = {k: v[0] for k, v in dx7_params.KNOBS.items()}
    learn = cc_learn.cc_instrument(native, state, changed.append, saved=saved, on_map=lambda: maps.append(1),
                                   now=lambda: clock[0])
    return learn, state, changed, maps, clock


class CcInstrumentTest(unittest.TestCase):
    def test_default_keeps_native_ccs_and_follows_the_panel(self):
        learn, state, changed, _m, _c = _dx7()
        self.assertEqual(learn.translate(0, 74, 30), (74, 30))      # brillantezza come prima del learn...
        self.assertEqual(state.values()['cutoff'], 30)              # ...ma ora il pannello lo sa
        self.assertEqual(changed, [{'cutoff': 30}])
        self.assertIs(learn.translate(0, 1, 64), False)             # la leva passa com'era

    def test_learn_moves_a_function_and_blocks_its_old_cc(self):
        learn, state, _ch, maps, _c = _dx7()
        learn.learn('resonance')
        self.assertIsNone(learn.translate(3, 21, 90))               # il movimento che insegna non suona
        self.assertIsNone(learn.learning())
        self.assertEqual(maps, [1])
        self.assertEqual(learn.translate(3, 21, 100), (71, 100))
        self.assertEqual(state.values()['resonance'], 100)
        self.assertIsNone(learn.translate(3, 71, 5))                # il CC nativo non la muove piu'
        self.assertEqual(state.values()['resonance'], 100)

    def test_one_controller_per_function_and_reset(self):
        learn, _s, _ch, _m, _c = _dx7()
        learn.assign('resonance', 74)                               # il CC74 passa dalla brillantezza alla risonanza
        self.assertEqual({e['target']: int(cc) for cc, e in learn.mapping().items()}, {'resonance': 74, 'mono': 75})
        self.assertIsNone(learn.translate(0, 71, 3))
        learn.reset()
        self.assertEqual({e['target']: int(cc) for cc, e in learn.mapping().items()},
                         {'cutoff': 74, 'resonance': 71, 'mono': 75})

    def test_press_toggles_a_switch(self):
        learn, state, _ch, _m, _c = _dx7()
        learn.assign('mono', 80, 'press')
        self.assertEqual(learn.translate(0, 80, 127), (75, 127))
        self.assertIsNone(learn.translate(0, 80, 0))
        self.assertEqual(learn.translate(0, 80, 127), (75, 0))
        self.assertEqual(state.values()['mono'], 0)

    def test_not_learnable_and_expiry(self):
        learn, _s, _ch, maps, clock = _dx7()
        learn.learn('cutoff')
        self.assertIs(learn.translate(0, 0, 1), False)              # Bank Select non si impara
        clock[0] = cc_learn.LEARN_TIMEOUT_S + 1
        self.assertIs(learn.translate(0, 20, 1), False)
        self.assertEqual(maps, [])

    def test_saved_map_is_validated(self):
        learn, *_ = _dx7(saved={'20': {'target': 'cutoff', 'mode': 'abs'}, '21': {'target': 'cutoff', 'mode': 'abs'},
                                '0': {'target': 'mono', 'mode': 'abs'}, '30': {'target': 'x', 'mode': 'abs'}})
        self.assertEqual(learn.mapping(), {'20': {'target': 'cutoff', 'mode': 'abs'}})

    def test_check_request(self):
        t = ('cutoff',)
        self.assertEqual(cc_learn.check_request({'reset': True}, t), ('reset', ()))
        self.assertEqual(cc_learn.check_request({'learn': None}, t), ('learn', (None,)))
        self.assertEqual(cc_learn.check_request({'target': 'cutoff', 'cc': 20}, t), ('assign', ('cutoff', 20, 'abs')))
        for bad in ({'learn': 'x'}, {'target': 'cutoff', 'cc': 120}, {'target': 'cutoff', 'cc': True},
                    {'target': 'cutoff', 'cc': 3, 'mode': 'z'}, []):
            self.assertIsNone(cc_learn.check_request(bad, t)[0], bad)

    def test_scaled(self):
        self.assertEqual(cc_learn.scaled(0, 0, 1, steps=True), 0)
        self.assertEqual(cc_learn.scaled(63, 0, 1, steps=True), 0)
        self.assertEqual(cc_learn.scaled(64, 0, 1, steps=True), 1)
        self.assertEqual(cc_learn.scaled(127, 2, 8, steps=True), 8)
        self.assertEqual(cc_learn.scaled(127, -2.0, 2.0), 2.0)
        self.assertEqual(cc_learn.next_step(4, 0, 4), 0)


class Mug73LearnTest(unittest.TestCase):
    def setUp(self):
        self.sent, self.moved = [], []
        self.learn = mug73_link.Mug73Learn(self.sent.append, self.moved.append)

    def test_default_and_units(self):
        self.assertIsNone(self.learn.translate(0, 74, 127))         # cutoff 0..1: non arriva a mug73d come CC
        self.assertEqual(self.sent, [{'cutoff': 1.0}])
        self.learn.translate(0, 71, 0)
        self.assertEqual(self.sent[-1], {'emph': 0.0})
        self.assertIs(self.learn.translate(0, 1, 64), False)        # non assegnato: passa

    def test_integer_params_and_press(self):
        self.learn.assign('voices', 20)
        self.learn.translate(0, 20, 127)
        self.assertEqual(self.sent[-1], {'voices': 8.0})
        self.learn.assign('lfoW', 21, 'press')
        self.learn.remember({'lfoW': 3.0})
        self.learn.translate(0, 21, 127)
        self.assertEqual(self.sent[-1], {'lfoW': 4.0})
        self.learn.translate(0, 21, 127)
        self.assertEqual(self.sent[-1], {'lfoW': 0.0})
        self.assertEqual(self.moved[-1], {'lfoW': 0.0})


class RouterTwoInstrumentsTest(_AppCase):
    def test_each_instrument_has_its_own_translation(self):
        r = self.app.router
        r.apply_part(_external_part(2, 1, alias='organ'), send='none')
        r.apply_part(_external_part(4, 0, alias='dx7'), send='none')
        r.apply_part(_external_part(5, 3, alias='dx7'), send='none')
        calls = []

        def dx7(ch, cc, v):
            calls.append(ch)
            return (71, v)
        r.set_input_transform('organ', lambda ch, cc, v: None)
        r.set_input_transform('dx7', dx7, per_channel=False)
        self.addCleanup(r.set_input_transform, 'organ', None)
        self.addCleanup(r.set_input_transform, 'dx7', None)
        out = r._translate_cc((0, 2, 4, 5), mido.Message('control_change', control=21, value=9), {})
        self.assertEqual(sorted((m.control, m.value, tuple(p)) for m, p in out),
                         [(21, 9, (0,)), (71, 9, (4,)), (71, 9, (5,))])
        self.assertEqual(len(calls), 1)                             # una volta sola per lo strumento


class SteppedControlTest(unittest.TestCase):
    """I nastri del Mellotron (0..9): il controller 0..127 si scala sui passi, in "press" scorrono."""

    def _learn(self):
        state = mellotron_link.MellotronState()
        native = {k: v[0] for k, v in mellotron_params.CONTROLS.items()}
        return cc_learn.cc_instrument(native, state, lambda c: None, ranges=mellotron_params.RANGES), state

    def test_abs_scales_to_the_tapes(self):
        learn, state = self._learn()
        learn.assign('tape_b', 20)
        for value, tape in ((0, 0), (64, 5), (127, 9)):
            self.assertEqual(learn.translate(0, 20, value), (76, tape))
            self.assertEqual(state.values()['tape_b'], tape)
        self.assertEqual(learn.translate(0, 74, 127), (74, 127))        # le manopole restano 0..127

    def test_press_steps_through_the_tapes(self):
        learn, state = self._learn()
        learn.assign('tape_a', 20, 'press')
        self.assertEqual(learn.translate(0, 20, 127), (75, 1))
        self.assertIsNone(learn.translate(0, 20, 0))
        state.update({'tape_a': 9})
        self.assertEqual(learn.translate(0, 20, 127), (75, 0))


class InstrumentMidiRouteTest(_AppCase):
    def test_learn_assign_reset(self):
        for inst in ('dx7', 'epiano', 'solina', 'mellotron', 'amsynth', 'mug73'):
            self.addCleanup(self.app.cc_learns[inst].reset)
        r = self.client.post('/api/dx7/midi', json={'learn': 'resonance'})
        self.assertEqual(r.get_json()['learning'], 'resonance')
        r = self.client.post('/api/dx7/midi', json={'target': 'resonance', 'cc': 21})
        self.assertEqual(r.get_json()['midi_map']['21']['target'], 'resonance')
        self.assertNotIn('71', r.get_json()['midi_map'])
        r = self.client.post('/api/dx7/midi', json={'reset': True})
        self.assertEqual(r.get_json()['midi_map']['71']['target'], 'resonance')
        r = self.client.get('/api/solina/midi')
        self.assertEqual(len(r.get_json()['targets']), len(solina_params.CONTROLS))
        r = self.client.get('/api/mellotron/midi')
        self.assertEqual(len(r.get_json()['targets']), len(mellotron_params.CONTROLS))
        self.assertEqual(r.get_json()['midi_map']['75']['target'], 'tape_a')
        self.assertEqual(self.client.get('/api/mug73/midi').get_json()['midi_map']['74']['target'], 'cutoff')
        self.assertEqual(self.client.post('/api/epiano/midi', json={'learn': 'cutoff'}).status_code, 400)
        self.assertEqual(self.client.get('/api/nope/midi').status_code, 404)


if __name__ == '__main__':
    unittest.main()
