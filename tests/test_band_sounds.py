"""Suono delle parti della band (risposta, pad/piano, basso): scelta GM / traccia / motore, parte intera presa e
rimessa, GET /api/band/sounds, jam col suono usato."""

import time
import unittest
import unittest.mock

import mido

import helpers  # noqa: F401  (percorsi di import)
import midi_router
from test_persistence_app import _AppCase


class BandSoundsTests(_AppCase):

    def tearDown(self):
        self.client.post('/api/band/live', json={'on': False, 'instrument': None, 'answer': False, 'record': False,
                                                 'sounds': {'answer': None, 'inst': None, 'bass': None}})
        self.app._band_cfg['volumes'] = dict.fromkeys(self.app._PART_KEYS)
        super().tearDown()

    def post(self, **body):
        return self.client.post('/api/band/live', json=body)

    def sound(self, t):
        return self.app.router.get_part(t)['sound']

    def test_get_sounds_lists(self):
        with unittest.mock.patch.object(self.app, 'ENGINES', frozenset({'epiano', 'matdrum'})):
            self.app.daw.track_active[2] = True
            self.app.daw.track_active[9] = True
            body = self.client.get('/api/band/sounds').get_json()
        self.assertTrue(body['ok'])
        self.assertEqual(set(body['presets']), {'answer', 'inst', 'bass'})
        for lst in body['presets'].values():
            self.assertTrue(lst)
            for p in lst:
                self.assertEqual(set(p), {'id', 'kind', 'bank', 'program', 'label_key'})
                self.assertEqual((p['kind'], p['label_key']), ('gm', 'band.snd_' + p['id']))
        self.assertIn(33, [p['program'] for p in body['presets']['bass']])
        self.assertEqual(body['engines'], [{'alias': 'epiano', 'label': 'Piano elettrico'}])   # matdrum non e' una voce
        self.assertEqual([t['track'] for t in body['tracks']], [0, 2])                             # non la batteria
        self.assertEqual(set(body['tracks'][0]), {'track', 'name', 'label'})
        self.assertIsInstance(body['soundfont'], list)

    def test_volume_is_the_track_volume(self):
        vol = lambda **b: self.client.post('/api/band/volume', json=b)                              # noqa: E731
        cc7 = lambda t: self.app.router.get_part(t)['cc']['7']                                       # noqa: E731
        for bad in ({'part': 'x', 'value': 3}, {'part': 'bass', 'value': 128}, {'part': 'bass', 'value': True}, {}):
            self.assertEqual(vol(**bad).status_code, 400, bad)
        self.assertEqual(self.post(volumes={'drums': 3}).status_code, 400)
        self.assertEqual(vol(part='drums', value=81).get_json()['volumes']['drums'], 81)
        self.assertEqual(cc7(9), 81)                                      # la batteria: la traccia 10, anche a band spenta
        self.assertEqual(vol(part='bass', value=60).get_json()['volumes']['bass'], 60)
        before = self.app.router.get_part(1)
        body = self.post(on=True, answer=True, volumes={'answer': 44}).get_json()
        tb, ta = body['bass_part'], body['answer_part']
        self.assertEqual((cc7(tb), cc7(ta)), (60, 44))
        with unittest.mock.patch.object(self.app, 'save_part_debounced') as saved:
            vol(part='bass', value=70)
            self.assertEqual(cc7(tb), 70)
            self.client.get(f'/cc/{tb}/7/33')                             # il fader della traccia muove quello della Band
            self.assertFalse(saved.called)                                # parte in prestito: niente stato su disco
        self.assertEqual(self.client.get('/api/band/live').get_json()['volumes']['bass'], 33)
        self.post(sounds={'bass': {'kind': 'gm', 'bank': 0, 'program': 35}})
        self.assertEqual(cc7(tb), 33)                                     # cambiare suono non cambia il volume
        self.post(on=False)
        self.assertEqual(self.app.router.get_part(1)['cc'], before['cc'])
        body = self.post(on=True).get_json()
        self.assertEqual(cc7(body['bass_part']), 33)

    def test_validation(self):
        bad = [{'answer': 5}, {'answer': {'kind': 'xx'}}, {'bass': {'kind': 'gm', 'bank': 0, 'program': 200}},
               {'bass': {'kind': 'gm', 'bank': True, 'program': 1}}, {'inst': {'kind': 'track', 'track': 9}},
               {'inst': {'kind': 'track', 'track': 4}},                       # traccia non attiva
               {'answer': {'kind': 'engine', 'alias': 'nope'}}, {'zzz': None}]
        for sounds in bad:
            r = self.post(sounds=sounds)
            self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'), sounds)
            self.assertIn('field', r.get_json()['error']['details'])
        r = self.post(sounds='x')
        self.assertEqual(r.status_code, 400)
        r = self.post(sounds={'answer': {'kind': 'engine', 'alias': 'epiano'}})     # motore non installato qui
        self.assertEqual((r.status_code, self._code(r)), (409, 'ENGINE_UNAVAILABLE'))
        st = self.client.get('/api/band/live').get_json()
        self.assertEqual(st['sounds'], {'answer': None, 'inst': None, 'bass': None})

    def test_gm_sounds_and_restore_while_off_and_on(self):
        spec = {'kind': 'gm', 'bank': 0, 'program': 11}
        body = self.post(sounds={'answer': spec}).get_json()           # a band spenta: solo ricordato
        self.assertEqual((body['on'], body['sounds']['answer'], body['sound_labels']['answer']),
                         (False, spec, 'Vibraphone'))
        self.assertEqual(body['sound_labels']['bass'], 'Finger Bass')
        body = self.post(on=True, instrument='pad', answer=True,
                         sounds={'bass': {'kind': 'gm', 'bank': 0, 'program': 35}}).get_json()
        self.assertTrue(body['on'], body)
        tb, ti, ta = body['bass_part'], body['inst_part'], body['answer_part']
        orig = {t: self.app.router.get_part(t) for t in (tb, ti, ta)}      # (gia' sporchi: ricarico dopo lo spegnimento)
        self.assertEqual((self.sound(tb)['program'], self.sound(ti)['program'], self.sound(ta)['program']),
                         (35, 48, 11))
        # a band accesa: cambia subito, senza riavviarla; il predefinito del pad segue lo strumento
        bp = self.app._band_live['bp']
        body = self.post(sounds={'answer': {'kind': 'gm', 'bank': 0, 'program': 80}, 'bass': None}).get_json()
        self.assertIs(self.app._band_live['bp'], bp)
        self.assertEqual((self.sound(ta)['program'], self.sound(tb)['program']), (80, 33))
        self.post(instrument='piano')
        self.assertEqual(self.sound(ti)['program'], 0)
        self.post(sounds={'inst': {'kind': 'gm', 'bank': 0, 'program': 89}})
        self.assertEqual(self.sound(ti)['program'], 89)
        self.post(on=False)
        for t in (tb, ti, ta):
            self.assertEqual(self.app.router.get_part(t)['sound']['program'], midi_router.default_part(t)['sound']['program'])
            self.assertEqual(self.app.router.get_part(t), midi_router.default_part(t))
        self.assertTrue(all(orig[t]['destination']['kind'] == 'internal' for t in orig))

    def test_no_persistent_save_for_the_temporary_part(self):
        self.post(on=True, sounds={'bass': {'kind': 'gm', 'bank': 0, 'program': 36}})
        saved = []
        with unittest.mock.patch.object(self.app, 'save_part', side_effect=lambda p: saved.append(p)):
            self.post(sounds={'bass': {'kind': 'gm', 'bank': 0, 'program': 38}})
            self.post(on=False)
        self.assertEqual(saved, [])

    def test_track_copies_the_whole_part_and_restore(self):
        r = self.app.router
        src = r.get_part(3)
        src['sound'] = {'bank': 0, 'program': 19, 'name': 'Church'}
        r.apply_part(src, send='none')
        self.app.daw.track_active[3] = True
        body = self.post(on=True, sounds={'bass': {'kind': 'track', 'track': 3}}).get_json()
        self.assertTrue(body['on'], body)
        tb = body['bass_part']
        self.assertNotEqual(tb, 3)
        part = r.get_part(tb)
        self.assertEqual((part['destination']['kind'], part['sound']['program'], part['destination']['channel']),
                         ('internal', 19, midi_router.default_part(tb)['destination']['channel']))
        self.assertEqual(body['sound_labels']['bass'], 'Traccia 4')
        self.post(on=False)
        self.assertEqual(r.get_part(tb), midi_router.default_part(tb))
        self.assertEqual(r.get_part(3)['sound']['program'], 19)             # la traccia sorgente non si tocca

    def test_engine_part_taken_and_whole_part_restored(self):
        r = self.app.router
        with unittest.mock.patch.object(self.app, 'ENGINES', frozenset({'epiano'})):
            body = self.post(on=True, answer=True, sounds={'answer': {'kind': 'engine', 'alias': 'epiano'}}).get_json()
            self.assertTrue(body['on'], body)
            ta = body['answer_part']
            d = r.get_part(ta)['destination']
            self.assertEqual((d['kind'], d['device_alias'], d['channel']), ('external', 'epiano', ta))
            self.assertTrue(r.get_part(ta)['monitor'])                      # cosi' il gestore dei motori lo accende
            self.assertEqual(body['sound_labels']['answer'], 'Piano elettrico')
            # una traccia che usa gia' il motore si puo' copiare
            self.assertEqual(self.client.get('/api/band/sounds').get_json()['engines'][0]['alias'], 'epiano')
            self.post(on=False)
        self.assertEqual(r.get_part(ta), midi_router.default_part(ta))

    def test_engine_gone_at_start_gives_clear_error(self):
        with unittest.mock.patch.object(self.app, 'ENGINES', frozenset({'epiano'})):
            self.post(sounds={'answer': {'kind': 'engine', 'alias': 'epiano'}})
        r = self.post(on=True, answer=True)                                  # ENGINES e' di nuovo vuoto
        self.assertEqual((r.status_code, self._code(r)), (409, 'ENGINE_UNAVAILABLE'))
        self.assertIsNone(self.app._band_live['bp'])
        self.assertEqual([self.app._band_live[k] for k in ('bass', 'inst', 'answer')], [None] * 3)
        for t in range(16):
            self.assertEqual(self.app.router.get_part(t), midi_router.default_part(t))

    def test_jam_track_gets_the_band_sound(self):
        r = self.app.router
        body = self.post(on=True, bpm=240, record=True,
                         sounds={'bass': {'kind': 'gm', 'bank': 0, 'program': 39}}).get_json()
        tb = body['bass_part']
        for n in (48, 52, 55):
            self.app.router._band(mido.Message('note_on', note=n, velocity=90))
        time.sleep(1.0)
        self.post(on=False)                                                  # spenta: restore, poi la jam
        res = self.client.get('/api/band/live').get_json()['jam']
        self.assertTrue(res and res['ok'], res)
        dest = [x['channel'] for x in res['tracks']]
        self.assertTrue(any(r.get_part(c)['sound']['program'] == 39 for c in dest), dest)

    def test_jam_sounds_helper_applies_whole_part(self):
        r = self.app.router
        cur = r.get_part(5)
        want = self.app._band_jam_part(5, cur, dict(midi_router.default_part(2),
                                                    sound={'bank': 0, 'program': 39, 'name': None}))
        self.assertEqual((want['part_id'], want['sound']['program'], want['input']), (5, 39, cur['input']))
        ext = midi_router.merge_part_patch(midi_router.default_part(2), {
            'destination': {'kind': 'external', 'device_alias': 'epiano', 'channel': 2}, 'monitor': True})
        want = self.app._band_jam_part(5, cur, ext)
        self.assertEqual((want['destination']['device_alias'], want['destination']['channel']), ('epiano', 5))
        self.app._band_jam_sounds({5: want})
        self.assertEqual(r.get_part(5)['destination']['device_alias'], 'epiano')


if __name__ == '__main__':
    unittest.main()
