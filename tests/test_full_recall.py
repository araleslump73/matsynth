"""Salvataggio "di tutto" in scene e brani (suono di Mug-73, mixer, tempo, mandate azzerate al richiamo) e
cartelle di Libreria. Stesso impianto di test_persistence_app: app vera, FluidSynth, porte e Mug-73 finti."""

import io
import unittest
from unittest import mock

import helpers

import mug73_link
import project_store as ps
from test_persistence_app import _AppCase

PATCH_A = {'t': 'state', 'name': 'Basso', 'values': {'cutoff': 0.25, 'emph': 7.0, 'dOn': 1.0, 'vol': 6.0}, 'wheel': 0.5,
           'pattern': [[48, 1, 0, 0]] * 16, 'tempo': 100}
PATCH_B = {'t': 'state', 'name': 'Lead', 'values': {'cutoff': 0.9, 'emph': 1.0, 'dOn': 0.0, 'vol': 7.0}, 'wheel': 0.0,
           'pattern': [[60, 0, 0, 0]] * 16, 'tempo': 100}


class FakeMug73:
    """mug73d finto, come quello vero: `get` risponde con lo stato, `preset` lo sostituisce MA conserva il volume,
    `p` cambia i singoli parametri."""

    def __init__(self):
        self.state = dict(PATCH_A)
        self.down = False
        self.sent = []

    def request(self, msgs):
        if self.down:
            raise OSError('spento')
        out = []
        for m in msgs:
            self.sent.append(m)
            if m['t'] == 'get':
                out.append(dict(self.state))
            else:
                if m['t'] == 'preset':
                    vol = self.state['values'].get('vol')
                    self.state = {'t': 'state', **{k: v for k, v in m.items() if k != 't'}}
                    self.state['values'] = {**m['values'], 'vol': vol}
                elif m['t'] == 'p':
                    self.state['values'] = {**self.state['values'], **m['v']}
                out.append({'ok': True})
        return out


