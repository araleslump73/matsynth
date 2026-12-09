"""EQ e riverbero nel progetto (`sound.fx`): validazione in project_store.validate_fx."""
import unittest

import helpers  # noqa: F401  (sys.path verso home/matteo/matsynth_web)

import fx_link  # noqa: E402
import project_store as ps  # noqa: E402


def _fx(**over):
    fx = {'eq': {'enabled': True, 'low': 0, 'mid': -3.5, 'high': 2},
          'reverb': {'enabled': True, 'mix': 0.2, 'decay': 0.6, 'damp': 0.4, 'pre': 0.1, 'lowcut': 0.55}}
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


class ValidateFxV2Test(unittest.TestCase):
    def _v2(self, *insts):
        return {'v': 2, 'instances': list(insts)}

    def test_valid_blocks(self):
        ps.validate_fx(self._v2(), 'sound.fx')
        ps.validate_fx(fx_link.block([fx_link.make('eq1', 'eq', sources=['mug73'], out='fx:rev1'),
                                      fx_link.make('rev1', 'rev', mode='send', sends={'epiano': 0.3})]), 'sound.fx')

    def test_broken_blocks_fail(self):
        good = fx_link.block([fx_link.make('eq1', 'eq')])['instances'][0]
        for bad in ({'v': 1, 'instances': []}, {'v': 2}, {'v': 2, 'instances': 'x'},
                    self._v2(dict(good, id='zzz')),                                  # id che non e' di un tipo noto
                    self._v2(good, dict(good)),                                      # id doppio
                    self._v2(*[fx_link.make(f'rev{n}', 'rev') for n in range(1, 6)])):   # oltre i cinque riverberi
            with self.assertRaises(ps.ContractError, msg=str(bad)[:60]):
                ps.validate_fx(bad, 'sound.fx')


if __name__ == '__main__':
    unittest.main()
