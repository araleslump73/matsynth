"""Band dal vivo (band_player.py): parte al primo accordo, batteria una battuta avanti, basso sul movimento con
l'accordo del momento, correzione dell'accordo in ritardo, stop pulito. Tempo vero, BPM alto: pochi secondi."""

import time
import unittest

import mido

import helpers  # noqa: F401

import band_player
import chord_live
import phrase_answer


class Log:
    def __init__(self):
        self.sent = []

    def __call__(self, track, msg):
        self.sent.append((time.monotonic(), track, msg))

    def on(self, track):
        return [(t, m.note) for t, tr, m in self.sent if tr == track and m.type == 'note_on' and m.velocity]


def press(bp, notes, vel=90):
    for n in notes:
        bp.on_input(mido.Message('note_on', note=n, velocity=vel))


def release(bp, notes):
    for n in notes:
        bp.on_input(mido.Message('note_off', note=n))


class BandPlayerTest(unittest.TestCase):
    def setUp(self):
        self.log = Log()
        self.bp = band_player.BandPlayer(self.log)
        self.bp.configure(bpm=240, drum_track=9, bass_track=1, drum_settings={'style': 'rock'})

    def tearDown(self):
        self.bp.stop()

    def test_waits_for_first_chord(self):
        self.bp.start()
        time.sleep(0.3)
        self.assertEqual(self.log.sent, [])
        press(self.bp, (48, 52, 55))
        time.sleep(0.6)
        bass = self.log.on(1)
        self.assertTrue(bass, 'il basso parte al primo accordo')
        self.assertEqual(bass[0][1] % 12, 0)
        self.assertTrue(self.log.on(9), 'la batteria parte col basso')

    def test_follows_chords_on_the_beat(self):
        self.bp.start()
        press(self.bp, (48, 52, 55))
        time.sleep(0.05)
        anchor = self.bp.anchor
        q = self.bp.q
        # G prima del movimento 4 (a meta' del 3): il basso sul 4 suona G
        time.sleep(max(0.0, anchor + 3.5 * q - time.monotonic()))
        release(self.bp, (48, 52, 55))
        press(self.bp, (43, 47, 50))
        time.sleep(max(0.0, anchor + 4.6 * q - time.monotonic()))
        notes = {round((t - anchor) / q): n % 12 for t, n in self.log.on(1)}
        self.assertEqual(notes[0], 0)
        self.assertEqual(notes[4], 7)

    def test_late_chord_fixes_bass_now(self):
        self.bp.start()
        press(self.bp, (48, 52, 55))
        time.sleep(0.05)
        anchor, q = self.bp.anchor, self.bp.q
        # F 40 ms DOPO il movimento 2: il basso aveva gia' suonato C, si corregge subito
        time.sleep(max(0.0, anchor + 2 * q + 0.04 - time.monotonic()))
        release(self.bp, (48, 52, 55))
        press(self.bp, (41, 45, 48))
        time.sleep(0.15)
        on = self.log.on(1)
        fixed = [(t, n) for t, n in on if n % 12 == 5]
        self.assertTrue(fixed, 'il basso passa a F senza aspettare il movimento dopo')
        self.assertLess(fixed[0][0] - (anchor + 2 * q), 0.04 + chord_live.WINDOW_S + 0.03)
        self.assertEqual(len(self.bp.late_fix), 1)

    def test_drums_generated_ahead(self):
        self.bp.start()
        press(self.bp, (48, 52, 55))
        time.sleep(0.2)
        self.assertGreaterEqual(self.bp._gen_bar, 1)       # mentre suona la battuta 0, la 1 e' gia' pronta

    def test_stop_silences(self):
        self.bp.start()
        press(self.bp, (48, 52, 55))
        time.sleep(0.4)
        self.bp.stop()
        n = len(self.log.sent)
        time.sleep(0.3)
        self.assertEqual(len(self.log.sent), n, 'dopo lo stop non parte piu\' niente')
        offs = [m for _, tr, m in self.log.sent[-10:] if tr == 1 and m.type == 'note_off']
        self.assertTrue(offs, 'il basso viene spento')

    def test_timing(self):
        self.bp.start()
        press(self.bp, (48, 52, 55))
        time.sleep(1.5)
        st = self.bp.stats()
        self.assertGreater(st['events'], 10)
        self.assertLess(st['jitter_ms']['p99'], 5.0)

    def test_send_error_does_not_stop_band(self):
        def bad(track, msg):
            raise OSError('porta chiusa')
        bp = band_player.BandPlayer(bad)
        bp.configure(bpm=240)
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.3)
        self.assertTrue(bp.running)
        bp.stop()

    def test_unplayable_meter(self):
        with self.assertRaises(ValueError):
            self.bp.configure(num=1, den=4)


CRASH_NOTES = (49, 51, 52, 55, 57)


