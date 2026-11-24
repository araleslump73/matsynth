"""mug73_presets.py: stessa numerazione di mug73d (library.rs): MSB 0 fabbrica, MSB 1 i tuoi, LSB*128 + PC."""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import mug73_presets as mp  # noqa: E402

# Stesso esempio del test Rust `bank_select_and_program_change_load_presets` / `empty_slots_keep_the_numbers`.
FILE = {"format": "mug73-presets", "presets": [
    {"name": "A", "category": "X/Y", "values": {"cutoff": 0.1}},
    None,
    {"name": "C", "category": "X", "values": {"cutoff": 0.3}, "wheel": 0.5}]}


class PresetsTest(unittest.TestCase):
    def test_empty_slots_keep_the_numbers(self):
        slots = mp._slots(FILE)
        self.assertEqual(mp.find({0: slots, 1: slots}, 1, 0, 2)['name'], 'C')
        self.assertIsNone(mp.find({0: slots}, 0, 0, 1))
        self.assertIsNone(mp.find({0: slots}, 0, 1, 0))
        self.assertRaises(ValueError, mp._slots, [])

    def test_list_factory_then_yours(self):
        slots = mp._slots(FILE)
        big = [None] * 130 + [{"name": "Z", "values": {}}]
        lst = mp.sound_list(slots + big[:0], slots)
        self.assertEqual([(s['bank_msb'], s['program'], s['name'], s['category']) for s in lst],
                         [(0, 0, 'A', 'X/Y'), (0, 2, 'C', 'X'), (1, 0, 'A', 'I miei/X/Y'), (1, 2, 'C', 'I miei/X')])
        z = mp.sound_list(big, [])[0]
        self.assertEqual((z['bank_lsb'], z['program']), (1, 2))        # indice 130 = LSB 1, PC 2

    def test_user_file_missing_is_empty(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertEqual(mp.read_slots(os.path.join(tmp, 'nope.json')), [])
        p = os.path.join(tmp, 'u.json')
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(FILE, f)
        self.assertEqual(len(mp.read_slots(p)), 3)


if __name__ == '__main__':
    unittest.main()
