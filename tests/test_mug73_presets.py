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
        mine = mp.sound_list([], [{'name': 'M', 'category': 'Miei preset', 'values': {}}, {'name': 'N', 'category': 'Bassi', 'values': {}}])
        self.assertEqual([m['category'] for m in mine], ['I miei', 'I miei/Bassi'])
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


def E(name, cut=0.5):
    return {'name': name, 'category': 'I miei', 'values': {'cutoff': cut}}


class UserSlotsTest(unittest.TestCase):
    def test_names_keep_their_slot_deleted_leave_a_hole_new_go_last(self):
        old = mp._slots({'presets': [E('A'), E('B'), E('C')]})
        slots, e = mp.merge_user_slots(old, [E('C', 0.9), E('A'), E('D')])
        self.assertIsNone(e)
        self.assertEqual([s and s['name'] for s in slots], ['A', None, 'C', 'D'])
        self.assertEqual(slots[2]['values']['cutoff'], 0.9)
        # il buco resta anche in fondo: un preset nuovo non prende il numero di uno cancellato
        slots2, _ = mp.merge_user_slots(slots, [E('A'), E('C')])
        self.assertEqual([s and s['name'] for s in slots2], ['A', None, 'C', None])
        slots3, _ = mp.merge_user_slots(slots2, [E('A'), E('C'), E('Z')])
        self.assertEqual([s and s['name'] for s in slots3], ['A', None, 'C', None, 'Z'])

    def test_bad_entries_refused(self):
        for bad in (None, [{'name': ''}], [{'name': 'x', 'values': {'a': 'y'}}], [{'name': 'x', 'values': {}}],
                    [{'name': 'x', 'values': {'a': True}}]):
            self.assertIsNone(mp.merge_user_slots([], bad)[0], bad)
        c = mp.clean_entry({'name': ' Mio ', 'values': {'a': 1}, 'wheel': 2, 'pattern': [[60, 1, 0, 0]], 'x': 1})
        self.assertEqual(c, {'name': 'Mio', 'category': '', 'values': {'a': 1}, 'pattern': [[60, 1, 0, 0]]})
