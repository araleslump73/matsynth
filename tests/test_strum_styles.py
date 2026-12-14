"""Stili del Ritmo della chitarra (strum_styles.py): schemi, metri, andatura, voicing, passi."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import meter
import strum_styles as S

PC = {'C': 0, 'C#': 1, 'D': 2, 'D#': 3, 'E': 4, 'F': 5, 'F#': 6, 'G': 7, 'G#': 8, 'A': 9, 'A#': 10, 'B': 11}


def chord(names, low=48):
    out, last = [], low - 1
    for k in names.split():
        n = low + PC[k]
        while n <= last:
            n += 12
        out.append(n)
        last = n
    return out


def tab(v):
    k = 6 - len(v)
    return ''.join(['x'] * k + [str(n - S.TUNING[k + i]) for i, n in enumerate(v)])


class PatternTest(unittest.TestCase):
    METERS = [(4, 4), (3, 4), (2, 4), (6, 8), (12, 8), (5, 4), (7, 4), (5, 8), (7, 8), (9, 8), (11, 8), (6, 4)]

    def test_every_style_every_meter(self):
        for st in S.IDS[1:]:
            for num, den in self.METERS:
                m = meter.normalize(num, den)
                cyc = S.cycle(st, m)
                self.assertTrue(cyc, (st, num, den))
                n = len(cyc[0])
                for bar in cyc:
                    self.assertEqual(len(bar), n, (st, num, den))
                    self.assertTrue(set(bar) <= set('DdUuXxckBA123TPR.'), (st, bar))
                    self.assertIn(bar[0], S.SOUNDING | {'.'}, (st, bar))
                # griglia regolare: ogni pulsazione ha lo stesso numero di passi
                self.assertEqual(n % num, 0, (st, num, den, cyc))

    def test_odd_meters_follow_the_groups(self):
        m = meter.normalize(7, 8)                                       # 2+2+3
        self.assertEqual(S.cycle('pop', m), ['Du' + 'du' + 'Ddu'.replace('D', 'd', 1)])
        self.assertEqual(S.cycle('arpeggio', m), ['B2A2B21'])           # il basso alterna a ogni gruppo
        self.assertEqual(S.cycle('rock', meter.normalize(5, 4)), ['D.dud.dudu'])

    def test_pace(self):
        m = meter.DEFAULT
        self.assertEqual(S.bar_tokens('bossa', m, 0), 'P.T.BT.T')
        self.assertEqual(S.bar_tokens('bossa', m, 1), 'B.T.B.T.')
        self.assertEqual(S.bar_tokens('bossa', m, 0, 'double'), 'P.T.BT.TB.T.B.T.')
        self.assertEqual(S.bar_tokens('pop', m, 0, 'half'), 'D.dU')
        self.assertEqual(S.bar_tokens('pop', m, 1, 'half'), '.Udu')
        self.assertEqual(S.pace_of(None), 'normal')
        self.assertEqual(S.pace_of(0), 'half')
        self.assertEqual(S.pace_of(127), 'double')

    def test_style_values(self):
        self.assertIsNone(S.style_of(0))
        self.assertEqual(S.style_of(1), 'drums')
        for st in S.IDS:
            self.assertEqual(S.style_of(S.value_of(st)), st)
        self.assertLess(len(S.IDS), 16)                                 # 16-127: le fasce di Ripeti di prima
        self.assertEqual(S.style_of(120), 'ballad')
        self.assertEqual(S.style_of(88), 'reggae')

    def test_every_drum_style_has_a_guitar(self):
        import drummer  # noqa: F401  (gli stili della batteria sono in studio_drums.js e drum_patterns)
        with open(os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web', 'static', 'js',
                               'studio_drums.js')) as f:
            js = f.read()
        import re
        drums = re.findall(r"\['(\w+)', 'drummer\.stile_", js)
        self.assertTrue(drums)
        for d in drums:
            self.assertIn(S.FROM_DRUMS.get(d), S.IDS, d)


class VoicingTest(unittest.TestCase):
    def test_open_and_barre_chords(self):
        want = {'C E G': 'x32010', 'E G# B': '022100', 'A C E': 'x02210', 'D F# A': 'xx0232', 'G B D': '320003',
                'F A C': '133211', 'B D F#': 'x24432', 'A# D F': 'x13331', 'F# A C#': '244222', 'D F A': 'xx0231',
                'C E G B': 'x32000', 'G B D F': '320001', 'E G C': '032010'}
        for names, shape in want.items():
            self.assertEqual(tab(S.voicing(chord(names))), shape, names)

    def test_bass_note_is_kept(self):
        v = S.voicing(chord('G C E'))                               # Do/Sol
        self.assertEqual(v[0] % 12, 7)

    def test_single_notes_and_dyads_stay(self):
        self.assertEqual(S.voicing([60]), [60])
        self.assertEqual(S.voicing([48, 55]), [48, 55])


class StepTest(unittest.TestCase):
    V = [40, 47, 52, 56, 59, 64]

    def test_strings(self):
        self.assertEqual(S.strings_of('D', self.V), (self.V, True))
        self.assertEqual(S.strings_of('U', self.V), ([64, 59, 56, 52], False))
        self.assertEqual(S.strings_of('u', self.V), ([64, 59, 56], False))
        self.assertEqual(S.strings_of('B', self.V)[0], [40])
        self.assertEqual(S.strings_of('A', self.V)[0], [47])
        self.assertEqual([S.strings_of(f, self.V)[0][0] for f in '123'], [56, 59, 64])
        self.assertEqual(S.strings_of('P', self.V)[0], [40, 64])
        self.assertEqual(S.strings_of('c', self.V)[0], self.V[1:])

    def test_ghost(self):
        self.assertEqual(S.ghost('D', 'strum'), 'x')
        self.assertEqual(S.ghost('.', 'strum'), '.')
        self.assertEqual(S.ghost('2', 'finger'), '2')


if __name__ == '__main__':
    unittest.main()
