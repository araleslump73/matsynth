"""Operazioni di gruppo dello Studio (studio_batch.py): piu' clip anche su tracce diverse, MIDI e audio,
appunti di gruppo, Svuota piu' tracce. Ogni gesto = un solo passo di annulla, tutto o niente."""

import unittest

from test_audio_tracks import _DawCase
from test_persistence_app import _AppCase
from test_studio_daw import by_id, clip, load, off, on

A = 16      # riga della prima traccia audio (AUDIO_BASE)


class BatchTest(_DawCase):
    def setUp(self):
        super().setUp()
        load(self.daw, 0, [(on(0, 60), 1), (off(1, 60), 1), (on(4, 62), 2), (off(5, 62), 2)],
             [clip(1, 0, 4), clip(2, 4, 8)])
        load(self.daw, 1, [(on(0, 64, ch=1), 3), (off(1, 64, ch=1), 3)], [clip(3, 0, 4)])
        self.daw._next_clip_id = 10
        self.tid, self.acid = self.add(beat=0.0, seconds=2.0)      # battiti 0..4 a 120 BPM

    def items(self, *pairs):
        return [{'track': t, 'id': i} for t, i in pairs]

    def snapshot(self):
        d = self.daw
        return ([list(d.tracks[c]) for c in (0, 1, 2)], [list(d.event_clips[c]) for c in (0, 1, 2)],
                [d.get_clips(c) for c in (0, 1, 2)], [dict(c) for c in self.clips(self.tid)])

    def one_undo(self, before, rev, call):
        """Il gesto riesce, sale la revisione di 1 e UN annulla torna a `before`."""
        depth = len(self.daw._undo_stack)
        res = call()
        self.assertIsNotNone(res, self.daw.last_error)
        self.assertEqual(self.daw.revision, rev + 1)
        self.assertEqual(len(self.daw._undo_stack), depth + 1)
        self.assertTrue(self.daw.undo())
        self.assertEqual(self.snapshot(), before)
        return res

    def test_delete_midi_and_audio_on_three_tracks_is_one_undo(self):
        before, rev = self.snapshot(), self.daw.revision
        call = lambda: self.daw.clips_batch('delete', self.items((0, 1), (1, 3), (A + self.tid, self.acid)),
                                            expected_revision=self.daw.revision)
        self.one_undo(before, rev, call)
        self.assertEqual(call(), {'deleted': 3})
        self.assertEqual([c['id'] for c in self.daw.get_clips(0)], [2])
        self.assertEqual(self.daw.get_clips(1), [])
        self.assertEqual(self.clips(self.tid), [])
        self.assertEqual(set(by_id(self.daw, 0)), {2})

    def test_stale_revision_and_missing_clip_change_nothing(self):
        before, rev = self.snapshot(), self.daw.revision
        self.assertIsNone(self.daw.clips_batch('delete', self.items((0, 1)), expected_revision=rev - 1))
        self.assertEqual(self.daw.last_error['code'], 'REVISION_CONFLICT')
        self.assertIsNone(self.daw.clips_batch('delete', self.items((0, 1), (1, 99))))
        self.assertEqual(self.daw.last_error['code'], 'NOT_FOUND')
        self.assertEqual((self.snapshot(), self.daw.revision), (before, rev))

    def test_transpose_skips_audio(self):
        before, rev = self.snapshot(), self.daw.revision
        res = self.one_undo(before, rev, lambda: self.daw.clips_batch(
            'transpose', self.items((0, 1), (1, 3), (A + self.tid, self.acid)), semitones=2))
        self.assertEqual(res, {'modified': 4, 'skipped': 1})

    def test_move_group_right_and_down(self):
        before, rev = self.snapshot(), self.daw.revision
        call = lambda: self.daw.clips_batch('move', self.items((0, 1), (0, 2)), delta_beats=2.0, delta_tracks=1)
        self.one_undo(before, rev, call)
        res = call()
        self.assertEqual(res['moved'], 4)
        self.assertEqual(self.daw.get_clips(0), [])
        moved = {c['id']: (c['start_beat'], c['end_beat']) for c in self.daw.get_clips(1)}
        self.assertEqual(moved, {3: (0.0, 4.0), 1: (2.0, 6.0), 2: (6.0, 10.0)})
        self.assertEqual(sorted(b for b, _k, _n in by_id(self.daw, 1)[1]), [2.0, 3.0])
        self.assertTrue(all(d[0] & 0x0F == 1 for _b, d in self.daw.tracks[1]))    # canale riscritto

    def test_move_audio_and_bad_target(self):
        self.assertIsNotNone(self.daw.clips_batch('move', self.items((A + self.tid, self.acid)), delta_beats=4.0))
        self.assertEqual(self.clips(self.tid)[0]['start_s'], 2.0)
        before = self.snapshot()
        self.assertIsNone(self.daw.clips_batch('move', self.items((1, 3), (A + self.tid, self.acid)),
                                               delta_beats=0.0, delta_tracks=1))     # audio 17 non esiste
        self.assertEqual(self.daw.last_error['code'], 'BAD_TARGET')
        self.assertIsNone(self.daw.clips_batch('move', self.items((0, 1)), delta_beats=-1.0))
        self.assertEqual(self.snapshot(), before)

    def test_duplicate_group_goes_after_the_whole_group(self):
        before, rev = self.snapshot(), self.daw.revision
        call = lambda: self.daw.clips_batch('duplicate', self.items((0, 1), (0, 2), (A + self.tid, self.acid)))
        self.one_undo(before, rev, call)
        res = call()
        self.assertEqual(len(res['new_items']), 3)
        new = {c['id']: c['start_beat'] for c in self.daw.get_clips(0) if c['id'] not in (1, 2)}
        self.assertEqual(sorted(new.values()), [8.0, 12.0])              # gruppo 0..8 -> copia da 8
        self.assertEqual(sorted(c['start_s'] for c in self.clips(self.tid)), [0.0, 4.0])

    def test_copy_paste_group_on_other_rows_and_cut(self):
        res = self.daw.clips_batch('copy', self.items((0, 2), (1, 3)))
        self.assertEqual((res['clipboard']['kind'], res['clipboard']['count'], res['clipboard']['tracks']),
                         ('clips', 2, [0, 1]))
        self.assertIsNone(self.daw.paste_at(0, 0.0))
        self.assertEqual(self.daw.last_error['code'], 'MULTI_CLIPBOARD')
        self.assertIsNone(self.daw.paste_clips({'0': 1, '1': A}, 16.0))
        self.assertEqual(self.daw.last_error['code'], 'BAD_TARGET')
        before, rev = self.snapshot(), self.daw.revision
        call = lambda: self.daw.paste_clips({'0': 1, '1': 2}, 16.0, expected_revision=self.daw.revision)
        self.one_undo(before, rev, call)
        res = call()
        self.assertEqual([i['track'] for i in res['new_items']], [1, 2])
        self.assertEqual([c['start_beat'] for c in self.daw.get_clips(1) if c['id'] > 9], [20.0])   # scarto 4
        self.assertEqual([c['start_beat'] for c in self.daw.get_clips(2)], [16.0])
        self.assertTrue(all(d[0] & 0x0F == 2 for _b, d in self.daw.tracks[2]))
        before, rev = self.snapshot(), self.daw.revision
        self.one_undo(before, rev, lambda: self.daw.clips_batch('cut', self.items((0, 1), (A + self.tid, self.acid))))

    def test_paste_audio_from_group(self):
        self.daw.clips_batch('copy', self.items((A + self.tid, self.acid)))
        res = self.daw.paste_clips({str(A + self.tid): A + self.tid}, 8.0)
        self.assertEqual(sorted(c['start_s'] for c in self.clips(self.tid)), [0.0, 4.0])
        self.assertEqual(res['pasted'], 1)

    def test_single_copy_replaces_group_clipboard(self):
        self.daw.clips_batch('copy', self.items((0, 1), (1, 3)))
        self.daw.copy_selection(0, clip_id=2)
        self.assertEqual(self.daw.clipboard_info()['kind'], 'clip')
        self.assertIsNone(self.daw.paste_clips({'0': 0}, 0.0))
        self.assertEqual(self.daw.last_error['code'], 'EMPTY_CLIPBOARD')

    def test_clear_tracks_midi_and_audio_one_undo(self):
        before, rev = self.snapshot(), self.daw.revision
        call = lambda: self.daw.clear_tracks([0, 1, A + self.tid], expected_revision=self.daw.revision)
        self.one_undo(before, rev, call)
        self.assertEqual(call(), {'cleared': 3})
        self.assertEqual((self.daw.tracks[0], self.daw.tracks[1], self.clips(self.tid)), ([], [], []))

    def test_failure_half_way_rolls_back(self):
        """L'audio rifiuta (troppe clip) dopo che il MIDI e' gia' cambiato: si torna a prima, revisione inclusa."""
        import audio_tracks
        before, rev = self.snapshot(), self.daw.revision
        depth = len(self.daw._undo_stack)
        old = audio_tracks.MAX_CLIPS
        audio_tracks.MAX_CLIPS = 1
        try:
            self.assertIsNone(self.daw.clips_batch('duplicate', self.items((0, 1), (A + self.tid, self.acid))))
        finally:
            audio_tracks.MAX_CLIPS = old
        self.assertEqual(self.daw.last_error['code'], 'TRACK_LIMIT')
        self.assertEqual((self.snapshot(), self.daw.revision, len(self.daw._undo_stack)), (before, rev, depth))


