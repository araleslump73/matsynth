import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import matdrum_link
import matdrum_params
import matdrum_presets
from unittest import mock
from test_persistence_app import _AppCase

def _knobs(**snare):
    st = matdrum_params.normalize({'pieces': {'snare': dict({'vol': 0.6, 'eq': {'on': True, 'p': [0.5] * 18}}, **snare)},
                                   'bus': {'comp': {'on': True}}})
    return st


KNOBS = _knobs()                       # stato intero: un preset ne tiene solo pezzi e bus


SOUND = matdrum_params.snapshot(KNOBS)


class MatdrumPresetsPureTest(unittest.TestCase):
    def test_save_adds_then_same_name_replaces(self):
        items, nxt, e1, bad = matdrum_presets.save_user([], 1, '  My   preset ', KNOBS)
        self.assertIsNone(bad)
        self.assertEqual((e1['id'], e1['name'], nxt), (1, 'My preset', 2))
        self.assertEqual(set(e1['values']), {'pieces', 'bus'})            # niente kit ne' modalita'
        items, nxt, e2, bad = matdrum_presets.save_user(items, nxt, 'MY PRESET', _knobs(pan=0.1))
        self.assertIsNone(bad)
        self.assertEqual((len(items), e2['id'], nxt, items[0]['values']['pieces']['snare']['pan']), (1, 1, 2, 0.1))

    def test_numbers_are_never_reused(self):
        items, nxt, _e, _b = matdrum_presets.save_user([], 1, 'a', KNOBS)
        items, nxt, _e, _b = matdrum_presets.save_user(items, nxt, 'b', KNOBS)
        items = matdrum_presets.delete_user(items, 'u:2')
        items, nxt, e, _b = matdrum_presets.save_user(items, nxt, 'c', KNOBS)
        self.assertEqual(e['id'], 3)

    def test_bad_name_or_values_refused(self):
        self.assertIsNotNone(matdrum_presets.save_user([], 1, '   ', KNOBS)[3])
        self.assertIsNotNone(matdrum_presets.save_user([], 1, None, KNOBS)[3])
        self.assertIsNotNone(matdrum_presets.save_user([], 1, 'x', {'pieces': {'kick': {'vol': 3}}, 'bus': {}})[3])
        self.assertIsNotNone(matdrum_presets.save_user([], 1, 'x', {'kit': 1})[3])

    def test_limit_on_count(self):
        items, nxt = [], 1
        for i in range(matdrum_presets.MAX_USER):
            items, nxt, _e, _b = matdrum_presets.save_user(items, nxt, 'p%d' % i, KNOBS)
        self.assertIsNotNone(matdrum_presets.save_user(items, nxt, 'extra', KNOBS)[3])
        # ma si puo' ancora sovrascriverne uno
        self.assertIsNone(matdrum_presets.save_user(items, nxt, 'p0', _knobs(pan=0.2))[3])

    def test_listing_resolve_and_current(self):
        items, nxt, _e, _b = matdrum_presets.save_user([], 1, 'mio', KNOBS)
        lst = matdrum_presets.listing(items)
        self.assertEqual([p['id'] for p in lst][:5], ['naturale', 'rock', 'jazz', 'pop_secco', 'parallela_ny'])
        self.assertEqual(lst[-1], {'id': 'u:1', 'name': 'mio', 'kit': None, 'values': SOUND, 'user': True})
        self.assertFalse(lst[0]['user'])
        self.assertEqual(matdrum_presets.resolve('u:1', items)['values'], SOUND)
        self.assertIsNone(matdrum_presets.resolve('u:9', items))
        self.assertIsNone(matdrum_presets.resolve('nope', items))
        self.assertEqual(matdrum_presets.resolve('rock', items)['id'], 'rock')
        self.assertEqual(matdrum_presets.current(KNOBS, items), 'u:1')
        self.assertEqual(matdrum_presets.current(dict(KNOBS, kit=3, mode='static'), items), 'u:1')   # kit e modalita' non contano
        self.assertEqual(matdrum_presets.current(matdrum_params.defaults(), items), 'naturale')
        self.assertIsNone(matdrum_presets.current(_knobs(pan=0.9), items))

    def test_file_roundtrip_and_damaged_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'p.json')
            self.assertEqual(matdrum_presets.read_user(path), ([], 1))
            items, nxt, _e, _b = matdrum_presets.save_user([], 1, 'mio', KNOBS)
            matdrum_presets.write_user(path, items, nxt)
            with open(path, encoding='utf-8') as f:
                self.assertEqual(json.load(f)['format'], matdrum_presets.FORMAT)
            self.assertEqual(matdrum_presets.read_user(path), (items, 2))
            # voce con un valore fuori scala, un pezzo mancante o una chiave in piu': scartata
            bad_scale = json.loads(json.dumps(SOUND))
            bad_scale['pieces']['kick']['vol'] = 9
            missing = json.loads(json.dumps(SOUND))
            del missing['pieces']['perc']
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'presets': [{'id': 1, 'name': 'ok', 'values': SOUND},
                                       {'id': 2, 'name': 'no', 'values': bad_scale},
                                       {'id': 3, 'name': 'manca', 'values': missing},
                                       {'id': 4, 'name': 'extra', 'values': dict(SOUND, kit=1)}]}, f)
            self.assertEqual([e['name'] for e in matdrum_presets.read_user(path)[0]], ['ok'])
            with open(path, 'w', encoding='utf-8') as f:
                f.write('{rotto')
            self.assertEqual(matdrum_presets.read_user(path), ([], 1))


class MatdrumPresetsAppTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        a.matdrum_state = matdrum_link.MatdrumState()
        self.sent = []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg)) or True)
        p.start()
        self.addCleanup(p.stop)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        q = mock.patch.object(a, 'MATDRUM_PRESETS_FILE', os.path.join(d.name, 'matdrum_presets.json'))
        q.start()
        self.addCleanup(q.stop)

    def test_save_apply_delete(self):
        self.client.post('/api/matdrum', json={'changes': {'pieces': {'snare': {'pan': 0.2, 'send': 0.4}}}})
        r = self.client.post('/api/matdrum/presets', json={'name': 'mypreset'})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual((body['id'], body['preset']), ('u:1', 'u:1'))
        self.assertEqual(body['presets'][-1]['name'], 'mypreset')

        # cambio qualcosa: non e' piu' quel preset
        self.client.post('/api/matdrum', json={'changes': {'pieces': {'snare': {'pan': 0.9}}}})
        self.assertIsNone(self.client.get('/api/matdrum').get_json()['preset'])
        # lo riapplico dall'elenco: solo la differenza, e torna in uso
        self.sent.clear()
        r = self.client.post('/api/matdrum', json={'preset': 'u:1'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.client.get('/api/matdrum').get_json()['values']['pieces']['snare']['pan'], 0.2)
        self.assertEqual(r.get_json()['preset'], 'u:1')

        # cancello: sparisce, e il numero non torna
        r = self.client.delete('/api/matdrum/presets/u:1')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('u:1', [p['id'] for p in r.get_json()['presets']])
        self.assertEqual(self.client.delete('/api/matdrum/presets/u:1').status_code, 404)
        self.assertEqual(self.client.post('/api/matdrum', json={'preset': 'u:1'}).status_code, 400)
        self.client.post('/api/matdrum/presets', json={'name': 'altro'})
        self.assertEqual(self.client.get('/api/matdrum').get_json()['presets'][-1]['id'], 'u:2')

    def test_bad_save_requests(self):
        for body in ({}, {'name': ''}, {'name': 3}):
            self.assertEqual(self.client.post('/api/matdrum/presets', json=body).status_code, 400, body)
        self.assertFalse(any(p['user'] for p in self.client.get('/api/matdrum').get_json()['presets']))

    def test_factory_presets_cannot_be_deleted(self):
        self.assertEqual(self.client.delete('/api/matdrum/presets/rock').status_code, 404)


if __name__ == '__main__':
    unittest.main()


class MatdrumPerKitTest(unittest.TestCase):
    """Ogni kit ha il suo suono: preset tuoi legati al kit, preset di fabbrica con i volumi del kit."""

    def test_user_presets_belong_to_their_kit(self):
        vals = matdrum_params.defaults()
        vals['pieces']['kick']['vol'] = 0.5
        user, nxt, a, _ = matdrum_presets.save_user([], 1, 'Mia', vals, 'pearl')
        user, nxt, b, _ = matdrum_presets.save_user(user, nxt, 'Mia', vals, 'drs')     # stesso nome, altro kit
        self.assertEqual((a['id'], b['id'], len(user)), (1, 2, 2))
        old = {'id': 9, 'name': 'Vecchio', 'values': matdrum_params.snapshot(vals)}          # senza kit: vale per tutti
        user = user + [matdrum_presets.clean_user(old)]
        ids = lambda kit: [p['id'] for p in matdrum_presets.listing(user, kit) if p['user']]
        self.assertEqual(ids('pearl'), ['u:1', 'u:9'])
        self.assertEqual(ids('zeppelin'), ['u:9'])
        self.assertEqual(matdrum_presets.resolve('u:2', user)['kit'], 'drs')
        self.assertEqual(matdrum_presets.current(vals, user, 'drs'), 'u:2')
        self.assertEqual(matdrum_presets.clean_user(dict(old, kit='pearl'))['kit'], 'pearl')

    def test_factory_volumes_per_kit(self):
        with mock.patch.dict(matdrum_params.FACTORY_VOLS, {'k1': {'rock': {'kick': 0.7}}}):
            self.assertEqual(matdrum_params.preset('rock', 'k1')['values']['pieces']['kick']['vol'], 0.7)
            base = matdrum_params.preset('rock')['values']['pieces']['kick']['vol']
            self.assertEqual(matdrum_params.preset('rock', 'k2')['values']['pieces']['kick']['vol'], base)
            v = matdrum_params.defaults()
            v.update(matdrum_params.preset('rock', 'k1')['values'])
            self.assertEqual(matdrum_params.current_preset(v, 'k1'), 'rock')
            self.assertIsNone(matdrum_params.current_preset(v, 'k2'))
        for kit in ('pearl', 'drs', 'zeppelin'):     # tutti i kit nostri hanno i volumi tarati di ogni preset
            self.assertEqual(set(matdrum_params.FACTORY_VOLS[kit]), set(matdrum_params.FACTORY_TARGETS))

    def test_kit_sounds_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 's.json')
            self.assertEqual(matdrum_presets.read_kit_sounds(path), {})
            snap = matdrum_params.snapshot(matdrum_params.defaults())
            matdrum_presets.write_kit_sounds(path, {'pearl': snap, 'rotto': {'pieces': 3}})
            self.assertEqual(matdrum_presets.read_kit_sounds(path), {'pearl': snap})


class MatdrumPerKitAppTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        a.matdrum_state = matdrum_link.MatdrumState()
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: True)
        p.start()
        self.addCleanup(p.stop)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for kit in ('drs', 'pearl'):
            os.makedirs(os.path.join(d.name, 'kits', kit))
            open(os.path.join(d.name, 'kits', kit, 'kit.idx'), 'w').close()
        for patch in (mock.patch.object(a, 'MATDRUM_PRESETS_FILE', os.path.join(d.name, 'p.json')),
                      mock.patch.object(a, 'MATDRUM_KIT_SOUNDS_FILE', os.path.join(d.name, 's.json')),
                      mock.patch.object(matdrum_link, 'KITS_DIR', os.path.join(d.name, 'kits'))):
            patch.start()
            self.addCleanup(patch.stop)

    def vals(self):
        return self.client.get('/api/matdrum').get_json()['values']

    def test_each_kit_keeps_its_sound(self):
        self.client.post('/api/matdrum', json={'changes': {'pieces': {'kick': {'vol': 0.5}}}})
        self.client.post('/api/matdrum', json={'changes': {'kit': 1}})
        v = self.vals()
        self.assertEqual((v['kit'], v['pieces']['kick']['vol']), (1, matdrum_params.defaults()['pieces']['kick']['vol']))
        self.client.post('/api/matdrum', json={'changes': {'pieces': {'snare': {'vol': 0.6}}}})
        self.client.post('/api/matdrum', json={'changes': {'kit': 0}})
        v = self.vals()
        self.assertEqual((v['pieces']['kick']['vol'], v['pieces']['snare']['vol']),
                         (0.5, matdrum_params.defaults()['pieces']['snare']['vol']))
        self.client.post('/api/matdrum', json={'changes': {'kit': 1}})
        self.assertEqual(self.vals()['pieces']['snare']['vol'], 0.6)

    def test_user_preset_lists_with_its_kit_and_brings_it(self):
        self.client.post('/api/matdrum', json={'changes': {'kit': 1}})
        self.client.post('/api/matdrum', json={'changes': {'pieces': {'kick': {'vol': 0.5}}}})
        r = self.client.post('/api/matdrum/presets', json={'name': 'Mia'}).get_json()
        self.assertEqual(r['presets'][-1]['kit'], 'pearl')
        self.client.post('/api/matdrum', json={'changes': {'kit': 0}})
        body = self.client.get('/api/matdrum').get_json()
        self.assertNotIn('u:1', [p['id'] for p in body['presets']])
        body = self.client.post('/api/matdrum', json={'preset': 'u:1'}).get_json()
        self.assertEqual((body['values']['kit'], body['preset']), (1, 'u:1'))