def drum_bars(log, bp, track=9):
    """{battuta: [(posizione in battuta 0-1, nota, velocity)]} dei colpi di batteria inviati."""
    out = {}
    bar_s = bp.bar_q * bp.q
    for t, tr, m in log.sent:
        if tr == track and m.type == 'note_on' and m.velocity:
            b = int((t - bp.anchor) // bar_s)
            out.setdefault(b, []).append((round(((t - bp.anchor) % bar_s) / bar_s, 3), m.note, m.velocity))
    return out


class SectionsTest(unittest.TestCase):
    """Sezioni dal vivo, dinamica, finale e stop da solo (bpm 240: una battuta = 1 s)."""

    def make(self, **kw):
        self.log = Log()
        self.bp = band_player.BandPlayer(self.log)
        kw.setdefault('listen', 0)
        self.bp.configure(bpm=240, drum_track=9, bass_track=1, drum_settings={'style': 'rock'}, **kw)
        self.addCleanup(self.bp.stop)
        return self.bp

    def test_chorus_enters_after_the_next_bar_with_crash_and_fuller(self):
        bp = self.make()
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.25)
        bp.section('chorus')
        time.sleep(0.1)
        self.assertEqual(bp.status()['section_pending'], 'chorus')
        time.sleep(4.2)
        self.assertEqual(bp._changes, [(0, 'verse'), (2, 'chorus')])      # fill nella 1, ritornello dalla 2
        bars = drum_bars(self.log, bp)
        self.assertTrue(any(p < 0.03 and n in CRASH_NOTES for p, n, v in bars[2]), 'crash sull\'uno')
        mean = lambda b: sum(v for *_, v in bars[b]) / len(bars[b])   # noqa: E731
        self.assertGreater(mean(3), mean(0) + 4, 'il ritornello suona piu\' forte')
        self.assertEqual(bp.status()['section'], 'chorus')
        self.assertIsNone(bp.status()['section_pending'])

    def test_chorus_back_to_verse_and_pending_cancel(self):
        bp = self.make()
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.25)
        bp.section('chorus')
        time.sleep(0.1)
        bp.section('verse')                       # ripensamento prima che entri: non entra
        time.sleep(0.1)
        self.assertEqual(bp._changes, [(0, 'verse')])
        self.assertIsNone(bp.status()['section_pending'])

    def test_fill_is_one_bar_then_back(self):
        bp = self.make()
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.25)
        bp.section('fill')
        time.sleep(0.1)
        self.assertEqual(bp.status()['section_pending'], 'fill')
        time.sleep(0.8)
        self.assertEqual(bp.status()['section'], 'fill')
        time.sleep(1.0)
        self.assertEqual(bp.status()['section'], 'verse')
        self.assertEqual(bp._fills, {1})
        bars = drum_bars(self.log, bp)
        # nella battuta del fill il charleston si ferma a meta' battuta (al suo posto il fill sul rullante/tom)
        hats = lambda b: len([1 for p, n, v in bars[b] if p >= 0.5 and n in (42, 44, 46)])   # noqa: E731
        self.assertGreater(hats(0), 0)
        self.assertLess(hats(1), hats(0))

    def test_regenerates_a_bar_already_queued(self):
        bp = self.make()
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.15)
        self.assertGreaterEqual(bp._gen_bar, 1)       # la 1 e' gia' in coda
        epoch = bp._epoch
        bp.section('fill')
        time.sleep(0.1)
        self.assertGreater(bp._epoch, epoch)
        self.assertEqual(bp._fills, {1})              # la battuta in coda e' stata rifatta, non la dopo

    def test_late_request_goes_to_the_bar_after(self):
        bp = self.make()
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.05)
        time.sleep(max(0.0, bp.anchor + 0.93 - time.monotonic()))   # 70 ms prima della battuta 1
        bp.section('fill')
        time.sleep(0.2)
        self.assertEqual(bp._fills, {2})

    def test_ending_stops_the_band_and_silences_the_bass(self):
        bp = self.make()
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.25)
        bp.section('ending')
        time.sleep(0.1)
        self.assertEqual(bp.status()['section_pending'], 'ending')
        end = time.monotonic() + 4.0
        while bp.running and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(bp.ended)
        self.assertFalse(bp.running)
        self.assertTrue(bp.status()['ended'])
        t_end = bp.anchor + 1 * 2.0 * bp.bar_q * bp.q            # fine della battuta del finale (la 1)
        bars = drum_bars(self.log, bp)
        self.assertTrue(any(p < 0.03 and n in CRASH_NOTES for p, n, v in bars[1]), 'il finale: crash sull\'uno')
        self.assertNotIn(2, bars)
        bass_on_after = [t for t, n in self.log.on(1) if t > bp.anchor + 1.0 * bp.bar_q * bp.q + 0.05]
        self.assertEqual(bass_on_after, [], 'dopo il battere del finale il basso tace')
        self.assertTrue([m for _, tr, m in self.log.sent if tr == 1 and m.type == 'note_off'])
        n = len(self.log.sent)
        time.sleep(0.4)
        self.assertEqual(len(self.log.sent), n, 'ferma da sola: non parte piu\' niente')
        self.assertLess(self.log.sent[-1][0], t_end + 0.2)
        bp.stop()                                                # stop dopo la fine da sola: innocuo

    def test_auto_stop_after_two_silent_bars(self):
        bp = self.make(auto_stop=True)
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.5)
        release(bp, (48, 52, 55))
        t0 = time.monotonic()
        end = t0 + 8.0
        while bp.running and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(bp.ended)
        self.assertGreaterEqual(time.monotonic() - t0, 2.0 * bp.bar_q * bp.q - 0.1)   # non prima di 2 battute

    def test_holding_or_pedal_keeps_the_band_going(self):
        bp = self.make(auto_stop=True)
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(2.6)
        self.assertTrue(bp.running)               # note tenute: niente stop
        release(bp, (48, 52, 55))
        bp.on_input(mido.Message('control_change', control=64, value=127))
        time.sleep(2.6)
        self.assertTrue(bp.running)               # pedale giu': niente stop

    def test_intro_is_quieter(self):
        bp = self.make(section='intro')
        bp.start()
        press(bp, (48, 52, 55))
        time.sleep(0.25)
        self.assertEqual(bp.status()['section'], 'intro')
        bp.section('verse')
        time.sleep(4.0)
        bars = drum_bars(self.log, bp)
        mean = lambda b: sum(v for *_, v in bars[b]) / len(bars[b])   # noqa: E731
        self.assertLess(mean(0), mean(3) - 4)

    def test_section_before_start_and_unknown(self):
        bp = self.make()
        bp.section('chorus')
        self.assertEqual(bp.section0, 'chorus')
        bp.start()
        self.assertEqual(bp.status()['section'], 'chorus')
        with self.assertRaises(ValueError):
            bp.section('bridge')

    def test_listen_zero_ignores_dynamics_and_listen_follows_it(self):
        """La forza segue la dinamica RELATIVA alla sessione (band_context): dopo 6 battute forti, due piano
        abbassano la batteria; con listen 0 niente cambia."""
        def total(listen, calm):
            bp = band_player.BandPlayer(Log())
            bp.configure(bpm=120, drum_settings={'style': 'rock'}, listen=listen)
            bp.anchor = time.monotonic() - 8.5 * bp.bar_q * bp.q
            bp._seed = 3
            for b in range(8):
                soft = calm and b >= 6
                n, vel = (6, 70) if soft else (12, 120)
                for i in range(n):
                    t = b * 4.0 + i * 4.0 / n
                    bp._lc.note_on(t, 60 + i % 12, vel)
                    bp._lc.note_off(t + 0.2, 60 + i % 12)
            return sum(d[2] for _, k, d in bp._gen_events(9) if k == "drum" and (d[0] & 0xF0) == 0x90)
        self.assertEqual(total(0.0, False), total(0.0, True))
        self.assertGreater(total(1.0, False), total(1.0, True))

    def test_odd_meter_and_status_fields(self):
        bp = self.make()
        bp.configure(bpm=240, num=7, den=8, groups=[2, 2, 3], listen=0.7, auto_stop=True)
        bp.start()
        st = bp.status()
        self.assertEqual((st['num'], st['den'], st['groups']), (7, 8, [2, 2, 3]))
        self.assertEqual((st['listen'], st['auto_stop'], st['ended']), (0.7, True, False))
        bp.set_listen(2)
        bp.set_auto_stop(False)
        self.assertEqual((bp.status()['listen'], bp.status()['auto_stop']), (1.0, False))


# ── risposte legate all'accordo e batteria "Segue me / Da sola": deterministiche, orologio finto, senza thread ──
class FakeClock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


def C(root):
    return chord_live.Chord(root, '', root, (root, (root + 4) % 12, (root + 7) % 12), 1.0)


def make_phrase(first_beat, step=0.5, notes=(72, 74, 76, 77), dur=0.3):
    """Una frase vera, passata dal PhraseListener (pausa 0.5 quarti, minimo 3 note)."""
    pl = phrase_answer.PhraseListener(0.5, 3)
    b = first_beat
    for n in notes:
        pl.note_on(n, 90, b)
        pl.note_off(n, b + dur)
        b += step
    ph = pl.poll(b + 2.0)
    assert ph
    return ph


class Sim(unittest.TestCase):
    """Un BandPlayer fermo (_running False) pilotato a mano: bpm 120 (un quarto = 0.5 s), battuta da 4 quarti."""

    def make(self, **kw):
        self.clock = FakeClock()
        self.sent = []
        self.bp = band_player.BandPlayer(lambda tr, m: self.sent.append((tr, m)), clock=self.clock)
        kw.setdefault('listen', 0)
        kw.setdefault('answer', True)
        self.bp.configure(bpm=120, drum_settings={'style': 'rock'}, answer_track=3, **kw)
        bp = self.bp
        bp.anchor = self.clock.t
        bp.tracker.current = C(0)
        bp._chords_hist.append(C(0))
        bp._chord_log.append((0.0, C(0)))
        return bp

    def at(self, beat):
        self.clock.t = self.bp.anchor + beat * self.bp.q
        return self.clock.t

    def change(self, beat, root):
        """Il tracker passa a un accordo nuovo al battito `beat`."""
        now = self.at(beat)
        ch = C(root)
        self.bp.tracker.current = ch
        self.bp._chords_hist.append(ch)
        self.bp._on_chord(ch, now, beat)

    def jobs(self):
        out = list(self.bp._ans_in)
        self.bp._ans_in.clear()
        return out

    def run_job(self, job):
        self.bp._gen_answer(*job)
        self.bp._ans_take(self.clock.t)

    def ans_on(self):
        return [m.note for tr, m in self.sent if tr == 3 and m.type == 'note_on' and m.velocity]


KEY_C = (0, 'M')


