"""Carico del Pi (sys_load.py) e suo passaggio sul giro dei misuratori (app.py, 'meters' con 'sys')."""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import helpers
import sys_load

STAT_A = """cpu  100 0 100 800 0 0 0 0 0 0
cpu0 50 0 50 400 0 0 0 0 0 0
cpu1 50 0 50 400 0 0 0 0 0 0
intr 1 2 3
"""
STAT_B = """cpu  200 0 200 1000 0 0 0 0 0 0
cpu0 150 0 100 450 0 0 0 0 0 0
cpu1 50 0 100 550 0 0 0 0 0 0
intr 1 2 3
"""
MEM = "MemTotal:        4000000 kB\nMemFree:          100000 kB\nMemAvailable:    3000000 kB\n"


class SysLoadTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='matsynth_sys_')
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.temp = os.path.join(self.dir, 'temp')

    def _write(self, name, text):
        with open(os.path.join(self.dir, name), 'w') as f:
            f.write(text)

    def test_cpu_is_a_difference_mem_excludes_cache_temp_in_celsius(self):
        self._write('stat', STAT_A)
        self._write('meminfo', MEM)
        self._write('temp', '52345\n')
        r = sys_load.SysLoad(proc=self.dir, thermal=self.temp)
        first = r.read()
        self.assertIsNone(first['cpu'])                               # una lettura sola: niente differenza
        self.assertEqual((first['mem'], first['mem_mb'], first['mem_total_mb'], first['temp']), (25.0, 977, 3906, 52.3))
        self._write('stat', STAT_B)
        second = r.read()
        self.assertEqual(second['cpu'], 50.0)                         # 200 occupati su 400
        self.assertEqual(second['cores'], [75.0, 25.0])

    def test_missing_files_give_none(self):
        r = sys_load.SysLoad(proc=os.path.join(self.dir, 'manca'), thermal=self.temp)
        self.assertEqual(r.read(), {'cpu': None, 'cores': None, 'mem': None, 'mem_mb': None, 'mem_total_mb': None, 'temp': None})
        self.assertEqual(r.read()['cpu'], None)

    def test_normalize(self):
        self.assertEqual(sys_load.normalize(None), {'on': True, 'every': 2})
        self.assertEqual(sys_load.normalize({'on': False, 'every': 5}), {'on': False, 'every': 5})
        self.assertEqual(sys_load.normalize({'on': 'no', 'every': 3}), {'on': True, 'every': 2})
        self.assertEqual(sys_load.normalize({'every': True}), {'on': True, 'every': 2})


class SysPushTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_sysapp_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.client = self.app.app.test_client()
        self.app._sys_cfg = {'on': True, 'every': 1}
        self.app._sys_next = 0.0
        self.addCleanup(setattr, self.app, '_sys_cfg', {'on': True, 'every': 2})
        self.reads = []
        fake = {'cpu': 12.0, 'cores': [10.0, 14.0], 'mem': 40.0, 'mem_mb': 1600, 'mem_total_mb': 4000, 'temp': 50.0}
        for target, name, repl in (
                (self.app._sys_reader, 'read', lambda: self.reads.append(1) or dict(fake)),
                (self.app.fx_link, 'query_load', lambda **k: (33.3, 4)),
                (self.app, 'METER_S', 0.02), (self.app, 'METER_TTL', 0.3)):
            p = mock.patch.object(target, name, repl)
            p.start()
            self.addCleanup(p.stop)

    def _sys_msgs(self, sio):
        return [m['args'][0]['sys'] for m in sio.get_received() if m['name'] == 'meters' and 'sys' in m['args'][0]]

    def test_sys_is_pushed_at_its_own_pace_and_stops_with_the_subscription(self):
        sio = self.app.socketio.test_client(self.app.app)
        sio.get_received()
        sio.emit('meters_sub', {'ids': ['sys']})
        time.sleep(0.2)
        got = self._sys_msgs(sio)
        self.assertEqual(len(got), 1)                                 # ogni 1 s, non a ogni giro da 20 ms
        self.assertEqual((got[0]['dsp'], got[0]['xruns'], got[0]['cpu']), (33.3, 4, 12.0))
        time.sleep(1.3)                                               # scaduta (il thread dorme fino a 1 s): si ferma
        self.assertEqual((self.app._meter_subs, self.app._meter_task), ({}, None))

    def test_off_sends_nothing_and_reads_nothing(self):
        r = self.client.post('/api/sys_monitor', json={'on': False}).get_json()
        self.assertEqual((r['on'], r['every']), (False, 1))
        sio = self.app.socketio.test_client(self.app.app)
        sio.get_received()
        sio.emit('meters_sub', {'ids': ['sys']})
        time.sleep(0.15)
        self.assertEqual(sio.get_received(), [])
        self.assertEqual((self.reads, self.app._meter_subs), ([], {}))
        self.assertEqual(self.client.get('/api/sys_monitor').get_json()['on'], False)

    def test_settings_validation_and_broadcast(self):
        sio = self.app.socketio.test_client(self.app.app)
        sio.get_received()
        self.assertEqual(self.client.post('/api/sys_monitor', json={'every': 3}).status_code, 400)
        self.assertEqual(self.client.post('/api/sys_monitor', json={'on': 1}).status_code, 400)
        self.assertEqual(self.client.post('/api/sys_monitor', json={'every': 5}).get_json()['every'], 5)
        cfg = [m['args'][0] for m in sio.get_received() if m['name'] == 'sys_monitor']
        self.assertEqual(cfg, [{'on': True, 'every': 5}])


if __name__ == '__main__':
    unittest.main()
