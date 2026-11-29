"""Registrazione delle manopole (cutoff, volume, ...) insieme alle note, e sovraincisione.

Un test per ogni regola: i CC della tastiera e degli slider entrano nel take; registrando di nuovo una
traccia le sue note suonano e il vecchio andamento di una manopola toccata viene sostituito; gli eventi
dentro una clip entrano in quella clip; Play parte dal valore giusto e a fine playback le manopole
tornano al valore della parte. Nessun hardware (porte finte di helpers).
"""

import time
import unittest
from array import array

import mido

from helpers import make_daw, wait_until

CC = 0xB0
CUTOFF = 74


def cc_ev(beat, num, val, ch=0):
    return (float(beat), [CC | ch, num, val])


def note_pair(beat, note, length, ch=0):
    return [(float(beat), [0x90 | ch, note, 100]), (float(beat + length), [0x80 | ch, note, 0])]


def load(daw, ch, events, clip=None):
    """Carica `events` ([(beat, bytes)]) sulla traccia, tutti nel clip `clip` ({id,start,end}) se dato."""
    events = sorted(events, key=lambda e: e[0])
    cid = clip['id'] if clip else 0
    daw._set_sorted(ch, events, array('H', [cid] * len(events)))
    if clip:
        daw.clips[ch] = [{'id': cid, 'start_beat': float(clip['start']), 'end_beat': float(clip['end']),
                          'name': 'Base', 'created_at': 0.0}]
        daw._next_clip_id = cid + 1
    daw._density_dirty = True


def ccs(daw, ch, num=CUTOFF):
    return [(round(b, 3), d[2]) for b, d in daw.tracks[ch] if (d[0] & 0xF0) == CC and d[1] == num]


def sent_ccs(out, num=CUTOFF):
    return [m.value for m in out.sent if m.type == 'control_change' and m.control == num]


class KeyboardAndSliderTests(unittest.TestCase):

    def test_keyboard_cc_is_recorded_and_played_back(self):
        daw, fi, fo = make_daw()
        self.addCleanup(daw.stop_all)
        daw.arm_track(0, True)
        self.assertTrue(daw.start_recording(0))
        time.sleep(0.03)
        fi.feed(mido.Message('control_change', channel=0, control=CUTOFF, value=20))
        fi.feed(mido.Message('control_change', channel=0, control=CUTOFF, value=90))
        self.assertTrue(wait_until(lambda: len(daw.tracks[0]) == 2))
        daw.stop_recording()
        self.assertEqual([v for _, v in ccs(daw, 0)], [20, 90])
        self.assertEqual(len(daw.get_clips(0)), 1)
        fo.sent.clear()
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_playback())
        self.assertTrue(wait_until(lambda: 90 in sent_ccs(fo), timeout=3))

    def test_slider_cc_is_recorded_only_while_recording_an_armed_part(self):
        daw, _, _ = make_daw()
        self.addCleanup(daw.stop_all)
        daw.record_cc(0, CUTOFF, 33)                      # fermo: niente
        self.assertEqual(daw.tracks[0], [])
        daw.arm_track(0, True)
        self.assertTrue(daw.start_recording(0))
        time.sleep(0.03)
        daw.record_cc(0, CUTOFF, 33)
        daw.record_cc(1, CUTOFF, 44)                      # parte non in registrazione
        daw.stop_recording()
        self.assertEqual([v for _, v in ccs(daw, 0)], [33])
        self.assertEqual(daw.tracks[1], [])


