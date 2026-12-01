"""Cache degli eventi di riproduzione e della mappa lean (prestazioni sul Pi, 2026-12-02).

Preparare gli eventi costa ~180 ms sul Pi Zero 2 W e serializzare la mappa lean ~150 ms: entrambe stanno in
cache finche' il contenuto non cambia. Qui si prova che la cache NON resta vecchia (una nota in piu', un
cambio di tempo o di loop devono comparire) e che nel Record il prefisso del take non la invalida.
"""

import unittest

import helpers
from test_persistence_app import _AppCase


class PlaybackCacheTests(unittest.TestCase):

    def setUp(self):
        self.daw = helpers.make_daw()[0]
        for b in (0.0, 1.0, 2.0, 3.0):
            self.daw.add_note(0, 60, 100, b, 0.5)

    def test_events_are_cached_and_sorted(self):
        a, ka = self.daw._playback_events()
        b, kb = self.daw._playback_events()
        self.assertIs(a, b)
        self.assertEqual(ka, kb)
        self.assertEqual(len(a), 8)
        self.assertEqual([e[0] for e in a], sorted(e[0] for e in a))

    def test_edit_invalidates(self):
        a, _ = self.daw._playback_events()
        self.daw.add_note(1, 64, 100, 4.0, 0.5)
        b, _ = self.daw._playback_events()
        self.assertIsNot(a, b)
        self.assertEqual(len(b), len(a) + 2)

    def test_bpm_and_loop_invalidate(self):
        a, _ = self.daw._playback_events()
        self.daw.set_bpm(60)
        b, _ = self.daw._playback_events()
        self.assertIsNot(a, b)
        self.assertEqual(b[-1][0], 2 * a[-1][0])                 # stessi beat, secondi doppi
        self.daw.set_loop_points(1.0, 3.0)
        self.daw.loop_enabled = True
        c, _ = self.daw._playback_events()
        self.assertLess(len(c), len(b))
        full, _ = self.daw._playback_events(loop=False)          # il recupero manopole vede tutto
        self.assertEqual(len(full), len(b))

    def test_take_prefix_keeps_key_while_recording_grows_track(self):
        taking = {0: len(self.daw.tracks[0])}
        a, ka = self.daw._playback_events(taking=taking)
        self.daw.tracks[0].append((9.0, [0x90, 60, 100]))          # il take aggiunge eventi
        b, kb = self.daw._playback_events(taking=taking)
        self.assertIs(a, b)
        self.assertEqual(ka, kb)
        self.assertEqual(len(a), 8)                                # e il take in corso non si riascolta

    def test_warm_does_not_raise_and_fills_cache(self):
        self.daw._warm_playback(0.0)
        a, _ = self.daw._playback_events()
        self.assertEqual(len(a), 8)

    def test_chase_plan_cached_per_start(self):
        self.daw.tracks[0].insert(0, (0.0, [0xB0, 74, 33]))        # un CC-manopola prima delle note
        ev, key = self.daw._playback_events()
        t1 = self.daw._chase_todo(ev, 0.5, key)
        t2 = self.daw._chase_todo(ev, 0.5, key)
        self.assertIs(t1, t2)
        self.assertEqual(t1.get((0, 'cc', 74)), 33)


class LeanMapCacheTests(_AppCase):

    def setUp(self):
        super().setUp()
        self.daw = self.app.daw
        for b in (0.0, 1.0, 2.0):
            self.daw.add_note(0, 60, 100, b, 0.5)

    def get(self):
        r = self.client.get('/api/daw/full_note_map?lean=1')
        self.assertEqual(r.status_code, 200)
        return r

    def test_same_body_until_content_changes(self):
        a, b = self.get(), self.get()
        self.assertEqual(a.get_data(), b.get_data())
        self.assertEqual(len(a.get_json()['map']['tracks']['0']['notes'][0]), 3)     # [nota, inizio, fine]
        self.daw.add_note(0, 62, 100, 5.0, 0.5)
        c = self.get()
        self.assertNotEqual(a.get_data(), c.get_data())
        self.assertEqual(len(c.get_json()['map']['tracks']['0']['notes']), 4)
        self.assertEqual(c.get_json()['revision'], self.daw.revision)

    def test_non_lean_is_unchanged(self):
        r = self.client.get('/api/daw/full_note_map')
        self.assertEqual(len(r.get_json()['map']['tracks']['0']['notes'][0]), 6)


if __name__ == '__main__':
    unittest.main()
