"""Risposta alle frasi (phrase_answer.py): fine frase, vincoli d'accordo/scala, registro, copia, determinismo, memoria."""

import random
import unittest

import helpers  # noqa: F401

import phrase_answer as P
import chord_live as C


def chord(root, suffix=''):
    return C._make(root, C._BY_SUFFIX[suffix], root, 1.0)


C_MAJ, G_MAJ = chord(0), chord(7)


def chord_at(beat):
    return C_MAJ if (beat % 8) < 4 else G_MAJ


SCALE = {0, 2, 4, 5, 7, 9, 11}


def make_phrase(pitches=(64, 67, 65, 62, 60, 64), onsets=(0, 1, 1.5, 2, 3, 4), dur=0.5, t0=0.0, vel=90):
    notes = []
    for i, (p, o) in enumerate(zip(pitches, onsets)):
        notes.append((p, vel, t0 + o, t0 + o + dur))
    return P._build_phrase(notes)


def listen(notes, rest=1.0, upto=None):
    """Alimenta il listener con (pitch, on, off); ritorna le frasi uscite."""
    L = P.PhraseListener(rest_beats=rest)
    out = []
    ev = []
    for p, on, off in notes:
        ev.append((on, 1, p))
        ev.append((off, 0, p))
    for t, kind, p in sorted(ev):
        r = L.note_on(p, 90, t) if kind else L.note_off(p, t)
        if r:
            out.append(r)
    if upto is not None:
        r = L.poll(upto)
        if r:
            out.append(r)
    return out


class ListenerTest(unittest.TestCase):
    NOTES = [(60, 0, 0.5), (62, 1, 1.5), (64, 2, 2.5), (65, 3, 3.5)]

    def test_finished_only_after_rest(self):
        L = P.PhraseListener()
        for p, on, off in self.NOTES:
            L.note_on(p, 90, on)
            L.note_off(p, off)
        self.assertIsNone(L.poll(4.0))          # solo 0.5 dalla fine
        ph = L.poll(4.5)
        self.assertIsNotNone(ph)
        self.assertEqual(len(ph), 4)
        self.assertEqual([e.interval for e in ph], [0, 2, 2, 1])
        self.assertIsNone(L.poll(9))            # una sola volta

    def test_needs_four_notes(self):
        L = P.PhraseListener()
        for p, on, off in self.NOTES[:3]:
            L.note_on(p, 90, on)
            L.note_off(p, off)
        self.assertIsNone(L.poll(10))

    def test_held_note_blocks(self):
        L = P.PhraseListener()
        for p, on, off in self.NOTES:
            L.note_on(p, 90, on)
            L.note_off(p, off)
        L.note_on(67, 90, 4.0)                  # ancora tenuta
        self.assertIsNone(L.poll(20))

    def test_continuing_does_not_split(self):
        self.assertEqual(listen([(60, 0, .4), (62, .5, .9), (64, 1, 1.4), (65, 1.5, 1.9)], upto=2.0), [])
        self.assertEqual(len(listen([(60, 0, .4), (62, .5, .9), (64, 1, 1.4), (65, 1.5, 1.9)], upto=3.0)), 1)

    def test_new_note_after_pause_closes_phrase(self):
        r = listen(self.NOTES + [(70, 6, 6.5)])
        self.assertEqual(len(r), 1)
        self.assertEqual(len(r[0]), 4)


