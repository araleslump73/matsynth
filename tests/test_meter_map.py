"""Cambi di metro a meta' brano (meter_map.py): modello, DAW (annulla, progetto, MIDI, click), batterista a tratti
e route PUT /api/daw/meter."""

import io
import json
import unittest

import mido

import helpers  # noqa: F401  (mette matsynth_web in sys.path)
import beat_click
import drummer
import meter
import project_store as ps
from helpers import make_daw
from meter_map import MeterError, MeterMap, normalize_changes
from tempo_map import TempoMap
from test_persistence_app import _AppCase

M44, M68, M34, M14 = meter.DEFAULT, meter.normalize(6, 8), meter.normalize(3, 4), meter.normalize(1, 4)
CH = 9


def ch68(bar):
    return {'bar': bar, 'beats_per_measure': 6, 'beat_unit': 8}


def ch44(bar):
    return {'bar': bar, 'beats_per_measure': 4}


class ModelTest(unittest.TestCase):
    def test_constant_is_the_old_grid(self):
        mm = MeterMap.constant(meter.normalize(7, 8))
        self.assertTrue(mm.is_constant())
        self.assertEqual(mm.bar_at(7.1), (2, 7.0, 3.5))
        self.assertEqual(mm.bar_to_beat(4), 14.0)
        self.assertEqual(mm.changes(), [])

    def test_bars_after_a_change(self):
        # 4/4 per 2 battute (8 quarti), poi 6/8 (3 quarti) dalla battuta 3, poi 4/4 dalla 5
        mm = MeterMap(M44, normalize_changes([ch68(3), ch44(5)]))
        self.assertEqual(mm.bar_to_beat(2), 8.0)
        self.assertEqual(mm.bar_to_beat(3), 11.0)
        self.assertEqual(mm.bar_to_beat(4), 14.0)
        self.assertEqual(mm.bar_to_beat(5), 18.0)
        self.assertEqual(mm.bar_at(12.5), (3, 11.0, 3.0))
        self.assertEqual(mm.bar_at(15), (4, 14.0, 4.0))
        self.assertEqual(mm.meter_at(7.99), M44)
        self.assertEqual(mm.meter_at(8), M68)
        self.assertEqual(mm.bar_ceil(8.5), 11.0)
        self.assertEqual(mm.bar_ceil(11.0), 11.0)
        self.assertEqual(mm.add_bars(0, 3), 11.0)
        self.assertEqual(mm.changes(), [ch68(3), ch44(5)])
        self.assertEqual([(s, m.text()) for s, _e, _b, m in mm.segments(9, 20)], [(8.0, '6/8'), (14.0, '4/4')])

    def test_the_change_stays_at_its_bar_when_an_earlier_meter_changes(self):
        mm = MeterMap(M44, normalize_changes([ch68(3)]))
        self.assertEqual(mm.bar_to_beat(2), 8.0)
        self.assertEqual(mm.with_first(M34).bar_to_beat(2), 6.0)

    def test_redundant_changes_disappear(self):
        mm = MeterMap(M44, normalize_changes([ch44(3), ch68(5), ch68(6)]))
        self.assertEqual(mm.changes(), [ch68(5)])
        self.assertTrue(MeterMap(M68, normalize_changes([ch68(2)])).is_constant())

    def test_validation(self):
        for raw, path in (('x', 'changes'), ([{'bar': 1, 'beats_per_measure': 3}], 'changes[0].bar'),
                          ([{'bar': 2.5, 'beats_per_measure': 3}], 'changes[0].bar'),
                          ([{'bar': 2, 'beats_per_measure': 3, 'beat_unit': 3}], 'changes[0]'),
                          ([{'bar': 2}], 'changes[0]'),
                          ([ch68(4), ch44(4)], 'changes')):
            with self.assertRaises(MeterError, msg=raw) as cm:
                normalize_changes(raw)
            self.assertEqual(cm.exception.path, path)

    def test_pulses_accent_from_each_bar(self):
        mm = MeterMap(M44, normalize_changes([ch68(2)]))
        got = mm.pulses(3, 7.5)
        self.assertEqual(got, [(3.0, 1), (4.0, 0), (4.5, 2), (5.0, 2), (5.5, 1), (6.0, 2), (6.5, 2), (7.0, 0)])

    def test_click_window_follows_the_change(self):
        mm = MeterMap(M44, normalize_changes([ch68(2)]))
        tempo = TempoMap.constant(120)                          # 0.5 s a quarto
        clicks = beat_click.pulses(tempo, mm, 1.5, 3.6)
        self.assertEqual(clicks, [(1.5, 1), (2.0, 0), (2.25, 2), (2.5, 2), (2.75, 1), (3.0, 2), (3.25, 2), (3.5, 0)])


