"""Accordi dal vivo da tutta la tastiera (chord_live.py): sigla come il Leggio, regole perche' la band non vada
dietro a ogni nota (melodia, isteresi, pedale, cambio legato)."""

import unittest

import helpers  # noqa: F401  (mette matsynth_web in sys.path)

import chord_live as C


def weights(*notes):
    w = [0.0] * 12
    for n in notes:
        w[n % 12] += 1.0
    return w, min(notes) % 12


def name_of(*notes):
    return C.chord_name(C.chord_of(*weights(*notes)))


class ChordOfTest(unittest.TestCase):
    """Stesse sigle di score_model.js chordOf."""

    def test_triads_and_sevenths(self):
        self.assertEqual(name_of(48, 52, 55), 'C')
        self.assertEqual(name_of(45, 48, 52), 'Am')
        self.assertEqual(name_of(43, 47, 50, 53), 'G7')
        self.assertEqual(name_of(41, 45, 48, 52), 'Fmaj7')
        self.assertEqual(name_of(50, 53, 57, 60), 'Dm7')
        self.assertEqual(name_of(47, 50, 53), 'Bdim')

    def test_inversion_is_slash(self):
        self.assertEqual(name_of(40, 48, 55), 'C/E')

    def test_c_e_a_is_am_over_c(self):          # senza settima la quinta regge l'accordo (come chordOf)
        self.assertEqual(name_of(48, 52, 57), 'Am/C')

    def test_two_notes(self):
        self.assertEqual(name_of(36, 43), 'C5')
        self.assertEqual(name_of(36, 40), 'C')          # basso + terza maggiore
        self.assertEqual(name_of(45, 48), 'Am')         # basso + terza minore
        self.assertIsNone(C.chord_of(*weights(36, 38)))  # seconda: niente

    def test_nothing(self):
        self.assertIsNone(C.chord_of([0.0] * 12, -1))
        self.assertIsNone(C.chord_of(*weights(60)))


class TrackerTest(unittest.TestCase):
    def setUp(self):
        self.tr = C.ChordTracker()
        self.t = 10.0

    def press(self, *notes, vel=90, spread=0.01):
        for n in notes:
            self.tr.note_on(n, vel, self.t)
            self.t += spread

    def release(self, *notes):
        for n in notes:
            self.tr.note_off(n, self.t)

    def wait(self, s):
        self.t += s

    def decide(self, phase=0.0):
        self.assertTrue(self.tr.ready(self.t + C.WINDOW_S))
        self.t += C.WINDOW_S
        return self.tr.update(self.t, phase)

    def test_window(self):
        self.press(48, 52, 55)
        self.assertFalse(self.tr.ready(self.t))           # finestra dell'accordo non ancora chiusa
        self.assertEqual(C.chord_name(self.decide()), 'C')

    def test_melody_note_never_changes_chord(self):
        self.press(48, 52, 55)
        self.decide()
        for n in (69, 71, 74, 77, 70):                     # La, Si, Re, Fa, Sib sopra il Do tenuto
            self.wait(0.3)
            self.press(n, vel=110)
            self.assertIsNone(self.decide(0.5))
            self.wait(0.1)
            self.release(n)
            self.tr.update(self.t)
        self.assertEqual(C.chord_name(self.tr.current), 'C')

    def test_single_note_alone_does_nothing(self):
        self.press(48, 52, 55)
        self.decide()
        self.release(48, 52, 55)
        self.wait(1.0)
        self.tr.update(self.t)
        self.press(62)                                    # una nota sola, nient'altro che suona
        self.assertIsNone(self.decide())
        self.assertEqual(C.chord_name(self.tr.current), 'C')

    def test_melody_without_chord_does_nothing(self):
        self.press(48, 52, 55)
        self.decide()
        self.release(48, 52, 55)
        self.wait(1.0)
        self.tr.update(self.t)
        for n in (57, 60, 64, 62, 65):                    # melodia a note staccate (A C E D F), nessun accordo
            self.press(n)
            self.wait(0.12)
            self.release(n)
            self.decide()
            self.wait(0.05)
        self.assertEqual(C.chord_name(self.tr.current), 'C')

    def test_common_tone_first_is_not_melody(self):
        # F tenuto, poi C legato che comincia dal Do in comune (piu' alto di F e La): e' la prima nota
        # dell'accordo, non melodia
        self.press(41, 45, 48)
        self.decide()
        self.wait(2.0)
        self.press(48, 52, 55)
        self.assertEqual(C.chord_name(self.decide(0.1)), 'C')

    def test_old_chord_released_does_not_come_back(self):
        # Am7 -> Dm7 legato, l'Am7 lasciato subito dopo; una nota di melodia non riporta il La grave al basso
        self.press(45, 48, 52, 55)
        self.decide()
        self.wait(2.0)
        self.press(50, 53, 57, 60)
        self.assertEqual(C.chord_name(self.decide()), 'Dm7')
        self.wait(0.05)
        self.release(45, 48, 52, 55)
        self.tr.update(self.t)
        self.wait(0.15)
        self.press(84)
        self.decide(0.5)
        self.assertEqual(C.chord_name(self.tr.current), 'Dm7')

    def test_colour_does_not_change_chord(self):
        self.press(48, 52, 55)
        self.decide()
        self.press(57)                                   # C6 (La attaccato da solo ma sotto? no: sopra) -> melodia
        self.wait(0.5)
        self.tr.update(self.t)                           # tenuto a lungo: C6, stessa famiglia
        self.assertEqual(self.tr.current.root, 0)

    def test_legato_change(self):
        self.press(48, 52, 55)                           # C tenuto
        self.decide()
        self.wait(1.0)
        self.press(43, 47, 50)                           # G attaccato prima di lasciare il C
        ch = self.decide()
        self.assertEqual(C.chord_name(ch), 'G')

    def test_release_then_new_chord(self):
        self.press(41, 45, 48)                           # F
        self.decide()
        self.wait(1.0)
        self.release(41, 45, 48)
        self.wait(0.01)
        self.press(43, 47, 50)                           # G subito dopo: il F lasciato cala ancora
        self.assertEqual(C.chord_name(self.decide()), 'G')

    def test_recheck_after_release(self):
        self.press(45, 48, 52)                           # Am
        self.decide()
        self.wait(0.5)
        self.release(45, 48, 52)
        self.press(52, 55, vel=60)                       # due note (Mi, Sol): C senza fondamentale? resta Am
        self.decide()
        self.assertIsNotNone(self.tr.due())              # ricontrollo quando l'Am lasciato ha finito di calare
        self.t = self.tr.due()
        self.tr.update(self.t)

    def test_pedal_holds(self):
        self.tr.set_pedal(True, self.t)
        self.press(36, 43, 52)                           # C col pedale
        self.decide()
        self.release(36, 43, 52)
        self.wait(1.0)
        self.press(76, vel=60)                           # melodia sopra il pedale
        self.assertIsNone(self.decide())
        self.assertEqual(C.chord_name(self.tr.current), 'C')
        self.tr.set_pedal(False, self.t)
        self.assertIsNotNone(self.tr.recheck_at)

    def test_inversion_changes_bass_only(self):
        self.press(48, 52, 55)
        self.decide()
        self.wait(1.0)
        self.release(48, 52, 55)
        self.press(40, 48, 55)
        ch = self.decide()
        self.assertEqual(C.chord_name(ch), 'C/E')
        self.assertEqual(ch.bass, 4)

    def test_hysteresis_off_beat(self):
        self.press(48, 52, 55)                           # C
        self.decide()
        self.wait(1.0)
        # Em sopra il C ancora tenuto: E-G-B con C basso, a meta' movimento, niente gruppo nuovo (2 note)
        self.press(59, 64, vel=50)
        self.assertIsNone(self.decide(0.5))


