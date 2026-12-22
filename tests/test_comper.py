"""Terzo strumento della band (comper.py): voicing, pad legato e che si muove, pattern del piano."""

import random
import unittest

import helpers  # noqa: F401

import bassist
import chord_live as C
import comper


def chord(root, suffix=''):
    return C._make(root, C._BY_SUFFIX[suffix], root, 1.0)


def pcs(v):
    return sorted({n % 12 for n in v})


class VoicingTest(unittest.TestCase):
    def test_register_and_sorted(self):
        for r in range(12):
            for s in ('', 'm', '7', 'maj7', 'm7', 'sus4', 'sus2', 'dim', '5', '9', '13'):
                v = comper.voicing(chord(r, s))
                self.assertTrue(3 <= len(v) <= 4, (r, s, v))
                self.assertEqual(list(v), sorted(set(v)))
                self.assertTrue(48 <= v[0] and v[-1] <= 72 + 12, (r, s, v))

    def test_chord_tones(self):
        self.assertEqual(pcs(comper.voicing(chord(0))), [0, 4, 7])
        self.assertEqual(pcs(comper.voicing(chord(9, 'm'))), [0, 4, 9])
        self.assertEqual(pcs(comper.voicing(chord(7, '7'))), [5, 7, 11])  # senza quinta: G, B, F
        self.assertEqual(pcs(comper.voicing(chord(0, 'maj7'))), [0, 4, 11])
        self.assertEqual(pcs(comper.voicing(chord(0, 'sus4'))), [0, 5, 7])

    def test_no_doubled_third(self):
        for s in ('', 'm', '7', 'maj7'):
            v = comper.voicing(chord(0, s))
            third = 3 if 'm' in s and 'maj' not in s else 4
            self.assertEqual(sum(1 for n in v if n % 12 == third), 1)

    def test_above_bass(self):
        for r in range(12):
            b = bassist.note_for(chord(r), prev=40)
            self.assertGreaterEqual(comper.voicing(chord(r))[0], 48)
            self.assertGreaterEqual(comper.voicing(chord(r))[0], b - 7 if b < 48 else 0)

    def test_voice_leading(self):
        prog = [chord(0), chord(9, 'm'), chord(5), chord(7)]
        prev, total = None, 0
        for ch in prog * 2:
            v = comper.voicing(ch, prev)
            if prev:
                total += sum(abs(a - b) for a, b in zip(v, prev))
            prev = v
        self.assertLessEqual(total / 7, 6)

    def test_none_keeps_prev(self):
        self.assertEqual(comper.voicing(None, (60, 64, 67)), (60, 64, 67))


class PadTest(unittest.TestCase):
    def test_legato_only_changed_notes(self):
        v1 = comper.voicing(chord(0))
        v2, off, on = comper.pad_change(chord(9, 'm'), v1)
        self.assertEqual(set(off), set(v1) - set(v2))
        self.assertEqual(set(on), set(v2) - set(v1))
        self.assertTrue(set(v1) & set(v2))               # il do-mi... Am: do e mi restano
        _, off, on = comper.pad_change(chord(9, 'm'), v2)
        self.assertEqual((off, on), ((), ()))

    def test_plan_pad_leaves_chord_change_to_pad_change(self):
        v = comper.voicing(chord(0), None, 56, 76)
        v2, ev = comper.plan_bar('pad', chord(0), v, 'rock', 0.5, random.Random(1), [0, 1, 2, 3], 4.0,
                                 True, 56, 76)
        self.assertEqual(v2, v)                          # il voicing tenuto non lo cambia plan_bar
        self.assertTrue(all(k in ('move', 'hit', 'expr') for _, k, _ in ev))


