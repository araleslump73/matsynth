"""Rete da Impostazioni: net_config (nmcli e aiutante root finti) e route /api/net/*."""

import subprocess
import unittest
from unittest import mock

import helpers  # noqa: F401  (aggiunge matsynth_web a sys.path)
import net_config


def _done(stdout='', code=0, stderr=''):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class ParsingTests(unittest.TestCase):

    def test_split_terse_unescapes(self):
        self.assertEqual(net_config.split_terse(r'Casa\:2:802-11-wireless'), ['Casa:2', '802-11-wireless'])
        self.assertEqual(net_config.split_terse(r'a\\b:'), ['a\\b', ''])

    def test_validation(self):
        self.assertIsNone(net_config.password_error('12345678'))
        for bad in ('short', 'x' * 64, 'passwòrd1', 'abc\ndefgh', None):
            self.assertIsNotNone(net_config.password_error(bad), repr(bad))
        self.assertIsNone(net_config.ssid_error('Casa mia'))
        for bad in ('', 'x' * 33, 'a\nb', net_config.HOTSPOT_PROFILE, None):
            self.assertIsNotNone(net_config.ssid_error(bad), repr(bad))

    def test_status(self):
        def run(argv, **kw):
            joined = ' '.join(argv)
            if joined.endswith('connection show --active'):
                return _done('Profilo_Palco:802-11-wireless\n')
            if joined.endswith('NAME,TYPE connection show'):
                return _done('Casa:802-11-wireless\nProfilo_Palco:802-11-wireless\nWired:802-3-ethernet\n')
            if '802-11-wireless.ssid' in joined:
                return _done('MatSynth\n')
            return _done('\n')
        with mock.patch.object(net_config, '_run', run), mock.patch.object(net_config, 'available', lambda: True):
            st = net_config.status()
        self.assertEqual(st['active'], {'mode': 'hotspot', 'name': 'Profilo_Palco'})
        self.assertEqual(st['saved'], ['Casa'])
        self.assertEqual(st['hotspot'], {'exists': True, 'ssid': 'MatSynth', 'address': '10.42.0.1'})

    def test_scan_dedupes_sorts_and_hides_own_hotspot(self):
        out = ' :Casa:40:WPA2\n*:Casa:70:WPA2\n :Bar:90:\n ::50:WPA2\n :MatSynth:99:WPA2\n'
        run = mock.patch.object(net_config, '_run', lambda *a, **k: _done(out))
        no_helper = mock.patch.object(net_config, 'helper_installed', lambda: False)
        with run, no_helper:
            nets = net_config.scan()
        self.assertEqual([n['ssid'] for n in nets], ['Bar', 'Casa'])
        self.assertEqual(nets[0]['secured'], False)
        self.assertEqual((nets[1]['signal'], nets[1]['in_use']), (70, True))


class HelperTests(unittest.TestCase):

    def setUp(self):
        self.calls = []
        self.result = _done()

        def run(argv, stdin=None, timeout=30):
            self.calls.append((argv, stdin))
            return self.result
        for p in (mock.patch.object(net_config, '_run', run), mock.patch.object(net_config, 'helper_installed', lambda: True)):
            p.start()
            self.addCleanup(p.stop)

    def refused(self, code, fn, *args):
        with self.assertRaises(net_config.NetError) as ctx:
            fn(*args)
        self.assertEqual(ctx.exception.code, code)
        return str(ctx.exception)

    def test_passwords_travel_on_stdin_only(self):
        net_config.save_wifi('Casa', 'segretissima', True)
        net_config.set_hotspot_password('nuovapass1')
        for argv, _ in self.calls:
            self.assertEqual(argv[:3], ['sudo', '-n', net_config.HELPER])
            self.assertNotIn('segretissima', ' '.join(argv))
            self.assertNotIn('nuovapass1', ' '.join(argv))
        self.assertEqual(self.calls[0][1], 'Casa\nsegretissima\nyes\n')
        self.assertEqual(self.calls[1][1], 'nuovapass1\n')

    def test_invalid_input_never_reaches_the_helper(self):
        self.refused('BAD_REQUEST', net_config.save_wifi, 'Casa', 'corta')
        self.refused('BAD_REQUEST', net_config.set_hotspot_password, '')
        self.refused('BAD_REQUEST', net_config.set_boot, 'altro')
        self.assertEqual(self.calls, [])

    def test_helper_errors_do_not_echo_stderr(self):
        self.result = _done(code=1, stderr="Error: 'segretissima' non valida")
        self.assertNotIn('segretissima', self.refused('NET_FAILED', net_config.set_hotspot_password, 'segretissima'))
        self.result = _done(code=3)
        self.refused('NET_NO_HOTSPOT', net_config.set_boot, 'hotspot')
        self.result = _done(code=1, stderr='sudo: a password is required')
        self.refused('NET_UNAVAILABLE', net_config.reboot)

    def test_scan_goes_through_the_helper(self):
        self.result = _done('*:Casa:79:WPA2\n :Bar:50:\n')
        self.assertEqual([n['ssid'] for n in net_config.scan()], ['Casa', 'Bar'])
        self.assertEqual(self.calls, [(['sudo', '-n', net_config.HELPER, 'scan'], None)])
        self.result = _done(code=1)
        self.assertIn('a mano', self.refused('NET_FAILED', net_config.scan))

    def test_set_boot_arguments(self):
        net_config.set_boot('wifi', 'Casa')
        net_config.set_boot('hotspot', 'ignorata')
        self.assertEqual([c[0][3:] for c in self.calls], [['set-boot', 'wifi', 'Casa'], ['set-boot', 'hotspot']])


class RouteTests(unittest.TestCase):

    def setUp(self):
        self.app = helpers.import_app()
        self.client = self.app.app.test_client()
        self.calls = []
        names = ('save_wifi', 'set_hotspot_password', 'set_boot', 'reboot')
        patches = [mock.patch.object(net_config, n, (lambda n: lambda *a: self.calls.append((n,) + a))(n)) for n in names]
        patches.append(mock.patch.object(self.app.time, 'sleep', lambda s: None))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_post_requires_a_json_object(self):
        r = self.client.post('/api/net/hotspot_password', data='password=abcdefgh')
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (400, 'BAD_REQUEST'))
        self.assertEqual(self.calls, [])

    def test_save_and_reboot(self):
        r = self.client.post('/api/net/wifi', json={'ssid': 'Casa', 'password': 'segretissima'})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('segretissima', r.get_data(as_text=True))
        r = self.client.post('/api/net/reboot', json={'mode': 'wifi', 'profile': 'Casa'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(helpers.wait_until(lambda: ('reboot',) in self.calls))
        self.assertEqual(self.calls[:2], [('save_wifi', 'Casa', 'segretissima', False), ('set_boot', 'wifi', 'Casa')])

    def test_reboot_refused_while_playing(self):
        with mock.patch.object(self.app.daw, 'is_playing', True):
            r = self.client.post('/api/net/reboot', json={'mode': 'hotspot'})
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (409, 'TRANSPORT_ACTIVE'))
        self.assertEqual(self.calls, [])

    def test_error_from_net_config_becomes_envelope(self):
        def boom(*a):
            raise net_config.NetError('NET_NO_HOTSPOT', 'manca')
        with mock.patch.object(net_config, 'set_boot', boom):
            r = self.client.post('/api/net/reboot', json={'mode': 'hotspot'})
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (409, 'NET_NO_HOTSPOT'))
        self.assertNotIn(('reboot',), self.calls)


if __name__ == '__main__':
    unittest.main()
