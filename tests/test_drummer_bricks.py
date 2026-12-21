"""Batterista su tutti i metri (fase 2, docs/proposte/metro-libero.md): battute a mattoncini da 2, 3 e 4
movimenti fatte col materiale che c'e' gia' (drum_db.style_db con `bricks`)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import drum_db  # noqa: E402
import drum_patterns as P  # noqa: E402
import drummer  # noqa: E402
from helpers import make_daw  # noqa: E402

CH = 9
SIMPLE = {'style': 'rock', 'seed': 4, 'intro': 'none', 'ending': 'none', 'fill': 0.0, 'complexity': 0.3,
          'humanizer': 0.0}


def onsets(events, note=None):
    return [b for b, d in events if d[0] & 0xF0 == 0x90 and (note is None or d[1] == note)]


def lanes_at(bar, lane):
    return sorted(round(h[0], 3) for h in bar if h[1] == lane)


class BrickMaterialTest(unittest.TestCase):
    def test_every_style_builds_every_brick_layout(self):
        for style in P.STYLES:
            for bricks, mode in (((2,), 'plain'), ((3, 2), 'plain'), ((4, 3), 'plain'), ((4, 4, 3), 'straight'),
                                 ((3,), 'compound'), ((4,), 'compound'), ((3, 2), 'compound')):
                db = drum_db.style_db(style, sum(bricks), bricks=bricks, mode=mode)
                self.assertEqual(len(db['ladder']), 6)
                self.assertTrue(db['fills'], (style, bricks, mode))
                for groove in db['ladder']:
                    self.assertEqual(len(groove['hits']), groove['bars'])
                    for bar in groove['hits']:
                        self.assertTrue(bar)
                        self.assertTrue(all(0 <= h[0] < sum(bricks) - 1e-9 for h in bar), (style, bricks))
                self.assertTrue(all(f['beats'] <= sum(bricks) for f in db['fills']))

    def test_bricks_put_the_written_material_in_a_row(self):
        db = drum_db.style_db('rock', 5, bricks=(3, 2))
        bar = db['ladder'][0]['hits'][0]
        self.assertEqual(lanes_at(bar, 'k'), [0.0, 2.0, 3.0])       # 1-2-3 del groove in 4 + meta' groove
        self.assertEqual(lanes_at(bar, 's'), [1.0, 4.0])            # niente valzer (rullante sul 2 e sul 3)
        self.assertEqual(db['grid'], 4)
        self.assertEqual(db['swing_unit'], P.STYLES['rock']['swing_unit'])

    def backbeat(self, style, bricks, mode='straight', rung=0):
        bar = drum_db.style_db(style, sum(bricks), bricks=bricks, mode=mode)['ladder'][rung]['hits'][0]
        return lanes_at(bar, 'k'), lanes_at(bar, 's')

    def test_eighth_meters_play_the_groove_at_its_own_speed(self):
        # Un quarto del groove = due crome, cassa e rullante a turno sui gruppi (niente mazurca).
        cases = {(4, 3): ([0.0, 4.0], [2.0, 6.0]),                 # 7/8 2+2+3: K . S . K . S
                 (3, 2, 2): ([0.0, 5.0], [3.0]),                    # 7/8 3+2+2: K . . S . K .
                 (2, 3): ([0.0], [2.0]),                            # 5/8 2+3:   K . S . .
                 (3, 2): ([0.0], [3.0]),                            # 5/8 3+2:   K . . S .
                 (4, 2, 3): ([0.0, 4.0], [2.0, 6.0]),              # 9/8:       K . S . K . S . .
                 (4, 4, 3): ([0.0, 4.0, 8.0], [2.0, 6.0, 10.0])}   # 11/8:      K . S . K . S . K . S
        for bricks, want in cases.items():
            self.assertEqual(self.backbeat('rock', bricks), want, bricks)

    def test_eighth_meters_keep_the_hats_on_every_eighth(self):
        bar = drum_db.style_db('rock', 7, bricks=(4, 3), mode='straight')['ladder'][0]['hits'][0]
        self.assertEqual(lanes_at(bar, 'h'), [float(i) for i in range(7)])

    def test_styles_sound_different_in_seven_eight(self):
        # Al gradino 0 l'essenziale e' simile in molti stili dritti (cassa, rullante, ottavi): dal 3 ognuno ha il suo.
        prints = set()
        for style in P.STYLES:
            bar = drum_db.style_db(style, 7, bricks=(4, 3), mode='straight')['ladder'][3]['hits'][0]
            prints.add(tuple(sorted((round(h[0], 3), h[1]) for h in bar)))
        self.assertGreaterEqual(len(prints), len(P.STYLES) - 1)
        funk = drum_db.style_db('funk', 7, bricks=(4, 3), mode='straight')['ladder'][5]['hits'][0]
        self.assertTrue(any(h[1] in ('k', 's') and h[0] % 1 for h in funk))   # sedicesimi del funk

    def test_seven_four_is_not_a_waltz(self):
        kicks, snares = self.backbeat('rock', (4, 3), mode='plain')
        self.assertEqual(snares, [1.0, 3.0, 5.0])                   # K S K S | K S K
        self.assertEqual(kicks, [0.0, 2.0, 4.0, 6.0])

    def test_twelve_eight_afro_plays_the_whole_bell_pattern(self):
        db = drum_db.style_db('afrobeat', 4, bricks=(4,), mode='compound')
        bar = db['ladder'][0]['hits'][0]
        eighths = [round(p * 3) for p in lanes_at(bar, 'b')]       # in terzine: 3 crome per movimento
        self.assertEqual(eighths, [0, 2, 4, 5, 7, 9, 11])
        self.assertEqual((db['grid'], db['swing_unit']), (3, None))

    def test_twelve_eight_shuffle_uses_the_written_triplet_groove(self):
        db = drum_db.style_db('blues', 4, bricks=(4,), mode='compound')
        self.assertEqual(db['ladder'], drum_db.style_db('blues', 4)['ladder'])

    def test_straight_eighths_have_no_swing(self):
        self.assertIsNone(drum_db.style_db('hiphop', 7, bricks=(4, 3), mode='straight')['swing_unit'])

    def test_straight_styles_in_triplets_get_triplet_fills(self):
        db = drum_db.style_db('rock', 4, bricks=(4,), mode='compound')
        self.assertTrue(all(f['div'] in (3, 6) for f in db['fills']))

    def test_plain_meters_are_unchanged(self):
        for style in P.STYLES:
            self.assertIsNone(drum_db.style_db(style, 4)['bricks'])
            self.assertIsNone(drum_db.style_db(style, 3, '68')['bricks'])


class DrumShapeTest(unittest.TestCase):
    def shape(self, *args):
        sh = drummer.drum_meter(*args)
        return sh.bricks, sh.scale, sh.mode, sh.bar_beats

    def test_quarter_meters_are_bricks_of_quarters(self):
        self.assertEqual(self.shape(2, 4), ((2,), 1.0, 'plain', 2.0))
        self.assertEqual(self.shape(5, 4), ((3, 2), 1.0, 'plain', 5.0))
        self.assertEqual(self.shape(7, 4), ((4, 3), 1.0, 'plain', 7.0))
        self.assertEqual(self.shape(9, 4), ((4, 3, 2), 1.0, 'plain', 9.0))
        self.assertEqual(self.shape(5, 4, [2, 3]), ((2, 3), 1.0, 'plain', 5.0))     # i gruppi scelti a mano
        self.assertEqual(self.shape(3, 2), ((4, 2), 1.0, 'plain', 6.0))

    def test_eighth_meters_count_eighths_or_dotted_quarters(self):
        self.assertEqual(self.shape(5, 8), ((2, 3), 0.5, 'straight', 2.5))
        self.assertEqual(self.shape(7, 8), ((4, 3), 0.5, 'straight', 3.5))          # 2+2+3
        self.assertEqual(self.shape(7, 8, [3, 2, 2]), ((3, 2, 2), 0.5, 'straight', 3.5))
        self.assertEqual(self.shape(11, 8), ((4, 4, 3), 0.5, 'straight', 5.5))
        self.assertEqual(self.shape(9, 8), ((3,), 1.5, 'compound', 4.5))
        self.assertEqual(self.shape(12, 8), ((4,), 1.5, 'compound', 6.0))
        self.assertEqual(self.shape(7, 16), ((4, 3), 0.25, 'straight', 1.75))

    def test_bar_beats_match_the_meter(self):
        import meter
        for num in range(2, 17):
            for den in (2, 4, 8, 16):
                sh = drummer.drum_meter(num, den)
                self.assertIsNotNone(sh, (num, den))
                self.assertAlmostEqual(sh.bar_beats, meter.bar_beats(num, den), msg=(num, den))
                self.assertEqual(sum(sh.bricks or (sh.bar,)), sh.bar)


class GenerateInTest(unittest.TestCase):
    def test_plain_meters_are_generate(self):
        sh = drummer.drum_meter(3, 4)
        self.assertEqual(drummer.generate_in(sh, SIMPLE, 0, 12, 100), drummer.generate(SIMPLE, 0, 12, 3, 100))

    def test_every_meter_stays_inside_the_clip(self):
        for args in ((2, 4), (5, 4), (7, 4), (3, 2), (5, 8), (7, 8), (9, 8), (12, 8), (15, 8), (7, 16), (12, 16)):
            sh = drummer.drum_meter(*args)
            for style in ('rock', 'jazz', 'afrobeat', 'gospel'):
                for pace in ('half', 'normal', 'double'):
                    s = {'style': style, 'pace': pace, 'intro': 'always', 'ending': 'always', 'fill': 0.9,
                         'complexity': 0.9, 'seed': 3}
                    end = sh.bar_beats * 6
                    ev = drummer.generate_in(sh, s, 0.5, end, 120)
                    self.assertTrue(ev, (args, style, pace))
                    self.assertTrue(all(0.5 - 1e-6 <= b <= end for b, _d in ev), (args, style, pace))

    def test_every_bar_starts_with_the_kick(self):
        for args in ((5, 4), (7, 8), (12, 8), (9, 8), (11, 8)):
            sh = drummer.drum_meter(*args)
            kicks = onsets(drummer.generate_in(sh, SIMPLE, 0, sh.bar_beats * 4, 120), drummer.KICK)
            for bar in range(4):
                self.assertTrue(any(abs(k - bar * sh.bar_beats) < 0.02 for k in kicks), (args, bar, kicks))

    def test_seven_eight_keeps_cymbals_on_the_eighths(self):
        sh = drummer.drum_meter(7, 8)
        ev = drummer.generate_in(sh, SIMPLE, 0, 14, 120)
        hats = onsets(ev, drummer.HAT_CLOSED) + onsets(ev, drummer.RIDE)
        self.assertTrue(hats)
        self.assertTrue(all(abs(b * 2 - round(b * 2)) < 0.02 for b in hats), hats)
        # 2+2+3 alla velocita' vera: K . S . K . S (cassa sulla 1a e 5a croma, rullante sulla 3a e 7a)
        kicks = {round(b * 2) for b in onsets(ev, drummer.KICK) if 3.5 <= b < 7}
        snares = sorted({round(b * 2) for b in onsets(ev, drummer.SNARE) if 3.5 <= b < 7})
        self.assertTrue({7, 11} <= kicks, kicks)
        self.assertEqual(snares, [9, 13])

    def test_twelve_eight_shuffle_is_on_eighths(self):
        sh = drummer.drum_meter(12, 8)
        ev = drummer.generate_in(sh, dict(SIMPLE, style='blues', rolls=0.0), 0, 24, 90)
        self.assertTrue(all(abs(b * 2 - round(b * 2)) < 0.03 for b in onsets(ev)))

    def test_humanizer_is_in_milliseconds_of_the_song(self):
        loose = dict(SIMPLE, humanizer=1.0, style='funk')
        for args in ((7, 8), (12, 8)):
            sh = drummer.drum_meter(*args)
            tight = onsets(drummer.generate_in(sh, dict(loose, humanizer=0.0), 0, sh.bar_beats * 4, 120))
            free = onsets(drummer.generate_in(sh, loose, 0, sh.bar_beats * 4, 120))
            worst = max(min(abs(f - t) for t in tight) for f in free)
            self.assertLess(worst * 60 / 120, 0.02, args)           # meno di 20 ms anche negli ottavi


class DrumClipBricksTest(unittest.TestCase):
    def setUp(self):
        self.daw = make_daw()[0]

    def test_seven_eight_clip_plays_the_brick_drummer(self):
        res = self.daw.set_drum_clip(CH, start_beat=0, end_beat=14, drums={'style': 'rock'})
        self.assertIsNotNone(res, self.daw.last_error)
        self.assertTrue(self.daw.set_time_signature(7, 8))
        self.assertTrue(self.daw.get_state()['drums_meter'])
        drums = next(c for c in self.daw.get_clips(CH) if c['id'] == res['clip']['id'])['drums']
        self.assertEqual(self.daw.tracks[CH], drummer.generate_in(drummer.drum_meter(7, 8), drums, 0, 14,
                                                                  self.daw.bpm, channel=CH))

    def test_add_drum_track_uses_the_bar_of_the_meter(self):
        self.daw.set_time_signature(7, 8)
        self.daw.add_note(0, 60, 100, 1.0, 0.5)
        res = self.daw.add_drum_track(5, bars=2)
        self.assertIsNotNone(res, self.daw.last_error)
        self.assertEqual((res['clip']['start_beat'], res['clip']['end_beat']), (0.0, 7.0))

    def test_following_the_music_in_seven_eight(self):
        # La band suona crome fino a 10.5 (la prima croma della quarta battuta): il finale cade li'.
        self.daw.set_time_signature(7, 8)
        for i in range(22):
            self.daw.add_note(0, 48 if i % 2 else 60, 100, i * 0.5, 0.4)
        self.assertIsNotNone(self.daw.set_drum_clip(CH, start_beat=0, end_beat=14,
                                                    drums={'style': 'rock', 'humanizer': 0}), self.daw.last_error)
        crashes = onsets(self.daw.tracks[CH], drummer.CRASH) + onsets(self.daw.tracks[CH], drummer.CRASH_2)
        self.assertTrue(any(abs(b - 10.5) < 0.02 for b in crashes), crashes)
        self.assertFalse([b for b in onsets(self.daw.tracks[CH]) if b > 10.5 + 0.02 and b < 14 - 1e-6
                          and b not in crashes], 'dopo il finale niente groove')


if __name__ == '__main__':
    unittest.main()
