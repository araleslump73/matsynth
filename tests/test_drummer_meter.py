"""Batterista e metro libero (docs/proposte/metro-libero.md): 4/4, 3/4, 2/2 e 6/8 col materiale scritto, gli altri
metri a mattoncini (fase 2); nei metri che non sa suonare (battute da una pulsazione) le clip restano com'erano e
tornano a seguire il brano appena si torna a un metro supportato."""

import unittest

from helpers import make_daw

import drum_db
import drummer
from test_persistence_app import _AppCase

CH = 9


class DrumMeterTest(unittest.TestCase):
    def test_drum_meter(self):
        plain = lambda bar, feel=None: drummer.DrumShape(bar, feel, None, 1.0, 'plain')  # noqa: E731
        self.assertEqual(drummer.drum_meter(4, 4), plain(4))
        self.assertEqual(drummer.drum_meter(4, 4, [2, 2]), plain(4))
        self.assertEqual(drummer.drum_meter(2, 2), plain(4))
        self.assertEqual(drummer.drum_meter(3, 4), plain(3))
        self.assertEqual(drummer.drum_meter(6, 8), plain(3, '68'))
        self.assertEqual(drummer.drum_meter(6, 8, [2, 2, 2]), plain(3))
        for args in ((1, 4), (1, 8), (1, 16), (0, 4), (4, 3), (17, 4)):
            self.assertIsNone(drummer.drum_meter(*args), args)

    def test_six_eight_uses_the_six_eight_families(self):
        self.assertEqual(drum_db.family3('rock'), 'waltz')
        self.assertEqual(drum_db.family3('rock', '68'), 'sixeight')
        self.assertEqual(drum_db.family3('afrobeat', '68'), 'afro68')
        self.assertEqual(drum_db.family3('metal', '68'), 'sixeight')
        self.assertEqual(drum_db.style_db('rock', 4, '68'), drum_db.style_db('rock', 4))     # in 4 il feel non conta
        self.assertNotEqual(drummer.generate({'style': 'rock', 'seed': 1}, 0, 12, 3, feel='68'),
                            drummer.generate({'style': 'rock', 'seed': 1}, 0, 12, 3))


class DrumClipMeterTest(unittest.TestCase):
    def setUp(self):
        self.daw = make_daw()[0]
        res = self.daw.set_drum_clip(CH, start_beat=0, end_beat=12, drums={'style': 'rock'})
        self.assertIsNotNone(res, self.daw.last_error)
        self.cid = res['clip']['id']

    def settings(self):
        return next(c for c in self.daw.get_clips(CH) if c['id'] == self.cid)['drums']

    def test_six_eight_regenerates_with_the_six_eight_feel(self):
        self.assertTrue(self.daw.set_time_signature(6, 8))
        self.assertEqual(self.daw.tracks[CH], drummer.generate(self.settings(), 0, 12, 3, self.daw.bpm, feel='68'))
        self.assertTrue(self.daw.get_state()['drums_meter'])

    def test_unsupported_meter_keeps_the_notes_and_comes_back(self):
        four = list(self.daw.tracks[CH])
        self.assertTrue(self.daw.set_time_signature(1, 4))
        self.assertEqual(self.daw.tracks[CH], four)                  # non rigenerate
        self.assertFalse(self.daw.get_state()['drums_meter'])
        self.daw.rename_track(CH, 'Batteria')                        # altre modifiche: restano
        self.assertEqual(self.daw.tracks[CH], four)
        self.assertTrue(self.daw.set_time_signature(3))
        self.assertEqual(self.daw.tracks[CH], drummer.generate(self.settings(), 0, 12, 3, self.daw.bpm))
        self.daw.set_time_signature(1, 8)
        self.daw.set_time_signature(4)
        self.assertEqual(self.daw.tracks[CH], four)                  # di nuovo in 4/4: come all'inizio

    def test_unsupported_meter_refuses_new_and_changed_drum_clips(self):
        self.daw.set_time_signature(1, 4)
        rev = self.daw.revision
        self.assertIsNone(self.daw.add_drum_track(CH))
        self.assertEqual(self.daw.last_error['code'], 'DRUM_METER')
        self.assertEqual(self.daw.last_error['details'], {'meter': '1/4'})
        self.assertIsNone(self.daw.set_drum_clip(CH, clip_id=self.cid, drums={'style': 'pop'}))
        self.assertIsNone(self.daw.set_drum_clip(CH, start_beat=20, end_beat=24))
        self.assertEqual(self.daw.revision, rev)
        self.assertTrue(self.daw.convert_drum_clip(CH, self.cid))     # Converti in MIDI resta possibile

    def test_add_drum_track_in_six_eight_uses_three_beat_bars(self):
        self.daw.set_time_signature(6, 8)
        self.daw.add_note(0, 60, 100, 1.0, 0.5)
        res = self.daw.add_drum_track(5, bars=2)
        self.assertIsNotNone(res, self.daw.last_error)
        self.assertEqual((res['clip']['start_beat'], res['clip']['end_beat']), (0.0, 6.0))


class DrumMeterRouteTest(_AppCase):
    def test_add_drum_track_route_refused_with_409(self):
        self.app.daw.set_time_signature(1, 4)
        r = self.client.post('/api/daw/drummer/track', json={'channel': CH})
        self.assertEqual((r.status_code, self._code(r)), (409, 'DRUM_METER'), r.get_json())


if __name__ == '__main__':
    unittest.main()
