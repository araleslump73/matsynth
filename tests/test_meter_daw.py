"""Metro N/D nella DAW e nelle route (meter.py, contracts.md 1.2): stato, annulla, clip, click,
preconteggio, progetto, MIDI."""

import json
import threading
import unittest
import unittest.mock

import helpers
import midi_router
import project_store as ps
from daw_recorder import MultiTrackDAW
from helpers import FLUID_NAME, make_router, wait_until
from test_persistence_app import _AppCase

A = (midi_router.CLICK_ACCENT_NOTE, midi_router.CLICK_VELOCITY)          # inizio battuta
G = (midi_router.CLICK_NOTE, midi_router.CLICK_VELOCITY)                 # inizio gruppo
W = (midi_router.CLICK_NOTE, midi_router.CLICK_WEAK_VELOCITY)            # altra pulsazione


class ClickTests(unittest.TestCase):
    """Un click per pulsazione (ottavi in /8), accenti su inizio battuta e inizio gruppo."""

    def _count_in(self, num, den, beats, groups=None):
        router, be = make_router()
        daw = MultiTrackDAW(bpm=600, router=router)            # 1 quarto = 0.1 s
        self.assertTrue(daw.set_time_signature(num, den, groups))
        daw.arm_track(0, True)
        out = be.outputs[FLUID_NAME]
        self.assertTrue(daw.start_recording(0, count_in_beats=beats))
        try:
            self.assertTrue(wait_until(lambda: daw.is_recording, timeout=3))
        finally:
            daw.stop_all()
        return [(m.note, m.velocity) for m in out.sent
                if m.type == 'note_on' and m.channel == midi_router.CLICK_CHANNEL and m.velocity]

    def test_count_in_four_four_is_unchanged(self):
        self.assertEqual(self._count_in(4, 4, 4), [A, G, G, G])
        self.assertEqual(self._count_in(3, 4, 2), [G, G])     # 2 battiti prima di una battuta da 3

    def test_count_in_six_eight(self):
        self.assertEqual(self._count_in(6, 8, 3), [A, W, W, G, W, W])

    def test_count_in_seven_eight_one_bar(self):
        self.assertEqual(self._count_in(7, 8, 3.5), [A, W, G, W, G, W, W])
        self.assertEqual(self._count_in(7, 8, 3.5, [3, 2, 2]), [A, W, W, G, W, G, W])

    def _metronome_at(self, daw, seconds):
        sent = []
        daw.timeline_position = seconds
        with unittest.mock.patch.object(daw.router, 'internal_available', return_value=True), \
                unittest.mock.patch.object(daw.router, 'send_internal', side_effect=sent.append):
            daw.metronome_stop_event.clear()
            daw.last_beat = -1
            th = threading.Thread(target=daw._metronome_loop)
            th.start()
            wait_until(lambda: sent, timeout=2)
            daw.metronome_stop_event.set()
            th.join(2)
        return (sent[0].note, sent[0].velocity), daw.last_beat

    def test_metronome_clicks_every_eighth_in_seven_eight(self):
        daw = helpers.make_daw(bpm=60)[0]                     # 1 quarto = 1 s, 1 ottavo = 0.5 s
        daw.set_time_signature(7, 8)
        expected = [A, W, G, W, G, W, W, A]                    # 2+2+3, poi la battuta dopo
        for i, exp in enumerate(expected):
            self.assertEqual(self._metronome_at(daw, i * 0.5 + 0.01), (exp, i), i)

    def test_metronome_four_four_is_unchanged(self):
        daw = helpers.make_daw(bpm=60)[0]
        self.assertEqual(self._metronome_at(daw, 4.01), (A, 4))
        self.assertEqual(self._metronome_at(daw, 5.01), (G, 5))


