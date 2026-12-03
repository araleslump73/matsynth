import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import drummer  # noqa: E402
import project_store  # noqa: E402

VERSE = {'style': 'rock', 'loudness': 0.4, 'complexity': 0.4, 'fill': 0.6, 'seed': 7}
CHORUS = {'style': 'rock', 'loudness': 0.9, 'complexity': 0.7, 'fill': 0.6, 'seed': 8}


def hits(events):
    return [(b, d[1], d[2]) for b, d in events if d[0] & 0xF0 == 0x90]


def between(events, lo, hi):
    return [h for h in hits(events) if lo <= h[0] < hi]


class DrummerTest(unittest.TestCase):
    def test_same_seed_same_notes_other_seed_differs(self):
        a = drummer.generate(VERSE, 0, 32)
        self.assertEqual(a, drummer.generate(VERSE, 0, 32))
        self.assertNotEqual(a, drummer.generate(dict(VERSE, seed=99), 0, 32))

    def test_longer_clip_keeps_the_earlier_bars(self):
        short = drummer.generate(VERSE, 0, 16)
        long = drummer.generate(VERSE, 0, 32)
        self.assertEqual(between(short, 0, 11.9), between(long, 0, 11.9))

    def test_events_stay_inside_clip_and_pair_up(self):
        for style in drummer.STYLES:
            for who in drummer.DRUMMERS:
                for meter in (3, 4):
                    for level in (0.0, 0.5, 1.0):
                        settings = {'style': style, 'drummer': who, 'complexity': level,
                                    'loudness': level, 'fill': level, 'swing': level, 'intro': 'build', 'ending': 'hit',
                                    'kit': {'percussion': True}, 'seed': 3}
                        events = drummer.generate(settings, 2.5, 41.25, meter, bpm=200,
                                                  prev_settings=VERSE)
                        self.assertTrue(events)
                        beats = [b for b, _ in events]
                        self.assertEqual(beats, sorted(beats))
                        self.assertGreaterEqual(beats[0], 2.5)
                        self.assertLess(beats[-1], 41.25)
                        self.assertTrue(all(1 <= v <= 127 for _b, _n, v in hits(events)))
                        pairs = project_store.pair_notes(events)
                        self.assertEqual(len(pairs), len(events) // 2)
                        for _n, _v, on, off, _on_i, off_i in pairs:
                            self.assertGreaterEqual(off_i, 0)
                            self.assertGreater(off, on)

    def test_fill_in_last_bar(self):
        events = drummer.generate(dict(VERSE, fill=1.0), 0, 32, next_settings=CHORUS)
        fill_notes = {drummer.SNARE, drummer.TOM_HIGH, drummer.TOM_MID, drummer.TOM_LOW}
        last = [h for h in between(events, 28, 32) if h[1] in fill_notes]
        normal = [h for h in between(events, 4, 8) if h[1] in fill_notes]
        self.assertGreater(len(last), len(normal))

    def test_crash_only_after_a_previous_section(self):
        first = drummer.generate(VERSE, 0, 16)
        second = drummer.generate(CHORUS, 16, 32, prev_settings=VERSE)
        self.assertNotIn(drummer.CRASH, {n for _b, n, _v in hits(first)})
        crashes = [b for b, n, _v in hits(second) if n == drummer.CRASH]
        self.assertEqual(len(crashes), 1)
        self.assertLess(crashes[0] - 16, 0.05)

    def test_louder_section_hits_harder(self):
        def mean_snare(settings):
            vel = [v for _b, n, v in hits(drummer.generate(settings, 0, 32)) if n == drummer.SNARE]
            return sum(vel) / len(vel)
        self.assertGreater(mean_snare(CHORUS), mean_snare(VERSE))

    def test_pickup_leads_into_the_first_full_bar(self):
        events = drummer.generate(VERSE, 14.5, 32)
        before = between(events, 14.5, 15.95)
        self.assertTrue(before)
        self.assertEqual({n for _b, n, _v in before} & {drummer.HAT_CLOSED, drummer.CRASH}, set())
        crash = [b for b, n, _v in hits(events) if n == drummer.CRASH]
        self.assertEqual(len(crash), 1)
        self.assertAlmostEqual(crash[0], 16, delta=0.05)
        self.assertGreaterEqual(events[0][0], 14.5)

    def test_pickup_does_not_reshuffle_the_bars(self):
        a = drummer.generate(VERSE, 16, 48, prev_settings=CHORUS)
        b = drummer.generate(VERSE, 15, 48, prev_settings=CHORUS)
        self.assertEqual(between(a, 15.9, 48), between(b, 15.9, 48))

    def test_clip_ending_mid_bar_keeps_its_fill_and_can_drop_it(self):
        fills = {drummer.SNARE, drummer.TOM_HIGH, drummer.TOM_MID, drummer.TOM_LOW}
        def tail(**kw):
            events = drummer.generate(dict(VERSE, fill=0.0, complexity=0.2), 0, 14, **kw)
            return [h for h in between(events, 12.9, 14) if h[1] in fills]
        self.assertTrue(tail())
        self.assertLess(len(tail(end_fill=False)), len(tail()))

    def test_intro_count_and_ending_hit(self):
        events = drummer.generate(dict(VERSE, intro='count', ending='hit'), 0, 32)
        self.assertEqual([n for _b, n, _v in between(events, 0, 3.9)], [drummer.RIM] * 4)
        self.assertIn(drummer.CRASH, {n for _b, n, _v in between(events, 3.9, 4.1)})
        last = between(events, 27.9, 32)
        self.assertEqual(sorted(n for _b, n, _v in last), [drummer.KICK, drummer.CRASH])

    def test_three_four_bars(self):
        events = drummer.generate(dict(VERSE, complexity=0.0), 0, 12, 3)
        kicks = [b for b, n, _v in between(events, 0, 8.9) if n == drummer.KICK]
        self.assertEqual([round(b) for b in kicks], [0, 3, 6])

    def test_kit_switches(self):
        events = drummer.generate(dict(VERSE, kit={'hats_ride': False, 'toms': False}), 0, 32,
                                  prev_settings=VERSE)
        used = {n for _b, n, _v in hits(events)}
        self.assertEqual(used - {drummer.KICK, drummer.SNARE, drummer.RIM}, set())

    def test_every_recorded_style_plays_inside_the_clip(self):
        styles = drummer.library()['styles']
        self.assertGreaterEqual(len(styles), 18)
        self.assertIn('CC BY 4.0', drummer.library()['credit'])
        for style in styles:
            for level in (0.0, 0.5, 1.0):
                settings = {'engine': 'library', 'style': style, 'complexity': level, 'fill': level,
                            'intro': 'build', 'ending': 'hit'}
                events = drummer.generate(settings, 2.5, 41.25, 4, prev_settings=VERSE)
                self.assertEqual(events, drummer.generate(settings, 2.5, 41.25, 4, prev_settings=VERSE))
                self.assertGreaterEqual(events[0][0], 2.5, style)
                self.assertLess(events[-1][0], 41.25, style)
                pairs = project_store.pair_notes(events)
                self.assertEqual(len(pairs), len(events) // 2, style)
                for bar in range(4, 36, 4):
                    self.assertTrue(between(events, bar, bar + 4), (style, level, bar))

    def test_recorded_engine_settings_and_three_four(self):
        s = drummer.normalize_settings({'engine': 'library', 'style': 'funk'})
        self.assertEqual((s['engine'], s['style']), ('library', 'funk'))
        self.assertEqual(drummer.normalize_settings({'style': 'funk'})['style'], 'rock')
        # In 3/4 non ci sono registrazioni: suonano le regole.
        self.assertEqual(drummer.generate(dict(VERSE, engine='library', style='funk'), 0, 12, 3),
                         drummer.generate(dict(VERSE, style='rock'), 0, 12, 3))
        self.assertNotEqual(drummer.generate(dict(VERSE, engine='library'), 0, 16),
                            drummer.generate(VERSE, 0, 16))

    def test_empty_range_and_bad_settings(self):
        self.assertEqual(drummer.generate(VERSE, 4, 4), [])
        s = drummer.normalize_settings({'style': 'x', 'drummer': 'y', 'complexity': 'abc',
                                        'loudness': 9, 'fill': float('nan'), 'seed': 'z'})
        self.assertEqual((s['style'], s['drummer'], s['complexity'], s['loudness'], s['fill'], s['seed']),
                         ('rock', 'sara', 0.5, 1.0, 0.5, 1))


if __name__ == '__main__':
    unittest.main()