class OverdubTests(unittest.TestCase):

    def _base(self, daw):
        """Traccia 0: nota lunga + vecchio cutoff (beat 0, 1, 2, 3), tutto nel clip 1 [0, 4)."""
        load(daw, 0, note_pair(0, 60, 4) + [cc_ev(b, CUTOFF, 10 * (b + 1)) for b in range(4)],
             clip={'id': 1, 'start': 0, 'end': 4})

    def test_existing_notes_play_while_recording_the_same_track(self):
        daw, _, fo = make_daw()
        self.addCleanup(daw.stop_all)
        self._base(daw)
        daw.arm_track(0, True)
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_recording(0))
        self.assertTrue(daw.is_playing)
        self.assertTrue(wait_until(lambda: any(m.type == 'note_on' for m in fo.sent)))
        daw.stop_recording()

    def test_new_cutoff_replaces_old_from_first_touch_and_joins_the_clip(self):
        daw, _, fo = make_daw()
        self.addCleanup(daw.stop_all)
        self._base(daw)
        daw.arm_track(0, True)
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_recording(0))
        time.sleep(0.6)                                   # ~beat 1.2: il vecchio cutoff dei beat 0 e 1 e' passato
        daw.record_cc(0, CUTOFF, 111)
        time.sleep(0.5)
        daw.record_cc(0, CUTOFF, 112)
        time.sleep(0.8)                                   # stop a ~beat 3.8: i vecchi beat 2 e 3 sono nel tratto
        old_before = [v for v in sent_ccs(fo)]
        daw.stop_recording()
        self.assertEqual(old_before, [10, 20])            # prima del tocco il vecchio andamento suona, dopo tace
        vals = [v for _, v in ccs(daw, 0)]
        self.assertEqual(vals[:2], [10, 20])              # prima della prima mossa resta
        self.assertEqual(vals[2:], [111, 112])            # 30 e 40 (nel tratto registrato) sostituiti
        self.assertEqual(len(daw.get_clips(0)), 1)        # nessun "Take": entrano nel clip delle note
        self.assertEqual(set(daw.event_clips[0]), {1})
        self.assertEqual(daw.check_invariants(), [])

    def test_events_outside_every_clip_make_a_new_take_clip(self):
        daw, _, _ = make_daw()
        self.addCleanup(daw.stop_all)
        self._base(daw)
        daw.arm_track(0, True)
        daw.timeline_position = 8.0 * daw.beat_duration   # oltre il clip [0, 4)
        self.assertTrue(daw.start_recording(0))
        time.sleep(0.03)
        daw.record_cc(0, CUTOFF, 50)
        daw.stop_recording()
        clips = daw.get_clips(0)
        self.assertEqual(len(clips), 2)
        self.assertEqual(sorted(set(daw.event_clips[0])), [1, 2])
        self.assertEqual(daw.check_invariants(), [])

    def test_take_is_one_undo(self):
        daw, _, _ = make_daw()
        self.addCleanup(daw.stop_all)
        self._base(daw)
        before = list(daw.tracks[0])
        daw.arm_track(0, True)
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_recording(0))
        time.sleep(0.05)
        daw.record_cc(0, CUTOFF, 99)
        daw.stop_recording()
        self.assertNotEqual(daw.tracks[0], before)
        self.assertTrue(daw.undo())
        self.assertEqual(daw.tracks[0], before)

    def test_switch_controllers_are_not_replaced(self):
        """Il sustain (CC64) non e' una manopola: i vecchi eventi restano."""
        daw, fi, _ = make_daw()
        self.addCleanup(daw.stop_all)
        load(daw, 0, [cc_ev(1, 64, 127), cc_ev(2, 64, 0)], clip={'id': 1, 'start': 0, 'end': 4})
        daw.arm_track(0, True)
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_recording(0))
        time.sleep(0.03)
        fi.feed(mido.Message('control_change', channel=0, control=64, value=127))
        self.assertTrue(wait_until(lambda: len(daw.tracks[0]) == 3))
        daw.stop_recording()
        self.assertEqual(len([1 for _, d in daw.tracks[0] if d[1] == 64]), 4)     # 2 vecchi + 1 nuovo + chiusura


