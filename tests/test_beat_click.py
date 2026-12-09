"""Il click: quando cade (metro, tempo map, loop, preconteggio), la riserva MIDI, le impostazioni, l'export."""

import unittest

import helpers  # noqa: F401  (percorsi e finti dei moduli di sistema)

import audio_export
import beat_click
import meter
from tempo_map import TempoMap

FOUR = meter.DEFAULT


def times(clicks):
    return [(round(t, 4), a) for t, a in clicks]


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.tempo = TempoMap([(0, 60)])                    # 1 quarto = 1 s

    def window(self, t0, t1, position=0.0, loop=None, tempo=None):
        return times(beat_click.window(tempo or self.tempo, FOUR, (100.0, position), loop, t0, t1))

    def test_nothing_before_the_start(self):
        self.assertEqual(self.window(90.0, 101.5), [(100.0, 0), (101.0, 1)])

    def test_adjacent_windows_do_not_repeat_or_skip(self):
        whole = self.window(100.0, 110.0)
        parts = []
        for i in range(100):
            parts += self.window(100.0 + i * 0.1, 100.0 + (i + 1) * 0.1)
        self.assertEqual(parts, whole)

    def test_loop_restarts_on_its_downbeat(self):
        # loop di 2 battiti a meta' battuta: ogni giro ripete gli accenti di quel tratto
        got = self.window(100.0, 106.0, position=2.0, loop=(2.0, 4.0))
        self.assertEqual(got, [(100.0, 1), (101.0, 1), (102.0, 1), (103.0, 1), (104.0, 1), (105.0, 1)])
        got = self.window(103.0, 105.0, position=0.0, loop=(0.0, 3.0))
        self.assertEqual(got, [(103.0, 0), (104.0, 1)])

    def test_tempo_change(self):
        ramp = TempoMap([(0, 60), (2, 120)])
        got = self.window(100.0, 103.2, tempo=ramp)
        self.assertEqual([t for t, _a in got], [100.0, 101.0, 102.0, 102.5, 103.0])


class PlayerTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.jack, self.midi, self.cleared, self.has_jack = [], [], [], True
        self.src = {'ref': (100.0, 0.0), 'loop': None, 'tempo': TempoMap([(0, 60)]), 'meter': FOUR}
        self.player = beat_click.ClickPlayer(lambda: self.src, self._jack, lambda: self.cleared.append(1),
                                             lambda a, on: self.midi.append((a, on)), clock=lambda: self.now)
        self.player.wake = lambda: None                      # i giri si fanno a mano

    def _jack(self, t, accent):
        if self.has_jack:
            self.jack.append((round(t, 4), accent))
        return self.has_jack

    def run_until(self, end):
        while self.now < end:
            self.player.step()
            self.now = round(self.now + 0.05, 4)

    def test_each_click_once(self):
        self.run_until(102.5)
        self.assertEqual(self.jack, [(100.0, 0), (101.0, 1), (102.0, 1)])
        self.assertEqual(self.midi, [])

    def test_loop_wrap_does_not_double_the_downbeat(self):
        self.src['loop'] = (0.0, 2.0)
        self.run_until(102.01)
        self.src = dict(self.src, ref=(102.001, 0.0))        # il Play ha ricominciato il giro
        self.run_until(103.5)
        self.assertEqual([round(t) for t, _a in self.jack], [100, 101, 102, 103])

    def test_stop_clears_what_was_scheduled(self):
        self.run_until(100.1)
        self.src = None
        self.player.step()
        self.assertTrue(self.cleared)

    def test_midi_fallback_note_on_then_off(self):
        self.has_jack = False
        self.run_until(100.2)
        self.assertEqual(self.midi, [(0, True), (0, False)])


class SettingsTests(unittest.TestCase):
    def test_saved_values_are_checked(self):
        self.assertEqual(beat_click.settings(None), beat_click.DEFAULTS)
        self.assertEqual(beat_click.settings({'outputs': [3, 3], 'volume': 0.5, 'sound': 'wood'}),
                         {'outputs': [3], 'volume': 0.5, 'sound': 'wood'})
        self.assertEqual(beat_click.settings({'outputs': [0], 'volume': 2, 'sound': 'x', 'other': 1}),
                         beat_click.DEFAULTS)


class ExportLayoutTests(unittest.TestCase):
    def test_modes(self):
        port = audio_export.CLICK_PORT
        self.assertEqual(audio_export.click_layout('none', ['a'], ['b']), (['a'], ['b'], (1.0, 1.0)))
        self.assertEqual(audio_export.click_layout('mix', ['a'], ['b']), (['a', port], ['b', port], (1.0, 1.0)))
        self.assertEqual(audio_export.click_layout('left', ['a'], ['b']), ([port], ['a', 'b'], (1.0, 0.5)))
        self.assertEqual(audio_export.click_layout('right', ['a'], ['b']), (['a', 'b'], [port], (0.5, 1.0)))


class DawClickTests(unittest.TestCase):
    def setUp(self):
        self.daw = helpers.make_daw()[0]

    def test_solo_silences_the_tracks_but_not_the_export(self):
        self.assertTrue(self.daw.set_click({'solo': True}))
        self.assertTrue(self.daw.metronome_enabled)
        self.assertFalse(any(self.daw._audible))
        self.daw.begin_export()
        self.assertTrue(any(self.daw._audible))
        self.daw.end_export()
        self.assertFalse(any(self.daw._audible))
        self.daw.toggle_metronome()                          # muto: toglie anche il solo
        self.assertFalse(self.daw.click_solo)
        self.assertTrue(any(self.daw._audible))

    def test_bad_values_are_refused(self):
        for bad in ({}, {'volume': 3}, {'sound': 'x'}, {'outputs': 'x'}, {'solo': 1}, {'other': 1}, None):
            self.assertFalse(self.daw.set_click(bad), bad)
        self.assertEqual(self.daw.get_state()['click'], dict(beat_click.DEFAULTS, solo=False))


if __name__ == '__main__':
    unittest.main()
