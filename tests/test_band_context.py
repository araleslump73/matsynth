"""band_context.LiveContext: il SongContext della band stimato dal vivo, senza il futuro.

Stesse scale di drum_follow (energia, media), previsioni per ripetizione di frase (colpi d'insieme, stacchi, cambi),
basso pianificato, tail dalle battute di riferimento, stacco suonato adesso, costo per battuta."""

import random
import statistics
import time
import unittest

import helpers  # noqa: F401

import band_context
import drum_follow

L = 4


def feed(lc, notes, pedal=()):
    """notes = [(nota, vel, inizio, fine, parte)], pedal = [(giu', su)]: in ordine di tempo, note-off prima."""
    ev = []
    for n, v, s, e, part in notes:
        ev.append((s, 1, n, v, part))
        ev.append((e, 0, n, 0, part))
    for d, u in pedal:
        ev.append((d, 2, 0, 1, 'keys'))
        ev.append((u, 2, 0, 0, 'keys'))
    for t, kind, n, v, part in sorted(ev, key=lambda x: (x[0], x[1] != 0)):
        if kind == 1:
            lc.note_on(t, n, v, part)
        elif kind == 0:
            lc.note_off(t, n, part)
        else:
            lc.pedal(t, bool(v))


def groove(bars, rng, vel=(60, 80)):
    """Tastiera che suona: un accordo per movimento e qualche nota di melodia, battute [0, bars)."""
    out = []
    for b in range(bars):
        for k in range(L):
            t = b * L + k
            v = rng.randint(*vel)
            for n in (48, 52, 55):
                out.append((n, v, t, t + 0.8, 'keys'))
            if k < 3:
                out.append((72 + rng.randint(0, 7), v, t + 0.5, t + 0.9, 'keys'))
    return out


def snapshot(ctx, bar):
    return (tuple(round(ctx.bar_energy(b), 6) for b in range(bar - 8, bar + 4)), round(ctx.mean_energy, 6),
            ctx.bar_tail(bar), ctx.bar_busy(bar), ctx.bar_bass(bar), ctx.has_bass, tuple(ctx.hits),
            tuple(ctx.stops), tuple(sorted(ctx.changes.items())), tuple(sorted(ctx.lifted)), ctx.first_onset)


class NoFutureTest(unittest.TestCase):
    def test_context_ignores_notes_after_now(self):
        rng = random.Random(3)
        past = groove(12, rng)
        bar = 10
        now = (bar - 1) * L
        known = [n for n in past if n[2] < now and n[3] <= now]
        later = [n for n in past if n not in known] + [(36, 127, now + 0.5, now + 3.0, 'keys'),
                                                      (40, 127, now + 4.5, now + 5.0, 'bass')]
        a = band_context.LiveContext(L)
        feed(a, known)
        b = band_context.LiveContext(L)
        feed(b, known + later)            # anche le note dopo `now` sono gia' in coda: non devono contare
        for lc in (a, b):
            lc.bar_bass(bar - 1, (0, 8))
        ca = a.fill_context(drum_follow.SongContext(L), bar, now)
        cb = b.fill_context(drum_follow.SongContext(L), bar, now)
        self.assertEqual(snapshot(ca, bar), snapshot(cb, bar))

    def test_default_now_is_start_of_previous_bar(self):
        rng = random.Random(4)
        notes = groove(10, rng)
        a, b = band_context.LiveContext(L), band_context.LiveContext(L)
        feed(a, notes)
        feed(b, notes)
        self.assertEqual(snapshot(a.fill_context(drum_follow.SongContext(L), 8), 8),
                         snapshot(b.fill_context(drum_follow.SongContext(L), 8, 7 * L), 8))


