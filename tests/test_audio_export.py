"""Esportazione audio in WAV (audio_export.py): DAW vera con porte finte, matrec finto, nessun JACK."""

import io
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import helpers

import audio_export  # noqa: E402  (helpers mette home/matteo/matsynth_web in sys.path)
import fx_link  # noqa: E402
import master_link  # noqa: E402
import jack_routes  # noqa: E402

DONE = 'done frames=48000 rate=48000 dropped=0 clipped=0 peak=0.5000 limit=0\n'


class FakeRecorder:
    """Il processo matrec: dice "ready", riceve "go"/"stop" e scrive il file."""

    def __init__(self, cmd, ready='ready 48000\n', done=DONE, **_kw):
        self.cmd, self.done = cmd, done
        self.part = cmd[cmd.index('--out') + 1]
        with open(self.part, 'wb') as f:
            f.write(b'RIFF')
        self.stdin = io.StringIO()
        self.stdout = io.StringIO(ready)
        self.returncode = None
        self.killed = False
        self.stop_input = None

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode

    def communicate(self, text=None, timeout=None):
        self.stop_input = text
        self.returncode = 0
        return self.done, None


class FakeJack:
    def __init__(self, sources, ports=None):
        self.sources = sources                         # client -> (nomi di destinazione a sinistra, a destra)
        self.ports = ports or {}                       # altre porte (effetti, Master) -> nomi di destinazione

    def source_ports(self, client):
        return (f'{client}:L', f'{client}:R') if client in self.sources else None

    def connections(self, port):
        if port in self.ports:
            return set(self.ports[port])
        client, side = port.split(':')
        if client not in self.sources:
            return set()
        return set(self.sources[client][0 if side == 'L' else 1])


def P(n):
    return f'system:playback_{n}'


