"""Tracce audio: modello e clip, motore (matape finto), strumenti sul DAW, trasporto, registrazione e progetto."""

import os
import queue
import shutil
import tempfile
import threading
import time
import unittest
import wave
from unittest import mock

import helpers
import audio_tracks
import peq_link
import project_store
from tempo_map import TempoMap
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


def clip(cid, start, dur, offset=0.0, file=NAME, file_s=10.0):
    return {'id': cid, 'file': file, 'name': 'c', 'channels': 2, 'file_s': file_s, 'start_s': start,
            'offset_s': offset, 'dur_s': dur}


def spans(clips):
    return [(round(c['start_s'], 3), round(c['offset_s'], 3), round(c['dur_s'], 3)) for c in clips]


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
    """Finto processo matape: registra le righe ricevute, conferma gli "arm" (dopo `ack_delay` secondi) e allo
    stop di una registrazione scrive il file e risponde "recorded"."""

    ack_delay = 0.0
    take = (96000, 480, 48000)                       # fotogrammi, latenza, frequenza della ripresa

    def __init__(self, *args, **kwargs):
        self.lines = []
        self.code = None
        self.stdin = self
        self.stdout = _Out()
        self.rec = None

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
        elif line.startswith('aux ') or line.startswith('direct '):
            self.stdout.queue.put(line + '\n')          # matape risponde `aux <n>` / `direct <maschera>` a porte registrate
        elif line.startswith('rec '):
            self.rec = line.split(' ', 2)[2]
        elif line == 'stop' and self.rec:
            frames, latency, rate = self.take
            write_wav(self.rec, frames / rate, rate)
            self.rec = None
            self.stdout.queue.put(f'recorded {frames} {latency} {rate} 0.5 0\n')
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

    def test_aux_buses_and_sends_go_to_matape_and_survive_a_restart(self):
        woke = threading.Event()
        self.engine.on_aux = woke.set
        self.engine.sync(self.one(), 0.0)
        self.engine.set_sends(2, {(0, 0): 0.5, (0, 1): 0.25})
        lines = self.procs[0].lines
        self.assertEqual([l for l in lines if l.split()[0] in ('aux', 'send')],
                         ['aux 2', 'send 0 0 0.5000', 'send 0 1 0.2500'])
        self.assertTrue(woke.wait(3))                                  # bus registrati: i collegamenti JACK si rifanno
        self.engine.set_sends(2, {(0, 0): 0.75, (0, 1): 0.25})         # trascinamento: un solo comando
        self.assertEqual(lines[-1], 'send 0 0 0.7500')
        self.engine.set_sends(1, {(0, 0): 0.75})                       # un bus in meno: niente `send` per il bus tolto
        self.assertEqual(lines[-1], 'aux 1')
        self.engine._kill()
        self.engine.sync(self.one(), 0.0)                              # matape riparte: i bus tornano
        again = [l for l in self.procs[1].lines if l.split()[0] in ('aux', 'send')]
        self.assertEqual(again, ['aux 1', 'send 0 0 0.7500'])

    def test_direct_outputs_go_to_matape_and_survive_a_restart(self):
        woke = threading.Event()
        self.engine.on_direct = woke.set
        self.engine.set_direct(0b101)                                  # matape non gira: niente comandi, si manda alla partenza
        self.assertEqual(self.procs, [])
        self.engine.sync(self.one(), 0.0)
        self.assertEqual([l for l in self.procs[0].lines if l.startswith('direct')], ['direct 5'])
        self.assertTrue(woke.wait(3))                                  # porte registrate: i collegamenti JACK si rifanno
        self.assertFalse(self.engine.set_direct(0b101))                # niente di nuovo: niente comando
        self.assertTrue(self.engine.set_direct(0))
        self.assertEqual(self.procs[0].lines[-1], 'direct 0')
        self.engine.set_direct(0b10)
        self.engine._kill()
        self.engine.sync(self.one(), 0.0)
        self.assertEqual([l for l in self.procs[1].lines if l.startswith('direct')], ['direct 2'])

    def one(self, start=0.0, gain=1.0, path=None):
        return {0: (((path or self.path, start, 0.0, 1.0),), gain)}

    def test_no_content_no_process(self):
        self.engine.sync({}, 0.0)
        self.assertEqual(self.procs, [])
        self.engine.sync(self.one(), 0.0)
        self.assertEqual(len(self.procs), 1)
        self.engine.sync({}, 0.0)                          # tolta l'ultima clip: il processo si chiude
        self.assertFalse(self.engine.alive())
        self.assertEqual(self.procs[0].verbs()[-1], 'quit')

    def test_armed_track_keeps_it_running_to_measure_the_input(self):
        self.engine.sync({}, 0.0, monitor=True)
        self.assertIn('monitor 1', self.procs[0].lines)
        self.engine.sync({}, 0.0)
        self.assertFalse(self.engine.alive())

    def test_sync_sends_only_changes(self):
        wanted = {0: (((self.path, 1.5, 0.25, 1.0), (self.path, 4.0, 0.0, 2.0)), 1.0)}
        self.engine.sync(wanted, 2.0, loop=(1.0, 3.0))
        tape = self.procs[0]
        self.assertEqual(tape.lines, ['clear 0', f'clip 0 1.500000 0.250000 1.000000 {self.path}',
                                      f'clip 0 4.000000 0.000000 2.000000 {self.path}', 'gain 0 1.0000',
                                      'loop 1.000000 3.000000', 'arm 2.000000'])
        n = len(tape.lines)
        self.engine.sync(wanted, 2.0, loop=(1.0, 3.0))
        self.assertEqual(tape.lines[n:], [])
        self.engine.sync({0: (((self.path, 1.5, 0.25, 1.0),), 0.5)}, 2.0, loop=(1.0, 3.0))
        self.assertEqual(tape.lines[n:], ['clear 0', f'clip 0 1.500000 0.250000 1.000000 {self.path}',
                                          'gain 0 0.5000', 'arm 2.000000'])

    def test_while_playing_only_gains(self):
        self.engine.sync(self.one(), 0.0)
        self.engine.prepare(4.0)
        self.engine.play(100.0, 4.0)
        tape = self.procs[0]
        n = len(tape.lines)
        other = self.one(9.0, 0.0, os.path.join(self.dir, OTHER))
        self.engine.sync(other, 5.0, loop=(0.0, 1.0))
        self.assertEqual(tape.lines[n:], ['gain 0 0.0000'])
        self.engine.stop()
        self.engine.sync(other, 5.0)
        self.assertEqual(tape.verbs(n), ['gain', 'stop', 'clear', 'clip', 'arm'])

    def test_prepare_waits_for_the_buffer_even_if_arm_was_already_sent(self):
        # esportazione, Stop e subito Play, Riavvolgi: l'arm e' gia' partito ma matape sta ancora leggendo
        self.engine.sync(self.one(), 30.0)
        self.procs[0].ack_delay = 0.25
        self.engine.sync(self.one(), 0.0)
        n = len(self.procs[0].lines)
        started = time.monotonic()
        self.engine.prepare(0.0)
        self.assertGreaterEqual(time.monotonic() - started, 0.2)
        self.assertEqual(self.procs[0].lines[n:], [])                  # nessun secondo arm
        started = time.monotonic()
        self.engine.prepare(0.0)                                       # gia' confermato: subito
        self.assertLess(time.monotonic() - started, 0.1)

    def test_record_returns_what_matape_reports(self):
        target = os.path.join(self.dir, 'c' * 32 + '.wav')
        self.assertTrue(self.engine.record(target, 1))
        self.engine.play(1.0, 0.0)
        result = self.engine.stop()
        self.assertEqual((result['frames'], result['latency'], result['rate']), (96000, 480, 48000))
        self.assertTrue(os.path.isfile(target))
        self.assertIsNone(self.engine.stop())

    def test_missing_binary_does_not_raise_and_waits_before_retrying(self):
        engine = audio_tracks.AudioEngine(lambda: os.path.join(self.tmp, 'manca'), clock=lambda: 50.0)
        engine.sync(self.one(), 0.0)
        self.assertFalse(engine.alive())
        self.assertIn('matape', engine.error)
        engine.sync({}, 0.0)
        self.assertIsNone(engine.error)

    def test_dead_process_is_restarted_with_everything(self):
        self.engine.sync(self.one(), 0.0)
        self.procs[0].code = 3                              # JACK riavviato
        self.engine.sync(self.one(), 0.0)
        self.assertEqual(self.procs[1].verbs(), ['clear', 'clip', 'gain', 'arm'])


