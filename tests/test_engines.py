"""Motori a richiesta (engines.py): partenza con la prima traccia, fermata dopo l'attesa, guasti."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

from helpers import make_router      # noqa: F401  (mette matsynth_web in sys.path)

import engines


class _Child:
    def __init__(self, world, comm):
        self.world, self.comm, self.pid = world, comm, len(world.spawned) + 100

    def poll(self):
        return None if self.pid in self.world.alive else 0


class _World:
    """Processi, orologio e traccia finti."""

    def __init__(self):
        self.t, self.wanted, self.alive, self.spawned, self.log = 0.0, set(), {}, [], []
        self.ports = True
        self.ready_error = None
        self.tmp = tempfile.mkdtemp()

    def popen(self, argv, **kw):
        child = _Child(self, os.path.basename(argv[0]))
        self.spawned.append(argv)
        self.alive[child.pid] = child.comm
        return child

    def commands(self, key):
        return [([name], os.path.join(self.tmp, name), 0) for name in reversed(engines.PROCESSES[key])]

    def on_ready(self, key):
        if self.ready_error:
            raise RuntimeError(self.ready_error)
        self.log.append(('ready', key))

    def hub(self, keys, **kw):
        def sleep(s):
            self.t += s
        return engines.EngineHub(
            keys, lambda: self.wanted, self.commands, lambda key: self.ports, self.on_ready,
            before_stop=lambda key: self.log.append(('before_stop', key, len(self.alive))),
            on_change=lambda key, phase: self.log.append((phase, key)),
            popen=self.popen, pids=lambda name: [p for p, c in self.alive.items() if c == name],
            kill=lambda pid, sig: self.alive.pop(pid, None), now=lambda: self.t, sleep=sleep, **kw)


class HubTest(unittest.TestCase):
    def setUp(self):
        self.w = _World()
        self.addCleanup(shutil.rmtree, self.w.tmp, True)
        self.hub = self.w.hub(('dx7', 'organ'))

    def test_nothing_starts_without_a_track(self):
        self.hub.tick()
        self.assertEqual(self.w.spawned, [])
        self.assertEqual(self.hub.status('dx7'), 'loading')     # si puo' scegliere: parte quando serve
        self.assertIsNone(self.hub.status('keyboard-main'))     # non e' un motore
        self.assertTrue(self.hub.is_ready('epiano'))            # non gestito: comportamento di prima

    def test_starts_once_and_only_what_is_wanted(self):
        self.w.wanted = {'dx7', 'tastiera'}
        self.hub.tick()
        self.hub.tick()
        self.assertEqual(self.w.spawned, [['dx7d']])
        self.assertEqual(self.w.log, [('loading', 'dx7'), ('ready', 'dx7'), ('ready', 'dx7')])
        self.assertIsNone(self.hub.status('dx7'))
        self.assertEqual(self.hub.status('organ'), 'loading')

    def test_stops_only_after_the_linger(self):
        self.w.wanted = {'organ'}
        self.hub.tick()
        self.assertEqual(sorted(self.w.alive.values()), ['a2jmidid', 'setBfree'])
        self.w.wanted = set()
        self.w.t += engines.LINGER_S - 1
        self.hub.tick()
        self.assertEqual(len(self.w.alive), 2)
        self.w.wanted = {'organ'}                                # ripensamento: il conto riparte
        self.hub.tick()
        self.w.wanted = set()
        self.w.t += engines.LINGER_S - 1
        self.hub.tick()
        self.assertEqual(len(self.w.alive), 2)
        self.w.t += 2
        self.hub.tick()
        self.assertEqual(self.w.alive, {})
        self.assertIn(('before_stop', 'organ', 2), self.w.log)   # lo stato si legge a motore ancora acceso
        self.assertEqual(self.w.log[-1], ('stopped', 'organ'))
        self.assertEqual(len(self.w.spawned), 2)

    def test_failed_start_is_retried_later(self):
        self.w.wanted, self.w.ports = {'dx7'}, False
        self.hub.tick()
        self.assertEqual((self.hub.phase('dx7'), self.hub.status('dx7'), self.w.alive), ('failed', 'offline', {}))
        self.hub.tick()
        self.assertEqual(len(self.w.spawned), 1)
        self.w.t += engines.RETRY_START_S
        self.w.ports = True
        self.hub.tick()
        self.assertEqual((self.hub.phase('dx7'), len(self.w.spawned)), ('ready', 2))

    def test_failure_while_configuring_stops_the_engine(self):
        self.w.wanted, self.w.ready_error = {'dx7'}, 'niente MIDI'
        self.hub.tick()
        self.assertEqual((self.hub.phase('dx7'), self.w.alive), ('failed', {}))

    def test_crashed_engine_restarts(self):
        self.w.wanted = {'dx7'}
        self.hub.tick()
        self.w.alive.clear()
        self.hub.tick()
        self.assertEqual(self.hub.status('dx7'), 'offline')
        self.w.t += engines.RETRY_CRASH_S
        self.hub.tick()
        self.assertEqual((self.hub.phase('dx7'), len(self.w.spawned)), ('ready', 2))

    def test_busy_engine_is_left_alone(self):
        busy = [False]
        hub = self.w.hub(('organ',), busy=lambda key: busy[0])
        self.w.wanted = {'organ'}
        hub.tick()
        busy[0] = True
        self.w.alive.clear()                                     # riavvio dell'organo in corso
        hub.tick()
        self.assertEqual((hub.phase('organ'), len(self.w.spawned)), ('ready', 2))

    def test_leftover_process_is_killed_before_starting(self):
        self.w.alive[1] = 'dx7d'
        self.w.wanted = {'dx7'}
        self.hub.tick()
        self.assertEqual(list(self.w.alive.values()), ['dx7d'])
        self.assertNotIn(1, self.w.alive)


class SetupTest(unittest.TestCase):
    def test_installed_needs_jack_and_binary(self):
        have = lambda name: '/usr/bin/' + name
        only_dx7 = lambda path: path.endswith('dx7d')
        self.assertEqual(engines.installed(True, have, only_dx7), {'dx7', 'organ'})
        self.assertEqual(engines.installed(False, have, only_dx7), frozenset())
        self.assertEqual(engines.installed(True, lambda name: None, only_dx7), frozenset())

    def test_commands(self):
        argv = engines.commands('mug73', {'mug73_outputs': '3,4'})[0][0]
        self.assertIn('system:playback_3,system:playback_4', argv)
        self.assertEqual(engines.commands('cguitar', {})[0][0][1:3], ['--model', 'classical'])
        organ = engines.commands('organ', {})
        self.assertEqual(organ[0][0], ['a2jmidid', '-e'])
        self.assertGreater(organ[0][2], 0)


class RouterStatusTest(unittest.TestCase):
    def test_engine_status_hides_the_port(self):
        import midi_router
        router = midi_router.MidiRouter.__new__(midi_router.MidiRouter)
        router._cfg_lock = mock.MagicMock()
        router._devices = {'organ': {'input': None, 'output': {}}}
        router._status = {('organ', 'output'): 'available'}
        router._engine_status = None
        self.assertEqual(router.port_status('organ', 'output'), 'available')
        router._engine_status = {'organ': 'loading'}.get
        self.assertEqual(router.port_status('organ', 'output'), 'loading')


if __name__ == '__main__':
    unittest.main()
