"""Le metriche della taratura del batterista (tools/drummer_metrics.py), fissate perche' non tornino indietro.
Un test per punto: kit, ghost, umanizzazione, fill, batteristi, pad, dinamica, complessita' contro forza."""
import os
import statistics
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import drum_follow  # noqa: E402
import drum_patterns as P  # noqa: E402
import drummer  # noqa: E402
import drummer_metrics as M  # noqa: E402

RUNG = [i / (drummer.RUNGS - 1) for i in range(drummer.RUNGS)]
LOUD = [j / (drummer.LOUD_STEPS - 1) for j in range(drummer.LOUD_STEPS)]


class KitTest(unittest.TestCase):
    """1. Ogni pezzo del kit suona da qualche parte, ognuno al suo posto."""

    def test_every_piece_is_used(self):
        used = set()
        for st in M.STYLES:
            for d in M.DRUMMERS:
                for cx in (0.2, 1.0):
                    for ld in (0.0, 0.5, 1.0):
                        used |= {n for _b, n, _v in M.notes(M.base(style=st, drummer=d, complexity=cx, loudness=ld,
                                                                   fill=1.0), 8)}
        pieces = {36, 38, 37, 42, 44, 46, 51, 53, 49, 57, 55, 52, 41, 43, 45, 48}
        self.assertEqual(pieces - used, set())

    def test_floor_tom_low_and_rack_toms_high(self):
        self.assertEqual(P.VOICES['tf'], 41)       # timpano = Tom3 del kit (il piu' grave)
        self.assertEqual(P.VOICES['t3'], 43)


class GhostTest(unittest.TestCase):
    """2. Ghost 16-23 dB sotto il backbeat: velocity drummer.GHOST_VEL (27-40), +-3 di mano. Lo slider fino a meta'
    come sempre, sopra ne aggiunge molte di piu' con ogni batterista (anche il jazzista che commenta)."""

    def test_ghosts_are_quiet(self):
        for st, d in (('rock', 'marco'), ('funk', 'anna'), ('pop', 'nico'), ('rnb', 'anna')):
            ns = M.notes(M.base(style=st, drummer=d, ghosts=1.0, complexity=0.8, loudness=0.5))
            back = [v for b, n, v in ns if n == 38 and v >= 60]          # backbeat e accenti
            ghost = [v for b, n, v in ns if n == 38 and v <= M.GHOST_TOP]
            self.assertTrue(ghost, st)
            # Fra le ghost e le note che si devono sentire (comping, drag, accenti medi) c'e' un vuoto: niente
            # colpi a meta' strada che non sono ne' l'una ne' l'altra cosa.
            self.assertEqual([v for b, n, v in ns if n == 38 and M.GHOST_TOP < v < drummer._NOT_GHOST], [], st)
            self.assertLessEqual(statistics.median(ghost), 36, st)
            self.assertGreaterEqual(statistics.median(ghost), 28, st)
            self.assertGreaterEqual(statistics.median(back), 85, st)

    def test_ghost_slider_works_on_simple_rhythms(self):
        # Anche al gradino piu' semplice lo slider aggiunge qualche ghost: poche al predefinito, attorno a ogni
        # backbeat a slider pieno; a 0 nessuna.
        for st in M.STYLES:
            def count(g):
                ns = M.notes(M.base(style=st, drummer=P.STYLES[st]['drummer'], ghosts=g, complexity=0.0, fill=0.0))
                return len([v for _b, n, v in ns if n == 38 and v < 60]) / M.BARS
            self.assertEqual(count(0.0), 0, st)
            self.assertLessEqual(count(0.5), 1.5, st)
            self.assertLessEqual(count(1.0), 3.5, st)
        rock = M.notes(M.base(style='rock', drummer='marco', ghosts=1.0, complexity=0.0, fill=0.0))
        self.assertGreater(len([v for _b, n, v in rock if n == 38 and v < 60]), 0)

    def test_full_slider_means_many_more_ghosts_for_every_drummer(self):
        # Slider pieno: con ogni batterista e a ogni gradino almeno il doppio del predefinito (dove il batterista ne
        # fa), e mai quasi zero: prima col jazzista ai gradini 2-3 ne uscivano 0,1 a battuta anche al massimo.
        def per_bar(d, cx, g):
            ns = M.notes(M.base(style='rock', drummer=d, ghosts=g, complexity=cx, fill=0.0))
            return sum(1 for _b, n, v in ns if n == 38 and v <= M.GHOST_TOP) / M.BARS
        for d in drummer.DRUMMERS:
            for cx in RUNG:
                half, full = per_bar(d, cx, 0.5), per_bar(d, cx, 1.0)
                self.assertGreaterEqual(full, 0.6, (d, cx, half, full))
                self.assertGreaterEqual(full, 1.5 * half, (d, cx, half, full))