class ChaseAndRestoreTests(unittest.TestCase):

    def test_play_from_the_middle_starts_at_the_value_of_that_point(self):
        daw, _, fo = make_daw()
        self.addCleanup(daw.stop_all)
        load(daw, 0, [cc_ev(0, CUTOFF, 10), cc_ev(2, CUTOFF, 80), cc_ev(6, CUTOFF, 120)] + note_pair(5, 60, 1))
        daw.timeline_position = 3.0 * daw.beat_duration
        self.assertTrue(daw.start_playback())
        self.assertTrue(wait_until(lambda: sent_ccs(fo)))
        self.assertEqual(sent_ccs(fo)[0], 80)             # non il 10 iniziale, non il 120 futuro
        daw.stop_playback()

    def test_automation_starting_later_is_flat_at_its_first_point(self):
        """Prima del primo punto la curva resta piatta: non vale il valore (diverso) che gli slider hanno ora."""
        daw, _, fo = make_daw()
        self.addCleanup(daw.stop_all)
        load(daw, 0, [cc_ev(4, CUTOFF, 120)] + note_pair(5, 60, 1))
        daw.router.send_part_cc(0, CUTOFF, 30)            # lo slider ora e' altrove (fine dello sweep registrato)
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_playback())
        self.assertTrue(wait_until(lambda: sent_ccs(fo)))
        self.assertEqual(sent_ccs(fo)[0], 120)
        daw.stop_playback()

    def test_chase_inside_a_loop_uses_the_value_before_the_loop(self):
        daw, _, fo = make_daw()
        self.addCleanup(daw.stop_all)
        load(daw, 0, [cc_ev(0, CUTOFF, 33), cc_ev(6, CUTOFF, 99)] + note_pair(5, 60, 1))
        daw.set_loop_points(4.0, 8.0)
        daw.toggle_loop()
        daw.timeline_position = 4.0 * daw.beat_duration
        self.assertTrue(daw.start_playback())
        self.assertTrue(wait_until(lambda: sent_ccs(fo)))
        self.assertEqual(sent_ccs(fo)[0], 33)             # l'evento a beat 0 e' fuori dal loop ma vale ancora
        daw.stop_playback()

    def test_stop_restores_the_part_value(self):
        daw, _, fo = make_daw()
        self.addCleanup(daw.stop_all)
        load(daw, 0, [cc_ev(0, CUTOFF, 10), cc_ev(0.05, CUTOFF, 20)] + note_pair(40, 60, 1))
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_playback())
        self.assertTrue(wait_until(lambda: 20 in sent_ccs(fo)))
        daw.stop_playback()
        self.assertEqual(sent_ccs(fo)[-1], 64)


class SendLevelTests(unittest.TestCase):
    """Reverb (CC91) e Chorus (CC93) per parte: opzionali, si inviano e si registrano come gli altri CC."""

    def test_old_parts_without_them_stay_valid_and_unsent(self):
        import midi_router as mr
        part = mr.default_part(0)
        self.assertNotIn('91', part['cc'])
        mr.validate_part(part, 0)
        cmds = [c for _, c in mr.internal_console_commands(part, 1)]
        self.assertFalse(any(' 91 ' in c or ' 93 ' in c for c in cmds))

    def test_parts_with_them_validate_and_send(self):
        import midi_router as mr
        part = mr.default_part(0)
        part['cc']['91'] = 80
        part['cc']['93'] = 10
        mr.validate_part(part, 0)
        cmds = [c for _, c in mr.internal_console_commands(part, 1)]
        self.assertIn('cc 0 91 80', cmds)
        self.assertIn('cc 0 93 10', cmds)

    def test_reverb_slider_is_recorded(self):
        daw, _, _ = make_daw()
        self.addCleanup(daw.stop_all)
        daw.arm_track(0, True)
        self.assertTrue(daw.start_recording(0))
        time.sleep(0.03)
        daw.record_cc(0, 91, 100)
        daw.stop_recording()
        self.assertEqual([v for _, v in ccs(daw, 0, 91)], [100])


def mug_part(daw, ch=0):
    """La parte `ch` suona con Mug-73 (destinazione esterna con l'alias dello strumento)."""
    import midi_router as mr
    part = daw.router.get_part(ch)
    part['destination'] = {'kind': 'external', 'device_alias': 'mug73', 'channel': ch}
    part['sound'] = mr.default_external_sound()
    part['cc'] = {}
    daw.router.apply_part(part, send='none')
    daw.router.playback_preflight = lambda tracks: []      # il registro di prova non ha la porta di Mug-73
    daw.router.record_preflight = lambda tracks: []


def mug_group(beat, pid, value, ch=0):
    import mug73_params as mp
    idx, v14 = mp.encode(pid, value)
    return [(float(beat), d) for d in mp.group_bytes(ch, idx, v14)]


