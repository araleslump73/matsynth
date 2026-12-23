import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import amsynth_params
import epiano_params
import guitar_params
import mellotron_params
import organ_presets
import solina_params
import sound_marks as sm


class FactoryOrderTest(unittest.TestCase):
    """I brani salvati puntano ai preset di fabbrica per POSIZIONE: gli elenchi crescono solo in coda."""

    def test_prefix_is_fixed(self):
        fixed = {
            'epiano': (['default', 'bright', 'mellow', 'autopan', 'tremolo'], [p['id'] for p in epiano_params.PRESETS]),
            'solina': (['strings', 'violin', 'viola', 'cello', 'full'], [p['id'] for p in solina_params.PRESETS]),
            'mellotron': (['violins', 'flute', 'choir', 'stchoir', 'brass', 'worn'],
                          [p['id'] for p in mellotron_params.PRESETS]),
            'amsynth': (['init'], [p['id'] for p in amsynth_params.PRESETS]),
            'cguitar': (['nylon', 'dark', 'flamenco', 'arpeggio', 'pick'],
                        [p['id'] for p in guitar_params.MODELS['cguitar'].PRESETS]),
            'organ': (['f:%d' % i for i in range(1, 65)], list(organ_presets.FACTORY)),
        }
        for name, (want, have) in fixed.items():
            self.assertEqual(have[:len(want)], want, name)


class NumberingTest(unittest.TestCase):
    IDS = ['a', 'b', 'c']

    def test_factory_round_trip(self):
        self.assertEqual(sm.number('solina', 'c', self.IDS), (0, 0, 2))
        self.assertEqual(sm.preset_id('solina', 0, 0, 2, self.IDS), 'c')

    def test_user_beyond_127(self):
        self.assertEqual(sm.number('epiano', 'u:300', self.IDS), (1, 2, 44))
        self.assertEqual(sm.preset_id('epiano', 1, 2, 44, self.IDS), 'u:300')

    def test_unknown(self):
        self.assertIsNone(sm.number('epiano', 'zz', self.IDS))
        self.assertIsNone(sm.preset_id('epiano', 0, 0, 3, self.IDS))
        self.assertIsNone(sm.preset_id('epiano', 5, 0, 0, self.IDS))

    def test_missing_bank_is_factory(self):
        self.assertEqual(sm.preset_id('organ', None, None, 1, self.IDS), 'b')

    def test_dx7(self):
        banks = ['rom1a', 'rom1b', 'vrc101']
        self.assertEqual(sm.dx7_number(banks, 'vrc101', 7), (0, 2, 7))
        self.assertEqual(sm.dx7_target(banks, 0, 2, 7), {'bank': 'vrc101', 'voice': 7})
        self.assertIsNone(sm.dx7_target(banks, 0, 3, 0))
        self.assertIsNone(sm.dx7_target(banks, 0, 0, 40))

    def test_choices(self):
        c = sm.choices('solina', [{'id': 'b', 'name': 'B'}, {'id': 'u:4', 'name': 'Mio'}, {'id': 'x'}], self.IDS)
        self.assertEqual(c, [{'name': 'B', 'msb': 0, 'lsb': 0, 'pc': 1, 'user': False},
                             {'name': 'Mio', 'msb': 1, 'lsb': 0, 'pc': 4, 'user': True}])


class MarksTest(unittest.TestCase):
    def test_marks_with_bank(self):
        ev = [(0.0, bytes((0x90, 60, 100)))] + [(4.0, b) for b in sm.change_bytes(2, 1, 0, 5)] \
            + [(8.0, bytes((0xC2, 9)))]
        m = sm.marks(ev)
        self.assertEqual([(x['beat'], x['msb'], x['lsb'], x['pc'], x['index']) for x in m],
                         [(4.0, 1, 0, 5, 3), (8.0, 1, 0, 9, 4)])


if __name__ == '__main__':
    unittest.main()
