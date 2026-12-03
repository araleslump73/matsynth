"""Clip del batterista nel DAW: rigenerazione, Annulla, copie, rifiuti, salvataggio."""

import json
import time
import unittest
from array import array

from helpers import make_daw, wait_until

import drummer
import project_store as ps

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
        cid = self.make(loudness=0.3)
        before_events, before = list(self.daw.tracks[CH]), clip_of(self.daw, cid)['drums']
        self.daw.set_drum_clip(CH, cid, drums={'loudness': 0.9, 'kit': {'toms': False}})
        self.assertNotEqual(self.daw.tracks[CH], before_events)
        self.assertFalse(clip_of(self.daw, cid)['drums']['kit']['toms'])
        self.assertTrue(clip_of(self.daw, cid)['drums']['kit']['kick_snare'])
        self.assertTrue(self.daw.undo())
        self.assertEqual(clip_of(self.daw, cid)['drums'], before)
        self.assertEqual(self.daw.tracks[CH], before_events)
        self.assertTrue(self.daw.redo())
        self.assertEqual(clip_of(self.daw, cid)['drums']['loudness'], 0.9)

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
        chorus = self.make(30, 48, loudness=0.9)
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
        cid = self.make(2, 32, style='pop', drummer='luca', intro='count', ending='hit')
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
        bad['tracks'][CH]['clips'][0]['drums']['style'] = 'metal'
        with self.assertRaises(Exception):
            ps.validate_project(bad)


if __name__ == '__main__':
    unittest.main()
