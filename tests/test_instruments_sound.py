"""Piano elettrico e Solina: le manopole segnano scena/progetto come modificati, stanno in scene e brani,
si riapplicano al richiamo ed entrano nel take durante il Record."""
import unittest
from unittest import mock

import helpers  # noqa: F401  (sys.path verso home/matteo/matsynth_web)

import epiano_link
import epiano_params
import project_store as ps
import solina_link
import solina_params
from test_persistence_app import _AppCase, _external_part

KINDS = (('epiano', epiano_link.EPIANO_ALIAS, epiano_params, epiano_link.EpianoState, 'EPIANO_NOT_APPLIED'),
         ('solina', solina_link.SOLINA_ALIAS, solina_params, solina_link.SolinaState, 'SOLINA_NOT_APPLIED'))


class ValidateTest(unittest.TestCase):
    def test_blocks(self):
        for name, _a, params, _s, _c in KINDS:
            check = getattr(ps, 'validate_' + name)
            check(params.defaults())
            for bad in ({}, {'x': 1}, {next(iter(params.CONTROLS)): 128}, []):
                self.assertRaises(ps.ContractError, check, bad)


class InstrumentSoundTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        self.sent = []
        for name, _al, _p, state, _c in KINDS:
            setattr(a, name + '_state', state())
            p = mock.patch.object(a, name + '_enabled', True)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg.bytes())) or True)
        p.start()
        self.addCleanup(p.stop)

    def test_post_marks_dirty_and_records_only_changes(self):
        for name, alias, params, _s, _c in KINDS:
            knob = next(iter(params.CONTROLS))
            cc = params.CONTROLS[knob][0]
            self.app.scene_state.dirty = False
            self.app.project_state.dirty = False
            taken = []
            with mock.patch.object(self.app.daw, 'record_device_cc', lambda al, m: taken.append((al, m))):
                r = self.client.post('/api/' + name, json={'changes': {knob: 5}})
                self.assertEqual(r.status_code, 200, r.get_json())
                self.client.post('/api/' + name, json={'changes': {knob: 5}})      # invariato: niente
            self.assertEqual(taken, [(alias, [(cc, 5)])])
            self.assertTrue(self.app.project_state.public()['dirty'], name)

    def test_scene_saves_and_restores(self):
        self._load_sf()
        for name, _al, params, _s, _c in KINDS:
            knob = next(iter(params.CONTROLS))
            self.client.post('/api/' + name, json={'changes': {knob: 7}})
        r = self.client.post('/api/scenes', json={'name': 'Strumenti'})
        self.assertEqual(r.status_code, 201, r.get_json())
        scene = r.get_json()['scene']
        for name, _al, params, _s, _c in KINDS:
            knob = next(iter(params.CONTROLS))
            self.assertEqual(scene[name][knob], 7)
            self.client.post('/api/' + name, json={'changes': {knob: 1}})
        r = self.client.post(f"/api/scenes/{scene['id']}/recall", json={'discard_changes': True, 'allow_partial': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        for name, alias, params, _s, _c in KINDS:
            knob = next(iter(params.CONTROLS))
            self.assertEqual(getattr(self.app, name + '_state').values()[knob], 7)
            self.assertIn((alias, [0xB0, params.CONTROLS[knob][0], 7]), self.sent)

    def test_disabled_instrument_warns(self):
        for name, _al, params, _s, code in KINDS:
            with mock.patch.object(self.app, name + '_enabled', False):
                w = getattr(self.app, '_apply_' + name)({next(iter(params.CONTROLS)): 3})
            self.assertEqual(w['code'], code)
            self.assertIsNone(getattr(self.app, '_apply_' + name)(None))


class RecordTest(_AppCase):
    def test_record_goes_on_the_track_playing_the_instrument(self):
        a = self.app
        daw = a.daw
        for name, alias, params, _s, _c in KINDS:
            a.router.apply_part(_external_part(2, 0, alias=alias), send='none')
            daw._rec_tracks, daw._rec_start_time, daw._rec_initial_pos = frozenset((2, 3)), 0.0, 0.0
            daw._rec_touched = {}
            daw._rec_device_part = {alias: daw._first_device_part((2, 3), alias)}
            before = len(daw.tracks[2])
            try:
                daw.record_device_cc(alias, [(75, 9)])
                self.assertEqual([d for _b, d in daw.tracks[2]][before:], [[0xB2, 75, 9]])
                self.assertEqual(len(daw.tracks[3]), 0)
            finally:
                daw._rec_tracks = None
            a.router.apply_part(_external_part(2, 0, alias='mug73'), send='none')


if __name__ == '__main__':
    unittest.main()
