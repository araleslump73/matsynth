import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import amsynth_bank
import amsynth_params

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'amsynth_mini.bank')


class AmsynthBankTest(unittest.TestCase):
    def test_parse_reads_names_and_raw_values(self):
        with open(FIXTURE, encoding='utf-8') as f:
            parsed = amsynth_bank.parse(f.read())
        self.assertEqual([n for n, _ in parsed], ['Bass Test', 'Lead Test'])
        self.assertEqual(parsed[0][1]['filter_cutoff'], 0.0)

    def test_to_presets_ignores_volume_reverb_and_unknown(self):
        with open(FIXTURE, encoding='utf-8') as f:
            items = amsynth_bank.to_presets(amsynth_bank.parse(f.read()))
        self.assertEqual([i['id'] for i in items], ['f0', 'f1'])
        for it in items:
            self.assertEqual(set(it['values']), set(amsynth_params.CONTROLS))     # niente master_vol, riverbero, ignoti
        lead = items[1]['values']
        self.assertEqual(lead['keyboard_mode'], amsynth_params.position_cc('keyboard_mode', 2))
        self.assertEqual(lead['osc_mix'], 32)                                    # -0.5 su -1..1

    def test_tolerates_garbage(self):
        self.assertEqual(amsynth_bank.parse(''), [])
        parsed = amsynth_bank.parse('amSynth\n<parameter> x 1\n<preset> <name>\n<parameter> amp_attack nope\n<parameter> amp_decay 1')
        self.assertEqual(parsed, [('Preset 1', {'amp_decay': 1.0})])

    def test_read_missing_file_gives_no_presets(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(amsynth_bank.read(os.path.join(d, 'nope.bank')), [])

    def test_real_factory_bank_when_present(self):
        path = amsynth_bank.BANK_PATH
        if not os.path.exists(path):
            self.skipTest('banco di fabbrica non installato (build.sh)')
        self.assertGreaterEqual(len(amsynth_bank.read(path)), 26)


if __name__ == '__main__':
    unittest.main()
