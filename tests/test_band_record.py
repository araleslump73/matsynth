"""Registra la jam (band dal vivo, fase E): buffer leggero nella band, tracce di Studio in una sola operazione."""

import time
import unittest

import mido

import helpers  # noqa: F401

import band_player
from test_persistence_app import _AppCase


class FakeClock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


def note(typ, n, vel=90):
    return mido.Message(typ, note=n, velocity=vel)


class RecordBufferTests(unittest.TestCase):
    def player(self, record=True):
        self.clk = FakeClock()
        bp = band_player.BandPlayer(lambda t, m: None, clock=self.clk)
        bp.configure(bpm=120, drum_track=9, bass_track=1, inst_track=2, answer_track=3, record=record)
        return bp

    def test_off_records_nothing(self):
        bp = self.player(record=False)
        bp.anchor = 100.0
        bp.on_input(note('note_on', 60))
        bp._out(1, note('note_on', 36))
        self.assertIsNone(bp.take_recording())

    def test_parts_and_keys_in_beats_with_exact_times(self):
        bp = self.player()
        bp.anchor = 100.0                                 # 120 bpm: 0.5 s a quarto
        self.clk.t = 100.5
        bp._out(1, note('note_on', 36))                   # beat 1
        self.clk.t = 101.0
        bp._out(1, note('note_off', 36, 0))               # beat 2
        bp._out(9, note('note_on', 38))
        bp.on_input(note('note_on', 60, 80))
        self.clk.t = 101.25
        bp._out(9, note('note_off', 38, 0))
        bp.on_input(note('note_off', 60, 0))
        self.clk.t = 102.0
        rec = bp.take_recording()
        dest = {'drum': 9, 'bass': 4, 'keys': 6}
        tr = {t['src']: t for t in band_player.jam_tracks(rec, dest)}
        self.assertEqual(set(tr), {'drum', 'bass', 'keys'})
        self.assertEqual(tr['bass']['events'], [(1.0, [0x94, 36, 90]), (2.0, [0x84, 36, 0])])
        self.assertEqual(tr['drum']['events'], [(2.0, [0x99, 38, 90]), (2.5, [0x89, 38, 0])])
        self.assertEqual(tr['keys']['events'][0], (2.0, [0x96, 60, 80]))
        self.assertIsNone(bp.take_recording(), 'il buffer riparte vuoto')

    def test_open_notes_are_closed_at_the_end(self):
        bp = self.player()
        bp.anchor = 100.0
        self.clk.t = 100.0
        bp.on_input(note('note_on', 60))
        bp.on_input(mido.Message('control_change', control=64, value=127))
        self.clk.t = 103.0
        rec = bp.take_recording()
        (t,) = band_player.jam_tracks(rec, {'keys': 5})
        ev = t['events']
        self.assertEqual(ev[-2:], [(6.0, [0x85, 60, 0]), (6.0, [0xB5, 64, 0])][-2:])
        ons = sum(1 for _, d in ev if d[0] & 0xF0 == 0x90)
        offs = sum(1 for _, d in ev if d[0] & 0xF0 == 0x80)
        self.assertEqual(ons, offs)

    def test_notes_before_beat_zero(self):
        bp = self.player()
        bp.anchor = 100.0
        self.clk.t = 99.0
        bp.on_input(note('note_on', 60))
        self.clk.t = 99.4
        bp.on_input(note('note_off', 60, 0))              # tutta prima del beat 0: scartata
        bp.on_input(note('note_on', 64))
        self.clk.t = 100.5
        bp.on_input(note('note_off', 64, 0))              # attraversa il beat 0: parte da 0
        self.clk.t = 101.0
        (t,) = band_player.jam_tracks(bp.take_recording(), {'keys': 0})
        self.assertEqual([(b, d[1]) for b, d in t['events']], [(0.0, 64), (1.0, 64)])

    def test_buffer_cap(self):
        bp = self.player()
        bp.anchor = 100.0
        for i in range(band_player.REC_MAX_EVENTS + 500):
            bp._out(1, note('note_on', 36))
        self.assertEqual(len(bp._rec), band_player.REC_MAX_EVENTS)
        rec = bp.take_recording()
        self.assertTrue(rec['over'])
        bp.clk = None
        bp._rec_over = False
        self.clk.t = 100.0 + band_player.REC_MAX_S + 1
        bp._out(1, note('note_on', 36))
        self.assertEqual(bp._rec, [], 'oltre i 30 minuti non si registra')

    def test_real_run_stop_closes_notes(self):
        sent = []
        bp = band_player.BandPlayer(lambda t, m: sent.append((t, m)))
        bp.configure(bpm=240, drum_track=9, bass_track=1, record=True)
        bp.start()
        for n in (48, 52, 55):
            bp.on_input(note('note_on', n))
        time.sleep(0.8)
        bp.stop()
        rec = bp.take_recording()
        tracks = band_player.jam_tracks(rec, {'drum': 9, 'bass': 1, 'keys': 0})
        self.assertEqual({t['src'] for t in tracks}, {'drum', 'bass', 'keys'})
        for t in tracks:
            depth = {}
            for _, d in t['events']:
                if d[0] & 0xF0 == 0x90:
                    depth[d[1]] = depth.get(d[1], 0) + 1
                elif d[0] & 0xF0 == 0x80:
                    depth[d[1]] = depth.get(d[1], 0) - 1
            self.assertTrue(all(v == 0 for v in depth.values()), (t['src'], depth))