class PianoTest(unittest.TestCase):
    STYLES = ('rock', 'pop', 'funk', 'ballad', 'slowrock', 'jazz', 'bossa', 'samba', 'blues')

    def check(self, style, intensity, beats, bar):
        _, ev = comper.plan_bar('piano', chord(0, '7'), None, style, intensity, random.Random(1), beats, bar)
        self.assertTrue(ev, (style, intensity))
        for (t, d, vel, kind) in ev:
            self.assertTrue(0 <= t < bar, (style, t))
            self.assertTrue(0 < d <= bar - t + 1e-9)
            self.assertTrue(1 <= vel <= 127)
            self.assertIn(kind, ('chord', 'top', 'low'))
        return ev

    def test_in_bar_44(self):
        for s in self.STYLES:
            for i in (0.0, 0.5, 1.0):
                self.check(s, i, [0, 1, 2, 3], 4.0)

    def test_in_bar_78(self):
        beats = bassist.beat_positions(7, 8)
        for s in self.STYLES:
            for i in (0.0, 0.5, 1.0):
                self.check(s, i, beats, 3.5)

    def test_intensity_density(self):
        for s in ('rock', 'funk', 'jazz', 'ballad'):
            lo = sum(len(self.check(s, 0.0, [0, 1, 2, 3], 4.0)) for _ in range(1))
            hi = len(self.check(s, 1.0, [0, 1, 2, 3], 4.0))
            self.assertGreaterEqual(hi, lo)

    def test_deterministic(self):
        a = comper.plan_bar('piano', chord(0), None, 'funk', 0.7, random.Random(5), [0, 1, 2, 3], 4.0)
        b = comper.plan_bar('piano', chord(0), None, 'funk', 0.7, random.Random(5), [0, 1, 2, 3], 4.0)
        self.assertEqual(a, b)

    def test_notes_for(self):
        v = (48, 52, 55)
        self.assertEqual(comper.notes_for('top', v), (55,))
        self.assertEqual(comper.notes_for('low', v), (48,))
        self.assertEqual(comper.notes_for('chord', v), v)


LOW, HIGH = 56, 76      # band_player.INST_LOW / INST_HIGH
SUFFIXES = ('', 'm', '7', 'maj7', 'm7', 'sus4', 'sus2', 'dim', 'aug', 'm7b5', 'dim7', '6', 'm6', '9', '13',
            'add9', '7sus4', '7b9', '5')
INTERIOR = ('sus4', 'sus2', 'add9', 'six', 'line7', 'lineb7', 'line6')
METERS = ((4, 4), (3, 4), (6, 8), (7, 8), (5, 4), (12, 8))
STYLES = ('rock', 'pop', 'ballad', 'slowrock', 'funk', 'soul', 'reggae', 'bossa', 'samba', 'tango', 'reggaeton',
          'jazz', 'dance', 'disco', 'dnb', 'tarantella', 'blues', 'gospel', 'metal')


def sane(test, v, ctx):
    test.assertEqual(list(v), sorted(set(v)), ctx)
    test.assertTrue(LOW <= v[0] and v[-1] <= HIGH, ctx)
    for a, b in zip(v, v[1:]):
        test.assertFalse(b - a == 1 and a < 67, ctx)     # niente seconde minori fitte in basso


