"""Il batterista suona solo cio' che una persona puo' suonare: niente note doppie, al massimo due mani e due
piedi, nessuna mano che ripete piu' in fretta di ~14 colpi al secondo."""
import collections
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import drum_patterns as P  # noqa: E402
import drummer  # noqa: E402

SAME_S = 0.010                  # due colpi sulla stessa nota
HAND_S = 0.070 - 0.002          # una mano; due millisecondi di arrotondamento
SIMUL_S = 0.015
METERS = ((4, 4), (3, 4), (6, 8), (5, 4), (7, 8))
BPMS = (60, 120, 200, 240)


def violations(events, bpm):
    """Cio' che una persona non puo' suonare, da una lista di eventi (beat, [status, nota, velocity])."""
    spb = 60.0 / bpm
    ons = sorted((b * spb, d[1], d[2]) for b, d in events if d[0] & 0xF0 == 0x90)
    out = []
    last = {}
    for t, n, v in ons:
        if n in last and t - last[n] < SAME_S:
            out.append(('double', t, n))
        last[n] = t
    sounding = collections.Counter()
    for b, d in sorted(events, key=lambda e: (e[0], 0 if e[1][0] & 0xF0 == 0x80 else 1)):
        kind = d[0] & 0xF0
        if kind == 0x90:
            sounding[d[1]] += 1
            if sounding[d[1]] > 1:
                out.append(('overlap', b * spb, d[1]))
        elif kind == 0x80:
            sounding[d[1]] -= 1
    # I flam e i drag (ghost subito prima del colpo sulla stessa nota) non contano come colpi.
    main = [(t, n) for i, (t, n, v) in enumerate(ons)
            if not (v <= 30 and any(n2 == n and 0 < t2 - t < 0.045 for t2, n2, _ in ons[i + 1:i + 6]))]
    snares = [t for t, n in main if n in (drummer.SNARE, drummer.RIM)]
    hands = [(t, n) for t, n in main if n in drummer._KIT and n not in drummer._FEET and n != drummer.CLAP]
    # Il clap sopra il rullante e' lo stesso colpo.
    hands += [(t, n) for t, n in main if n == drummer.CLAP and not any(abs(t - x) < SIMUL_S for x in snares)]
    hands.sort()
    for a, c in zip(hands, hands[2:]):
        if c[0] - a[0] < HAND_S:
            out.append(('hands', a[0], (a[1], c[1])))
    kicks = [t for t, n in main if n in drummer._KICKS]
    for a, b in zip(kicks, kicks[1:]):
        if b - a < SIMUL_S:
            out.append(('feet', a, 'kk'))
    for t, n in main:
        if n == drummer.HAT_OPEN:
            for t2, n2 in main:
                if n2 in (drummer.HAT_CLOSED, drummer.HAT_PEDAL) and abs(t2 - t) < SIMUL_S:
                    out.append(('hat', t, (n, n2)))
    return out


