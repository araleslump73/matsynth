"""Impostazioni audio: scheda per nome e synth Mug-73 / JACK (/api/audio_devices, /api/save_hardware).

app.py importato con rete/disco neutralizzati (helpers.import_app); `aplay -l`, /proc e il riavvio del
servizio sono sostituiti: nessun hardware e nessun systemctl reale.
"""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import helpers

APLAY = "card 0: F08 [FANTOM-06 07 08], device 0: USB Audio [USB Audio]\n"


class AudioSettingsApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_audio_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.client = self.app.app.test_client()
        p = mock.patch.object(self.app.subprocess, 'check_output', lambda *a, **k: APLAY.encode())
        p.start()
        self.addCleanup(p.stop)
        self.run = mock.MagicMock()
        p2 = mock.patch.object(self.app.subprocess, 'run', self.run)
        p2.start()
        self.addCleanup(p2.stop)

    def test_card_added_notifies_pages(self):
        with mock.patch.object(self.app.socketio, 'emit') as emit:
            r = self.client.post('/api/audio_devices/added', json={'card': 'card0'})
            self.assertTrue(r.get_json()['notified'])
            emit.assert_called_once_with('audio_card_added', {'name': 'FANTOM-06 07 08 (F08)', 'selected': False})
            emit.reset_mock()
            self.client.post('/api/audio_devices/added', json={'card': 'card0', 'selected': True})
            emit.assert_called_once_with('audio_card_added', {'name': 'FANTOM-06 07 08 (F08)', 'selected': True})
            emit.reset_mock()
            self.assertFalse(self.client.post('/api/audio_devices/added', json={'card': 'card7'}).get_json()['notified'])
            far = self.client.post('/api/audio_devices/added', json={'card': 'card0'},
                                   environ_base={'REMOTE_ADDR': '192.168.1.50'})
            self.assertEqual(far.status_code, 403)
            emit.assert_not_called()

    def _write_state(self, d):
        with open(self.app.STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(d, f)

    def _state(self):
        with open(self.app.STATE_FILE, encoding='utf-8') as f:
            return json.load(f)

    def test_devices_by_name_and_engine_view(self):
        self._write_state({'audio_device': 'plughw:0', 'mug73': True, 'mug73_outputs': '3,4'})
        body = self.client.get('/api/audio_devices').get_json()
        self.assertEqual(body['current'], 'plughw:CARD=F08')
        self.assertEqual(body['devices'][0]['id'], 'plughw:CARD=F08')
        self.assertIn('channels', body['devices'][0])
        e = body['engine']
        self.assertNotIn('mug73', e)                  # niente interruttori: i motori partono a richiesta
        self.assertFalse(e['mug73_available'])        # qui non c'e' mug73d
        self.assertEqual(e['mug73_outputs'], '3,4')
        self.assertEqual(e['jack_period'], 128)
        self.assertFalse(e['fallback'])
        with mock.patch.object(self.app, 'NO_JACK_FLAG', __file__):     # startfluid.sh ha ripiegato su ALSA
            self.assertTrue(self.client.get('/api/audio_devices').get_json()['engine']['fallback'])
        self.assertIsInstance(e['available'], bool)

    def test_bad_engine_value_saves_nothing_and_does_not_restart(self):
        self._write_state({'audio_device': 'plughw:CARD=F08'})
        r = self.client.post('/api/save_hardware', json={'audio': 'plughw:0', 'jack_period': 100})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()['error']['details']['field'], 'jack_period')
        self.assertEqual(self._state(), {'audio_device': 'plughw:CARD=F08'})
        time.sleep(1.3)
        self.run.assert_not_called()

    def test_engine_values_are_saved_and_the_service_restarts(self):
        self._write_state({})
        r = self.client.post('/api/save_hardware', json={'audio_rate': 44100, 'mug73_outputs': '3,4',
                                                          'audio': 'hw:0'})
        self.assertEqual(r.status_code, 200)
        s = self._state()
        self.assertEqual((s['audio_rate'], s['mug73_outputs'], s['audio_device']),
                         (44100, '3,4', 'plughw:CARD=F08'))
        deadline = time.time() + 3
        while not self.run.called and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.run.call_args[0][0], ['sudo', 'systemctl', 'restart', 'matsynth.service'])

    def test_routes_get_without_jack(self):
        self._write_state({'mug73': True, 'mug73_outputs': '3,4'})
        body = self.client.get('/api/audio_routes').get_json()
        self.assertEqual(body['routes'], {'fluidsynth': ['1,2'], 'mug73': ['3,4'], 'organ': ['1,2'], 'epiano': ['1,2'], 'solina': ['1,2'], 'mellotron': ['1,2'], 'dx7': ['1,2'], 'matdrum': ['1,2'], 'amsynth': ['1,2'], 'cguitar': ['1,2'], 'matape': ['1,2']})
        self.assertFalse(body['saved'])
        self.assertFalse(body['jack']['running'])           # niente libjack qui
        self.assertEqual([s['id'] for s in body['sources']], ['fluidsynth', 'mug73', 'organ', 'epiano', 'solina', 'mellotron', 'dx7', 'matdrum', 'amsynth', 'cguitar', 'matape'])

    def test_routes_post_saves_merges_and_applies_without_restart(self):
        self._write_state({'mug73': True, 'audio_device': 'plughw:CARD=F08'})
        calls = []
        with mock.patch.object(self.app.jack_routes, 'apply', lambda r, **kw: calls.append(r) or {'running': True, 'applied': list(r),
                                                                                           'missing': [], 'errors': []}):
            r = self.client.post('/api/audio_routes', json={'routes': {'mug73': ['5,6', '3,4']}})
        self.assertEqual(r.status_code, 200)
        s = self._state()
        self.assertEqual(s['audio_routes'], {'fluidsynth': ['1,2'], 'mug73': ['3,4', '5,6'], 'organ': ['1,2'], 'epiano': ['1,2'], 'solina': ['1,2'], 'mellotron': ['1,2'], 'dx7': ['1,2'], 'matdrum': ['1,2'], 'amsynth': ['1,2'], 'cguitar': ['1,2'], 'matape': ['1,2']})
        self.assertEqual(s['mug73_outputs'], '3,4')
        self.assertEqual(calls, [s['audio_routes']])       # anche i motori spenti: apply salta chi non c'e'
        time.sleep(1.3)
        self.run.assert_not_called()

    def test_routes_post_is_saved_with_jack_down(self):
        self._write_state({'mug73': False})
        calls = []
        with mock.patch.object(self.app.jack_routes, 'apply', lambda r, **kw: calls.append(r) or {'running': False}):
            self.client.post('/api/audio_routes', json={'routes': {'mug73': ['3,4']}})
        self.assertEqual(len(calls), 1)
        self.assertEqual(self._state()['audio_routes']['mug73'], ['3,4'])

    def test_routes_post_bad_value_saves_nothing(self):
        self._write_state({'mug73': True})
        r = self.client.post('/api/audio_routes', json={'routes': {'mug73': ['2,3']}})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self._state(), {'mug73': True})

    def test_mug73_sounds_list(self):
        fac = os.path.join(self.tmp, 'f.json')
        with open(fac, 'w', encoding='utf-8') as f:
            json.dump({'categories': ['Bassi/Profondi'], 'presets': [{'name': 'Sub', 'category': 'Bassi/Profondi', 'values': {}}]}, f)
        with mock.patch.object(self.app.mug73_presets, 'FACTORY_FILE', fac),                 mock.patch.object(self.app.mug73_presets, 'USER_FILE', os.path.join(self.tmp, 'nope.json')):
            body = self.client.get('/api/mug73/sounds').get_json()
        self.assertEqual(body['sounds'], [{'bank_msb': 0, 'bank_lsb': 0, 'program': 0, 'name': 'Sub', 'category': 'Bassi/Profondi'}])
        self.assertEqual(body['categories'], ['Bassi/Profondi'])
        with mock.patch.object(self.app.mug73_presets, 'FACTORY_FILE', os.path.join(self.tmp, 'nope.json')):
            self.assertEqual(self.client.get('/api/mug73/sounds').status_code, 503)

    def test_mug73_panel_send_validates_and_forwards(self):
        sent = []
        with mock.patch.object(self.app.mug73_panel, 'request', lambda msgs: sent.append(msgs) or [{'ok': True}] * len(msgs)):
            r = self.client.post('/api/mug73/panel/send', json={'msgs': [{'t': 'p', 'v': {'cutoff': 0.3}}, {'t': 'key', 'n': 60}]})
            self.assertEqual(r.status_code, 200)
            for bad in ({'msgs': []}, {'msgs': [{'t': 'reload'}]}, {'msgs': 'x'}, {'msgs': [{'t': 'p'}] * 65}):
                self.assertEqual(self.client.post('/api/mug73/panel/send', json=bad).status_code, 400, bad)
        self.assertEqual(sent, [[{'t': 'p', 'v': {'cutoff': 0.3}}, {'t': 'key', 'n': 60}]])

    def test_mug73_panel_knobs_and_part_sliders_reach_the_recorder(self):
        taken = []
        with mock.patch.object(self.app.mug73_panel, 'request', lambda msgs: [{'ok': True}] * len(msgs)),                 mock.patch.object(self.app.daw, 'record_mug73_params', taken.append),                 mock.patch.object(self.app.daw, 'record_cc', lambda *a: taken.append(a)):
            self.client.post('/api/mug73/panel/send', json={'msgs': [{'t': 'p', 'v': {'cutoff': 0.3}}, {'t': 'key', 'n': 60}]})
            self.client.get('/cc/0/74/50')
        self.assertEqual(taken, [{'cutoff': 0.3}, (0, 74, 50)])

    def test_mug73_panel_embed_adds_shim_only_when_asked(self):
        d = os.path.join(self.tmp, 'mug73')
        os.makedirs(d)
        with open(os.path.join(d, 'ladder72.html'), 'w', encoding='utf-8') as f:
            f.write('<div class="fitbox" id="fitbox"></div><script>const S={};function fit(){}</script>')
        with mock.patch.object(self.app, 'MUG73_DIR', d):
            full = self.client.get('/mug73/panel').get_data(as_text=True)
            emb = self.client.get('/mug73/panel?embed=1&tab=fx').get_data(as_text=True)
        self.assertNotIn('mug73_embed.js', full)
        self.assertIn('id="fitbox"', emb)
        # lo shim e lo stile vengono dopo la pagina (ne usano i globali), prima della chiusura del body
        self.assertLess(emb.index('function fit()'), emb.index('/static/js/mug73_embed.js'))
        self.assertLess(emb.index('/static/js/mug73_embed.js'), emb.index('</body>'))
        self.assertIn('.play,#seqrow', emb)
        self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(self.app.__file__), 'static', 'js', 'mug73_embed.js')))

    def test_mug73_panel_down_is_503(self):
        def down(msgs):
            raise OSError('Mug-73 non raggiungibile')
        with mock.patch.object(self.app.mug73_panel, 'request', down):
            self.assertEqual(self.client.get('/api/mug73/panel/state').status_code, 503)

    def test_mug73_user_presets_saved_in_slots_and_reloaded(self):
        user = os.path.join(self.tmp, 'user.json')
        sent = []
        E = lambda n: {'name': n, 'category': 'I miei', 'values': {'cutoff': 0.5}}
        with mock.patch.object(self.app.mug73_presets, 'USER_FILE', user),                 mock.patch.object(self.app.mug73_panel, 'request', lambda msgs: sent.append(msgs) or [{'ok': True}]):
            self.assertEqual(self.client.get('/api/mug73/panel/user').get_json()['presets'], [])
            self.client.put('/api/mug73/panel/user', json={'presets': [E('A'), E('B')]})
            r = self.client.put('/api/mug73/panel/user', json={'presets': [E('B')]})
            self.assertEqual([p['name'] for p in r.get_json()['presets']], ['B'])
            self.assertEqual(self.client.put('/api/mug73/panel/user', json={'presets': [{'name': 'x'}]}).status_code, 400)
        with open(user, encoding='utf-8') as f:
            self.assertEqual([p and p['name'] for p in json.load(f)['presets']], [None, 'B'])
        self.assertEqual(sent, [[{'t': 'reload'}], [{'t': 'reload'}]])

    def test_new_fluidsynth_sound_resets_attack_decay_and_co(self):
        self.client.get('/cc/0/73/10')
        self.client.get('/cc/0/7/90')
        r = self.client.patch('/api/parts/0', json={'sound': {'bank': 0, 'program': 7, 'name': 'Clav'}})
        self.assertEqual(r.status_code, 200)
        cc = r.get_json()['part']['cc']
        self.assertEqual((cc['73'], cc['7']), (64, 90))

    def test_mug73_panels_are_told_what_changed(self):
        emitted = []
        part = self.app.midi_router.default_part(3)
        part['destination'] = {'kind': 'external', 'device_alias': 'mug73', 'channel': 3}
        part['sound'] = {'bank_msb': 0, 'bank_lsb': 0, 'program': 1, 'name': None}
        parts = {3: part}
        with mock.patch.object(self.app.socketio, 'emit', lambda ev, data: emitted.append((ev, data))):
            self.app._mug73_last.clear()
            self.app._mug73_watch(parts, [3])
            part['cc']['7'] = 127
            self.app._mug73_watch(parts, [3])
            part['sound']['program'] = 2
            self.app._mug73_watch(parts, [3])
            self.app._mug73_watch(parts, [3])                     # nulla di nuovo: nessun avviso
        self.assertEqual(emitted, [('mug73_changed', {'reason': 'sound'}), ('mug73_changed', {'reason': 'volume', 'vol': 10.0}),
                                   ('mug73_changed', {'reason': 'sound'})])

    def test_mug73_level_saved_live_without_restart(self):
        self._write_state({'gain': 0.5})
        r = self.client.post('/api/mug73/level', json={'db': -3})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self._state()['mug73_level_db'], -3)
        self.assertAlmostEqual(r.get_json()['out_gain'], self.app.mug73_link.out_gain(0.5, -3), places=4)
        self.assertAlmostEqual(self.app._mug73_out(), self.app.mug73_link.out_gain(0.5, -3), places=4)
        for bad in ({'db': 20}, {'db': 'x'}, {'db': True}, {}):
            self.assertEqual(self.client.post('/api/mug73/level', json=bad).status_code, 400)
        time.sleep(1.3)
        self.run.assert_not_called()

    def test_new_project_starts_without_effects(self):
        # gli effetti sono del brano (sound.fx): un progetto nuovo non porta quelli del precedente
        applied = []
        orig = self.app._apply_fx
        self.app._apply_fx = lambda fx: applied.append(fx)
        try:
            r = self.client.post('/api/projects/new', json={'discard_changes': True})
        finally:
            self.app._apply_fx = orig
        self.assertEqual(r.status_code, 200)
        self.assertEqual(applied, [{'instances': []}])

    def test_new_project_resets_tracks_and_optionally_internal_sounds(self):
        self.client.patch('/api/parts/0', json={'sound': {'bank': 0, 'program': 5, 'name': 'X'}, 'cc': {'73': 10, '7': 90}})
        self.client.patch('/api/parts/2', json={'destination': {'kind': 'external', 'device_alias': 'mug73', 'channel': 2}})
        self.client.post('/api/daw/track/3/arm', json={'armed': True})
        r = self.client.post('/api/projects/new', json={'discard_changes': True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.app.router.get_part(0)['sound']['program'], 5)          # senza reset_parts: suoni invariati
        self.assertFalse(self.app.daw.armed.get(3))                                     # tracce disarmate
        self.assertEqual(self.app.daw.active_tracks(), [])                              # nessuna traccia
        r = self.client.post('/api/projects/new', json={'discard_changes': True, 'reset_parts': True})
        self.assertEqual(r.status_code, 200)
        p0 = self.app.router.get_part(0)
        self.assertEqual((p0['sound']['program'], p0['cc']['73'], p0['cc']['7']), (0, 64, 100))
        self.assertEqual(self.app.router.get_part(9)['sound']['bank'], 128)            # canale 10: batteria
        self.assertEqual(self.app.router.get_part(2)['destination'],                    # Mug-73 e organo tornano al Pi
                         {'kind': 'internal', 'device_alias': None, 'channel': 2})
        self.assertEqual(self.client.post('/api/projects/new', json={'discard_changes': True, 'reset_parts': 'si'}).status_code, 400)


if __name__ == '__main__':
    unittest.main()


class RecoveryTest(AudioSettingsApiTest):
    """Recupero automatico: la sessione modificata viene tenuta da parte e si ripristina dopo un riavvio."""

    def setUp(self):
        super().setUp()
        a = self.app
        os.makedirs(a.PROJECTS_DIR, exist_ok=True)
        a.AUTOSAVE_FILE = os.path.join(a.PROJECTS_DIR, '.recupero' + a.ps.PROJECT_SUFFIX)
        a.AUTOSAVE_META = os.path.join(a.PROJECTS_DIR, '.recupero.meta.json')
        a._autosave.update(gen=None, wrote=False, pending=False)

    def test_write_restore_and_cleanup(self):
        a = self.app
        self.client.post('/api/projects/new', json={'discard_changes': True})
        self.assertFalse(a._autosave_once())                       # pulito: niente da salvare
        a.daw.add_note(5, 70, 100, 0.0, 1.0)
        a.project_state.mark_dirty()
        self.assertTrue(a._autosave_once())
        self.assertFalse(a._autosave_once())                       # nulla di nuovo
        self.assertTrue(os.path.isfile(a.AUTOSAVE_FILE))
        # riavvio simulato: il recupero resta, la pagina lo propone
        a._autosave.update(wrote=False, pending=True)
        self.client.post('/api/projects/new', json={'discard_changes': True, 'reset_parts': True})
        self.assertTrue(self.client.get('/api/recovery').get_json()['available'])
        self.assertFalse(a._autosave_once())                       # in attesa di scelta: non lo copre
        with mock.patch.object(a, '_apply_sound', lambda *x, **k: ([], True, None, [])):   # niente FluidSynth nei test
            r = self.client.post('/api/recovery/restore', json={})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertGreater(len(a.daw.tracks[5]), 0)                # la nota e' tornata
        self.assertTrue(a.project_state.public()['dirty'])
        self.assertFalse(self.client.get('/api/recovery').get_json()['available'])
        # salvato/chiuso: il recupero sparisce
        self.client.post('/api/projects/new', json={'discard_changes': True})
        self.assertFalse(a._autosave_once())
        self.assertFalse(os.path.exists(a.AUTOSAVE_FILE))

    def test_discard_and_restart_endpoint(self):
        a = self.app
        a.project_state.mark_dirty()
        a._autosave_once()
        a._autosave.update(wrote=False, pending=True)
        self.assertEqual(self.client.post('/api/recovery/discard').status_code, 200)
        self.assertFalse(os.path.exists(a.AUTOSAVE_FILE))
        self.assertEqual(self.client.post('/api/recovery/restore', json={}).status_code, 404)
        self.assertEqual(self.client.post('/api/audio/restart').status_code, 200)
