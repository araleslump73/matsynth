"""API degli effetti (/api/fx, nessun JACK, nessun matfx) e loro passaggio nel progetto (`sound.fx`)."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

import helpers


class FxApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_fx_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.app._fx_live['list'] = None
        self.client = self.app.app.test_client()
        self.params, self.levels, self.applied = [], [], []
        fl = self.app.fx_link
        for target, name, repl in (
                (fl, 'send_params', lambda inst, **k: self.params.append((inst['id'], dict(inst['params']))) or True),
                (fl, 'send_level', lambda i, s, lv, **k: self.levels.append((i, s, lv)) or True),
                (self.app.jack_routes, 'fx_available', lambda *a, **k: True),
                (self.app.jack_routes, 'apply', lambda r, **kw: self.applied.append((r, kw)) or {})):
            p = mock.patch.object(target, name, repl)
            p.start()
            self.addCleanup(p.stop)

    def _state(self):
        with open(self.app.STATE_FILE, encoding='utf-8') as f:
            return json.load(f)

    def _write(self, d):
        with open(self.app.STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(d, f)

    def _ids(self, body):
        return [i['id'] for i in body['instances']]

    def test_get_defaults_come_from_the_legacy_state(self):
        b = self.client.get('/api/fx').get_json()
        self.assertEqual(self._ids(b), ['eq1', 'rev1'])
        self.assertEqual((b['available'], b['max'], b['max_db']), (True, 16, 12))
        self._write({'eq': {'low': 4}, 'reverb': {'enabled': True}})
        b = self.client.get('/api/fx').get_json()
        self.assertEqual((b['instances'][0]['params']['b1_gain'], b['instances'][1]['on']), (0.5, True))      # l'EQ multibanda parte piatto: i vecchi dB non passano
        self.assertNotIn('fx', self._state())                            # leggere non scrive

    def test_pedals_add_update_and_types_in_body(self):
        b = self.client.get('/api/fx').get_json()
        self.assertEqual(set(b['types']), {'eq', 'rev', 'comp', 'drive', 'cab', 'chorus', 'phaser', 'trem', 'delay', 'amp', 'peq', 'gate', 'flanger', 'wah'})
        self.assertGreater(b['budget'], b['load'])
        r = self.client.post('/api/fx', json={'type': 'delay', 'mode': 'send'}).get_json()
        self.assertEqual(r['added'], 'delay1')
        r = self.client.post('/api/fx/delay1', json={'params': {'time': 0.6, 'pingpong': 1}, 'save': False})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.params[-1][0], 'delay1')
        self.assertEqual(self.params[-1][1]['time'], 0.6)
        self.assertEqual(self.client.post('/api/fx/delay1', json={'params': {'time': 7}}).status_code, 400)
        self.assertEqual(self.client.post('/api/fx', json={'type': 'drive', 'mode': 'send'}).status_code, 400)
        self.assertEqual(self.client.post('/api/fx', json={'type': 'chorusx'}).status_code, 400)

    def test_delay_sync_roundtrip_and_resync_on_bpm_change(self):
        self.client.post('/api/fx', json={'type': 'delay', 'mode': 'send'})
        r = self.client.post('/api/fx/delay1', json={'sync': '1/8'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(next(i for i in r.get_json()['instances'] if i['id'] == 'delay1')['sync'], '1/8')
        self.assertEqual(next(i for i in self._state()['fx']['instances'] if i['id'] == 'delay1')['sync'], '1/8')
        self.assertEqual(self.client.post('/api/fx/delay1', json={'sync': 'pippo'}).status_code, 400)
        self.client.post('/api/fx', json={'type': 'comp'})
        self.assertEqual(self.client.post('/api/fx/comp1', json={'sync': '1/4'}).status_code, 400)
        self.assertEqual(self.app.fx_link.params_text(next(i for i in self.app._fx_current_list() if i['id'] == 'delay1')).split()[0],
                         '%g' % self.app.fx_types.sync_time('1/8', self.app.daw.bpm))

    def test_guitar_chain_takes_the_guitar_off_the_eq_and_ends_in_it(self):
        self._write({'cguitar': True, 'audio_routes': {'cguitar': ['1,2']}, 'fx': {'v': 2, 'instances': [
            {'id': 'eq2', 'type': 'eq', 'mode': 'insert', 'on': True, 'sources': ['mug73', 'cguitar'], 'out': '1,2'}]}})
        r = self.client.post('/api/fx/chain', json={'chain': 'crunch'})
        self.assertEqual(r.status_code, 200, r.get_json())
        by = {i['id']: i for i in r.get_json()['fx']['instances']}
        self.assertEqual(by['eq2']['sources'], ['mug73'])
        self.assertEqual(by['delay1']['out'], 'fx:eq2')
        self.assertEqual(self._state()['audio_routes']['cguitar'], ['1,2'])

    def test_guitar_chain_creates_pedals_and_keeps_guitar_routed(self):
        self._write({'cguitar': True, 'audio_routes': {'cguitar': ['1,2']}})
        r = self.client.post('/api/fx/chain', json={'chain': 'crunch'})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual(body['added'], ['gate1', 'comp1', 'drive1', 'cab1', 'chorus1', 'delay1'])
        by = {i['id']: i for i in body['fx']['instances']}
        self.assertEqual(by['gate1']['sources'], ['cguitar'])
        self.assertEqual(by['gate1']['out'], 'fx:comp1')
        self.assertEqual((by['comp1']['out'], by['drive1']['out'], by['cab1']['out'], by['chorus1']['out'], by['delay1']['out']),
                         ('fx:drive1', 'fx:cab1', 'fx:chorus1', 'fx:delay1', 'fx:eq1'))
        self.assertEqual([i for i in ('gate1', 'comp1', 'drive1', 'cab1', 'chorus1', 'delay1') if by[i]['on']], ['gate1', 'comp1', 'drive1', 'cab1'])
        self.assertEqual(by['gate1']['params']['range'], 1.0)             # preset "Chitarra distorta"
        self.assertEqual(by['drive1']['params']['gain'], 0.4)             # preset di fabbrica "crunch"
        self.assertEqual(self._state()['audio_routes']['cguitar'], ['1,2'])
        self.assertTrue(self.applied)
        # una seconda catena non entra: oltre i limiti per tipo (comp/drive/... al massimo 2) o il budget
        self.assertEqual(self.client.post('/api/fx/chain', json={'chain': 'nonesiste'}).status_code, 400)
        self.assertEqual(self.client.post('/api/fx/chain', json={}).status_code, 400)

    def test_comp_meter(self):
        self.client.post('/api/fx', json={'type': 'comp'})
        with mock.patch.object(self.app.fx_link, 'query_gr', lambda i, **k: -4.5):
            self.client.post('/api/fx/comp1', json={'on': False})
            self.assertEqual(self.client.get('/api/fx/comp1/meter').get_json()['gr'], None)       # spento
            self.client.post('/api/fx/comp1', json={'on': True})
            self.assertEqual(self.client.get('/api/fx/comp1/meter').get_json()['gr'], -4.5)
        self.assertEqual(self.client.get('/api/fx/eq1/meter').status_code, 400)
        self.assertEqual(self.client.get('/api/fx/zz9/meter').status_code, 404)

    def test_meters_are_pushed_to_subscribers_until_they_expire(self):
        self.client.post('/api/fx', json={'type': 'comp'})
        sio = self.app.socketio.test_client(self.app.app)
        with mock.patch.object(self.app.fx_link, 'query_gr', lambda i, **k: -4.5), \
                mock.patch.object(self.app.master_link, 'query', lambda **k: {'on': True}), \
                mock.patch.object(self.app, 'METER_S', 0.02), mock.patch.object(self.app, 'METER_TTL', 0.3):
            self.client.post('/api/fx/comp1', json={'on': True})
            sio.get_received()
            sio.emit('meters_sub', {'ids': ['master', 'comp1', 'zz9', 7]})
            time.sleep(0.15)
            got = [m['args'][0] for m in sio.get_received() if m['name'] == 'meters']
            self.assertEqual(got[0], {'master': {'on': True}, 'comp1': -4.5, 'zz9': None})
            time.sleep(0.5)                                             # scaduta: il thread si ferma
            self.assertEqual((self.app._meter_subs, self.app._meter_task), ({}, None))
            sio.get_received()
            sio.emit('meters_sub', None)
            time.sleep(0.1)
            self.assertEqual(sio.get_received(), [])

    def test_drag_sends_but_does_not_write_then_final_saves(self):
        self._write({'mug73': False})
        r = self.client.post('/api/fx/eq1', json={'params': {'b1_gain': 0.7}, 'save': False})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.params[-1][0], 'eq1')
        self.assertEqual(self.params[-1][1]['b1_gain'], 0.7)
        self.assertEqual(len(self.params[-1][1]), 18)
        self.assertNotIn('fx', self._state())                            # nessuna scrittura durante il trascinamento
        self.assertNotIn('available', r.get_json())                      # e nessun client JACK aperto a ogni passo
        self.client.post('/api/fx/eq1', json={'params': {'b2_gain': 0.4}})
        saved = self._state()['fx']['instances'][0]['params']
        self.assertEqual((saved['b1_gain'], saved['b2_gain'], saved['b3_gain']), (0.7, 0.4, 0.5))        # il valore finale salva tutto
        self.assertEqual(self.applied, [])                               # collegamenti JACK intatti

    def test_structural_changes_save_and_reroute_with_params(self):
        self._write({'mug73': False})
        r = self.client.post('/api/fx', json={'type': 'rev', 'mode': 'send'})
        self.assertEqual(r.get_json()['added'], 'rev2')
        self.assertEqual(len(self.applied), 1)
        self.assertTrue(self.applied[0][1]['with_params'])
        self.assertEqual([i['id'] for i in self.applied[0][1]['fx']], ['eq1', 'rev1', 'rev2'])
        self.assertEqual([i['id'] for i in self._state()['fx']['instances']], ['eq1', 'rev1', 'rev2'])
        self.client.post('/api/fx/eq1', json={'on': False})
        self.assertEqual(len(self.applied), 2)
        self.assertFalse(self._state()['fx']['instances'][0]['on'])
        self.client.post('/api/fx/eq1', json={'sources': ['mug73'], 'out': 'fx:rev1'})
        self.assertEqual(self._state()['fx']['instances'][0]['sources'], ['mug73'])
        r = self.client.delete('/api/fx/rev1')
        self.assertEqual(self._ids(r.get_json()), ['eq1', 'rev2'])
        self.assertEqual(self._state()['fx']['instances'][0]['out'], '1,2')   # usciva in rev1: torna sulle uscite
        self.assertEqual(self.client.delete('/api/fx/rev1').status_code, 404)

    def test_send_levels_are_live_unless_a_source_joins_or_leaves(self):
        self._write({'mug73': False})
        self.client.post('/api/fx', json={'type': 'rev', 'mode': 'send'})
        n = len(self.applied)
        self.client.post('/api/fx/rev2', json={'sends': {'mug73': 0.5}})        # nuova sorgente: servono le sue porte
        self.assertEqual(len(self.applied), n + 1)
        self.client.post('/api/fx/rev2', json={'sends': {'mug73': 0.8}, 'save': False})
        self.assertEqual(len(self.applied), n + 1)                              # solo il livello
        self.assertEqual(self.levels, [('rev2', 'mug73', 0.8)])
        self.assertEqual(self._state()['fx']['instances'][2]['sends'], {'mug73': 0.5})
        self.client.post('/api/fx/rev2', json={'sends': {'mug73': 0}})          # a zero la porta sparisce
        self.assertEqual(len(self.applied), n + 2)

    def test_bad_requests_change_nothing(self):
        self._write({'mug73': True})
        for body in ({'params': {'low': 13}}, {}, {'zzz': 1}, {'out': 'fx:nope'}, {'mode': 'send'}, {'on': 'x'}):
            self.assertEqual(self.client.post('/api/fx/eq1', json=body).status_code, 400, body)
        for body in ({'type': 'xx'}, {'type': 'eq', 'mode': 'send'}, None):
            self.assertEqual(self.client.post('/api/fx', json=body).status_code, 400, body)
        self.assertEqual(self.client.post('/api/fx/eq9', json={'on': True}).status_code, 400)
        self.assertEqual(self._state(), {'mug73': True})
        self.assertEqual((self.params, self.applied), ([], []))

    def test_load_reports_matfx_cpu_and_xruns(self):
        with mock.patch.object(self.app.fx_link, 'query_load', lambda **k: (23.4, 2)):
            b = self.client.get('/api/fx/load').get_json()
        self.assertEqual((b['ok'], b['cpu'], b['xruns']), (True, 23.4, 2))

    def test_load_without_matfx_is_not_ok(self):
        with mock.patch.object(self.app.fx_link, 'query_load', lambda **k: None):
            self.assertEqual(self.client.get('/api/fx/load').get_json(), {'ok': False})
        # nessuno ascolta sulla porta: risposta vera di fx_link, senza finti
        self.assertIsNone(self.app.fx_link.query_load(port=1, timeout=0.02))

    def test_load_reply_parsing(self):
        parse = self.app.fx_link.parse_load
        self.assertEqual(parse(b'c 23.4 0\n'), (23.4, 0))
        for bad in (b'c x 0', b'c 5', b'r 1 2', b'c nan 1', b'c 5 -1', b'\xff'):
            self.assertIsNone(parse(bad), bad)

    def test_routes_body_reports_the_instances(self):
        self._write({'mug73': False})
        with mock.patch.object(self.app.jack_routes, 'status', lambda **kw: {'running': True, 'outputs': 18, 'fx': {'present': True}, 'live': {}}):
            b = self.client.get('/api/audio_routes').get_json()
        self.assertEqual([i['id'] for i in b['fx']['instances']], ['eq1', 'rev1'])
        self.assertTrue(b['fx']['present'])
        self.assertEqual((b['fx']['max'], b['fx']['max_rev']), (16, 4))

    def test_audio_graph_saves_routes_and_fx_together_and_applies_once(self):
        self._write({'mug73': True, 'audio_routes': {'fluidsynth': ['1,2'], 'mug73': ['3,4']}})
        status = lambda **kw: {'running': True, 'outputs': 8, 'fx': {'present': True}, 'live': {}}
        with mock.patch.object(self.app.jack_routes, 'status', status):
            r = self.client.post('/api/audio_graph', json={'op': 'connect', 'from': 'src:mug73', 'to': 'fx:eq1'})
            b = r.get_json()
            self.assertEqual(r.status_code, 200)
            st = self._state()
            self.assertIn('mug73', st['fx']['instances'][0]['sources'])
            self.assertIn('1,2', st['audio_routes']['mug73'])             # la coppia finale dell'EQ
            self.assertEqual(len(self.applied), 1)
            self.assertIn('mug73', b['fx']['instances'][0]['sources'])
            self.assertEqual(b['routes']['mug73'], st['audio_routes']['mug73'])
            r = self.client.post('/api/audio_graph', json={'op': 'disconnect', 'from': 'fx:eq1', 'to': 'out:1,2'})
            self.assertEqual(r.status_code, 400)
            self.assertEqual(len(self.applied), 1)                         # errore: niente scritto, niente applicato
            self.assertEqual(self.client.post('/api/audio_graph', data='x').status_code, 400)

    def test_audio_graph_track_output_connects_and_disconnects_its_own_output(self):
        track = self.client.post('/api/audio_tracks', json={}).get_json()
        tid = track['id']
        done = threading.Event()
        calls = []

        def reapply():
            calls.append(True)
            if len(calls) == 3:
                done.set()

        status = lambda **kw: {'running': True, 'outputs': 8, 'fx': {'present': True}, 'live': {}}
        with mock.patch.object(self.app, '_mixer_aux_ready', reapply), mock.patch.object(self.app.jack_routes, 'status', status):
            r = self.client.post('/api/audio_graph', json={
                'op': 'connect', 'from': f'src:matape_t{tid}', 'to': 'out:3,4'})
            self.assertEqual(r.status_code, 200, r.get_json())
            self.assertEqual(self.app.daw.audio_tracks[tid]['output'], '3,4')
            self.assertEqual(self.client.post('/api/audio_graph', json={
                'op': 'connect', 'from': f'src:matape_t{tid}', 'to': 'out:5,6'}).status_code, 200)
            self.assertEqual(self.app.daw.audio_tracks[tid]['output'], '5,6')
            self.assertEqual(self.client.post('/api/audio_graph', json={
                'op': 'disconnect', 'from': f'src:matape_t{tid}', 'to': 'out:5,6'}).status_code, 200)
            self.assertNotIn('output', self.app.daw.audio_tracks[tid])
            self.assertTrue(done.wait(2))

    def test_project_roundtrip_v2_and_legacy(self):
        self._write({'mug73': False})
        self.client.post('/api/fx', json={'type': 'rev'})
        blk = self.app._fx_current()
        self.assertEqual((blk['v'], [i['id'] for i in blk['instances']]), (2, ['eq1', 'rev1', 'rev2']))
        self._write({'mug73': False})
        self.app._fx_live['list'] = None
        self.applied.clear()
        self.app._apply_fx(blk)
        self.assertEqual([i['id'] for i in self._state()['fx']['instances']], ['eq1', 'rev1', 'rev2'])
        self.assertEqual(len(self.applied), 1)
        # progetto vecchio: i valori entrano nelle istanze eq1 / rev1 ricavate dallo stato
        self._write({'mug73': False, 'eq_pair': '3,4'})
        self.app._apply_fx({'eq': {'enabled': False, 'low': 2, 'mid': 0, 'high': 0},
                            'reverb': {'enabled': True, 'mix': 0.3, 'decay': 0.5, 'damp': 0.5, 'pre': 0.1, 'lowcut': 0.55}})
        eq, rev = self._state()['fx']['instances']
        self.assertEqual((eq['on'], eq['params']['b1_gain'], eq['out']), (False, 0.5, '3,4'))
        self.assertEqual((rev['on'], rev['params']['mix']), (True, 0.3))
        before = self._state()
        self.app._apply_fx(None)                                                 # progetto senza `fx`: nessun cambio
        self.assertEqual(self._state(), before)


if __name__ == '__main__':
    unittest.main()