class StableTest(TrackerTest):
    """Accordi stabili: la sinistra da' il basso, la destra il colore; abbellimenti, note di volta e sus di
    passaggio non cambiano l'accordo, i cambi veri passano subito."""

    def settle(self, s, phase=0.5):
        """Lascia passare `s` secondi facendo le decisioni che la band farebbe (ready -> update)."""
        end = self.t + s
        while True:
            at = self.tr.due()
            if at is None or at > end:
                break
            self.t = max(self.t, at)
            self.tr.update(self.t, phase)
        self.t = end

    def tap(self, *notes, hold=0.12, vel=80):
        self.press(*notes, vel=vel, spread=0.004)
        self.settle(hold)
        self.release(*notes)
        self.settle(0.05)

    def test_embellishments_keep_chord(self):
        self.press(36, 43, 52, 55, 60)                    # C a due mani
        self.assertEqual(C.chord_name(self.decide()), 'C')
        for extra in ((62,), (69,), (65, 67), (71,), (62, 69)):   # 9, 6, sus4 di passaggio, 7+, 6/9
            self.wait(0.2)
            self.tap(*extra, hold=0.2)
            self.assertEqual(C.chord_name(self.tr.current), 'C', extra)

    def test_right_hand_varies_over_same_left(self):
        self.press(36, 43)                               # sinistra: Do-Sol tenuti
        self.press(64, 67, 72)
        self.decide()
        self.wait(0.3)
        right = (64, 67, 72, 69, 76, 65, 71, 74)
        for chord in ((69, 72, 76), (65, 69, 72), (67, 71, 74), (64, 67, 72)):   # nota di volta: C6, F/C, G/C
            self.release(*right)
            self.press(*chord, spread=0.005)
            self.settle(0.2)                             # meno di CONFIRM_BEATS movimenti: resta C
            self.assertEqual(C.chord_name(self.tr.current), 'C', chord)
        # F tenuto a lungo dalla destra sopra la stessa sinistra: e' un cambio, ma deve durare (F/C)
        self.release(*right)
        self.press(65, 69, 72, spread=0.005)
        self.settle(0.05)
        self.assertEqual(C.chord_name(self.tr.current), 'C')
        self.settle(C.CONFIRM_BEATS * self.tr.spb + 0.05)
        cur = self.tr.current
        self.assertEqual((cur.root, C.FAMILY[cur.suffix], cur.bass), (5, 'M', 0))   # F/C (col Sol tenuto: Fadd9/C)

    def test_real_change_is_immediate(self):
        self.press(36, 43, 52, 55, 60)                   # C
        self.decide()
        self.wait(1.0)
        self.release(36, 43, 52, 55, 60)
        self.press(33, 40, 52, 57, 60)                   # Am con la sinistra nuova: alla chiusura della finestra
        self.assertEqual(C.chord_name(self.decide(0.0)), 'Am')
        self.wait(1.0)
        self.release(33, 40)
        self.press(29)                                   # basso nuovo da solo sotto la destra tenuta (La-Do-Mi):
        self.assertEqual(C.chord_name(self.decide(0.5)), 'Fmaj7')   # e' la fondamentale con 3 note: subito

    def test_walking_left_hand_does_not_change(self):
        self.press(36, 52, 55, 60)                       # C
        self.decide()
        for n in (40, 43, 45, 47):                       # la sinistra cammina Mi Sol La Si, la destra tiene
            self.wait(0.05)
            self.release(36, 40, 43, 45)
            self.press(n)
            self.settle(0.2)
            self.assertEqual(self.tr.current.root, 0, n)

    def test_suffix_hysteresis(self):
        self.press(36, 52, 55, 60)                       # C
        self.decide()
        self.wait(0.5)
        self.release(36, 52, 55, 60)
        self.press(40, 50, 55, 60)                       # rivolto con la 9 dentro: C/E, la sigla resta C
        ch = self.decide()
        self.assertEqual(C.chord_name(ch), 'C/E')
        self.wait(0.5)
        self.release(40, 50, 55, 60)
        self.press(31, 50, 55, 59)                       # G
        self.assertEqual(C.chord_name(self.decide()), 'G')
        self.wait(0.5)
        self.release(31, 50, 55, 59)
        self.press(36, 52, 55, 60)                       # di nuovo C con la 9 leggera: la sigla gia' vista (C)
        self.press(62, vel=40)
        self.assertEqual(C.chord_name(self.decide()), 'C')
        self.wait(0.5)
        self.release(36, 52, 55, 60, 62)
        self.press(31, 50, 55, 59)                       # G, poi C con la 9 forte: Cadd9 (colore vero)
        self.decide()
        self.wait(0.5)
        self.release(31, 50, 55, 59)
        self.press(36, 52, 55, 60, 62)
        self.assertEqual(C.chord_name(self.decide()), 'Cadd9')

    def test_same_root_colour_needs_time(self):
        self.press(40, 47, 56, 59, 64)                   # E
        self.decide()
        self.wait(0.5)
        self.tap(62, hold=0.15)                          # la 7 di passaggio (blues): resta E
        self.assertEqual(C.chord_name(self.tr.current), 'E')
        self.press(62, vel=90)                           # la 7 tenuta: E7 dopo SAME_ROOT_BEATS movimenti
        self.settle(C.SAME_ROOT_BEATS * self.tr.spb + 0.3)
        self.assertEqual(C.chord_name(self.tr.current), 'E7')

    def test_confirm_follows_tempo(self):
        self.press(36, 43, 52, 55, 60)
        self.tr.update(self.t + C.WINDOW_S, 4.0)
        for k in range(1, 9):                            # la band passa il battito: 1 movimento = 1 s (60 BPM)
            self.tr.update(self.t + k, 4.0 + k)
        self.assertAlmostEqual(self.tr.spb, 1.0, delta=0.05)

    def test_legato_old_chord_held_then_released(self):
        self.press(45, 48, 52, 55)                       # Am7
        self.decide()
        self.wait(2.0)
        self.press(41, 45, 48, 52, spread=0.003)         # Fmaj7 legato, Am7 non ancora lasciato del tutto
        self.decide()
        self.wait(0.04)
        self.release(55)
        self.settle(0.05)
        self.assertEqual(C.chord_name(self.tr.current), 'Fmaj7')

    def test_pedal_tone_under_new_left_group(self):
        # Mi grave tenuto (pedale della sinistra) e Si-Re ribattuti con la destra che fa La-Do#-Mi (nota di volta
        # del blues): il basso resta Mi e l'accordo E7 non cambia subito
        self.press(28, 40, 47, 50, 56, 59, 62)           # E7
        self.assertEqual(self.tr.current, None)
        self.decide()
        self.wait(0.6)
        self.release(47, 50, 56, 59, 62)
        self.press(47, 50, 57, 61, 64, spread=0.005)
        self.assertIsNone(self.decide(0.5))
        self.assertEqual(self.tr.current.root, 4)


class SameChordTest(unittest.TestCase):
    def test_family(self):
        mk = lambda notes: C.chord_of(*weights(*notes))   # noqa: E731
        self.assertTrue(C.same_chord(mk((48, 52, 55)), mk((48, 52, 55, 57))))
        self.assertFalse(C.same_chord(mk((48, 52, 55)), mk((48, 51, 55))))
        self.assertFalse(C.same_chord(None, mk((48, 52, 55))))


if __name__ == '__main__':
    unittest.main()