class EnergyTest(unittest.TestCase):
    def test_same_scale_as_drum_follow_when_all_bars_are_done(self):
        rng = random.Random(5)
        notes = groove(6, rng, (50, 70)) + [(n, v, s + 24, e + 24, p) for n, v, s, e, p in groove(6, rng, (90, 120))]
        notes += [(36 + i % 5, 70, b * L + i, b * L + i + 0.9, 'bass') for b in range(12) for i in range(4)]
        pedal = [(4.0, 7.5), (30.0, 33.0)]
        lc = band_context.LiveContext(L)
        feed(lc, notes, pedal)
        lc.fill_context(drum_follow.SongContext(L), 15)         # adesso = 56: battute 0-13 finite
        chans = {3: [(n, v, s, e) for n, v, s, e, p in notes if p == 'keys'],
                 1: [(n, v, s, e) for n, v, s, e, p in notes if p == 'bass']}
        full = drum_follow.build(chans, L, None, {3: pedal}, None)
        for b in range(12):
            self.assertAlmostEqual(lc.energy_of(b), full.energy[b], places=6, msg=f'battuta {b}')
        self.assertAlmostEqual(lc.mean_energy(), full.mean_energy, places=6)

    def test_mean_starts_from_prior_and_follows_the_session(self):
        lc = band_context.LiveContext(L)
        ctx = lc.fill_context(drum_follow.SongContext(L), 1)
        self.assertEqual(ctx.mean_energy, band_context.PRIOR_MEAN)
        rng = random.Random(6)
        soft = groove(8, rng, (40, 50))
        loud = [(n, v, s + 32, e + 32, p) for n, v, s, e, p in groove(8, rng, (110, 125))]
        feed(lc, soft + loud)
        m_soft = lc.fill_context(drum_follow.SongContext(L), 9).mean_energy
        ctx = lc.fill_context(drum_follow.SongContext(L), 17)
        # le battute forti alzano la scala: le piano pesano meno, la media cambia; le forti sono sopra la media
        self.assertNotAlmostEqual(m_soft, ctx.mean_energy, places=2)
        self.assertGreater(ctx.bar_energy(15), ctx.mean_energy)
        self.assertGreater(lc.shift(), 0)

    def test_unfinished_bars_are_predicted_from_last_finished(self):
        rng = random.Random(7)
        lc = band_context.LiveContext(L)
        feed(lc, groove(8, rng))
        ctx = lc.fill_context(drum_follow.SongContext(L), 9)    # finite 0-7
        last = (0.6 * lc.energy_of(7) + 0.4 * lc.energy_of(6))
        for b in (8, 9, 10, 11):
            self.assertAlmostEqual(ctx.bar_energy(b), last, places=6)


