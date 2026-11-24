"""mug73_link.py: tempo rimandato a mug73d a ogni cambio e a ogni (ri)connessione; registrazione dello strumento."""
import json
import os
import socket
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))

import mug73_link as ml  # noqa: E402


class FakeSock:
    def __init__(self):
        self.sent, self.closed_by_peer, self.blocking = [], False, True

    def settimeout(self, t):
        self.blocking = True

    def setblocking(self, b):
        self.blocking = b

    def sendall(self, data):
        if self.closed_by_peer:
            raise BrokenPipeError()
        self.sent.append(json.loads(data.decode()))

    def recv(self, n):
        if self.closed_by_peer:
            return b''
        if not self.blocking:
            raise BlockingIOError()
        return b'{"ok":true}\n'

    def close(self):
        pass


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.bpm = 120
        self.socks = []
        self.up = True

        def connect():
            if not self.up:
                raise ConnectionRefusedError()
            s = FakeSock()
            self.socks.append(s)
            return s
        self.link = ml.Mug73Link(lambda: self.bpm, connect=connect)

    def test_tempo_sent_on_connect_and_on_change_only(self):
        self.link.step()
        self.link.step()
        self.bpm = 96
        self.link.step()
        self.assertEqual(self.socks[0].sent, [{'t': 'tempo', 'bpm': 120.0}, {'t': 'tempo', 'bpm': 96.0}])

    def test_resent_after_mug73d_restart(self):
        self.link.step()
        self.socks[0].closed_by_peer = True
        self.link.step()                     # si accorge della chiusura
        self.assertFalse(self.link.connected)
        self.link.step()                     # nuova connessione: tempo di nuovo
        self.assertEqual(len(self.socks), 2)
        self.assertEqual(self.socks[1].sent, [{'t': 'tempo', 'bpm': 120.0}])

    def test_mug73d_down_retries_slowly(self):
        self.up = False
        self.assertEqual(self.link.step(), self.link._retry)
        self.assertFalse(self.link.connected)

    def test_tempo_message_limits(self):
        self.assertEqual(ml.tempo_message(500), {'t': 'tempo', 'bpm': 300.0})
        self.assertIsNone(ml.tempo_message(float('nan')))
        self.assertIsNone(ml.tempo_message(True))


class FakeRouter:
    def __init__(self, aliases):
        self.devs = [{'alias': a} for a in aliases]
        self.calls = []

    def devices_list(self):
        return self.devs

    def set_device(self, alias, body):
        self.calls.append((alias, body))


class DeviceTest(unittest.TestCase):
    def test_registered_once_and_user_choice_kept(self):
        r = FakeRouter(['keyboard-main'])
        self.assertTrue(ml.ensure_device(r))
        self.assertEqual(r.calls[0][0], 'mug73')
        self.assertEqual(r.calls[0][1]['output'], {'descriptor': {'client': 'Mug-73', 'port': 'Mug-73'}})
        r = FakeRouter(['mug73'])
        self.assertFalse(ml.ensure_device(r))
        self.assertEqual(r.calls, [])


if __name__ == '__main__':
    unittest.main()


class LineSock:
    """mug73d finto: una risposta per riga ricevuta; `die` chiude dopo il primo invio."""
    def __init__(self, die=False):
        self.out, self.die, self.got = b'', die, []

    def sendall(self, data):
        if self.die:
            raise BrokenPipeError()
        for line in data.decode().splitlines():
            m = json.loads(line)
            self.got.append(m)
            self.out += (json.dumps({'t': 'state', 'values': {'cutoff': 0.2}}) if m['t'] == 'get' else '{"ok":true}').encode() + b'\n'

    def recv(self, n):
        d, self.out = self.out[:n], self.out[n:]
        return d

    def close(self):
        pass


