"""Batteria del canale 10 (drum_kits): kit AVL accanto al banco, scelta salvata
in stato, scene e progetti, ritorno al suono della parte."""

import json
import os
import shlex
import shutil
import tempfile
import unittest

import helpers
from helpers import FANTOM_NAME, FLUID_NAME, wait_until

import drum_kits
import midi_router
import project_store as ps


def _read(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def _write(path, doc):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(doc, f)


class FontsTest(unittest.TestCase):
    """Funzioni pure del modulo."""

    def test_bank_font_skips_kits(self):
        fonts = [('5', '/sf2/drumkits/MatKit_Pearl.sf2'), ('4', '/sf2/MatSynth.sf2')]
        self.assertEqual(drum_kits.bank_font_id(fonts), '4')
        self.assertEqual(drum_kits.kit_font_ids(fonts), ['5'])
        self.assertIsNone(drum_kits.bank_font_id(fonts[:1]))
        self.assertEqual(drum_kits.font_id_of(fonts, '/sf2/drumkits/MatKit_Pearl.sf2'), '5')
        self.assertIsNone(drum_kits.font_id_of(fonts, '/sf2/drumkits/MatKit_Zeppelin.sf2'))

    def test_select_command(self):
        self.assertEqual(drum_kits.select_command(9, '4', 128, 32, '5'), 'select 9 5 128 0')
        self.assertEqual(drum_kits.select_command(9, '4', 128, 32, None), 'select 9 4 128 32')
        self.assertEqual(drum_kits.select_command(3, '4', 0, 5, '5'), 'select 3 4 0 5')

    def test_router_commands(self):
        part = midi_router.default_part(9)
        part['sound'] = {'bank': 128, 'program': 32, 'name': 'Jazz'}
        cmds = dict(midi_router.internal_console_commands(part, '4', drum_sf='5'))
        self.assertEqual(cmds['program'], 'select 9 5 128 0')
        cmds = dict(midi_router.internal_console_commands(part, '4'))
        self.assertEqual(cmds['program'], 'select 9 4 128 32')

    def test_catalog(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(drum_kits.kit_dir(tmp))
        open(drum_kits.kit_path(tmp, 'zeppelin'), 'wb').close()
        self.assertEqual(drum_kits.catalog(tmp), [
            {'id': 'pearl', 'name': 'Black Pearl', 'available': False},
            {'id': 'zeppelin', 'name': 'Red Zeppelin', 'available': True}])

    def test_scene_and_project_validation(self):
        scene = ps.make_scene('s-1', 'Uno', midi_router.default_parts(), 'A.sf2',
                              {'gain': 1.0, 'reverb_level': 0.4, 'chorus_level': 0.4},
                              extras={'drum_kit': 'pearl'})
        self.assertEqual(scene['drum_kit'], 'pearl')
        for value in ('futuro_kit', None):                  # un id sconosciuto ma ben formato si legge
            ps.validate_scene(dict(scene, drum_kit=value))
        for bad in (3, '', 'Pearl Kit', '../x'):
            with self.assertRaises(ps.ContractError):
                ps.validate_scene(dict(scene, drum_kit=bad))


class MultiFluid:
    """Console FluidSynth finta con piu' font: ID crescenti, `fonts` elenca per primo l'ultimo caricato."""

    def __init__(self):
        self.commands = []
        self.fonts = []                 # [(id, percorso)], il piu' recente per primo
        self.next_id = 1
        self.fail_paths = set()

    def __call__(self, cmd):
        self.commands.append(cmd)
        if cmd == 'fonts':
            return 'ID  Name\n' + ''.join(f'  {fid}  {p}\n' for fid, p in self.fonts)
        if cmd.startswith('load '):
            path = shlex.split(cmd[5:])[0]
            if os.path.exists(path) and path not in self.fail_paths:
                self.fonts.insert(0, (str(self.next_id), path))
                self.next_id += 1
            return f'loaded SoundFont has ID {self.next_id - 1}\n'
        if cmd.startswith('unload '):
            fid = cmd.split()[1]
            self.fonts = [f for f in self.fonts if f[0] != fid]
            return ''
        return 'OK'

    def selects(self, channel):
        return [c for c in self.commands if c.startswith(f'select {channel} ')]


class DrumKitAppTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_drumkit_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.fluid = MultiFluid()
        self.app.send_fluid = self.fluid
        r = self.app.router
        r.close()
        r.backend = helpers.FakeBackend(inputs=(FANTOM_NAME,), outputs=(FLUID_NAME,))
        for t in range(16):
            r.apply_part(midi_router.default_part(t), send='none')
        r.refresh_ports()
        drums = midi_router.default_part(9)
        drums['sound'] = {'bank': 128, 'program': 32, 'name': 'Jazz'}
        r.apply_part(drums, send='none')
        self.app.daw.stop_all()
        self.app.daw.load_session(self.app.daw.empty_session())
        self.client = self.app.app.test_client()
        os.makedirs(drum_kits.kit_dir(self.app.SF2_DIR))
        for kit in drum_kits.KITS:
            open(drum_kits.kit_path(self.app.SF2_DIR, kit), 'wb').close()
        self.load_bank('Bank.sf2')

    def tearDown(self):
        self.app.daw.stop_all()

    def load_bank(self, name):
        open(os.path.join(self.app.SF2_DIR, name), 'wb').close()
        r = self.client.post('/api/soundfont/load', json={'file': name})
        self.assertEqual(r.status_code, 202, r.get_json())
        self.assertTrue(wait_until(lambda: self.app.sf_state.public()['state'] != 'loading'))
        self.assertEqual(self.app.sf_state.public()['state'], 'loaded')

    def set_kit(self, kit):
        return self.client.post('/api/drumkit', json={'kit': kit})

    def state(self):
        with open(self.app.STATE_FILE, encoding='utf-8') as f:
            return json.load(f)

    def bank_id(self):
        return [fid for fid, p in self.fluid.fonts if not drum_kits.is_kit_path(p)][0]

    def kit_id(self):
        ids = [fid for fid, p in self.fluid.fonts if drum_kits.is_kit_path(p)]
        return ids[0] if ids else None

    def test_get_lists_kits(self):
        os.remove(drum_kits.kit_path(self.app.SF2_DIR, 'pearl'))
        body = self.client.get('/api/drumkit').get_json()['drum_kit']
        self.assertIsNone(body['kit'])
        self.assertEqual([(k['id'], k['available']) for k in body['kits']], [('pearl', False), ('zeppelin', True)])

    def test_choose_kit_then_back_to_soundfont(self):
        self.app.scene_state.set(None, None, False)
        del self.fluid.commands[:]
        r = self.set_kit('pearl')
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()['drum_kit']['kit'], 'pearl')
        kit = self.kit_id()
        self.assertEqual(self.fluid.fonts[0][1], drum_kits.kit_path(self.app.SF2_DIR, 'pearl'))
        self.assertEqual(self.fluid.selects(9)[-1], f'select 9 {kit} 128 0')
        self.assertEqual(self.state()['drum_kit'], 'pearl')
        self.assertTrue(self.app.scene_state.public()['dirty'])
        self.assertEqual(self.app.sf_id, self.bank_id())               # il banco resta quello degli strumenti
        self.assertEqual(self.app.router.get_part(9)['sound']['program'], 32)   # la parte non cambia

        r = self.set_kit(None)
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(self.kit_id())
        self.assertEqual(self.fluid.selects(9)[-1], f'select 9 {self.bank_id()} 128 32')
        self.assertIsNone(self.state()['drum_kit'])

    def test_change_kit_replaces_the_old_one(self):
        self.set_kit('pearl')
        self.set_kit('zeppelin')
        kits = [p for _f, p in self.fluid.fonts if drum_kits.is_kit_path(p)]
        self.assertEqual(kits, [drum_kits.kit_path(self.app.SF2_DIR, 'zeppelin')])

    def test_other_channels_keep_the_bank(self):
        self.set_kit('pearl')
        del self.fluid.commands[:]
        self.client.get('/select_prog/0/0/5')
        self.assertEqual(self.fluid.selects(0), [f'select 0 {self.bank_id()} 0 5'])
        self.client.get('/select_prog/9/128/40')                       # parte 10: suono salvato, suona il kit
        self.assertEqual(self.fluid.selects(9)[-1], f'select 9 {self.kit_id()} 128 0')
        self.assertEqual(self.app.router.get_part(9)['sound']['program'], 40)

    def test_bank_change_keeps_the_kit(self):
        self.set_kit('zeppelin')
        self.load_bank('Other.sf2')
        paths = [p for _f, p in self.fluid.fonts]
        self.assertEqual(paths, [drum_kits.kit_path(self.app.SF2_DIR, 'zeppelin'),
                                 os.path.join(self.app.SF2_DIR, 'Other.sf2')])     # kit dopo il banco
        self.assertEqual(self.app.sf_id, self.bank_id())
        self.assertEqual(self.app.get_active_sf_id(), self.bank_id())
        self.assertEqual(self.fluid.selects(9)[-1], f'select 9 {self.kit_id()} 128 0')
        self.assertEqual(self.app.drum_kit_current, 'zeppelin')

    def test_missing_file_and_bad_requests(self):
        os.remove(drum_kits.kit_path(self.app.SF2_DIR, 'pearl'))
        r = self.set_kit('pearl')
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (404, 'NOT_FOUND'))
        self.assertEqual(self.set_kit('rock').status_code, 400)
        self.assertEqual(self.client.post('/api/drumkit', json={}).status_code, 400)
        self.app.daw.is_playing = True
        try:
            r = self.set_kit('zeppelin')
        finally:
            self.app.daw.is_playing = False
        self.assertEqual(r.get_json()['error']['code'], 'TRANSPORT_ACTIVE')
        self.assertIsNone(self.kit_id())

    def test_load_failure_falls_back_to_soundfont(self):
        self.fluid.fail_paths.add(drum_kits.kit_path(self.app.SF2_DIR, 'pearl'))
        r = self.set_kit('pearl')
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (503, 'DRUM_KIT_FAILED'))
        self.assertIsNone(self.app.drum_kit_current)
        self.assertIsNone(self.state()['drum_kit'])
        self.assertEqual(self.fluid.selects(9)[-1], f'select 9 {self.bank_id()} 128 32')

    def test_kit_file_gone_at_bank_reload(self):
        self.set_kit('pearl')
        os.remove(drum_kits.kit_path(self.app.SF2_DIR, 'pearl'))
        self.load_bank('Other.sf2')
        self.assertIsNone(self.kit_id())
        self.assertIsNone(self.app.drum_sf_id)
        self.assertIsNone(self.state()['drum_kit'])
        self.assertEqual(self.fluid.selects(9)[-1], f'select 9 {self.bank_id()} 128 32')

    def test_scene_saves_and_recalls_kit(self):
        self.set_kit('pearl')
        r = self.client.post('/api/scenes', json={'name': 'Con Pearl'})
        self.assertEqual(r.status_code, 201, r.get_json())
        with_kit = r.get_json()['scene']
        self.assertEqual(with_kit['drum_kit'], 'pearl')
        self.set_kit(None)
        r = self.client.post('/api/scenes', json={'name': 'Dal banco'})
        plain = r.get_json()['scene']
        self.assertNotIn('drum_kit', plain)                     # assente = batteria dal SoundFont

        r = self.client.post(f"/api/scenes/{with_kit['id']}/recall", json={'discard_changes': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.app.drum_kit_current, 'pearl')
        self.assertEqual(self.fluid.selects(9)[-1], f'select 9 {self.kit_id()} 128 0')
        self.assertFalse(self.app.scene_state.public()['dirty'])

        r = self.client.post(f"/api/scenes/{plain['id']}/recall", json={'discard_changes': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertIsNone(self.app.drum_kit_current)
        self.assertIsNone(self.kit_id())
        self.assertEqual(self.fluid.selects(9)[-1], f'select 9 {self.bank_id()} 128 32')

    def test_recall_with_unknown_or_missing_kit_warns(self):
        r = self.client.post('/api/scenes', json={'name': 'Futuro'})
        sid = r.get_json()['scene']['id']
        path = os.path.join(self.app.PRESETS_DIR, sid + '.json')
        doc = _read(path)
        doc['drum_kit'] = 'futuro'
        _write(path, doc)
        r = self.client.post(f'/api/scenes/{sid}/recall', json={'discard_changes': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertIn('DRUM_KIT_UNKNOWN', [w['code'] for w in r.get_json().get('warnings', [])])
        self.assertIsNone(self.app.drum_kit_current)

        doc['drum_kit'] = 'pearl'
        _write(path, doc)
        os.remove(drum_kits.kit_path(self.app.SF2_DIR, 'pearl'))
        r = self.client.post(f'/api/scenes/{sid}/recall', json={'discard_changes': True})
        self.assertIn('DRUM_KIT_MISSING', [w['code'] for w in r.get_json().get('warnings', [])])

    def test_project_saves_and_opens_kit(self):
        self.set_kit('zeppelin')
        r = self.client.post('/api/projects/save_as', json={'name': 'Brano'})
        self.assertIn(r.status_code, (200, 201), r.get_json())
        pid = self.app.project_state.public()['id']
        doc = _read(os.path.join(self.app.PROJECTS_DIR, pid + '.matsynth.json'))
        self.assertEqual(doc['sound']['drum_kit'], 'zeppelin')
        self.assertEqual(ps.validate_project(doc), [])

        self.set_kit(None)
        r = self.client.post('/api/projects/open', json={'id': pid, 'discard_changes': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.app.drum_kit_current, 'zeppelin')
        self.assertEqual(self.fluid.selects(9)[-1], f'select 9 {self.kit_id()} 128 0')

    def test_legacy_preset_apply_uses_kit_on_channel_10(self):
        self.set_kit('pearl')
        del self.fluid.commands[:]
        preset = {'name': 'x', 'channels': [{'channel': 9, 'bank': 128, 'program': 16},
                                            {'channel': 1, 'bank': 0, 'program': 3}]}
        self.client.post('/api/presets/apply', json={'preset': preset})
        self.assertIn(f'select 9 {self.kit_id()} 128 0', self.fluid.commands)
        self.assertIn(f'select 1 {self.bank_id()} 0 3', self.fluid.commands)


if __name__ == '__main__':
    unittest.main()
