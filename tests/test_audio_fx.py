"""Effetti sulle clip audio: sox finto."""

import os
import shutil
import tempfile
import threading
import unittest
import wave

import helpers  # noqa: F401  (aggiunge matsynth_web a sys.path)
import audio_fx
import audio_import
from tempo_map import TempoMap

SOURCE = 'a' * 32 + '.wav'


def write_wav(path, seconds, rate=48000, channels=1):
    w = wave.open(path, 'wb')
    w.setnchannels(channels)
    w.setsampwidth(2)
    w.setframerate(rate)
    w.writeframes(b'\0\0' * int(seconds * rate) * channels)
    w.close()


def clip(cid=1, offset=1.0, dur=4.0, file=SOURCE):
    return {'id': cid, 'file': file, 'name': 'voce', 'channels': 1, 'file_s': 6.0, 'start_s': 0.0,
            'offset_s': offset, 'dur_s': dur}


class _Proc:
    def __init__(self, code):
        self.code = code

    def poll(self):
        return self.code

    def kill(self):
        self.code = -9

    def wait(self, timeout=None):
        return self.code


class PureTest(unittest.TestCase):
    def test_params(self):
        self.assertEqual(audio_fx.check_params('amplify', None), {'db': 3.0})
        self.assertEqual(audio_fx.check_params('reverb', {'tail': True})['tail'], True)
        for effect, params in (('boh', {}), ('amplify', {'db': 99}), ('amplify', {'db': True}), ('amplify', {'x': 1}),
                               ('lowcut', {'freq': 81}), ('reverb', {'tail': 1}), ('speed', {'percent': '90'}),
                               (None, {})):
            with self.assertRaises(audio_import.ImportRefused, msg=(effect, params)):
                audio_fx.check_params(effect, params)

    def test_sox_arguments(self):
        def args(effect, dur=4.0, **params):
            return audio_fx.effect_args(effect, audio_fx.check_params(effect, params), dur, 'p.prof')

        self.assertEqual(args('amplify', db=-3), ['gain', '-3.0'])
        self.assertEqual(args('normalize'), ['gain', '-n', '-1.0'])
        self.assertEqual(args('fade_in', seconds=9), ['fade', 't', '4.000000'])           # non oltre la clip
        self.assertEqual(args('fade_out', seconds=1, curve='h'), ['fade', 'h', '0', '4.000000', '1.000000'])
        self.assertEqual(args('noise'), ['pad', '0', '0.1', 'noisered', 'p.prof', '0.21', 'trim', '0', '4.000000'])
        self.assertEqual(args('pitch', semitones=-2), ['pitch', '-200'])
        self.assertEqual(args('speed', percent=80), ['tempo', '0.8000'])
        self.assertEqual(args('reverb', amount=40), ['reverb', '40', '50', '60'])
        self.assertEqual(args('reverb', room='large', tail=True)[:3], ['pad', '0', '4.0'])
        for effect in audio_fx.EFFECTS:
            self.assertTrue(args(effect), effect)

    def test_length_changes(self):
        self.assertTrue(audio_fx.changes_length('speed', {'percent': 90}))
        self.assertTrue(audio_fx.changes_length('reverb', {'tail': True}))
        self.assertFalse(audio_fx.changes_length('reverb', {'tail': False}))
        self.assertEqual(audio_fx.output_seconds('speed', {'percent': 50}, 3.0), 6.0)

    def test_quiet_candidates_start_from_the_quietest_inside_the_clip(self):
        peaks = bytearray([100] * 600)
        peaks[0:50] = bytes(50)                      # silenzio fuori dalla clip: non conta
        peaks[300:350] = bytes([2] * 50)
        found = audio_fx.quiet_candidates(bytes(peaks), 1.0, 4.0)
        self.assertEqual(found[0], 3.0)
        self.assertTrue(all(1.0 <= a <= 4.5 for a in found))
        self.assertTrue(all(abs(a - b) >= 0.5 for a in found for b in found if a != b))
        self.assertEqual(audio_fx.quiet_candidates(bytes(peaks), 1.0, 0.2), [])

    def test_parse_stats(self):
        text = '             Overall     Left      Right\nPk lev dB      -6.02     -6.02    -7.10\nRMS lev dB      -inf\n'
        self.assertEqual(audio_fx.parse_stats(text, 'Pk lev dB'), -6.02)
        self.assertIsNone(audio_fx.parse_stats(text, 'RMS lev dB'))
        self.assertIsNone(audio_fx.parse_stats('', 'Pk lev dB'))


class JobTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        write_wav(os.path.join(self.tmp, SOURCE), 6.0)
        with open(os.path.join(self.tmp, SOURCE + '.peaks'), 'wb') as f:
            f.write(bytes([50] * 600))
        self.clips = [clip(1), clip(2, offset=0.0, dur=2.0)]
        self.commands, self.applied, self.states = [], [], []
        self.fail_after, self.refuse, self.rms, self.out = None, None, '-60.00', (1.5, 2)
        self.hang = None

    def spawn(self, cmd, **kwargs):
        self.commands.append(cmd)
        if cmd[-1] == 'stats':
            kwargs['stderr'].write(f'Pk lev dB      -6.07\nRMS lev dB     {self.rms}\n')
            return _Proc(0)
        if 'noiseprof' in cmd:
            return _Proc(0)
        if self.hang is not None:
            self.hang.set()
            return _Proc(None)
        output = [a for a in cmd if os.path.basename(a).startswith('.fx_') and a.endswith('.wav')][-1]   # l'uscita e' l'ultima
        write_wav(output, self.out[0], 48000, self.out[1])
        renders = sum(1 for c in self.commands if '-r' in c)
        kwargs['stderr'].write('sox FAIL prova: motivo vero\n')
        return _Proc(1 if self.fail_after is not None and renders > self.fail_after else 0)

    def fx(self):
        def clips(track, ids):
            found = [dict(c) for c in self.clips if c['id'] in ids]
            if len(found) != len(ids):
                raise audio_import.ImportRefused('NOT_FOUND', 'Clip inesistente')
            return found

        def apply(*args):
            self.applied.append(args)
            return self.refuse

        return audio_fx.AudioFx(lambda: self.tmp, lambda: 48000, clips, apply, emit=self.states.append,
                                spawn=self.spawn, which={'sox': 'sox'}.get, poll=0.001)

    def run_fx(self, effect, ids=(1,), params=None):
        job = self.fx()
        job.start(0, list(ids), effect, params)
        job.thread.join(5)
        return job.status()

    def pool(self):
        return sorted(os.listdir(self.tmp))

    def test_writes_new_files_and_applies_them_together(self):
        status = self.run_fx('normalize', ids=(1, 2))
        self.assertEqual((status['state'], status['done_n'], status['total_n']), ('done', 2, 2), status)
        (track, results, label), = self.applied
        self.assertEqual((track, label), (0, 'Effetto: Normalizza'))
        self.assertEqual([(r[0]['id'], r[2], r[3], r[4]) for r in results], [(1, 2, 1.5, False), (2, 2, 1.5, False)])
        self.assertEqual(self.pool(), sorted([SOURCE, SOURCE + '.peaks'] + [r[1] for r in results]))
        first = self.commands[0]
        self.assertNotIn('-G', first)
        self.assertEqual(first[first.index('trim'):], ['trim', '1.000000', '4.000000', 'gain', '-n', '-1.0'])
        self.assertEqual(first[first.index('-r') + 1], '48000')

    def test_guard_only_where_it_does_not_change_the_wanted_level(self):
        self.run_fx('lowcut')
        self.assertIn('-G', self.commands[0])

    def test_noise_measures_then_profiles_then_reduces(self):
        self.assertEqual(self.run_fx('noise')['state'], 'done')
        kinds = ['stats' if c[-1] == 'stats' else 'prof' if 'noiseprof' in c else 'red' for c in self.commands]
        self.assertEqual(kinds[-2:], ['prof', 'red'])
        self.assertTrue(kinds[:-2] and set(kinds[:-2]) == {'stats'})
        self.assertIn('noisered', self.commands[-1])
        self.assertEqual(len(self.pool()), 3)                           # niente profili o log rimasti

    def test_noise_without_a_quiet_stretch(self):
        self.rms = '-12.00'
        status = self.run_fx('noise')
        self.assertEqual((status['state'], status['error']['code']), ('error', 'VALIDATION_FAILED'))
        self.assertEqual(self.fx().info(0, 1, 'noise'), {'noise_at': None})
        self.assertEqual(self.applied, [])

    def test_info_amplify_rounds_down(self):
        self.assertEqual(self.fx().info(0, 1, 'amplify'), {'peak_db': -6.07, 'max_gain_db': 6.0})

    def test_failure_or_refusal_leaves_no_new_file(self):
        self.fail_after = 1
        status = self.run_fx('reverse', ids=(1, 2))
        self.assertEqual((status['state'], status['error']['code']), ('error', 'AUDIO_FAILED'))
        self.assertIn('motivo vero', status['error']['message'])
        self.assertEqual(self.pool(), [SOURCE, SOURCE + '.peaks'])
        self.fail_after, self.refuse = None, ('REVISION_CONFLICT', 'cambiata')
        self.assertEqual(self.run_fx('dc')['error']['code'], 'REVISION_CONFLICT')
        self.assertEqual(self.pool(), [SOURCE, SOURCE + '.peaks'])

    def test_cancel(self):
        self.hang = threading.Event()
        job = self.fx()
        job.start(0, [1], 'chorus')
        self.assertTrue(self.hang.wait(5))
        with self.assertRaises(audio_import.ImportRefused) as ctx:
            job.start(0, [1], 'chorus')
        self.assertEqual(ctx.exception.code, 'OPERATION_IN_PROGRESS')
        self.assertTrue(job.cancel())
        job.thread.join(5)
        self.assertEqual(job.status()['state'], 'cancelled')
        self.assertEqual(self.pool(), [SOURCE, SOURCE + '.peaks'])

    def test_refused_at_once(self):
        for ids, effect, params, code in (((1, 2), 'speed', {'percent': 80}, 'VALIDATION_FAILED'),
                                          ((9,), 'dc', None, 'NOT_FOUND'),
                                          ((1,), 'amplify', {'db': 80}, 'BAD_REQUEST')):
            with self.assertRaises(audio_import.ImportRefused) as ctx:
                self.run_fx(effect, ids=ids, params=params)
            self.assertEqual(ctx.exception.code, code)
        job = audio_fx.AudioFx(lambda: self.tmp, lambda: 48000, lambda t, i: [clip()], lambda *a: None,
                               which={}.get)
        with self.assertRaises(audio_import.ImportRefused) as ctx:
            job.start(0, [1], 'dc')
        self.assertEqual(ctx.exception.code, 'AUDIO_UNAVAILABLE')
        self.assertEqual(job.status()['state'], 'idle')

    def test_tempo_renders_a_chain_then_applies_once(self):
        self.out = (4.8, 1)
        tempo = []
        job = audio_fx.AudioFx(lambda: self.tmp, lambda: 48000, None, None, emit=self.states.append,
                               spawn=self.spawn, which={'sox': 'sox'}.get, poll=0.001,
                               apply_tempo=lambda *a: tempo.append(a))
        before = {0: self.clips}
        m0, m1 = TempoMap.constant(120), TempoMap.constant(100)
        renders = {('k',): (SOURCE, ((0.0, 4.0, 100 / 120),))}
        status = job.start_tempo(m0, m1, False, before, renders)
        self.assertEqual((status['effect'], status['bpm'], status['total_n']), ('tempo', 100, 1))
        with self.assertRaises(audio_import.ImportRefused) as ctx:
            job.start_tempo(m0, TempoMap.constant(90), False, before, renders)
        self.assertEqual(ctx.exception.code, 'OPERATION_IN_PROGRESS')
        job.thread.join(5)
        self.assertEqual(job.status()['state'], 'done', job.status())
        (old, new, on, got, rendered), = tempo
        self.assertEqual((old, new, on, got), (m0, m1, False, before))
        (key, (name, channels, seconds)), = rendered.items()
        self.assertEqual((key, channels, seconds), (('k',), 1, 4.8))
        cmd, = self.commands                                    # un tratto solo: niente concatenazione
        self.assertEqual(cmd[cmd.index('trim'):], ['trim', '0.000000', '4.200000', 'tempo', '0.833333',
                                                   'pad', '0', '0.1', 'trim', '0.000000', '230400s'])
        self.assertIn(name, self.pool())

    def test_tempo_pieces_are_rendered_apart_and_joined(self):
        tempo = []
        job = audio_fx.AudioFx(lambda: self.tmp, lambda: 48000, None, None, emit=self.states.append,
                               spawn=self.spawn, which={'sox': 'sox'}.get, poll=0.001,
                               apply_tempo=lambda *a: tempo.append(a) and None)
        renders = {('k',): (SOURCE, ((0.0, 2.0, 1), (2.0, 4.0, 0.5)))}
        job.start_tempo(TempoMap.constant(120), TempoMap([(0, 120), (4, 60)]), True, {0: self.clips}, renders)
        job.thread.join(5)
        self.assertEqual((job.status()['state'], job.status()['done_n'], job.status()['total_n']), ('done', 2, 2))
        first, second, join = self.commands
        self.assertEqual(first[first.index('trim'):], ['trim', '0.000000', '96000s'])          # r = 1: copiato
        self.assertEqual(second[second.index('trim'):], ['trim', '1.800000', '2.400000', 'tempo', '0.500000',
                                                         'pad', '0', '0.1', 'trim', '0.400000', '192000s'])
        parts = [first[first.index('trim') - 1], second[second.index('trim') - 1]]
        self.assertEqual(join[-3:], parts + [join[-1]])                                         # sox p0 p1 uscita
        self.assertEqual(self.pool(), sorted([SOURCE, SOURCE + '.peaks', tempo[0][4][('k',)][0]]))   # niente avanzi

    def test_piece_frames_add_up_exactly(self):
        pieces = [(0.0, 0.1, 1.01), (0.1, 0.2, 1.02), (0.2, 0.3, 1.03)]
        frames = audio_fx.piece_frames(pieces, 44100)
        self.assertEqual(sum(frames), round(sum((b - a) / r for a, b, r in pieces) * 44100))

    def test_tempo_refused_or_failed_leaves_no_file(self):
        job = audio_fx.AudioFx(lambda: self.tmp, lambda: 48000, None, None, spawn=self.spawn,
                               which={'sox': 'sox'}.get, poll=0.001, apply_tempo=lambda *a: ('REVISION_CONFLICT', 'x'))
        m0, m1 = TempoMap.constant(120), TempoMap.constant(100)
        other = 'c' * 32 + '.wav'
        with self.assertRaises(audio_import.ImportRefused) as ctx:
            job.start_tempo(m0, m1, False, {0: [clip(file=other)]}, {('k',): (other, ((1.0, 5.0, 0.8),))})
        self.assertEqual((ctx.exception.code, job.status()['state']), ('NOT_FOUND', 'idle'))
        self.assertIn('voce', ctx.exception.message)
        job.start_tempo(m0, m1, False, {0: self.clips}, {('k',): (SOURCE, ((0.0, 2.0, 1), (2.0, 5.0, 0.8)))})
        job.thread.join(5)
        self.assertEqual(job.status()['error']['code'], 'REVISION_CONFLICT')
        self.assertEqual(self.pool(), [SOURCE, SOURCE + '.peaks'])

    def test_leftovers_are_removed_at_start(self):
        open(os.path.join(self.tmp, '.fx_abc.wav'), 'wb').close()
        audio_import.remove_leftovers(self.tmp)
        self.assertEqual(self.pool(), [SOURCE, SOURCE + '.peaks'])


if __name__ == '__main__':
    unittest.main()