class HumanizeTest(unittest.TestCase):
    """3. Umanizzazione: a 0 la macchina, a 1 circa +-15-20 ms e velocity che si muovono."""

    def dev(self, d, h):
        ns = M.notes(M.base(style='rock', drummer=d, humanizer=h, fill=0.0, ghosts=0, complexity=0.0))
        # Velocity: scarto di ogni colpo di hi-hat dalla media dei colpi nello stesso posto della battuta
        # (gli accenti voluti non contano, conta quanto il colpo "sbaglia").
        by_pos = {}
        for b, n, v in ns:
            if n in (42, 51):
                by_pos.setdefault(round(b % 4 * 4), []).append(v)
        spread = [v - statistics.mean(vs) for vs in by_pos.values() for v in vs]
        return [abs(M.grid_ms(b)) for b, _n, _v in ns], spread

    def test_zero_is_on_the_grid(self):
        for d in M.DRUMMERS:
            ms, _hh = self.dev(d, 0.0)
            self.assertLess(statistics.mean(ms), 4.5, d)        # resta solo la "tasca" del batterista

    def test_full_is_audible_but_not_sloppy(self):
        for d in M.DRUMMERS:
            ms0, hh0 = self.dev(d, 0.0)
            ms, hh = self.dev(d, 1.0)
            self.assertGreater(max(ms), 9, d)
            self.assertLess(max(ms), 30, d)
            self.assertGreater(statistics.mean(ms), statistics.mean(ms0) + 2, d)
            self.assertLess(statistics.pstdev(hh0), 1, d)
            self.assertGreater(statistics.pstdev(hh), 3, d)

    def test_default_velocity_moves(self):
        """Al predefinito (0.5) la forza dell'hi-hat varia abbastanza da sentirsi (non la macchina), di piu'
        per i batteristi larghi."""
        sd = {d: statistics.pstdev(self.dev(d, 0.5)[1]) for d in M.DRUMMERS}
        for d, v in sd.items():
            self.assertGreater(v, 1.8, d)
            self.assertLess(v, 6, d)
        self.assertGreater(sd['nico'], sd['sara'])

class FillTest(unittest.TestCase):
    """4. Fill a 0: nessuno, nemmeno ai cambi di sezione. A 1: un fill ogni 4 battute almeno. In mezzo cresce."""

    def count(self, d, f):
        return statistics.mean(len(M.fills(M.base(style='rock', drummer=d, fill=f, seed=s))) for s in range(1, 7))

    def test_fill_slider_scale(self):
        for d in M.DRUMMERS:
            got = [self.count(d, f) for f in (0.0, 0.25, 0.5, 0.75, 1.0)]
            self.assertEqual(got[0], 0, d)
            self.assertTrue(all(a < b for a, b in zip(got, got[1:])), (d, got))
            self.assertGreaterEqual(got[-1], 4, d)               # 16 battute: almeno ogni 4

    def test_no_fill_at_zero_even_with_a_song(self):
        chords = [(p, 70 + 30 * (b >= 10), b * 4.0, b * 4 + 3.9) for b in range(2, 26) for p in (60, 64, 67)]
        bass = [(36, 105, b * 4 + i * 0.5, b * 4 + i * 0.5 + 0.4) for b in range(10, 18) for i in range(8)]
        ctx = drum_follow.build({0: chords, 1: [], 2: bass}, 4)
        orig, got = drummer._apply_fill, []
        drummer._apply_fill = lambda *a: got.append(1) or orig(*a)
        try:
            drummer.generate(M.base(fill=0.0, intro='auto', ending='auto'), 0, 120, 4, M.BPM, context=ctx)
        finally:
            drummer._apply_fill = orig
        self.assertEqual(got, [])


class DrummersTest(unittest.TestCase):
    """5. Cinque batteristi che si sentono diversi su ogni stile, non solo sul loro."""

    def test_drummers_are_far_apart(self):
        ds = []
        for st in M.STYLES:
            for cx in (0.2, 0.6, 1.0):
                gen = {d: M.notes(M.base(style=st, drummer=d, complexity=cx, fill=0.0, humanizer=0.0), 8)
                       for d in M.DRUMMERS}
                ds += [M.distance(gen[a], gen[b]) for i, a in enumerate(M.DRUMMERS) for b in M.DRUMMERS[i + 1:]]
        self.assertGreaterEqual(statistics.mean(ds), 0.45)
        self.assertLess(sum(1 for x in ds if x < 0.15) / len(ds), 0.05)


