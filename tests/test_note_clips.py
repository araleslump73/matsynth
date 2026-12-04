"""Note aggiunte/incollate dal piano roll fuori da ogni clip: finiscono in un clip (make_clip, usato
dalle route add_note e paste)."""
import unittest

from test_studio_daw import _Base, ps


class NoteClipTests(_Base):
    def add(self, start, length=0.5, ch=0, note=60):
        self.assertTrue(self.daw.add_note(ch, note, 100, start, length, make_clip=True))

    def frames(self, ch=0):
        return [(c['start_beat'], c['end_beat']) for c in self.daw.get_clips(ch)]

    def ids(self, ch=0):
        return set(self.daw.event_clips[ch])

    def test_new_note_gets_a_bar_clip_in_one_undo(self):
        self.add(5.0)
        self.assertEqual(self.frames(), [(4.0, 8.0)])
        self.assertEqual(self.ids(), {self.daw.get_clips(0)[0]['id']})
        self.daw.undo()
        self.assertEqual((self.frames(), len(self.daw.tracks[0])), ([], 0))

    def test_next_bar_extends_and_far_note_creates(self):
        self.add(0.0)
        self.add(4.0)
        self.assertEqual(self.frames(), [(0.0, 8.0)])
        self.add(17.0, length=5.0)
        self.assertEqual(self.frames(), [(0.0, 8.0), (16.0, 24.0)])
        self.assertNotIn(0, self.ids())

    def test_does_not_overlap_following_clip(self):
        self.daw.create_clip(0, 2.0, 6.0)
        self.add(0.5, length=3.0)
        self.assertEqual(self.frames(), [(0.0, 2.0), (2.0, 6.0)])

    def test_already_free_notes_are_collected(self):
        self.daw.add_note(0, 62, 100, 12.0, 0.5)
        self.add(0.0)
        self.assertEqual(self.frames(), [(0.0, 4.0), (12.0, 16.0)])
        self.assertNotIn(0, self.ids())

    def test_pasted_notes_get_a_clip(self):
        self.add(0.0)
        self.daw.copy_selection(0, 0.0, 1.0)
        self.assertIsNotNone(self.daw.paste_at(0, 20.0, make_clip=True))
        self.assertEqual(self.frames(), [(0.0, 4.0), (20.0, 24.0)])
        self.assertNotIn(0, self.ids())

    def test_note_past_max_beat_is_refused(self):
        self.assertFalse(self.daw.add_note(0, 60, 100, ps.MAX_BEAT + 1.0, 0.5, make_clip=True))
        self.assertEqual((self.frames(), len(self.daw.tracks[0])), ([], 0))


if __name__ == '__main__':
    unittest.main()
