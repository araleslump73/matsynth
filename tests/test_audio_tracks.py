"""Tracce audio: modello, motore (matape finto), operazioni sul DAW, trasporto e progetto."""

import io
import os
import queue
import threading
import shutil
import tempfile
import time
import unittest
import wave

import helpers
import audio_tracks
import project_store
from test_persistence_app import _AppCase

NAME = 'a' * 32 + '.wav'
OTHER = 'b' * 32 + '.wav'


def write_wav(path, seconds=1.0, rate=48000, channels=1):
    w = wave.open(path, 'wb')
    w.setnchannels(channels)
    w.setsampwidth(2)
    w.setframerate(rate)
    w.writeframes(b'\0\0' * int(seconds * rate) * channels)
    w.close()


class _Out:
    """Lo standard output del finto matape: righe in coda, lette come da una pipe."""

    def __init__(self):
        self.queue = queue.Queue()
        self.queue.put('ready 48000 0\n')

    def readline(self):
        return self.queue.get(timeout=5) or ''

    def __iter__(self):
        return iter(self.queue.get, None)


class FakeTape:
    """Finto processo matape: registra le righe ricevute e conferma gli "arm" (dopo `ack_delay` secondi)."""

    ack_delay = 0.0

    def __init__(self, *args, **kwargs):
        self.lines = []
        self.code = None
        self.stdin = self
        self.stdout = _Out()

    def write(self, text):
        if self.code is not None:
            raise OSError('chiuso')
        line = text.rstrip('\n')
        self.lines.append(line)
        if line.startswith('arm '):
            reply = 'armed ' + line.split()[1] + '\n'
            if self.ack_delay:
                threading.Timer(self.ack_delay, self.stdout.queue.put, (reply,)).start()
            else:
                self.stdout.queue.put(reply)
        elif line == 'quit':
            self.stdout.queue.put(None)

    def flush(self):
        pass

    def poll(self):
        return self.code

    def kill(self):
        self.code = -9
        self.stdout.queue.put(None)

    def wait(self, timeout=None):
        return self.code

    def communicate(self, text=None, timeout=None):
        if text:
            self.write(text)
        self.code = 0
        return '', ''

    def verbs(self, since=0):
        return [line.split()[0] for line in self.lines[since:]]