class ChordBoundAnswerTest(Sim):
    def test_phrase_on_changed_chord_is_not_answered_but_remembered(self):
        bp = self.make()
        self.change(4.0, 7)                                     # G arriva prima che la frase sia finita
        ph = make_phrase(2.0)                                   # ultimo attacco a 3.5, ancora su C
        self.at(4.4)
        bp._phrase_done(ph, True)
        jobs = self.jobs()
        self.assertEqual(len(jobs), 1)
        self.assertIsNone(jobs[0][1], 'nessuna risposta (start None): solo imparare')
        self.assertIs(jobs[0][4], ph)
        self.assertEqual(list(bp._phrase_mem[KEY_C][0]), [ph])
        self.assertFalse(bp._ans_busy)

    def test_phrase_late_closure_is_remembered_too(self):
        bp = self.make()
        ph = make_phrase(0.0)
        self.at(3.0)
        bp._phrase_done(ph, False)                              # chiusa tardi: respond=False
        self.assertEqual(list(bp._phrase_mem[KEY_C][0]), [ph])
        self.assertIsNone(self.jobs()[0][1])

    def test_phrase_on_same_chord_is_answered_now_with_its_length(self):
        bp = self.make()
        ph = make_phrase(1.0)                                   # attacchi 1..2.5, span 2.3
        self.at(3.2)
        bp._phrase_done(ph, True)
        (src, start, length, epoch, learn, limit), = self.jobs()
        self.assertIs(src, ph)
        self.assertEqual(start, 4.0)                            # primo movimento intero dopo ANS_LEAD_S
        self.assertAlmostEqual(length, ph.span)
        self.assertIsNone(limit)
        self.assertTrue(bp._ans_busy)
        self.assertEqual(bp._phrase_mem, {})

    def test_known_duration_limits_or_skips_the_answer(self):
        bp = self.make()
        bp._chord_dur[KEY_C] = 5.0                              # l'ultima volta C e' durato 5 quarti
        ph = make_phrase(1.0)
        self.at(3.2)
        bp._phrase_done(ph, True)
        (src, start, length, *_), = self.jobs()
        self.assertEqual((start, length), (4.0, 1.0))           # resta 1 quarto: lunghezza = min(span, rimasto)
        bp._ans_busy, bp._ans_inflight = False, 0
        bp._chord_dur[KEY_C] = 4.5                              # resta mezzo quarto: non rispondere, memorizzare
        bp._phrase_done(make_phrase(1.0), True)
        self.assertIsNone(self.jobs()[0][1])
        self.assertEqual(len(bp._phrase_mem[KEY_C][0]), 1)

    def test_return_to_chord_answers_for_the_previous_duration(self):
        bp = self.make()
        self.change(4.0, 7)
        self.at(4.4)
        bp._phrase_done(make_phrase(2.0), True)
        self.jobs()
        self.change(8.0, 0)                                     # ritorno su C, che era durato 4 quarti
        self.assertEqual(bp._chord_dur[KEY_C], 4.0)
        (src, start, length, epoch, learn, limit), = self.jobs()
        self.assertIsNotNone(src)
        self.assertEqual(start, 9.0)
        self.assertEqual(limit, 12.0)
        self.assertAlmostEqual(length, 3.0)                     # 4 quarti meno il tempo di partire
        self.assertIsNone(learn, 'una frase di ritorno non si impara')
        self.assertTrue(bp._ans_busy)
        self.run_job((src, start, length, epoch, learn, limit))
        self.assertTrue(bp._heap)
        for t, _s, kind, data in bp._heap:
            self.assertEqual(kind, 'ans')
            self.assertLessEqual(t, bp.time_of(12.0) + 1e-6, 'tutte le note dentro la durata dell\'accordo')

    def test_chord_change_cuts_the_answer_in_progress(self):
        bp = self.make()
        self.at(1.0)
        bp._ans_busy = True
        bp._push(bp.time_of(2.0), 'ans', (64, 1.0, 80))
        bp._push(bp.time_of(3.0), 'ans', (65, 1.0, 80))
        bp._fire('ans', (60, 2.0, 80), bp.time_of(1.0))         # una nota gia' accesa (con la sua note-off in coda)
        self.assertEqual(self.ans_on(), [60])
        epoch = bp._ans_epoch
        self.change(2.5, 7)
        self.assertGreater(bp._ans_epoch, epoch, 'i calcoli in volo sono scartati')
        self.assertFalse([e for e in bp._heap if e[2] == 'ans'])
        offs = [m.note for tr, m in self.sent if tr == 3 and m.type == 'note_off']
        self.assertEqual(offs, [60])
        self.assertEqual(bp._ans_on, {})

    def test_cut_works_even_if_busy_flag_is_false(self):
        bp = self.make()
        bp._ans_busy = False
        bp._push(bp.time_of(2.0), 'ans', (64, 1.0, 80))
        self.change(1.0, 7)
        self.assertFalse([e for e in bp._heap if e[2] == 'ans'])

    def test_stale_answer_computed_before_the_change_is_dropped(self):
        bp = self.make()
        ph = make_phrase(1.0)
        self.at(3.2)
        bp._phrase_done(ph, True)
        job = self.jobs()[0]
        self.change(3.5, 7)                                     # cambia mentre band-gen calcola
        bp._gen_answer(*job)
        self.assertFalse(bp._ans_done, 'epoca vecchia: niente da suonare')

    def test_rotation_over_the_last_three_phrases(self):
        bp = self.make()
        phs = [make_phrase(i * 10.0) for i in range(4)]
        for ph in phs:
            bp._remember(KEY_C, ph)
        self.assertEqual(list(bp._phrase_mem[KEY_C][0]), phs[1:], 'ne restano tre')
        order = []
        beat = 8.0
        for _ in range(4):
            self.change(beat, 7)
            self.change(beat + 4.0, 0)
            order.append(self.jobs()[-1][0])
            beat += 8.0
        self.assertEqual(order, [phs[1], phs[2], phs[3], phs[1]])

    def test_no_return_answer_while_i_am_playing_melody_in_pause_mode(self):
        bp = self.make()
        bp._remember(KEY_C, make_phrase(0.0))
        self.change(4.0, 7)
        bp._last_mel_beat = 7.5                                 # suono melodia: tornato su C a 8.0, 0.5 quarti dopo
        self.change(8.0, 0)
        self.assertEqual(self.jobs(), [])
        self.change(12.0, 7)
        bp._last_mel_beat = 8.0                                 # riposo da piu' di un quarto
        self.change(16.0, 0)
        self.assertEqual(len(self.jobs()), 1)

    def test_free_mode_answers_the_return_even_while_playing(self):
        bp = self.make(answer_mode='free', answer_every=1)
        bp._remember(KEY_C, make_phrase(0.0))
        self.change(4.0, 7)
        self.jobs()
        bp._last_mel_beat = 7.9
        self.change(8.0, 0)
        jobs = self.jobs()
        self.assertEqual(len(jobs), 1)
        self.assertIsNotNone(jobs[0][0])

    def test_immediate_answer_cut_by_a_change_is_remembered_and_comes_back(self):
        bp = self.make()
        ph = make_phrase(1.0)
        self.at(3.2)
        bp._phrase_done(ph, True)                               # risposta subito su C, parte a 4.0
        job = self.jobs()[0]
        self.run_job(job)
        self.assertNotIn(KEY_C, bp._phrase_mem)
        self.change(5.0, 7)                                     # G a meta' della risposta: tagliata
        self.assertEqual(list(bp._phrase_mem[KEY_C][0]), [ph], 'la frase tagliata va in memoria per C')
        self.assertIsNone(bp._ans_src)
        self.change(9.0, 0)                                     # ritorno su C: la riprende
        (src, start, *_), = self.jobs()
        self.assertIs(src, ph)

    def test_finished_answer_is_not_remembered_on_the_next_change(self):
        bp = self.make()
        ph = make_phrase(1.0)
        self.at(3.2)
        bp._phrase_done(ph, True)
        self.run_job(self.jobs()[0])
        self.change(20.0, 7)                                    # la risposta e' finita da un pezzo
        self.assertNotIn(KEY_C, bp._phrase_mem)

    def test_bounce_does_not_spoil_the_duration_and_resumes(self):
        bp = self.make()
        bp._chord_dur[KEY_C] = 8.0
        ph = make_phrase(1.0)
        self.at(3.2)
        bp._phrase_done(ph, True)
        self.run_job(self.jobs()[0])
        self.change(5.0, 7)                                     # G sbagliato per un attimo...
        self.change(5.25, 0)                                    # ... e di nuovo C
        self.assertEqual(bp._chord_dur[KEY_C], 8.0, 'la durata di C resta quella vera')
        self.assertEqual([b for b, _c in bp._chord_log], [0.0], 'il rimbalzo non e\' un cambio')
        (src, start, length, epoch, learn, limit), = self.jobs()
        self.assertIs(src, ph)
        self.assertEqual(limit, 8.0, 'C resta cominciato a 0')

    def test_answer_off_or_ending_makes_no_return_answer(self):
        bp = self.make(answer=False)
        bp._remember(KEY_C, make_phrase(0.0))
        self.change(4.0, 7)
        self.change(8.0, 0)
        self.assertEqual(self.jobs(), [])