class DawTest(unittest.TestCase):
    def setUp(self):
        self.daw = make_daw()[0]

    def test_set_undo_redo_state(self):
        d = self.daw
        self.assertEqual(d.get_state()['meter_changes'], [])
        self.assertTrue(d.set_meter_changes([ch68(3)]))
        self.assertEqual(d.get_state()['meter_changes'], [ch68(3)])
        self.assertEqual(d.meter_map.bar_to_beat(3), 11.0)
        d.undo()
        self.assertEqual(d.get_state()['meter_changes'], [])
        d.redo()
        self.assertEqual(d.get_state()['meter_changes'], [ch68(3)])
        self.assertTrue(d.set_meter_changes([]))
        self.assertTrue(d.meter_map.is_constant())

    def test_invalid_is_refused_without_changes(self):
        rev = self.daw.revision
        self.assertFalse(self.daw.set_meter_changes([{'bar': 0, 'beats_per_measure': 3}]))
        self.assertEqual(self.daw.last_error['code'], 'BAD_REQUEST')
        self.assertEqual(self.daw.revision, rev)

    def test_first_meter_keeps_the_changes(self):
        self.daw.set_meter_changes([ch68(3)])
        self.daw.set_time_signature(3)
        self.assertEqual(self.daw.get_state()['meter_changes'], [ch68(3)])
        self.assertEqual(self.daw.meter_map.bar_to_beat(2), 6.0)

    def test_project_round_trip_and_old_files(self):
        d = self.daw
        d.add_note(0, 60, 100, 1.0, 0.5)
        sound = {'soundfont': None, 'globals': dict(ps.DEFAULT_GLOBALS),
                 'parts': [ps.default_part(n) for n in range(16)]}

        def doc(daw):
            out = json.loads(json.dumps(ps.build_project_doc(daw.snapshot_session(), sound,
                                                             {'id': 'p-000000000001', 'name': 'T'})))
            ps.validate_project(out)
            return out

        self.assertNotIn('meter_changes', doc(d)['transport'])       # nessun cambio: file identico a prima
        d.set_meter_changes([ch68(3), ch44(5)])
        saved = doc(d)
        self.assertEqual(saved['transport']['meter_changes'], [ch68(3), ch44(5)])
        d2 = make_daw()[0]
        d2.load_session(ps.project_to_session(saved))
        self.assertEqual(d2.meter_map, d.meter_map)
        saved['transport']['meter_changes'] = [{'bar': 1, 'beats_per_measure': 3}]
        with self.assertRaises(ps.ContractError) as cm:
            ps.validate_project(saved)
        self.assertEqual(cm.exception.path, 'transport.meter_changes[0].bar')

    def test_midi_export_and_import(self):
        d = self.daw
        d.add_note(0, 60, 100, 0.0, 1.0)
        d.add_note(0, 62, 100, 20.0, 1.0)
        d.set_meter_changes([ch68(3), ch44(5)])
        data = d.export_midi()
        mid = mido.MidiFile(file=io.BytesIO(data))
        sigs, tick = [], 0
        for msg in mid.tracks[0]:
            tick += msg.time
            if msg.type == 'time_signature':
                sigs.append((tick / 480, msg.numerator, msg.denominator))
        self.assertEqual(sigs, [(0, 4, 4), (8.0, 6, 8), (14.0, 4, 4)])
        d2 = make_daw()[0]
        info = d2.import_midi(data)
        self.assertEqual(info['meter_changes'], [ch68(3), ch44(5)])
        self.assertNotIn('IMPORT_CONVERTED', [w['code'] for w in info['warnings']])
        d2.undo()
        self.assertTrue(d2.meter_map.is_constant())

    def test_free_notes_get_a_clip_of_the_real_bar(self):
        d = self.daw
        d.set_meter_changes([ch68(3)])
        d.add_note(0, 60, 100, 12.0, 0.5, make_clip=True)    # battuta 4: 11..14 in 6/8
        clip = [c for c in d.get_clips(0) if c['start_beat'] <= 12 < c['end_beat']][0]
        self.assertEqual((clip['start_beat'], clip['end_beat']), (11.0, 14.0))


