"""Motori a richiesta (engines.py): partenza con la prima traccia, fermata dopo l'attesa, guasti."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

from helpers import import_app, redirect_app_paths     # mette matsynth_web in sys.path

import amsynth_params
import engines
import midi_router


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

    def test_known_pid_is_checked_without_scanning_proc(self):
        scans = []
        w = self.w
        hub = w.hub(('dx7',), pid_ok=lambda pid, name: w.alive.get(pid) == name)
        real = hub._pids
        hub._pids = lambda name: scans.append(name) or real(name)
        w.wanted = {'dx7'}
        hub.tick()                                               # avvio
        hub.tick()                                               # primo controllo: il pid non e' noto -> scansione
        n = len(scans)
        for _ in range(5):
            hub.tick()
        self.assertEqual(len(scans), n)                          # poi basta il pid noto
        self.assertEqual(hub.phase('dx7'), 'ready')
        w.alive.clear()                                          # morto: se ne accorge e riprova
        hub.tick()
        self.assertEqual(hub.phase('dx7'), 'failed')
        self.assertGreater(len(scans), n)                        # la scansione completa solo alla morte

    def test_reused_pid_of_another_program_is_not_the_engine(self):
        w = self.w
        hub = w.hub(('dx7',), pid_ok=lambda pid, name: w.alive.get(pid) == name)
        w.wanted = {'dx7'}
        hub.tick()
        hub.tick()
        (pid,) = w.alive
        w.alive[pid] = 'altro'                                   # stesso pid, un altro programma
        hub.tick()
        self.assertEqual(hub.phase('dx7'), 'failed')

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

    def test_matdrum_command_picks_the_saved_kit(self):
        argv, log, wait = engines.commands('matdrum', {'matdrum_settings': {'kit': 3}})[0]
        self.assertEqual((argv[0], log), ('/home/matteo/matdrum/matdrumd', '/tmp/matdrumd.log'))
        self.assertEqual(argv[argv.index('--program') + 1], '3')
        self.assertEqual(argv[argv.index('--client') + 1], 'Matdrum')
        self.assertEqual(argv[argv.index('--kits') + 1], engines.MATDRUM_KITS)
        self.assertEqual(argv[-2:], ['--jack-connect', 'system:playback_1,system:playback_2'])
        self.assertEqual(engines.commands('matdrum', {})[0][0][argv.index('--program') + 1], '0')
        self.assertEqual(engines.PROCESSES['matdrum'], ('matdrumd',))

    def test_amsynth_command_writes_its_files_and_runs_headless(self):
        with tempfile.TemporaryDirectory() as d:
            argv = engines._amsynth_argv(d)
            self.assertEqual(argv[:2], ['env', 'HOME=' + d])
            self.assertIn('-x', argv)                                     # senza interfaccia grafica
            self.assertEqual(argv[argv.index('-n') + 1], 'Amsynth')       # nome del client JACK e ALSA
            self.assertIn('--jack_autoconnect=false', argv)               # i collegamenti li fa jack_routes
            with open(d + '/.config/amsynth/controllers', encoding='utf-8') as f:
                self.assertEqual(f.read(), amsynth_params.controllers_file())
            with open(argv[argv.index('-b') + 1], encoding='utf-8') as f:
                self.assertTrue(f.read().startswith('amSynth\n<preset>'))
            self.assertEqual(engines.commands('amsynth', {})[0][1], '/tmp/amsynth.log')
        organ = engines.commands('organ', {})
        self.assertEqual(organ[0][0], ['a2jmidid', '-e'])
        self.assertGreater(organ[0][2], 0)


class RouterStatusTest(unittest.TestCase):
    def test_engine_status_hides_the_port(self):
        router = midi_router.MidiRouter.__new__(midi_router.MidiRouter)
        router._cfg_lock = mock.MagicMock()
        router._devices = {'organ': {'input': None, 'output': {}}}
        router._status = {('organ', 'output'): 'available'}
        router._engine_status = None
        self.assertEqual(router.port_status('organ', 'output'), 'available')
        router._engine_status = {'organ': 'loading'}.get
        self.assertEqual(router.port_status('organ', 'output'), 'loading')


class AppGlueTest(unittest.TestCase):
    """Cosa fa app.py attorno a un motore: quali vuole, cosa gli manda quando parte, cosa salva quando si ferma."""

    def setUp(self):
        self.a = import_app()
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        redirect_app_paths(self.a, tmp)
        self.sent, self.cc = [], []
        for target, name, fn in ((self.a.router, 'apply_part', self._record_part),
                                 (self.a.router, 'send_device', lambda alias, msg: self.cc.append(alias) or True),
                                 (self.a.jack_routes, 'apply', lambda routes, **kw: self.sent.append('routes')),
                                 (self.a.router, 'get_parts', self._parts)):
            p = mock.patch.object(target, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def _record_part(self, part, send='diff', **kw):
        self.sent.append(('part', part['part_id'], send))

    def _parts(self):
        parts = [midi_router.default_part(t) for t in range(16)]
        for t, alias in ((2, 'dx7'), (5, 'cguitar'), (6, 'amsynth')):
            parts[t]['destination'] = {'kind': 'external', 'device_alias': alias, 'channel': 0}
        return parts

    def test_wanted_follows_the_active_tracks(self):
        with mock.patch.object(self.a.daw, 'active_tracks', lambda: [0, 2]):
            self.assertEqual(self.a._engines_wanted(), {'amsynth', 'cguitar', 'dx7'})

    def test_ready_connects_then_sends_parts_and_controls(self):
        for key in ('epiano', 'solina', 'mellotron', 'dx7', 'matdrum', 'amsynth', 'cguitar'):
            self.sent.clear()
            self.cc.clear()
            self.a._engine_ready(key)
            self.assertEqual(self.sent[0], 'routes', key)
            self.assertIn(key, self.cc)
        self.assertEqual(self.sent[1:], [('part', 5, 'all')])
        self.a._engine_changed('dx7', 'ready')
        self.a._engine_before_stop('dx7')

    def test_mug73_knobs_survive_a_stop(self):
        block = {'values': {'vol': 0.5}, 'name': 'x', 'level_db': 0}
        hub = engines.EngineHub(('mug73',), lambda: (), None, None, None)
        sent = []
        with mock.patch.object(self.a, 'engine_hub', hub), mock.patch.object(self.a, 'mug73', object()), \
                mock.patch.object(self.a.mug73_panel, 'request', lambda msgs: sent.append(msgs) or [{'ok': True}]):
            self.assertIsNone(self.a._apply_mug73(block, []))             # spento: messo da parte, nessun avviso
            self.assertEqual(sent, [])
            self.assertEqual(self.a._mug73_capture()[0], block)           # e un salvataggio non lo perde


if __name__ == '__main__':
    unittest.main()