class PadTest(unittest.TestCase):
    """6. 6 gradini x 5 forze: 30 punti, 30 pattern diversi; i valori in continuo vanno al punto vicino."""

    def test_every_point_is_different(self):
        for st, d in (('rock', 'marco'), ('funk', 'anna'), ('metal', 'sara'), ('afrobeat', 'luca'), ('ballad', 'nico')):
            self.assertEqual(len(set(M.pad_grid(st, d).values())), drummer.RUNGS * drummer.LOUD_STEPS, st)

    def test_every_style_has_six_labelled_rungs(self):
        info = drummer.pad_info()
        for st in M.STYLES:
            self.assertEqual(len(info['rungs'][st]), drummer.RUNGS, st)
            self.assertEqual(len(set(info['rungs'][st])), drummer.RUNGS, st)

    def test_saved_values_snap(self):
        s = drummer.normalize_settings({'style': 'rock', 'complexity': 0.33, 'loudness': 0.9})
        self.assertAlmostEqual(s['complexity'], 0.4)
        self.assertAlmostEqual(s['loudness'], 1.0)


class DynamicsTest(unittest.TestCase):
    """7. Dinamica = contrasto fra accenti e note deboli, a parte dalla forza."""

    def contrast(self, dyn, ld):
        ns = M.notes(M.base(dynamics=dyn, loudness=ld, humanizer=0.0, ghosts=0, complexity=0.0, fill=0.0))
        hh = [(b, v) for b, n, v in ns if n in (42, 51, 46)]
        on = statistics.mean(v for b, v in hh if abs(b % 1) < 0.02)
        return on - statistics.mean(v for b, v in hh if abs(b % 1 - 0.5) < 0.02), statistics.mean(v for _b, v in hh)

    def test_dynamics_is_contrast_not_level(self):
        for ld in (0.25, 0.5, 1.0):
            flat, mid, wide = (self.contrast(d, ld) for d in (0.0, 0.5, 1.0))
            self.assertLess(flat[0], 10)
            self.assertGreater(mid[0], 20)
            self.assertGreater(wide[0], 30)
            self.assertLess(abs(wide[1] - flat[1]), 8)          # il livello medio non si sposta

    def kick(self, dyn):
        ns = M.notes(M.base(dynamics=dyn, loudness=0.7, humanizer=0.0, ghosts=0, complexity=0.6, fill=0.0))
        v = [v for _b, n, v in ns if n == 36]
        return max(v) - min(v), statistics.mean(v)

    def test_dynamics_reaches_kick(self):
        mid, wide = self.kick(0.5), self.kick(1.0)
        self.assertGreater(wide[0], mid[0] + 25)                 # l'uno e i passaggi si separano
        self.assertLess(abs(wide[1] - mid[1]), 12)               # senza alzare o abbassare la cassa


class ComplexityVsLoudnessTest(unittest.TestCase):
    """8. Complessita' = ritmo, forza = pezzi e livello: a ogni gradino suddivisione, ghost e sincopi non cambiano
    con la forza; al gradino piu' basso il pattern e' semplice a qualunque forza."""

    def test_rhythm_does_not_depend_on_loudness(self):
        for st in M.STYLES:
            d = P.STYLES[st]['drummer']
            for cx in RUNG:
                prof = [M.rhythm(M.notes(M.base(style=st, drummer=d, complexity=cx, loudness=ld, fill=0.0,
                                                humanizer=0.0, ghosts=0.5)))
                        for ld in LOUD]
                # Un colpo su 16 battute puo' saltare: la forza cambia i pezzi sul battere (campana, piatti) e
                # allora la ghost sarebbe la terza mano (drummer._humanly).
                for key in ('ghosts_per_bar', 'synco_per_bar'):
                    vals = [p[key] for p in prof]
                    self.assertLessEqual(max(vals) - min(vals), 0.15, (st, cx, key, prof))
                self.assertEqual(len({p['hats_sub'] for p in prof}), 1, (st, cx, prof))

    def test_simplest_rung_is_simple_everywhere(self):
        for st in M.STYLES:
            for ld in LOUD:
                r = M.rhythm(M.notes(M.base(style=st, drummer=P.STYLES[st]['drummer'], complexity=0.0, loudness=ld,
                                            fill=0.0, humanizer=0.0, ghosts=0.0)))
                self.assertEqual((r['ghosts_per_bar'], r['synco_per_bar'], r['kick_off_per_bar']), (0, 0, 0), (st, ld))


if __name__ == '__main__':
    unittest.main()
