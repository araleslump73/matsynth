"""master_link.py: valori dello stadio Master, messaggi per matfx e lettura dei livelli."""
import socket
import threading
import unittest

import helpers  # noqa: F401  (mette home/matteo/matsynth_web in sys.path)

import fx_link  # noqa: E402
import master_link as ml  # noqa: E402


class ViewTest(unittest.TestCase):
    def test_defaults_and_bad_values(self):
        self.assertEqual(ml.view({}), {'on': False, 'db': 0.0, 'limit': True})
        self.assertEqual(ml.view({'master': {'on': 1, 'db': 'x', 'limit': None}}), ml.DEFAULT)
        self.assertEqual(ml.view({'master': {'on': True, 'db': 99, 'limit': False}}), {'on': True, 'db': ml.DB_MAX, 'limit': False})
        self.assertEqual(ml.view({'master': {'db': -1000}})['db'], ml.DB_MIN)
        self.assertEqual(ml.view(None), ml.DEFAULT)

    def test_update(self):
        cur = dict(ml.DEFAULT)
        new, bad = ml.update(cur, {'on': True, 'db': 4.26, 'save': False})
        self.assertIsNone(bad)
        self.assertEqual(new, {'on': True, 'db': 4.3, 'limit': True})
        self.assertEqual(cur, ml.DEFAULT)                                   # l'originale non cambia
        for body in ({}, {'save': True}, {'on': 'si'}, {'db': True}, {'db': float('nan')}, {'gain': 1}, [], {'save': 1, 'on': True}):
            self.assertIsNone(ml.update(cur, body)[0], body)


class MessageTest(unittest.TestCase):
    def test_graph_line_only_when_on(self):
        self.assertIsNone(ml.graph_line(ml.DEFAULT))
        self.assertEqual(ml.graph_line({'on': True, 'db': -3.5, 'limit': False}), 'M 1 -3.5 0')
        self.assertEqual(ml.level_message({'db': 6.0, 'limit': True}), b'm 6 1\n')

    def test_graph_message_without_master_is_unchanged(self):
        fx = [fx_link.make('eq1', 'eq', sources=['fluidsynth'])]
        self.assertEqual(fx_link.graph_message(fx), b'G\nS eq1 eq insert 1 -\n')
        self.assertEqual(fx_link.graph_message(fx, master={'on': True, 'db': 2, 'limit': True}),
                         b'G\nS eq1 eq insert 1 ^\nM 1 2 1\n')
        self.assertEqual(fx_link.expected_ports([], {'on': True}), set(ml.IN_PORTS + ml.OUT_PORTS))

    def test_dest(self):
        self.assertEqual(ml.dest(1, True), 'matfx:master_in_L')
        self.assertEqual(ml.dest(2, True), 'matfx:master_in_R')
        self.assertEqual(ml.dest(3, True), 'system:playback_3')
        self.assertEqual(ml.dest(1, False), 'system:playback_1')

    def test_parse_reply(self):
        r = ml.parse_reply(b'm 1 0.50000 1.00000 0.70795\n')
        self.assertEqual(r, {'on': True, 'peak': [-6.0, 0.0], 'gr': -3.0})
        self.assertEqual(ml.parse_reply(b'm 0 0 0 1\n'), {'on': False, 'peak': [ml.FLOOR_DB, ml.FLOOR_DB], 'gr': 0.0})
        for bad in (b'', b'x 1 2 3 4', b'm 1 a b c', b'm 1 2'):
            self.assertIsNone(ml.parse_reply(bad), bad)


class QueryTest(unittest.TestCase):
    def test_query_round_trip_and_silence(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        srv.bind(('127.0.0.1', 0))
        port = srv.getsockname()[1]

        def answer():
            data, addr = srv.recvfrom(64)
            if data == b'q\n':
                srv.sendto(b'm 1 0.25 0.5 1.0\n', addr)
        t = threading.Thread(target=answer)
        t.start()
        try:
            r = ml.query(port=port, timeout=1.0)
        finally:
            t.join()
            srv.close()
        self.assertEqual(r, {'on': True, 'peak': [-12.0, -6.0], 'gr': 0.0})
        # nessuno risponde: None in fretta
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(('127.0.0.1', 0))
        dead = s.getsockname()[1]
        s.close()
        self.assertIsNone(ml.query(port=dead, timeout=0.05))


if __name__ == '__main__':
    unittest.main()
