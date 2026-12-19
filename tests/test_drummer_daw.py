"""Clip del batterista nel DAW: rigenerazione, Annulla, copie, rifiuti, salvataggio."""

import json
import time
import unittest
from array import array

from helpers import make_daw, wait_until

import drummer
import project_store as ps
from tempo_map import TempoMap

CH = 9


def hits(daw, cid=None):
    return [(b, d[1], d[2]) for (b, d), c in zip(daw.tracks[CH], daw.event_clips[CH])
            if d[0] & 0xF0 == 0x90 and (cid is None or c == cid)]


def clip_of(daw, cid):
    return next(c for c in daw.get_clips(CH) if c['id'] == cid)


class DrummerClipTest(unittest.TestCase):
    def setUp(self):
        self.daw = make_daw()[0]

    def make(self, start=0, end=16, **drums):
        res = self.daw.set_drum_clip(CH, start_beat=start, end_beat=end, drums=drums)
        self.assertIsNotNone(res, self.daw.last_error)
        return res['clip']['id']

    def expected(self, cid, start, end, **kw):
        return drummer.generate(clip_of(self.daw, cid)['drums'], start, end, 4, self.daw.bpm, **kw)

    def test_create_writes_the_generated_notes(self):
        cid = self.make(style='pop')
        self.assertEqual(self.daw.tracks[CH], self.expected(cid, 0, 16))
        self.assertEqual(set(self.daw.event_clips[CH]), {cid})
        self.assertTrue(self.daw.track_active[CH])

    def test_change_then_undo_restores_settings_and_notes(self):
        cid = self.make(loudness=0.25)
        before_events, before = list(self.daw.tracks[CH]), clip_of(self.daw, cid)['drums']
        self.daw.set_drum_clip(CH, cid, drums={'loudness': 1.0, 'kit': {'toms': False}})
        self.assertNotEqual(self.daw.tracks[CH], before_events)
        self.assertFalse(clip_of(self.daw, cid)['drums']['kit']['toms'])
        self.assertTrue(clip_of(self.daw, cid)['drums']['kit']['kick_snare'])
        self.assertTrue(self.daw.undo())
        self.assertEqual(clip_of(self.daw, cid)['drums'], before)
        self.assertEqual(self.daw.tracks[CH], before_events)
        self.assertTrue(self.daw.redo())
        self.assertEqual(clip_of(self.daw, cid)['drums']['loudness'], 1.0)

    def test_each_clip_keeps_its_own_settings(self):
        first, second = self.make(0, 16, style='rock', loudness=0.25), self.make(16, 32, style='jazz', loudness=1.0)
        self.daw.set_drum_clip(CH, second, drums={'complexity': 0.8, 'pace': 'double', 'kit': {'toms': False}})
        a, b = clip_of(self.daw, first)['drums'], clip_of(self.daw, second)['drums']
        self.assertEqual((a['style'], a['loudness']), ('rock', 0.25))
        self.assertEqual((b['style'], b['loudness'], b['complexity'], b['pace']), ('jazz', 1.0, 0.8, 'double'))
        self.assertTrue(a['kit']['toms'])
        self.assertFalse(b['kit']['toms'])
        self.assertNotEqual(a['complexity'], 0.8)

    def test_cymbal_volume_applies_to_the_whole_track(self):
        first, second = self.make(0, 16), self.make(16, 32, loudness=1.0)
        self.daw.set_drum_clip(CH, first, drums={'cymbals': 0.4})
        self.assertEqual([c['drums']['cymbals'] for c in self.daw.get_clips(CH)], [0.4, 0.4])
        self.assertEqual(clip_of(self.daw, second)['drums']['loudness'], 1.0)
        self.assertEqual(clip_of(self.daw, self.make(32, 48))['drums']['cymbals'], 0.4)
        self.assertTrue(self.daw.undo())
        self.assertTrue(self.daw.undo())
        self.assertEqual([c['drums']['cymbals'] for c in self.daw.get_clips(CH)], [0.8, 0.8])

    def test_dynamics_applies_to_the_whole_track(self):
        first, second = self.make(0, 16), self.make(16, 32, loudness=1.0)
        self.daw.set_drum_clip(CH, first, drums={'dynamics': 0.2, 'cymbals': 0.4})
        self.assertEqual([(c['drums']['dynamics'], c['drums']['cymbals']) for c in self.daw.get_clips(CH)],
                         [(0.2, 0.4), (0.2, 0.4)])
        self.assertEqual(clip_of(self.daw, second)['drums']['loudness'], 1.0)
        self.assertEqual(clip_of(self.daw, self.make(32, 48))['drums']['dynamics'], 0.2)
        self.assertTrue(self.daw.undo())
        self.assertTrue(self.daw.undo())
        self.assertEqual([c['drums']['dynamics'] for c in self.daw.get_clips(CH)], [0.5, 0.5])

    def test_reroll_changes_the_notes(self):
        cid = self.make()
        before = list(self.daw.tracks[CH])
        self.daw.set_drum_clip(CH, cid, reroll=True)
        self.assertNotEqual(self.daw.tracks[CH], before)

    def test_move_resize_split_delete_follow(self):
        cid = self.make(0, 16)
        self.daw.move_clip(CH, cid, 8)
        self.assertEqual(self.daw.tracks[CH], self.expected(cid, 8, 24))
        self.daw.resize_clip(CH, cid, 40)
        self.assertEqual(self.daw.tracks[CH], self.expected(cid, 8, 40))
        right = self.daw.split_clip(CH, cid, 24)['new_clip_id']
        self.assertIn('drums', clip_of(self.daw, right))
        self.assertTrue(hits(self.daw, right))
        self.assertTrue(all(8 <= b < 24 for b, _n, _v in hits(self.daw, cid)))
        self.daw.delete_clip(CH, right)
        self.assertEqual(self.daw.tracks[CH], self.expected(cid, 8, 24))

    def test_next_clip_with_pickup_takes_over_the_end_of_the_previous(self):
        verse = self.make(0, 32)
        chorus = self.make(30, 48, loudness=1.0)
        self.assertTrue(all(b < 30 for b, _n, _v in hits(self.daw, verse)))
        self.assertEqual(clip_of(self.daw, verse)['end_beat'], 32.0)
        crash = [b for b, n, _v in hits(self.daw, chorus) if n == drummer.CRASH]
        self.assertAlmostEqual(crash[0], 32, delta=0.05)
        # Tolta la clip che entrava prima, la strofa torna intera.
        self.daw.delete_clip(CH, chorus)
        self.assertEqual(self.daw.tracks[CH], self.expected(verse, 0, 32))

    def test_copies_stay_drummer_clips(self):
        cid = self.make(0, 16)
        dup = self.daw.duplicate_clip(CH, cid)['new_clip_id']
        self.assertEqual(clip_of(self.daw, dup)['drums'], clip_of(self.daw, cid)['drums'])
        self.daw.copy_selection(CH, clip_id=cid)
        pasted = self.daw.paste_at(CH, 64)['new_clip_id']
        self.assertIn('drums', clip_of(self.daw, pasted))
        merged = self.daw.merge_clips(CH, [cid, dup])['new_clip_id']
        self.assertIn('drums', clip_of(self.daw, merged))

    def test_note_edits_refused_until_converted(self):
        cid = self.make()
        before = list(self.daw.tracks[CH])
        self.assertIsNone(self.daw.delete_events_batch(CH, [0]))
        self.assertEqual(self.daw.last_error['code'], 'DRUM_CLIP')
        self.assertIsNone(self.daw.transpose_clip(CH, cid, 2))
        self.assertEqual(self.daw.tracks[CH], before)
        self.daw.transpose_notes(CH, 2)                       # di massa: la clip si riscrive
        self.assertEqual(self.daw.tracks[CH], before)
        self.assertIsNotNone(self.daw.convert_drum_clip(CH, cid))
        self.assertNotIn('drums', clip_of(self.daw, cid))
        self.assertEqual(self.daw.tracks[CH], before)
        self.assertIsNotNone(self.daw.delete_events_batch(CH, [0]))

    def test_free_and_added_notes_are_never_taken_over(self):
        self.daw.add_note(CH, 60, 100, 1.0, 0.5)
        cid = self.make()
        self.daw.add_note(CH, 61, 100, 2.0, 0.5)
        self.daw.set_drum_clip(CH, cid, reroll=True)
        mine = [n for _b, n, _v in hits(self.daw, 0)]
        self.assertEqual(sorted(mine), [60, 61])

    def test_kit_volumes_apply_to_the_whole_track(self):
        first, second = self.make(0, 16), self.make(16, 32)
        self.daw.set_drum_clip(CH, first, drums={'vol_snare': 0.5, 'vol_kick': 0.7})
        self.assertEqual([(c['drums']['vol_snare'], c['drums']['vol_kick'], c['drums']['vol_hihat'])
                          for c in self.daw.get_clips(CH)], [(0.5, 0.7, 1.0), (0.5, 0.7, 1.0)])
        self.assertEqual(clip_of(self.daw, self.make(32, 48))['drums']['vol_snare'], 0.5)
        # Rullante a meta' su tutte e due le clip (pieno arriva fino a 127).
        for cid in (first, second):
            self.assertLessEqual(max(v for _b, n, v in hits(self.daw, cid) if n == drummer.SNARE), 64)

    def test_tempo_change_regenerates(self):
        cid = self.make(0, 32, complexity=1.0, ghosts=1.0)
        self.assertEqual(self.daw.bpm, 120)
        at_120 = list(self.daw.tracks[CH])
        self.assertTrue(self.daw.set_bpm(50))
        self.assertNotEqual(self.daw.tracks[CH], at_120)
        self.assertEqual(self.daw.tracks[CH], drummer.generate(clip_of(self.daw, cid)['drums'], 0, 32, 4, 50))
        self.assertIsNotNone(self.daw.set_tempo_map(TempoMap.constant(90)))
        self.assertEqual(self.daw.tracks[CH], drummer.generate(clip_of(self.daw, cid)['drums'], 0, 32, 4, 90))
        self.assertTrue(self.daw.undo())
        self.assertEqual(self.daw.tracks[CH], drummer.generate(clip_of(self.daw, cid)['drums'], 0, 32, 4, 50))

    def test_time_signature_regenerates_and_unrelated_edits_do_not(self):
        cid = self.make(0, 12)
        self.daw.set_time_signature(3)
        self.assertEqual(self.daw.tracks[CH],
                         drummer.generate(clip_of(self.daw, cid)['drums'], 0, 12, 3, self.daw.bpm))
        marker = [(0.0, [0x99, 36, 1]), (0.5, [0x89, 36, 0])]
        self.daw._set_sorted(CH, marker, array('H', [cid, cid]))
        self.daw.rename_track(CH, 'Batteria')
        self.assertEqual(self.daw.tracks[CH], marker)         # note salvate: restano

    def test_settings_change_in_play_is_heard_right_away(self):
        daw, _inp, out = make_daw(bpm=240)                    # 16 beat = 4 s: c'e' tempo per la modifica
        self.daw = daw
        cid = self.make(0, 16)
        self.assertTrue(daw.start_playback())
        try:
            self.assertTrue(wait_until(lambda: len(out.notes()) >= 4))
            silence = {'loudness': 0.1, 'kit': {p: p == 'percussion' for p in drummer.KIT_PARTS}}
            self.assertIsNotNone(daw.set_drum_clip(CH, cid, drums=silence), daw.last_error)
            self.assertEqual(daw.tracks[CH], [])
            time.sleep(0.1)                                   # l'ultimo evento vecchio puo' essere gia' in volo
            sent = len(out.notes())
            time.sleep(0.5)                                   # a 240 BPM sono 2 beat: senza lo scambio suonerebbero
            self.assertEqual(len(out.notes()), sent)          # le note vecchie
        finally:
            daw.stop_playback()

    def test_settings_change_in_record_is_still_refused(self):
        cid = self.make(0, 16)
        self.daw.arm_track(0, True)
        self.assertTrue(self.daw.start_recording())
        try:
            self.assertIsNone(self.daw.set_drum_clip(CH, cid, drums={'style': 'pop'}))
            self.assertEqual(self.daw.last_error['code'], 'TRANSPORT_ACTIVE')
            self.assertEqual(clip_of(self.daw, cid)['drums']['style'], 'rock')
        finally:
            self.daw.stop_recording()

    def test_new_clip_in_play_is_still_refused(self):
        self.make(0, 16)
        self.assertTrue(self.daw.start_playback())
        try:
            self.assertIsNone(self.daw.set_drum_clip(CH, start_beat=16, end_beat=32))
            self.assertEqual(self.daw.last_error['code'], 'TRANSPORT_ACTIVE')
            self.assertEqual(len(self.daw.get_clips(CH)), 1)
        finally:
            self.daw.stop_playback()

    def test_save_and_reload(self):
        cid = self.make(2, 32, style='pop', drummer='luca', intro='always', ending='always')
        events, settings = list(self.daw.tracks[CH]), clip_of(self.daw, cid)['drums']
        session = self.daw.snapshot_session()
        sound = {'soundfont': None, 'globals': dict(ps.DEFAULT_GLOBALS),
                 'parts': [ps.default_part(n) for n in range(16)]}
        doc = ps.build_project_doc(session, sound,
                                   {'id': 'p-000000000001', 'name': 'x', 'created': '', 'modified': ''})
        ps.validate_project(doc)
        content = ps.project_to_session(doc)
        self.daw.load_session(self.daw.empty_session())
        self.assertEqual(self.daw.tracks[CH], [])
        self.daw.load_session(content)
        self.assertEqual(clip_of(self.daw, cid)['drums'], settings)
        self.assertEqual([(b, list(d)) for b, d in self.daw.tracks[CH]], events)
        bad = json.loads(json.dumps(doc))
        bad['tracks'][CH]['clips'][0]['drums']['style'] = 'nessuno'
        with self.assertRaises(Exception):
            ps.validate_project(bad)

    def test_old_project_opens_and_plays_the_new_drummer(self):
        cid = self.make(0, 32)
        session = self.daw.snapshot_session()
        sound = {'soundfont': None, 'globals': dict(ps.DEFAULT_GLOBALS),
                 'parts': [ps.default_part(n) for n in range(16)]}
        doc = ps.build_project_doc(session, sound,
                                   {'id': 'p-000000000001', 'name': 'x', 'created': '', 'modified': ''})
        old = {'engine': 'library', 'style': 'highlife', 'drummer': 'sara', 'complexity': 0.5,
               'loudness': 0.6, 'fill': 0.5, 'swing': 0.0, 'intro': 'none', 'ending': 'none',
               'kit': {'kick_snare': True, 'toms': True, 'hats_ride': True, 'percussion': False}, 'seed': 4}
        doc['tracks'][CH]['clips'][0]['drums'] = old
        ps.validate_project(doc)
        self.daw.load_session(ps.project_to_session(doc))
        settings = clip_of(self.daw, cid)['drums']
        self.assertEqual((settings['style'], settings['intro'], settings['ending'], settings['v']),
                         ('afrobeat', 'auto', 'auto', 2))
        self.assertFalse(settings['kit']['percussion'])
        self.assertEqual(self.daw.tracks[CH], self.expected(cid, 0, 32))

    def test_drums_follow_the_other_tracks(self):
        cid = self.make(0, 32, fill=0.0)
        alone = list(self.daw.tracks[CH])
        # Una band che comincia alla battuta 2 e finisce con un accordo lungo a battuta 6.
        for beat in range(8, 24):
            self.daw.add_note(0, 60 + beat % 5, 90, float(beat), 0.9)
            self.daw.add_note(1, 36, 100, float(beat), 0.5)
        for pitch in (60, 64, 67):
            self.daw.add_note(0, pitch, 110, 24.0, 4.0)
        with_band = [h for h in hits(self.daw, cid)]
        self.assertNotEqual(self.daw.tracks[CH], alone)
        self.assertTrue([b for b, _n, _v in with_band if b < 8])                  # intro prima della band
        self.assertTrue([b for b, n, _v in with_band if abs(b - 8) < 0.05 and n in (drummer.CRASH, drummer.CRASH_2)])
        self.assertFalse([b for b, _n, _v in with_band if b > 28.5])          # dopo il finale tace
        self.assertTrue([b for b, n, _v in with_band if abs(b - 24) < 0.05 and n == drummer.CRASH])
        # Cambiare la melodia rigenera la batteria; Annulla torna alla versione di prima.
        before = list(self.daw.tracks[CH])
        self.daw.add_note(0, 72, 120, 30.0, 1.0)
        self.assertNotEqual(self.daw.tracks[CH], before)
        self.assertTrue(self.daw.undo())
        self.assertEqual(self.daw.tracks[CH], before)
        # Anche una modifica che non cambia il numero di eventi (la velocity) arriva al batterista.
        notes = self.daw.get_track_notes(0)[0]['notes']
        on, off = notes[0][4], notes[0][5]
        self.assertTrue(self.daw.edit_note_pair(0, on, off, {'velocity': 7}))
        self.assertIn(7, [v for _n, v, _s, _e in self.daw._drum_music()[0]])
        # "Segui: nessuna" torna a suonare da solo.
        self.daw.set_drum_clip(CH, cid, drums={'follow': 'none'})
        self.assertEqual(self.daw.tracks[CH], self.expected(cid, 0, 32))