class DrummerTest(unittest.TestCase):
    def setUp(self):
        self.daw = make_daw()[0]
        res = self.daw.set_drum_clip(CH, start_beat=0, end_beat=22, drums={'style': 'rock', 'follow': 'none'})
        self.assertIsNotNone(res, self.daw.last_error)
        self.cid = res['clip']['id']

    def settings(self):
        return next(c for c in self.daw.get_clips(CH) if c['id'] == self.cid)['drums']

    def test_a_clip_across_changes_plays_each_meter_from_its_bar(self):
        d = self.daw
        self.assertTrue(d.set_meter_changes([ch68(3), ch44(5)]))       # 4/4 0-8, 6/8 8-14, 4/4 14-22
        s = {k: v for k, v in self.settings().items() if k != 'locked'}
        bpm = d.bpm
        sh44, sh68 = drummer.drum_meter(4, 4), drummer.drum_meter(6, 8)
        want = drummer.generate_in(sh44, s, 0, 8, bpm, channel=CH, next_settings=s)
        want += [(round(b + 8, 6), e) for b, e in
                 drummer.generate_in(sh68, s, 0, 6, bpm, channel=CH, prev_settings=s, next_settings=s)]
        want += [(round(b + 14, 6), e) for b, e in
                 drummer.generate_in(sh44, s, 0, 8, bpm, channel=CH, prev_settings=s)]
        self.assertEqual(sorted(d.tracks[CH], key=repr), sorted(want, key=repr))
        d.undo()                                                         # torna in 4/4: tutta la clip di prima
        self.assertEqual(d.tracks[CH], drummer.generate(self.settings(), 0, 22, 4, bpm, channel=CH))

    def test_a_section_in_an_unplayable_meter_is_silent(self):
        d = self.daw
        self.assertTrue(d.set_meter_changes([{'bar': 3, 'beats_per_measure': 1}, ch44(5)]))   # 8-10 in 1/4
        self.assertTrue(d.tracks[CH])
        self.assertFalse([e for e in d.tracks[CH] if 8 <= e[0] < 10])
        self.assertTrue(d.get_state()['drums_meter'])

    def test_add_drum_track_counts_real_bars(self):
        d = make_daw()[0]
        d.set_meter_changes([ch68(2)])
        d.add_note(0, 60, 100, 1.0, 0.5)
        res = d.add_drum_track(5, bars=2)
        self.assertEqual((res["clip"]["start_beat"], res["clip"]["end_beat"]), (0.0, 7.0))   # 1 battuta 4/4 + 1 in 6/8


class RouteTest(_AppCase):
    def test_put_meter(self):
        r = self.client.put('/api/daw/meter', json={'changes': [ch68(3)]})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()['meter_changes'], [ch68(3)])
        r = self.client.put('/api/daw/meter', json={'changes': [{'bar': 1, 'beats_per_measure': 3}]})
        self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'))
        r = self.client.put('/api/daw/meter', json={})
        self.assertEqual(r.status_code, 400)
        r = self.client.put('/api/daw/meter', json={'changes': [], 'expected_revision': 999999})
        self.assertEqual(self._code(r), 'REVISION_CONFLICT')


if __name__ == '__main__':
    unittest.main()