class PureTest(unittest.TestCase):
    def test_tap_without_fx_takes_connected_sources(self):
        j = FakeJack({'fluidsynth': ({P(1)}, {P(2)}), 'Mug-73': ({P(3)}, {P(4)})})
        self.assertEqual(audio_export.tap_ports(j),
                         (['fluidsynth:L', 'Mug-73:L'], ['fluidsynth:R', 'Mug-73:R']))

    def test_tap_with_master_takes_its_output_once(self):
        # Master acceso: FluidSynth entra nel Master, Mug-73 va su 3-4, eq1 esce dentro il Master, rev1 su 5-6
        fx = [fx_link.make('eq1', 'eq', sources=['fluidsynth']), fx_link.make('rev1', 'rev', sources=['mug73'], out='5,6')]
        MI, MO = master_link.IN_PORTS, master_link.OUT_PORTS
        j = FakeJack({'fluidsynth': ({'matfx:eq1_in_L'}, {'matfx:eq1_in_R'}), 'Mug-73': ({P(3), 'matfx:rev1_in_L'}, {P(4), 'matfx:rev1_in_R'}),
                      'DX7': ({MI[0]}, {MI[1]})},
                     ports={MO[0]: {P(1)}, MO[1]: {P(2)}, 'matfx:eq1_out_L': set(), 'matfx:rev1_out_L': {P(5)}})
        self.assertEqual(audio_export.tap_ports(j, fx),
                         (['Mug-73:L', 'matfx:rev1_out_L', MO[0]], ['Mug-73:R', 'matfx:rev1_out_R', MO[1]]))
        # Master spento (porte assenti): come prima
        j = FakeJack({'DX7': ({P(1)}, {P(2)})})
        self.assertEqual(audio_export.tap_ports(j, fx), (['DX7:L'], ['DX7:R']))

    def test_tap_through_insert_plus_sources_on_other_pairs(self):
        fx = [fx_link.make('eq1', 'eq', sources=['fluidsynth', 'mug73'])]
        j = FakeJack({'fluidsynth': ({'matfx:eq1_in_L'}, {'matfx:eq1_in_R'}), 'Mug-73': ({P(3)}, {P(4)})})
        self.assertEqual(audio_export.tap_ports(j, fx), (['Mug-73:L', 'matfx:eq1_out_L'], ['Mug-73:R', 'matfx:eq1_out_R']))
        j = FakeJack({'fluidsynth': ({'matfx:eq1_in_L', P(5)}, {'matfx:eq1_in_R', P(6)}), 'Mug-73': ({'matfx:eq1_in_L'}, {'matfx:eq1_in_R'})})
        self.assertEqual(audio_export.tap_ports(j, fx), (['fluidsynth:L', 'matfx:eq1_out_L'], ['fluidsynth:R', 'matfx:eq1_out_R']))   # istanza una volta sola

    def test_tap_through_chain_takes_the_last_instance(self):
        fx = [fx_link.make('eq1', 'eq', sources=['fluidsynth'], out='fx:rev1'), fx_link.make('rev1', 'rev', out='1,2')]
        j = FakeJack({'fluidsynth': ({'matfx:eq1_in_L'}, {'matfx:eq1_in_R'}), 'Mug-73': ({P(3)}, {P(4)})})
        self.assertEqual(audio_export.tap_ports(j, fx), (['Mug-73:L', 'matfx:rev1_out_L'], ['Mug-73:R', 'matfx:rev1_out_R']))

    def test_tap_send_adds_the_return_and_keeps_the_dry_source(self):
        fx = [fx_link.make('rev1', 'rev', mode='send', sends={'mug73': 0.5})]
        j = FakeJack({'Mug-73': ({P(1), 'matfx:rev1_mug73_L'}, {P(2), 'matfx:rev1_mug73_R'})})
        self.assertEqual(audio_export.tap_ports(j, fx), (['Mug-73:L', 'matfx:rev1_out_L'], ['Mug-73:R', 'matfx:rev1_out_R']))

    def test_tap_ignores_connections_to_a_switched_off_instance(self):
        fx = [fx_link.make('eq1', 'eq', on=False, sources=['fluidsynth'])]
        j = FakeJack({'fluidsynth': ({P(1)}, {P(2)})})
        self.assertEqual(audio_export.tap_ports(j, fx), (['fluidsynth:L'], ['fluidsynth:R']))

    def test_tap_skips_muted_source(self):
        j = FakeJack({'fluidsynth': ({P(1)}, {P(2)}), 'Mug-73': (set(), set())})
        self.assertEqual(audio_export.tap_ports(j), (['fluidsynth:L'], ['fluidsynth:R']))
        self.assertEqual(audio_export.tap_ports(FakeJack({})), ([], []))

    def test_names_and_done_line(self):
        self.assertEqual(audio_export.safe_name('La mia/canzone: 1'), 'La_miacanzone_1')
        self.assertEqual(audio_export.safe_name('../..', now=7), 'session_7')
        self.assertEqual(audio_export.parse_done('ready 48000\n' + DONE)['frames'], 48000)
        self.assertIsNone(audio_export.parse_done('done frames=x\n'))
        self.assertIsNone(audio_export.parse_done(''))