class LockedClipTest(unittest.TestCase):
    """Una clip bloccata tiene le sue note, qualunque cosa cambi nel brano."""

    def setUp(self):
        self.daw = make_daw()[0]

    def make(self, start=0, end=16, **drums):
        res = self.daw.set_drum_clip(CH, start_beat=start, end_beat=end, drums=drums)
        self.assertIsNotNone(res, self.daw.last_error)
        return res['clip']['id']

    def lock(self, cid, on=True):
        self.assertIsNotNone(self.daw.set_drum_clip(CH, cid, drums={'locked': on}), self.daw.last_error)

    def band(self):
        for beat in range(8, 24):
            self.daw.add_note(0, 60 + beat % 5, 90, float(beat), 0.9)

    def test_new_clips_start_unlocked(self):
        cid = self.make(locked=True)
        self.assertFalse(clip_of(self.daw, cid)['drums']['locked'])
        self.assertTrue(hits(self.daw, cid))

    def test_locked_clip_keeps_its_notes_when_the_music_changes(self):
        cid = self.make(0, 32)
        self.lock(cid)
        kept = hits(self.daw, cid)
        self.band()                                                   # senza blocco intro e crash cambierebbero
        self.assertEqual(hits(self.daw, cid), kept)
        self.daw.set_time_signature(3)
        self.assertEqual(hits(self.daw, cid), kept)
        self.daw.set_bpm(70)
        self.assertEqual(hits(self.daw, cid), kept)
        self.lock(cid, False)                                         # sbloccata torna a seguire il brano
        self.assertNotEqual(hits(self.daw, cid), kept)
        self.assertEqual(self.daw.get_state()['undo_label'], 'Sblocca batterista')

    def test_locked_clip_refuses_changes_until_unlocked(self):
        cid = self.make()
        self.lock(cid)
        kept = list(self.daw.tracks[CH])
        for change in ({'drums': {'loudness': 1.0}}, {'reroll': True}, {'drums': {'cymbals': 0.2}}):
            self.assertIsNone(self.daw.set_drum_clip(CH, cid, **change), change)
            self.assertEqual(self.daw.last_error['code'], 'DRUM_LOCKED')
        self.assertEqual(self.daw.tracks[CH], kept)
        self.lock(cid, False)
        self.assertIsNotNone(self.daw.set_drum_clip(CH, cid, drums={'loudness': 1.0}), self.daw.last_error)
        # Bloccare e cambiare insieme no: le note non seguirebbero le impostazioni.
        self.assertIsNone(self.daw.set_drum_clip(CH, cid, drums={'locked': True, 'loudness': 0.2}))
        self.assertEqual(self.daw.last_error['code'], 'DRUM_LOCKED')
        self.assertFalse(clip_of(self.daw, cid)['drums']['locked'])

    def test_locked_clip_notes_can_be_edited_by_hand(self):
        cid = self.make()
        pairs = lambda: [(on, off) for *_, on, off in self.daw._pair_notes(self.daw.tracks[CH]) if off >= 0]
        on, off = pairs()[0]
        self.assertFalse(self.daw.delete_note_pair(CH, on, off))
        self.assertEqual(self.daw.last_error['code'], 'DRUM_CLIP')
        self.lock(cid)
        count = len(hits(self.daw, cid))
        self.daw.delete_note_pair(CH, on, off)
        self.assertEqual(len(hits(self.daw, cid)), count - 1, self.daw.last_error)
        on, off = pairs()[0]
        self.assertIsNotNone(self.daw.edit_notes_batch(CH, [{'on_idx': on, 'off_idx': off, 'velocity': 5}]),
                             self.daw.last_error)
        self.assertTrue(self.daw.add_note(CH, 37, 111, 1.25, 0.1))
        self.assertIn((1.25, 37, 111), hits(self.daw, cid))             # la nota nuova e' della clip
        kept = hits(self.daw, cid)
        self.band()
        self.assertEqual(hits(self.daw, cid), kept)
        self.lock(cid, False)                                          # sbloccata si riscrive
        self.assertNotIn((1.25, 37, 111), hits(self.daw))

    def test_lock_and_unlock_are_one_undo_each(self):
        cid = self.make()
        kept = list(self.daw.tracks[CH])
        self.lock(cid)
        self.assertEqual(self.daw.tracks[CH], kept)                   # bloccare non riscrive nulla
        self.assertTrue(self.daw.undo())
        self.assertFalse(clip_of(self.daw, cid)['drums']['locked'])
        self.assertTrue(self.daw.redo())
        self.assertTrue(clip_of(self.daw, cid)['drums']['locked'])

    def test_neighbours_do_not_notice_the_lock(self):
        first, second = self.make(0, 16), self.make(16, 32, loudness=1.0)
        after = hits(self.daw, second)
        self.lock(first)
        self.assertEqual(hits(self.daw, second), after)

    def test_locked_clip_moves_splits_and_copies_like_midi(self):
        cid = self.make(0, 16, fill=1.0)
        self.lock(cid)
        kept = hits(self.daw, cid)
        shifted = lambda notes, d: sorted((round(b + d, 6), n, v) for b, n, v in notes)  # noqa: E731
        self.daw.move_clip(CH, cid, 8)
        self.assertEqual(shifted(hits(self.daw, cid), 0), shifted(kept, 8))
        dup = self.daw.duplicate_clip(CH, cid)['new_clip_id']
        self.assertTrue(clip_of(self.daw, dup)['drums']['locked'])
        self.assertEqual(shifted(hits(self.daw, dup), 0), shifted(kept, 24))
        right = self.daw.split_clip(CH, cid, 16)['new_clip_id']
        self.assertTrue(clip_of(self.daw, right)['drums']['locked'])
        self.assertTrue(hits(self.daw, right))
        self.assertEqual(shifted(hits(self.daw, cid) + hits(self.daw, right), 0), shifted(kept, 8))

    def test_merge_with_a_locked_clip_stays_locked(self):
        a, b = self.make(0, 16), self.make(16, 32, loudness=1.0)
        self.lock(b)
        kept = sorted(hits(self.daw))
        merged = self.daw.merge_clips(CH, [a, b])['new_clip_id']
        self.assertTrue(clip_of(self.daw, merged)['drums']['locked'])
        self.assertEqual(sorted(hits(self.daw, merged)), kept)

    def test_mass_edits_leave_drummer_notes_alone(self):
        locked, free = self.make(0, 16), self.make(16, 32)
        self.lock(locked)
        kept = list(self.daw.tracks[CH])
        self.daw.quantize_tracks([CH], 1.0)
        self.assertEqual(self.daw.tracks[CH], kept)
        self.daw.transpose_notes(CH, 3)
        self.assertEqual(self.daw.tracks[CH], kept)
        self.daw.clear_range(CH, 4, 28)                              # nessuna clip interamente dentro
        self.assertEqual(self.daw.tracks[CH], kept)
        self.daw.clear_range(CH, 0, 16)                              # la bloccata e' dentro: se ne va
        self.assertNotIn(locked, [c['id'] for c in self.daw.get_clips(CH)])
        self.assertEqual(hits(self.daw), hits(self.daw, free))

    def test_track_mix_reaches_a_locked_clip_without_touching_its_notes(self):
        locked, other = self.make(0, 16), self.make(16, 32)
        self.lock(locked)
        kept = hits(self.daw, locked)
        self.daw.set_drum_clip(CH, other, drums={'cymbals': 0.3})
        self.assertEqual(clip_of(self.daw, locked)['drums']['cymbals'], 0.3)
        self.assertEqual(hits(self.daw, locked), kept)

    def test_locked_clip_survives_save_and_reload(self):
        cid = self.make(0, 32)
        self.lock(cid)
        self.band()                                                   # la clip ora non e' piu' "rigenerabile"
        kept = list(self.daw.tracks[CH])
        session = self.daw.snapshot_session()
        sound = {'soundfont': None, 'globals': dict(ps.DEFAULT_GLOBALS),
                 'parts': [ps.default_part(n) for n in range(16)]}
        doc = ps.build_project_doc(session, sound,
                                   {'id': 'p-000000000001', 'name': 'x', 'created': '', 'modified': ''})
        ps.validate_project(doc)
        self.daw.load_session(self.daw.empty_session())
        self.daw.load_session(ps.project_to_session(doc))
        self.assertTrue(clip_of(self.daw, cid)['drums']['locked'])
        self.assertEqual([(b, list(d)) for b, d in self.daw.tracks[CH]], [(b, list(d)) for b, d in kept])

    def test_locking_in_play_keeps_playing(self):
        daw, _inp, out = make_daw(bpm=240)
        self.daw = daw
        cid = self.make(0, 16)
        self.assertTrue(daw.start_playback())
        try:
            self.assertTrue(wait_until(lambda: len(out.notes()) >= 4))
            gen = daw._drum_live_gen
            self.lock(cid)
            self.assertEqual(daw._drum_live_gen, gen)                 # nessuna nota da ricaricare
        finally:
            daw.stop_playback()


if __name__ == '__main__':
    unittest.main()
