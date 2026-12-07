import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import audio_cards  # noqa: E402

APLAY = """**** List of PLAYBACK Hardware Devices ****
card 0: F08 [FANTOM-06 07 08], device 0: USB Audio [USB Audio]
  Subdevices: 1/1
  Subdevice #0: subdevice #0
card 1: X18XR18 [X18/XR18], device 0: USB Audio [USB Audio]
  Subdevices: 1/1
card 1: X18XR18 [X18/XR18], device 1: USB Audio [USB Audio #1]
"""


class AudioCardsTest(unittest.TestCase):
    def test_parse_one_entry_per_card(self):
        cards = audio_cards.parse_aplay(APLAY)
        self.assertEqual(cards, [
            {'index': 0, 'id': 'F08', 'name': 'FANTOM-06 07 08'},
            {'index': 1, 'id': 'X18XR18', 'name': 'X18/XR18'},
        ])

    def test_no_cards(self):
        self.assertEqual(audio_cards.parse_aplay('aplay: device_list:279: no soundcards found...'), [])

    def test_numeric_device_becomes_name_of_card_at_that_number(self):
        cards = audio_cards.parse_aplay(APLAY)
        self.assertEqual(audio_cards.by_name('plughw:1', cards), 'plughw:CARD=X18XR18')
        self.assertEqual(audio_cards.by_name('hw:0', cards), 'plughw:CARD=F08')
        self.assertEqual(audio_cards.by_name('plughw:0,0', cards), 'plughw:CARD=F08')

    def test_other_values_are_kept(self):
        cards = audio_cards.parse_aplay(APLAY)
        self.assertEqual(audio_cards.by_name('plughw:CARD=F08', cards), 'plughw:CARD=F08')
        self.assertEqual(audio_cards.by_name('plughw:5', cards), 'plughw:5')  # no card there now
        self.assertEqual(audio_cards.by_name('hw:CARD=F08', cards), 'plughw:CARD=F08')
        self.assertEqual(audio_cards.by_name('', cards), '')


STREAM_FANTOM = """Roland FANTOM-06 07 08 at usb-3f980000.usb-1, high speed : USB Audio

Playback:
  Status: Stop
  Interface 1
    Altset 1
    Format: FLOAT_LE
    Channels: 4
  Interface 1
    Altset 2
    Format: FLOAT_LE
    Channels: 2

Capture:
  Interface 2
    Channels: 8
"""


class EngineSettingsTest(unittest.TestCase):
    def test_playback_channels(self):
        self.assertEqual(audio_cards.playback_channels(STREAM_FANTOM), 4)  # capture ignored
        self.assertEqual(audio_cards.playback_channels(''), 0)

    def test_view_uses_defaults_for_missing_or_bad_values(self):
        v = audio_cards.engine_view({'mug73': True, 'audio_rate': 44100, 'jack_period': 100,
                                     'mug73_outputs': '3,5', 'jack_periods': True})
        self.assertEqual(v, {'jack': True, 'mug73': True, 'audio_rate': 44100, 'jack_period': 128, 'jack_periods': 3,
                             'mug73_outputs': '1,2', 'mug73_level_db': 0, 'organ': False})
        self.assertEqual(audio_cards.engine_view({'mug73_level_db': -4})['mug73_level_db'], -4)
        self.assertEqual(audio_cards.engine_view({'mug73_level_db': 40})['mug73_level_db'], 0)
        self.assertEqual(audio_cards.engine_view(None), audio_cards.ENGINE_DEFAULTS)
        self.assertFalse(audio_cards.engine_view({'mug73': 'true'})['mug73'])
        # JACK da solo (FluidSynth instradabile) o acceso comunque da Mug-73
        self.assertEqual([audio_cards.engine_view(s)['jack'] for s in ({'jack': True}, {'mug73': True}, {'jack': 1}, {})],
                         [True, True, False, False])

    def test_update_accepts_valid_fields_only(self):
        ok, e = audio_cards.engine_update({'mug73': True, 'audio_rate': 48000, 'jack_period': 256,
                                           'jack_periods': 2, 'mug73_outputs': '3,4', 'audio': 'x'})
        self.assertIsNone(e)
        self.assertEqual(ok, {'mug73': True, 'audio_rate': 48000, 'jack_period': 256, 'jack_periods': 2,
                              'mug73_outputs': '3,4'})
        self.assertEqual(audio_cards.engine_update({}), ({}, None))
        self.assertEqual(audio_cards.engine_update({'jack': False}), ({'jack': False}, None))
        for bad in ({'jack': 'yes'}, {'mug73': 1}, {'audio_rate': 32000}, {'jack_period': '128'}, {'jack_periods': True},
                    {'mug73_outputs': '4,3'}, {'mug73_outputs': '0,1'}, {'mug73_outputs': 3}):
            out, e = audio_cards.engine_update(bad)
            self.assertIsNone(out, bad)
            self.assertEqual(e[0], next(iter(bad)), bad)


if __name__ == '__main__':
    unittest.main()
