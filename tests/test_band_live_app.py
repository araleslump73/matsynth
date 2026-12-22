"""Route della band dal vivo (prova senza pannello): accendi, la tastiera la comanda, spegni rimette il basso."""

import time
import unittest
import unittest.mock

import helpers  # noqa: F401  (percorsi di import)
import mido  # noqa: E402
from test_persistence_app import _AppCase


class BandLiveRouteTests(_AppCase):

    def test_on_listens_to_the_keyboard_and_off_restores_the_bass(self):
        sent = []
        router = self.app.router
        real = router.send_track
        router.send_track = lambda t, m, **kw: sent.append((t, m.copy())) or real(t, m, **kw)
        try:
            body = self.client.post('/api/band/live', json={'on': True, 'bpm': 120, 'style': 'funk'}).get_json()
            self.assertTrue(body['on'], body)
            self.assertEqual((body['bpm'], body['style'], body['started'], body['chord']), (120.0, 'funk', False, ''))
            bass = body['bass_part']
            self.assertNotIn(bass, (0, 9))
            self.assertIn((bass, 'program_change', 33), [(t, m.type, getattr(m, 'program', None)) for t, m in sent])
            band = router._band
            self.assertIsNotNone(band)
            for n in (48, 52, 55):
                band(mido.Message('note_on', note=n, velocity=90))
            end = time.monotonic() + 2.0
            while time.monotonic() < end and not any(t == bass and m.type == 'note_on' for t, m in sent):
                time.sleep(0.02)
            self.assertTrue(any(t == bass and m.type == 'note_on' and m.note % 12 == 0 for t, m in sent))
            st = self.client.get('/api/band/live').get_json()
            self.assertTrue(st['started'])
            self.assertEqual(st['chord'], 'C')
            self.assertEqual((st['bar_q'], st['pulses']), (4.0, [0.0, 1.0, 2.0, 3.0]))
            self.assertNotIn('stats', st)
            self.assertIn('stats', self.client.get('/api/band/live?stats=1').get_json())
            body = self.client.post('/api/band/live', json={'on': False}).get_json()
            self.assertFalse(body['on'])
            self.assertIsNone(router._band)
            self.assertEqual((sent[-1][0], sent[-1][1].type), (bass, 'program_change'))
        finally:
            router.send_track = real
            self.client.post('/api/band/live', json={'on': False})

    def test_settings_validated_and_kept(self):
        r = self.client.post('/api/band/live', json={'bpm': 400})
        self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'))
        r = self.client.post('/api/band/live', json={'style': 'polka'})
        self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'))
        r = self.client.post('/api/band/live', json={'on': 'si'})
        self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'))
        body = self.client.post('/api/band/live', json={'bpm': 88, 'style': 'prog'}).get_json()
        self.assertEqual((body['on'], body['bpm'], body['style']), (False, 88.0, 'prog'))   # spenta resta spenta

    def test_band_follows_the_transport_bar(self):
        daw = self.app.daw
        try:
            self.client.post('/api/daw/bpm', json={'bpm': 132})
            self.client.post('/api/daw/time_signature', json={'beats_per_measure': 3, 'beat_unit': 4})
            body = self.client.post('/api/band/live', json={'on': True}).get_json()
            self.assertEqual((body['bpm'], body['num'], body['den'], body['bar_q']), (132.0, 3, 4, 3.0))
            bp = self.app._band_live['bp']
            self.client.post('/api/daw/bpm', json={'bpm': 96})          # dalla barra: la band riparte col tempo nuovo
            self.assertIsNot(self.app._band_live['bp'], bp)
            self.assertEqual(self.app._band_live['bp'].bpm, 96.0)
            self.client.post('/api/daw/time_signature', json={'beats_per_measure': 4, 'beat_unit': 4})
            self.assertEqual(self.app._band_live['bp'].num, 4)
            self.client.post('/api/band/live', json={'bpm': 110})      # dalla scheda Band: cambia la barra
            self.assertEqual((daw.bpm, self.app._band_live['bp'].bpm), (110, 110.0))
        finally:
            self.client.post('/api/band/live', json={'on': False, 'bpm': 100, 'num': 4, 'den': 4})

    def test_new_bpm_restarts_a_running_band(self):
        try:
            first = self.client.post('/api/band/live', json={'on': True, 'bpm': 100}).get_json()
            bp = self.app._band_live['bp']
            body = self.client.post('/api/band/live', json={'bpm': 90}).get_json()
            self.assertTrue(body['on'])
            self.assertEqual(body['bpm'], 90.0)
            self.assertIsNot(self.app._band_live['bp'], bp)
            self.assertFalse(bp.running)
            self.assertEqual(first['bass_part'], body['bass_part'])
        finally:
            self.client.post('/api/band/live', json={'on': False})

    def test_meter_section_listen_validated_and_kept(self):
        def bad(**body):
            r = self.client.post('/api/band/live', json=body)
            self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'), body)
        bad(num=1, den=4)                           # battuta da una pulsazione: il batterista non la suona
        bad(num='7', den=8)
        bad(num=7, den=8, groups='223')
        bad(section='bridge')
        bad(section='fill')                         # a band spenta fill/ending non hanno senso
        bad(section='ending')
        bad(listen=1.5)
        bad(listen=True)
        bad(auto_stop='si')
        body = self.client.post('/api/band/live', json={'num': 7, 'den': 8, 'groups': [2, 2, 3], 'listen': 0.8,
                                                        'auto_stop': True, 'section': 'chorus'}).get_json()
        self.assertEqual((body['on'], body['num'], body['den'], body['groups']), (False, 7, 8, None))     # 2+2+3 e' il gruppo di serie
        self.assertEqual((body['listen'], body['auto_stop'], body['section']), (0.8, True, 'chorus'))
        body = self.client.post('/api/band/live', json={'num': 4, 'den': 4, 'section': 'verse', 'listen': 0.5,
                                                        'auto_stop': False}).get_json()
        self.assertEqual((body['num'], body['den'], body['groups'], body['section']), (4, 4, None, 'verse'))

    def test_live_changes_do_not_restart_and_status_has_the_fields(self):
        try:
            self.client.post('/api/band/live', json={'on': True, 'bpm': 120})
            bp = self.app._band_live['bp']
            body = self.client.post('/api/band/live', json={'section': 'chorus', 'listen': 0.2,
                                                            'auto_stop': True}).get_json()
            self.assertIs(self.app._band_live['bp'], bp)       # niente riavvio
            self.assertEqual((bp.listen, bp.auto_stop), (0.2, True))
            self.assertEqual((body['on'], body['listen'], body['auto_stop'], body['ended']), (True, 0.2, True, False))
            self.assertEqual(body['section'], 'verse')         # senza primo accordo la band non e' partita
            self.assertEqual(body['section_pending'], 'chorus')
            self.assertEqual((body['num'], body['den']), (4, 4))
            body = self.client.post('/api/band/live', json={'num': 3, 'den': 4}).get_json()   # metro: riavvia
            self.assertIsNot(self.app._band_live['bp'], bp)
            self.assertEqual((body['num'], body['bar_q']), (3, 3.0))
            self.assertEqual(self.client.post('/api/band/live', json={'section': 'fill'}).status_code, 200)
        finally:
            self.client.post('/api/band/live', json={'on': False, 'num': 4, 'den': 4, 'listen': 0.5,
                                                     'auto_stop': False, 'section': 'verse'})

    def test_ending_stops_by_itself_and_state_reports_it(self):
        try:
            self.client.post('/api/band/live', json={'on': True, 'bpm': 240})
            band = self.app.router._band
            for n in (48, 52, 55):
                band(mido.Message('note_on', note=n, velocity=90))
            time.sleep(0.3)
            self.client.post('/api/band/live', json={'section': 'ending'})
            end = time.monotonic() + 5.0
            body = {}
            while time.monotonic() < end and not body.get('ended'):
                time.sleep(0.1)
                body = self.client.get('/api/band/live').get_json()
            self.assertTrue(body['ended'], body)
            self.assertFalse(body['on'])
            self.assertIsNone(self.app.router._band)
            self.assertEqual(body['section'], 'verse')
        finally:
            self.client.post('/api/band/live', json={'on': False})

    def test_new_fields_validated_and_status(self):
        def bad(**body):
            r = self.client.post('/api/band/live', json=body)
            self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'), body)
        bad(bass_style='polka')
        bad(instrument='banjo')
        bad(answer='si')
        bad(answer_copy=2)
        bad(answer_copy=True)
        try:
            body = self.client.post('/api/band/live', json={'bass_style': 'walking', 'instrument': 'pad',
                                                            'answer': True, 'answer_copy': 0.7}).get_json()
            self.assertEqual((body['on'], body['bass_style'], body['instrument'], body['answer'],
                              body['answer_copy'], body['answering']), (False, 'walking', 'pad', True, 0.7, False))
            self.assertEqual((body['bass_part'], body['inst_part'], body['answer_part']), (None, None, None))
        finally:
            self.client.post('/api/band/live', json={'bass_style': 'root5', 'instrument': None, 'answer': False,
                                                     'answer_copy': 0.5})

    def test_parts_and_programs_set_and_restored(self):
        sent = []
        router = self.app.router
        real = router.send_track
        router.send_track = lambda t, m, **kw: sent.append((t, m.copy())) or real(t, m, **kw)
        pcs = lambda: [(t, m.program) for t, m in sent if m.type == 'program_change']   # noqa: E731
        try:
            body = self.client.post('/api/band/live', json={'on': True, 'bpm': 120, 'instrument': 'pad',
                                                            'answer': True, 'bass_style': 'funk'}).get_json()
            self.assertTrue(body['on'], body)
            parts = (body['bass_part'], body['inst_part'], body['answer_part'])
            self.assertEqual(len(set(parts)), 3, parts)
            self.assertNotIn(9, parts)
            self.assertNotIn(None, parts)
            self.assertEqual(pcs(), [(parts[0], 33), (parts[1], 48), (parts[2], 4)])
            self.assertEqual((body['bass_style'], body['instrument'], body['answer']), ('funk', 'pad', True))
            bp = self.app._band_live['bp']
            self.assertEqual((bp.bass_style, bp.instrument, bp.answer, bp.inst_track, bp.answer_track),
                             ('funk', 'pad', True, parts[1], parts[2]))
            # cambi a band accesa: niente riavvio; pad -> piano ritocca il programma, via la risposta rimette il suo
            sent.clear()
            body = self.client.post('/api/band/live', json={'instrument': 'piano', 'bass_style': 'ballad',
                                                            'answer': False}).get_json()
            self.assertIs(self.app._band_live['bp'], bp)
            self.assertEqual((body['inst_part'], body['answer_part'], body['bass_part']),
                             (parts[1], None, parts[0]))
            self.assertIn((parts[1], 0), pcs())
            self.assertEqual(len([1 for t, p in pcs() if t == parts[2]]), 1)       # il suo programma rimesso a posto
            time.sleep(0.2)
            self.assertEqual((bp.bass_style, bp.instrument, bp.answer), ('ballad', 'piano', False))
            # strumento via a band accesa
            body = self.client.post('/api/band/live', json={'instrument': None}).get_json()
            self.assertIsNone(body['inst_part'])
            # di nuovo: accese a band accesa (parti riprese)
            body = self.client.post('/api/band/live', json={'instrument': 'pad', 'answer': True}).get_json()
            self.assertIsNotNone(body['inst_part'])
            self.assertIsNotNone(body['answer_part'])
            sent.clear()
            body = self.client.post('/api/band/live', json={'on': False}).get_json()
            self.assertFalse(body['on'])
            restored = [t for t, p in pcs()]
            for t in (body['bass_part'], ):
                self.assertIsNone(t)
            self.assertEqual(len(restored), 3)                  # basso, strumento e risposta rimessi
            self.assertEqual(len(set(restored)), 3)
        finally:
            router.send_track = real
            self.client.post('/api/band/live', json={'on': False, 'instrument': None, 'answer': False,
                                                     'bass_style': 'root5'})

    def test_new_settings_do_not_restart_and_the_stop_leaves_the_parts_silent(self):
        sent = []
        router = self.app.router
        real = router.send_track
        router.send_track = lambda t, m, **kw: sent.append((t, m.copy())) or real(t, m, **kw)
        try:
            self.client.post('/api/band/live', json={'on': True, 'bpm': 240, 'instrument': 'piano',
                                                     'answer': True})
            band = router._band
            for n in (48, 52, 55):
                band(mido.Message('note_on', note=n, velocity=90))
            time.sleep(1.5)
            self.client.post('/api/band/live', json={'on': False})
            on = {}
            for t, m in sent:
                if m.type in ('note_on', 'note_off'):
                    k = (t, m.note)
                    on[k] = on.get(k, 0) + (1 if m.type == 'note_on' and m.velocity else -1)
            self.assertEqual({k: v for k, v in on.items() if v > 0}, {})
            self.assertTrue(any(m.type == 'note_on' for t, m in sent if t not in (9,)))
        finally:
            router.send_track = real
            self.client.post('/api/band/live', json={'on': False, 'instrument': None, 'answer': False})

    def test_play_stops_the_band_and_refuses_to_start(self):
        try:
            self.client.post('/api/band/live', json={'on': True})
            self.app.daw.is_playing = True
            r = self.client.post('/api/band/live', json={'on': True, 'bpm': 70})
            self.assertEqual((r.status_code, self._code(r)), (409, 'TRANSPORT_ACTIVE'))
            self.app.daw.is_playing = False
            with unittest.mock.patch.object(self.app.daw, 'start_playback', lambda: True):
                self.app._transport_start_play()
            self.assertFalse(self.client.get('/api/band/live').get_json()['on'])
        finally:
            self.app.daw.is_playing = False
            self.client.post('/api/band/live', json={'on': False})

    def test_answer_mode_and_every_validated_and_applied_live(self):
        for body in ({'answer_mode': 'tutto'}, {'answer_every': 3}, {'answer_every': True}):
            r = self.client.post('/api/band/live', json=body)
            self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'), body)
        try:
            body = self.client.post('/api/band/live', json={'on': True, 'answer': True}).get_json()
            self.assertEqual((body['answer_mode'], body['answer_every']), ('pause', 2))
            body = self.client.post('/api/band/live', json={'answer_mode': 'free', 'answer_every': 4}).get_json()
            self.assertEqual((body['answer_mode'], body['answer_every'], body['on']), ('free', 4, True))
            bp = self.app._band_live['bp']
            end = time.monotonic() + 2.0                       # il giocatore applica dalla sua coda
            while time.monotonic() < end and (bp.answer_mode, bp.answer_every) != ('free', 4):
                time.sleep(0.02)
            self.assertEqual((bp.answer_mode, bp.answer_every), ('free', 4))
            self.assertIs(self.app._band_live['bp'], bp, 'nessun riavvio')
            self.assertEqual(self.client.get('/api/band/live').get_json()['answer_mode'], 'free')
        finally:
            self.client.post('/api/band/live', json={'on': False, 'answer': False, 'answer_mode': 'pause',
                                                     'answer_every': 2})

    def test_drum_mode_validated_kept_and_applied_live(self):
        for v in ('tutta', 3, None, True):
            r = self.client.post('/api/band/live', json={'drum_mode': v})
            self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'), v)
        self.assertEqual(self.client.get('/api/band/live').get_json()['drum_mode'], 'follow')
        try:
            body = self.client.post('/api/band/live', json={'drum_mode': 'own'}).get_json()
            self.assertEqual((body['drum_mode'], body['on'], body['section_auto']), ('own', False, False))
            self.client.post('/api/band/live', json={'drum_mode': 'follow'})
            body = self.client.post('/api/band/live', json={'on': True}).get_json()
            self.assertEqual((body['on'], body['drum_mode']), (True, 'follow'))
            bp = self.app._band_live['bp']
            with unittest.mock.patch.object(bp, 'set_drum_mode', create=True) as m:
                body = self.client.post('/api/band/live', json={'drum_mode': 'own'}).get_json()
                m.assert_called_once_with('own')
                self.client.post('/api/band/live', json={'drum_mode': 'own', 'listen': 0.2})
                m.assert_called_once_with('own')               # invariato: non lo richiama
            self.assertEqual(body['drum_mode'], 'own')
            self.assertIs(self.app._band_live['bp'], bp, 'nessun riavvio')
        finally:
            self.client.post('/api/band/live', json={'on': False, 'drum_mode': 'follow', 'listen': 0.5})


    def test_start_and_answer_len_validated_kept_and_applied(self):
        for body in ({'start': 'now'}, {'start': 1}, {'answer_len': 3}, {'answer_len': True}, {'answer_len': '4'}):
            r = self.client.post('/api/band/live', json=body)
            self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'), body)
        st = self.client.get('/api/band/live').get_json()
        self.assertEqual((st['start'], st['answer_len'], st['answer_notes']), ('chord', 0, []))
        try:
            body = self.client.post('/api/band/live', json={'start': 'count', 'answer_len': 4}).get_json()
            self.assertEqual((body['start'], body['answer_len'], body['on']), ('count', 4, False))
            body = self.client.post('/api/band/live', json={'on': True}).get_json()
            bp = self.app._band_live['bp']
            self.assertEqual((bp.start_mode, bp.answer_len), ('count', 4))
            self.assertIsNotNone(bp.anchor, 'col conteggio la band parte senza aspettare l\'accordo')
            self.assertEqual((body['start'], body['answer_len']), ('count', 4))
            self.assertIn('answer_notes', body)
            body = self.client.post('/api/band/live', json={'answer_len': 8}).get_json()
            self.assertEqual(bp.answer_len, 8, 'a caldo, dalla prossima risposta')
            self.assertIs(self.app._band_live['bp'], bp, 'nessun riavvio')
            self.client.post('/api/band/live', json={'start': 'chord'})
            self.assertIs(self.app._band_live['bp'], bp, 'start vale alla prossima accensione')
            self.assertEqual(bp.start_mode, 'count')
        finally:
            self.client.post('/api/band/live', json={'on': False, 'start': 'chord', 'answer_len': 0})

    def test_phrase_bass_style_accepted(self):
        try:
            body = self.client.post('/api/band/live', json={'bass_style': 'phrase'}).get_json()
            self.assertEqual(body['bass_style'], 'phrase')
        finally:
            self.client.post('/api/band/live', json={'bass_style': 'root5'})


if __name__ == '__main__':
    unittest.main()