class FreeInventTest(Sim):
    def test_invents_at_chord_change_for_the_estimated_duration(self):
        bp = self.make(answer_mode='free', answer_every=1)
        bp._last_phrase = make_phrase(0.0)
        bp._chord_dur[(7, 'M')] = 4.0                           # G dura di solito 4 quarti
        self.change(4.0, 7)
        (src, start, length, epoch, learn, limit), = self.jobs()
        self.assertIs(src, bp._last_phrase)
        self.assertEqual(start, 5.0)
        self.assertAlmostEqual(length, 4.0 * band_player.ANS_FREE_FILL)
        self.assertEqual(limit, 8.0)
        self.assertIsNone(learn)

    def test_invent_prefers_remembered_phrase_then_seed(self):
        bp = self.make(answer_mode='free', answer_every=1)
        mem, last = make_phrase(0.0), make_phrase(5.0)
        bp._remember((7, 'M'), mem)
        bp._last_phrase = last
        self.change(4.0, 7)
        self.assertIs(self.jobs()[0][0], mem)
        self.change(8.0, 4)                                     # E: niente in memoria -> l'ultima frase
        self.assertIs(self.jobs()[0][0], last)
        bp._last_phrase = None
        self.change(12.0, 2)
        job = self.jobs()[0]
        self.assertIsNone(job[0])                               # niente: band-gen parte da una frase inventata
        self.run_job(job)
        self.assertTrue(bp._heap, 'la frase di partenza inventata suona lo stesso')

    def test_at_most_one_every_n_bars(self):
        bp = self.make(answer_mode='free', answer_every=2)
        self.change(4.0, 7)                                     # battuta 1: inventa
        self.assertEqual(len(self.jobs()), 1)
        self.change(8.0, 0)                                     # battuta 2: troppo presto
        self.assertEqual(self.jobs(), [])
        self.change(12.0, 7)                                    # battuta 3: sono passate 2 battute
        self.assertEqual(len(self.jobs()), 1)

    def test_reinvents_at_bar_start_on_a_long_chord_only_if_previous_phrase_is_over(self):
        bp = self.make(answer_mode='free', answer_every=2)
        self.at(8.0)
        bp._invent(3)
        (src, start, length, *_), = self.jobs()
        self.assertEqual(start, 12.0)                           # a inizio battuta
        bp._invent(4)
        self.assertEqual(self.jobs(), [], 'una ogni 2 battute')
        bp._invent(5)
        self.assertEqual(self.jobs(), [], 'la frase prima non e\' ancora finita (in calcolo)')
        bp._ans_inflight, bp._ans_busy = 0, False
        bp._ans_end = bp.time_of(21.0)                          # ... suona ancora oltre l'inizio della battuta 5
        bp._invent(5)
        self.assertEqual(self.jobs(), [])
        bp._ans_end = bp.time_of(19.0)
        bp._invent(5)
        self.assertEqual(len(self.jobs()), 1)

    def test_no_invent_at_bar_start_when_the_chord_is_about_to_change(self):
        bp = self.make(answer_mode='free', answer_every=1)
        bp._chord_dur[KEY_C] = 4.0                              # C dura una battuta: cambia proprio a 4.0
        self.at(1.0)
        bp._invent(1)
        self.assertEqual(self.jobs(), [], 'ci pensa _on_chord al cambio')
        bp._chord_dur[KEY_C] = 6.0                              # resta mezza battuta: inventa fino al cambio
        bp._invent(1)
        (src, start, length, epoch, learn, limit), = self.jobs()
        self.assertEqual((start, limit), (4.0, 6.0))
        self.assertLessEqual(length, 2.0)

    def test_free_answer_replaces_the_invention_still_playing(self):
        bp = self.make(answer_mode='free', answer_every=1)
        self.at(1.0)
        bp._ans_busy = True
        bp._push(bp.time_of(4.5), 'ans', (64, 1.0, 80))         # frase inventata ancora in coda
        bp._ans_end = bp.time_of(6.0)
        ph = make_phrase(1.0)
        self.at(3.2)
        bp._phrase_done(ph, True)
        self.assertFalse([e for e in bp._heap if e[2] == 'ans'], 'niente frasi sovrapposte')
        self.assertIs(self.jobs()[0][0], ph)

    def test_cut_resets_the_answer_end(self):
        bp = self.make(answer_mode='free', answer_every=1)
        bp._ans_busy = True
        bp._ans_end = bp.time_of(30.0)
        self.change(2.0, 7)
        self.assertEqual(bp._ans_end, 0.0)

    def test_pause_mode_does_not_invent(self):
        bp = self.make(answer_mode='pause')
        bp._invent(3)
        self.assertEqual(self.jobs(), [])


