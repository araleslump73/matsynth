import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import mellotron_link
import mellotron_params
import mellotron_presets
from unittest import mock
from test_persistence_app import _AppCase

KNOBS = dict(mellotron_params.defaults(), attack=20, age=90, tape_a=4)


class MellotronPresetsPureTest(unittest.TestCase):
    def test_save_adds_then_same_name_replaces(self):
        items, nxt, e1, bad = mellotron_presets.save_user([], 1, '  My   preset ', KNOBS)
        self.assertIsNone(bad)
        self.assertEqual((e1['id'], e1['name'], nxt), (1, 'My preset', 2))
        items, nxt, e2, bad = mellotron_presets.save_user(items, nxt, 'MY PRESET', dict(KNOBS, attack=5))
        self.assertIsNone(bad)
        self.assertEqual((len(items), e2['id'], nxt, items[0]['values']['attack']), (1, 1, 2, 5))

    def test_numbers_are_never_reused(self):
        items, nxt, _e, _b = mellotron_presets.save_user([], 1, 'a', KNOBS)
        items, nxt, _e, _b = mellotron_presets.save_user(items, nxt, 'b', KNOBS)
        items = mellotron_presets.delete_user(items, 'u:2')
        items, nxt, e, _b = mellotron_presets.save_user(items, nxt, 'c', KNOBS)
        self.assertEqual(e['id'], 3)

    def test_bad_name_or_values_refused(self):
        self.assertIsNotNone(mellotron_presets.save_user([], 1, '   ', KNOBS)[3])
        self.assertIsNotNone(mellotron_presets.save_user([], 1, None, KNOBS)[3])
        self.assertIsNotNone(mellotron_presets.save_user([], 1, 'x', dict(KNOBS, age=200))[3])
        self.assertIsNotNone(mellotron_presets.save_user([], 1, 'x', {'attack': 1})[3])

    def test_limit_on_count(self):
        items, nxt = [], 1
        for i in range(mellotron_presets.MAX_USER):
            items, nxt, _e, _b = mellotron_presets.save_user(items, nxt, 'p%d' % i, KNOBS)
        self.assertIsNotNone(mellotron_presets.save_user(items, nxt, 'extra', KNOBS)[3])
        # ma si puo' ancora sovrascriverne uno
        self.assertIsNone(mellotron_presets.save_user(items, nxt, 'p0', dict(KNOBS, attack=1))[3])

    def test_listing_resolve_and_current(self):
        items, nxt, _e, _b = mellotron_presets.save_user([], 1, 'mio', KNOBS)
        lst = mellotron_presets.listing(items)
        self.assertEqual([p['id'] for p in lst][:6], ['violins', 'flute', 'choir', 'stchoir', 'brass', 'worn'])
        self.assertEqual(lst[-1], {'id': 'u:1', 'name': 'mio', 'values': KNOBS, 'user': True})
        self.assertFalse(lst[0]['user'])
        self.assertEqual(mellotron_presets.resolve('u:1', items)['values'], KNOBS)
        self.assertIsNone(mellotron_presets.resolve('u:9', items))
        self.assertIsNone(mellotron_presets.resolve('nope', items))
        self.assertEqual(mellotron_presets.resolve('flute', items)['id'], 'flute')
        self.assertEqual(mellotron_presets.current(KNOBS, items), 'u:1')
        self.assertEqual(mellotron_presets.current(mellotron_params.defaults(), items), 'violins')
        self.assertIsNone(mellotron_presets.current(dict(KNOBS, attack=1), items))

    def test_file_roundtrip_and_damaged_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'p.json')
            self.assertEqual(mellotron_presets.read_user(path), ([], 1))
            items, nxt, _e, _b = mellotron_presets.save_user([], 1, 'mio', KNOBS)
            mellotron_presets.write_user(path, items, nxt)
            with open(path, encoding='utf-8') as f:
                self.assertEqual(json.load(f)['format'], mellotron_presets.FORMAT)
            self.assertEqual(mellotron_presets.read_user(path), (items, 2))
            # voce con un comando sconosciuto o fuori scala: scartata
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'presets': [{'id': 1, 'name': 'ok', 'values': KNOBS},
                                       {'id': 2, 'name': 'no', 'values': dict(KNOBS, age=999)},
                                       {'id': 3, 'name': 'extra', 'values': dict(KNOBS, x=1)}]}, f)
            self.assertEqual([e['name'] for e in mellotron_presets.read_user(path)[0]], ['ok'])
            with open(path, 'w', encoding='utf-8') as f:
                f.write('{rotto')
            self.assertEqual(mellotron_presets.read_user(path), ([], 1))


class MellotronPresetsAppTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        a.mellotron_state = mellotron_link.MellotronState()
        self.sent = []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg.bytes())) or True)
        p.start()
        self.addCleanup(p.stop)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        q = mock.patch.object(a, 'MELLOTRON_PRESETS_FILE', os.path.join(d.name, 'mellotron_presets.json'))
        q.start()
        self.addCleanup(q.stop)

    def test_save_apply_delete(self):
        self.client.post('/api/mellotron', json={'changes': {'attack': 20, 'age': 90, 'tape_a': 4}})
        r = self.client.post('/api/mellotron/presets', json={'name': 'mypreset'})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual((body['id'], body['preset']), ('u:1', 'u:1'))
        self.assertEqual(body['presets'][-1]['name'], 'mypreset')

        # cambio le manopole: non e' piu' quel preset
        self.client.post('/api/mellotron', json={'changes': {'attack': 1}})
        self.assertIsNone(self.client.get('/api/mellotron').get_json()['preset'])
        # lo riapplico dall'elenco: un CC per comando, e torna in uso
        self.sent.clear()
        r = self.client.post('/api/mellotron', json={'preset': 'u:1'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(len(self.sent), len(mellotron_params.ORDER))
        self.assertEqual(self.client.get('/api/mellotron').get_json()['values']['attack'], 20)
        self.assertEqual(r.get_json()['preset'], 'u:1')

        # cancello: sparisce, e il numero non torna
        r = self.client.delete('/api/mellotron/presets/u:1')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('u:1', [p['id'] for p in r.get_json()['presets']])
        self.assertEqual(self.client.delete('/api/mellotron/presets/u:1').status_code, 404)
        self.assertEqual(self.client.post('/api/mellotron', json={'preset': 'u:1'}).status_code, 400)
        self.client.post('/api/mellotron/presets', json={'name': 'altro'})
        self.assertEqual(self.client.get('/api/mellotron').get_json()['presets'][-1]['id'], 'u:2')

    def test_bad_save_requests(self):
        for body in ({}, {'name': ''}, {'name': 3}):
            self.assertEqual(self.client.post('/api/mellotron/presets', json=body).status_code, 400, body)
        self.assertFalse(any(p['user'] for p in self.client.get('/api/mellotron').get_json()['presets']))

    def test_factory_presets_cannot_be_deleted(self):
        self.assertEqual(self.client.delete('/api/mellotron/presets/flute').status_code, 404)


if __name__ == '__main__':
    unittest.main()
