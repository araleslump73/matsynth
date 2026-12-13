"""Griglia della mano dello strum "a tempo" (strum_clock.py): tempo e metro del brano, battuta per battuta."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import meter
import meter_map
import strum_clock as sc
import tempo_map

T120 = tempo_map.TempoMap.constant(120)


def mm(num, den=4, groups=None, changes=()):
    return meter_map.MeterMap(meter.normalize(num, den, groups), [(b, meter.normalize(*m)) for b, m in changes])


def hand(M, beats, tempo=T120, **kw):
    """Per ogni battito: 'D'/'U' + accento (0 battere, 1 gruppo, 2 debole, 3 levare)."""
    out = []
    for b in beats:
        s = sc.locate(b, tempo, M, **kw)
        out.append(('D' if s.down else 'U') + str(s.accent))
    return ' '.join(out)


def eighths(n):
    return [i * 0.5 for i in range(n)]


class GridTest(unittest.TestCase):
    def test_four_four_down_on_beats_up_on_offbeats(self):
        self.assertEqual(hand(mm(4), eighths(16)), 'D0 U3 D1 U3 D1 U3 D1 U3 D0 U3 D1 U3 D1 U3 D1 U3')

    def test_three_four_waltz(self):
        self.assertEqual(hand(mm(3), eighths(12)), 'D0 U3 D1 U3 D1 U3 D0 U3 D1 U3 D1 U3')

    def test_six_eight_groups_of_three(self):
        # due gruppi da tre crome: la mano riparte giu' a ogni gruppo
        self.assertEqual(hand(mm(6, 8), eighths(12)), 'D0 U2 U2 D1 U2 U2 D0 U2 U2 D1 U2 U2')
        self.assertEqual(hand(mm(6, 8), eighths(6), three=1), 'D0 D2 U2 D1 D2 U2')

    def test_seven_eight_follows_the_groups(self):
        self.assertEqual(hand(mm(7, 8), eighths(14)), 'D0 U2 D1 U2 D1 U2 U2 D0 U2 D1 U2 D1 U2 U2')   # 2+2+3
        # gruppi scelti dall'utente: 3+2+2
        self.assertEqual(hand(mm(7, 8, [3, 2, 2]), eighths(7)), 'D0 U2 U2 D1 U2 D1 U2')

    def test_meter_change_mid_song(self):
        # una battuta di 4/4 e poi 7/8: la griglia cambia con la battuta
        M = mm(4, 4, changes=[(1, (7, 8))])
        self.assertEqual(hand(M, eighths(8 + 7)), 'D0 U3 D1 U3 D1 U3 D1 U3 D0 U2 D1 U2 D1 U2 U2')
        s = sc.locate(4.0, T120, M)
        self.assertEqual((s.bar, s.slot, s.n_slots), (1, 0, 7))

    def test_note_just_before_the_downbeat_belongs_to_the_next_bar(self):
        M = mm(4, 4, changes=[(1, (7, 8))])
        s = sc.locate(3.93, T120, M)
        self.assertEqual((s.bar, s.slot, s.n_slots, s.down, s.accent), (1, 0, 7, True, sc.ACC_BAR))
        self.assertLess(s.err, 0)

    def test_human_error_snaps_to_the_closest_slot(self):
        for beat, slot in ((1.04, 2), (0.93, 2), (0.6, 1), (0.74, 1), (0.8, 2)):
            self.assertEqual(sc.locate(beat, T120, mm(4)).slot, slot, beat)

    def test_swing_moves_the_offbeats(self):
        M = mm(4)
        self.assertEqual(sc.locate(0.66, T120, M, swing=0.66).err, 0.0)
        self.assertAlmostEqual(sc.locate(0.5, T120, M, swing=0.66).err, 0.5 - 0.66, places=6)

    def test_sixteenths_and_triplets(self):
        M = mm(4)
        self.assertEqual(sc.locate(0.25, T120, M, subdiv=sc.SUBDIV_SIXTEENTH).slot, 1)
        self.assertEqual(sc.locate(1.0, T120, M, subdiv=sc.SUBDIV_SIXTEENTH).n_slots, 16)
        s = sc.locate(2 / 3, T120, M, subdiv=sc.SUBDIV_TRIPLET)
        self.assertEqual((s.slot, s.n_slots), (2, 12))
        self.assertAlmostEqual(s.err, 0, places=6)

    def test_sixteenth_meters_use_the_pulse(self):
        M = mm(5, 16)
        self.assertEqual(sc.locate(0.25, T120, M).slot_beats, 0.25)
        self.assertEqual(sc.locate(0.25, T120, M).n_slots, 5)

    def test_bpm_follows_the_tempo_map(self):
        T = tempo_map.TempoMap([(0, 120), (4, 90)])
        self.assertEqual(sc.locate(2, T, mm(4)).bpm, 120)
        self.assertEqual(sc.locate(4.5, T, mm(4)).bpm, 90)

    def test_decoders(self):
        self.assertEqual([sc.subdiv_of(v) for v in (0, 40, 70, 120)], [0, 1, 2, 3])
        self.assertEqual(sc.swing_of(0), 0.5)
        self.assertAlmostEqual(sc.swing_of(127), 0.75)


class LiveHandTest(unittest.TestCase):
    def info(self, bpm=120, num=4, den=4):
        return None, tempo_map.TempoMap.constant(bpm), mm(num, den), 0.0

    def test_first_strum_is_the_downbeat_then_the_grid_holds(self):
        h = sc.Hand()
        got = [h.slot_at(10.0 + i * 0.25, self.info()) for i in range(5)]       # crome a 120 BPM
        self.assertEqual([(s.slot, s.down) for s in got], [(0, True), (1, False), (2, True), (3, False), (4, True)])
        self.assertEqual(got[0].accent, sc.ACC_BAR)

    def test_a_pause_restarts_on_a_downbeat(self):
        h = sc.Hand()
        h.slot_at(10.0, self.info())
        h.slot_at(10.25, self.info())
        s = h.slot_at(20.0, self.info())
        self.assertEqual((s.bar, s.slot), (0, 0))

    def test_uses_the_bpm_and_meter_under_the_cursor(self):
        h = sc.Hand()
        s = [h.slot_at(5.0 + i * 60 / 90 / 2, self.info(bpm=90, num=7, den=8)) for i in range(8)]
        self.assertEqual([(x.bar, x.slot) for x in s][-2:], [(0, 6), (1, 0)])
        self.assertEqual(s[0].bpm, 90)

    def test_transport_position_wins_over_live_anchor(self):
        h = sc.Hand()
        info = (4.5, T120, mm(4), None)
        self.assertEqual((h.slot_at(1.0, info).bar, h.slot_at(1.0, info).slot), (1, 1))


if __name__ == '__main__':
    unittest.main()
