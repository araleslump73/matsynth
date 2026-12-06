"""Batterista su tutti i metri (fase 2, docs/proposte/metro-libero.md): battute a mattoncini da 2, 3 e 4
movimenti fatte col materiale che c'e' gia' (drum_db.style_db con `bricks`)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import drum_db  # noqa: E402
import drum_patterns as P  # noqa: E402


def lanes_at(bar, lane):
    return sorted(round(h[0], 3) for h in bar if h[1] == lane)


class BrickMaterialTest(unittest.TestCase):
    def test_every_style_builds_every_brick_layout(self):
        for style in P.STYLES:
            for bricks, mode in (((2,), 'plain'), ((3, 2), 'plain'), ((4, 3), 'plain'), ((4, 4, 3), 'straight'),
                                 ((3,), 'compound'), ((4,), 'compound'), ((3, 2), 'compound')):
                db = drum_db.style_db(style, sum(bricks), bricks=bricks, mode=mode)
                self.assertEqual(len(db['levels']), 3)
                self.assertTrue(db['fills'], (style, bricks, mode))
                for level in db['levels']:
                    for groove in level:
                        self.assertEqual(len(groove['hits']), groove['bars'])
                        for bar in groove['hits']:
                            self.assertTrue(bar)
                            self.assertTrue(all(0 <= h[0] < sum(bricks) - 1e-9 for h in bar), (style, bricks))
                self.assertTrue(all(f['beats'] <= sum(bricks) for f in db['fills']))

    def test_bricks_put_the_written_material_in_a_row(self):
        db = drum_db.style_db('rock', 5, bricks=(3, 2))
        bar = db['levels'][1][0]['hits'][0]
        self.assertEqual(lanes_at(bar, 'k'), [0.0, 3.0])            # cassa all'inizio di ogni mattoncino
        self.assertEqual(lanes_at(bar, 's'), [1.0, 2.0, 4.0])       # valzer (2 e 3) + meta' groove in 4 (2)
        self.assertEqual(db['grid'], 4)
        self.assertEqual(db['swing_unit'], P.STYLES['rock']['swing_unit'])

    def test_twelve_eight_afro_plays_the_whole_bell_pattern(self):
        db = drum_db.style_db('afrobeat', 4, bricks=(4,), mode='compound')
        bar = db['levels'][0][0]['hits'][0]
        eighths = [round(p * 3) for p in lanes_at(bar, 'b')]       # in terzine: 3 crome per movimento
        self.assertEqual(eighths, [0, 2, 4, 5, 7, 9, 11])
        self.assertEqual((db['grid'], db['swing_unit']), (3, None))

    def test_twelve_eight_shuffle_uses_the_written_triplet_groove(self):
        db = drum_db.style_db('blues', 4, bricks=(4,), mode='compound')
        self.assertEqual(db['levels'], drum_db.style_db('blues', 4)['levels'])

    def test_straight_eighths_have_no_swing(self):
        self.assertIsNone(drum_db.style_db('hiphop', 7, bricks=(4, 3), mode='straight')['swing_unit'])

    def test_straight_styles_in_triplets_get_triplet_fills(self):
        db = drum_db.style_db('rock', 4, bricks=(4,), mode='compound')
        self.assertTrue(all(f['div'] in (3, 6) for f in db['fills']))

    def test_plain_meters_are_unchanged(self):
        for style in P.STYLES:
            self.assertIsNone(drum_db.style_db(style, 4)['bricks'])
            self.assertIsNone(drum_db.style_db(style, 3, '68')['bricks'])


if __name__ == '__main__':
    unittest.main()