class MeterDawTests(unittest.TestCase):
    def setUp(self):
        self.daw = helpers.make_daw()[0]

    def test_default_is_four_four(self):
        st = self.daw.get_state()
        self.assertEqual((st['beats_per_measure'], st['beat_unit'], st['beat_groups'], st['bar_beats']),
                         (4, 4, None, 4.0))

    def test_set_and_reject(self):
        daw = self.daw
        self.assertTrue(daw.set_time_signature(7, 8))
        st = daw.get_state()
        self.assertEqual((st['beats_per_measure'], st['beat_unit'], st['beat_groups'], st['bar_beats']),
                         (7, 8, None, 3.5))
        self.assertTrue(daw.set_time_signature(7, 8, [3, 2, 2]))
        self.assertEqual(daw.get_state()['beat_groups'], [3, 2, 2])
        for args in ((0,), (17,), (4, 3), (7, 8, [3, 3])):
            self.assertFalse(daw.set_time_signature(*args), args)
        self.assertEqual((daw.beats_per_measure, daw.beat_unit, daw.beat_groups), (7, 8, (3, 2, 2)))
        self.assertTrue(daw.set_time_signature(3))            # il vecchio richiamo: 3/4
        self.assertEqual((daw.beats_per_measure, daw.beat_unit, daw.beat_groups), (3, 4, None))

    def test_undo_restores_the_whole_meter(self):
        daw = self.daw
        daw.add_note(0, 60, 100, 0.0, 1.0)
        daw.set_time_signature(7, 8, [3, 2, 2])
        daw.set_bpm(90)                                      # passa dallo snapshot transport
        daw.undo()
        self.assertEqual((daw.beats_per_measure, daw.beat_unit, daw.beat_groups), (7, 8, (3, 2, 2)))

    def test_note_map_density_and_editor_carry_the_meter(self):
        daw = self.daw
        daw.set_time_signature(7, 8)
        nm = daw.get_full_note_map()
        self.assertEqual((nm['beat_unit'], nm['bar_beats'], nm['total_beats']), (8, 3.5, 14.0))
        dm = daw._density_map()[0]
        self.assertEqual((dm['beat_unit'], dm['bar_beats'], dm['total_beats']), (8, 3.5, 14.0))
        daw.add_note(0, 60, 100, 0.0, 1.0)
        tn = daw.get_track_notes(0)[0]
        self.assertEqual((tn['beats_per_measure'], tn['beat_unit'], tn['bar_beats']), (7, 8, 3.5))

    def test_free_note_clip_uses_the_bar_length(self):
        daw = self.daw
        daw.set_time_signature(7, 8)
        with daw._edit():
            daw._push_undo()
            daw.add_note(0, 60, 100, 4.0, 0.5)
            daw._clip_free_notes(0)
        self.assertEqual([(c['start_beat'], c['end_beat']) for c in daw.get_clips(0)], [(3.5, 7.0)])


class MeterProjectTests(unittest.TestCase):
    """Progetto e scena: `beat_unit`/`beat_groups` facoltativi, scritti solo se diversi dal default."""

    @staticmethod
    def _doc(daw):
        sound = {'soundfont': None, 'globals': dict(ps.DEFAULT_GLOBALS),
                 'parts': [ps.default_part(n) for n in range(16)]}
        doc = json.loads(json.dumps(ps.build_project_doc(daw.snapshot_session(), sound,
                                                         {'id': 'p-000000000001', 'name': 'T'})))
        ps.validate_project(doc)
        return doc

    def test_four_four_and_three_four_documents_are_unchanged(self):
        for num in (4, 3):
            daw = helpers.make_daw()[0]
            daw.set_time_signature(num)
            t = self._doc(daw)['transport']
            self.assertEqual(list(t), ['bpm', 'beats_per_measure', 'loop'])
            self.assertEqual(t['beats_per_measure'], num)
            self.assertEqual(ps.meter_keys(daw.snapshot_session()), {'beats_per_measure': num})

    def test_seven_eight_round_trip(self):
        daw = helpers.make_daw()[0]
        daw.add_note(0, 60, 100, 1.0, 0.5)
        daw.set_time_signature(7, 8, [3, 2, 2])
        doc = self._doc(daw)
        self.assertEqual({k: doc['transport'][k] for k in ('beats_per_measure', 'beat_unit', 'beat_groups')},
                         {'beats_per_measure': 7, 'beat_unit': 8, 'beat_groups': [3, 2, 2]})
        daw2 = helpers.make_daw()[0]
        daw2.load_session(ps.project_to_session(doc))
        self.assertEqual((daw2.beats_per_measure, daw2.beat_unit, daw2.beat_groups), (7, 8, (3, 2, 2)))
        daw.set_time_signature(6, 8)                          # gruppi automatici: niente beat_groups
        t = self._doc(daw)['transport']
        self.assertEqual((t['beat_unit'], 'beat_groups' in t), (8, False))
        daw2.load_session(ps.project_to_session(self._doc(helpers.make_daw()[0])))
        self.assertEqual(daw2.meter.text(), '4/4')            # progetto senza i campi: /4

    def test_scene_transport_validation_and_apply(self):
        base = {'bpm': 100, 'beats_per_measure': 7, 'beat_unit': 8}
        ps._validate_scene_extras({'transport': dict(base)})
        ps._validate_scene_extras({'transport': dict(base, beat_groups=[3, 2, 2])})
        for bad, path in ((dict(base, beat_unit=6), 'transport.beat_unit'),
                          (dict(base, beat_groups=[1]), 'transport.beat_groups'),
                          (dict(base, beats_per_measure=0), 'transport.beats_per_measure'),
                          (dict(base, meter='7/8'), 'transport.meter')):
            with self.assertRaises(ps.ContractError) as cm:
                ps._validate_scene_extras({'transport': bad})
            self.assertEqual(cm.exception.path, path)
        daw = helpers.make_daw()[0]
        daw.apply_mix(None, dict(base))
        self.assertEqual(daw.meter.text(), '7/8')
        daw.apply_mix(None, {'bpm': 100, 'beats_per_measure': 3})   # scena vecchia: /4
        self.assertEqual(daw.meter.text(), '3/4')


