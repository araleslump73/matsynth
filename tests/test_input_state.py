"""Controlli girati sulla tastiera -> parti (UI aggiornata), e azzeramento dei controlli del suono."""
import copy
import threading
import unittest

import mido

import helpers
import routing_fakes
from helpers import FANTOM_NAME

import midi_router as mr


class ResetSoundControlsTest(unittest.TestCase):
    def setUp(self):
        self.cur = mr.default_part(0)
        self.cur['cc'].update({'7': 90, '10': 30, '73': 10, '74': 120})

    def _new(self, patch):
        return mr.merge_part_patch(self.cur, patch)

    def test_new_sound_resets_sound_controls_only(self):
        patch = {'sound': {'bank': 0, 'program': 5, 'name': 'X'}}
        new = self._new(patch)
        self.assertEqual(sorted(mr.reset_sound_controls(self.cur, new, patch)), ['73', '74'])
        self.assertEqual([new['cc'][k] for k in mr.SOUND_CC_KEYS], [64] * 5)
        self.assertEqual((new['cc']['7'], new['cc']['10']), (90, 30))      # mixer: restano

    def test_no_reset_when_cc_given_or_same_sound_or_external(self):
        patch = {'sound': {'bank': 0, 'program': 5, 'name': 'X'}, 'cc': {'73': 10}}
        self.assertEqual(mr.reset_sound_controls(self.cur, self._new(patch), patch), [])
        patch = {'sound': {'bank': 0, 'program': 0, 'name': 'rinominato'}}
        new = self._new(patch)
        self.assertEqual(mr.reset_sound_controls(self.cur, new, patch), [])
        self.assertEqual(new['cc']['73'], 10)
        ext = copy.deepcopy(self.cur)
        ext['destination'] = {'kind': 'external', 'device_alias': 'mug73', 'channel': 0}
        ext['sound'] = mr.default_external_sound()
        patch = {'sound': {'bank_msb': 0, 'bank_lsb': 0, 'program': 3, 'name': None}}
        self.assertEqual(mr.reset_sound_controls(ext, mr.merge_part_patch(ext, patch), patch), [])

    def test_input_sound(self):
        s = {'bank_msb': 1, 'bank_lsb': 0, 'program': 2, 'name': 'Mio'}
        self.assertEqual(mr.input_sound(s, [None, None], 7), {'bank_msb': 1, 'bank_lsb': 0, 'program': 7, 'name': None})
        self.assertEqual(mr.input_sound(s, [0, 1], 3), {'bank_msb': 0, 'bank_lsb': 1, 'program': 3, 'name': None})

    def test_soundfont_catalog_and_fallback_preserve_non_gm_banks(self):
        presets = mr.parse_inst_output('> 000-005 Piano\n008-005 Detune\n256-005 Custom\n128-000 Drums\n')
        self.assertEqual(presets[(0, 5)], 'Piano')
        self.assertEqual(presets[(256, 5)], 'Custom')
        self.assertEqual(mr.resolve_preset(256, 5, presets, 0), (256, 5))
        self.assertEqual(mr.resolve_preset(8, 5, presets, 0), (8, 5))
        self.assertEqual(mr.resolve_preset(9, 5, presets, 0), (0, 5))
        self.assertEqual(mr.resolve_preset(129, 5, presets, 9), (128, 0))
        self.assertEqual(mr.resolve_preset(9, 7, presets, 0), (9, 7))  # nessun ripiego disponibile
        self.assertEqual(mr.resolve_preset(9, 5, {}, 0), (9, 5))  # elenco sconosciuto

    def test_verbose_channels_parse_actual_bank_and_name_with_commas(self):
        self.assertEqual(mr.parse_channel_sounds(
            '> chan 0, sfont 4, bank 256, preset 5, Piano, detuned\n'
            'chan 9, sfont 4, bank 128, preset 0, Standard\n'
            'chan 1, Piano\nchan 18, sfont 1, bank 0, preset 1, Invalid\n'), {
                0: {'bank': 256, 'program': 5, 'name': 'Piano, detuned'},
                9: {'bank': 128, 'program': 0, 'name': 'Standard'}})


