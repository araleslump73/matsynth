"""Band dal vivo, ondata 2: basso con stile, terzo strumento (pad/piano), risposta alle frasi, nessuna nota appesa.
Tempo vero a 240 BPM (un movimento = 0.25 s, una battuta = 1 s)."""

import time
import unittest
from collections import Counter

import mido

import helpers  # noqa: F401

import band_player
import bassist
import comper
from test_band_player import Log, press, release

BASS, INST, ANS = 1, 2, 3


def wait_for(cond, timeout=4.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def unbalanced(log, track):
    """Note rimaste accese su `track` (conto note-on meno note-off per nota)."""
    c = Counter()
    for _, tr, m in log.sent:
        if tr != track:
            continue
        if m.type == 'note_on' and m.velocity:
            c[m.note] += 1
        elif m.type in ('note_off', 'note_on'):
            c[m.note] -= 1
    return {n: k for n, k in c.items() if k > 0}     # le note-off in piu' (note-on scartate) sono innocue


class Base(unittest.TestCase):
    def make(self, **kw):
        self.log = Log()
        self.bp = band_player.BandPlayer(self.log)
        self.bp.configure(bpm=240, drum_track=9, bass_track=BASS, drum_settings={'style': 'rock'}, listen=0,
                          inst_track=INST, answer_track=ANS, **kw)
        self.addCleanup(self.bp.stop)
        return self.bp

    def on(self, track):
        return [(t, m.note, m.velocity) for t, tr, m in self.log.sent if tr == track and m.type == 'note_on'
                and m.velocity]


class BassStyleTest(Base):
    def test_root5_resolved_on_the_chord_at_send_time(self):
        bp = self.make(bass_style='root5')
        bp.start()
        press(bp, (48, 52, 55))                                   # C
        time.sleep(0.05)
        anchor, q = bp.anchor, bp.q
        time.sleep(max(0.0, anchor + 3.5 * q - time.monotonic()))
        release(bp, (48, 52, 55))
        press(bp, (43, 47, 50))                                   # G prima del movimento 4
        time.sleep(max(0.0, anchor + 8.6 * q - time.monotonic()))
        by = {round((t - anchor) / q): n % 12 for t, n, v in self.on(BASS)}
        self.assertEqual([by[0], by[1], by[2], by[3]], [0, 7, 0, 7])     # C: radice, quinta, radice, quinta
        self.assertEqual([by[4], by[5], by[6], by[7]], [7, 2, 7, 2])     # G: radice, quinta (D)...

    def test_notes_have_the_planned_length(self):
        bp = self.make(bass_style='root')
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(1.2)
        offs = [(t, tr) for t, tr, m in self.log.sent if tr == BASS and m.type == 'note_off']
        ons = self.on(BASS)
        self.assertGreaterEqual(len(offs), 2)
        # la nota dura il 90% del movimento: la off arriva prima della on dopo
        self.assertLess(offs[0][0] - ons[0][0], 0.9 * bp.q + 0.02)

    def test_late_chord_fixes_the_styled_bass(self):
        bp = self.make(bass_style='root5')
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.05)
        anchor, q = bp.anchor, bp.q
        time.sleep(max(0.0, anchor + 2 * q + 0.04 - time.monotonic()))     # movimento 2 = radice
        release(bp, (48, 52, 55))
        press(bp, (41, 45, 48))
        time.sleep(0.15)
        fixed = [(t, n) for t, n, v in self.on(BASS) if n % 12 == 5 and t > anchor + 2 * q]
        self.assertTrue(fixed)
        self.assertLess(fixed[0][0] - (anchor + 2 * q), 0.04 + 0.03 + 0.04)
        self.assertEqual(len(bp.late_fix), 1)
        bp.stop()
        self.assertEqual(unbalanced(self.log, BASS), {})

    def test_chord_change_inside_the_bar_resolves_the_next_events_on_the_new_chord(self):
        bp = self.make(bass_style='walking')
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.05)
        anchor, q = bp.anchor, bp.q
        time.sleep(max(0.0, anchor + 5.5 * q - time.monotonic()))          # meta' della battuta 1
        release(bp, (48, 52, 55))
        press(bp, (41, 45, 48))                                            # F
        time.sleep(max(0.0, anchor + 7.9 * q - time.monotonic()))
        late = [n for t, n, v in self.on(BASS) if anchor + 6.2 * q < t < anchor + 7.9 * q]
        self.assertTrue(late)
        self.assertTrue(all(n % 12 in (5, 9, 0, 3, 4) for n in late), late)    # toni di F (e non di C)

    def test_set_bass_style_live_and_unknown(self):
        bp = self.make(bass_style='root')
        with self.assertRaises(ValueError):
            bp.set_bass_style('polka')
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.3)
        bp.set_bass_style('pedal')
        time.sleep(2.2)
        self.assertEqual(bp.status()['bass_style'], 'pedal')
        anchor, q = bp.anchor, bp.q
        last = [(round((t - anchor) / q, 1), n) for t, n, v in self.on(BASS) if t > anchor + 4 * q - 0.01]
        # in 'pedal' una nota per battuta (sul battere): dopo il cambio le note cadono a multipli di 4 movimenti
        self.assertGreaterEqual(len(last), 2)
        self.assertTrue(all(abs(b / 4 - round(b / 4)) < 0.2 for b, n in last), last)
        bp.stop()
        self.assertEqual(unbalanced(self.log, BASS), {})

    def test_bass_stays_in_register_for_every_style(self):
        for style in bassist.STYLES:
            with self.subTest(style=style):
                self.log = Log()
                bp = band_player.BandPlayer(self.log)
                bp.configure(bpm=240, bass_track=BASS, bass_style=style, listen=0)
                bp.start()
                press(bp, (48, 52, 55))
                time.sleep(1.3)
                bp.stop()
                notes = [n for t, n, v in self.on(BASS)]
                self.assertTrue(notes)
                self.assertTrue(all(bassist.LOW <= n <= bassist.HIGH for n in notes))
                self.assertEqual(unbalanced(self.log, BASS), {})


