"""EQ e riverbero nel progetto (`sound.fx`): validazione in project_store.validate_fx."""
import unittest

import helpers  # noqa: F401  (sys.path verso home/matteo/matsynth_web)

import project_store as ps  # noqa: E402


def _fx(**over):
    fx = {'eq': {'enabled': True, 'low': 0, 'mid': -3.5, 'high': 2},
          'reverb': {'enabled': True, 'mix': 0.2, 'decay': 0.6, 'damp': 0.4, 'pre': 0.1}}
    fx.update(over)
    return fx


class ValidateFxTest(unittest.TestCase):
    def test_valid(self):
        ps.validate_fx(_fx(), 'sound.fx')

    def test_missing_block_fails(self):
        bad = _fx()
        del bad['reverb']
        with self.assertRaises(ps.ContractError):
            ps.validate_fx(bad, 'sound.fx')

    def test_eq_out_of_range_fails(self):
        bad = _fx()
        bad['eq']['low'] = 13
        with self.assertRaises(ps.ContractError) as cm:
            ps.validate_fx(bad, 'sound.fx')
        self.assertEqual(cm.exception.path, 'sound.fx.eq')

    def test_reverb_out_of_range_fails(self):
        bad = _fx()
        bad['reverb']['mix'] = 1.5
        with self.assertRaises(ps.ContractError) as cm:
            ps.validate_fx(bad, 'sound.fx')
        self.assertEqual(cm.exception.path, 'sound.fx.reverb')

    def test_enabled_must_be_bool(self):
        bad = _fx()
        bad['reverb']['enabled'] = 1
        with self.assertRaises(ps.ContractError):
            ps.validate_fx(bad, 'sound.fx')

    def test_unknown_key_fails(self):
        bad = _fx()
        bad['eq']['treble'] = 0
        with self.assertRaises(ps.ContractError):
            ps.validate_fx(bad, 'sound.fx')


if __name__ == '__main__':
    unittest.main()