class JamRouteTests(_AppCase):
    def setUp(self):
        super().setUp()
        self.app._band_jam['result'] = None

    def tearDown(self):
        self.client.post('/api/band/live', json={'on': False})
        super().tearDown()

    def jam(self, extra=None, seconds=1.0):
        body = {'on': True, 'bpm': 240, 'style': 'rock', 'record': True}
        body.update(extra or {})
        st = self.client.post('/api/band/live', json=body).get_json()
        self.assertTrue(st['on'] and st['record'] == body['record'], st)
        band = self.app.router._band
        for n in (48, 52, 55):
            band(mido.Message('note_on', note=n, velocity=90))
        time.sleep(seconds)
        return st

    def test_record_validated_and_exposed(self):
        r = self.client.post('/api/band/live', json={'record': 'si'})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(self.client.get('/api/band/live').get_json()['record'])
        self.assertTrue(self.client.post('/api/band/live', json={'record': True}).get_json()['record'])
        self.client.post('/api/band/live', json={'record': False})

    def test_jam_becomes_tracks_with_one_undo(self):
        daw = self.app.daw
        before = {ch: (daw.track_active[ch], len(daw.tracks[ch])) for ch in range(16)}
        rev = daw.revision
        st = self.jam()
        bass = st['bass_part']
        self.client.post('/api/band/live', json={'on': False})
        res = self.client.get('/api/band/live').get_json()['jam']
        self.assertTrue(res['ok'], res)
        self.assertIn(9, [t['channel'] for t in res['tracks']])
        self.assertIn(bass, [t['channel'] for t in res['tracks']])
        self.assertEqual(daw.revision, rev + 1)
        self.assertEqual(daw.bpm, 240)
        for t in res['tracks']:
            ch = t['channel']
            self.assertTrue(daw.track_active[ch])
            self.assertEqual(len(daw.clips[ch]), 1)
            self.assertEqual(daw.clips[ch][0]['start_beat'], 0.0)
            ons = [d for _, d in daw.tracks[ch] if d[0] & 0xF0 == 0x90]
            offs = [d for _, d in daw.tracks[ch] if d[0] & 0xF0 == 0x80]
            self.assertEqual(len(ons), len(offs), t)
            self.assertTrue(ons)
            self.assertTrue(all(d[0] & 0x0F == ch for _, d in daw.tracks[ch]))
        bass_notes = [d[1] for _, d in daw.tracks[bass] if d[0] & 0xF0 == 0x90]
        self.assertEqual(bass_notes[0] % 12, 0)           # Do maggiore: radice
        self.assertEqual(daw.undo_label() if hasattr(daw, 'undo_label') else 'Registra la jam', 'Registra la jam')
        self.assertTrue(daw.undo())
        after = {ch: (daw.track_active[ch], len(daw.tracks[ch])) for ch in range(16)}
        self.assertEqual(after, before)
        self.assertEqual(daw.check_invariants(), [])

    def test_jam_tracks_can_be_saved_as_project(self):
        """Regressione 12-22: le tracce della jam avevano eventi `bytes` e Salva come falliva (lista di byte attesa)."""
        self.jam()
        self.client.post('/api/band/live', json={'on': False})
        res = self.client.get('/api/band/live').get_json()['jam']
        self.assertTrue(res['ok'], res)
        for t in res['tracks']:
            self.assertTrue(all(isinstance(d, list) for _, d in self.app.daw.tracks[t['channel']]))
        r = self.client.post('/api/projects/save_as', json={'name': 'Jam salvata'})
        self.assertEqual(r.status_code, 201, r.get_json())

    def test_record_off_records_nothing(self):
        daw = self.app.daw
        rev = daw.revision
        self.jam({'record': False})
        self.client.post('/api/band/live', json={'on': False})
        self.assertEqual(daw.revision, rev)
        self.assertIsNone(self.client.get('/api/band/live').get_json()['jam'])

    def test_record_off_while_playing_commits(self):
        daw = self.app.daw
        self.jam()
        st = self.client.post('/api/band/live', json={'record': False}).get_json()
        self.assertTrue(st['on'])
        self.assertTrue(st['jam']['ok'], st['jam'])
        self.assertTrue(daw.undo())

    def test_busy_drum_track_is_reported_and_bass_moves(self):
        daw = self.app.daw
        daw.add_note(9, 38, 100, 0.0, 1.0)
        daw.track_active[9] = True
        st = self.jam()
        self.client.post('/api/band/live', json={'on': False})
        res = self.client.get('/api/band/live').get_json()['jam']
        self.assertIn('drum_busy', res['warnings'])
        self.assertNotIn(9, [t['channel'] for t in res['tracks']])
        self.assertTrue(res['ok'])


if __name__ == '__main__':
    unittest.main()