class InputStateTest(unittest.TestCase):
    def setUp(self):
        parts = mr.default_parts()
        parts[1]['destination'] = {'kind': 'external', 'device_alias': 'mug73', 'channel': 1}
        parts[1]['sound'] = mr.default_external_sound()
        self.router, self.be = routing_fakes.make_routing_router(parts=parts)
        self.addCleanup(routing_fakes.close_router, self.router, self.be)
        self.calls = []
        self.router.set_input_state_listener(lambda changed, sound: self.calls.append((changed, sound)))

    def test_knobs_on_the_keyboard_update_the_parts_coalesced(self):
        inp = self.be.inputs[FANTOM_NAME]
        for v in (10, 40, 80):
            inp.feed(mido.Message('control_change', channel=0, control=74, value=v))
        inp.feed(mido.Message('control_change', channel=0, control=7, value=55))
        inp.feed(mido.Message('control_change', channel=0, control=1, value=99))      # non e' un controllo della parte
        self.assertTrue(helpers.wait_until(lambda: self.calls))
        p = self.router.get_part(0)
        self.assertEqual((p['cc']['74'], p['cc']['7']), (80, 55))
        self.assertEqual(self.calls, [([0], [])])

    def test_program_change_on_external_part_with_bank_select(self):
        inp = self.be.inputs[FANTOM_NAME]
        inp.feed(mido.Message('control_change', channel=1, control=0, value=0),
                 mido.Message('control_change', channel=1, control=32, value=1),
                 mido.Message('program_change', channel=1, program=61),
                 mido.Message('program_change', channel=0, program=5))                  # parte interna: suono invariato
        self.assertTrue(helpers.wait_until(lambda: self.calls))
        self.assertEqual(self.router.get_part(1)['sound'], {'bank_msb': 0, 'bank_lsb': 1, 'program': 61, 'name': None})
        self.assertEqual(self.router.get_part(0)['sound']['program'], 0)
        self.assertEqual(self.calls, [([1], [1])])
        self.assertTrue(self.router.set_sound_name(1, {'bank_msb': 0, 'bank_lsb': 1, 'program': 61}, "Sequenza del '77"))
        self.assertFalse(self.router.set_sound_name(1, {'bank_msb': 0, 'bank_lsb': 0, 'program': 1}, 'altro'))
        self.assertEqual(self.router.get_part(1)['sound']['name'], "Sequenza del '77")

    def test_internal_live_and_playback_program_changes_read_actual_sound(self):
        sound = {'bank': 256, 'program': 5, 'name': 'Custom'}
        self.router._internal_sounds = lambda: {0: dict(sound)}
        inp = self.be.inputs[FANTOM_NAME]
        inp.feed(mido.Message('program_change', channel=0, program=5))
        self.assertTrue(helpers.wait_until(lambda: self.router.get_part(0)['sound'] == sound))
        self.assertEqual(self.calls, [([0], [0])])
        sound.update(bank=0, program=1, name='Piano')
        self.router.send_track(0, mido.Message('program_change', channel=0, program=1))
        self.assertTrue(helpers.wait_until(lambda: self.router.get_part(0)['sound'] == sound))
        self.assertEqual(self.calls, [([0], [0]), ([0], [0])])

    def test_slow_console_does_not_block_note_off_and_stale_result_is_discarded(self):
        entered, release, done = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def read():
            entered.set()
            release.wait(2)
            return {0: {'bank': 8, 'program': 5, 'name': 'Old'}}

        self.router._internal_sounds = read
        self.router.send_track(0, mido.Message('program_change', channel=0, program=5))
        self.assertTrue(entered.wait(2))
        self.router.call_later(0, done.set)
        self.assertTrue(done.wait(1), 'la console non deve bloccare il thread dei note-off')
        part = self.router.get_part(0)
        self.router.apply_part(part, send='none', force_sound=True)
        release.set()
        self.assertTrue(helpers.wait_until(lambda: not self.router._internal_reading))
        self.assertEqual(self.router.get_part(0)['sound'], part['sound'])
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