class DrumModeTest(Sim):
    def drive(self, bp, bars, stats_fn=None):
        """Come _gen_ask: a meta' di ogni battuta b chiede la b+1 (qui b) e l'automatico guarda fino a b+2."""
        for b in range(bars):
            now = self.at(b * bp.bar_q + 1.0)
            if stats_fn:
                bp._stats = {k: stats_fn(k) for k in range(b + 1)}
            bp._auto_sections(b + 1, now)

    def test_configure_and_set_drum_mode(self):
        bp = self.make()
        self.assertEqual(bp.drum_mode, 'follow')
        self.assertEqual(bp.status()['drum_mode'], 'follow')
        self.assertFalse(bp.status()['section_auto'])
        bp.set_drum_mode('own')
        self.assertEqual(bp.drum_mode, 'own')
        with self.assertRaises(ValueError):
            bp.set_drum_mode('boh')
        with self.assertRaises(ValueError):
            bp.configure(drum_mode='boh')
        bp._running = True                                      # a band accesa passa da _control
        bp.set_drum_mode('follow')
        self.assertEqual(bp.drum_mode, 'own')
        bp._take_requests(self.clock.t)
        self.assertEqual(bp.drum_mode, 'follow')
        bp._running = False

    def test_own_changes_only_on_8_bar_boundaries_and_flags_auto(self):
        bp = self.make(drum_mode='own')
        bp._seed = 7
        self.drive(bp, 60)
        entries = [b for b, _n in bp._changes[1:]]
        self.assertTrue(entries, 'in 60 battute la band cambia sezione da sola')
        self.assertTrue(all(b % 8 == 0 for b in entries), entries)
        self.assertTrue(set(entries) <= bp._auto_entries)
        for (b0, n0), (b1, n1) in zip(bp._changes, bp._changes[1:]):
            if n0 == 'intro':
                self.assertEqual(n1, 'verse')
            self.assertNotEqual(n0, n1)
        self.at(entries[0] * bp.bar_q + 0.5)
        self.assertTrue(bp.status()['section_auto'])
        self.at(0.5)
        self.assertFalse(bp.status()['section_auto'])

    def test_own_is_deterministic_for_a_seed_and_ignores_dynamics(self):
        a = self.make(drum_mode='own', listen=1.0)
        a._seed = 11
        self.drive(a, 50, lambda k: [12, 12 * 120])
        ch_a = list(a._changes)
        b = self.make(drum_mode='own', listen=1.0)
        b._seed = 11
        self.drive(b, 50, lambda k: [0, 0])
        self.assertEqual(ch_a, list(b._changes))
        self.assertEqual(b._energy(5), band_player.PLAN_ENERGY[b._steady(5)])      # niente _live_shift

    def test_own_uses_4_bar_boundaries_with_long_bars(self):
        bp = self.make(drum_mode='own', num=7, den=4)
        bp._seed = 3
        self.drive(bp, 80)
        entries = [b for b, _n in bp._changes[1:]]
        self.assertTrue(entries)
        self.assertTrue(all(b % 4 == 0 for b in entries))
        self.assertTrue(any(b % 8 for b in entries), entries)

    def test_pad_suspends_the_automatic_for_8_bars(self):
        bp = self.make(drum_mode='own')
        bp._seed = 7
        self.at(0.5)
        bp._req.append('chorus')
        bp._take_requests(self.clock.t)                         # pad Ritornello: entra alla battuta 2
        self.assertEqual(bp._changes, [(0, 'verse'), (2, 'chorus')])
        self.assertEqual(bp._auto_hold, 1 + band_player.AUTO_HOLD_BARS)
        self.drive(bp, 8)                                       # fino alla valutazione della battuta 9 (esclusa dal blocco)
        self.assertEqual(bp._changes, [(0, 'verse'), (2, 'chorus')], 'niente cambi automatici durante il blocco')
        self.assertFalse(bp._auto_entries)
        self.at(2.5 * bp.bar_q)
        self.assertFalse(bp.status()['section_auto'], 'la sezione e\' di un pad')
        bp2 = self.make(drum_mode='own')                        # senza pad lo stesso seme cambierebbe sezione
        bp2._seed = 7
        self.drive(bp2, 60)
        self.assertTrue(bp2._auto_entries)

    def test_follow_chorus_when_i_play_loud_and_dense_then_back_when_i_calm_down(self):
        bp = self.make(drum_mode='follow', listen=1.0)
        loud = lambda k: [12, 12 * 120]                          # noqa: E731
        soft = lambda k: [2, 2 * 55]                             # noqa: E731
        self.drive(bp, 6, loud)
        self.assertEqual(bp._changes, [(0, 'verse'), (4, 'chorus')], 'forte e fitto: ritornello al confine di 4')
        self.assertIn(4, bp._auto_entries)
        self.drive(bp, 20, lambda k: loud(k) if k < 6 else soft(k))
        names = [n for _b, n in bp._changes]
        self.assertEqual(names[:3], ['verse', 'chorus', 'verse'], 'cala la dinamica: torna la strofa')
        self.assertTrue(all(b % 4 == 0 for b, _n in bp._changes))
        self.assertTrue(all(b1 - b0 >= band_player.AUTO_MIN_BARS for (b0, _), (b1, _) in zip(bp._changes, bp._changes[1:])))

    def test_follow_hysteresis_keeps_the_verse_on_middling_dynamics(self):
        bp = self.make(drum_mode='follow', listen=1.0)
        self.drive(bp, 30, lambda k: [5, 5 * 80])               # ne' forte ne' piano
        self.assertEqual(bp._changes, [(0, 'verse')])

    def test_follow_silence_goes_to_intro_and_comes_back(self):
        bp = self.make(drum_mode='follow', listen=1.0)
        self.drive(bp, 8, lambda k: [0, 0])
        self.assertEqual(bp._changes[:2], [(0, 'verse'), (4, 'intro')])
        self.drive(bp, 14, lambda k: [5, 5 * 80])
        self.assertEqual([n for _b, n in bp._changes][:3], ['verse', 'intro', 'verse'])

    def test_follow_with_listen_zero_does_not_change_sections(self):
        bp = self.make(drum_mode='follow', listen=0.0)
        self.drive(bp, 30, lambda k: [12, 12 * 120])
        self.assertEqual(bp._changes, [(0, 'verse')])

    def test_follow_context_comes_from_band_context(self):
        """In 'follow' il SongContext lo riempie band_context dalle note che il thread che suona gli passa (tail
        dalla battuta 4 prima, energia contro la media della sessione scalata da listen, basso della band)."""
        bp = self.make(drum_mode='follow', listen=0.5)
        bp._running = True
        t0 = bp.anchor
        # battuta 4 (quarti 16-20): attacchi a 16, 18.5 e 19.2 (melodia)
        for beat in (16.0, 18.5, 19.2):
            bp.on_input(mido.Message('note_on', note=72, velocity=90))
            bp._inbox[-1] = (t0 + beat * bp.q, bp._inbox[-1][1])
            bp.on_input(mido.Message('note_off', note=72))
            bp._inbox[-1] = (t0 + (beat + 0.2) * bp.q, bp._inbox[-1][1])
        bp._take_input()
        bp._running = False
        bp._lc.bar_bass(8, (0, 8))
        self.at(30.0)
        ctx = bp._context(8)
        self.assertAlmostEqual(ctx.bar_tail(8), 0.8, places=2)        # battuta 4: 20 - 19.2
        self.assertEqual(ctx.bar_busy(8), 2)                          # attacchi a 18.5 e 19.2 negli ultimi 2 movimenti
        self.assertEqual(ctx.bar_bass(8), (0, 8))
        self.assertTrue(ctx.has_bass)
        # listen 0.5: energia come band_context; listen 1: deviazione dalla media raddoppiata
        e8, m = ctx.bar_energy(4), ctx.mean_energy
        bp.listen = 1.0
        e8b = bp._context(8).bar_energy(4)
        self.assertAlmostEqual(e8b, band_player.BandPlayer._scaled(e8, m, 2.0), places=6)
        own = self.make(drum_mode='own', listen=1.0)
        own._lc.note_on(16.0, 72, 90)
        own._lc.note_off(19.2, 72)
        self.assertEqual(own._context(8).bar_tail(8), 4.0, 'Da sola: niente ascolto')
        self.assertEqual(own._context(8).mean_energy, band_player.REF_ENERGY)

    def test_ending_drops_section_changes_already_decided(self):
        bp = self.make(drum_mode='own')
        bp._changes = [(0, 'verse'), (2, 'chorus')]
        bp._auto_entries = {2}
        self.at(0.5)
        bp._plan('ending', self.clock.t)                        # finale alla battuta 1
        self.assertEqual(bp._end_bar, 1)
        self.assertEqual(bp._changes, [(0, 'verse')])
        self.assertFalse(bp._auto_entries)
        n = len(bp._changes)
        self.drive(bp, 20)
        self.assertEqual(len(bp._changes), n, 'niente cambi automatici dopo il finale')

    def test_long_session_keeps_history_bounded(self):
        bp = self.make(drum_mode='own')
        bp._seed = 5
        self.drive(bp, 3000)
        self.assertLessEqual(len(bp._changes), 33)
        self.assertLessEqual(len(bp._auto_entries), 33)
        self.assertTrue(all(b1 > b0 for (b0, _), (b1, _) in zip(bp._changes, bp._changes[1:])))
        for b in range(0, 3000 * 4, 400):
            bp._count(bp.anchor + b * bp.q, 90)
        self.assertLessEqual(len(bp._stats), 10)


class ChordChangeRealTimeTest(unittest.TestCase):
    """Con i thread veri (240 BPM: un movimento = 0.25 s): cambio d'accordo durante la risposta."""

    def test_chord_change_silences_the_answer_and_nothing_follows(self):
        log = Log()
        bp = band_player.BandPlayer(log)
        bp.configure(bpm=240, drum_settings={'style': 'rock'}, listen=0, answer=True, answer_copy=1.0,
                     answer_track=3)
        try:
            bp.start()
            press(bp, (48, 52, 55))
            time.sleep(0.2)
            for n in (72, 74, 76, 77, 79, 81):
                press(bp, (n,), 95)
                time.sleep(0.1)
                release(bp, (n,))
                time.sleep(0.08)
            end = time.monotonic() + 4.0
            while not log.on(3) and time.monotonic() < end:
                time.sleep(0.01)
            self.assertTrue(log.on(3), 'la risposta sull\'accordo della frase parte')
            release(bp, (48, 52, 55))
            press(bp, (43, 47, 50))                              # G: il cambio taglia la risposta
            time.sleep(0.25)
            n_on = len(log.on(3))
            time.sleep(1.5)
            self.assertEqual(len(log.on(3)), n_on, 'nessuna nota di risposta dopo il cambio d\'accordo')
            ons = [m.note for _, tr, m in log.sent if tr == 3 and m.type == 'note_on' and m.velocity]
            offs = [m.note for _, tr, m in log.sent if tr == 3 and m.type == 'note_off']
            for n in set(ons):
                self.assertGreaterEqual(offs.count(n), ons.count(n), f'nota {n} rimasta accesa')
        finally:
            bp.stop()