class ExporterTest(unittest.TestCase):
    def setUp(self):
        self.daw = helpers.make_daw(bpm=600)[0]                     # un battito = 0,1 s
        self.addCleanup(self.daw.stop_all)
        self.daw.add_note(0, 60, 100, 0.0, 0.5)
        self.daw.add_note(0, 62, 100, 2.0, 0.5)                     # ultimo evento al battito 2,5 = 0,25 s
        self.tmp = tempfile.mkdtemp(prefix='matsynth_wav_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.binary = os.path.join(self.tmp, 'matrec')
        open(self.binary, 'wb').close()
        self.dir = os.path.join(self.tmp, 'audio')
        self.procs, self.states = [], []
        self.recorder_args = {}

        def spawn(cmd, **kw):
            self.procs.append(FakeRecorder(cmd, **self.recorder_args))
            return self.procs[-1]

        def play():
            if self.daw.start_playback():
                return {'ok': True}, 200
            return {'ok': False, 'error': self.daw.last_error}, 400

        self.exporter = audio_export.AudioExporter(
            self.daw, lambda: self.dir, lambda: self.binary, play,
            capture=lambda: (['a:L'], ['a:R'], 48000), emit=self.states.append, spawn=spawn, tail=0.05, poll=0.01)

    def finish(self):
        self.exporter.thread.join(timeout=5)
        self.assertFalse(self.exporter.thread.is_alive())
        return self.exporter.status()

    def wav_files(self):
        return sorted(os.listdir(self.dir)) if os.path.isdir(self.dir) else []

    def refused(self, code):
        with self.assertRaises(audio_export.ExportError) as ctx:
            self.exporter.start('x')
        self.assertEqual(ctx.exception.code, code)
        self.assertEqual(self.exporter.status()['state'], 'idle')
        self.assertFalse(self.daw.exporting)

    def test_whole_song_recorded_and_settings_restored(self):
        self.daw.set_loop_points(0.0, 1.0)                          # con il loop acceso il Play non finirebbe mai
        self.daw.loop_enabled = True
        self.daw.metronome_enabled = True
        self.daw.set_position(0.1)
        started = self.exporter.start('Prova')
        self.assertEqual(started['state'], 'recording')
        self.assertTrue(self.daw.exporting)
        self.assertIsNone(self.daw._click_source())                 # niente click nel file
        self.assertFalse(self.daw._click_wanted())
        st = self.finish()
        self.assertEqual((st['state'], st['filename'], st['error']), ('done', 'Prova.wav', None))
        self.assertEqual(self.wav_files(), ['Prova.wav'])
        proc = self.procs[0]
        self.assertEqual(proc.stdin.getvalue(), 'go\n')
        self.assertEqual(proc.stop_input, 'stop\n')
        self.assertEqual(proc.cmd[proc.cmd.index('--left') + 1], 'a:L')
        self.assertFalse(self.daw.exporting)
        self.assertTrue(self.daw.loop_enabled and self.daw.metronome_enabled)
        self.assertAlmostEqual(self.daw.timeline_position, 0.1)
        self.assertEqual(self.states[-1]['state'], 'done')

    def test_never_overwrites(self):
        self.exporter.start('Prova')
        self.finish()
        self.exporter.start('Prova')
        st = self.finish()
        self.assertEqual((st['job'], st['filename']), (2, 'Prova_2.wav'))
        self.assertEqual([f['filename'] for f in self.exporter.files()], ['Prova.wav', 'Prova_2.wav'])

    def long_song(self):
        self.daw.add_note(0, 64, 100, 100.0, 0.5)                   # 10 s

    def test_transport_stop_cancels(self):
        self.long_song()
        self.exporter.start('x')
        self.daw.stop_playback()
        st = self.finish()
        self.assertEqual(st['state'], 'cancelled')
        self.assertTrue(self.procs[0].killed)
        self.assertEqual(self.wav_files(), [])
        self.assertFalse(self.daw.exporting)

    def test_seek_cancels_and_leaves_transport_playing(self):
        self.long_song()
        self.exporter.start('x')
        self.daw.seek_to_beat(50)
        self.assertEqual(self.finish()['state'], 'cancelled')
        self.assertTrue(self.daw.is_playing)
        self.assertEqual(self.wav_files(), [])

    def test_cancel_stops_transport_and_refuses_second_export(self):
        self.long_song()
        self.assertFalse(self.exporter.cancel())
        self.exporter.start('x')
        with self.assertRaises(audio_export.ExportError) as ctx:
            self.exporter.start('y')
        self.assertEqual(ctx.exception.code, 'OPERATION_IN_PROGRESS')
        self.assertTrue(self.exporter.cancel())
        self.assertEqual(self.finish()['state'], 'cancelled')
        self.assertFalse(self.daw.is_playing)
        self.assertEqual(self.wav_files(), [])

    def test_recorder_dies_midway(self):
        self.long_song()
        self.exporter.start('x')
        self.procs[0].returncode = 3
        st = self.finish()
        self.assertEqual((st['state'], st['error']['code']), ('error', 'AUDIO_FAILED'))
        self.assertFalse(self.daw.is_playing)
        self.assertEqual(self.wav_files(), [])

    def test_incomplete_file_is_discarded(self):
        self.recorder_args = {'done': ''}
        self.exporter.start('x')
        self.assertEqual(self.finish()['state'], 'error')
        self.assertEqual(self.wav_files(), [])

    def test_problems_in_the_file_are_reported(self):
        self.recorder_args = {'done': 'done frames=1 rate=48000 dropped=480 clipped=3 peak=1.2000 limit=0\n'}
        self.exporter.start('x')
        st = self.finish()
        self.assertEqual(st['state'], 'done')
        self.assertEqual([w['code'] for w in st['warnings']], ['AUDIO_DROPPED', 'AUDIO_CLIPPED'])

    def test_recorder_does_not_start(self):
        self.recorder_args = {'ready': ''}
        self.refused('AUDIO_UNAVAILABLE')
        self.assertEqual(self.wav_files(), [])
        self.assertFalse(self.daw.is_playing)

    def test_play_refused_leaves_nothing(self):
        self.exporter._start_play = lambda: ({'ok': False, 'error': {'code': 'PORT_UNAVAILABLE', 'message': 'no'}}, 503)
        self.daw.set_position(0.2)
        self.refused('PORT_UNAVAILABLE')
        self.assertTrue(self.procs[0].killed)
        self.assertEqual(self.wav_files(), [])
        self.assertAlmostEqual(self.daw.timeline_position, 0.2)

    def test_refusals_before_starting(self):
        with mock.patch.object(audio_export.shutil, 'disk_usage', return_value=mock.Mock(free=1000)):
            self.refused('DISK_FULL')
        self.daw.start_playback()
        self.refused('TRANSPORT_ACTIVE')
        self.daw.stop_all()
        os.remove(self.binary)
        self.refused('AUDIO_UNAVAILABLE')
        self.assertEqual(self.procs, [])

    def test_empty_song(self):
        self.daw = self.exporter.daw = helpers.make_daw()[0]
        self.refused('NOTHING_TO_PLAY')

    def test_external_tracks(self):
        parts = self.daw.router.get_parts()
        parts[0]['destination'] = {'kind': 'external', 'device_alias': 'fantom'}
        self.assertEqual(audio_export.split_tracks(self.daw.has_data, parts), ([], [0]))
        parts[0]['destination'] = {'kind': 'external', 'device_alias': 'mug73'}
        self.assertEqual(audio_export.split_tracks(self.daw.has_data, parts), ([0], []))

    def test_only_audio_files_inside_the_folder(self):
        os.makedirs(self.dir)
        for fn in ('a.wav', 'a.mp3', 'b.wav.part', 'c.txt'):
            open(os.path.join(self.dir, fn), 'wb').close()
        self.assertTrue(self.exporter.path_of('a.wav') and self.exporter.path_of('a.mp3'))
        for bad in ('b.wav.part', 'c.txt', '../matrec', 'no.wav'):
            self.assertIsNone(self.exporter.path_of(bad), bad)
        self.assertEqual([f['name'] for f in self.exporter.files()], ['a.mp3', 'a.wav'])

    # ── MP3 ──

    def with_wav(self, returncode=0, data=b'ID3mp3', lame='/usr/bin/lame'):
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, 'a.wav'), 'wb') as f:
            f.write(b'RIFFxxxx')
        self.encoder_runs = []

        def spawn(cmd, **kw):
            self.encoder_runs.append(cmd)
            with open(cmd[-1], 'wb') as f:
                f.write(data)
            proc = mock.Mock()
            proc.poll.return_value = returncode
            proc.kill.side_effect = lambda: setattr(proc.poll, 'return_value', -9)
            self.encoder_proc = proc
            return proc

        self.exporter._spawn = spawn
        self.exporter._encoder = lambda: lame

    def test_mp3_next_to_the_wav_never_overwriting(self):
        self.with_wav()
        started = self.exporter.convert('a.wav')
        self.assertEqual((started['kind'], started['job']), ('convert', 1))
        st = self.finish()
        self.assertEqual((st['state'], st['filename']), ('done', 'a.mp3'))
        self.exporter.convert('a.wav')
        self.assertEqual(self.finish()['filename'], 'a_2.mp3')
        self.assertEqual(self.wav_files(), ['a.mp3', 'a.wav', 'a_2.mp3'])
        cmd = self.encoder_runs[0]
        self.assertEqual(cmd[-5:-2], ['--silent', '-b', '192'])
        self.assertEqual(os.path.basename(cmd[-2]), 'a.wav')

    def test_mp3_failure_leaves_only_the_wav(self):
        for kwargs in ({'returncode': 1}, {'data': b''}):
            self.with_wav(**kwargs)
            self.exporter.convert('a.wav')
            st = self.finish()
            self.assertEqual((st['state'], st['error']['code']), ('error', 'AUDIO_FAILED'), kwargs)
            self.assertEqual(self.wav_files(), ['a.wav'])

    def test_mp3_cancel_and_one_job_at_a_time(self):
        self.with_wav(returncode=None)                              # lame che non finisce
        self.exporter.convert('a.wav')
        for again in (lambda: self.exporter.convert('a.wav'), lambda: self.exporter.start('x')):
            with self.assertRaises(audio_export.ExportError) as ctx:
                again()
            self.assertEqual(ctx.exception.code, 'OPERATION_IN_PROGRESS')
        self.assertTrue(self.exporter.cancel())
        self.assertEqual(self.finish()['state'], 'cancelled')
        self.assertTrue(self.encoder_proc.kill.called)
        self.assertEqual(self.wav_files(), ['a.wav'])

    def test_mp3_refusals(self):
        def refused(name, code):
            with self.assertRaises(audio_export.ExportError) as ctx:
                self.exporter.convert(name)
            self.assertEqual(ctx.exception.code, code)
            self.assertEqual(self.exporter.status()['state'], 'idle')

        self.with_wav(lame=None)
        refused('a.wav', 'AUDIO_UNAVAILABLE')
        self.exporter._encoder = lambda: '/usr/bin/lame'
        refused('no.wav', 'NOT_FOUND')
        open(os.path.join(self.dir, 'b.mp3'), 'wb').close()
        refused('b.mp3', 'NOT_FOUND')
        self.daw.add_note(0, 64, 100, 100.0, 0.5)
        self.daw.start_playback()
        refused('a.wav', 'TRANSPORT_ACTIVE')
        self.assertEqual(self.encoder_runs, [])


