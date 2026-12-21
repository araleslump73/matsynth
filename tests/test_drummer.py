import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import drum_db  # noqa: E402
import drum_follow  # noqa: E402
import drum_patterns  # noqa: E402
import drummer  # noqa: E402
import project_store  # noqa: E402

VERSE = {'style': 'rock', 'loudness': 0.4, 'complexity': 0.4, 'fill': 0.6, 'seed': 7}
CHORUS = {'style': 'rock', 'loudness': 0.9, 'complexity': 0.7, 'fill': 0.6, 'seed': 8}
FILL_NOTES = {drummer.SNARE, drummer.TOM_HIGH, drummer.TOM_MID, drummer.TOM_LOW}


def hits(events):
    return [(b, d[1], d[2]) for b, d in events if d[0] & 0xF0 == 0x90]


def between(events, lo, hi):
    return [h for h in hits(events) if lo <= h[0] < hi]


def band(*parts):
    """Contesto da note scritte a mano: parts = (canale, [(nota, vel, inizio, durata)])."""
    notes = {}
    for ch, items in parts:
        notes.setdefault(ch, []).extend((n, v, s, s + d) for n, v, s, d in items)
    return drum_follow.build(notes, 4)


class FeelTest(unittest.TestCase):
    SETTINGS = {'style': 'rock', 'loudness': 0.6, 'complexity': 0.5, 'fill': 1.0, 'seed': 3}

    def test_humanizer_changes_only_velocities_and_times(self):
        robot = drummer.generate(dict(self.SETTINGS, humanizer=0.0), 0, 64)
        loose = drummer.generate(dict(self.SETTINGS, humanizer=1.0), 0, 64)
        self.assertEqual(len(robot), len(loose))
        self.assertEqual(sorted(d[:2] for _b, d in robot), sorted(d[:2] for _b, d in loose))
        on = lambda ev: [d[2] for _b, d in ev if d[0] & 0xF0 == 0x90]  # noqa: E731
        self.assertNotEqual(on(robot), on(loose))

    def test_fill_rolls_have_accents_on_the_beat(self):
        import drum_db
        roll = next(f for f in drum_db.all_fills() if f['name'] == 'snare16x2')
        v = [h[2] for h in roll['hits']]
        self.assertGreater(v[4], v[3])                 # il battere sopra il sedicesimo prima
        self.assertGreater(v[0], v[1])

    def test_ghost_slider(self):
        ghosts = lambda g: sum(1 for _b, d in drummer.generate(dict(self.SETTINGS, ghosts=g, drummer='luca',  # noqa: E731
                                                                     fill=0.0, rolls=0.0), 0, 64)
                                if d[0] & 0xF0 == 0x90 and d[1] == drummer.SNARE and d[2] < 50)
        self.assertEqual(ghosts(0.0), 0)                    # a zero nessuna
        self.assertGreater(ghosts(0.5), 0)
        self.assertGreater(ghosts(0.9), ghosts(0.5))

    def test_loud_accents_do_not_flatten_on_127(self):
        events = drummer.generate({'style': 'rock', 'drummer': 'sara', 'loudness': 1.0, 'seed': 2}, 0, 128)
        snares = [d[2] for _b, d in events if d[0] & 0xF0 == 0x90 and d[1] == drummer.SNARE]
        self.assertLess(sum(1 for v in snares if v == 127), len(snares) / 2)
        self.assertGreater(len(set(v for v in snares if v >= 90)), 12)   # i colpi forti non sono tutti uguali