class ModelTest(unittest.TestCase):
    def test_peq_validation(self):
        t = audio_tracks.new_track(0)
        self.assertIsNone(audio_tracks.invalid_field(dict(t, peq=peq_link.defaults())))
        for bad in ([0.5] * 17, [0.5] * 19, 'x', [True] + [0.5] * 17):
            self.assertEqual(audio_tracks.invalid_field(dict(t, peq=bad)), 'peq')
        self.assertEqual(audio_tracks.eq_spec(dict(t, eq={'low': 1, 'mid': 0, 'high': 0})), (1, 0, 0))
        self.assertEqual(len(audio_tracks.eq_spec(dict(t, peq=peq_link.defaults()))), 18)

    def test_eq_validation_and_desired(self):
        t = audio_tracks.new_track(0)
        eq = {'low': 3, 'mid': 0, 'high': -2.5}
        self.assertIsNone(audio_tracks.invalid_field(dict(t, eq=eq)))
        for bad in ({'low': 3}, dict(eq, low=13), dict(eq, mid=True), [0, 0, 0]):
            self.assertEqual(audio_tracks.invalid_field(dict(t, eq=bad)), 'eq')
        self.assertEqual(audio_tracks.merge_eq(eq, {'mid': 4}), dict(eq, mid=4))
        self.assertEqual(audio_tracks.merge_eq(None, {'high': 1}), {'low': 0, 'mid': 0, 'high': 1})
        for bad in ({}, {'bass': 1}, {'low': 'x'}, None):
            self.assertIsNone(audio_tracks.merge_eq(eq, bad))

    def ids(self):
        counter = iter(range(100, 200))
        return lambda: next(counter)

    def test_chains_group_the_pieces_of_a_cut(self):
        clips = [clip(1, 0, 2, offset=0), clip(2, 2, 3, offset=2), clip(3, 9, 1, offset=8), clip(4, 5, 1, offset=9)]
        # 4 tocca la 2 sulla timeline (5 s) ma non nel file: catena a parte
        self.assertEqual([[c['id'] for c in ch] for ch in audio_tracks.chains(clips)], [[1, 2], [4], [3]])

    def test_warp_plan_cuts_where_either_tempo_changes(self):
        m0 = TempoMap.constant(120)                         # 2 battiti al secondo
        m1 = TempoMap([(0, 120), (4, 60), (6, 120)])        # battiti 4..6 a meta' velocita'
        start, dur, pieces = audio_tracks.warp_plan([clip(1, 1.0, 4.0, offset=0.5)], m0, m1)    # battiti 2..10
        self.assertEqual((start, dur), (1.0, 5.0))          # 1 s (2..4) + 2 s (4..6) + 2 s (6..10)
        self.assertEqual(pieces, ((0.5, 1.5, 1), (1.5, 2.5, 0.5), (2.5, 4.5, 1)))

    def test_stretch_keeps_every_clip_on_its_beats(self):
        m0 = TempoMap.constant(120)
        m1 = TempoMap([(0, 120), (4, 60), (6, 120)])
        # 1+2: un taglio (battiti 2..10, attraversa i cambi); 3: battiti 12..14, dopo i cambi
        clips = [clip(1, 1.0, 1.5, offset=0.5), clip(2, 2.5, 2.5, offset=2.0), clip(3, 6.0, 1.0, offset=7.0)]
        renders = audio_tracks.tempo_renders([{'clips': clips}], m0, m1)
        (key, (file, pieces)), = renders.items()            # solo la catena che attraversa i cambi
        self.assertEqual((file, len(pieces)), (NAME, 3))
        out = audio_tracks.stretch_clips(clips, m0, m1, {key: (OTHER, 1, 5.0)})
        self.assertEqual(spans(out), [(1.0, 0.0, 2.0), (3.0, 2.0, 3.0), (7.0, 7.0, 1.0)])
        self.assertEqual([c['file'] for c in out], [OTHER, OTHER, NAME])       # la 3 si sposta soltanto
        self.assertTrue(audio_tracks.can_join(out[0], out[1]))                 # il taglio resta contiguo
        self.assertEqual([round(m1.s2b(c['start_s']), 6) for c in out], [2, 5, 12])

    def test_same_chains_render_once_and_nothing_when_tempo_is_equal(self):
        m0, m1 = TempoMap.constant(120), TempoMap.constant(100)
        tracks = [{'clips': [clip(1, 0, 2), clip(2, 4, 2)]}, {'clips': [clip(3, 1, 2)]}]
        self.assertEqual(len(audio_tracks.tempo_renders(tracks, m0, m1)), 1)
        self.assertEqual(audio_tracks.tempo_renders(tracks, m0, m0), {})
        late = TempoMap([(0, 120), (100, 90)])                                 # cambio dopo tutte le clip
        self.assertEqual(audio_tracks.tempo_renders(tracks, m0, late), {})

    def test_anchor_moves_starts_and_trims_overlaps(self):
        m0 = TempoMap.constant(120)
        m1 = TempoMap([(0, 120), (4, 240)])                 # dal battito 4 doppia velocita'
        clips = [clip(1, 0.0, 3.0), clip(2, 3.0, 1.0, offset=3.0), clip(3, 5.0, 0.5, offset=5.0)]
        out = audio_tracks.anchor_clips(clips, m0, m1)
        # 2: battito 6 -> 2,5 s e la 1 (lunga 3 s) si accorcia; 3: battito 10 -> 3,5 s; durate e file uguali
        self.assertEqual(spans(out), [(0.0, 0.0, 2.5), (2.5, 3.0, 1.0), (3.5, 5.0, 0.5)])
        squeezed = audio_tracks.anchor_clips([clip(1, 0.0, 3.0), clip(2, 2.01, 1.0)],
                                             m0, TempoMap([(0, 300)]))        # la prima resterebbe < MIN_CLIP_S
        self.assertEqual([c['id'] for c in squeezed], [1, 2])

    def test_carve_trims_splits_and_removes(self):
        clips = [clip(1, 0, 4), clip(2, 6, 2)]
        out = audio_tracks.carve(clips, 1, 2, self.ids())          # in mezzo alla prima: due pezzi
        self.assertEqual(spans(out), [(0, 0, 1), (2, 2, 2), (6, 0, 2)])
        self.assertEqual([c['id'] for c in out], [1, 100, 2])
        self.assertEqual(spans(audio_tracks.carve(clips, 3, 7, self.ids())), [(0, 0, 3), (7, 1, 1)])
        self.assertEqual(spans(audio_tracks.carve(clips, 0, 8, self.ids())), [])
        self.assertEqual(spans(clips), [(0, 0, 4), (6, 0, 2)])     # l'originale non cambia

    def test_place_overwrites_and_free_start_does_not(self):
        clips = [clip(1, 0, 4)]
        out = audio_tracks.place(clips, [clip(9, 1, 2, file=OTHER)], self.ids())
        self.assertEqual([(c['file'] == OTHER, c['start_s'], c['dur_s']) for c in out],
                         [(False, 0, 1), (True, 1, 2), (False, 3, 1)])
        self.assertEqual(audio_tracks.free_start(clips, 4.0, 2), 4.0)
        self.assertEqual(audio_tracks.free_start(clips, 1.0, 2), 4.0)
        self.assertEqual(audio_tracks.free_start([], 3.0, 2), 3.0)

    def test_join_only_contiguous_pieces_of_the_same_file(self):
        a, b = clip(1, 0, 1), clip(2, 1, 1, offset=1)
        self.assertTrue(audio_tracks.can_join(a, b))
        self.assertFalse(audio_tracks.can_join(a, dict(b, file=OTHER)))
        self.assertFalse(audio_tracks.can_join(a, dict(b, start_s=1.5)))
        self.assertFalse(audio_tracks.can_join(a, dict(b, offset_s=2)))

    def test_take_position_compensates_the_latency(self):
        self.assertEqual(audio_tracks.take_position(10.0, 96000, 480, 48000), (9.99, 0.0, 2.0))
        # dall'inizio del brano la parte anticipata si salta
        self.assertEqual(audio_tracks.take_position(0.0, 96000, 480, 48000, correction_ms=10), (0.0, 0.02, 1.98))
        self.assertIsNone(audio_tracks.take_position(0.0, 400, 480, 48000))

    def test_validation_gain_and_end(self):
        t = dict(audio_tracks.new_track(3), clips=[clip(1, 2, 3)])
        self.assertIsNone(audio_tracks.invalid_field(t))
        for key, value in (('id', 8), ('name', ''), ('volume', 128), ('mute', 1), ('solo', 'no')):
            self.assertEqual(audio_tracks.invalid_field(dict(t, **{key: value})), key, key)
        for key, value in (('file', '../x.wav'), ('start_s', -1), ('dur_s', 0), ('dur_s', 20.0), ('id', 0)):
            self.assertEqual(audio_tracks.invalid_field(dict(t, clips=[dict(clip(1, 2, 3), **{key: value})])),
                             f'clips.0.{key}')
        self.assertEqual(audio_tracks.end_seconds([t, audio_tracks.new_track(1)]), 5)
        self.assertEqual(audio_tracks.gain(t), 1.0)
        self.assertEqual(audio_tracks.gain(dict(t, volume=50)), 0.25)
        self.assertEqual(audio_tracks.gain(dict(t, mute=True)), 0.0)
        self.assertEqual(audio_tracks.gain(t, any_solo=True), 0.0)
        self.assertEqual(audio_tracks.gain(dict(t, solo=True, mute=True), any_solo=True), 1.0)

    def test_cleanup_removes_only_unreferenced_pool_files(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        for name in (NAME, OTHER, OTHER + '.peaks', 'mio.wav', '.up_abc'):
            open(os.path.join(tmp, name), 'w').close()
        week = 7 * 24 * 3600
        self.assertEqual(audio_tracks.cleanup(tmp, {NAME}, min_age=week), [])      # appena registrato: resta
        self.assertEqual(audio_tracks.cleanup(tmp, {NAME}, min_age=week, now=time.time() + week + 60), [OTHER])
        self.assertEqual(sorted(os.listdir(tmp)), ['.up_abc', NAME, 'mio.wav'])


class _DawCase(unittest.TestCase, _Engine):
    def setUp(self):
        self.setup_engine()
        self.daw = helpers.make_daw()[0]
        self.daw.audio_dir = self.dir
        self.daw.audio_engine = self.engine
        self.daw.audio_input = lambda: 1
        self.addCleanup(self.daw.stop_all)
        self.daw.set_bpm(120)                                # 1 battito = 0,5 s

    def track(self):
        return self.daw.audio_add_track()['id']

    def add(self, tid=None, seconds=4.0, beat=0.0, name=NAME):
        tid = self.track() if tid is None else tid
        cid = self.daw.audio_add_clip(tid, name, 'base.mp3', 2, seconds, beat=beat)['new_clip_id']
        return tid, cid

    def clips(self, tid=0):
        return next(t for t in self.daw.audio_tracks if t['id'] == tid)['clips']

    def tape(self):
        return self.procs[-1]

    def wait(self, condition, timeout=5.0):
        deadline = time.time() + timeout
        while not condition():
            self.assertLess(time.time(), deadline, 'attesa scaduta')
            time.sleep(0.01)


class ToolsTest(_DawCase):
    def test_tracks_limit_remove_undo(self):
        for _ in range(audio_tracks.MAX_TRACKS):
            self.assertIsNotNone(self.daw.audio_add_track())
        self.assertIsNone(self.daw.audio_add_track())
        self.assertEqual(self.daw.last_error['code'], 'TRACK_LIMIT')
        self.assertTrue(self.daw.audio_remove_track(3))
        self.assertTrue(self.daw.undo())
        self.assertEqual([t['id'] for t in self.daw.audio_tracks], list(range(8)))

    def test_clips_are_in_state_as_beats_and_do_not_cover_each_other_when_loaded(self):
        tid, first = self.add(seconds=4.0, beat=2)
        self.add(tid, seconds=1.0, beat=3)                     # occupato: si accoda
        state = self.daw.get_state()
        got = state['clips'][audio_tracks.AUDIO_BASE + tid]
        self.assertEqual([(c['start_beat'], c['end_beat']) for c in got], [(2.0, 10.0), (10.0, 12.0)])
        self.assertNotEqual(got[0]['id'], got[1]['id'])
        self.assertGreaterEqual(state['max_duration'], 6.0)
        self.daw.add_note(0, 60, 100, 0.0, 1.0)
        midi_ids = [c['id'] for c in self.daw.get_clips(0)]
        self.assertFalse(set(midi_ids) & {c['id'] for c in got})

    def test_split_survives_a_tempo_change_and_merges_back(self):
        tid, cid = self.add(seconds=4.0)
        new = self.daw.audio_split_clip(tid, cid, 2.0)['new_clip_id']
        self.assertEqual(spans(self.clips()), [(0, 0, 1), (1, 1, 3)])
        self.daw.set_bpm(60)                                   # l'audio resta dov'e', in secondi
        self.assertEqual(spans(self.clips()), [(0, 0, 1), (1, 1, 3)])
        self.assertIsNotNone(self.daw.audio_merge_clips(tid, [cid, new]))
        self.assertEqual(spans(self.clips()), [(0, 0, 4)])
        self.assertTrue(self.daw.undo())
        self.assertEqual(len(self.clips()), 2)

    def test_merge_refuses_pieces_that_are_not_contiguous(self):
        tid, a = self.add(seconds=1.0)
        _, b = self.add(tid, seconds=1.0, beat=2)              # stesso file, ma ricomincia da capo
        self.assertIsNone(self.daw.audio_merge_clips(tid, [a, b]))
        self.assertEqual(self.daw.last_error['code'], 'BAD_REQUEST')

    def test_resize_stays_inside_the_file(self):
        tid, cid = self.add(seconds=4.0, beat=4)               # 2 s .. 6 s
        self.daw.audio_resize_clip(tid, cid, start_beat=6)
        self.assertEqual(spans(self.clips()), [(3, 1, 3)])
        self.daw.audio_resize_clip(tid, cid, start_beat=0)     # non prima dell'inizio del file
        self.assertEqual(spans(self.clips()), [(2, 0, 4)])
        self.daw.audio_resize_clip(tid, cid, end_beat=100)
        self.assertEqual(spans(self.clips()), [(2, 0, 4)])
        self.daw.audio_resize_clip(tid, cid, end_beat=6)
        self.assertEqual(spans(self.clips()), [(2, 0, 1)])

    def test_move_overwrites_what_is_under(self):
        tid, a = self.add(seconds=4.0)
        _, b = self.add(tid, seconds=1.0, beat=20)
        self.daw.audio_move_clip(tid, b, 2)
        self.assertEqual(spans(self.clips()), [(0, 0, 1), (1, 0, 1), (2, 2, 2)])
        other = self.track()
        self.daw.audio_move_clip(tid, b, 0, target_track=other)
        self.assertEqual((len(self.clips(tid)), spans(self.clips(other))), (2, [(0, 0, 1)]))
        self.assertTrue(self.daw.undo())
        self.assertEqual((len(self.clips(tid)), len(self.clips(other))), (3, 0))

    def test_duplicate_delete_clear_range(self):
        tid, cid = self.add(seconds=2.0)
        self.daw.audio_duplicate_clip(tid, cid)
        self.assertEqual(spans(self.clips()), [(0, 0, 2), (2, 0, 2)])
        self.daw.audio_clear_range(tid, 2, 6)                  # 1 s .. 3 s
        self.assertEqual(spans(self.clips()), [(0, 0, 1), (3, 1, 1)])
        self.daw.audio_delete_clip(tid, cid)
        self.assertEqual(spans(self.clips()), [(3, 1, 1)])
        self.daw.audio_clear_track(tid)
        self.assertEqual(self.clips(), [])

    def test_copy_cut_paste_and_separate_clipboards(self):
        tid, cid = self.add(seconds=4.0)
        self.assertIsNotNone(self.daw.audio_cut(tid, start_beat=2, end_beat=4))      # 1 s .. 2 s
        self.assertEqual(spans(self.clips()), [(0, 0, 1), (2, 2, 2)])
        self.assertTrue(self.daw.get_state()['clipboard']['audio'])
        self.assertIsNone(self.daw.paste_at(0, 0.0))                                  # non su una traccia MIDI
        other = self.track()
        self.daw.audio_paste(other, 8)
        self.assertEqual(spans(self.clips(other)), [(4, 1, 1)])
        self.assertIn(NAME, self.daw.audio_referenced_files())
        self.daw.add_note(0, 60, 100, 0.0, 1.0)
        self.daw.copy_selection(0, 0.0, 1.0)
        self.assertIsNone(self.daw.audio_paste(other, 0))
        self.assertEqual(self.daw.last_error['code'], 'EMPTY_CLIPBOARD')

    def test_tools_are_locked_while_playing_but_mixing_is_not(self):
        tid, cid = self.add(seconds=5.0)
        self.assertTrue(self.daw.start_playback(), self.daw.last_error)
        self.assertIsNone(self.daw.audio_split_clip(tid, cid, 2.0))
        self.assertEqual(self.daw.last_error['code'], 'TRANSPORT_ACTIVE')
        self.assertEqual(self.daw.audio_update_track(tid, {'volume': 50})['volume'], 50)
        self.assertEqual(self.tape().lines[-1], f'gain {tid} 0.2500')

    def test_audio_solo_silences_midi_and_the_other_way_round(self):
        tid, _cid = self.add()
        self.daw.add_note(0, 60, 100, 0.0, 1.0)
        self.daw.audio_update_track(tid, {'solo': True})
        self.assertEqual(self.daw._audible[0], 0)
        self.assertTrue(self.daw.get_state()['any_solo'])
        self.daw.audio_update_track(tid, {'solo': False})
        self.assertEqual(self.daw._audible[0], 1)
        self.daw.solo_track(0, True)
        self.assertEqual(self.tape().lines[-1], f'gain {tid} 0.0000')

    def test_clear_all_keeps_the_tracks_and_undo_brings_clips_back(self):
        self.add()
        self.daw.clear_all_tracks()
        self.assertEqual(self.clips(), [])
        self.assertFalse(self.engine.alive())
        self.daw.undo()
        self.assertEqual(len(self.clips()), 1)
        self.daw.load_session(self.daw.empty_session())
        self.assertEqual(self.daw.audio_tracks, [])

    def test_missing_file_is_flagged_and_not_loaded(self):
        self.add(name='d' * 32 + '.wav')
        self.assertTrue(self.daw.audio_state()['tracks'][0]['clips'][0]['missing'])
        self.assertEqual(self.procs, [])
        self.assertFalse(self.daw.start_playback())

    def test_eq_goes_to_matape_and_into_the_project(self):
        tid, _cid = self.add(seconds=2.5)
        self.assertNotIn('eq', [line.split()[0] for line in self.tape().lines])
        self.daw.audio_update_track(tid, {'eq': {'low': 6}})
        self.assertEqual(self.tape().lines[-1], f'eq {tid} 6 0 0')
        self.assertIsNone(self.daw.audio_update_track(tid, {'eq': {'low': 40}}))
        self.daw.audio_update_track(tid, {'eq': {'high': -3}})
        self.assertEqual(self.tape().lines[-1], f'eq {tid} 6 0 -3')
        doc = project_store.build_project_doc(self.daw.snapshot_session(), {}, {'id': 'x', 'name': 'x'})
        self.assertEqual(doc['audio'][0]['eq'], {'low': 6, 'mid': 0, 'high': -3})
        project_store._validate_audio(doc['audio'])
        content = project_store.project_to_session(dict(doc, transport={
            'bpm': 120, 'beats_per_measure': 4, 'loop': {'enabled': False, 'start_beat': 0, 'end_beat': 0}}))
        self.daw.load_session(content)
        self.assertEqual(self.daw.audio_tracks[0]['eq'], {'low': 6, 'mid': 0, 'high': -3})
        track = self.daw.audio_update_track(tid, {'eq': {'low': 0, 'high': 0}})
        self.assertNotIn('eq', track)
        self.assertEqual(self.tape().lines[-1], f'eq {tid} 0 0 0')

    def test_peq_goes_to_matape_and_into_the_project(self):
        tid, _cid = self.add(seconds=2.5)
        flat = peq_link.defaults()
        bell = list(flat)
        bell[6:10] = [0.5, 0.5, 0.7, 0.4]
        self.assertIsNone(self.daw.audio_update_track(tid, {'peq': [2] * 5 + ['x']}))
        track = self.daw.audio_update_track(tid, {'peq': bell})
        self.assertEqual(track['peq'], bell)
        self.assertEqual(self.tape().lines[-1], peq_link.command(tid, bell))
        doc = project_store.build_project_doc(self.daw.snapshot_session(), {}, {'id': 'x', 'name': 'x'})
        self.assertEqual(doc['audio'][0]['peq'], bell)
        project_store._validate_audio(doc['audio'])
        content = project_store.project_to_session(dict(doc, transport={
            'bpm': 120, 'beats_per_measure': 4, 'loop': {'enabled': False, 'start_beat': 0, 'end_beat': 0}}))
        self.daw.load_session(content)
        self.assertEqual(self.daw.audio_tracks[0]['peq'], bell)
        track = self.daw.audio_update_track(tid, {'peq': None})                 # torna al legacy
        self.assertNotIn('peq', track)
        self.assertTrue(self.tape().lines[-1].startswith(f'eq {tid} '))

    def test_legacy_eq_patch_drops_peq(self):
        tid, _cid = self.add(seconds=2.5)
        bell = list(peq_link.defaults())
        bell[6] = 0.7
        self.daw.audio_update_track(tid, {'peq': bell})
        track = self.daw.audio_update_track(tid, {'eq': {'low': 6}})
        self.assertNotIn('peq', track)
        self.assertEqual(track['eq']['low'], 6)
        self.assertEqual(audio_tracks.eq_spec(track)[0], 6)
        self.assertTrue(self.tape().lines[-1].startswith(f'eq {tid} '))
        # insieme a peq, vince peq
        track = self.daw.audio_update_track(tid, {'eq': {'low': 3}, 'peq': bell})
        self.assertEqual(track['peq'], bell)

    def test_project_roundtrip_with_clip_ids(self):
        tid, cid = self.add(seconds=2.5)
        self.daw.audio_split_clip(tid, cid, 1.0)
        self.daw.audio_update_track(tid, {'volume': 80, 'mute': True})
        doc = project_store.build_project_doc(self.daw.snapshot_session(), {}, {'id': 'x', 'name': 'x'})
        ids = [c['id'] for c in doc['audio'][0]['clips']]
        self.assertGreater(doc['next_clip_id'], max(ids))
        self.assertEqual(project_store._validate_audio(doc['audio']), set(ids))
        content = project_store.project_to_session(dict(doc, transport={
            'bpm': 120, 'beats_per_measure': 4, 'loop': {'enabled': False, 'start_beat': 0, 'end_beat': 0}}))
        self.daw.load_session(self.daw.empty_session())
        self.daw.load_session(content)
        self.assertEqual((len(self.clips()), self.daw.audio_tracks[0]['volume']), (2, 80))


class TransportTest(_DawCase):
    def play_lines(self):
        return [line.split() for line in self.tape().lines if line.startswith('play ')]

    def test_audio_only_play_lasts_as_long_as_the_audio(self):
        self.add(seconds=0.4)
        started = time.monotonic()
        self.assertTrue(self.daw.start_playback(), self.daw.last_error)
        self.wait(lambda: self.play_lines())
        self.assertGreaterEqual(float(self.play_lines()[0][1]), started)
        self.wait(lambda: not self.daw.is_playing)
        self.assertGreaterEqual(time.monotonic() - started, 0.4)
        self.wait(lambda: not self.engine.playing)

    def test_loop_wraps_once_per_loop_without_restarting_audio(self):
        """Il loop vale alla sua fine (non dopo l'ultima nota) e l'istante dei giri successivi si calcola: il
        MIDI non scivola rispetto all'audio, che gira da solo dentro matape."""
        self.daw.set_bpm(300)                                   # 1 beat = 0,2 s
        self.daw.add_note(0, 60, 100, 0.0, 0.25)
        self.add(seconds=1.0)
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
        self.assertEqual(len(self.play_lines()), 1)
        anchor = float(self.play_lines()[0][1])
        for i, when in enumerate(sent[:5]):
            self.assertAlmostEqual(when - anchor, i * 0.4, delta=0.05)

    def test_midi_without_audio_keeps_the_old_behaviour(self):
        self.daw.add_note(0, 60, 100, 0.0, 0.25)
        self.assertTrue(self.daw.start_playback())
        self.wait(lambda: not self.daw.is_playing)
        self.assertEqual(self.procs, [])

    def record(self, tid, seconds=0.2):
        self.assertTrue(self.daw.audio_arm(tid))
        self.assertTrue(self.daw.start_recording(), self.daw.last_error)
        time.sleep(seconds)
        self.assertTrue(self.daw.stop_recording())

    def test_arming_lets_you_hear_the_input_through_the_track(self):
        # Armata, la traccia (anche vuota) fa sentire subito l'ingresso con volume ed EQ suoi: gli effetti collegati
        # a matape (insert e send) si sentono gia' prima del Record.
        tid = self.track()
        self.daw.audio_update_track(tid, {'volume': 50, 'eq': {'low': 3, 'mid': 0, 'high': -2}})
        self.assertTrue(self.daw.audio_arm(tid))
        lines = self.tape().lines
        self.assertIn(f'monitor 1 {tid} 1', lines)
        self.assertTrue(any(l.startswith(f'gain {tid} ') for l in lines))
        self.assertIn(f'eq {tid} 3 0 -2', lines)
        self.daw.audio_input = lambda: 2                                # ingresso stereo
        self.daw.audio_update_track(tid, {'mute': True})
        self.assertEqual(lines[-2:], [f'monitor 1 {tid} 2', f'gain {tid} 0.0000'])
        self.assertTrue(self.daw.audio_arm(tid, False))
        self.assertEqual(lines[-1], 'quit')                             # niente altro da fare: matape si chiude

    def test_arm_needs_an_input(self):
        tid = self.track()
        self.daw.audio_input = lambda: 0
        self.assertIsNone(self.daw.audio_arm(tid))
        self.assertEqual(self.daw.last_error['code'], 'AUDIO_UNAVAILABLE')
        self.assertFalse(self.daw.start_recording())

    def test_track_input_wins_over_the_general_one(self):
        tid = self.track()
        linked = []
        self.daw.audio_link_input = lambda channels: linked.append(channels)
        self.daw.audio_input = lambda: 0                                # niente ingresso generale
        self.assertIsNone(self.daw.audio_arm(tid))
        self.assertIsNotNone(self.daw.audio_update_track(tid, {'input': [3, 4]}))
        self.assertEqual(self.daw.input_of(tid), [3, 4])
        self.assertTrue(self.daw.audio_arm(tid))
        self.assertIn(f'monitor 1 {tid} 2', self.tape().lines)          # stereo, dal suo ingresso
        time.sleep(0.1)
        self.assertEqual(linked[-1], [3, 4])
        self.assertIsNone(self.daw.audio_update_track(tid, {'input': [3, 5]}))      # non consecutivi
        self.daw.audio_update_track(tid, {'input': None})               # torna al generale: nessuno -> disarmata
        self.assertIsNone(self.daw.audio_armed)

    def test_track_output_is_a_valid_pair_or_nothing(self):
        tid = self.track()
        self.assertEqual(self.daw.audio_update_track(tid, {'output': '3,4'})['output'], '3,4')
        for bad in ('2,3', '3,5', 'x', 7):
            self.assertIsNone(self.daw.audio_update_track(tid, {'output': bad}), bad)
        self.assertNotIn('output', self.daw.audio_update_track(tid, {'output': None}))

    def test_audio_only_record_makes_a_clip_one_undo(self):
        tid = self.track()
        self.daw.set_position(2.0)
        self.record(tid)
        self.assertEqual(spans(self.clips()), [(1.99, 0, 2)])           # anticipata di 480 campioni di latenza
        clip_ = self.clips()[0]
        self.assertTrue(os.path.isfile(os.path.join(self.dir, clip_['file'])))
        verbs = self.tape().verbs()
        self.assertLess(verbs.index('rec'), verbs.index('play'))
        self.assertTrue(self.daw.undo())
        self.assertEqual(self.clips(), [])
        self.assertIn(clip_['file'], self.daw.audio_referenced_files())  # "ripeti" lo rivuole

    def test_recording_overwrites_what_is_under(self):
        tid, _cid = self.add(seconds=10.0)
        self.daw.set_position(3.0)
        self.record(tid)
        self.assertEqual(spans(self.clips()), [(0, 0, 2.99), (2.99, 0, 2), (4.99, 4.99, 5.01)])

    def test_midi_and_audio_record_together_undo_together(self):
        tid = self.track()
        self.daw.arm_track(0, True)
        self.daw.audio_arm(tid)
        self.assertTrue(self.daw.start_recording(), self.daw.last_error)
        time.sleep(0.15)
        import mido
        self.daw._on_router_input([0], mido.Message('note_on', note=60, velocity=90), time.time())
        self.daw._on_router_input([0], mido.Message('note_off', note=60), time.time() + 0.01)
        self.daw.stop_recording()
        self.assertEqual(len(self.clips()), 1)
        self.assertTrue(self.daw.has_data[0])
        self.assertTrue(self.daw.undo())
        self.assertEqual((self.daw.has_data[0], self.clips()), (False, []))

    def test_record_ignores_the_loop(self):
        tid = self.track()
        self.daw.set_loop_points(0.0, 1.0)
        self.daw.loop_enabled = True
        self.daw.audio_arm(tid)
        self.daw.start_recording()
        self.assertIsNone(self.daw.audio_loop())
        self.daw.stop_recording()
        self.assertTrue(self.daw._loop_active())

    def test_song_end_includes_audio(self):
        self.add(seconds=7.0, beat=2)
        self.assertEqual(self.daw.song_end_seconds(), 8.0)


class ProjectValidationTest(unittest.TestCase):
    def test_audio_entries_are_strict(self):
        good = dict(audio_tracks.new_track(0), clips=[clip(1, 0, 1)])
        project_store._validate_audio([good])
        for bad in ([dict(good, extra=1)], [good, good], [dict(good, clips=[clip(1, 0, 1, file='/etc/passwd')])],
                    [dict(good, id=9)], 'x', [good] * 9,
                    [dict(good, clips=[clip(1, 0, 1), clip(1, 2, 1)])]):
            with self.assertRaises(project_store.ContractError):
                project_store._validate_audio(bad)


class AppTest(_AppCase):
    def setUp(self):
        super().setUp()
        self.app.daw.load_session(self.app.daw.empty_session())
        self.app.daw._audio_clipboard = ((), 0.0)          # gli appunti sono dell'app, condivisa fra i test
        self.dir = self.app.AUDIO_TRACKS_DIR
        os.makedirs(self.dir, exist_ok=True)

    def test_effect_replaces_files_in_one_undo_step(self):
        daw = self.app.daw
        tid = daw.audio_add_track('Voce')['id']
        one = daw.audio_add_clip(tid, NAME, 'a', 1, 4.0)['new_clip_id']
        two = daw.audio_add_clip(tid, NAME, 'b', 1, 4.0, beat=20)['new_clip_id']
        before = daw.audio_clip_copies(tid, [one, two])
        self.assertIsNone(daw.audio_clip_copies(tid, [one, 999]))
        results = [(c, OTHER, 2, 3.999, False) for c in before]
        self.assertEqual(daw.audio_apply_fx(tid, results, 'Effetto: prova'), {'changed': 2})
        after = daw.audio_clip_copies(tid, [one, two])
        self.assertEqual([(c['file'], c['channels'], c['offset_s'], c['dur_s']) for c in after],
                         [(OTHER, 2, 0.0, 3.999)] * 2)
        self.assertEqual([c['start_s'] for c in after], [c['start_s'] for c in before])
        self.assertIn(NAME, daw.audio_referenced_files())          # l'originale resta per l'annulla
        self.assertIsNone(daw.audio_apply_fx(tid, results, 'Effetto: prova'))      # clip cambiate nel frattempo
        self.assertEqual(daw.last_error['code'], 'REVISION_CONFLICT')
        daw.undo()
        self.assertEqual(daw.audio_clip_copies(tid, [one, two]), before)

    def test_longer_effect_covers_what_follows(self):
        daw = self.app.daw
        tid = daw.audio_add_track('Voce')['id']
        one = daw.audio_add_clip(tid, NAME, 'a', 1, 4.0)['new_clip_id']
        two = daw.audio_add_clip(tid, NAME, 'b', 1, 4.0, beat=8)['new_clip_id']     # a 4 s con 120 BPM
        before = daw.audio_clip_copies(tid, [one])
        self.assertEqual(daw.audio_apply_fx(tid, [(before[0], OTHER, 1, 5.0, True)], 'Effetto: prova'), {'changed': 1})
        first, second = daw.audio_clip_copies(tid, [one, two])
        self.assertEqual((first['file'], first['dur_s']), (OTHER, 5.0))
        self.assertEqual((second['start_s'], second['offset_s'], second['dur_s']), (5.0, 1.0, 3.0))

    def test_tempo_change_stretches_clips_and_bpm_in_one_undo_step(self):
        daw = self.app.daw
        tid = daw.audio_add_track('Voce')['id']
        one = daw.audio_add_clip(tid, NAME, 'a', 1, 4.0, beat=4)['new_clip_id']        # 2 s con 120 BPM
        two = daw.audio_split_clip(tid, one, 6)['new_clip_id']                          # taglio a 3 s
        before = daw.audio_clips_by_track()
        m0, m1 = daw.tempo, TempoMap.constant(100)
        renders = audio_tracks.tempo_renders([{'clips': c} for c in before.values()], m0, m1)
        (key, (file, pieces)), = renders.items()                                        # una catena sola
        self.assertEqual((file, pieces), (NAME, ((0.0, 4.0, round(100 / 120, 9)),)))
        rendered = {key: (OTHER, 1, 4.8)}                                               # 120 -> 100 BPM
        self.assertIsNone(daw.audio_apply_tempo_map(TempoMap.constant(130), m1, False, before, rendered))
        self.assertEqual(daw.last_error['code'], 'REVISION_CONFLICT')                   # tempo cambiato nel frattempo
        res = daw.audio_apply_tempo_map(m0, m1, False, before, rendered)
        self.assertEqual((res['bpm'], res['changed'], daw.bpm), (100, 2, 100))
        first, second = daw.audio_clip_copies(tid, [one, two])
        self.assertEqual(spans([first, second]), [(2.4, 0.0, 1.2), (3.6, 1.2, 3.6)])
        self.assertTrue(audio_tracks.can_join(first, second))                           # il taglio resta senza buchi
        beats = daw.audio_clips_beats()[audio_tracks.AUDIO_BASE + tid]
        self.assertEqual([(b['start_beat'], b['end_beat']) for b in beats], [(4.0, 6.0), (6.0, 12.0)])
        daw.undo()
        self.assertEqual((daw.bpm, daw.audio_clips_by_track()), (120, before))

    def test_tempo_track_routes(self):
        daw = self.app.daw
        tid = daw.audio_add_track('Voce')['id']
        daw.audio_add_clip(tid, NAME, 'a', 1, 4.0, beat=8)                              # battiti 8..16 (4 s .. 8 s)
        pts = [{'beat': 0, 'bpm': 120}, {'beat': 4, 'bpm': 60}]
        r = self.client.put('/api/daw/tempo', json={'points': pts})
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (404, 'NOT_FOUND'))     # prima la traccia
        r = self.client.post('/api/daw/tempo/track', json={'on': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(daw.get_state()['tempo'], [{'beat': 0, 'bpm': 120}])
        for body, code in (({'points': [{'beat': 1, 'bpm': 120}]}, 'VALIDATION_FAILED'),
                           ({'points': pts, 'audio': 'boh'}, 'BAD_REQUEST'),
                           ({'points': pts, 'expected_revision': -1}, 'REVISION_CONFLICT')):
            r = self.client.put('/api/daw/tempo', json=body)
            self.assertEqual(r.get_json()['error']['code'], code, body)
        rev = daw.revision
        r = self.client.put('/api/daw/tempo', json={'points': pts, 'audio': 'anchor', 'expected_revision': rev})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()['tempo'], pts)
        # agganciata: il battito 8 ora e' a 2 s + 4 s = 6 s; la durata resta 4 s
        (c,) = daw.audio_clips_by_track()[tid]
        self.assertEqual((c['start_s'], c['dur_s']), (6.0, 4.0))
        self.assertEqual(daw._undo_stack[-1]['label'], 'Cambia tempo')
        r = self.client.put('/api/daw/tempo', json={'points': [{'beat': 0, 'bpm': 120}, {'beat': 4, 'bpm': 90}]})
        (c,) = daw.audio_clips_by_track()[tid]
        self.assertEqual(c['start_s'], 6.0)                                             # keep: ferma nei secondi
        daw.undo()
        daw.undo()
        self.assertEqual((daw.tempo.key, daw.audio_clips_by_track()[tid][0]['start_s']), (((0, 120),), 4.0))
        self.client.put('/api/daw/tempo', json={'points': pts})
        r = self.client.post('/api/daw/tempo/track', json={'on': False, 'audio': 'anchor'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertIsNone(daw.get_state()['tempo'])
        self.assertEqual((daw.bpm, daw.tempo.is_constant()), (120, True))
        self.assertEqual(daw._undo_stack[-1]['label'], 'Togli traccia Tempo')
        daw.undo()
        self.assertEqual(daw.get_state()['tempo'], pts)

    def test_tempo_stretch_route_starts_the_job(self):
        daw = self.app.daw
        tid = daw.audio_add_track('Voce')['id']
        daw.audio_add_clip(tid, NAME, 'a', 1, 4.0, beat=8)                              # battiti 8..16
        self.client.post('/api/daw/tempo/track', json={'on': True})
        effects = self.app.effects
        self.addCleanup(setattr, effects, '_which', effects._which)
        self.addCleanup(setattr, effects, '_rate', effects._rate)
        effects._which, effects._rate = {'sox': 'sox'}.get, lambda: 48000
        late = [{'beat': 0, 'bpm': 120}, {'beat': 40, 'bpm': 60}]                      # dopo la clip: niente da rendere
        r = self.client.put('/api/daw/tempo', json={'points': late, 'audio': 'stretch'})
        self.assertEqual(r.status_code, 200, r.get_json())
        # prima della clip e tornato a 120: la clip si sposta soltanto (battito 8 = 1 s + 2 s + 2 s)
        early = [{'beat': 0, 'bpm': 120}, {'beat': 2, 'bpm': 60}, {'beat': 4, 'bpm': 120}]
        r = self.client.put('/api/daw/tempo', json={'points': early, 'audio': 'stretch'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(daw.audio_clips_by_track()[tid][0]['start_s'], 5.0)
        inside = early + [{'beat': 10, 'bpm': 90}]                                     # dentro la clip: sox
        r = self.client.put('/api/daw/tempo', json={'points': inside, 'audio': 'stretch'})
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (404, 'NOT_FOUND'), r.get_json())   # file assente
        self.assertEqual(daw.tempo_points(), early)

    def test_bpm_route_starts_the_tempo_job_only_when_asked(self):
        daw = self.app.daw
        tid = daw.audio_add_track('Voce')['id']
        daw.audio_add_clip(tid, NAME, 'a', 1, 4.0)
        self.assertEqual(self.client.post('/api/daw/bpm', json={'bpm': 100, 'audio': 'boh'}).status_code, 400)
        effects = self.app.effects
        self.addCleanup(setattr, effects, '_which', effects._which)
        self.addCleanup(setattr, effects, '_rate', effects._rate)
        effects._which, effects._rate = {'sox': 'sox'}.get, lambda: 48000           # senza sox ne' JACK
        r = self.client.post('/api/daw/bpm', json={'bpm': 100, 'audio': 'stretch'})     # il file non c'e'
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (404, 'NOT_FOUND'), r.get_json())
        self.assertEqual(daw.bpm, 120)
        r = self.client.post('/api/daw/bpm', json={'bpm': 100})                        # come prima: solo il BPM
        self.assertEqual((r.status_code, daw.bpm), (200, 100))
        self.assertEqual(daw.audio_clips_by_track()[tid][0]['start_s'], 0.0)

    def test_effect_routes_refuse_bad_requests(self):
        for body, status in (({'channel': 3, 'clip_ids': [1], 'effect': 'dc'}, 400),
                             ({'channel': 16, 'clip_ids': [], 'effect': 'dc'}, 400),
                             ({'channel': 16, 'clip_ids': [1], 'effect': 'boh'}, 400),
                             ({'channel': 16, 'clip_ids': [1], 'effect': 'dc'}, 404),
                             ({'channel': 16, 'clip_ids': [1], 'effect': 'dc', 'expected_revision': -5}, 409)):
            r = self.client.post('/api/audio_fx', json=body)
            self.assertEqual(r.status_code, status, (body, r.get_json()))
        self.assertEqual(self.client.get('/api/audio_fx').get_json()['fx']['state'], 'idle')
        self.assertEqual(self.client.post('/api/audio_fx/cancel').status_code, 200)

    def test_routes_add_patch_clip_tools_remove(self):
        r = self.client.post('/api/audio_tracks', json={'name': 'Base'})
        self.assertEqual(r.status_code, 201, r.get_json())
        tid, channel = r.get_json()['id'], r.get_json()['channel']
        r = self.client.patch(f'/api/audio_tracks/{tid}', json={'volume': 70, 'solo': True})
        self.assertEqual(r.get_json()['track']['volume'], 70)
        self.assertEqual(self.client.patch(f'/api/audio_tracks/{tid}', json={'clips': []}).status_code, 400)
        self.assertEqual(self.client.patch('/api/audio_tracks/7', json={'volume': 1}).status_code, 404)
        cid = self.app.daw.audio_add_clip(tid, NAME, 'x', 2, 4.0)['new_clip_id']
        r = self.client.post('/api/audio_clips/split', json={'channel': channel, 'clip_id': cid, 'split_beat': 2})
        self.assertEqual(r.status_code, 200, r.get_json())
        new = r.get_json()['new_clip_id']
        for op, body in (('copy', {'clip_id': cid}), ('paste', {'beat': 20}), ('duplicate', {'clip_id': new}),
                         ('move', {'clip_id': new, 'target_start_beat': 40}),
                         ('resize', {'clip_id': new, 'new_end_beat': 41}),
                         ('resize_start', {'clip_id': new, 'new_start_beat': 40.5}),
                         ('clear_range', {'start_beat': 0, 'end_beat': 1}), ('delete', {'clip_id': new}),
                         ('clear_track', {})):
            r = self.client.post(f'/api/audio_clips/{op}', json=dict(body, channel=channel))
            self.assertEqual(r.status_code, 200, (op, r.get_json()))
        self.assertEqual(self.client.post('/api/audio_clips/split', json={'channel': 3, 'clip_id': 1}).status_code, 400)
        self.assertEqual(self.client.post('/api/audio_clips/boh', json={'channel': channel}).status_code, 404)
        body = self.client.get('/api/audio_tracks').get_json()
        self.assertEqual(body['audio']['tracks'][0]['name'], 'Base')
        self.assertEqual(self.client.delete(f'/api/audio_tracks/{tid}', json={}).status_code, 200)
        self.assertEqual(self.app.daw.audio_tracks, [])

    def test_input_setting_is_saved_and_enables_arming(self):
        tid = self.client.post('/api/audio_tracks', json={}).get_json()['id']
        r = self.client.post(f'/api/audio_tracks/{tid}/arm', json={'armed': True})
        self.assertEqual(r.get_json()['error']['code'], 'AUDIO_UNAVAILABLE')
        self.assertEqual(self.client.post('/api/audio_input', json={'channels': [3, 5]}).status_code, 400)
        r = self.client.post('/api/audio_input', json={'channels': [1], 'latency_ms': 5})
        self.assertEqual((r.status_code, r.get_json()['channels'], r.get_json()['restart_needed']), (200, [1], True))
        self.assertEqual(self.client.post(f'/api/audio_tracks/{tid}/arm', json={'armed': True}).status_code, 200)
        self.assertEqual(self.app.daw.get_state()['audio']['armed'], tid)
        self.client.post('/api/audio_input', json={'channels': []})
        self.assertIsNone(self.app.daw.audio_armed)

    def test_save_open_and_cleanup(self):
        keep = self.app.AUDIO_KEEP_S
        self.addCleanup(setattr, self.app, 'AUDIO_KEEP_S', keep)
        self.app.AUDIO_KEEP_S = 0
        write_wav(os.path.join(self.dir, NAME))
        write_wav(os.path.join(self.dir, OTHER))
        tid = self.app.daw.audio_add_track()['id']
        self.app.daw.audio_add_clip(tid, NAME, 'base.wav', 1, 1.0)
        r = self.client.post('/api/projects/save_as', json={'name': 'Con audio'})
        self.assertEqual(r.status_code, 201, r.get_json())
        pid = r.get_json()['project_state']['id']
        self.client.post('/api/projects/new', json={'discard_changes': True})
        self.assertEqual(self.app.daw.audio_tracks, [])
        self.assertEqual(os.listdir(self.dir), [NAME])          # OTHER non era di nessuno
        r = self.client.post('/api/projects/open', json={'id': pid, 'discard_changes': True,
                                                          'allow_partial': True, 'soundfont': 'keep_current'})
        self.assertEqual(self.app.daw.audio_tracks[0]['clips'][0]['file'], NAME, r.get_json())
        self.client.post('/api/projects/new', json={'discard_changes': True})
        self.client.delete(f'/api/projects/{pid}')
        self.assertEqual(os.listdir(self.dir), [])

    def test_project_restores_audio_output_send_and_insert(self):
        app = self.app
        app._fx_live['list'] = None
        status = {'running': True, 'outputs': 8, 'fx': {'present': True}, 'live': {}}
        with mock.patch.object(app.jack_routes, 'status', return_value=status), \
                mock.patch.object(app.jack_routes, 'apply', return_value={}):
            tid = self.client.post('/api/audio_tracks', json={'name': 'Voce'}).get_json()['id']
            self.assertEqual(self.client.patch(f'/api/audio_tracks/{tid}', json={'output': '3,4'}).status_code, 200)
            r = self.client.post(f'/api/fx/chain/matape_t{tid}', json={
                'order': [], 'insert': {'type': 'comp', 'at': 0}})
            self.assertEqual(r.status_code, 200, r.get_json())
            created = self.client.post('/api/fx', json={'type': 'delay', 'mode': 'send'}).get_json()['added']
            r = self.client.post('/api/audio_graph', json={
                'op': 'connect', 'from': f'src:matape_t{tid}', 'to': f'fx:{created}', 'level': 0.3})
            self.assertEqual(r.status_code, 200, r.get_json())
            saved = self.client.post('/api/projects/save_as', json={'name': 'Audio routing'})
            self.assertEqual(saved.status_code, 201, saved.get_json())
            pid = saved.get_json()['project_state']['id']
            self.assertEqual(self.client.post('/api/projects/new', json={'discard_changes': True}).status_code, 200)
            app._mixer['pending_audio'][tid] = {}
            opened = self.client.post('/api/projects/open', json={
                'id': pid, 'discard_changes': True, 'allow_partial': True, 'soundfont': 'keep_current'})
            self.assertEqual(opened.status_code, 200, opened.get_json())
            track = next(t for t in app.daw.audio_tracks if t['id'] == tid)
            self.assertEqual((track['name'], track['output'], track['sends'][created]), ('Voce', '3,4', 0.3))
            comp = next(i for i in app._fx_current_list() if i['id'] == 'comp1')
            self.assertEqual((comp['sources'], comp['out']), ([f'matape_t{tid}'], '3,4'))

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