class Mug73Tests(unittest.TestCase):

    def test_table_is_consistent(self):
        import mug73_params as mp
        ids = [p[0] for p in mp.PARAMS]
        self.assertEqual(len(ids), 120)
        self.assertEqual(len(set(ids)), 120)
        for pid, lo, hi, _ in mp.PARAMS:
            self.assertLess(lo, hi, pid)
            i, v14 = mp.encode(pid, lo)
            self.assertEqual((ids[i], v14), (pid, 0))
            self.assertEqual(mp.encode(pid, hi)[1], 16383)
        i, v14 = mp.encode('cutoff', 0.4)
        self.assertAlmostEqual(mp.decode(i, v14)[1], 0.4, places=3)
        self.assertEqual(mp.decode(*mp.encode('poly', 1))[1], 1.0)
        self.assertIsNone(mp.encode('nonexistent', 1))
        self.assertIsNone(mp.encode('cutoff', 'x'))
        self.assertIsNone(mp.decode(500, 0))

    def test_panel_knobs_are_recorded_as_whole_groups(self):
        daw, _, _ = make_daw()
        self.addCleanup(daw.stop_all)
        mug_part(daw)
        daw.arm_track(0, True)
        self.assertTrue(daw.start_recording(0))
        time.sleep(0.03)
        daw.record_mug73_params({'cutoff': 0.2, 'emph': 7})
        daw.record_mug73_params({'cutoff': 0.2})                  # invariato: niente
        daw.record_mug73_params({'cutoff': 0.8, 'nonexistent': 1})
        daw.stop_recording()
        self.assertEqual(len(daw.tracks[0]), 12)                  # 3 cambi x 4 eventi
        import mug73_params as mp
        groups = [mp.group_at(daw.tracks[0], i) for i in range(0, 12, 4)]
        self.assertTrue(all(groups))
        self.assertEqual(mp.decode(*groups[0])[0], 'cutoff')
        self.assertEqual(len(daw.get_clips(0)), 1)
        self.assertEqual(daw.check_invariants(), [])

    def test_not_recorded_when_no_part_uses_mug73(self):
        daw, _, _ = make_daw()
        self.addCleanup(daw.stop_all)
        daw.arm_track(0, True)
        self.assertTrue(daw.start_recording(0))
        time.sleep(0.03)
        daw.record_mug73_params({'cutoff': 0.2})
        daw.stop_recording()
        self.assertEqual(daw.tracks[0], [])

    def test_playback_goes_to_mug73d_and_never_to_the_midi_port(self):
        daw, _, fo = make_daw()
        self.addCleanup(daw.stop_all)
        mug_part(daw)
        got = []
        daw.mug73_sink = got.append
        events = mug_group(0, 'cutoff', 0.2) + mug_group(0.05, 'cutoff', 0.8)
        load(daw, 0, events + note_pair(40, 60, 1))
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_playback())
        self.assertTrue(wait_until(lambda: len(got) >= 2))
        daw.stop_playback()
        self.assertEqual([round(g['cutoff'], 1) for g in got[:2]], [0.2, 0.8])
        self.assertEqual([m for m in fo.sent if m.type == 'control_change' and m.control in (98, 99, 6, 38)], [])

    def test_play_from_the_middle_chases_the_value(self):
        daw, _, _ = make_daw()
        self.addCleanup(daw.stop_all)
        mug_part(daw)
        got = []
        daw.mug73_sink = got.append
        load(daw, 0, mug_group(0, 'cutoff', 0.1) + mug_group(2, 'cutoff', 0.6) + mug_group(8, 'cutoff', 1.0)
             + note_pair(40, 60, 1))
        daw.timeline_position = 3.0 * daw.beat_duration
        self.assertTrue(daw.start_playback())
        self.assertTrue(wait_until(lambda: got))
        daw.stop_playback()
        self.assertAlmostEqual(got[0]['cutoff'], 0.6, places=2)

    def test_mug73_flat_before_its_first_point(self):
        daw, _, _ = make_daw()
        self.addCleanup(daw.stop_all)
        mug_part(daw)
        got = []
        daw.mug73_sink = got.append
        load(daw, 0, mug_group(4, 'cutoff', 0.7) + note_pair(5, 60, 1))
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_playback())
        self.assertTrue(wait_until(lambda: got))
        daw.stop_playback()
        self.assertAlmostEqual(got[0]['cutoff'], 0.7, places=2)

    def test_marker_cannot_be_confused_with_event_data(self):
        import daw_recorder
        self.assertIsNone(daw_recorder.knob_cc(daw_recorder.MugEvent(3, 100)))
        self.assertEqual(daw_recorder.knob_cc([0xB0, 74, 5]), 74)
        self.assertIsNone(daw_recorder.knob_cc([0xB0, 64, 127]))

    def test_tracks_not_playing_mug73_send_nothing(self):
        daw, _, _ = make_daw()
        self.addCleanup(daw.stop_all)
        got = []
        daw.mug73_sink = got.append
        load(daw, 0, mug_group(0, 'cutoff', 0.1) + note_pair(2, 60, 1))     # parte 0 = FluidSynth
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_playback())
        time.sleep(0.2)
        daw.stop_playback()
        self.assertEqual(got, [])

    def test_new_pass_replaces_the_old_curve_of_that_knob_only(self):
        daw, _, _ = make_daw()
        self.addCleanup(daw.stop_all)
        mug_part(daw)
        got = []
        daw.mug73_sink = got.append
        old = (mug_group(0, 'cutoff', 0.1) + mug_group(1, 'cutoff', 0.2) + mug_group(2, 'cutoff', 0.3)
               + mug_group(2, 'emph', 5) + note_pair(0, 60, 4))
        load(daw, 0, old, clip={'id': 1, 'start': 0, 'end': 4})
        daw.arm_track(0, True)
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_recording(0))
        time.sleep(0.6)                                  # ~beat 1.2: il beat 0 (cutoff 0.1) e' gia' suonato
        daw.record_mug73_params({'cutoff': 0.9})
        time.sleep(1.0)                                  # fino a ~beat 3.2: il vecchio beat 2 cade nel tratto
        daw.stop_recording()
        import mug73_params as mp
        tr = daw.tracks[0]
        found = []
        i = 0
        while i < len(tr):
            g = mp.group_at(tr, i)
            if g:
                found.append((round(tr[i][0], 1), mp.decode(*g)[0], round(mp.decode(*g)[1], 1)))
                i += 4
            else:
                i += 1
        cut = [(b, v) for b, pid, v in found if pid == 'cutoff']
        self.assertEqual(cut[0], (0.0, 0.1))
        self.assertEqual(cut[-1][1], 0.9)
        self.assertEqual([v for _, v in cut], [0.1, 0.2, 0.9])      # 0.3 (beat 2, dopo il tocco) sostituito
        self.assertIn((2.0, 'emph', 5.0), found)         # un'altra manopola non si tocca
        self.assertEqual(set(daw.event_clips[0]), {1})
        self.assertEqual(daw.check_invariants(), [])
        seen = [round(g['cutoff'], 1) for g in got if 'cutoff' in g]
        self.assertEqual(seen[0], 0.1)
        self.assertNotIn(0.3, seen)                      # dopo il tocco il vecchio andamento tace


class ParamSenderTests(unittest.TestCase):

    def test_values_are_batched_and_latest_wins(self):
        import mug73_link
        sent = []
        sender = mug73_link.ParamSender(lambda msgs: sent.append(msgs), interval=0.05)
        sender.submit({'cutoff': 0.1})
        sender.submit({'cutoff': 0.5, 'emph': 3})
        self.assertTrue(wait_until(lambda: sent, timeout=2))
        self.assertEqual(sent[0], [{'t': 'p', 'v': {'cutoff': 0.5, 'emph': 3}}])

    def test_unreachable_synth_does_not_kill_the_thread(self):
        import mug73_link
        calls = []

        def request(msgs):
            calls.append(msgs)
            if len(calls) == 1:
                raise OSError('Mug-73 non raggiungibile')
        sender = mug73_link.ParamSender(request, interval=0.01)
        sender.submit({'a': 1})
        self.assertTrue(wait_until(lambda: len(calls) == 1, timeout=2))
        sender.submit({'b': 2})
        self.assertTrue(wait_until(lambda: len(calls) == 2, timeout=2))


if __name__ == '__main__':
    unittest.main()
