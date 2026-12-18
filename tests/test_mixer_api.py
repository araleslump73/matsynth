"""API del Mixer (/api/mixer, /api/mixer/track/<n>) con send veri: nessun JACK, nessun matfx, nessun matape."""
import json
import shutil
import tempfile
import unittest
from unittest import mock

import helpers


def fx_sources(state):
    return [i['sources'] for i in state['fx']['instances']]


class MixerApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        app = self.app
        self.tmp = tempfile.mkdtemp(prefix='matsynth_mixer_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(app, self.tmp)
        app._fx_live['list'] = None
        app._mixer.update(buses={}, pending_audio={}, signature=None, sources_sig=None)
        app.daw.load_session(app.daw.empty_session(first_track=False))
        for _ in range(3):
            app.daw.add_track()
        app.daw.audio_add_track()
        for ch in range(16):                     # le parti sono di tutto il processo: CC91 pulito a ogni test
            part = app.router.get_part(ch)
            if '91' in part['cc']:
                part['cc'].pop('91')
                app.router.apply_part(part, send='none')
        self.client = app.app.test_client()
        self.levels, self.applied, self.events = [], [], []
        self.sources = {0: 'mug73', 1: 'mug73', 2: 'fluidsynth'}
        status = {'running': True, 'outputs': 4, 'fx': {'present': True, 'master': False}, 'live': {}}
        fl = app.fx_link
        for target, name, repl in (
                (fl, 'send_params', lambda inst, **k: True),
                (fl, 'send_level', lambda i, s, lv, **k: self.levels.append((i, s, lv)) or True),
                (app.jack_routes, 'fx_available', lambda *a, **k: True),
                (app.jack_routes, 'status', lambda **k: status),
                (app.jack_routes, 'apply', lambda r, **kw: self.applied.append((r, kw)) or {}),
                (app, '_mixer_source', lambda part: self.sources[part['part_id']]),
                (app.socketio, 'emit', lambda ev, data=None, *a, **k: self.events.append((ev, data)))):
            p = mock.patch.object(target, name, repl)
            p.start()
            self.addCleanup(p.stop)

    def patch(self, n, body):
        return self.client.patch(f'/api/mixer/track/{n}', json=body)

    def state(self):
        with open(self.app.STATE_FILE, encoding='utf-8') as f:
            return json.load(f)

    def inst(self, iid):
        return next(i for i in self.app._fx_current_list() if i['id'] == iid)

    def track(self, n):
        return next(t for t in self.client.get('/api/mixer').get_json()['tracks'] if t['n'] == n)

    def test_audio_track_has_its_own_chain(self):
        r = self.client.post('/api/fx/chain/matape_t0', json={'order': [], 'insert': {'type': 'comp', 'at': 0}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.inst('comp1')['sources'], ['matape_t0'])
        self.assertNotIn('matape_t0', self.state().get('audio_routes', {}))              # mai fra i collegamenti salvati
        body = self.client.get('/api/mixer').get_json()
        self.assertEqual(body['inserts']['chains']['matape_t0']['private'], ['comp1'])
        self.assertNotIn('comp1', body['inserts']['chains']['matape']['private'])         # le altre tracce restano nel mix
        self.assertEqual(self.applied[-1][0].get('matape'), ['1,2'])
        # la traccia sparisce: i suoi effetti non la aspettano piu'
        self.assertEqual(self.client.delete('/api/audio_tracks/0').status_code, 200)
        self.assertEqual(self.inst('comp1')['sources'], [])
        self.assertNotIn('matape_t0', sum(fx_sources(self.state()), []))

    def test_get_has_everything_the_console_needs(self):
        b = self.client.get('/api/mixer').get_json()
        self.assertEqual([t['n'] for t in b['tracks']], [0, 1, 2, 16])
        t = b['tracks'][0]
        for k in ('kind', 'source', 'send_mode', 'sends', 'shared_with', 'name', 'color', 'volume', 'pan', 'mute', 'solo'):
            self.assertIn(k, t)
        self.assertEqual([t['send_mode'] for t in b['tracks']], ['engine', 'engine', 'fluid', 'audio'])
        self.assertEqual(b['tracks'][0]['shared_with'], [1])
        self.assertEqual(set(b['tracks'][3]['eq']), {'low', 'mid', 'high'})
        self.assertEqual([r['type'] for r in b['default_returns']], ['rev', 'delay'])
        self.assertTrue(b['available']['matfx'])
        self.assertEqual(b['outputs']['pairs'], ['1,2', '3,4'])
        for k in ('returns', 'inserts', 'master', 'buses'):
            self.assertIn(k, b)
        self.assertIn('chains', b['inserts'])

    def test_return_is_created_on_first_send_shared_and_switched_off_at_zero(self):
        r = self.patch(0, {'return_type': 'rev', 'level': 0.5})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        rid = body['created']
        self.assertEqual(self.inst(rid)['name'], 'Riverbero')
        self.assertEqual(self.inst(rid)['sends'], {'mug73': 0.5})
        self.assertTrue(body['structural'])
        self.assertEqual(sorted(body['tracks']), ['0', '1'])                 # il motore e' condiviso: due tracce
        self.assertEqual(self.track(1)['sends'], {rid: 0.5})
        self.assertEqual(self.track(1)['shared_with'], [0])
        self.assertEqual(self.app.daw.track_sends, {0: {rid: 0.5}, 1: {rid: 0.5}})
        ev = [d for e, d in self.events if e == 'mixer']
        self.assertTrue(ev and ev[-1]['delta'] and 'returns' in ev[-1])
        # trascinamento: solo un datagramma, nessun grafo, niente disco
        n_apply = len(self.applied)
        r = self.patch(1, {'sends': {rid: 0.8}, 'save': False}).get_json()
        self.assertNotIn('structural', r)                                   # percorso veloce: risposta minima
        self.assertEqual((len(self.applied), self.levels[-1]), (n_apply, (rid, 'mug73', 0.8)))
        self.assertEqual([i['sends'] for i in self.state()['fx']['instances'] if i['id'] == rid], [{'mug73': 0.5}])  # disco: ancora il vecchio
        r = self.patch(1, {'sends': {rid: 0.8}, 'save': True}).get_json()
        self.assertEqual([i['sends'] for i in self.state()['fx']['instances'] if i['id'] == rid], [{'mug73': 0.8}])
        # a zero da tutte e due: si spegne ma tiene i parametri
        self.patch(0, {'sends': {rid: 0}})
        self.assertTrue(self.inst(rid)['on'] is False)
        self.assertEqual(self.inst(rid)['sends'], {})
        self.assertEqual(self.app.daw.track_sends, {})
        self.patch(1, {'return_type': 'rev', 'level': 0.2})
        self.assertTrue(self.inst(rid)['on'])
        self.assertEqual(self.client.get('/api/mixer').get_json()['returns'][0]['id'], rid)     # sempre lo stesso ritorno

    def test_delay_return_and_errors(self):
        self.assertEqual(self.patch(0, {'return_type': 'delay', 'level': 0.3}).status_code, 200)
        self.assertEqual(self.inst('delay1')['name'], 'Eco')
        self.assertEqual(self.patch(0, {'return_type': 'chorus', 'level': 0.3}).status_code, 400)
        self.assertEqual(self.patch(0, {'sends': {'rev9': 0.3}}).status_code, 400)       # non esiste
        self.assertEqual(self.patch(0, {'sends': {'delay1': 1.5}}).status_code, 400)
        self.assertEqual(self.patch(0, {'return_type': 'rev'}).status_code, 400)          # manca level
        self.assertEqual(self.patch(9, {'sends': {'delay1': 0.1}}).status_code, 404)
        self.assertEqual(self.patch(0, {}).status_code, 400)

    def test_audio_track_uses_stable_aux_buses(self):
        eng = self.app.daw.audio_engine
        self.patch(16, {'return_type': 'rev', 'level': 0.6, 'save': False})
        rid = self.app._fx_current_list()[-1]['id']
        self.assertEqual(self.inst(rid)['sends'], {'matape_aux0': 1.0})
        self.assertEqual((eng.aux_wanted, eng.sends_wanted), (1, {(0, 0): 0.6}))
        self.patch(16, {'return_type': 'delay', 'level': 0.3, 'save': True})
        self.assertEqual((eng.aux_wanted, eng.sends_wanted), (2, {(0, 0): 0.6, (0, 1): 0.3}))
        self.assertEqual(self.app.daw.audio_tracks[0]['sends'], {rid: 0.6, 'delay1': 0.3})
        self.assertEqual(self.client.get('/api/mixer').get_json()['buses'], {rid: 0, 'delay1': 1})
        self.patch(16, {'sends': {rid: 0}})                                  # il bus 0 si libera, delay1 resta sul 1
        self.assertEqual((eng.aux_wanted, eng.sends_wanted), (2, {(0, 1): 0.3}))
        self.assertFalse(self.inst(rid)['on'])
        self.assertEqual(self.client.get('/api/mixer').get_json()['buses'], {'delay1': 1})

    def test_fluidsynth_chorus_is_the_part_cc93(self):
        app = self.app
        sent = []
        orig = app.router.send_part_cc
        with mock.patch.object(app.router, 'send_part_cc', lambda t, cc, v: sent.append((cc, v)) or orig(t, cc, v)):
            r = self.patch(2, {'fluid_cho': 0.5, 'save': False}).get_json()
            self.assertEqual(r['tracks']['2']['fluid_cho'], 0.504)
            self.assertEqual(sent, [(93, 64)])
            self.assertEqual(app.router.get_part(2)['cc']['93'], 64)
            self.assertEqual(self.track(2)['fluid_cho'], 0.504)
            self.patch(2, {'fluid_cho': 1.0})
            self.assertEqual(self.state()['parts'][2]['cc']['93'], 127)
        self.assertEqual(self.patch(0, {'fluid_cho': 0.3}).status_code, 400)
        self.assertNotIn('fluid_cho', self.track(0))

    def test_fluidsynth_reverb_is_the_part_cc91(self):
        app = self.app
        sent = []
        orig = app.router.send_part_cc
        with mock.patch.object(app.router, 'send_part_cc', lambda t, cc, v: sent.append((cc, v)) or orig(t, cc, v)):
            self.assertIsNone(self.track(2)['fluid_rev'])
            r = self.patch(2, {'return_type': 'rev', 'level': 0.5, 'save': False}).get_json()
            self.assertIsNone(r['created'])                                   # nessun riverbero matfx
            self.assertEqual(r['tracks']['2']['fluid_rev'], 0.504)
            self.assertEqual(sent, [(91, 64)])
            self.assertEqual(app.router.get_part(2)['cc']['91'], 64)
            self.assertEqual(self.app.daw.track_sends, {})
            self.assertEqual([i for i in app._fx_current_list() if i['mode'] == 'send'], [])
            self.assertEqual(self.track(2)['fluid_rev'], 0.504)
            self.patch(2, {'fluid_rev': 1.0})                                   # al rilascio: salvato nella parte
            self.assertEqual(self.state()['parts'][2]['cc']['91'], 127)
        self.assertEqual(self.patch(0, {'fluid_rev': 0.3}).status_code, 400)    # solo FluidSynth
        self.assertNotIn('fluid_rev', self.track(0))

    def test_fluidsynth_reverb_by_return_id_and_eco_is_shared(self):
        self.sources[1] = 'fluidsynth'
        rid = self.patch(0, {'return_type': 'rev', 'level': 0.2}).get_json()['created']
        self.patch(2, {'fluid_rev': 0.25})                                       # riverbero interno = CC91 della parte
        self.assertEqual(self.app.router.get_part(2)['cc']['91'], 32)
        self.assertEqual(self.app.daw.track_sends.get(2), None)
        self.assertEqual(self.inst(rid)['sends'], {'mug73': 0.2})
        self.patch(2, {'sends': {rid: 0.4}})                                     # un ritorno rev esterno e' un send matfx vero
        self.assertEqual(self.inst(rid)['sends'], {'mug73': 0.2, 'fluidsynth': 0.4})
        self.assertEqual(self.app.router.get_part(2)['cc']['91'], 32)           # il CC91 non si muove
        r = self.patch(2, {'return_type': 'delay', 'level': 0.6}).get_json()
        self.assertEqual(sorted(r['tracks']), ['1', '2'])                        # tutte le parti FluidSynth
        self.assertEqual(self.inst('delay1')['sends'], {'fluidsynth': 0.6})
        self.assertEqual(self.track(1)['shared_with'], [2])
        self.assertEqual(self.track(1)['sends'], {'delay1': 0.6, rid: 0.4})
        self.patch(1, {'sends': {'delay1': 0}})
        self.assertFalse(self.inst('delay1')['on'])

    def test_drag_fast_path_does_the_minimum(self):
        rid = self.patch(0, {'return_type': 'rev', 'level': 0.5}).get_json()['created']
        self.patch(16, {'sends': {rid: 0.5}})
        self.events.clear()
        n_apply, app = len(self.applied), self.app
        with mock.patch.object(app.router, 'get_parts', side_effect=AssertionError('get_parts nel trascinamento')), \
                mock.patch.object(app, '_fx_save_and_route', side_effect=AssertionError), \
                mock.patch.object(app, '_write_state_atomic', side_effect=AssertionError):
            r = self.patch(1, {'sends': {rid: 0.9}, 'save': False}).get_json()
            self.assertEqual(r['tracks'], {'1': {'sends': {rid: 0.9}}})              # risposta minima
            self.assertEqual(set(r) - {'ok', 'status'}, {'tracks'})
            self.assertEqual(self.levels[-1], (rid, 'mug73', 0.9))
            self.assertEqual(app.daw.track_sends, {0: {rid: 0.9}, 1: {rid: 0.9}})     # il motore resta coerente
            self.assertEqual(self.inst(rid)['sends']['mug73'], 0.9)
            eng = app.daw.audio_engine
            r = self.patch(16, {'sends': {rid: 0.7}, 'save': False}).get_json()
            self.assertEqual((r['tracks'], eng.sends_wanted), ({'16': {'sends': {rid: 0.7}}}, {(0, 0): 0.7}))
            self.assertEqual(app.daw.audio_tracks[0]['sends'], {rid: 0.5})              # il modello solo al rilascio
        self.assertEqual((len(self.applied), self.events), (n_apply, []))              # niente grafo, niente evento
        # il rilascio salva tutto (percorso completo) e segna il progetto modificato
        r = self.patch(1, {'sends': {rid: 0.9}, 'save': True}).get_json()
        self.assertIn('1', r['tracks'])
        self.assertEqual([i['sends'] for i in self.state()['fx']['instances'] if i['id'] == rid][0]['mug73'], 0.9)
        self.patch(16, {'sends': {rid: 0.7}, 'save': True})
        self.assertEqual(self.app.daw.audio_tracks[0]['sends'], {rid: 0.7})
        self.assertTrue([e for e, _ in self.events if e == 'mixer'])

    def test_mixer_send_event_uses_only_the_fast_path_without_reply(self):
        app = self.app
        rid = self.patch(0, {'return_type': 'rev', 'level': 0.5}).get_json()['created']
        self.events.clear()
        n_apply = len(self.applied)
        self.assertIsNone(app.handle_mixer_send({'n': 1, 'sends': {rid: 0.9}}))
        self.assertEqual(self.levels[-1], (rid, 'mug73', 0.9))
        self.assertEqual(app.daw.track_sends[0], {rid: 0.9})
        # struttura che cambia (0): ignorato, niente grafo, niente evento, niente cambio
        app.handle_mixer_send({'n': 1, 'sends': {rid: 0}})
        app.handle_mixer_send({'n': 99, 'sends': {rid: 0.2}})
        app.handle_mixer_send({'n': True, 'sends': {rid: 0.2}})
        app.handle_mixer_send('rotto')
        self.assertEqual((len(self.applied), self.events), (n_apply, []))
        self.assertEqual(app.daw.track_sends[0], {rid: 0.9})
        app.handle_mixer_send({'n': 2, 'fluid_rev': 0.5})
        self.assertEqual(app.router.get_part(2)['cc']['91'], 64)

    def test_crossing_zero_is_not_fast(self):
        rid = self.patch(0, {'return_type': 'rev', 'level': 0.5}).get_json()['created']
        self.patch(0, {'sends': {rid: 0}})
        n = len(self.applied)
        r = self.patch(0, {'sends': {rid: 0.3}, 'save': False}).get_json()
        self.assertTrue(r['structural'])                                                  # 0 -> >0: grafo da rifare
        self.assertGreater(len(self.applied), n)
        n = len(self.applied)
        self.patch(0, {'sends': {rid: 0.0}, 'save': False})                               # >0 -> 0: idem
        self.assertGreater(len(self.applied), n)

    def test_fluid_rev_drag_sends_only_the_cc(self):
        app = self.app
        self.patch(2, {'fluid_rev': 0.2})
        self.events.clear()
        with mock.patch.object(app.router, 'get_parts', side_effect=AssertionError), \
                mock.patch.object(app, 'save_part', side_effect=AssertionError):
            r = self.patch(2, {'fluid_rev': 0.8, 'save': False}).get_json()
        self.assertEqual(r['tracks'], {'2': {'fluid_rev': 0.803}})
        self.assertEqual((app.router.get_part(2)['cc']['91'], self.events), (102, []))

    def test_removed_return_clears_the_sends(self):
        rid = self.patch(0, {'return_type': 'rev', 'level': 0.5}).get_json()['created']
        self.patch(16, {'sends': {rid: 0.5}})
        self.assertEqual(self.client.delete(f'/api/fx/{rid}').status_code, 200)
        self.assertEqual(self.app.daw.track_sends, {})
        self.assertNotIn('sends', self.app.daw.audio_tracks[0])
        self.assertEqual(self.app.daw.audio_engine.sends_wanted, {})
        self.assertEqual(self.track(0)['sends'], {})

    def test_audio_cannot_use_more_than_four_returns(self):
        ids = [self.client.post('/api/fx', json={'type': t, 'mode': 'send'}).get_json()['added']
               for t in ('rev', 'rev', 'rev', 'delay', 'delay')]
        for iid in ids[:4]:
            self.assertEqual(self.patch(16, {'sends': {iid: 0.5}}).status_code, 200)
        r = self.patch(16, {'sends': {ids[4]: 0.5}})
        self.assertEqual(r.status_code, 400)
        self.assertNotIn(ids[4], self.app.daw.audio_tracks[0]['sends'])
        self.assertEqual(self.patch(0, {'sends': {ids[4]: 0.5}}).status_code, 200)    # un motore non usa i bus


if __name__ == '__main__':
    unittest.main()