class RepeatTest(unittest.TestCase):
    def accent(self, t, vel=118):
        return [(n, vel, t, t + 0.3, 'keys') for n in (60, 64, 67, 72)]

    def test_hit_predicted_only_when_it_repeated_every_4_bars(self):
        rng = random.Random(8)
        notes = groove(20, rng)
        for b in (2, 6, 10, 14):
            notes += self.accent(b * L + 3.75)
        lc = band_context.LiveContext(L)
        feed(lc, notes)
        ctx = lc.fill_context(drum_follow.SongContext(L), 18)
        self.assertEqual([round(h[0], 3) for h in ctx.hits], [18 * L + 3.75])
        self.assertGreater(ctx.hits[0][1], 0.85)
        # a 17 no: 4, 8, 16 battute prima non c'era niente in quella posizione
        lc2 = band_context.LiveContext(L)
        feed(lc2, notes)
        self.assertEqual(lc2.fill_context(drum_follow.SongContext(L), 17).hits, [])

    def test_hit_once_is_not_enough(self):
        rng = random.Random(9)
        notes = groove(20, rng) + self.accent(14 * L + 3.75)
        lc = band_context.LiveContext(L)
        feed(lc, notes)
        self.assertEqual(lc.fill_context(drum_follow.SongContext(L), 18).hits, [])
        self.assertEqual(lc.predicted_hits(18), [])
        self.assertTrue(any(abs(t - (14 * L + 3.75)) < 0.01 for t, _f in lc._hits), 'il colpo e\' riconosciuto')

    def test_stop_predicted_from_4_and_8_bars_before(self):
        notes = []
        for b in range(14):
            for k in range(L):
                t = b * L + k
                if b in (4, 8) and k >= 1:                    # stacco: accordo forte sul 2, poi silenzio fino alla dopo
                    if k == 1:
                        notes += [(n, 110, t, t + 0.4, 'keys') for n in (60, 64, 67)]
                    continue
                notes += [(n, 80, t, t + 0.9, 'keys') for n in (48, 52, 55)]
        lc = band_context.LiveContext(L)
        feed(lc, notes)
        ctx = lc.fill_context(drum_follow.SongContext(L), 12)
        self.assertEqual(len(lc._stops), 2, lc._stops)
        self.assertEqual(len(ctx.stops), 1)
        hit, resume = ctx.stops[0]
        self.assertAlmostEqual(hit, 12 * L + 1.0, places=3)
        self.assertAlmostEqual(resume - hit, lc._stops[-1][1] - lc._stops[-1][0], places=3)

    def test_section_change_detected_then_lifted_and_predicted_by_form(self):
        rng = random.Random(10)
        notes = []
        for b in range(34):
            loud = (b // 8) % 2 == 1                          # strofa 0-7, ritornello 8-15, strofa 16-23...
            notes += [n for n in groove(1, rng, (105, 120) if loud else (40, 55))
                      for n in [(n[0], n[1], n[2] + b * L, n[3] + b * L, n[4])]]
            if loud:
                notes += [(84 + k % 3, 110, b * L + k + 0.25, b * L + k + 0.5, 'keys') for k in range(L)]
        lc = band_context.LiveContext(L)
        feed(lc, notes)
        ctx = lc.fill_context(drum_follow.SongContext(L), 11)   # finite fino alla 9: il cambio a 8 si vede
        self.assertIn(8, lc._changes)
        self.assertEqual(lc._changes[8], 1)
        self.assertTrue({10, 11, 12} <= ctx.lifted)
        # la forma: cambi a 8 e 16 (e 24): a 32 (8 e 16 prima: 24 e 16) il cambio e' previsto, col fill a 31
        ctx = lc.fill_context(drum_follow.SongContext(L), 31)
        self.assertIn(32, ctx.changes)


class BassTailTest(unittest.TestCase):
    def test_bass_plan_of_this_bar_or_previous(self):
        lc = band_context.LiveContext(L)
        ctx = lc.fill_context(drum_follow.SongContext(L), 3)
        self.assertFalse(ctx.has_bass)
        lc.bar_bass(2, (0, 6, 8))
        ctx = lc.fill_context(drum_follow.SongContext(L), 3)
        self.assertTrue(ctx.has_bass)
        self.assertEqual(ctx.bar_bass(3), (0, 6, 8))           # piano della 3 non ancora fatto: quello della 2
        lc.bar_bass(3, (0, 8))
        self.assertEqual(lc.fill_context(drum_follow.SongContext(L), 3).bar_bass(3), (0, 8))

    def test_tail_is_weighted_median_of_reference_bars(self):
        notes = []
        for b in range(10):
            last = 1.0 if b in (2, 6) else 3.75               # 2 e 6 respirano (tail 3), le altre no (0.25)
            notes += [(72, 80, b * L + x, b * L + x + 0.2, 'keys') for x in (0.0, 0.5, last)]
        lc = band_context.LiveContext(L)
        feed(lc, notes)
        ctx = lc.fill_context(drum_follow.SongContext(L), 10, 9 * L)
        self.assertEqual(ctx.bar_tail(10), 3.0)                # 6 (peso .45) e 2 (.3) contro 8 (.25)
        ctx = lc.fill_context(drum_follow.SongContext(L), 11, 10 * L)
        self.assertEqual(ctx.bar_tail(11), 0.25)


class StopNowTest(unittest.TestCase):
    def setUp(self):
        self.lc = band_context.LiveContext(L)
        for k in range(8):                                    # si suona un po'
            self.lc.note_on(k, 60, 80)
            self.lc.note_off(k + 0.5, 60)

    def test_chord_then_silence_is_signalled_once(self):
        lc = self.lc
        for n in (60, 64, 67):
            lc.note_on(8.0, n, 110)
        for n in (60, 64, 67):
            lc.note_off(8.6, n)
        self.assertIsNone(lc.stop_poll(8.9))                   # silenzio troppo corto
        self.assertEqual(lc.stop_poll(9.2), (8.0, 8.6))
        self.assertIsNone(lc.stop_poll(9.5))                   # una volta sola
        self.assertFalse(lc.resumed(9.5))
        lc.note_on(10.0, 62, 90)
        self.assertTrue(lc.resumed(10.0))

    def test_single_note_or_long_chord_or_pedal_is_not_a_stop(self):
        lc = self.lc
        lc.note_on(8.0, 72, 110)
        lc.note_off(8.3, 72)
        self.assertIsNone(lc.stop_poll(9.5))                   # nota sola
        for n in (60, 64, 67):
            lc.note_on(10.0, n, 110)
        for n in (60, 64, 67):
            lc.note_off(12.0, n)
        self.assertIsNone(lc.stop_poll(13.0))                  # accordo tenuto 2 movimenti: non e' un colpo
        lc.pedal(14.0, True)
        for n in (60, 64, 67):
            lc.note_on(14.0, n, 110)
        for n in (60, 64, 67):
            lc.note_off(14.4, n)
        self.assertIsNone(lc.stop_poll(15.5))                  # pedale giu': suona ancora
        lc.pedal(15.6, False)
        self.assertIsNone(lc.stop_poll(16.0))                  # col pedale lasciato l'accordo e' durato 1.6+


class CostTest(unittest.TestCase):
    def test_fill_context_is_cheap(self):
        rng = random.Random(11)
        notes = groove(120, rng)
        notes += [(36 + i % 5, 70, b * L + i, b * L + i + 0.9, 'bass') for b in range(120) for i in range(4)]
        ev = sorted([(s, 1, n, v, p) for n, v, s, e, p in notes] + [(e, 0, n, 0, p) for n, v, s, e, p in notes])
        best = None
        for _rep in range(3):                                 # il migliore di tre giri: la macchina puo' essere carica
            lc = band_context.LiveContext(L)
            i, costs = 0, []
            for bar in range(1, 120):
                now = (bar - 1) * L
                while i < len(ev) and ev[i][0] <= now:
                    t, k, n, v, p = ev[i]
                    lc.note_on(t, n, v, p) if k else lc.note_off(t, n, p)
                    i += 1
                t0 = time.perf_counter()
                lc.fill_context(drum_follow.SongContext(L), bar, now)
                lc.bar_bass(bar, (0, 8))
                costs.append(time.perf_counter() - t0)
            med = statistics.median(costs)
            best = med if best is None else min(best, med)
        self.assertLess(best, 0.002, f'mediana {best * 1e3:.3f} ms per battuta')
        self.assertLessEqual(len(lc._bars), band_context.HISTORY + 2)   # la memoria non cresce con la sessione


if __name__ == '__main__':
    unittest.main()