class InstrumentTest(Base):
    def test_pad_is_legato_on_chord_change_and_above_the_bass(self):
        """Il cambio d'accordo del pad e' legato (le note in comune restano tenute). Il pad si muove anche da se'
        (pmove/phit/pexpr, band dal vivo 2): si guardano solo i messaggi mandati dal cambio d'accordo stesso."""
        bp = self.make(instrument='pad', bass_style='octaves')
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.05)
        anchor, q = bp.anchor, bp.q
        self.assertTrue(wait_for(lambda: self.on(INST)))
        orig = bp._inst_chord
        seen = []

        def spy(ch):                                      # i messaggi di questa chiamata e il voicing di prima
            before, n = tuple(bp._pad_v), len(self.log.sent)
            orig(ch)
            seen.append((before, [m for _, tr, m in self.log.sent[n:] if tr == INST] + list(bp._pad_q), tuple(bp._pad_v)))
        bp._inst_chord = spy
        time.sleep(max(0.0, anchor + 3.5 * q - time.monotonic()))
        release(bp, (48, 52, 55))
        press(bp, (41, 45, 48))                                            # F
        self.assertTrue(wait_for(lambda: seen, 1.0))
        time.sleep(0.2)
        before, msgs, after = seen[0]
        ons = {m.note for m in msgs if m.type == 'note_on' and m.velocity}
        offs = {m.note for m in msgs if m.type == 'note_off'}
        self.assertTrue(ons)
        self.assertTrue(offs, 'le note che non servono piu\' si spengono')
        self.assertEqual(ons & set(before), set(), 'le note in comune non si ribattono')
        # legato: le note del voicing nuovo gia' tenute (es. il Do da C a F, se il pad era sul voicing di base)
        # restano accese, le altre si accendono; si spengono solo quelle che non servono piu'
        self.assertEqual(offs & set(after), set(), (before, ons, offs))
        self.assertEqual(ons | (set(before) - offs), set(after), (before, ons, offs))
        self.assertTrue(all(n % 12 in (5, 9, 0) for n in after), after)
        # il pad sta sopra il basso
        bass = [n for t, n, v in self.on(BASS)]
        pad = [n for t, n, v in self.on(INST)]
        self.assertTrue(bass)
        self.assertGreater(min(pad), max(bass))
        bp.stop()
        self.assertEqual(unbalanced(self.log, INST), {})
        self.assertEqual(unbalanced(self.log, BASS), {})

    def test_pad_velocity_is_soft(self):
        bp = self.make(instrument='pad')
        bp.start()
        press(bp, (48, 52, 55))
        self.assertTrue(wait_for(lambda: self.on(INST)))
        self.assertTrue(all(v <= comper.START_VELOCITY['pad'] * 1.2 for _, n, v in self.on(INST)))

    def test_piano_plays_each_bar_and_stays_above_the_bass(self):
        bp = self.make(instrument='piano')
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(2.6)
        ons = self.on(INST)
        anchor, q = bp.anchor, bp.q
        bars = {int((t - anchor) // (4 * q)) for t, n, v in ons}
        self.assertTrue({0, 1, 2} <= bars, bars)
        self.assertGreater(min(n for t, n, v in ons), max(n for t, n, v in self.on(BASS)))
        self.assertTrue(all(n % 12 in (0, 4, 7) for t, n, v in ons))        # accordo di Do
        bp.stop()
        self.assertEqual(unbalanced(self.log, INST), {})

    def test_instrument_switch_live_silences_the_old_one(self):
        bp = self.make(instrument='pad')
        bp.start()
        press(bp, (48, 52, 55))
        self.assertTrue(wait_for(lambda: self.on(INST)))
        bp.set_instrument(None)
        time.sleep(0.2)
        self.assertEqual(unbalanced(self.log, INST), {})
        n = len(self.on(INST))
        time.sleep(1.2)
        self.assertEqual(len(self.on(INST)), n)
        bp.set_instrument('piano')
        time.sleep(2.4)
        self.assertGreater(len(self.on(INST)), n)
        self.assertEqual(bp.status()['instrument'], 'piano')
        bp.stop()
        self.assertEqual(unbalanced(self.log, INST), {})

    def test_unknown_instrument(self):
        bp = self.make()
        with self.assertRaises(ValueError):
            bp.set_instrument('banjo')


def _C():
    import chord_live
    return chord_live.Chord(0, '', 0, (0, 4, 7), 1.0)


def play_phrase(bp, start_notes=(72, 74, 76, 77, 79, 81), gap=0.18, hold=0.1):
    for n in start_notes:
        press(bp, (n,), 95)
        time.sleep(hold)
        release(bp, (n,))
        time.sleep(gap - hold)


class AnswerTest(Base):
    def chord_then(self, bp):
        bp.start()
        press(bp, (48, 52, 55))                       # l'accordo resta tenuto sotto la melodia
        time.sleep(0.15)

    def test_answers_after_the_rest_on_a_beat(self):
        bp = self.make(answer=True, answer_copy=0.8)
        self.chord_then(bp)
        play_phrase(bp)
        t_end = time.monotonic()
        self.assertTrue(wait_for(lambda: self.on(ANS), 4.0))
        t0 = self.on(ANS)[0][0]
        self.assertGreater(t0 - t_end, bp.q * 0.9)    # prima la pausa
        beat = (t0 - bp.anchor) / bp.q
        self.assertLess(abs(beat - round(beat)), 0.15)
        self.assertTrue(wait_for(lambda: bp.status()['answering'] is False and len(self.on(ANS)) >= 3, 6.0))
        self.assertEqual(unbalanced(self.log, ANS), {})
        self.assertGreaterEqual(bp.answers, 1)

    def test_no_answer_when_off_or_phrase_too_short(self):
        bp = self.make(answer=False)
        self.chord_then(bp)
        play_phrase(bp)
        time.sleep(1.5)
        self.assertEqual(self.on(ANS), [])
        bp.stop()
        bp2 = self.make(answer=True)
        self.chord_then(bp2)
        play_phrase(bp2, (72, 74))                    # due note: meno di min_notes
        time.sleep(1.5)
        self.assertEqual(self.on(ANS)[:0], [])
        self.assertEqual([x for x in self.on(ANS)], [])

    def test_chord_notes_are_not_a_phrase(self):
        bp = self.make(answer=True)
        bp.start()
        for chord in ((48, 52, 55), (53, 57, 60), (43, 47, 50), (48, 52, 55), (53, 57, 60)):
            press(bp, chord)
            time.sleep(0.12)
            release(bp, chord)
            time.sleep(0.1)
        time.sleep(1.5)
        self.assertEqual(self.on(ANS), [])

    def test_new_melody_note_silences_the_answer(self):
        bp = self.make(answer=True, answer_copy=1.0)
        self.chord_then(bp)
        play_phrase(bp)
        self.assertTrue(wait_for(lambda: self.on(ANS), 4.0))
        time.sleep(0.05)
        press(bp, (84,), 100)                         # ricomincio a suonare
        time.sleep(0.15)
        n = len(self.on(ANS))
        self.assertEqual(unbalanced(self.log, ANS), {}, 'note spente subito')
        self.assertFalse(bp.status()['answering'])
        time.sleep(1.5)
        self.assertEqual(len(self.on(ANS)), n, 'nessuna nota di risposta dopo che ho ripreso')
        release(bp, (84,))

    def test_playing_during_the_wait_cancels_the_pending_answer(self):
        bp = self.make(answer=True)
        self.chord_then(bp)
        play_phrase(bp)
        time.sleep(0.2)                               # frase finita da poco: risposta in calcolo o in coda, non partita
        press(bp, (79,), 90)
        time.sleep(0.05)
        release(bp, (79,))
        time.sleep(2.0)
        self.assertEqual(self.on(ANS), [])

    def test_set_answer_live_and_stop_mid_answer(self):
        bp = self.make()
        self.chord_then(bp)
        bp.set_answer(True, 0.5, ANS)
        time.sleep(0.1)
        play_phrase(bp)
        self.assertTrue(wait_for(lambda: self.on(ANS), 4.0))
        bp.stop()                                     # durante la risposta
        self.assertEqual(unbalanced(self.log, ANS), {})
        n = len(self.log.sent)
        time.sleep(0.4)
        self.assertEqual(len(self.log.sent), n)


class FreeAnswerTest(Base):
    """Modo 'free': la risposta non tace se riprendo e, in piu', la band inventa una frase ogni N battute."""

    def chord_then(self, bp):
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.15)

    def test_short_phrases_and_short_rests_are_answered_now(self):
        bp = self.make(answer=True, answer_copy=0.8)
        self.chord_then(bp)
        play_phrase(bp, (72, 74, 76), gap=0.12, hold=0.06)         # tre note, pausa di mezzo movimento
        self.assertTrue(wait_for(lambda: self.on(ANS), 4.0))

    def test_free_mode_keeps_playing_when_i_resume(self):
        bp = self.make(answer=True, answer_copy=1.0, answer_mode='free', answer_every=4)
        self.chord_then(bp)
        play_phrase(bp)
        self.assertTrue(wait_for(lambda: self.on(ANS), 4.0))
        press(bp, (84,), 100)                                      # ricomincio: in 'pause' taceva
        n = len(self.on(ANS))
        self.assertTrue(wait_for(lambda: len(self.on(ANS)) > n + 1, 3.0), 'la risposta va avanti')
        release(bp, (84,))

    def test_invents_every_n_bars_while_i_play(self):
        bp = self.make(answer=True, answer_copy=0.3, answer_mode='free', answer_every=1)
        self.chord_then(bp)
        end = time.monotonic() + 4 * bp.bar_q * bp.q + 0.5
        while time.monotonic() < end:                              # suono di continuo: nessuna pausa, nessuna frase
            press(bp, (84,), 90)
            time.sleep(0.05)
            release(bp, (84,))
            time.sleep(0.05)
        self.assertGreaterEqual(bp.answers, 2, 'frasi inventate senza che mi fermassi')
        self.assertTrue(self.on(ANS))
        for _t, note, _v in self.on(ANS):
            self.assertTrue(24 <= note <= 108)
        bp.stop()
        self.assertEqual(unbalanced(self.log, ANS), {})

    def test_pause_mode_does_not_invent(self):
        bp = self.make(answer=True, answer_mode='pause')
        self.chord_then(bp)
        time.sleep(4 * bp.bar_q * bp.q)
        self.assertEqual(self.on(ANS), [])

    def test_free_mode_does_not_learn_its_own_phrases(self):
        bp = self.make(answer=True, answer_mode='free', answer_every=1)
        self.chord_then(bp)
        before = len(bp._model)
        time.sleep(3 * bp.bar_q * bp.q)
        self.assertGreaterEqual(bp.answers, 1)
        self.assertEqual(len(bp._model), before)

    def test_switch_mode_live_and_stop_balanced(self):
        bp = self.make(answer=True, answer_mode='pause')
        self.chord_then(bp)
        bp.set_answer(True, mode='free', every=1)
        self.assertTrue(wait_for(lambda: self.on(ANS), 4.0))
        bp.set_answer(True, mode='pause')                          # tornando a 'pause' la risposta in corso tace
        time.sleep(0.2)
        self.assertEqual(unbalanced(self.log, ANS), {})
        self.assertFalse(bp.status()['answering'])
        self.assertEqual(bp.status()['answer_mode'], 'pause')


class NoHangingNotesTest(Base):
    def test_all_parts_balanced_on_stop_and_ending(self):
        for how in ('stop', 'ending'):
            with self.subTest(how=how):
                bp = self.make(instrument='piano', answer=True, bass_style='funk')
                bp.start()
                press(bp, (48, 52, 55))
                time.sleep(0.2)
                play_phrase(bp, (72, 74, 76, 77, 79), 0.15)
                time.sleep(0.9)
                if how == 'stop':
                    bp.stop()
                else:
                    bp.section('ending')
                    self.assertTrue(wait_for(lambda: bp.ended, 5.0))
                    time.sleep(0.2)
                for tr in (BASS, INST, ANS, 9):
                    self.assertEqual(unbalanced(self.log, tr), {}, (how, tr))
                self.addCleanup(bp.stop)

    def test_pad_ending_and_regeneration_leave_nothing_hanging(self):
        bp = self.make(instrument='pad', bass_style='walking')
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.3)
        bp.section('chorus')                          # rigenera le battute in coda (epoca nuova)
        time.sleep(1.5)
        bp.section('ending')
        self.assertTrue(wait_for(lambda: bp.ended, 6.0))
        time.sleep(0.2)
        for tr in (BASS, INST, 9):
            self.assertEqual(unbalanced(self.log, tr), {}, tr)


if __name__ == '__main__':
    unittest.main()
