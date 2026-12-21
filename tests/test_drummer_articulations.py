"""Articolazioni del batterista che la Matdrum sa suonare: choke dei piatti (aftertouch polifonico, FluidSynth lo
ignora) negli stacchi e nei colpi secchi del finale "stabs", campana del ride nei ritornelli forti. Le note restano
GM: il resto del batterista non cambia (vedi test_drummer*)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
sys.path.insert(0, os.path.dirname(__file__))
import drum_db  # noqa: E402
import drummer  # noqa: E402
from test_drummer import VERSE, band, hits  # noqa: E402


def chokes(events):
    return [(b, d[1]) for b, d in events if d[0] & 0xF0 == 0xA0]


class ChokeTest(unittest.TestCase):
    def test_stop_chokes_its_crash_before_the_launch(self):
        notes = [(p, 100, float(b), 1.0) for b in range(8, 16) for p in (48, 55)]
        notes += [(p, 120, 16.0, 0.5) for p in (48, 55, 60)]
        notes += [(p, 100, float(b), 1.0) for b in range(20, 32) for p in (48, 55)]
        ctx = band((0, notes))
        events = drummer.generate(dict(VERSE, fill=0.0), 8, 32, prev_settings=VERSE, context=ctx)
        ch = [c for c in chokes(events) if 16 <= c[0] < 20]
        self.assertEqual(ch, [(16.5, drummer.CRASH)])
        crash = [b for b, n, _v in hits(events) if n == drummer.CRASH and 15.9 < b < 16.1]
        self.assertTrue(crash and crash[0] < ch[0][0])

    def test_stabs_ending_chokes_each_stab_but_the_last(self):
        db = drum_db.style_db('rock', 4)
        names = {e[0]: i for i, e in enumerate(db['endings'])}
        rel = drum_db.render_ending(db, names['stabs'], 4, None)
        stabs = sorted(h[0] for h in rel if h[1] == 'c')
        stops = sorted(h[0] for h in rel if h[1] == '!c')
        self.assertEqual(len(stops), len(stabs) - 1)
        for a, s, b in zip(stabs, stops, stabs[1:]):
            self.assertTrue(a < s < b, (a, s, b))

    def test_choke_only_after_a_hit_and_on_the_same_channel(self):
        ev = drummer._to_events([[1.0, 49, 100]], 8.0, 9, [(0.5, 49), (1.5, 49), (1.5, 57)])
        self.assertEqual([(b, d) for b, d in ev if d[0] & 0xF0 == 0xA0], [(1.5, [0xA9, 49, 100])])

    def test_plain_groove_has_no_chokes(self):
        for who in drummer.DRUMMERS:
            events = drummer.generate(dict(VERSE, drummer=who), 0, 32)
            self.assertEqual(chokes(events), [], who)


class RideBellTest(unittest.TestCase):
    def song(self):
        def verse(b0):
            return ([(p, 70, b * 4.0, b * 4 + 3.9) for b in range(b0, b0 + 8) for p in (60, 64, 67)],
                    [(72 + i, 75, b * 4.0 + i, b * 4 + i + 0.9) for b in range(b0, b0 + 8) for i in range(4)], [])

        def chorus(b0):
            return ([(p, 100, b * 4.0 + h, b * 4 + h + 1.9) for b in range(b0, b0 + 8) for h in (0, 2)
                     for p in (60, 64, 67, 72)],
                    [(76 + i % 3, 105, b * 4 + i * 0.5, b * 4 + i * 0.5 + 0.45) for b in range(b0, b0 + 8)
                     for i in range(8)],
                    [(36, 105, b * 4 + i * 0.5, b * 4 + i * 0.5 + 0.4) for b in range(b0, b0 + 8) for i in range(8)])
        notes = {0: [], 1: [], 2: []}
        for part in (verse(2), chorus(10)):
            for ch, n in enumerate(part):
                notes[ch] += n
        import drum_follow
        return drum_follow.build(notes, 4)

    def test_loud_chorus_on_the_ride_gets_the_bell_on_the_beats(self):
        ctx = self.song()
        found = False
        for who in drummer.DRUMMERS:
            for loud in (0.62, 0.7, 0.78):
                s = dict(VERSE, drummer=who, loudness=loud, fill=0.0)
                ev = drummer.generate(s, 0, 72, context=ctx)
                chorus = [(b, n) for b, n, _v in hits(ev) if 41 <= b < 72]
                verse = [(b, n) for b, n, _v in hits(ev) if 8 <= b < 40]
                bell = [b for b, n in chorus if n == drummer.RIDE_BELL]
                if drummer.DRUMMERS[who]['play'] in ('jazz', 'prog'):
                    continue
                self.assertFalse([b for b, n in verse if n == drummer.RIDE_BELL], (who, loud))
                if [b for b in bell if abs((b + 0.05) % 1 - 0.05) < 0.06]:
                    found = True
        self.assertTrue(found, 'nessun ritornello forte sul ride ha la campana')


if __name__ == '__main__':
    unittest.main()
