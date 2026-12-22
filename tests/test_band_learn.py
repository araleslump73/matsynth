"""MIDI learn della band: assegna pedale/pad, filtra il messaggio, azioni sulla band."""

import time
import unittest

import helpers  # noqa: F401
import mido  # noqa: E402
from test_persistence_app import _AppCase


def _cc(n, v=127, ch=0):
    return mido.Message('control_change', channel=ch, control=n, value=v)


def _on(n, v=100, ch=0):
    return mido.Message('note_on', channel=ch, note=n, velocity=v)


class BandLearnTests(_AppCase):

    def _learn(self, action, msg):
        r = self.client.post('/api/band/learn', json={'action': action}).get_json()
        self.assertEqual(r['learning'], action)
        self.assertTrue(self.app.router._band_ctl(msg))
        return self.client.get('/api/band/learn').get_json()

    def _wait(self, cond, t=3.0):
        end = time.monotonic() + t
        while time.monotonic() < end and not cond():
            time.sleep(0.02)
        return cond()

    def tearDown(self):
        self.client.post('/api/band/live', json={'on': False})
        for a in ('power', 'intro', 'verse', 'chorus', 'fill', 'ending'):
            self.client.post('/api/band/learn', json={'action': a, 'clear': True})
        super().tearDown()

    def test_assign_cc_and_note_and_persist(self):
        r = self._learn('power', _cc(80))
        self.assertEqual(r['mappings']['power'], {'type': 'cc', 'channel': 0, 'number': 80})
        self.assertIsNone(r['learning'])
        r = self._learn('fill', _on(36, ch=9))
        self.assertEqual(r['mappings']['fill'], {'type': 'note', 'channel': 9, 'number': 36})
        def saved_fill():
            try:
                return self._state().get('band_learn', {}).get('fill')
            except (OSError, ValueError):
                return None
        self.assertTrue(self._wait(saved_fill))
        saved = self._state()['band_learn']
        import band_learn
        again = band_learn.BandControl(saved, lambda m: None, lambda a: None)
        self.assertEqual(again.state()[0]['power'], {'type': 'cc', 'channel': 0, 'number': 80})
        self.assertEqual(again.state()[0]['fill']['number'], 36)

    def test_clear_cancel_unknown_and_ignored_cc(self):
        self._learn('verse', _cc(81))
        r = self.client.post('/api/band/learn', json={'action': 'verse', 'clear': True}).get_json()
        self.assertIsNone(r['mappings']['verse'])
        self.client.post('/api/band/learn', json={'action': 'chorus'})
        r = self.client.post('/api/band/learn', json={'cancel': True}).get_json()
        self.assertIsNone(r['learning'])
        self.assertFalse(self.app.router._band_ctl(_cc(82)))          # non in ascolto: passa
        self.client.post('/api/band/learn', json={'action': 'chorus'})
        for m in (_cc(64), _cc(123), _cc(83, 10), mido.Message('note_off', note=40), mido.Message('note_on', note=40, velocity=0)):
            self.assertFalse(self.app.router._band_ctl(m))
        self.assertEqual(self.client.get('/api/band/learn').get_json()['learning'], 'chorus')
        self.client.post('/api/band/learn', json={'cancel': True})
        r = self.client.post('/api/band/learn', json={'action': 'polka'})
        self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'))

    def test_power_and_sections(self):
        self._learn('power', _cc(80))
        self._learn('fill', _on(36))
        self._learn('chorus', _cc(81))
        ctl = self.app.router._band_ctl
        self.assertTrue(ctl(_cc(80, 0)))                              # rilascio: nessuna azione
        self.assertTrue(ctl(_cc(80)))
        self.assertTrue(self._wait(lambda: self.app._band_live['bp'] is not None))
        bp = self.app._band_live['bp']
        calls = []
        bp.section = lambda s: calls.append(s)
        self.assertTrue(ctl(_on(36)))
        self.assertTrue(ctl(mido.Message('note_off', note=36)))
        self.assertTrue(ctl(_cc(81)))
        self.assertTrue(self._wait(lambda: calls == ['fill', 'chorus']), calls)
        self.assertEqual(self.app._band_section, 'chorus')
        self.assertTrue(ctl(_cc(80, 0)))
        self.assertTrue(ctl(_cc(80)))
        self.assertTrue(self._wait(lambda: self.app._band_live['bp'] is None))

    def test_assigned_note_not_reaching_band(self):
        self._learn('fill', _on(36))
        seen = []
        self.app.router.set_band_listener(seen.append)
        try:
            cb = self.app.router._make_input_callback(type('IP', (), {'closed': False})())
            cb(_on(36))
            self.assertEqual(seen, [])
        finally:
            self.app.router.set_band_listener(None)

    def test_section_while_off_sets_start_section(self):
        self._learn('intro', _cc(84))
        self.app.router._band_ctl(_cc(84))
        self.assertTrue(self._wait(lambda: self.app._band_section == 'intro'))
        self.assertIsNone(self.app._band_live['bp'])
        self.app._band_section = 'verse'


if __name__ == '__main__':
    unittest.main()
