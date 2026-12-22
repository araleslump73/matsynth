"""Le opzioni del batterista nella Band: scelte validate e tenute, cambi a band accesa senza riavvio."""

import time
import unittest

import helpers  # noqa: F401  (percorsi di import)
from test_persistence_app import _AppCase

import band_player  # noqa: E402


class BandDrumPlayerTests(unittest.TestCase):

    def test_settings_shift_the_sections(self):
        bp = band_player.BandPlayer(lambda t, m: None)
        bp.configure(drum_settings={'style': 'rock', 'complexity': 0.6})
        bp.set_drum_settings({'style': 'rock', 'drummer': 'anna', 'loudness': 0.25, 'fill': 0.0})
        self.assertEqual(bp.drum_settings['drummer'], 'anna')
        self.assertEqual(bp._sec_settings['verse']['loudness'], 0.25)
        self.assertEqual(bp._sec_settings['chorus']['loudness'], 0.5)
        self.assertEqual(bp._fill_auto['chorus']['fill'], 1.0)
        self.assertEqual(bp._sec_auto['intro']['drummer'], 'anna')


class BandDrumRouteTests(_AppCase):

    def tearDown(self):
        self.client.post('/api/band/live', json={'on': False})
        self.app._band_cfg.update(drums={}, style='rock')
        super().tearDown()

    def _post(self, **body):
        return self.client.post('/api/band/live', json=body)

    def test_patch_merge_reset_and_validation(self):
        body = self._post(drums={'drummer': 'luca', 'swing': 0.3, 'kit': {'toms': False}}).get_json()
        self.assertEqual((body['drums']['drummer'], body['drums']['complexity'], body['drums']['kit']['toms']),
                         ('luca', 0.6, False))
        body = self._post(drums={'pace': 'half', 'kit': {'percussion': False}}).get_json()
        self.assertEqual(body['drum_overrides']['kit'], {'toms': False, 'percussion': False})
        body = self._post(drums={'drummer': None}).get_json()
        self.assertNotIn('drummer', body['drum_overrides'])
        body = self._post(style='funk').get_json()                  # stile nuovo: il suo swing
        self.assertNotIn('swing', body['drum_overrides'])
        self.assertEqual(body['drum_overrides']['pace'], 'half')
        for bad in ({'fill': 2}, {'fill': True}, {'drummer': 'x'}, {'pace': []}, {'intro': 'none'},
                    {'kit': {'toms': 1}}, 'x'):
            self.assertEqual(self._post(drums=bad).status_code, 400, bad)

    def test_change_while_on_does_not_restart(self):
        self._post(on=True)
        bp = self.app._band_live['bp']
        body = self._post(drums={'loudness': 1.0}).get_json()
        self.assertIs(self.app._band_live['bp'], bp)
        self.assertEqual(body['drums']['loudness'], 1.0)
        for _ in range(100):
            if bp.drum_settings['loudness'] == 1.0:
                break
            time.sleep(0.02)
        self.assertEqual(bp.drum_settings['loudness'], 1.0)


if __name__ == '__main__':
    unittest.main()