class _Engine:
    """AudioEngine con un matape finto e una cartella con due file veri."""

    def setup_engine(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = os.path.join(self.tmp, 'audio_tracks')
        os.makedirs(self.dir)
        write_wav(os.path.join(self.dir, NAME))
        write_wav(os.path.join(self.dir, OTHER))
        self.binary = os.path.join(self.tmp, 'matape')
        open(self.binary, 'w').close()
        self.procs = []

        def spawn(*args, **kwargs):
            self.procs.append(FakeTape())
            return self.procs[-1]

        self.engine = audio_tracks.AudioEngine(lambda: self.binary, spawn=spawn)
        return self.engine


class EngineTest(unittest.TestCase, _Engine):
    def setUp(self):
        self.setup_engine()
        self.path = os.path.join(self.dir, NAME)

    def test_no_tracks_no_process(self):
        self.engine.sync({}, 0.0)
        self.assertEqual(self.procs, [])
        self.engine.sync({0: (self.path, 0.0, 1.0)}, 0.0)
        self.assertEqual(len(self.procs), 1)
        self.engine.sync({}, 0.0)                          # tolta l'ultima traccia: il processo si chiude
        self.assertFalse(self.engine.alive())
        self.assertEqual(self.procs[0].verbs()[-1], 'quit')

    def test_sync_sends_only_changes(self):
        self.engine.sync({0: (self.path, 1.5, 1.0)}, 2.0, loop=(1.0, 3.0))
        tape = self.procs[0]
        self.assertEqual(tape.lines, [f'load 0 1.500000 {self.path}', 'gain 0 1.0000',
                                      'loop 1.000000 3.000000', 'arm 2.000000'])
        n = len(tape.lines)
        self.engine.sync({0: (self.path, 1.5, 1.0)}, 2.0, loop=(1.0, 3.0))
        self.assertEqual(tape.lines[n:], [])
        self.engine.sync({0: (self.path, 2.5, 0.5)}, 2.0, loop=(1.0, 3.0))
        self.assertEqual(tape.lines[n:], ['move 0 2.500000', 'gain 0 0.5000', 'arm 2.000000'])

    def test_while_playing_only_gains(self):
        self.engine.sync({0: (self.path, 0.0, 1.0)}, 0.0)
        self.assertEqual(self.engine.prepare(4.0), audio_tracks.LEAD)
        self.engine.play(100.0, 4.0)
        tape = self.procs[0]
        n = len(tape.lines)
        other = os.path.join(self.dir, OTHER)
        self.engine.sync({0: (other, 9.0, 0.0)}, 5.0, loop=(0.0, 1.0))
        self.assertEqual(tape.lines[n:], ['gain 0 0.0000'])
        self.engine.stop()
        self.engine.sync({0: (other, 9.0, 0.0)}, 5.0)
        self.assertEqual(tape.verbs(n), ['gain', 'stop', 'load', 'arm'])

    def test_prepare_waits_for_the_buffer_even_if_arm_was_already_sent(self):
        # esportazione, Stop e subito Play, Riavvolgi: l'arm e' gia' partito ma matape sta ancora leggendo
        self.engine.sync({0: (self.path, 0.0, 1.0)}, 30.0)
        self.procs[0].ack_delay = 0.25
        self.engine.sync({0: (self.path, 0.0, 1.0)}, 0.0)
        n = len(self.procs[0].lines)
        started = time.monotonic()
        self.engine.prepare(0.0)
        self.assertGreaterEqual(time.monotonic() - started, 0.2)
        self.assertEqual(self.procs[0].lines[n:], [])                  # nessun secondo arm
        started = time.monotonic()
        self.engine.prepare(0.0)                                       # gia' confermato: subito
        self.assertLess(time.monotonic() - started, 0.1)

    def test_missing_binary_does_not_raise_and_waits_before_retrying(self):
        engine = audio_tracks.AudioEngine(lambda: os.path.join(self.tmp, 'manca'), clock=lambda: 50.0)
        engine.sync({0: (self.path, 0.0, 1.0)}, 0.0)
        self.assertFalse(engine.alive())
        self.assertIn('matape', engine.error)
        engine.sync({}, 0.0)
        self.assertIsNone(engine.error)

    def test_dead_process_is_restarted_with_everything(self):
        wanted = {0: (self.path, 0.0, 1.0)}
        self.engine.sync(wanted, 0.0)
        self.procs[0].code = 3                              # JACK riavviato
        self.engine.sync(wanted, 0.0)
        self.assertEqual(self.procs[1].verbs(), ['load', 'gain', 'arm'])


class ModelTest(unittest.TestCase):
    def test_new_track_is_valid_and_bad_values_are_named(self):
        t = audio_tracks.new_track(3)
        self.assertIsNone(audio_tracks.invalid_field(t))
        for key, value in (('id', 8), ('name', ''), ('file', '../x.wav'), ('volume', 128), ('mute', 1),
                           ('offset_ms', 1.5), ('start_beat', -1), ('seconds', float('nan')), ('bpm', 10)):
            self.assertEqual(audio_tracks.invalid_field(dict(t, **{key: value})), key, key)

    def test_position_gain_and_end(self):
        t = dict(audio_tracks.new_track(0), file=NAME, seconds=10.0, start_beat=4, offset_ms=-250)
        self.assertEqual(audio_tracks.start_seconds(t, 0.5), 1.75)
        self.assertEqual(audio_tracks.end_seconds([t, audio_tracks.new_track(1)], 0.5), 11.75)
        self.assertEqual(audio_tracks.gain(t), 1.0)
        self.assertEqual(audio_tracks.gain(dict(t, volume=50)), 0.25)
        self.assertEqual(audio_tracks.gain(dict(t, mute=True)), 0.0)
        self.assertEqual(audio_tracks.gain(t, any_solo=True), 0.0)

    def test_cleanup_removes_only_unreferenced_pool_files(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        for name in (NAME, OTHER, 'mio.wav', '.up_abc'):
            open(os.path.join(tmp, name), 'w').close()
        self.assertEqual(audio_tracks.cleanup(tmp, {NAME}), [OTHER])
        self.assertEqual(sorted(os.listdir(tmp)), ['.up_abc', NAME, 'mio.wav'])


class DawTest(unittest.TestCase, _Engine):
    def setUp(self):
        self.setup_engine()
        self.daw = helpers.make_daw()[0]
        self.daw.audio_dir = self.dir
        self.daw.audio_engine = self.engine
        self.addCleanup(self.daw.stop_all)

    def add(self, seconds=0.4, **changes):
        tid = self.daw.audio_add_track()['id']
        self.daw.audio_set_file(tid, NAME, 'base.mp3', 2, seconds)
        if changes:
            self.daw.audio_update_track(tid, changes)
        return tid

    def tape(self):
        return self.procs[-1]

    def play_lines(self):
        return [line.split() for line in self.tape().lines if line.startswith('play ')]

    def wait(self, condition, timeout=5.0):
        deadline = time.time() + timeout
        while not condition():
            self.assertLess(time.time(), deadline, 'attesa scaduta')
            time.sleep(0.01)

    def test_add_limit_remove_undo(self):
        for _ in range(audio_tracks.MAX_TRACKS):
            self.assertIsNotNone(self.daw.audio_add_track())
        self.assertIsNone(self.daw.audio_add_track())
        self.assertEqual(self.daw.last_error['code'], 'TRACK_LIMIT')
        self.assertTrue(self.daw.audio_remove_track(3))
        self.assertEqual(len(self.daw.audio_tracks), 7)
        self.assertTrue(self.daw.undo())
        self.assertEqual([t['id'] for t in self.daw.audio_tracks], list(range(8)))

    def test_state_and_engine_follow_changes(self):
        tid = self.add(start_beat=2, offset_ms=100)
        state = self.daw.get_state()['audio']
        self.assertEqual((state['max'], state['tracks'][0]['start_seconds'], state['tracks'][0]['missing']),
                         (8, 1.1, False))
        self.assertIn(f'move {tid} 1.100000', self.tape().lines)
        self.daw.set_bpm(60)                                    # la traccia resta sulla griglia
        self.assertIn(f'move {tid} 2.100000', self.tape().lines)
        self.daw.solo_track(0, True)
        self.assertEqual(self.tape().lines[-1], f'gain {tid} 0.0000')

    def test_remove_file_and_referenced_files_survive_in_undo(self):
        tid = self.add()
        self.daw.audio_set_file(tid, None)
        self.assertIsNone(self.daw.audio_tracks[0]['file'])
        self.assertIn(NAME, self.daw.audio_referenced_files())
        self.assertFalse(self.engine.alive())
        self.daw.undo()
        self.assertEqual(self.daw.audio_tracks[0]['file'], NAME)
        self.assertTrue(self.engine.alive())

    def test_clear_all_and_new_session_drop_tracks(self):
        self.add()
        self.daw.clear_all_tracks()
        self.assertEqual(self.daw.audio_tracks, [])
        self.daw.undo()
        self.assertEqual(len(self.daw.audio_tracks), 1)
        self.daw.load_session(self.daw.empty_session())
        self.assertEqual(self.daw.audio_tracks, [])

    def test_missing_file_is_flagged_and_not_loaded(self):
        tid = self.daw.audio_add_track()['id']
        self.daw.audio_set_file(tid, 'c' * 32 + '.wav', 'x', 2, 3.0)
        self.assertTrue(self.daw.audio_state()['tracks'][0]['missing'])
        self.assertEqual(self.procs, [])
        self.assertFalse(self.daw.start_playback())
        self.assertEqual(self.daw.last_error['code'], 'NOTHING_TO_PLAY')

    def test_audio_only_play_lasts_as_long_as_the_audio(self):
        self.add(seconds=0.4)
        started = time.monotonic()
        self.assertTrue(self.daw.start_playback(), self.daw.last_error)
        self.wait(lambda: self.play_lines())
        _verb, anchor, position = self.play_lines()[0]
        self.assertGreaterEqual(float(anchor), started)
        self.assertEqual(float(position), 0.0)
        self.assertTrue(self.daw.is_playing)
        self.wait(lambda: not self.daw.is_playing)
        self.assertGreaterEqual(time.monotonic() - started, 0.4)
        self.wait(lambda: self.tape().lines[-1] == 'stop' or 'stop' in self.tape().verbs())
        self.assertFalse(self.engine.playing)

    def test_structure_is_locked_while_playing_but_mixing_is_not(self):
        tid = self.add(seconds=5.0)
        self.daw.start_playback()
        self.assertIsNone(self.daw.audio_add_track())
        self.assertEqual(self.daw.last_error['code'], 'TRANSPORT_ACTIVE')
        self.assertIsNone(self.daw.audio_update_track(tid, {'start_beat': 4}))
        self.assertEqual(self.daw.audio_update_track(tid, {'volume': 50})['volume'], 50)
        self.assertEqual(self.tape().lines[-1], f'gain {tid} 0.2500')
        self.daw.stop_playback()
        self.assertIn('stop', self.tape().verbs())
        self.assertFalse(self.engine.playing)

    def test_loop_wraps_once_per_loop_without_restarting_audio(self):
        """Il loop vale alla sua fine (non dopo l'ultima nota) e l'istante dei giri successivi si calcola: il
        MIDI non scivola rispetto all'audio, che gira da solo dentro matape."""
        self.daw.set_bpm(300)                                   # 1 beat = 0,2 s
        self.daw.add_note(0, 60, 100, 0.0, 0.25)
        self.add(seconds=3.0)
        self.daw.set_loop_points(0.0, 2.0)
        self.daw.loop_enabled = True
        sent = []
        send = self.daw.router.send_track

        def spy(track, msg, **kwargs):
            if msg.type == 'note_on' and msg.velocity:
                sent.append(time.monotonic())
            return send(track, msg, **kwargs)

        self.daw.router.send_track = spy
        self.daw.start_playback()
        self.wait(lambda: len(sent) >= 5)
        self.daw.stop_playback()
        self.assertEqual(len(self.play_lines()), 1)             # un solo play: il giro lo fa matape
        self.assertIn('loop 0.000000 0.400000', self.tape().lines)
        anchor = float(self.play_lines()[0][1])
        for i, when in enumerate(sent[:5]):
            self.assertAlmostEqual(when - anchor, i * 0.4, delta=0.05)

    def test_midi_without_audio_keeps_the_old_behaviour(self):
        self.daw.add_note(0, 60, 100, 0.0, 0.25)
        self.assertTrue(self.daw.start_playback())
        self.wait(lambda: not self.daw.is_playing)
        self.assertEqual(self.procs, [])

    def test_record_plays_the_audio_from_the_take_anchor(self):
        self.add(seconds=5.0)
        self.daw.arm_track(0, True)
        before = time.monotonic()
        self.assertTrue(self.daw.start_recording(), self.daw.last_error)
        self.wait(lambda: self.play_lines())
        self.assertGreaterEqual(float(self.play_lines()[0][1]), before)
        self.daw.stop_recording()
        self.assertFalse(self.engine.playing)

    def test_song_end_includes_audio(self):
        self.add(seconds=7.0, start_beat=2)
        self.assertEqual(self.daw.song_end_seconds(), 8.0)
        self.assertGreaterEqual(self.daw.get_state()['max_duration'], 8.0)

    def test_project_roundtrip(self):
        tid = self.add(seconds=2.5, volume=80, mute=True, offset_ms=20)
        session = self.daw.snapshot_session()
        doc = project_store.build_project_doc(session, {'soundfont': {'file': 'x.sf2', 'sha256': None}},
                                              {'id': 'x', 'name': 'x'})
        self.assertEqual(doc['audio'][0]['file'], NAME)
        content = project_store.project_to_session(dict(doc, transport={
            'bpm': 120, 'beats_per_measure': 4, 'loop': {'enabled': False, 'start_beat': 0, 'end_beat': 0}}))
        self.daw.load_session(self.daw.empty_session())
        self.daw.load_session(content)
        track = self.daw.audio_tracks[0]
        self.assertEqual((track['id'], track['volume'], track['mute'], track['offset_ms']), (tid, 80, True, 20))
        self.daw.load_session(self.daw.empty_session())
        self.assertNotIn('audio', project_store.build_project_doc(
            self.daw.snapshot_session(), {}, {'id': 'x', 'name': 'x'}))


class ProjectValidationTest(unittest.TestCase):
    def test_audio_entries_are_strict(self):
        good = dict(audio_tracks.new_track(0), file=NAME, seconds=1.0)
        project_store._validate_audio([good])
        for bad in ([dict(good, extra=1)], [good, good], [dict(good, file='/etc/passwd')],
                    [dict(good, id=9)], 'x', [good] * 9):
            with self.assertRaises(project_store.ContractError):
                project_store._validate_audio(bad)


class AppTest(_AppCase):
    def setUp(self):
        super().setUp()
        self.app.daw.load_session(self.app.daw.empty_session())
        self.dir = self.app.AUDIO_TRACKS_DIR
        os.makedirs(self.dir, exist_ok=True)

    def test_routes_add_patch_remove(self):
        r = self.client.post('/api/audio_tracks', json={'name': 'Base'})
        self.assertEqual(r.status_code, 201, r.get_json())
        tid = r.get_json()['id']
        r = self.client.patch(f'/api/audio_tracks/{tid}', json={'volume': 70, 'start_beat': 4})
        self.assertEqual(r.get_json()['track']['volume'], 70)
        self.assertEqual(self.client.patch(f'/api/audio_tracks/{tid}', json={'file': NAME}).status_code, 400)
        self.assertEqual(self.client.patch('/api/audio_tracks/7', json={'volume': 1}).status_code, 404)
        body = self.client.get('/api/audio_tracks').get_json()
        self.assertEqual(body['audio']['tracks'][0]['name'], 'Base')
        self.assertEqual(body['upload']['state'], 'idle')
        self.assertEqual(self.client.delete(f'/api/audio_tracks/{tid}', json={}).status_code, 200)
        self.assertEqual(self.app.daw.audio_tracks, [])

    def test_save_open_and_cleanup(self):
        write_wav(os.path.join(self.dir, NAME))
        write_wav(os.path.join(self.dir, OTHER))
        tid = self.app.daw.audio_add_track()['id']
        self.app.daw.audio_set_file(tid, NAME, 'base.wav', 1, 1.0)
        r = self.client.post('/api/projects/save_as', json={'name': 'Con audio'})
        self.assertEqual(r.status_code, 201, r.get_json())
        pid = r.get_json()['project_state']['id']
        self.client.post('/api/projects/new', json={'discard_changes': True})
        self.assertEqual(self.app.daw.audio_tracks, [])
        self.assertEqual(os.listdir(self.dir), [NAME])          # OTHER non era di nessuno
        r = self.client.post('/api/projects/open', json={'id': pid, 'discard_changes': True,
                                                          'allow_partial': True, 'soundfont': 'keep_current'})
        self.assertEqual(self.app.daw.audio_tracks[0]['file'], NAME, r.get_json())
        self.client.post('/api/projects/new', json={'discard_changes': True})
        self.client.delete(f'/api/projects/{pid}')
        self.assertEqual(os.listdir(self.dir), [])

    def test_no_project_replacement_while_converting(self):
        self.app.importer._status['state'] = 'converting'
        self.addCleanup(self.app.importer._status.update, state='idle')
        r = self.client.post('/api/projects/new', json={'discard_changes': True})
        self.assertEqual(r.get_json()['error']['code'], 'OPERATION_IN_PROGRESS')

    def test_upload_needs_jack_and_keeps_nothing(self):
        tid = self.app.daw.audio_add_track()['id']
        r = self.client.put(f'/api/audio_tracks/{tid}/file?name=a.wav', data=b'RIFF0000WAVE' + b'\0' * 64)
        self.assertEqual(r.status_code, 503, r.get_json())
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(self.client.put('/api/audio_tracks/5/file', data=b'x').status_code, 404)


if __name__ == '__main__':
    unittest.main()