# ── band dal vivo 2: basso a fraseggio, pad che si muove, stacco dal vivo, conteggio, lunghezza risposta ──
def balance(sent, track):
    """Note rimaste accese su `track` (note-on meno note-off per nota) in una lista (traccia, messaggio)."""
    c = {}
    for tr, m in sent:
        if tr != track or m.type not in ('note_on', 'note_off'):
            continue
        c[m.note] = c.get(m.note, 0) + (1 if m.type == 'note_on' and m.velocity else -1)
    return {n: k for n, k in c.items() if k > 0}


class Wave2Test(Sim):
    def test_phrase_bass_uses_history_and_does_not_repeat(self):
        bp = self.make(bass_style='phrase', answer=False)
        self.assertIsNone(bp._bass_hist)
        bars = []
        for b in range(16):
            evs = bp._plan_parts(b, [], False)
            bars.append(tuple((round(t - b * bp.bar_q, 3), d[0]) for t, k, d in evs if k == 'bass'))
        self.assertIsNotNone(bp._bass_hist, 'History creata alla prima battuta a fraseggio')
        self.assertTrue(all(bars), 'ogni battuta ha il suo basso')
        for a, b in zip(bars, bars[1:]):
            self.assertNotEqual(a, b, 'mai due battute uguali di fila')
        self.assertGreater(len(set(bars)), 10)
        roles = {r for bar in bars for _t, r in bar}
        self.assertTrue(roles - {'root', 'fifth', 'octave'}, roles)     # ruoli nuovi: si risolvono in _fire
        for r in roles:
            self.assertIsNotNone(band_player.bassist.resolve(r, C(0), None, 40), r)

    def test_phrase_bass_section_and_bass_steps_for_the_drummer(self):
        bp = self.make(bass_style='phrase', answer=False, listen=0.5)
        evs = [e for e in bp._plan_parts(2, [], False) if e[1] == 'bass']
        steps = bp._lc._bass[2]
        self.assertEqual(steps, tuple(sorted({int(round((t - 2 * bp.bar_q) * 4)) for t, k, d in evs})))
        own = self.make(bass_style='phrase', answer=False, drum_mode='own', listen=0.5)
        own._plan_parts(2, [], False)
        self.assertFalse(own._lc._bass, 'Da sola: il contesto dal vivo non si riempie')

    def test_pad_plans_moves_hits_and_expression(self):
        bp = self.make(instrument='pad', answer=False)
        kinds = set()
        for b in range(8):
            for t, k, d in bp._plan_parts(b, [], False):
                kinds.add(k)
                self.assertTrue(b * bp.bar_q <= t < (b + 1) * bp.bar_q)
        self.assertTrue({'pmove', 'phit', 'pexpr'} <= kinds, kinds)
        self.assertNotIn('inst', kinds)

    def pad_on(self, bp):
        return sorted(bp._pad_on)

    def test_pad_hit_stab_move_and_chord_change(self):
        bp = self.make(instrument='pad', answer=False, inst_track=2)
        bp._inst_chord(C(0))
        held = self.pad_on(bp)
        self.assertTrue(held)
        self.sent.clear()
        t = self.at(1.0)                                         # ben dopo il cambio d'accordo
        bp._fire('phit', (0.5, 50), t)
        ons = [m for tr, m in self.sent if tr == 2 and m.type == 'note_on' and m.velocity]
        self.assertEqual(sorted(m.note for m in ons), held, 'riattacca le note tenute')
        self.assertTrue(all(m.velocity == 50 for m in ons))
        poff = [e for e in bp._heap if e[2] == 'poff']
        self.assertEqual(len(poff), 1)
        self.assertAlmostEqual(poff[0][0], t + 0.5 * bp.q)
        bp._fire('poff', poff[0][3], poff[0][0])
        self.assertEqual(bp._pad_on, set(), 'colpo corto: poi tace')
        self.assertTrue(bp._pad_quiet)
        self.sent.clear()
        v0 = bp._pad_v
        for var in ('sus4', 'add9', 'top_up', 'inv_up'):
            bp._fire('pmove', (var,), self.at(1.6))
        self.assertEqual([m for tr, m in self.sent if tr == 2 and m.type == 'note_on' and m.velocity], [],
                         'mentre tace un movimento cambia solo il voicing')
        self.assertNotEqual(bp._pad_v, v0)
        bp._inst_chord(C(5))                                     # il cambio d'accordo lo riaccende tutto
        self.assertEqual(self.pad_on(bp), sorted(bp._pad_v))
        self.assertFalse(bp._pad_quiet)
        # una note-off di un colpo vecchio non spegne l'accordo nuovo
        bp._fire('poff', poff[0][3], self.at(2.0))
        self.assertTrue(bp._pad_on)
        bp._inst_off()
        self.assertEqual(balance(self.sent, 2), {})

    def test_pad_move_is_legato_and_hit_right_after_a_change_is_skipped(self):
        bp = self.make(instrument='pad', answer=False, inst_track=2)
        self.at(1.0)
        bp._inst_chord(C(0))
        self.sent.clear()
        bp._fire('phit', (None, 60), self.clock.t + 0.02)        # 20 ms dopo il cambio: gia' un attacco
        self.assertEqual(self.sent, [])
        before = set(bp._pad_on)
        for var in band_player.comper.PAD_VARIANTS:
            bp._fire('pmove', (var,), self.at(2.0))
            if bp._pad_on != before:
                break
        offs = {m.note for tr, m in self.sent if m.type == 'note_off'}
        ons = {m.note for tr, m in self.sent if m.type == 'note_on' and m.velocity}
        self.assertTrue(ons, 'qualche variante muove le voci')
        self.assertEqual(offs & bp._pad_on, set())
        self.assertTrue(before & bp._pad_on, 'legato: le note in comune restano tenute')
        self.assertEqual(bp._pad_on, set(bp._pad_v))

    def test_pad_expression_sent_on_change_and_reset_on_stop(self):
        bp = self.make(instrument='pad', answer=False, inst_track=2, record=True)
        bp._inst_chord(C(0))
        self.sent.clear()
        for v in (90, 91, 95, 95, 60):
            bp._fire('pexpr', (v,), self.at(1.0))
        cc = [m.value for tr, m in self.sent if m.type == 'control_change' and m.control == 11]
        self.assertEqual(cc, [90, 95, 60], 'solo quando cambia di almeno 2')
        bp._silence()
        cc = [m.value for tr, m in self.sent if m.type == 'control_change' and m.control == 11]
        self.assertEqual(cc[-1], 127, 'allo stop il CC11 torna a 127')
        self.assertEqual(balance(self.sent, 2), {})
        rec = bp.take_recording()
        tracks = band_player.jam_tracks(rec, {'inst': 2})
        ccs = [d for b, d in tracks[0]['events'] if d[0] & 0xF0 == 0xB0]
        self.assertEqual([d[1:] for d in ccs], [[11, 90], [11, 95], [11, 60], [11, 127]])

    def test_jam_tracks_close_a_low_expression_and_keep_the_pedal_apart(self):
        rec = {'anchor': 0.0, 'bpm': 60.0, 'end': 4.0, 'over': False, 'events': [
            (0.0, 'inst', 0x90, 60, 50), (0.5, 'inst', 0xB0, 11, 70), (1.0, 'inst', 0xB0, 64, 127),
            (2.0, 'inst', 0x80, 60, 0)]}
        ev = band_player.jam_tracks(rec, {'inst': 0})[0]['events']
        tail = [d for b, d in ev if b == 4.0]
        self.assertIn([0xB0, 64, 0], tail)
        self.assertIn([0xB0, 11, 127], tail)

    def test_instrument_change_resets_expression_on_the_old_part(self):
        bp = self.make(instrument='pad', answer=False, inst_track=2)
        bp._inst_chord(C(0))
        bp._fire('pexpr', (70,), self.at(1.0))
        self.sent.clear()
        bp._apply_ctl(('instrument', 'piano', 4), self.clock.t)
        self.assertIn((2, 11, 127), [(tr, m.control, m.value) for tr, m in self.sent if m.type == 'control_change'])
        self.assertEqual(balance(self.sent, 2), {})
        self.assertIsNone(bp._pad_expr)

    def test_auto_sections_move_the_force_less_in_follow(self):
        bp = self.make(drum_mode='follow', listen=0.5)
        base = bp.drum_settings['loudness']
        norm = lambda v: band_player.drummer.normalize_settings({'loudness': v})['loudness']   # noqa: E731
        bp._changes = [(0, 'verse'), (4, 'chorus'), (8, 'verse'), (12, 'intro')]
        bp._auto_entries = {4, 12}
        # la forza del batterista va a gradini di 0.25: +-0.1 da 0.5 resta 0.5 (decide il contesto, come la clip)
        self.assertAlmostEqual(bp._bar_settings(5)['loudness'], norm(base + band_player.AUTO_LOUD))
        self.assertAlmostEqual(bp._bar_settings(5)['loudness'], base)
        self.assertGreater(bp._bar_settings(5)['complexity'], bp.drum_settings['complexity'])
        self.assertAlmostEqual(bp._bar_settings(13)['loudness'], norm(base - band_player.AUTO_LOUD))
        bp._auto_entries = {12}                                  # il ritornello l'ha chiesto un pad
        self.assertAlmostEqual(bp._bar_settings(5)['loudness'], min(1.0, base + 0.25))
        bp._fills = {13}
        self.assertEqual(bp._bar_settings(13)['fill'], 1.0)
        own = self.make(drum_mode='own')
        own._changes = [(0, 'verse'), (4, 'chorus')]
        own._auto_entries = {4}
        self.assertAlmostEqual(own._bar_settings(5)['loudness'], min(1.0, base + 0.25), msg='Da sola: come prima')

    def stop_setup(self, on=True):
        bp = self.make(listen=0.5, answer=False, follow_stops=on)
        lc = bp._lc
        lc.note_on(0.0, 72, 80)                                  # il primo colpo del brano non e' uno stacco
        lc.note_off(0.5, 72)
        for n in (48, 52, 55):                                   # accordo a 4.0, lasciato a 4.4
            lc.note_on(4.0, n, 110)
        for n in (48, 52, 55):
            lc.note_off(4.4, n)
        for b in (5.0, 5.5, 6.0, 7.0):
            bp._push(bp.time_of(b), 'drum', (0x99, 42, 80))
            bp._push(bp.time_of(b + 0.1), 'drum', (0x89, 42, 0))
            bp._push(bp.time_of(b), 'bass', ('root', 0.4, 70))
        bp._bass_note = 36
        return bp

    def test_live_stop_silences_drums_and_bass_then_crash_on_resume(self):
        bp = self.stop_setup()
        bp._stop_check(self.at(4.6), False)                      # silenzio da 0.2 movimenti: non ancora
        self.assertEqual(bp.stops, 0)
        now = self.at(5.2)
        bp._stop_check(now, False)
        self.assertEqual(bp.stops, 1)
        self.assertEqual(bp._mute_until, float('inf'))
        left = [e for e in bp._heap if e[0] >= now]
        self.assertFalse([e for e in left if e[2] == 'bass' or (e[2] == 'drum' and e[3][0] == 0x99)])
        self.assertTrue([e for e in left if e[2] == 'drum' and e[3][0] == 0x89], 'le note-off restano')
        self.assertIn((1, 'note_off', 36), [(tr, m.type, m.note) for tr, m in self.sent])
        self.sent.clear()
        bp._fire('drum', (0x99, 38, 90), self.at(6.0))           # battute nuove dal generatore: zitte
        bp._fire('bass', ('root', 0.5, 70), self.at(6.0))
        self.assertEqual(self.sent, [])
        bp._stop_check(self.at(6.5), False)                      # niente ripresa senza note nuove
        self.assertEqual(bp._mute_until, float('inf'))
        t = self.at(9.1)                                         # riprendo: crash + cassa sul mio attacco
        bp.on_input(mido.Message('note_on', note=60, velocity=100))
        bp._stop_check(t, bp._take_input())
        drums = [(m.note, m.velocity) for tr, m in self.sent if tr == 9 and m.type == 'note_on']
        self.assertEqual(drums, [band_player.RESUME_CRASH, band_player.RESUME_KICK])
        self.assertAlmostEqual(bp._mute_until, bp.time_of(10.0) - 0.002)   # il groove dal movimento dopo
        self.sent.clear()
        bp._fire('drum', (0x99, 42, 80), self.at(9.5))
        self.assertEqual(self.sent, [])
        bp._fire('drum', (0x99, 42, 80), self.at(10.0))
        self.assertTrue(self.sent)
        self.assertIsNone(bp._mute_until)

    def test_live_stop_is_off_by_default(self):
        self.assertFalse(self.make().follow_stops)
        bp = self.stop_setup(on=False)
        bp._stop_check(self.at(5.2), False)
        self.assertEqual(bp.stops, 0, 'spento: chi suona staccato non zittisce la band')

    def test_live_stop_only_when_following_and_ending_is_heard(self):
        bp = self.stop_setup()
        bp.drum_mode = 'own'
        bp._stop_check(self.at(5.2), False)
        self.assertEqual(bp.stops, 0, 'Da sola: niente stacchi dal vivo')
        bp = self.stop_setup()
        bp._stop_check(self.at(5.2), False)
        self.assertEqual(bp.stops, 1)
        bp._plan('ending', self.at(5.3))
        self.assertIsNone(bp._mute_until, 'il Finale chiesto si sente')

    def test_resume_right_before_a_pulse_skips_that_pulse(self):
        bp = self.stop_setup()
        bp._stop_check(self.at(5.2), False)
        t = self.at(8.9)                                         # 0.1 prima del movimento: quel colpo farebbe flam
        bp.on_input(mido.Message('note_on', note=60, velocity=100))
        bp._stop_check(t, bp._take_input())
        self.assertAlmostEqual(bp._mute_until, bp.time_of(10.0) - 0.002)

    def test_answer_len_sets_the_length(self):
        bp = self.make(answer_len=2)
        self.assertEqual(bp.status()['answer_len'], 2)
        ph = make_phrase(0.0, notes=(72, 74, 76, 77, 79, 81))   # frase da 3 quarti
        self.at(ph[-1].beat + 0.6)
        bp._phrase_done(ph, True)
        job = self.jobs()[-1]
        self.assertEqual(job[2], 2.0)
        bp.set_answer(True, length=8)
        self.assertEqual(bp.answer_len, 8)
        bp._ans_silence()
        bp._phrase_done(ph, True)
        self.assertEqual(self.jobs()[-1][2], 8.0)
        bp.set_answer(True, length=5)                            # non valida: resta com'era
        self.assertEqual(bp.answer_len, 8)
        free = self.make(answer_len=4, answer_mode='free', answer_every=1)
        self.at(1.0)
        free._chord_log.append((0.0, C(0)))
        free._invent(2)
        self.assertEqual(self.jobs()[-1][2], 4.0)
        self.assertEqual(band_player.BandPlayer(lambda *a: None).answer_len, 0)

    def test_answer_notes_in_status(self):
        bp = self.make()
        self.assertEqual(bp.status()['answer_notes'], [])
        bp._ans_busy = True
        for i in range(20):
            bp._fire('ans', (60 + i, 0.2, 80, 1), self.at(1.0 + 0.25 * i))
        notes = bp.status()['answer_notes']
        self.assertEqual(len(notes), band_player.ANS_NOTES_MAX)
        self.assertEqual(notes[-1], [79, 5.75])
        bp._fire('ans', (70, 0.2, 80, 2), self.at(7.0))          # risposta nuova: si riparte
        self.assertEqual(bp.status()['answer_notes'], [[70, 7.0]])
        bp._ans_silence()
        self.assertEqual(bp.status()['answer_notes'], [])

    def test_start_modes(self):
        bp = band_player.BandPlayer(lambda *a: None)
        self.assertEqual(bp.start_mode, 'chord')
        bp.configure(start_on_chord=False)
        self.assertEqual(bp.start_mode, 'now')
        bp.configure(start='count')
        self.assertEqual((bp.start_mode, bp.start_on_chord), ('count', False))
        with self.assertRaises(ValueError):
            bp.configure(start='boh')

    def test_count_in_events(self):
        bp = self.make(num=7, den=8, groups=[2, 2, 3])
        bp._heap = []
        bp._count_in()
        ons = sorted((e[0], e[3]) for e in bp._heap if e[2] == 'drum' and e[3][0] == 0x99)
        self.assertEqual([round(bp.beat_at(t), 3) for t, _d in ons], [-3.5, -2.5, -1.5])   # 2+2+3 ottavi
        self.assertEqual([d[1] for _t, d in ons], [band_player.COUNT_NOTE] * 3)
        self.assertEqual([d[2] for _t, d in ons], [band_player.COUNT_ACCENT] + [band_player.COUNT_VEL] * 2)
        self.assertTrue([e for e in bp._heap if e[2] == 'istart' and abs(bp.beat_at(e[0])) < 1e-9])