class CharacterTest(unittest.TestCase):
    """Cinque batteristi, cinque modi di suonare: con le stesse impostazioni non suonano uguali."""
    TOMS = {drummer.TOM_LOW, drummer.TOM_MID, drummer.TOM_HIGH, drummer.TOM_FLOOR}

    def play(self, who, start=0, end=64, **kw):
        return drummer.generate(dict({'style': 'rock', 'drummer': who, 'seed': 5}, **kw), start, end)

    def test_same_settings_different_drummers_play_different_notes(self):
        for style in ('rock', 'pop', 'funk', 'ballad', 'hiphop'):
            for cx, loud in ((0.3, 0.4), (0.6, 0.75)):
                grid = {who: {(round(b * 4) / 4, n) for b, n, _v in hits(self.play(who, style=style, complexity=cx,
                                                                                    loudness=loud))}
                        for who in drummer.DRUMMERS}
                apart = [len(grid[a] ^ grid[b]) / len(grid[a] | grid[b])
                         for i, a in enumerate(grid) for b in list(grid)[i + 1:]]
                # Prima cambiavano solo qualche ghost (sotto il 10%): ora in media un terzo delle note e oltre.
                self.assertGreater(sum(apart) / len(apart), 0.3, (style, cx, loud))

    def test_sara_plays_the_toms_marco_the_snare(self):
        def toms(who):
            return sum(1 for seed in range(1, 5)
                       for _b, n, _v in hits(self.play(who, 0, 128, fill=1.0, seed=seed)) if n in self.TOMS)
        self.assertGreater(toms('sara'), 1.5 * toms('marco'))

    def test_anna_goes_soft_on_the_rim_and_the_ride(self):
        quiet = {who: {n for _b, n, _v in hits(self.play(who, 0, 32, style='pop', loudness=0.2, fill=0.0))}
                 for who in drummer.DRUMMERS}
        self.assertIn(drummer.RIM, quiet['anna'])
        self.assertNotIn(drummer.RIM, quiet['sara'])
        middle = {who: {n for _b, n, _v in hits(self.play(who, 0, 32, style='pop', loudness=0.5, fill=0.0))}
                  for who in drummer.DRUMMERS}
        self.assertIn(drummer.RIDE, middle['anna'])
        self.assertNotIn(drummer.RIDE, middle['marco'])

    def kicks(self, who, **kw):
        return [b for b, n, v in hits(self.play(who, 0, 32, fill=0.0, humanizer=0.0, **kw)) if n == drummer.KICK]

    def test_the_virtuoso_plays_double_kick(self):
        for cx in (0.2, 0.6, 1.0):
            self.assertGreater(len(self.kicks('sara', complexity=cx)), len(self.kicks('marco', complexity=cx)) + 8, cx)
        sixteenths = [b for b in self.kicks('sara', complexity=1.0) if abs(b * 2 - round(b * 2)) > 0.1]
        self.assertGreater(len(sixteenths), 16)

    def test_the_prog_drummer_groups_the_kick_in_threes(self):
        bars = [sorted(round(b % 4, 2) for b in self.kicks('luca', complexity=0.2) if int(b // 4) == i) for i in range(8)]
        self.assertTrue(all(bar[:3] == [0.0, 1.5, 3.0] for bar in bars), bars)      # 3+3+2 crome

    def test_the_spacious_drummer_plays_half_time(self):
        ev = hits(self.play('nico', 0, 32, complexity=0.4, fill=0.0, humanizer=0.0, ghosts=0.0, rolls=0.0))
        backbeat = {round(b % 4, 2) for b, n, v in ev if n in (drummer.SNARE, drummer.RIM) and v >= 60}
        self.assertEqual(backbeat, {2.0})
        hats = {round(b % 1, 2) for b, n, _v in ev if n == drummer.HAT_CLOSED}
        self.assertEqual(hats, {0.0})                                             # charleston in quarti

    def test_the_jazz_drummer_feathers_the_kick_and_comps(self):
        ev = hits(self.play('anna', 0, 32, complexity=0.6, loudness=0.5, fill=0.0, humanizer=0.0))
        feathers = {round(b % 4, 2) for b, n, v in ev if n == drummer.KICK and v < 50}
        self.assertTrue({1.0, 3.0} <= feathers | {0.0, 2.0})
        comps = [b for b, n, v in ev if n == drummer.SNARE and 50 <= v and abs(b % 1 - 0.5) < 0.02]
        self.assertGreater(len(comps), 4)
        self.assertIn(drummer.RIDE, {n for _b, n, _v in ev})
        self.assertIn(drummer.HAT_PEDAL, {n for _b, n, _v in ev})

    def test_each_drummer_has_a_pocket(self):
        def offset(who, note):
            ev = hits(self.play(who, 0, 128, style='pop', humanizer=0.5, fill=0.0, ghosts=0.0, swing=0.0))
            got = [b - round(b * 4) / 4 for b, n, v in ev if n == note and v >= 50]
            return sum(got) / len(got) * 500                           # ms a 120 BPM
        self.assertGreater(offset('nico', drummer.SNARE), 8)               # spazioso: tutto dietro
        self.assertGreater(offset('nico', drummer.KICK), 3)
        self.assertLess(offset('sara', drummer.KICK), -2)                  # cassa che spinge
        self.assertLess(abs(offset('marco', drummer.KICK)), 1.5)           # sulla griglia

    def test_without_humanizer_everyone_is_on_the_grid(self):
        for who in drummer.DRUMMERS:
            ev = hits(self.play(who, style='pop', humanizer=0.0, fill=0.0, swing=0.0, rolls=0.0))
            self.assertTrue(all(abs(b * 4 - round(b * 4)) < 1e-6 for b, _n, v in ev if v >= 50), who)

    def test_the_sliders_still_rule_every_drummer(self):
        for who in drummer.DRUMMERS:
            none = [n for _b, n, _v in hits(self.play(who, 0, 128, fill=0.0)) if n in self.TOMS]
            self.assertEqual(none, [], who)
            simple = len(hits(self.play(who, complexity=0.0, fill=0.0)))
            rich = len(hits(self.play(who, complexity=1.0, fill=0.0)))
            self.assertGreater(rich, simple * 1.1, who)
            quiet = hits(self.play(who, loudness=0.1, fill=0.0))
            loud = hits(self.play(who, loudness=0.95, fill=0.0))
            self.assertGreater(sum(v for *_x, v in loud) / len(loud), sum(v for *_x, v in quiet) / len(quiet) + 15, who)


class HandsTest(unittest.TestCase):
    """Le due mani: fill e rullate non sono una mitragliata di colpi uguali."""
    FLAT = [(i / 4, 's', 100, 0) for i in range(16)]

    def test_flat_run_gets_hands_and_beats(self):
        out = drummer._hand_shape(self.FLAT, 'k', 1.0)
        v = [h[2] for h in out]
        beats = [v[i] for i in range(0, 16, 4)]
        offs = [v[i] for i in range(16) if i % 4 in (1, 3)]
        self.assertGreater(min(beats[:-1]), max(offs[:-1]))          # il battere sopra 'e' e 'a'
        self.assertLess(sum(abs(a - b) < 2 for a, b in zip(v, v[1:])), 3)   # niente colpi uguali in fila
        self.assertTrue(all(x >= drummer._HAND_FLOOR for x in v))

    def test_ghosts_stay_ghosts_and_zero_is_identity(self):
        run = [(i / 4, 's', 30 if i % 2 else 100, 'ghost' if i % 2 else 0) for i in range(8)]
        out = drummer._hand_shape(run, 'k', 1.4)
        self.assertTrue(all(h[2] <= drummer._GHOST_MAX for h in out if h[3] == 'ghost'))
        self.assertEqual(drummer._hand_shape(self.FLAT, 'k', 0.0), self.FLAT)
        self.assertEqual(out, drummer._hand_shape(run, 'k', 1.4))

    def test_phrase_roll_keeps_growing_at_any_dynamics(self):
        for dyn in (0.0, 0.5, 1.0):
            ev = hits(drummer.generate({'style': 'rock', 'seed': 2, 'rolls': 1.0, 'fill': 0, 'humanizer': 0,
                                        'dynamics': dyn}, 0, 32, 4, 110))
            roll = [v for b, n, v in ev if n == drummer.SNARE and 15 <= b < 16 and v > 46]
            self.assertGreaterEqual(len(roll), 3, dyn)
            self.assertGreater(len(set(roll)), len(roll) - 2, (dyn, roll))
            self.assertGreater(roll[-1], min(roll) + 5, (dyn, roll))


class RollsTest(unittest.TestCase):
    """Le rullatine: lo slider decide quante e quanto veloci, a 0 nessuna, al gradino 0 nessuna."""
    SETTINGS = {'style': 'rock', 'loudness': 0.6, 'complexity': 0.6, 'fill': 0.0, 'ghosts': 0.0,
                'humanizer': 0.0, 'swing': 0.0, 'drummer': 'luca'}

    def snares(self, bpm=110, **kw):
        out = []
        for seed in range(1, 7):
            ev = drummer.generate(dict(self.SETTINGS, seed=seed, **kw), 0, 64, 4, bpm)
            out.append(sorted(b for b, n, _v in hits(ev) if n == drummer.SNARE))
        return out

    @staticmethod
    def gaps(runs):
        return [b - a for snares in runs for a, b in zip(snares, snares[1:])]

    def test_zero_means_none(self):
        self.assertFalse([g for g in self.gaps(self.snares(rolls=0.0)) if g < 0.25 - 1e-6])

    def test_more_slider_more_and_faster(self):
        fast = lambda r: sum(1 for g in self.gaps(self.snares(rolls=r)) if g < 0.2)  # noqa: E731
        self.assertGreater(fast(1.0), fast(0.4))
        self.assertGreater(fast(0.4), 0)
        self.assertGreater(len(sum(self.snares(rolls=1.0), [])), len(sum(self.snares(rolls=0.2), [])))

    def test_simplest_rung_has_no_rolls(self):
        self.assertEqual(self.snares(rolls=1.0, complexity=0.0), self.snares(rolls=0.0, complexity=0.0))

    def test_fast_tempo_falls_back_to_sixteenths(self):
        self.assertFalse([g for g in self.gaps(self.snares(bpm=190, rolls=1.0)) if 1e-3 < g < 0.25 - 1e-6])

    def test_phrase_end_roll_crescendo(self):
        ev = hits(drummer.generate(dict(self.SETTINGS, seed=2, rolls=1.0), 0, 128, 4, 110))
        ends = [[v for b, n, v in ev if n == drummer.SNARE and bar * 4 + 3 <= b < bar * 4 + 4]
                for bar in range(3, 32, 4)]
        rolled = [e for e in ends if len(e) >= 4]
        self.assertTrue(rolled)
        self.assertTrue(all(e[-1] > min(e) + 20 and e[-1] == max(e[1:]) for e in rolled), rolled)

    def test_fast_rolls_are_short_ornaments(self):
        # I trentaduesimi sono abbellimenti: al massimo 5 colpi (4 rapidi + l'arrivo) in mezzo movimento, per
        # ogni batterista, tempo e umanizzatore. Una fila lunga di trentaduesimi e' una mitragliatrice.
        longest = []
        for who in drummer.DRUMMERS:
            for bpm in (80, 110, 140):
                for hum in (0.0, 1.0):
                    for seed in range(1, 5):
                        ev = drummer.generate(dict(self.SETTINGS, drummer=who, seed=seed, rolls=1.0,
                                                   humanizer=hum, ghosts=0.6), 0, 64, 4, bpm)
                        on = sorted(b for b, n, _v in hits(ev) if n in (drummer.SNARE, drummer.RIM))
                        chain = [on[0]]
                        for a, b in zip(on, on[1:]):
                            if b - a < 0.19:
                                chain.append(b)
                                continue
                            longest.append((len(chain), chain[-1] - chain[0], who, bpm, hum, seed, chain[0]))
                            chain = [b]
        self.assertTrue(any(c[0] >= 3 for c in longest))
        self.assertLessEqual(max(longest)[0], 5, max(longest))
        # Sulla griglia mezzo movimento; con l'umanizzatore pieno al piu' qualche suo scarto in piu'.
        span = lambda h: max((c for c in longest if c[4] == h), key=lambda c: c[1])  # noqa: E731
        self.assertLessEqual(span(0.0)[1], 0.5 + 1e-6, span(0.0))
        self.assertLessEqual(span(1.0)[1], 0.6, span(1.0))

    def test_rolls_survive_odd_meters(self):
        shape = drummer.drum_meter(7, 8)
        ev = drummer.generate_in(shape, dict(self.SETTINGS, rolls=1.0, seed=4), 0, shape.bar_beats * 16, 110)
        on = sorted(b for b, d in ev if d[0] & 0xF0 == 0x90 and d[1] == drummer.SNARE)
        self.assertTrue(any(b - a < 0.2 for a, b in zip(on, on[1:])))


class PaceTest(unittest.TestCase):
    SETTINGS = {'style': 'rock', 'loudness': 0.6, 'complexity': 0.5, 'fill': 0.0, 'ghosts': 0.0,
                'humanizer': 0.0, 'seed': 3, 'rolls': 0.0}

    def backbeats(self, pace, bar_len=4):
        events = drummer.generate(dict(self.SETTINGS, pace=pace), 0, 8 * bar_len, bar_len)
        return [round(b % bar_len * 2) / 2 for b, note, v in hits(events)
                if note in (drummer.SNARE, drummer.RIM) and v >= 70]

    def test_pace_moves_the_backbeat(self):
        self.assertEqual(set(self.backbeats('normal')), {1.0, 3.0})
        self.assertEqual(set(self.backbeats('half')), {2.0})
        self.assertEqual(set(self.backbeats('double')), {0.5, 1.5, 2.5, 3.5})

    def test_default_pace_is_the_song_tempo(self):
        self.assertEqual(drummer.normalize_settings({})['pace'], 'normal')
        self.assertEqual(drummer.normalize_settings({'pace': 'triple'})['pace'], 'normal')
        self.assertEqual(drummer.generate(self.SETTINGS, 0, 32),
                         drummer.generate(dict(self.SETTINGS, pace='normal'), 0, 32))

    def test_every_style_plays_at_every_pace(self):
        for style in drummer.STYLES:
            for bar_len in (3, 4):
                for pace in drummer.PACES:
                    events = drummer.generate({'style': style, 'pace': pace, 'complexity': 1.0, 'ghosts': 1.0},
                                              0, 8 * bar_len, bar_len)
                    self.assertTrue(events, (style, bar_len, pace))
                    self.assertTrue(all(0 <= b <= 8 * bar_len for b, _d in events), (style, bar_len, pace))


class PaceFillTest(unittest.TestCase):
    STRETCH = {'half': 2.0, 'normal': 1.0, 'double': 0.5}

    def player(self, pace, bar_len=4):
        return drummer._Player(drummer.normalize_settings({'style': 'rock', 'pace': pace}), bar_len, None)

    def test_fills_follow_the_pace(self):
        import random
        for pace, stretch in self.STRETCH.items():
            player = self.player(pace)
            for length in (1, 2, 4):
                fill = player.choose_fill(length, 2, 0.0, random.Random(length))
                if fill is None:
                    self.assertEqual(pace, 'half', (pace, length))   # a meta' velocita' un fill da 1 non c'e'
                    continue
                self.assertLessEqual(fill['beats'], length, (pace, length))
                self.assertTrue(all(0 <= p < fill['beats'] for p, *_r in fill['hits']), (pace, length))
                if pace != 'normal':
                    base = min(f['beats'] for f in player.db['fills'] if f['beats'] * stretch == fill['beats'])
                    self.assertEqual(fill['beats'], base * stretch)

    def test_a_half_pace_fill_is_slower_than_a_double_pace_one(self):
        import random
        half = self.player('half').choose_fill(4, 2, 0.0, random.Random(1))
        double = self.player('double').choose_fill(4, 2, 0.0, random.Random(1))
        self.assertGreater(half['beats'], double['beats'])

    def test_intro_and_ending_stay_in_their_room_at_every_pace(self):
        for bar_len in (3, 4):
            db = drum_db.style_db('rock', bar_len)
            for stretch in self.STRETCH.values():
                for i in range(len(db['intros'])):
                    hits_ = drum_db.render_intro(db, i, 2, bar_len, stretch)
                    self.assertTrue(all(0 <= h[0] < 2 * bar_len for h in hits_), (bar_len, stretch, i))
                for i in range(len(db['endings'])):
                    hits_ = drum_db.render_ending(db, i, bar_len, 2, stretch)
                    self.assertTrue(all(h[0] <= 2 for h in hits_), (bar_len, stretch, i))

    def test_held_endings_roll_at_the_pace(self):
        """Rumble e swell sull'accordo tenuto: il passo del rullo segue lo stretch (nei metri in ottavi
        e a meta' velocita' non diventa una mitragliatrice di biscrome), la durata resta l'accordo."""
        db = drum_db.style_db('rock', 4)
        names = {e[0]: i for i, e in enumerate(db['endings'])}
        for kind, base, lane in (('rumble', 0.25, 't3'), ('swell', 0.5, 'r')):
            for stretch in (1.0, 2.0, 4.0):
                hits_ = drum_db.render_ending(db, names[kind], 4, 6.0, stretch)
                steps = sorted({h[0] for h in hits_ if h[1] == lane and 0 < h[0] < 6.0})
                self.assertTrue(steps, (kind, stretch))
                gaps = {round(b - a, 6) for a, b in zip([0.0] + steps, steps)}
                self.assertEqual(gaps, {base * stretch}, (kind, stretch))
                self.assertEqual(max(h[0] for h in hits_), 6.0, (kind, stretch))
                # Accordo attaccato fuori griglia (suonato a mano): il rullo resta sulla griglia del brano,
                # a passo regolare, e non si attacca ai colpi d'inizio e di fine.
                at = 50.208
                hits_ = drum_db.render_ending(db, names[kind], 4, 5.127, stretch, at)
                steps = sorted({h[0] for h in hits_ if h[1] == lane and 0 < h[0] < 5.127})
                self.assertTrue(steps, (kind, stretch))
                step = base * stretch
                for p in steps:
                    self.assertAlmostEqual((at + p) / step, round((at + p) / step), 6)
                    self.assertGreaterEqual(p, step / 2 - 1e-9)
                    self.assertLessEqual(p, 5.127 - step / 2 + 1e-9)
                self.assertEqual({round(b - a, 6) for a, b in zip(steps, steps[1:])} or {step}, {step})


class CymbalVolumeTest(unittest.TestCase):
    def test_only_the_accent_cymbals_get_quieter(self):
        settings = {'style': 'rock', 'loudness': 0.95, 'complexity': 0.7, 'fill': 1.0, 'seed': 5}
        full = drummer.generate(dict(settings, cymbals=1.0), 0, 64)
        half = drummer.generate(dict(settings, cymbals=0.5), 0, 64)
        self.assertEqual([(b, d[:2]) for b, d in full], [(b, d[:2]) for b, d in half])
        pairs = [(a, b) for (_x, a), (_y, b) in zip(full, half) if a[2] != b[2]]
        self.assertTrue(pairs)
        self.assertLessEqual({a[1] for a, _b in pairs}, {drummer.CRASH, drummer.CRASH_2, drummer.SPLASH, drummer.CHINA})
        for a, b in pairs:
            self.assertEqual(b[2], int(a[2] * 0.5 + 0.5))


class KitVolumeTest(unittest.TestCase):
    SETTINGS = {'style': 'funk', 'loudness': 0.95, 'complexity': 0.9, 'fill': 1.0, 'seed': 5}

    def test_default_volumes_change_nothing(self):
        plain = drummer.generate(self.SETTINGS, 0, 64)
        full = drummer.generate(dict(self.SETTINGS, **{k: 1.0 for k in drummer.VOLUME_PARTS}), 0, 64)
        self.assertEqual(plain, full)

    def test_each_volume_only_touches_its_own_pieces(self):
        notes = {key: {drum_patterns.VOICES[lane] for lane in lanes} for key, lanes in drummer.VOLUME_PARTS.items()}
        named = set().union(*notes.values()) | {drummer.CRASH, drummer.CRASH_2, drummer.SPLASH, drummer.CHINA}
        notes['vol_perc'] = set(drum_patterns.VOICES.values()) - named
        full = drummer.generate(self.SETTINGS, 0, 64)
        for key, mine in notes.items():
            half = drummer.generate(dict(self.SETTINGS, **{key: 0.5}), 0, 64)
            self.assertEqual([(b, d[:2]) for b, d in full], [(b, d[:2]) for b, d in half], key)
            changed = {a[1] for (_x, a), (_y, b) in zip(full, half) if a[2] != b[2]}
            self.assertLessEqual(changed, mine, key)
            if any(d[1] in mine and d[2] > 1 for _b, d in full if d[0] & 0xF0 == 0x90):
                self.assertTrue(changed, key)
            for (_x, a), (_y, b) in zip(full, half):
                if a[2] != b[2]:
                    # gli abbellimenti derivano dal colpo gia' scalato: arrotondamento a +-1
                    self.assertAlmostEqual(b[2], max(1, int(a[2] * 0.5 + 0.5)), delta=1, msg=key)


class GraceNoteTest(unittest.TestCase):
    """Flam e drag: abbellimenti stretti e piano, solo con le ghost, mai nella prima battuta."""

    def snare(self, settings, bpm=120.0):
        return sorted((b, v) for b, n, v in hits(drummer.generate(settings, 0, 64, 4, bpm)) if n == drummer.SNARE)

    def graces(self, snare):
        """(colpo, abbellimento) per ogni nota piano subito prima di un colpo forte."""
        return [(main, g) for main in snare if main[1] > 70
                for g in snare if g[1] < main[1] and 0 < main[0] - g[0] < 0.1]

    def test_no_grace_notes_without_ghosts(self):
        for seed in range(1, 30):
            settings = {'style': 'rock', 'complexity': 1.0, 'fill': 0.0, 'ghosts': 0.0, 'seed': seed}
            self.assertEqual(self.graces(self.snare(settings)), [], seed)

    def test_grace_notes_are_tight_soft_and_not_in_the_first_bar(self):
        seen = 0
        for seed in range(1, 30):
            for bpm in (50.0, 120.0):
                settings = {'style': 'rock', 'complexity': 1.0, 'fill': 0.0, 'ghosts': 1.0, 'seed': seed}
                for (b, v), (gb, gv) in self.graces(self.snare(settings, bpm)):
                    seen += 1
                    self.assertGreaterEqual(b, 4.0)
                    self.assertLessEqual((b - gb) * 60000.0 / bpm, 35.0)
                    self.assertLessEqual(gv, 0.35 * v)
        self.assertTrue(seen)


class DynamicsTest(unittest.TestCase):
    """Dinamica = contrasto fra le note (accento e nota debole); forza = livello di tutta la battuta."""
    SETTINGS = {'style': 'rock', 'drummer': 'marco', 'complexity': 0.0, 'fill': 0.0, 'seed': 5, 'humanizer': 0.0}

    def make(self, loudness, dynamics):
        return drummer.generate(dict(self.SETTINGS, loudness=loudness, dynamics=dynamics), 0, 64)

    def contrast(self, events):
        on = [v for b, n, v in hits(events) if n == drummer.HAT_CLOSED and abs(b % 1) < 0.01]
        off = [v for b, n, v in hits(events) if n == drummer.HAT_CLOSED and abs(b % 1 - 0.5) < 0.01]
        return sum(on) / len(on) - sum(off) / len(off)

    def test_dynamics_only_scales_velocity(self):
        flat, wide = self.make(0.75, 0.0), self.make(0.75, 1.0)
        self.assertEqual([(b, d[:2]) for b, d in flat], [(b, d[:2]) for b, d in wide])
        self.assertNotEqual(flat, wide)

    def test_dynamics_is_the_contrast_between_notes(self):
        for loudness in (0.25, 0.5, 0.75):
            flat, mid, wide = (self.contrast(self.make(loudness, d)) for d in (0.0, 0.5, 1.0))
            self.assertLess(flat, 12, loudness)                     # quasi piatte
            self.assertGreater(mid, 18, loudness)
            self.assertGreater(wide, 28, loudness)                  # accenti marcati
            self.assertLess(flat, mid)
            self.assertLess(mid, wide)

    def test_loudness_is_the_level_at_any_dynamics(self):
        def mean(events):
            vel = [v for _b, n, v in hits(events) if n != drummer.CRASH]
            return sum(vel) / len(vel)
        for dynamics in (0.0, 0.5, 1.0):
            levels = [mean(self.make(x / 4.0, dynamics)) for x in range(5)]
            self.assertEqual(levels, sorted(levels), dynamics)
            self.assertGreater(levels[-1] - levels[0], 25, dynamics)


class DatabaseTest(unittest.TestCase):
    """Quel che ha chiesto l'utente: tanti stili, tanti fill, intro e finali diversi."""

    def test_every_style_has_enough_material(self):
        self.assertGreaterEqual(len(drummer.STYLES), 20)
        for style in drummer.STYLES:
            db = drum_db.style_db(style, 4)
            fills = {(f['score'], f['div']) for f in db['fills']}
            self.assertGreaterEqual(len(fills), 30, style)
            self.assertEqual(len(db['ladder']), drummer.RUNGS, style)
            self.assertEqual(len(db['labels']), drummer.RUNGS, style)
            self.assertGreaterEqual(len(drum_db.style_db(style, 3)['fills']), 25, style)

    def test_intros_and_endings_all_sound_different(self):
        for style in drummer.STYLES:
            db = drum_db.style_db(style, 4)
            intros = {tuple(sorted(drum_db.render_intro(db, i, 2, 4))) for i in range(len(db['intros']))}
            self.assertGreaterEqual(len(intros), 20, style)
            endings = {tuple(sorted(drum_db.render_ending(db, i, 4, 3.0))) for i in range(len(db['endings']))}
            self.assertGreaterEqual(len(endings), 10, style)

    def test_patterns_parse_and_use_known_sounds(self):
        for style, st in drum_patterns.STYLES.items():
            self.assertIn(st['meter3'], drum_patterns.WALTZ_FAMILIES)
            self.assertIn(st['drummer'], drummer.DRUMMERS)
            self.assertEqual(len(st['ladder']), drummer.RUNGS, style)
            self.assertTrue(all(g['label'] for g in st['ladder']), style)
        for name, family in drum_patterns.WALTZ_FAMILIES.items():
            self.assertEqual(len(family['ladder']), drummer.RUNGS, name)
        for fill in drum_db.all_fills():
            self.assertTrue(all(lane in drum_patterns.VOICES for _p, lane, _v, _g in fill['hits']))
            self.assertTrue(all(0 <= p < fill['beats'] for p, *_r in fill['hits']), fill['name'])
        with self.assertRaises(ValueError):
            drum_db.parse_groove({'k': '8...'}, 4, 4)

    def test_studio_menu_lists_every_style(self):
        import re
        path = os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web', 'static', 'js',
                            'studio_drums.js')
        with open(path, encoding='utf-8') as f:
            pairs = re.findall(r"\['(\w+)', 'drummer\.stile_(\w+)', '(\w+)'\]", f.read())
        ids = [a for a, b, _who in pairs if a == b]
        self.assertEqual(sorted(ids), sorted(drummer.STYLES))
        # Il menu dei batteristi mette in cima quello di base dello stile: lo stesso del motore.
        self.assertEqual({a: who for a, _b, who in pairs}, {k: v['drummer'] for k, v in drum_patterns.STYLES.items()})

    def test_triplet_styles_play_triplets(self):
        events = drummer.generate({'style': 'blues', 'drummer': 'marco', 'complexity': 0.0, 'loudness': 0.5,
                                   'fill': 0.0}, 0, 16)
        hats = [b % 1 for b, n, _v in hits(events) if n in (drummer.HAT_CLOSED, drummer.RIDE)]
        self.assertTrue(any(abs(f - 2 / 3) < 0.03 for f in hats))
        self.assertFalse(any(abs(f - 0.5) < 0.03 for f in hats))


class EngineTest(unittest.TestCase):
    def test_same_seed_same_notes_other_seed_differs(self):
        a = drummer.generate(VERSE, 0, 64)
        self.assertEqual(a, drummer.generate(VERSE, 0, 64))
        self.assertNotEqual(a, drummer.generate(dict(VERSE, seed=99), 0, 64))

    def test_longer_clip_keeps_the_earlier_bars(self):
        short = drummer.generate(VERSE, 0, 16)
        long = drummer.generate(VERSE, 0, 32)
        self.assertEqual(between(short, 0, 11.9), between(long, 0, 11.9))

    def test_events_stay_inside_clip_and_pair_up(self):
        ctx = band((0, [(60 + i % 7, 90, 8 + i, 0.8) for i in range(20)]), (1, [(40, 100, 8 + 2 * i, 1) for i in range(10)]))
        for style in drummer.STYLES:
            for meter in (3, 4):
                for level in (0.0, 0.5, 1.0):
                    for context in (None, ctx):
                        settings = {'style': style, 'drummer': 'luca', 'complexity': level, 'loudness': level,
                                    'fill': level, 'swing': level, 'intro': 'always', 'ending': 'always', 'seed': 3}
                        events = drummer.generate(settings, 2.5, 41.25, meter, bpm=200, context=context)
                        self.assertTrue(events, (style, meter, level))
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

    def test_knobs_change_a_lot(self):
        """Piano/forte e semplice/complesso devono sentirsi davvero."""
        def stats(**kw):
            ev = hits(drummer.generate(dict(VERSE, fill=0.0, **kw), 0, 64))
            vel = [v for _b, _n, v in ev]
            return len(ev), sum(vel) / len(vel), {n for _b, n, _v in ev}
        quiet, loud = stats(loudness=0.1), stats(loudness=0.95)
        self.assertGreater(loud[1] - quiet[1], 25)
        self.assertIn(drummer.RIM, quiet[2])                     # cross-stick piano
        self.assertNotIn(drummer.HAT_CLOSED, loud[2] - quiet[2])
        self.assertTrue(loud[2] & {drummer.RIDE, drummer.HAT_OPEN, drummer.RIDE_BELL})
        simple, rich = stats(complexity=0.0), stats(complexity=1.0)
        self.assertGreater(rich[0], simple[0] * 1.15)

    def test_more_fill_means_more_fills(self):
        def fill_notes(f):
            return len([h for h in hits(drummer.generate(dict(VERSE, fill=f, drummer='sara'), 0, 128))
                        if h[1] in FILL_NOTES - {drummer.SNARE}])
        self.assertEqual(fill_notes(0.0), 0)
        self.assertGreater(fill_notes(1.0), 10)

    def test_fill_takes_only_the_beats_it_plays(self):
        """Il groove si toglie solo dove suona il fill: in 4/4 non ci sono fill da 3 movimenti e un
        passaggio ne chiedeva 3, ne riceveva 2 e lasciava un movimento muto."""
        for bpb in (4, 3):
            for style in drummer.STYLES:
                s = drummer.normalize_settings(dict(VERSE, style=style, fill=1.0))
                pl = drummer._Player(s, bpb, None)
                for bar in range(16):
                    plan = pl.fill_plan(bar, transition=1.0, forced=True)
                    self.assertIsNotNone(plan)
                    self.assertEqual(plan[0], min(bpb, plan[1]['beats']), (style, bpb, bar, plan[1]['name']))

    def test_late_fill_lets_the_groove_play_until_it_starts(self):
        groove = [(p / 2, 'h', 80, 0) for p in range(8)] + [(0.0, 'k', 100, 0), (2.0, 's', 100, 0)]
        late = next(f for f in drum_db.all_fills() if f['name'] == 'half_fill')     # pause fino a 2,5
        start = min(p for p, *_r in late['hits'])
        kept = drummer._apply_fill(groove, late, 0, 4)
        self.assertTrue([h for h in kept if h[1] == 'h' and h[0] == 2.0])
        self.assertFalse([h for h in kept if h[1] == 'h' and h[0] >= start])
        drop = next(f for f in drum_db.all_fills() if 'drop' in f['tags'] and f['beats'] == 4)
        dropped = drummer._apply_fill(groove, drop, 0, 4)                            # il vuoto e' voluto
        self.assertFalse([h for h in dropped if h[1] == 'h'])

    def test_no_silent_beat_before_any_fill(self):
        """Per ogni fill dell'archivio (tranne drop e push, che il vuoto lo vogliono) il groove
        suona fino alla sua prima nota, qualunque spazio gli sia stato tolto."""
        groove = [(p / 4, 'h', 80, 0) for p in range(16)]
        for f in drum_db.all_fills():
            if not f['hits'] or f['tags'] & {'drop', 'push'}:
                continue
            last = float(max(4, f['beats']))
            out = drummer._apply_fill(groove, f, 0.0, last)
            start = last - f['beats'] + min(p for p, *_r in f['hits'])
            before = [h[0] for h in out if h[0] < start - 1e-9]
            if start >= 0.25:
                self.assertLess(start - max(before), 0.25 + 1e-9, f['name'])

    def test_split_clip_sounds_like_one(self):
        """Due clip uguali attaccate: nessun fill, crash, intro o finale in mezzo."""
        whole = drummer.generate(dict(VERSE, fill=0.8), 0, 64)
        a = drummer.generate(dict(VERSE, fill=0.8), 0, 32, next_settings=VERSE)
        b = drummer.generate(dict(VERSE, fill=0.8), 32, 64, prev_settings=dict(VERSE, fill=0.8))
        joined = hits(a) + hits(b)
        self.assertEqual(len(joined), len(hits(whole)))
        for x, y in zip(sorted(joined, key=lambda h: (h[1], h[0])), sorted(hits(whole), key=lambda h: (h[1], h[0]))):
            self.assertEqual(x[1:], y[1:])
            self.assertLess(abs(x[0] - y[0]), 0.02)            # al bordo la clip non puo' anticipare

    def test_transition_fill_and_crash_only_when_the_section_changes(self):
        verse = drummer.generate(dict(VERSE, fill=1.0), 0, 32, next_settings=CHORUS)
        last = [h for h in between(verse, 28, 32) if h[1] in FILL_NOTES]
        normal = [h for h in between(verse, 4, 8) if h[1] in FILL_NOTES]
        self.assertGreater(len(last), len(normal))
        chorus = drummer.generate(CHORUS, 32, 64, prev_settings=VERSE)
        self.assertTrue([b for b, n, _v in between(chorus, 32, 32.05) if n == drummer.CRASH])
        first = drummer.generate(dict(VERSE, fill=0.0), 0, 16)
        self.assertNotIn(drummer.CRASH, {n for _b, n, _v in hits(first)})

    def test_pickup_leads_into_the_first_full_bar(self):
        events = drummer.generate(VERSE, 14.5, 32)
        before = between(events, 14.5, 15.95)
        self.assertTrue(before)
        self.assertEqual({n for _b, n, _v in before} & {drummer.HAT_CLOSED, drummer.CRASH}, set())
        self.assertTrue([b for b, n, _v in hits(events) if n == drummer.CRASH and abs(b - 16) < 0.05])
        self.assertGreaterEqual(events[0][0], 14.5)

    def test_pickup_does_not_reshuffle_the_bars(self):
        a = drummer.generate(VERSE, 16, 48, prev_settings=CHORUS)
        b = drummer.generate(VERSE, 15, 48, prev_settings=CHORUS)
        self.assertEqual(between(a, 16.5, 48), between(b, 16.5, 48))

    def test_no_intro_or_ending_without_music_unless_asked(self):
        plain = drummer.generate(VERSE, 0, 32)
        forced = drummer.generate(dict(VERSE, intro='always', ending='always'), 0, 32)
        self.assertNotEqual(between(plain, 0, 4), between(forced, 0, 4))
        self.assertTrue([1 for b, n, _v in hits(forced) if n in (drummer.CRASH, drummer.RIDE_BELL, drummer.SPLASH)
                         and 28 - 0.05 <= b < 28.05])
        self.assertFalse(between(forced, 29, 32))                 # dopo il finale si tace

    def test_three_four_bars(self):
        events = drummer.generate(dict(VERSE, complexity=0.0, fill=0.0), 0, 12, 3)
        kicks = [b for b, n, _v in between(events, 0, 8.9) if n == drummer.KICK]
        self.assertEqual([round(b) for b in kicks], [0, 3, 6])

    def test_kit_switches(self):
        events = drummer.generate(dict(VERSE, kit={'hats_ride': False, 'toms': False, 'percussion': False}), 0, 32,
                                  prev_settings=CHORUS)
        used = {n for _b, n, _v in hits(events)}
        self.assertEqual(used - {drummer.KICK, drummer.SNARE, drummer.RIM, drummer.CLAP}, set())

    def test_settings_and_legacy(self):
        self.assertEqual(drummer.generate(VERSE, 4, 4), [])
        s = drummer.normalize_settings({'style': 'x', 'drummer': 'y', 'complexity': 'abc', 'v': 2,
                                        'loudness': 9, 'fill': float('nan'), 'seed': 'z', 'follow': 99})
        self.assertEqual((s['style'], s['drummer'], s['complexity'], s['loudness'], s['fill'], s['seed'],
                          s['follow'], s['intro']), ('rock', 'marco', 0.4, 1.0, 0.5, 1, 'auto', 'auto'))
        old = drummer.normalize_settings({'engine': 'library', 'style': 'latin', 'intro': 'none', 'ending': 'hit'})
        self.assertTrue(drummer.is_legacy({'style': 'rock', 'intro': 'none', 'seed': 1, 'kit': {}}))
        self.assertFalse(drummer.is_legacy({'intro': 'none'}))
        self.assertEqual((old['style'], old['intro'], old['ending']), ('samba', 'auto', 'always'))
        self.assertEqual(drummer.normalize_settings({'v': 2, 'intro': 'none'})['intro'], 'none')
        self.assertEqual(drummer.normalize_settings({'follow': 3})['follow'], 3)
        self.assertEqual(drummer.normalize_settings({'follow': True})['follow'], 'auto')
        self.assertFalse(drummer.normalize_settings({})['locked'])
        self.assertTrue(drummer.normalize_settings({'locked': True})['locked'])
        self.assertFalse(drummer.normalize_settings({'locked': 1})['locked'])          # solo un vero booleano


class ListeningTest(unittest.TestCase):
    """Il batterista ascolta: intro dove la band non suona ancora, finale dove smette."""

    def setUp(self):
        melody = [(60 + (i * 5) % 12, 90, 8 + i * 1.0, 0.9) for i in range(24)]
        chords = [(p, 95, 8 + 4 * b, 4) for b in range(6) for p in (48, 52, 55)]
        bass = [(36, 100, 8 + 2 * i, 1.0) for i in range(12)] + [(38, 100, 33.5, 0.5)]
        ending = [(p, 115, 40, 6) for p in (48, 55, 60, 64)]
        self.ctx = band((0, melody + ending), (1, chords), (2, bass))

    def test_context_reads_the_song(self):
        ctx = self.ctx
        self.assertEqual(ctx.first_onset, 8)
        self.assertEqual(ctx.music_bar(), 2)
        self.assertEqual(ctx.last_onset, 40)
        self.assertEqual(ctx.final_release, 46)
        self.assertTrue(ctx.has_bass)
        self.assertIn(0, ctx.bar_bass(2))
        self.assertGreater(ctx.bar_energy(4), ctx.bar_energy(0))

    def test_intro_fills_the_bars_before_the_band(self):
        events = drummer.generate(VERSE, 0, 48, context=self.ctx)
        self.assertTrue(between(events, 0, 8))
        crash = [b for b, n, _v in hits(events) if n in (drummer.CRASH, drummer.CRASH_2) and abs(b - 8) < 0.05]
        self.assertTrue(crash)
        none = drummer.generate(dict(VERSE, intro='none'), 0, 48, context=self.ctx)
        self.assertNotEqual(between(none, 0, 8), between(events, 0, 8))

    def test_ending_lands_on_the_last_chord_and_then_stops(self):
        events = drummer.generate(dict(VERSE, loudness=0.7), 0, 64, context=self.ctx)
        self.assertTrue([b for b, n, _v in hits(events) if abs(b - 40) < 0.05 and n in (drummer.CRASH, drummer.RIDE_BELL)])
        late = [b for b, _n, _v in hits(events) if b > 46.5]
        self.assertFalse(late)

    def test_stop_time_hits_and_rests(self):
        # La band suona, colpo d'insieme a 16, silenzio fino a 20, riprende.
        notes = [(p, 100, float(b), 1.0) for b in range(8, 16) for p in (48, 55)]
        notes += [(p, 120, 16.0, 0.5) for p in (48, 55, 60)]
        notes += [(p, 100, float(b), 1.0) for b in range(20, 32) for p in (48, 55)]
        ctx = band((0, notes))
        self.assertEqual(ctx.stops, [(16.0, 20.0)])
        events = drummer.generate(dict(VERSE, fill=0.0), 8, 32, prev_settings=VERSE, context=ctx)
        self.assertTrue([b for b, n, _v in between(events, 15.95, 16.1) if n == drummer.CRASH])
        self.assertFalse(between(events, 16.2, 17.9))             # silenzio, poi il lancio (2 movimenti)
        self.assertTrue(between(events, 18, 20))
        self.assertTrue(between(events, 20, 32))

    def test_sustain_pedal_keeps_the_music_going(self):
        # Accordi brevi col pedale giu': per il batterista suonano fino al pedale su, niente vuoti.
        notes = [(p, 100, float(b), b + 0.5) for b in range(0, 32, 4) for p in (48, 55, 60)]
        bare = drum_follow.build({0: notes}, 4)
        self.assertTrue(bare.stops or bare.gaps)
        held = drum_follow.build({0: notes}, 4, pedal={0: [(float(b), b + 3.9) for b in range(0, 32, 4)]})
        self.assertEqual((held.stops, held.gaps), ([], []))
        self.assertEqual(drum_follow.sustained([(60, 90, 0.0, 1.0)], [(0.5, 3.0)]), [(60, 90, 0.0, 3.0)])
        self.assertEqual(drum_follow.sustained([(60, 90, 0.0, 1.0)], [(1.5, 3.0)]), [(60, 90, 0.0, 1.0)])

    def test_pedal_read_from_track_events(self):
        import drummer_clips
        events = [(0.0, [0xB0, 64, 127]), (1.0, [0x90, 60, 90]), (2.0, [0x80, 60, 0]), (3.0, [0xB0, 64, 0]),
                  (4.0, [0xB0, 7, 100]), (5.0, [0xB1, 64, 100]), (6.0, (1, 2))]
        self.assertEqual(drummer_clips._pedal(events), [(0.0, 3.0), (5.0, 6.0)])

    def test_short_gap_keeps_playing_with_a_fill(self):
        # La melodia tace per 3 movimenti (da 17 a 20): la batteria non si ferma, fa un fill e arriva col crash.
        notes = [(72, 90, b * 0.5, b * 0.5 + 0.45) for b in range(16, 34)]
        notes += [(72, 90, b * 0.5, b * 0.5 + 0.45) for b in range(40, 64)]
        ctx = drum_follow.build({0: notes}, 4, guide=0)
        self.assertEqual(ctx.stops, [])
        self.assertEqual(ctx.gaps, [(16.95, 20.0)])
        events = drummer.generate(dict(VERSE, fill=0.0, follow=0), 8, 32, prev_settings=VERSE, context=ctx)
        for beat in (17, 18, 19):
            self.assertTrue(between(events, beat, beat + 1), beat)
        self.assertTrue([b for b, n, _v in hits(events) if n == drummer.CRASH and abs(b - 20) < 0.05])
        self.assertTrue([b for b, n, _v in between(events, 17, 20) if n in FILL_NOTES])

    def test_long_gap_closes_rests_and_counts_back_in(self):
        # Musica fino a 16, poi 3 battute di vuoto, ripresa a 28.
        notes = [(72, 90, b * 0.5, b * 0.5 + 0.45) for b in range(16, 32)]
        notes += [(72, 90, b * 0.5, b * 0.5 + 0.45) for b in range(56, 80)]
        ctx = drum_follow.build({0: notes}, 4, guide=0)
        self.assertEqual(ctx.gaps, [(15.95, 28.0)])
        events = drummer.generate(dict(VERSE, fill=0.0, follow=0), 8, 40, prev_settings=VERSE, context=ctx)
        self.assertTrue(between(events, 15.9, 16.2))              # il colpo di chiusura
        self.assertFalse(between(events, 16.5, 23.9))             # silenzio
        self.assertTrue(between(events, 24, 28))                  # conta col charleston e fill
        self.assertTrue([b for b, n, _v in hits(events) if n == drummer.CRASH and abs(b - 28) < 0.05])

    def test_soft_held_last_chord_rings_until_it_ends(self):
        notes = [(60, 50, float(b), b + 1.0) for b in range(8, 24)] + [(p, 50, 24.0, 30.0) for p in (48, 55, 60)]
        ctx = drum_follow.build({0: notes}, 4)
        events = drummer.generate(dict(VERSE, loudness=0.1), 8, 40, prev_settings=VERSE, context=ctx)
        self.assertTrue(between(events, 26, 29.9))
        self.assertTrue([b for b, n, _v in hits(events) if abs(b - 30) < 0.05])
        self.assertFalse([b for b, _n, _v in hits(events) if b > 30.5])

    def test_held_last_chord_longer_than_the_clip_still_closes(self):
        """L'accordo finale suona oltre la fine della clip: il finale si accorcia e il colpo
        di chiusura resta dentro la clip, invece di essere tagliato a meta' rullo."""
        notes = [(60, 90, float(b), b + 1.0) for b in range(8, 24)] + [(p, 90, 24.0, 32.0) for p in (48, 55, 60)]
        ctx = drum_follow.build({0: notes}, 4)
        for loud, end in ((0.9, 28.0), (0.1, 28.0), (0.9, 24.5)):
            events = drummer.generate(dict(VERSE, loudness=loud), 8, end, prev_settings=VERSE, context=ctx)
            last = max(b for b, _n, _v in hits(events))
            closing = {n for b, n, _v in hits(events) if abs(b - last) < 0.05}
            self.assertGreater(last, 23.9, (loud, end))
            self.assertTrue(closing & {drummer.CRASH, drummer.KICK}, (loud, end, closing))

    def test_section_changes_get_a_fill_and_a_crash(self):
        # Strofa (accordi tenuti e melodia) e ritornello (piu' forte, con il basso), due volte.
        def verse(b0):
            return ([(p, 70, b * 4.0, b * 4 + 3.9) for b in range(b0, b0 + 8) for p in (60, 64, 67)],
                    [(72 + i, 75, b * 4.0 + i, b * 4 + i + 0.9) for b in range(b0, b0 + 8) for i in range(4)], [])
        def chorus(b0):
            return ([(p, 100, b * 4.0 + h, b * 4 + h + 1.9) for b in range(b0, b0 + 8) for h in (0, 2)
                     for p in (60, 64, 67, 72)],
                    [(76 + i % 3, 105, b * 4 + i * 0.5, b * 4 + i * 0.5 + 0.45) for b in range(b0, b0 + 8)
                     for i in range(8)],
                    [(36, 105, b * 4 + i * 0.5, b * 4 + i * 0.5 + 0.4) for b in range(b0, b0 + 8) for i in range(8)])
        song = {0: [], 1: [], 2: []}
        for part in (verse(2), chorus(10), verse(18), chorus(26)):
            for ch, notes in enumerate(part):
                song[ch] += notes
        ctx = drum_follow.build(song, 4)
        self.assertEqual(ctx.changes, {10: 1, 18: -1, 26: 1})
        self.assertTrue(set(range(10, 18)) <= ctx.lifted and not ctx.lifted & set(range(2, 10)))
        events = drummer.generate(dict(VERSE, fill=0.0), 0, 136, context=ctx)
        for bar in (10, 26):                                    # si sale: crash all'arrivo
            at = bar * 4
            self.assertTrue([b for b, n, _v in hits(events) if n in (drummer.CRASH, drummer.CRASH_2)
                             and abs(b - at) < 0.05], bar)
        # Con fill a zero niente fill (vedi test_drummer_tuning), ma il brano si sente lo stesso: l'energia segue il cambio.
        plain = drummer.generate(dict(VERSE, fill=0.0), 0, 136, context=None)
        self.assertNotEqual(between(events, 38, 40), between(plain, 38, 40))

    def test_kick_follows_the_chosen_bass(self):
        bass = [(36, 100, 8 + s, 0.25) for s in (0, 0.75, 1.5, 2.75)]
        ctx = drum_follow.build({2: [(n, v, s, s + d) for n, v, s, d in bass]}, 4, guide=2)
        events = drummer.generate(dict(VERSE, follow=2, fill=0.0), 8, 12, prev_settings=VERSE, context=ctx)
        kicks = sorted(round(b - 8, 2) for b, n, _v in hits(events) if n == drummer.KICK)
        for b in (0.75, 1.5, 2.75):
            self.assertTrue(any(abs(k - b) < 0.05 for k in kicks), kicks)

    def test_melody_breathing_invites_a_fill(self):
        # Melodia fitta fino alla fine di ogni battuta, oppure ferma a meta'.
        busy = band((0, [(60, 90, i * 0.5, 0.45) for i in range(64)]))
        breathing = band((0, [(60, 90, b * 4 + i * 0.5, 0.45) for b in range(8) for i in range(4)]))
        def fills(ctx):
            total = 0
            for seed in range(12):
                ev = drummer.generate(dict(VERSE, fill=0.5, seed=seed), 0, 32, prev_settings=VERSE, context=ctx)
                total += len([h for h in hits(ev) if h[1] in FILL_NOTES - {drummer.SNARE}])
            return total
        self.assertGreater(fills(breathing), fills(busy))


class EndingAnchorTest(unittest.TestCase):
    """Il finale cade sull'ultimo accordo, sulla griglia, e nei metri dispari non suona un 4/4 sopra la battuta."""

    SHAPE = drummer.drum_meter(7, 8)

    def ctx78(self, tail):
        """7/8 (movimenti = crome): accordi ogni battuta, l'ultimo a 42 tenuto fino a 50, piu' le note `tail`."""
        chords = [(p, 95, 7 * b + 0.04 * (b % 2), 7 if b < 6 else 8) for b in range(7) for p in (48, 55, 60)]
        notes = {0: [(n, v, s, s + d) for n, v, s, d in chords], 1: [(72, 90, s, s + 0.8) for s in tail]}
        return drum_follow.build(notes, self.SHAPE.bar)

    def test_lone_note_over_the_held_chord_is_not_the_final(self):
        ctx = self.ctx78([44.3, 46.29])
        self.assertAlmostEqual(ctx.last_onset, 42.0)
        self.assertGreaterEqual(ctx.final_release, 50)

    def test_notes_after_the_chord_is_released_still_end_the_song(self):
        notes = {0: [(p, 95, 0, 7) for p in (48, 55, 60)], 1: [(72, 90, 9.3, 10)]}
        self.assertAlmostEqual(drum_follow.build(notes, 7).last_onset, 9.3)

    def test_final_hit_is_on_the_eighth_grid(self):
        for tail in ([44.3, 46.29], []):
            ctx = self.ctx78(tail)
            for seed in range(6):
                events = drummer.generate_in(self.SHAPE, dict(CHORUS, seed=seed), 0, 28, 120, context=ctx)
                last = max(b for b, n, _v in hits(events) if n in (drummer.CRASH, drummer.CRASH_2, drummer.KICK))
                self.assertLess(abs(last * 2 - round(last * 2)), 0.06, (tail, seed, last))

    def test_melody_over_the_held_chord_gets_crash_and_ring(self):
        ctx = self.ctx78([44.3, 46.29])
        self.assertTrue(ctx.final_over)
        events = drummer.generate_in(self.SHAPE, CHORUS, 0, 28, 120, context=ctx)
        after = [h for h in hits(events) if h[0] >= 21.0 - 0.06]
        self.assertTrue(any(n in (drummer.CRASH, drummer.CRASH_2) for _b, n, _v in after))
        self.assertTrue(all(abs(b - 21.0) < 0.06 for b, _n, _v in after), after)
        self.assertFalse(self.ctx78([]).final_over)

    def test_odd_meters_skip_the_four_four_endings(self):
        ctx = self.ctx78([])
        s = drummer.normalize_settings(dict(CHORUS, loudness=1.0))
        player = drummer._Player(s, self.SHAPE.bar, ctx, None, self.SHAPE)
        player.ctx = None
        names = [e[0] for e in player.db['endings']]
        for seed in range(40):
            choice, _hold = drummer._choose_ending(player, 42.0, random.Random(seed))
            self.assertNotIn(names[choice], ('big', 'unison', 'stabs'))


if __name__ == '__main__':
    unittest.main()
