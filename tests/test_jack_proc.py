"""jack_proc: il client JACK nel processo di servizio, con un finto Jack (nessun server necessario)."""

import os
import sys
import textwrap
import unittest
from unittest import mock

WEB = os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web')
sys.path.insert(0, WEB)

import jack_proc
import jack_routes

FAKE = textwrap.dedent('''
    import os, sys, time
    sys.path.insert(0, sys.argv[1])
    import jack_proc, jack_routes

    class Fake:
        def __enter__(self):
            if os.environ.get('FAKE_JACK') == 'down':
                raise jack_routes.JackUnavailable('JACK non attivo')
            print('rumore di libjack', flush=True)     # non deve sporcare il protocollo
            return self
        def __exit__(self, *exc):
            return False
        def fx_ports(self):
            return {'matfx:alive'}
        def source_ports(self, client):
            return (client + ':left', client + ':right')
        def rate(self):
            return os.getpid()
        def outputs(self):
            time.sleep(60)                              # come un libjack bloccato

    jack_proc.serve(Fake)
''')


class RemoteJackTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(jack_proc, 'COMMAND', [sys.executable, '-c', FAKE, WEB])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(jack_proc._helper.kill)
        jack_proc._helper.kill()

    def test_calls_keep_their_types_and_reuse_the_process(self):
        with jack_proc.RemoteJack() as j:
            self.assertEqual(j.fx_ports(), {'matfx:alive'})
            self.assertEqual(list(j.source_ports('DX7')), ['DX7:left', 'DX7:right'])
            first = j.rate()
            with jack_proc.RemoteJack() as inner:
                self.assertEqual(inner.rate(), first)
            self.assertEqual(j.rate(), first)
        with jack_proc.RemoteJack() as j:
            self.assertEqual(j.rate(), first)

    def test_a_stuck_client_is_killed_and_the_next_one_works(self):
        with mock.patch.object(jack_proc, 'TIMEOUT_S', 1.0):
            with self.assertRaises(jack_routes.JackUnavailable):
                with jack_proc.RemoteJack() as j:
                    first = j.rate()
                    j.outputs()
        with jack_proc.RemoteJack() as j:
            self.assertNotEqual(j.rate(), first)

    def test_server_refusing_the_client_discards_the_process(self):
        with mock.patch.dict(os.environ, {'FAKE_JACK': 'down'}):
            self.assertFalse(jack_routes.status(jack_factory=jack_proc.RemoteJack)['running'])
        self.assertIsNone(jack_proc._helper.proc)
        with jack_proc.RemoteJack() as j:
            self.assertTrue(j.fx_ports())


if __name__ == '__main__':
    unittest.main()