class AnswerTest(unittest.TestCase):
    def run_answer(self, phrase=None, seed=1, **kw):
        phrase = phrase or make_phrase()
        return phrase, P.answer(phrase, chord_at, SCALE, random.Random(seed), **kw)

    def test_length_like_question(self):
        for copy in (0, 0.5, 1):
            ph, out = self.run_answer(copy=copy)
            self.assertTrue(out)
            end = max(b + d for b, _, d, _ in out)
            self.assertLessEqual(end, ph.span + 1e-6)
            self.assertGreater(end, ph.span * 0.6, copy)

    def test_explicit_length(self):
        _, out = self.run_answer(length=8.0, copy=0.3)
        self.assertGreater(max(b for b, _, _, _ in out), 5.0)
        self.assertLessEqual(max(b + d for b, _, d, _ in out), 8.0 + 1e-6)

    def test_stored_phrase_answers_inside_the_chord_duration_at_any_start(self):
        """Frase memorizzata (suonata tanto tempo prima) e risposta al ritorno su un accordo: corta quanto serve."""
        old = make_phrase(t0=3.0)
        for length in (1.0, 2.5, 4.0):
            for start in (32.0, 41.0):
                for seed in range(5):
                    out = P.answer(old, chord_at, SCALE, random.Random(seed), copy=0.6, length=length, model=None,
                                   start=start)
                    self.assertTrue(out, (length, start))
                    self.assertLessEqual(max(b + d for b, _, d, _ in out), length + 1e-6)
                    self.assertGreaterEqual(min(b for b, *_ in out), 0.0)

    def test_strong_notes_in_chord_others_in_scale(self):
        for seed in range(30):
            ph, out = self.run_answer(seed=seed, copy=0.5)
            start = P.answer_start(ph)
            for b, n, d, v in out:
                if abs(b % 1.0) < 1e-6 and d >= 0.4:
                    tones = chord_at(start + b).tones
                    # sul movimento: accordo (salvo nessuna nota dell'accordo nel registro, impossibile qui)
                    self.assertIn(n % 12, tones, (seed, b, n))
                else:
                    self.assertIn(n % 12, SCALE | set(chord_at(start + b).tones), (seed, b, n))

    def test_register_near_question(self):
        ph = make_phrase()
        for seed in range(30):
            _, out = self.run_answer(ph, seed=seed, copy=seed / 29.0)
            for _, n, _, _ in out:
                self.assertTrue(ph.lo - 3 <= n <= ph.hi + 3, (seed, n))

    def test_register_other_octave(self):
        ph = make_phrase(pitches=(84, 86, 88, 84, 81, 79))
        _, out = self.run_answer(ph, copy=0.2)
        for _, n, _, _ in out:
            self.assertTrue(ph.lo - 3 <= n <= ph.hi + 3)

    def test_copy_one_follows_rhythm(self):
        ph = make_phrase()
        _, out = self.run_answer(ph, copy=1.0, length=ph.span)
        iois = [round(out[i + 1][0] - out[i][0], 3) for i in range(len(out) - 1)]
        q = [round(ph[i + 1].beat - ph[i].beat, 3) for i in range(len(ph) - 1)]
        self.assertEqual(iois, q[:len(iois)])
        self.assertGreaterEqual(len(out), len(ph) - 1)

    def test_copy_one_follows_contour(self):
        ph = make_phrase(pitches=(60, 64, 67, 72, 67, 64), onsets=(0, 1, 2, 3, 4, 5))
        _, out = self.run_answer(ph, copy=1.0, length=6)
        up = [out[i + 1][1] - out[i][1] for i in range(len(out) - 1)]
        self.assertGreater(up[0], 0)
        self.assertGreater(up[1], 0)
        ps = [n for _, n, _, _ in out]
        self.assertEqual(ps.index(max(ps)), 3)      # il picco resta al quarto posto
        self.assertLess(ps[-1], ps[3])

    def test_deterministic(self):
        a = self.run_answer(seed=7, copy=0.4)[1]
        b = self.run_answer(seed=7, copy=0.4)[1]
        self.assertEqual(a, b)
        diff = any(self.run_answer(seed=s, copy=0.4)[1] != a for s in range(8, 20))
        self.assertTrue(diff)

    def test_copy_zero_uses_markov_and_learning(self):
        m = P.PhraseModel(base=())
        m.learn(make_phrase(pitches=(60, 62, 64, 62, 60), onsets=(0, 1, 2, 3, 4), dur=1.0))
        ph = make_phrase()
        out = P.answer(ph, chord_at, SCALE, random.Random(3), copy=0, model=m)
        self.assertTrue(out)

    def test_start_on_next_beat(self):
        ph = make_phrase()          # ultima nota 4..4.5
        self.assertEqual(P.answer_start(ph), 5.0)
        self.assertEqual(P.answer_start(ph, now_beat=5.5), 6.0)

    def test_empty(self):
        self.assertEqual(P.answer(P.Phrase(), chord_at, SCALE, random.Random(0)), [])

    def test_chord_none_falls_back_to_scale(self):
        ph = make_phrase()
        out = P.answer(ph, lambda b: None, SCALE, random.Random(2), copy=0.5)
        for _, n, _, _ in out:
            self.assertIn(n % 12, SCALE)


class ModelTest(unittest.TestCase):
    def test_memory_cap(self):
        m = P.PhraseModel(max_states=50)
        rng = random.Random(5)
        for _ in range(200):
            pit = [60 + rng.randint(-9, 9) for _ in range(8)]
            on = [i * rng.choice((0.5, 1, 1.5)) + i for i in range(8)]
            m.learn(make_phrase(pit, on))
        self.assertLessEqual(len(m), 50)
        self.assertIn((), m.table)
        self.assertTrue(all(len(v) <= m.MAX_NEXT for v in m.table.values()))

    def test_base_table_not_empty(self):
        self.assertGreater(len(P.PhraseModel()), 10)

    def test_scale_from_chords(self):
        sc = P.scale_from_chords([chord(0), chord(7), chord(9, 'm'), chord(5)])
        self.assertEqual(sc, SCALE)
        self.assertEqual(P.scale_from_chords([]), SCALE)
        sc = P.scale_from_chords([chord(0), chord(7, '7')])
        self.assertTrue({0, 4, 7, 11, 5} <= sc)


if __name__ == '__main__':
    unittest.main()