class MeterMidiTests(unittest.TestCase):
    def test_export_writes_the_real_meter_and_import_keeps_it(self):
        import io
        import mido
        daw = helpers.make_daw()[0]
        daw.add_note(0, 60, 100, 0.0, 1.0)
        daw.set_time_signature(6, 8)
        data = daw.export_midi()
        sigs = [m for t in mido.MidiFile(file=io.BytesIO(data)).tracks for m in t if m.type == 'time_signature']
        self.assertEqual([(m.numerator, m.denominator, m.clocks_per_click) for m in sigs], [(6, 8, 12)])
        daw2 = helpers.make_daw()[0]
        info = daw2.import_midi(data)
        self.assertEqual((daw2.meter.text(), info['beats_per_measure'], info['beat_unit']), ('6/8', 6, 8))

    def test_four_four_export_is_unchanged(self):
        import io
        import mido
        daw = helpers.make_daw()[0]
        daw.add_note(0, 60, 100, 0.0, 1.0)
        sig = [m for t in mido.MidiFile(file=io.BytesIO(daw.export_midi())).tracks for m in t
               if m.type == 'time_signature'][0]
        self.assertEqual((sig.numerator, sig.denominator, sig.clocks_per_click, sig.notated_32nd_notes_per_beat),
                         (4, 4, 24, 8))


class MeterRouteTests(_AppCase):
    def post(self, path, **body):
        return self.client.post(path, json=body)

    def test_old_client_and_new_fields(self):
        r = self.post('/api/daw/time_signature', beats_per_measure=3)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual((r.get_json()['beats_per_measure'], r.get_json()['beat_unit']), (3, 4))
        r = self.post('/api/daw/time_signature', beats_per_measure=7, beat_unit=8, groups=[3, 2, 2])
        body = r.get_json()
        self.assertEqual(r.status_code, 200, body)
        self.assertEqual((body['beats_per_measure'], body['beat_unit'], body['beat_groups'], body['bar_beats']),
                         (7, 8, [3, 2, 2], 3.5))
        self.assertEqual(self.app.daw.meter.text(), '7/8')

    def test_count_in_accepts_pulse_multiples(self):
        self.app.daw.set_time_signature(7, 8)
        for bad in (3.25, 'x', True, -0.5, 16.5):
            r = self.post('/api/daw/record/start', count_in_beats=bad)
            self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'), bad)
            self.assertEqual(r.get_json()['error']['details']['field'], 'count_in_beats', bad)
        self.app.daw.set_time_signature(16, 4)                # 2 battute da 16 quarti: piu' di 16
        r = self.post('/api/daw/record/start', count_in_beats=32)
        self.assertNotEqual(r.get_json()['error']['details'].get('field'), 'count_in_beats')
        self.app.daw.set_time_signature(4, 4)
        r = self.post('/api/daw/record/start', count_in_beats=2.5)
        self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'))

    def test_rejects(self):
        for body, field in (({'beats_per_measure': 17}, 'beats_per_measure'),
                            ({'beats_per_measure': 4, 'beat_unit': 3}, 'beat_unit'),
                            ({'beats_per_measure': 7, 'beat_unit': 8, 'groups': [3, 3]}, 'groups')):
            r = self.post('/api/daw/time_signature', **body)
            self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'), body)
            self.assertEqual(r.get_json()['error']['details']['field'], field, body)
        self.assertEqual(self.app.daw.meter.text(), '4/4')


if __name__ == '__main__':
    unittest.main()