class PadVariantTest(unittest.TestCase):
    def test_declared_tensions(self):
        for r in range(12):
            for s in SUFFIXES:
                c = chord(r, s)
                extra = {(t - r) % 12 for t in comper.pad_tensions(c)} - {(t - r) % 12 for t in c.tones}
                self.assertTrue(extra <= {2, 5, 9, 10, 11}, (r, s, extra))
                if s in ('dim', 'aug', 'm7b5', 'dim7', '7b9'):
                    self.assertNotIn(5, extra, s)        # niente sus su accordi senza quinta giusta
                if s in ('7', '9', '13', 'maj7', 'm7', '7sus4'):
                    self.assertFalse(extra & {10, 11} - {(t - r) % 12 for t in c.tones}, s)

    def test_variants_stay_in_chord(self):
        rng = random.Random(3)
        for r in range(12):
            for s in SUFFIXES:
                c = chord(r, s)
                allowed = comper.pad_tensions(c)
                home = comper.voicing(c, None, LOW, HIGH)
                for var in comper.PAD_VARIANTS:          # da casa
                    v, off, on = comper.pad_variant(c, home, var, LOW, HIGH)
                    self.assertTrue({n % 12 for n in v} <= allowed, (r, s, var, v))
                    if v != home:                        # (il voicing di casa e' quello di pad_change)
                        sane(self, v, (r, s, var, v))
                v = home                                 # catene di varianti (la voce in cima canta, rivolti...)
                for _ in range(40):
                    var = rng.choice(comper.PAD_VARIANTS)
                    nv, off, on = comper.pad_variant(c, v, var, LOW, HIGH)
                    self.assertTrue({n % 12 for n in nv} <= allowed, (r, s, var, v, nv))
                    if nv != v:
                        sane(self, nv, (r, s, var, nv))
                    self.assertEqual(set(off), set(v) - set(nv))
                    self.assertEqual(set(on), set(nv) - set(v))
                    v = nv

    def test_variant_planned_on_other_chord(self):
        # la variante e' decisa in band-gen su un accordo, l'accordo all'invio e' un altro: resta sensata
        for s in SUFFIXES:
            c = chord(6, s)
            prev = comper.voicing(chord(0), None, LOW, HIGH)              # voicing tenuto ancora del Do
            for var in comper.PAD_VARIANTS:
                v, _, _ = comper.pad_variant(c, prev, var, LOW, HIGH)
                if v != prev:
                    self.assertTrue({n % 12 for n in v} <= comper.pad_tensions(c), (s, var, v))

    def test_interior_moves_are_minimal(self):
        for r in range(12):
            for s in ('', 'm'):
                c = chord(r, s)
                home = comper.voicing(c, None, LOW, HIGH)
                moved = 0
                for var in INTERIOR:
                    v, off, on = comper.pad_variant(c, home, var, LOW, HIGH)
                    if v == home:
                        continue
                    moved += 1
                    self.assertEqual((len(off), len(on)), (1, 1), (r, s, var, home, v))
                    self.assertLessEqual(abs(off[0] - on[0]), 3, (r, s, var, home, v))   # un passo
                self.assertGreaterEqual(moved, 3, (r, s))       # in fondo al registro (56) non tutte

    def test_suspension_resolves_home(self):
        for r in range(12):
            for s in ('', 'm', '7'):
                c = chord(r, s)
                home = comper.voicing(c, None, LOW, HIGH)
                for var in ('sus4', 'sus2', 'add9', 'six', 'line7'):
                    v, _, _ = comper.pad_variant(c, home, var, LOW, HIGH)
                    back, off, on = comper.pad_variant(c, v, 'home', LOW, HIGH)
                    self.assertEqual(back, home, (r, s, var))
                    self.assertEqual(set(off), set(v) - set(home))

    def test_singing_top(self):
        for r in range(12):
            for s in SUFFIXES:
                c = chord(r, s)
                v = comper.voicing(c, None, LOW, HIGH)
                for var in ('top_up', 'top_up', 'top_down', 'sus4', 'add9', 'six', 'top_down', 'home'):
                    nv, _, _ = comper.pad_variant(c, v, var, LOW, HIGH)
                    self.assertLessEqual(abs(nv[-1] - v[-1]), 7, (r, s, var, v, nv))
                    v = nv

    def test_nonsense_means_no_change(self):
        dim = chord(0, 'dim')
        v = comper.voicing(dim, None, LOW, HIGH)
        self.assertEqual(comper.pad_variant(dim, v, 'sus4', LOW, HIGH), (v, (), ()))
        dom = chord(7, '7')
        v = comper.voicing(dom, None, LOW, HIGH)
        self.assertEqual(comper.pad_variant(dom, v, 'line7', LOW, HIGH), (v, (), ()))
        aug = chord(0, 'aug')
        v = comper.voicing(aug, None, LOW, HIGH)
        self.assertEqual(comper.pad_variant(aug, v, 'six', LOW, HIGH), (v, (), ()))
        self.assertEqual(comper.pad_variant(chord(0), v, 'boh', LOW, HIGH), (v, (), ()))
        self.assertEqual(comper.pad_variant(None, v, 'sus4', LOW, HIGH), (v, (), ()))
        self.assertEqual(comper.pad_variant(chord(0), (), 'sus4', LOW, HIGH), ((), (), ()))

    def test_examples(self):
        c = chord(0)
        home = (60, 64, 67)
        self.assertEqual(comper.pad_variant(c, home, 'sus4', LOW, HIGH)[0], (60, 65, 67))
        self.assertEqual(comper.pad_variant(c, home, 'add9', LOW, HIGH)[0], (62, 64, 67))
        self.assertEqual(comper.pad_variant(c, home, 'six', LOW, HIGH)[0], (60, 64, 69))
        self.assertEqual(comper.pad_variant(c, home, 'line7', LOW, HIGH)[0], (59, 64, 67))
        self.assertEqual(comper.pad_variant(c, home, 'inv_up', LOW, HIGH)[0], (64, 67, 72))