class PanelConnTest(unittest.TestCase):
    def test_replies_in_order_and_reconnect_once(self):
        socks = [LineSock(die=True), LineSock()]
        c = ml.PanelConn(connect=lambda: socks.pop(0))
        r = c.request([{'t': 'p', 'v': {'cutoff': 0.2}}, {'t': 'get'}])
        self.assertEqual(r[0], {'ok': True})
        self.assertEqual(r[1]['values'], {'cutoff': 0.2})

    def test_unreachable(self):
        def refuse():
            raise ConnectionRefusedError()
        self.assertRaises(OSError, ml.PanelConn(connect=refuse).request, [{'t': 'get'}])


class OutGainTest(unittest.TestCase):
    def test_trim_times_master_and_level(self):
        self.assertAlmostEqual(ml.out_gain(1.0), 10 ** (ml.TRIM_DB / 20), places=4)
        self.assertAlmostEqual(ml.out_gain(0.5) / ml.out_gain(1.0), 0.5, places=3)          # il Master muove Mug-73
        self.assertAlmostEqual(ml.out_gain(1.0, 6) / ml.out_gain(1.0), 10 ** (6 / 20), places=2)
        self.assertEqual(ml.out_gain('x'), ml.out_gain(1.0))
        self.assertLessEqual(ml.out_gain(100, 12), 4.0)
        self.assertEqual(ml.out_gain(1.0, 99), ml.out_gain(1.0, 12))

    def test_link_sends_out_gain_when_it_changes(self):
        out = [0.3]
        sock = FakeSock()
        link = ml.Mug73Link(lambda: 120, connect=lambda: sock, get_out=lambda: out[0])
        link.step()
        link.step()
        out[0] = 0.1
        link.step()
        self.assertEqual([m for m in sock.sent if m['t'] == 'out'], [{'t': 'out', 'gain': 0.3}, {'t': 'out', 'gain': 0.1}])


class BeatSyncTest(unittest.TestCase):
    def test_beat_sent_at_start_then_every_few_seconds_and_reset_when_stopped(self):
        pos, now = [None], [100.0]
        sock = FakeSock()
        link = ml.Mug73Link(lambda: 120, connect=lambda: sock, get_beat=lambda: pos[0], clock=lambda: now[0])
        beats = lambda: [m['pos'] for m in sock.sent if m['t'] == 'beat']
        link.step()
        self.assertEqual(beats(), [])                       # fermo: niente
        pos[0] = 0.25
        link.step()
        self.assertEqual(beats(), [0.25])                   # partito: subito
        now[0] += 3; pos[0] = 6.25
        link.step()
        self.assertEqual(beats(), [0.25])                   # entro 8 s: nessun ripasso
        now[0] += ml.Mug73Link.BEAT_RESYNC_S; pos[0] = 22.25
        link.step()
        self.assertEqual(beats(), [0.25, 22.25])
        pos[0] = None
        link.step()
        pos[0] = 0.0
        link.step()                                         # ripartito: subito, anche se < 8 s
        self.assertEqual(beats(), [0.25, 22.25, 0.0])
        self.assertEqual([m.get('start') for m in sock.sent if m['t'] == 'beat'], [True, None, True])   # il ripasso no

    def test_calibration_is_eight_db(self):
        self.assertEqual(ml.TRIM_DB, -8.0)


class KickTest(unittest.TestCase):
    def test_kick_forces_the_beat_again_and_wakes_the_loop(self):
        pos, now = [1.0], [0.0]
        sock = FakeSock()
        link = ml.Mug73Link(lambda: 120, connect=lambda: sock, get_beat=lambda: pos[0], clock=lambda: now[0])
        link.step()
        pos[0] = 0.0                       # salto del trasporto entro gli 8 s
        link.kick(resync_beat=True)
        self.assertTrue(link._wake.is_set())
        link.step()
        self.assertEqual([m['pos'] for m in sock.sent if m['t'] == 'beat'], [1.0, 0.0])
        self.assertEqual([m.get('start') for m in sock.sent if m['t'] == 'beat'], [True, True])