class BatchRouteTest(_AppCase):
    def setUp(self):
        super().setUp()
        self.daw = self.app.daw
        for b in (0.0, 4.0):
            self.daw.add_note(0, 60, 100, b, 0.5)
        self.ids = [self.client.post('/api/daw/clip/create', json={
            'channel': 0, 'start_beat': s, 'end_beat': s + 2, 'expected_revision': self.daw.revision})
            .get_json()['clip']['id'] for s in (0.0, 4.0)]

    def test_routes(self):
        items = [{'track': 0, 'id': i} for i in self.ids]
        r = self.client.post('/api/daw/clips/batch', json={'op': 'transpose', 'items': items, 'semitones': 3,
                                                           'expected_revision': self.daw.revision})
        self.assertEqual((r.status_code, r.get_json()['modified']), (200, 4), r.get_json())
        r = self.client.post('/api/daw/clips/batch', json={'op': 'nope', 'items': items})
        self.assertEqual(r.status_code, 400)
        r = self.client.post('/api/daw/clips/batch', json={'op': 'copy', 'items': items})
        self.assertEqual(r.get_json()['clipboard']['count'], 2)
        r = self.client.post('/api/daw/clips/paste', json={'track_map': {'0': 3}, 'beat': 8,
                                                           'expected_revision': self.daw.revision})
        self.assertEqual((r.status_code, len(r.get_json()['new_items'])), (200, 2))
        r = self.client.post('/api/daw/clips/paste', json={'track_map': {'0': 16}, 'beat': 8})
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (409, 'BAD_TARGET'))
        r = self.client.post('/api/daw/tracks/clear', json={'tracks': [0, 3], 'expected_revision': self.daw.revision})
        self.assertEqual((r.status_code, r.get_json()['cleared']), (200, 2))


if __name__ == '__main__':
    unittest.main()