class UnitTest(unittest.TestCase):
    def limbs(self, notes, bpm=120, double=False):
        """notes: [(secondi, nota, velocity)]; tutti i colpi a velocity piena, importanza uguale."""
        spb = 60.0 / bpm
        ns = [[t / spb, n, v, [], t / spb, (drummer._role('', n, v), v, 0)] for t, n, v in notes]
        out = drummer._humanly(ns, bpm, double, 0)
        return sorted((round(n[0] * spb, 4), n[1]) for n in out)

    def test_two_hands_two_feet_are_fine(self):
        got = self.limbs([(0, 36, 100), (0, 44, 90), (0, 38, 100), (0, 42, 90)])
        self.assertEqual(len(got), 4)

    def test_third_hand_loses_the_weakest(self):
        got = self.limbs([(0, 38, 100), (0, 42, 90), (0, 51, 60)])
        self.assertEqual({n for _t, n in got}, {38, 42})

    def test_accent_cymbal_is_kept_over_the_time(self):
        got = self.limbs([(0, 38, 100), (0, 42, 90), (0, 49, 110)])
        self.assertIn(49, {n for _t, n in got})

    def test_one_hand_cannot_repeat_too_fast(self):
        got = self.limbs([(0.00, 38, 100), (0.03, 42, 100), (0.06, 38, 100), (0.5, 38, 100)])
        self.assertEqual(len(got), 3)
        self.assertTrue(all(b - a >= 0.0 for (a, _), (b, _) in zip(got, got[1:])))

    def test_alternating_hands_can_be_fast(self):
        got = self.limbs([(i * 0.037, 38 if i % 2 else 48, 100) for i in range(8)])
        self.assertEqual(len(got), 8)

    def test_double_notes_become_one(self):
        got = self.limbs([(0.000, 36, 90), (0.006, 36, 105)])
        self.assertEqual(len(got), 1)

    def test_flam_graces_survive(self):
        spb = 0.5
        ns = [[1.0, 38, 100, [[0.965, 38, 25]], 1.0, (2, 100, 0)]]
        out = drummer._humanly(ns, 120, False, 0)
        self.assertEqual(out[0][3], [[0.965, 38, 25]])
        self.assertEqual(spb, 0.5)

    def test_single_pedal_kick_cannot_repeat_too_fast(self):
        notes = [(0.0, 36, 100), (0.04, 36, 100)]
        self.assertEqual(len(self.limbs(notes, double=False)), 1)
        self.assertEqual(len(self.limbs(notes, double=True)), 2)

    def test_open_hat_beats_closed_and_pedal(self):
        got = self.limbs([(0, 46, 100), (0.005, 42, 90), (0.004, 44, 90)])
        self.assertEqual({n for _t, n in got}, {46})

    def test_percussion_is_a_separate_player(self):
        got = self.limbs([(0, 38, 100), (0, 42, 90), (0, 54, 80)])
        self.assertEqual({n for _t, n in got}, {38, 42, 54})


class PlayableTest(unittest.TestCase):
    """Su tante combinazioni di stile, batterista, metro, tempo e slider, niente di ineseguibile."""

    def test_nothing_unplayable(self):
        rnd = random.Random(2026)
        bad = collections.defaultdict(list)
        total = 0
        for style in P.STYLES:
            for who in drummer.DRUMMERS:
                for seed in range(2):
                    num, den = rnd.choice(METERS)
                    bpm = rnd.choice(BPMS)
                    st = {'style': style, 'drummer': who, 'seed': seed,
                          'loudness': rnd.choice((0, .25, .5, .75, 1)), 'complexity': rnd.choice((0, .2, .4, .6, .8, 1)),
                          'fill': rnd.choice((0, .5, 1)), 'ghosts': rnd.choice((0, .5, 1)),
                          'rolls': rnd.choice((0, .4, 1)), 'dynamics': rnd.choice((0, .5, 1)),
                          'intro': rnd.choice(('auto', 'always')), 'ending': rnd.choice(('auto', 'always'))}
                    shape = drummer.drum_meter(num, den)
                    ev = drummer.generate_in(shape, st, 0, 16 * shape.bar_beats, bpm=bpm)
                    total += len(ev)
                    for v in violations(ev, bpm):
                        bad[v[0]].append((style, who, f'{num}/{den}', bpm, seed, round(v[1], 3), v[2]))
        self.assertGreater(total, 10000)
        self.assertFalse(bad, {k: (len(v), v[:3]) for k, v in bad.items()})

    def test_humanizer_does_not_change_what_is_played(self):
        for who in drummer.DRUMMERS:
            base = {'style': 'funk', 'drummer': who, 'seed': 3, 'complexity': 1.0, 'rolls': 1.0, 'ghosts': 1.0}
            a = drummer.generate(dict(base, humanizer=0.0), 0, 64, bpm=120)
            b = drummer.generate(dict(base, humanizer=1.0), 0, 64, bpm=120)
            self.assertEqual(len(a), len(b), who)


if __name__ == '__main__':
    unittest.main()
