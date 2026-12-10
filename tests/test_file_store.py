"""Pannello File: cartelle vere sul disco per MIDI, audio e SoundFont (file_store.py e le route /api/library/...)."""
import json
import os
import shutil
import tempfile
import unittest

import helpers  # noqa: F401  (mette matsynth_web in sys.path)
import file_store as fs
import project_store as ps


def touch(path, data=b'x'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


class PureTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='matsynth_fs_')
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_norm_and_abs_path_refuse_escapes(self):
        self.assertEqual(fs.norm_rel(' Rock / a.mid '), 'Rock/a.mid')
        for bad in ('../x', 'a/../b', '/etc', 'a\\b', '.hidden', 'a//b', 'a\nb', None, ''):
            self.assertIsNone(fs.norm_rel(bad), bad)
        self.assertEqual(fs.norm_rel('', allow_root=True), '')
        outside = tempfile.mkdtemp(prefix='matsynth_out_')
        self.addCleanup(shutil.rmtree, outside, True)
        os.symlink(outside, os.path.join(self.root, 'link'))
        self.assertIsNone(fs.abs_path(self.root, 'link/x.mid'))
        self.assertIsNone(fs.abs_path(self.root, 'drumkits/k.sf2', reserved=('drumkits',)))
        self.assertTrue(fs.abs_path(self.root, 'Rock/a.mid').endswith('Rock/a.mid'))

    def test_list_tree_skips_hidden_reserved_and_other_types(self):
        touch(os.path.join(self.root, 'a.sf2'))
        touch(os.path.join(self.root, 'Piani', 'Grand.sf2'))
        touch(os.path.join(self.root, 'Piani', 'note.txt'))
        touch(os.path.join(self.root, 'drumkits', 'kit.sf2'))
        touch(os.path.join(self.root, '.upload.part'))
        touch(os.path.join(self.root, '.nascosta', 'x.sf2'))
        tree = fs.list_tree(self.root, ('.sf2',), ('drumkits',))
        self.assertEqual(tree['folders'], ['Piani'])
        self.assertEqual([i['id'] for i in tree['items']], ['a.sf2', 'Piani/Grand.sf2'])
        self.assertEqual(tree['items'][1]['folder'], 'Piani')
        self.assertEqual(tree['items'][1]['name'], 'Grand.sf2')

    def test_folders_and_items(self):
        touch(os.path.join(self.root, 'a.mid'))
        fs.make_dir(self.root, 'Rock')
        with self.assertRaises(ps.StoreError) as c:
            fs.make_dir(self.root, 'Rock')
        self.assertEqual(c.exception.code, 'NAME_EXISTS')
        with self.assertRaises(ps.StoreError) as c:
            fs.make_dir(self.root, 'Manca/Sotto')
        self.assertEqual(c.exception.code, 'NOT_FOUND')
        self.assertEqual(fs.move_item(self.root, 'a.mid', 'Rock', ('.mid',)), 'Rock/a.mid')
        self.assertEqual(fs.rename_item(self.root, 'Rock/a.mid', 'Intro', ('.mid',)), 'Rock/Intro.mid')
        touch(os.path.join(self.root, 'Intro.mid'))
        with self.assertRaises(ps.StoreError) as c:
            fs.move_item(self.root, 'Intro.mid', 'Rock', ('.mid',))       # mai sopra un file esistente
        self.assertEqual(c.exception.code, 'NAME_EXISTS')
        self.assertEqual(fs.rename_item(self.root, 'Intro.mid', 'x.wav', ('.mid',)), 'x.wav.mid')   # tipo invariato
        with self.assertRaises(ps.StoreError) as c:
            fs.rename_item(self.root, 'x.wav.mid', '.mid', ('.mid',))
        self.assertEqual(c.exception.code, 'VALIDATION_FAILED')
        with self.assertRaises(ps.StoreError) as c:
            fs.remove_dir(self.root, 'Rock')
        self.assertEqual(c.exception.code, 'FOLDER_NOT_EMPTY')
        with self.assertRaises(ps.StoreError):
            fs.move_dir(self.root, 'Rock', 'Rock/Dentro')
        fs.make_dir(self.root, 'Live')
        fs.move_dir(self.root, 'Rock', 'Live/Rock')
        self.assertTrue(os.path.isfile(os.path.join(self.root, 'Live', 'Rock', 'Intro.mid')))
        fs.make_dir(self.root, 'Vuota')
        fs.remove_dir(self.root, 'Vuota')
        self.assertFalse(os.path.exists(os.path.join(self.root, 'Vuota')))

    def test_resolve(self):
        known = ['a.sf2', 'Piani/Grand.sf2', 'X/dup.sf2', 'Y/dup.sf2']
        self.assertEqual(fs.resolve('a.sf2', known), 'a.sf2')
        self.assertEqual(fs.resolve('Grand.sf2', known), 'Piani/Grand.sf2')
        self.assertEqual(fs.resolve('Vecchia/Grand.sf2', known), 'Piani/Grand.sf2')
        self.assertIsNone(fs.resolve('dup.sf2', known))           # ambiguo
        self.assertIsNone(fs.resolve('manca.sf2', known))

    def test_sound_accepts_relative_soundfont_path(self):
        check = ps.valid_sf_file
        self.assertTrue(check('Grand.sf2'))
        self.assertTrue(check('Piani/Grand.sf2'))
        for bad in ('../x.sf2', '/x.sf2', 'a//b.sf2', 'a\\b.sf2', ''):
            self.assertFalse(check(bad), bad)


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_fsapi_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.app.send_fluid = lambda *a, **k: ''
        self.client = self.app.app.test_client()

    def tree(self, kind):
        return self.client.get(f'/api/library/{kind}').get_json()

    def test_midi_folders_move_and_load_paths(self):
        touch(os.path.join(self.app.MIDI_DIR, 'a.mid'), b'MThd')
        self.assertTrue(self.client.post('/api/library/midi/folders', json={'path': 'Rock'}).get_json()['ok'])
        body = self.client.put('/api/library/midi/place', json={'id': 'a.mid', 'folder': 'Rock'}).get_json()
        self.assertEqual(body['id'], 'Rock/a.mid')
        self.assertEqual([i['id'] for i in self.tree('midi')['items']], ['Rock/a.mid'])
        self.assertEqual([f['filename'] for f in self.client.get('/api/daw/midi/list').get_json()], ['Rock/a.mid'])
        r = self.client.get('/api/daw/midi/download/Rock/a.mid')
        self.assertEqual(r.status_code, 200)
        r.close()
        self.assertEqual(self.client.get('/api/daw/midi/download/../last_state.json').status_code, 404)
        body = self.client.patch('/api/library/midi/item', json={'id': 'Rock/a.mid', 'name': 'b'}).get_json()
        self.assertEqual(body['id'], 'Rock/b.mid')
        r = self.client.delete('/api/library/midi/folders', json={'path': 'Rock'})
        self.assertEqual(r.get_json()['error']['code'], 'FOLDER_NOT_EMPTY')
        self.assertEqual(self.client.delete('/api/daw/midi/delete/Rock/b.mid').status_code, 200)
        self.assertTrue(self.client.delete('/api/library/midi/folders', json={'path': 'Rock'}).get_json()['ok'])

    def test_audio_subfolder_files_and_upload(self):
        touch(os.path.join(self.app.AUDIO_DIR, 'Mix', 'a.wav'), b'RIFFxxxxWAVE')
        self.assertEqual([f['filename'] for f in self.client.get('/api/audio_files').get_json()['files']],
                         ['Mix/a.wav'])
        r = self.client.get('/api/audio_files/Mix/a.wav')
        self.assertEqual(r.status_code, 200)
        r.close()
        r = self.client.put('/api/library/audio/upload?name=Take 1.wav&folder=Mix', data=b'RIFFxxxxWAVEdata',
                            content_type='application/octet-stream')
        self.assertEqual((r.status_code, r.get_json()['id']), (201, 'Mix/Take_1.wav'))
        r = self.client.put('/api/library/audio/upload?name=x.wav', data=b'not a wave file',
                            content_type='application/octet-stream')
        self.assertEqual(r.get_json()['error']['code'], 'VALIDATION_FAILED')
        self.assertEqual(sorted(i['id'] for i in self.tree('audio')['items']), ['Mix/Take_1.wav', 'Mix/a.wav'])

    def test_soundfont_move_rewrites_references(self):
        sf2 = self.app.SF2_DIR
        touch(os.path.join(sf2, 'Grand.sf2'))
        touch(os.path.join(sf2, 'drumkits', 'kit.sf2'))
        scene = {'format': 'matsynth-scene', 'soundfont': {'file': 'Grand.sf2'}}
        legacy = {'name': 'old', 'font': 'Grand.sf2'}
        project = {'sound': {'soundfont': {'file': 'Grand.sf2'}}}
        other = {'soundfont': {'file': 'Altro.sf2'}}
        for path, doc in ((os.path.join(self.app.PRESETS_DIR, 's1.json'), scene),
                          (os.path.join(self.app.PRESETS_DIR, 's2.json'), legacy),
                          (os.path.join(self.app.PRESETS_DIR, 's3.json'), other),
                          (os.path.join(self.app.PROJECTS_DIR, 'p1' + ps.PROJECT_SUFFIX), project)):
            with open(path, 'w') as f:
                json.dump(doc, f)
        self.app.save_state('font', 'Grand.sf2')
        self.app.sf_state.finish('loaded', 'Grand.sf2', 1)
        self.assertEqual(self.tree('soundfonts')['folders'], [])            # drumkits riservata
        refs = self.client.get('/api/library/soundfonts/refs?path=Grand.sf2').get_json()['refs']
        self.assertEqual(refs, {'scenes': 2, 'projects': 1})
        self.client.post('/api/library/soundfonts/folders', json={'path': 'Piani'})
        body = self.client.put('/api/library/soundfonts/place', json={'id': 'Grand.sf2', 'folder': 'Piani'}).get_json()
        self.assertEqual(body['id'], 'Piani/Grand.sf2')

        def read(d, name):
            with open(os.path.join(d, name)) as f:
                return json.load(f)
        self.assertEqual(read(self.app.PRESETS_DIR, 's1.json')['soundfont']['file'], 'Piani/Grand.sf2')
        self.assertEqual(read(self.app.PRESETS_DIR, 's2.json')['font'], 'Piani/Grand.sf2')
        self.assertEqual(read(self.app.PRESETS_DIR, 's3.json')['soundfont']['file'], 'Altro.sf2')
        self.assertEqual(read(self.app.PROJECTS_DIR, 'p1' + ps.PROJECT_SUFFIX)['sound']['soundfont']['file'],
                         'Piani/Grand.sf2')
        self.assertEqual(self.app.get_last_state()['font'], 'Piani/Grand.sf2')
        self.assertEqual(self.app.sf_state.loaded_file(), 'Piani/Grand.sf2')
        # cartella rinominata: tutti i font dentro cambiano percorso
        self.client.patch('/api/library/soundfonts/folders', json={'path': 'Piani', 'new_path': 'Pianoforti'})
        self.assertEqual(self.app.sf_state.loaded_file(), 'Pianoforti/Grand.sf2')
        self.assertEqual(read(self.app.PRESETS_DIR, 's1.json')['soundfont']['file'], 'Pianoforti/Grand.sf2')
        self.assertEqual(self.client.get('/api/soundfonts').get_json()['files'], ['Pianoforti/Grand.sf2'])

    def test_soundfont_resolve_by_name_and_upload_in_folder(self):
        touch(os.path.join(self.app.SF2_DIR, 'Piani', 'Grand.sf2'))
        self.assertEqual(self.app._sf_resolve('Grand.sf2'), 'Piani/Grand.sf2')
        self.assertIsNone(self.app._sf_resolve('Manca.sf2'))
        data = b'RIFF' + (8).to_bytes(4, 'little') + b'sfbk' + b'\0' * 4
        r = self.client.post('/api/soundfonts/Nuovo.sf2?folder=Piani', data=data,
                             content_type='application/octet-stream')
        self.assertEqual((r.status_code, r.get_json()['file']), (201, 'Piani/Nuovo.sf2'))
        self.assertEqual(self.client.delete('/api/soundfonts/Piani/Nuovo.sf2').status_code, 200)


if __name__ == '__main__':
    unittest.main()