class _MugCase(_AppCase):

    def setUp(self):
        super().setUp()
        self.mug = FakeMug73()
        for name, value in (('mug73', mock.Mock()), ('mug73_panel', self.mug), ('MUG73_PRESET_DELAY_S', 0)):
            patch = mock.patch.object(self.app, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self._load_sf()
        self.daw = self.app.daw

    def _save_project(self, name='Brano', **extra):
        r = self.client.post('/api/projects/save_as', json={'name': name, **extra})
        self.assertEqual(r.status_code, 201, r.get_json())
        return r.get_json()['project_state']['id']

    def _open(self, pid):
        r = self.client.post('/api/projects/open', json={'id': pid, 'discard_changes': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()

    def _save_scene(self, name='Scena', **extra):
        r = self.client.post('/api/scenes', json={'name': name, **extra})
        self.assertEqual(r.status_code, 201, r.get_json())
        return r.get_json()['scene']

    def _recall(self, sid):
        r = self.client.post(f'/api/scenes/{sid}/recall', json={'discard_changes': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()


class ProjectRecallTests(_MugCase):

    def test_project_saves_and_restores_mug73_patch_and_level(self):
        self.client.post('/api/mug73/level', json={'db': 4})
        pid = self._save_project()
        self.mug.state = dict(PATCH_B)
        self.client.post('/api/mug73/level', json={'db': -6})
        self.mug.sent.clear()
        self._open(pid)
        preset = [m for m in self.mug.sent if m['t'] == 'preset']
        self.assertEqual(len(preset), 1)
        for key in ('values', 'wheel', 'pattern', 'name'):
            self.assertEqual(preset[0][key], PATCH_A[key])
        self.assertEqual(self.mug.state['values'], PATCH_A['values'])     # volume compreso
        self.assertEqual(self._state()['mug73_level_db'], 4)

    def test_save_with_mug73_off_keeps_the_stored_patch_and_warns(self):
        pid = self._save_project()
        self.mug.down = True
        r = self.client.post('/api/projects/save', json={})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual([w['code'] for w in r.get_json()['warnings']], ['MUG73_NOT_SAVED'])
        self.assertEqual(self.app._stored_mug73(pid)['values'], PATCH_A['values'])
        body = self._open(pid)                                  # spento anche all'apertura: si apre lo stesso
        self.assertIn('MUG73_NOT_APPLIED', [w['code'] for w in body['warnings']])

    def test_open_resets_effect_sends_left_by_the_previous_song(self):
        pid = self._save_project()                              # parte 1 senza CC91/93
        self.client.get('/cc/0/91/100')
        self.fluid.commands.clear()
        self._open(pid)
        sent = self.fluid.commands
        self.assertIn('cc 0 121 0', sent)
        self.assertIn('cc 0 91 0', sent)
        self.assertIn('cc 0 93 0', sent)
        self.assertLess(sent.index('cc 0 121 0'), sent.index('cc 0 74 64'))
        self.assertNotIn('91', self.app.router.get_part(0)['cc'])

    def test_open_keeps_saved_effect_sends(self):
        self.client.get('/cc/0/91/77')
        pid = self._save_project()
        self.client.get('/cc/0/91/5')
        self.fluid.commands.clear()
        self._open(pid)
        self.assertEqual([c for c in self.fluid.commands if c.startswith('cc 0 91 ')], ['cc 0 91 77'])

    def test_project_round_trip_of_sound_and_mixer(self):
        self.client.get('/cc/0/74/10')
        self.client.get('/cc/0/71/120')
        self.client.get('/set_effect/reverb.level/0.8')
        self.daw.mute_track(0, True)
        self.daw.set_bpm(93)
        pid = self._save_project()
        self.client.get('/cc/0/74/99')
        self.client.get('/set_effect/reverb.level/0.1')
        self.daw.mute_track(0, False)
        self.daw.set_bpm(140)
        self._open(pid)
        part = self.app.router.get_part(0)
        self.assertEqual((part['cc']['74'], part['cc']['71']), (10, 120))
        self.assertEqual(self._state()['reverb.level'], 0.8)
        self.assertTrue(self.daw.muted[0])
        self.assertEqual(self.daw.bpm, 93)


class SceneRecallTests(_MugCase):

    def test_scene_saves_and_restores_mug73_mixer_and_tempo(self):
        self.daw.add_track()
        self.daw.mute_track(1, True)
        self.daw.solo_track(0, True)
        self.daw.set_bpm(88)
        self.daw.set_time_signature(3)
        scene = self._save_scene()
        self.assertEqual(scene['mug73']['values'], PATCH_A['values'])
        self.assertEqual(scene['transport'], {'bpm': 88, 'beats_per_measure': 3})
        self.assertTrue(scene['mix'][1]['mute'])

        self.daw.remove_track(1)
        self.daw.solo_track(0, False)
        self.daw.set_bpm(120)
        self.daw.set_time_signature(4)
        self.mug.state = dict(PATCH_B)
        self._recall(scene['id'])
        self.assertEqual(self.mug.state['values'], PATCH_A['values'])
        self.assertEqual((self.daw.bpm, self.daw.beats_per_measure), (88, 3))
        self.assertEqual((self.daw.track_active[1], self.daw.muted[1], self.daw.solo[0]), (True, True, True))

    def test_recall_never_hides_or_renames_a_track_with_notes(self):
        self.daw.rename_track(0, 'Nome scena')
        scene = self._save_scene()
        self.daw.add_track()
        self.assertTrue(self.daw.add_note(1, 60, 100, 0.0, 1.0))
        self.daw.rename_track(1, 'Assolo')
        self._recall(scene['id'])
        self.assertTrue(self.daw.track_active[1])
        self.assertEqual(self.daw.track_names[1], 'Assolo')
        self.assertEqual(self.daw.track_names[0], 'Nome scena')

    def test_recall_keeps_the_tempo_of_a_loaded_song(self):
        self.daw.set_bpm(88)
        scene = self._save_scene()
        self.daw.set_bpm(120)
        self.assertTrue(self.daw.add_note(0, 60, 100, 0.0, 1.0))
        self._recall(scene['id'])
        self.assertEqual(self.daw.bpm, 120)

    def test_recall_zeroes_missing_sends_without_releasing_held_notes(self):
        scene = self._save_scene()
        self.client.get('/cc/0/91/100')
        self.fluid.commands.clear()
        self._recall(scene['id'])
        self.assertIn('cc 0 91 0', self.fluid.commands)
        self.assertEqual([c for c in self.fluid.commands if ' 121 ' in c], [])   # pedale e pitch bend restano

    def test_scene_without_extras_still_loads_and_leaves_mug73_alone(self):
        self.daw.set_bpm(101)
        self.mug.sent.clear()
        self._recall('legacy_pan')
        self.assertEqual(self.daw.bpm, 101)
        self.assertEqual([m for m in self.mug.sent if m['t'] == 'preset'], [])

    def test_panel_knob_marks_scene_modified(self):
        self._save_scene()
        self.assertFalse(self.app.scene_state.public()['dirty'])
        r = self.client.post('/api/mug73/panel/send', json={'msgs': [{'t': 'p', 'v': {'cutoff': 0.4}}]})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertTrue(self.app.scene_state.public()['dirty'])


class SchemaTests(unittest.TestCase):

    def test_patch_from_state(self):
        block = mug73_link.patch_from_state(PATCH_A, 3)
        self.assertEqual(set(block), {'values', 'wheel', 'pattern', 'name', 'level_db'})
        ps.validate_mug73(block)
        self.assertIsNone(mug73_link.patch_from_state({'ok': False}))
        self.assertIsNone(mug73_link.patch_from_state(None))

    def test_bad_mug73_block_is_rejected(self):
        for bad in ({}, {'values': {}}, {'values': {'cutoff': 'alto'}}, {'values': {'a': 1}, 'wheel': 2},
                    {'values': {'a': 1}, 'altro': 1}):
            with self.assertRaises(ps.ContractError, msg=repr(bad)):
                ps.validate_mug73(bad)

    def test_normalize_folder(self):
        self.assertEqual(ps.normalize_folder(' Live / Set A '), 'Live/Set A')
        self.assertEqual(ps.normalize_folder(''), '')
        for bad in ('a//b', '..', 'a/..', 'x' * 41, 'a\\b', None, '/'.join('abcdefg')):
            self.assertIsNone(ps.normalize_folder(bad), repr(bad))


class FolderRouteTests(_MugCase):

    def _folders(self, method, kind, **body):
        return getattr(self.client, method)(f'/api/library/{kind}/folders', json=body)

    def _scene_folder(self, sid):
        scenes = self.client.get('/api/scenes').get_json()['scenes']
        return next(s['folder'] for s in scenes if s['id'] == sid)

    def test_create_save_into_move_rename_delete(self):
        self.assertEqual(self._folders('post', 'scenes', path='Concerti').status_code, 200)
        self.assertEqual(self._folders('post', 'scenes', path='Concerti/Estate').status_code, 200)
        self.assertEqual(self._code(self._folders('post', 'scenes', path='concerti')), 'NAME_EXISTS')
        self.assertEqual(self._code(self._folders('post', 'scenes', path='Manca/Sotto')), 'NOT_FOUND')

        sid = self._save_scene('Uno', folder='Concerti/Estate')['id']
        self.assertEqual(self._scene_folder(sid), 'Concerti/Estate')
        self.assertEqual(self._code(self.client.post('/api/scenes', json={'name': 'Due', 'folder': 'Nessuna'})),
                         'NOT_FOUND')

        self.assertEqual(self._code(self._folders('delete', 'scenes', path='Concerti')), 'FOLDER_NOT_EMPTY')
        r = self._folders('patch', 'scenes', path='Concerti', new_path='Live')
        self.assertEqual(r.get_json()['folders'], ['Live', 'Live/Estate'])
        self.assertEqual(self._scene_folder(sid), 'Live/Estate')
        self.assertEqual(self._code(self._folders('patch', 'scenes', path='Live', new_path='Live/Estate/X')),
                         'VALIDATION_FAILED')
        self.assertEqual(self._code(self._folders('delete', 'scenes', path='Live/Estate')), 'FOLDER_NOT_EMPTY')

        r = self.client.put('/api/library/scenes/place', json={'id': sid, 'folder': ''})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self._scene_folder(sid), '')
        self.assertEqual(self._folders('delete', 'scenes', path='Live/Estate').status_code, 200)
        self.assertEqual(self._folders('delete', 'scenes', path='Live').get_json()['folders'], [])

    def test_songs_have_their_own_folders(self):
        self._folders('post', 'songs', path='Bozze')
        pid = self._save_project('Idea', folder='Bozze')
        body = self.client.get('/api/projects').get_json()
        self.assertEqual(body['folders'], ['Bozze'])
        self.assertEqual(body['projects'][0]['folder'], 'Bozze')
        self.assertEqual(self.client.get('/api/scenes').get_json()['folders'], [])

        raw = self.client.get(f'/api/projects/{pid}/download').data
        r = self.client.post('/api/projects/upload', data={'file': (io.BytesIO(raw), 'x.matsynth.json'),
                                                           'name': 'Copia', 'folder': 'Bozze'})
        self.assertEqual(r.status_code, 201, r.get_json())
        folders = {p['name']: p['folder'] for p in self.client.get('/api/projects').get_json()['projects']}
        self.assertEqual(folders, {'Idea': 'Bozze', 'Copia': 'Bozze'})

        self.client.delete(f'/api/projects/{pid}')
        self.assertNotIn(pid, self.app._load_library()['folder_of']['songs'])
        self.assertEqual(self.client.put('/api/library/songs/place', json={'id': pid, 'folder': ''}).status_code, 404)
        self.assertEqual(self._folders('post', 'altro', path='X').status_code, 404)


if __name__ == '__main__':
    unittest.main()
