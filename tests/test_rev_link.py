"""Riverbero: rev_link.py (valori e validazione). Le istanze e l'API stanno in test_fx_link.py e test_fx_api.py."""
import unittest

import helpers

import rev_link  # noqa: E402  (helpers mette home/matteo/matsynth_web in sys.path)


class PureTest(unittest.TestCase):
    def test_view_defaults_and_cleaning(self):
        self.assertEqual(rev_link.view({}), {'enabled': False, 'mix': 0.15, 'decay': 0.5, 'damp': 0.5, 'pre': 0.25, 'lowcut': 0.55})   # spento di fabbrica
        v = rev_link.view({'reverb': {'mix': 0.3, 'decay': 'x', 'damp': 7, 'enabled': True}})
        self.assertEqual(v, {'enabled': True, 'mix': 0.3, 'decay': 0.5, 'damp': 0.5, 'pre': 0.25, 'lowcut': 0.55})       # non valido -> predefinito
        self.assertEqual(rev_link.view({'reverb': 'boh'}), rev_link.DEFAULT)

    def test_update_validation(self):
        self.assertEqual(rev_link.update({'mix': 0.2, 'decay': 1, 'damp': 0, 'save': False}),
                         ({'mix': 0.2, 'decay': 1.0, 'damp': 0.0}, None))
        self.assertEqual(rev_link.update({'pre': 0.5}), ({'pre': 0.5}, None))
        self.assertEqual(rev_link.update({'lowcut': 0.3}), ({'lowcut': 0.3}, None))
        for bad in ({}, [], {'mix': 1.1}, {'mix': -0.1}, {'mix': True}, {'decay': None}, {'damp': 'a'}, {'pre': 2}, {'lowcut': -1}, {'lowcut': 'x'}, {'enabled': 1}, {'foo': 1}, {'save': True}):
            val, msg = rev_link.update(bad)
            self.assertIsNone(val, bad)
            self.assertTrue(msg)
        self.assertEqual(rev_link.update({'enabled': True}), ({'enabled': True}, None))


if __name__ == '__main__':
    unittest.main()
