"""Caricamento e conversione dei file audio: lame e sox finti."""

import io
import os
import shutil
import tempfile
import unittest
import wave

import helpers  # noqa: F401  (aggiunge matsynth_web a sys.path)
import audio_import


def wav_bytes(seconds=0.5, rate=48000, channels=2, width=2):
    out = io.BytesIO()
    w = wave.open(out, 'wb')
    w.setnchannels(channels)
    w.setsampwidth(width)
    w.setframerate(rate)
    w.writeframes(b'\0' * int(seconds * rate) * channels * width)
    w.close()
    return out.getvalue()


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
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_sniff(self):
        self.assertEqual(audio_import.sniff(wav_bytes()[:12]), 'wav')
        self.assertEqual(audio_import.sniff(b'ID3\x04' + b'\0' * 8), 'mp3')
        self.assertEqual(audio_import.sniff(b'\xff\xfb\x90\x00' + b'\0' * 8), 'mp3')
        for bad in (b'', b'OggS' + b'\0' * 8, b'\x89PNG\r\n\x1a\n0000', b'\xff\xd8\xff\xe0' + b'\0' * 8):
            self.assertIsNone(audio_import.sniff(bad), bad)

    def test_wav_info_and_playable(self):
        path = os.path.join(self.tmp, 'a.wav')
        with open(path, 'wb') as f:
            f.write(wav_bytes(1.0, 44100, 1))
        info = audio_import.wav_info(path)
        self.assertEqual((info['rate'], info['channels'], info['bits'], info['frames']), (44100, 1, 16, 44100))
        self.assertTrue(audio_import.playable(info, 44100))
        self.assertFalse(audio_import.playable(info, 48000))
        self.assertFalse(audio_import.playable(dict(info, bits=24), 44100))
        self.assertIsNone(audio_import.wav_info(os.path.join(self.tmp, 'manca')))

    def test_receive_streams_and_refuses(self):
        path = audio_import.receive(io.BytesIO(b'x' * 200000), 200000, self.tmp)
        self.assertEqual(os.path.getsize(path), 200000)
        os.remove(path)
        for stream, length, code, free in (
                (io.BytesIO(b''), 0, 'BAD_REQUEST', None),
                (io.BytesIO(b''), None, 'BAD_REQUEST', None),
                (io.BytesIO(b''), audio_import.MAX_UPLOAD + 1, 'PAYLOAD_TOO_LARGE', None),
                (io.BytesIO(b'abc'), 10, 'BAD_REQUEST', None),                    # interrotto
                (io.BytesIO(b'abc'), 3, 'DISK_FULL', lambda d: 0)):
            with self.assertRaises(audio_import.ImportRefused) as ctx:
                audio_import.receive(stream, length, self.tmp, free=free)
            self.assertEqual(ctx.exception.code, code)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_copy_local_keeps_the_original(self):
        src_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, src_dir, True)
        src = os.path.join(src_dir, 'brano.wav')
        with open(src, 'wb') as f:
            f.write(wav_bytes())
        path = audio_import.copy_local(src, self.tmp)
        self.assertTrue(os.path.basename(path).startswith('.up_'))
        with open(path, 'rb') as a, open(src, 'rb') as b:
            self.assertEqual(a.read(), b.read())
        os.remove(path)
        with self.assertRaises(audio_import.ImportRefused) as ctx:
            audio_import.copy_local(os.path.join(src_dir, 'manca.wav'), self.tmp)
        self.assertEqual(ctx.exception.code, 'NOT_FOUND')
        self.assertEqual(os.listdir(self.tmp), [])


class ImporterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.commands, self.attached, self.fail = [], [], set()
        self.tools = {'lame': 'lame', 'sox': 'sox'}
        self.decoded_rate = 44100
        self.accept = True

    def spawn(self, cmd, **kwargs):
        self.commands.append(cmd)
        tool = cmd[0]
        if tool in self.fail:
            return _Proc(1)
        rate = int(cmd[cmd.index('-r') + 1]) if tool == 'sox' else self.decoded_rate
        with open(cmd[-1], 'wb') as f:
            f.write(wav_bytes(0.5, rate, 2))
        return _Proc(0)

    def importer(self):
        def attach(*args):
            self.attached.append(args)
            return self.accept

        return audio_import.AudioImporter(lambda: self.tmp, lambda: 48000, attach, spawn=self.spawn,
                                          which=self.tools.get, poll=0.001)

    def run_import(self, data, name='base'):
        path = audio_import.receive(io.BytesIO(data), len(data), self.tmp)
        imp = self.importer()
        imp.start(2, path, name)
        imp.thread.join(5)
        return imp.status()

    def pool(self):
        return sorted(os.listdir(self.tmp))

    def test_ready_wav_is_used_as_it_is(self):
        status = self.run_import(wav_bytes(0.5, 48000, 1))
        self.assertEqual(status['state'], 'done', status)
        self.assertEqual(self.commands, [])
        track, file, source, channels, seconds, beat = self.attached[0]
        self.assertEqual((track, source, channels, seconds, beat), (2, 'base', 1, 0.5, 0.0))
        self.assertEqual(self.pool(), [file])

    def test_wav_at_another_rate_goes_through_sox(self):
        status = self.run_import(wav_bytes(0.5, 44100, 2))
        self.assertEqual(status['state'], 'done', status)
        self.assertEqual([c[0] for c in self.commands], ['sox'])
        self.assertIn('48000', self.commands[0])
        self.assertEqual(len(self.pool()), 1)

    def test_mp3_is_decoded_by_lame_then_resampled_only_if_needed(self):
        self.assertEqual(self.run_import(b'ID3' + b'\0' * 100)['state'], 'done')
        self.assertEqual([c[0] for c in self.commands], ['lame', 'sox'])
        self.commands.clear()
        self.decoded_rate = 48000
        self.assertEqual(self.run_import(b'ID3' + b'\0' * 100)['state'], 'done')
        self.assertEqual([c[0] for c in self.commands], ['lame'])
        self.assertEqual(len(self.pool()), 2)                       # niente file di appoggio rimasti

    def test_failures_leave_nothing(self):
        self.fail = {'sox'}
        status = self.run_import(wav_bytes(0.5, 44100))
        self.assertEqual((status['state'], status['error']['code']), ('error', 'AUDIO_FAILED'))
        self.fail = set()
        self.tools = {'lame': 'lame'}
        self.assertEqual(self.run_import(wav_bytes(0.5, 44100))['error']['code'], 'AUDIO_UNAVAILABLE')
        self.accept = False                                          # traccia tolta mentre si convertiva
        self.assertEqual(self.run_import(wav_bytes(0.5, 48000))['error']['code'], 'NOT_FOUND')
        self.assertEqual(self.pool(), [])

    def test_not_audio_is_refused_at_once(self):
        with self.assertRaises(audio_import.ImportRefused) as ctx:
            self.run_import(b'questo non e\' audio')
        self.assertEqual(ctx.exception.code, 'VALIDATION_FAILED')
        self.assertEqual(self.pool(), [])


if __name__ == '__main__':
    unittest.main()