class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_wavapi_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.client = self.app.app.test_client()

    def test_status_refusal_and_files(self):
        body = self.client.get('/api/audio_export').get_json()
        self.assertEqual(body['export']['state'], 'idle')
        r = self.client.post('/api/audio_export', json={'name': 'x'})        # matrec non installato
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (503, 'AUDIO_UNAVAILABLE'))
        self.assertEqual(self.client.get('/api/audio_files').get_json()['files'], [])
        os.makedirs(self.app.AUDIO_DIR)
        with open(os.path.join(self.app.AUDIO_DIR, 'a.wav'), 'wb') as f:
            f.write(b'RIFFxxxx')
        self.assertEqual(self.client.get('/api/audio_files').get_json()['files'][0]['filename'], 'a.wav')
        r = self.client.get('/api/audio_files/a.wav')
        self.assertEqual((r.status_code, r.mimetype, r.data), (200, 'audio/wav', b'RIFFxxxx'))
        self.assertIn('attachment', r.headers['Content-Disposition'])
        r.close()
        with mock.patch.object(self.app.exporter, '_encoder', lambda: None):
            r = self.client.post('/api/audio_files/a.wav/mp3')
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (503, 'AUDIO_UNAVAILABLE'))
        with open(os.path.join(self.app.AUDIO_DIR, 'b.mp3'), 'wb') as f:
            f.write(b'ID3')
        r = self.client.get('/api/audio_files/b.mp3')
        self.assertEqual((r.status_code, r.mimetype), (200, 'audio/mpeg'))
        r.close()
        self.assertEqual(self.client.delete('/api/audio_files/a.wav').status_code, 200)
        self.assertEqual(self.client.get('/api/audio_files/a.wav').status_code, 404)
        self.assertTrue(self.client.post('/api/audio_export/cancel').get_json()['ok'])


if __name__ == '__main__':
    unittest.main()