class CountInRealTimeTest(unittest.TestCase):
    def test_count_then_band_starts_without_chord_and_bass_waits_for_it(self):
        log = Log()
        bp = band_player.BandPlayer(log)
        bp.configure(bpm=240, drum_settings={'style': 'rock'}, listen=0, start='count', instrument='pad',
                     inst_track=2)
        try:
            bp.start()
            self.assertTrue(bp.status()['counting'])
            time.sleep(1.6)                                      # conteggio (1 s) + mezza battuta di band
            anchor = bp.anchor
            drums = [(t - anchor, n) for t, n in log.on(9)]
            count = [x for x in drums if x[0] < -0.01]
            self.assertEqual(len(count), 4)
            self.assertTrue(all(n == band_player.COUNT_NOTE for _t, n in count))
            self.assertTrue([x for x in drums if x[0] >= -0.01], 'la band parte al battito 0 senza accordo')
            self.assertEqual(log.on(1), [], 'il basso aspetta un accordo')
            self.assertEqual(log.on(2), [], 'il pad aspetta un accordo')
            press(bp, (48, 52, 55))
            end = time.monotonic() + 1.5
            while not log.on(1) and time.monotonic() < end:
                time.sleep(0.01)
            self.assertTrue(log.on(1))
            self.assertTrue(log.on(2))
        finally:
            bp.stop()

    def test_chord_during_the_count_starts_the_pad_at_beat_zero(self):
        log = Log()
        bp = band_player.BandPlayer(log)
        bp.configure(bpm=240, drum_settings={'style': 'rock'}, listen=0, start='count', instrument='pad',
                     inst_track=2)
        try:
            bp.start()
            time.sleep(0.4)
            press(bp, (48, 52, 55))
            time.sleep(0.3)
            self.assertEqual(log.on(2), [], 'durante il conteggio il pad tace')
            time.sleep(0.7)
            pad = log.on(2)
            self.assertTrue(pad)
            self.assertGreaterEqual(pad[0][0] - bp.anchor, -0.005)
        finally:
            bp.stop()