class PadPlanTest(unittest.TestCase):
    PROG = (chord(0), chord(9, 'm'), chord(5), chord(7, '7'))

    def bars(self, style, n=32, num=4, den=4, intensity=0.6, seed=0, section=None):
        import meter
        beats = bassist.beat_positions(num, den)
        bar = meter.bar_beats(num, den)
        h = comper.PadHistory()
        out = []
        for b in range(n):
            sec = section or ('intro', 'verse', 'verse', 'chorus')[b // 8 % 4]
            _, ev = comper.plan_bar('pad', self.PROG[b % 4], (60, 64, 67), style, intensity,
                                    random.Random(seed * 1000 + b), beats, bar, True, LOW, HIGH,
                                    bar_index=b, section=sec, history=h)
            out.append((ev, h.last, bar, beats))
        return out

    def check_bar(self, ev, bar, ctx):
        self.assertEqual(ev, sorted(ev, key=lambda e: e[0]), ctx)
        n_expr = n_move = 0
        for t, kind, data in ev:
            self.assertTrue(0 <= t < bar, (ctx, t))
            if kind == 'move':
                n_move += 1
                self.assertIn(data[0], comper.PAD_VARIANTS)
            elif kind == 'hit':
                d, vel = data
                self.assertTrue(d is None or 0 < d <= bar - t + 1e-9, (ctx, t, d))
                self.assertTrue(1 <= vel <= 127)
            else:
                self.assertEqual(kind, 'expr')
                n_expr += 1
                self.assertIsInstance(data[0], int)
                self.assertTrue(0 <= data[0] <= 127)
        self.assertLessEqual(n_expr, 8, ctx)
        self.assertLessEqual(n_move, 4, ctx)

    def test_events_in_bar_all_meters(self):
        for num, den in METERS:
            for style in STYLES:
                for inten in (0.0, 0.5, 1.0):
                    for ev, _, bar, beats in self.bars(style, 8, num, den, inten):
                        self.check_bar(ev, bar, (num, den, style, inten))
                        hits = [t for t, k, _ in ev if k == 'hit']
                        self.assertLessEqual(len(hits), 2 * len(beats) + 1, (num, den, style, hits))

    def test_compound_pulses_on_dotted_quarters(self):
        for style in ('ballad', 'rock', 'pop'):
            for num, den in ((6, 8), (12, 8)):
                for ev, _, bar, beats in self.bars(style, 16, num, den, 0.5):
                    for t, k, _ in ev:
                        if k == 'hit':
                            self.assertAlmostEqual((t % 1.5) % 0.5, 0.0, msg=(style, num, t))

    def test_no_repetition_32_bars(self):
        for style in ('rock', 'ballad', 'funk', 'reggae', 'bossa', 'dance', 'jazz'):
            bars = self.bars(style, 32)
            sigs = [tuple((t, k, d if k != 'hit' else d[0]) for t, k, d in ev) for ev, _, _, _ in bars]
            for a, b in zip(sigs, sigs[1:]):
                self.assertNotEqual(a, b, style)
            figs = [last[0] for _, last, _, _ in bars]
            for i in range(len(figs)):
                win = [f for f in figs[i:i + 4] if f]
                self.assertEqual(len(win), len(set(win)), (style, figs[i:i + 4]))
            self.assertGreaterEqual(len({f for f in figs if f}), 12, style)
            phrases = [(last[1], last[2]) for _, last, _, _ in bars[::4]]
            for a, b in zip(phrases, phrases[1:]):
                self.assertNotEqual(a, b, style)
            for k in range(0, 32, 4):                    # coerenza: schema e respiro fissi nella frase
                self.assertEqual(len({(last[1], last[2]) for _, last, _, _ in bars[k:k + 4]}), 1)

    def test_deterministic(self):
        for style in ('rock', 'funk', 'tango'):
            a = [ev for ev, _, _, _ in self.bars(style, 16, seed=4)]
            b = [ev for ev, _, _, _ in self.bars(style, 16, seed=4)]
            self.assertEqual(a, b)
            c = [ev for ev, _, _, _ in self.bars(style, 16, seed=5)]
            self.assertNotEqual(a, c)

    def mean_expr(self, section, intensity, style='rock'):
        vals = [d[0] for ev, _, _, _ in self.bars(style, 16, intensity=intensity, section=section)
                for _, k, d in ev if k == 'expr']
        return sum(vals) / len(vals)

    def test_expr_breathes_with_section_and_energy(self):
        self.assertLess(self.mean_expr('intro', 0.5), self.mean_expr('verse', 0.5))
        self.assertLess(self.mean_expr('verse', 0.5), self.mean_expr('chorus', 0.5))
        self.assertLess(self.mean_expr('verse', 0.1), self.mean_expr('verse', 0.9))
        vals = [d[0] for ev, _, _, _ in self.bars('ballad', 16) for _, k, d in ev if k == 'expr']
        self.assertGreater(len(set(vals)), 8)

    def test_section_change_is_smooth(self):
        h = comper.PadHistory()
        last = None
        for b, sec in enumerate(('verse',) * 4 + ('chorus',) * 4):
            _, ev = comper.plan_bar('pad', chord(0), (60, 64, 67), 'ballad', 0.5, random.Random(b),
                                    [0, 1, 2, 3], 4.0, True, LOW, HIGH, bar_index=b, section=sec, history=h)
            for _, k, d in ev:
                if k == 'expr':
                    if last is not None:
                        self.assertLessEqual(abs(d[0] - last), 12, (b, sec))
                    last = d[0]

    def test_electro_pumps(self):
        ev = self.bars('dance', 4, intensity=0.8, section='chorus')[2][0]
        vals = [d[0] for _, k, d in ev if k == 'expr']
        self.assertGreaterEqual(len(vals), 6)
        self.assertGreater(max(vals) - min(vals), 15)

    def test_reggae_offbeats(self):
        offs = on = 0
        for ev, _, _, _ in self.bars('reggae', 16, intensity=0.4):
            for t, k, d in ev:
                if k == 'hit':
                    if abs(t % 1.0 - 0.5) < 1e-6:
                        offs += 1
                    else:
                        on += 1
        self.assertGreater(offs + on, 0)

    def test_hanging_resolves_next_bar(self):
        h = comper.PadHistory()
        for b in range(64):
            hang = h.hanging
            _, ev = comper.plan_bar('pad', chord(0), (60, 64, 67), 'rock', 0.7, random.Random(b), [0, 1, 2, 3],
                                    4.0, True, LOW, HIGH, bar_index=b, history=h)
            if hang:
                self.assertIn((0.0, 'move', ('home',)), ev)

    def test_without_history(self):
        _, ev = comper.plan_bar('pad', chord(0), (60, 64, 67), 'funk', 0.5, random.Random(1), [0, 1, 2, 3], 4.0)
        self.check_bar(ev, 4.0, 'senza history')

    def test_piano_ignores_new_args(self):
        a = comper.plan_bar('piano', chord(0), None, 'funk', 0.7, random.Random(5), [0, 1, 2, 3], 4.0)
        b = comper.plan_bar('piano', chord(0), None, 'funk', 0.7, random.Random(5), [0, 1, 2, 3], 4.0,
                            bar_index=7, section='chorus', history=comper.PadHistory())
        self.assertEqual(a, b)


if __name__ == '__main__':
    unittest.main()
