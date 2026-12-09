"""Equalizzatore: eq_link.py (valori e validazione). Le istanze e l'API stanno in test_fx_link.py e test_fx_api.py."""
import unittest

import helpers

import eq_link  # noqa: E402  (helpers mette home/matteo/matsynth_web in sys.path)


class PureTest(unittest.TestCase):
    def test_view_defaults_and_cleaning(self):
        self.assertEqual(eq_link.view({}), {'enabled': True, 'low': 0, 'mid': 0, 'high': 0})
        v = eq_link.view({'eq': {'low': 3, 'mid': 'x', 'high': 99, 'enabled': False}})
        self.assertEqual(v, {'enabled': False, 'low': 3, 'mid': 0, 'high': 0})       # valori non validi -> predefinito
        self.assertEqual(eq_link.view({'eq': {'low': -2.55}})['low'], -2.5)           # una cifra decimale
        self.assertEqual(eq_link.view({'eq': 'boh'}), eq_link.DEFAULT)

    def test_update_validation(self):
        self.assertEqual(eq_link.update({'low': 3, 'mid': -12, 'high': 12.0, 'save': False}),
                         ({'low': 3, 'mid': -12, 'high': 12}, None))
        for bad in ({}, [], {'low': 13}, {'low': True}, {'mid': None}, {'high': 'a'}, {'enabled': 1}, {'foo': 1}, {'save': True}):
            val, msg = eq_link.update(bad)
            self.assertIsNone(val, bad)
            self.assertTrue(msg)
        self.assertEqual(eq_link.update({'enabled': False}), ({'enabled': False}, None))


if __name__ == '__main__':
    unittest.main()
