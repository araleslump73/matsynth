"""Ascolta sul PC (listen_stream.py): matlisten finto (uno script vero), nessun JACK.
La cosa che conta: il client gira solo finche' qualcuno legge il flusso."""

import os
import shutil
import stat
import subprocess
import tempfile
import unittest

import helpers  # noqa: F401  (mette home/matteo/matsynth_web in sys.path)

import listen_stream  # noqa: E402

FAKE = """#!/bin/sh
echo "$@" > "$(dirname "$0")/args"
printf 'MLPC\\200\\273\\000\\000'
exec cat /dev/zero
"""


class ListenerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.binary = os.path.join(self.tmp, 'matlisten')
        self._write(FAKE)
        self.spawned = []

        def spawn(*a, **k):
            p = subprocess.Popen(*a, **k)
            self.spawned.append(p)
            return p
        self.lst = listen_stream.Listener(self.binary, spawn=spawn)

    def tearDown(self):
        self.lst.stop()
        for p in self.spawned:
            if p.poll() is None:
                p.kill()
                p.wait()
        shutil.rmtree(self.tmp)

    def _write(self, text):
        with open(self.binary, 'w') as f:
            f.write(text)
        os.chmod(self.binary, os.stat(self.binary).st_mode | stat.S_IEXEC)

    def _args(self):
        with open(os.path.join(self.tmp, 'args')) as f:
            return f.read().split()

    def test_stream_then_close_stops_the_client(self):
        mime, body = self.lst.open('pcm')
        self.assertEqual(mime, 'application/octet-stream')
        first = next(body)
        self.assertTrue(first.startswith(b'MLPC'))
        self.assertTrue(next(body))
        st = self.lst.status()
        self.assertTrue(st['active'])
        self.assertEqual(st['format'], 'pcm')
        body.close()                                         # il browser se ne va
        self.assertIsNotNone(self.spawned[0].poll())
        self.assertFalse(self.lst.status()['active'])

    def test_opus_passes_bitrate_clamped(self):
        mime, body = self.lst.open('opus', '9999')
        next(body)
        self.assertEqual(mime, 'audio/ogg')
        self.assertEqual(self._args(), ['--format', 'opus', '--kbps', str(listen_stream.KBPS_MAX)])
        self.assertEqual(self.lst.status()['kbps'], listen_stream.KBPS_MAX)
        body.close()

    def test_new_listener_replaces_the_old(self):
        _, a = self.lst.open('pcm')
        next(a)
        _, b = self.lst.open('pcm')
        next(b)
        self.assertIsNotNone(self.spawned[0].poll())         # mai due client JACK insieme
        self.assertIsNone(self.spawned[1].poll())
        a.close()                                            # chiudere il vecchio non ferma il nuovo
        self.assertIsNone(self.spawned[1].poll())
        self.assertTrue(self.lst.status()['active'])
        b.close()
        self.assertIsNotNone(self.spawned[1].poll())

    def test_stop_ends_the_stream(self):
        _, body = self.lst.open('pcm')
        next(body)
        self.lst.stop()
        self.assertIsNotNone(self.spawned[0].poll())
        with self.assertRaises((StopIteration, OSError, ValueError)):
            for _ in range(1000):
                next(body)

    def test_client_that_does_not_start(self):
        self._write('#!/bin/sh\necho "JACK non raggiungibile" >&2\nexit 1\n')
        with self.assertRaises(listen_stream.ListenError) as cm:
            self.lst.open('pcm')
        self.assertEqual(cm.exception.code, 'AUDIO_UNAVAILABLE')
        self.assertFalse(self.lst.status()['active'])

    def test_refusals(self):
        with self.assertRaises(listen_stream.ListenError):
            self.lst.open('mp3')
        self.assertFalse(self.spawned)
        nojack = listen_stream.Listener(self.binary, jack_ok=lambda: False)
        with self.assertRaises(listen_stream.ListenError):
            nojack.open('pcm')
        missing = listen_stream.Listener(os.path.join(self.tmp, 'nope'))
        self.assertFalse(missing.status()['available'])
        with self.assertRaises(listen_stream.ListenError):
            missing.open('pcm')

    def test_parse_kbps(self):
        self.assertEqual(listen_stream.parse_kbps(None), listen_stream.KBPS_DEFAULT)
        self.assertEqual(listen_stream.parse_kbps('x'), listen_stream.KBPS_DEFAULT)
        self.assertEqual(listen_stream.parse_kbps('1'), listen_stream.KBPS_MIN)
        self.assertEqual(listen_stream.parse_kbps('64'), 64)


if __name__ == '__main__':
    unittest.main()