class Wave2RealTimeTest(unittest.TestCase):
    """Pad che si muove + basso a fraseggio coi thread veri: niente note appese a stop, finale, cambio strumento."""

    def run_band(self, how):
        log = Log()
        bp = band_player.BandPlayer(log)
        bp.configure(bpm=240, drum_settings={'style': 'reggae'}, listen=0.5, bass_style='phrase', instrument='pad',
                     inst_track=2)
        sent = lambda: [(tr, m) for _t, tr, m in log.sent]          # noqa: E731
        try:
            bp.start()
            for i, ch in enumerate(((48, 52, 55), (45, 48, 52), (41, 45, 48), (43, 47, 50))):
                press(bp, ch)
                time.sleep(0.9)
                release(bp, ch)
            if how == 'instrument':
                bp.set_instrument(None)
                time.sleep(0.3)
                cc = [m.value for tr, m in sent() if tr == 2 and m.type == 'control_change' and m.control == 11]
                self.assertTrue(cc, 'il pad respira (CC11)')
                self.assertEqual(cc[-1], 127)
                self.assertEqual(balance(sent(), 2), {})
            elif how == 'ending':
                bp.section('ending')
                end = time.monotonic() + 5
                while not bp.ended and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertTrue(bp.ended)
                time.sleep(0.1)
        finally:
            bp.stop()
        for tr in (1, 2, 9):
            self.assertEqual(balance(sent(), tr), {}, (how, tr))
        kinds = {m.control for tr, m in sent() if tr == 2 and m.type == 'control_change'}
        self.assertLessEqual(kinds, {11})
        st = bp.stats()
        self.assertLess(st['jitter_ms']['p99'], 5.0)
        return log

    def test_stop(self):
        log = self.run_band('stop')
        self.assertTrue(log.on(1) and log.on(2))

    def test_ending(self):
        self.run_band('ending')

    def test_instrument_change(self):
        self.run_band('instrument')


class RouterHookTest(unittest.TestCase):
    def test_band_hears_keyboard(self):
        router, backend = helpers.make_router()
        heard = []
        router.set_band_listener(heard.append)
        port = backend.inputs[helpers.FANTOM_NAME]
        port.feed(mido.Message('note_on', note=60, velocity=90))
        router.set_band_listener(None)
        port.feed(mido.Message('note_on', note=62, velocity=90))
        self.assertEqual([m.note for m in heard], [60])


class TouchDynamicsTest(unittest.TestCase):
    """La forza segue il mio tocco: mai piatta (richiesta dell'utente, 12-22)."""

    def player(self, vel, listen=0.5, drum_mode='follow'):
        bp = band_player.BandPlayer(lambda t, m: None)
        bp.configure(bpm=120, drum_settings={'style': 'rock'}, listen=listen, drum_mode=drum_mode)
        bp.anchor = 0.0
        bp._touch_v = float(vel)
        return bp

    def test_part_energy_grows_with_touch(self):
        e = [self.player(v)._part_energy(0) for v in (35, 66, 110)]
        self.assertTrue(e[0] + 0.15 < e[1] < e[2] - 0.15, e)
        self.assertEqual(self.player(35, listen=0)._part_energy(0), self.player(110, listen=0)._part_energy(0))

    def test_sudden_piano_is_gentle(self):
        """Un cambio di tocco si sente subito ma poco: la prima taratura pompava il volume (l'utente, 12-22)."""
        bp = self.player(110)
        bp._plan_touch[0] = bp._touch()
        self.assertEqual(bp._dyn(100, 0.1), 100)
        bp._touch_v = 35.0
        self.assertTrue(75 <= bp._dyn(100, 0.1) < 95)
        self.assertTrue(80 <= bp._expr_now(100, 0.1) < 100)
        bp.drum_mode = 'own'
        self.assertEqual(bp._dyn(100, 0.1, True), 100)            # "Da sola": la batteria non mi segue

    def test_normal_playing_does_not_pump(self):
        """Note fra 52 e 92 a caso: l'energia delle parti resta in una fascia stretta."""
        import random
        bp, rnd, e = self.player(72), random.Random(5), []
        for i in range(400):
            bp._count(i * 0.25, rnd.randint(52, 92))
            if i > 20:
                e.append(bp._part_energy(0))
        self.assertLess(max(e) - min(e), 0.2)

    def test_auto_chorus_does_not_count_loudness_twice(self):
        bp = self.player(35)
        soft = bp._part_energy(0)
        bp._changes = [(0, 'chorus')]
        bp._auto_entries = {0}
        self.assertLess(bp._part_energy(0) - soft, 0.1)


if __name__ == '__main__':
    unittest.main()
