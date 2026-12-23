"""Piano elettrico, Solina e Mellotron: le manopole segnano scena/progetto come modificati, stanno in scene e brani,
si riapplicano al richiamo ed entrano nel take durante il Record."""
import unittest
from unittest import mock

import helpers  # noqa: F401  (sys.path verso home/matteo/matsynth_web)

import amsynth_link
import amsynth_params
import epiano_link
import epiano_params
import matdrum_link
import matdrum_params
import midi_router
import project_store as ps
import solina_link
import solina_params
import mellotron_link
import mellotron_params
from test_persistence_app import _AppCase, _external_part

KINDS = (('epiano', epiano_link.EPIANO_ALIAS, epiano_params, epiano_link.EpianoState, 'EPIANO_NOT_APPLIED'),
         ('solina', solina_link.SOLINA_ALIAS, solina_params, solina_link.SolinaState, 'SOLINA_NOT_APPLIED'),
         ('mellotron', mellotron_link.MELLOTRON_ALIAS, mellotron_params, mellotron_link.MellotronState,
          'MELLOTRON_NOT_APPLIED'),
         ('amsynth', amsynth_link.AMSYNTH_ALIAS, amsynth_params, amsynth_link.AmsynthState, 'AMSYNTH_NOT_APPLIED'))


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


class MatdrumSoundTest(_AppCase):
    """Matdrum: lo stato (kit, catene, mixer) sta in scene e brani e si rimanda al richiamo."""

    def setUp(self):
        super().setUp()
        a = self.app
        a.matdrum_state = matdrum_link.MatdrumState()
        self.sent = []
        for target, name, val in ((a, 'matdrum_enabled', True),):
            p = mock.patch.object(target, name, val)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg)) or True)
        p.start()
        self.addCleanup(p.stop)

    def test_validate_block(self):
        ps.validate_matdrum(matdrum_params.defaults())
        ps.validate_matdrum({'kit': 1})
        for bad in ({}, [], {'x': 1}, {'pieces': {'kick': {'vol': 2}}}, {'kit': 'a'}):
            self.assertRaises(ps.ContractError, ps.validate_matdrum, bad)

    def test_scene_saves_and_restores(self):
        self._load_sf()
        self.client.post('/api/matdrum', json={'changes': {'kit': 2, 'pieces': {'kick': {'vol': 0.4, 'comp': {'on': True}}}}})
        r = self.client.post('/api/scenes', json={'name': 'Batteria'})
        self.assertEqual(r.status_code, 201, r.get_json())
        scene = r.get_json()['scene']
        self.assertEqual((scene['matdrum']['kit'], scene['matdrum']['pieces']['kick']['vol']), (2, 0.4))
        self.client.post('/api/matdrum', json={'changes': {'kit': 0, 'pieces': {'kick': {'vol': 0.9}}}})
        r = self.client.post(f"/api/scenes/{scene['id']}/recall", json={'discard_changes': True, 'allow_partial': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        v = self.app.matdrum_state.values()
        self.assertEqual((v['kit'], v['pieces']['kick']['vol'], v['pieces']['kick']['comp']['on']), (2, 0.4, True))
        self.assertIn(('program_change', 2), [(m.type, getattr(m, 'program', None)) for _a, m in self.sent])

    def test_disabled_instrument_warns(self):
        with mock.patch.object(self.app, 'matdrum_enabled', False):
            w = self.app._apply_matdrum(matdrum_params.defaults())
        self.assertEqual(w['code'], 'MATDRUM_NOT_APPLIED')
        self.assertIsNone(self.app._apply_matdrum(None))


class SoundFontBanksTest(_AppCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(self.app, '_sf_catalog', (None, {}))
        p.start()
        self.addCleanup(p.stop)
        original = self.app.send_fluid

        def console(cmd):
            if cmd.startswith('inst '):
                return '000-000 Piano\n000-005 EP\n008-005 Detuned\n256-005 Custom\n128-000 Standard\n'
            return original(cmd)

        self.app.send_fluid = console

    def test_catalog_lists_all_banks_and_reports_unavailable_catalog(self):
        lines = self.client.get('/get_instruments').get_json()
        self.assertIn('256-005 Custom', lines)
        self.assertIn('008-005 Detuned', lines)
        with mock.patch.object(self.app, 'send_fluid', return_value=''):
            self.assertEqual(self.client.get('/get_instruments').status_code, 503)

    def test_active_font_lookup_preserves_loaded_id_if_console_unavailable(self):
        with mock.patch.object(self.app, 'sf_id', '2'), mock.patch.object(self.app, 'send_fluid', return_value=''):
            self.assertEqual(self.app.get_active_sf_id(), '2')

    def test_reselect_same_sound_always_sends_select_and_no_unrelated_cc(self):
        sound = self.app.router.get_part(0)['sound']
        for _ in range(2):
            self.fluid.commands.clear()
            r = self.client.patch('/api/parts/0', json={'sound': sound})
            self.assertEqual(r.status_code, 200, r.get_json())
            self.assertEqual(r.get_json()['applied']['sent'], ['program'])
            self.assertTrue(any(c.startswith('select 0 ') and c.endswith(' 0 0') for c in self.fluid.commands))

    def test_missing_bank_falls_back_and_persists_effective_sound(self):
        r = self.client.patch('/api/parts/0', json={'sound': {'bank': 9, 'program': 5, 'name': None}})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual(body['part']['sound'], {'bank': 0, 'program': 5, 'name': 'EP'})
        self.assertEqual(body['applied']['warnings'][0]['code'], 'PRESET_FALLBACK')
        self.assertEqual(self._state()['parts'][0]['sound'], body['part']['sound'])
        for bank in (8, 256, 0):
            r = self.client.patch('/api/parts/0', json={'sound': {'bank': bank, 'program': 5, 'name': None}})
            self.assertEqual(r.get_json()['part']['sound']['bank'], bank)

    def test_import_resolves_missing_bank_but_keeps_existing_variations(self):
        self.app._apply_imported_programs({0: {'bank': 9 << 7, 'program': 5},
                                           1: {'bank': 8 << 7, 'program': 5}})
        self.assertEqual(self.app.router.get_part(0)['sound'], {'bank': 0, 'program': 5, 'name': 'EP'})
        self.assertEqual(self.app.router.get_part(1)['sound']['bank'], 8)
        self.assertEqual(self._state()['parts'][0]['sound']['bank'], 0)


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


class InstrumentUndoTest(_AppCase):
    """Il cambio di strumento di una traccia e' un passo di Annulla/Ripristina."""

    def _dest(self, t):
        return self.app.router.get_part(t)['destination']

    def test_undo_and_redo_put_the_instrument_back(self):
        a = self.app
        a.router.apply_part(dict(midi_router.default_part(9), sound={'bank': 128, 'program': 0, 'name': None}), send='none')
        before = self._dest(9)
        r = self.client.patch('/api/parts/9', json={'destination': {'kind': 'external', 'device_alias': 'amsynth', 'channel': 9}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self._dest(9)['device_alias'], 'amsynth')
        state = self.client.get('/api/daw/state').get_json()['data']
        self.assertTrue(state['can_undo'])
        self.assertEqual(state['undo_label'], 'Strumento traccia 10')
        self.assertEqual(self.client.post('/api/daw/undo').status_code, 200)
        self.assertEqual(self._dest(9), before)
        self.assertEqual(a.router.get_part(9)['sound']['bank'], 128)
        self.assertEqual(self.client.post('/api/daw/redo').status_code, 200)
        self.assertEqual(self._dest(9)['device_alias'], 'amsynth')

    def test_volume_change_is_not_an_undo_step_and_clip_undo_keeps_instrument(self):
        self.client.patch('/api/parts/3', json={'cc': {'7': 90}})
        self.assertFalse(self.client.get('/api/daw/state').get_json()['data']['can_undo'])
        self.client.patch('/api/parts/3', json={'destination': {'kind': 'external', 'device_alias': 'amsynth', 'channel': 3}})
        self.app.daw.push_parts_undo({}, 'x')       # un passo senza parti (come una modifica di clip)
        self.client.post('/api/daw/undo')
        self.assertEqual(self._dest(3)['device_alias'], 'amsynth')


if __name__ == '__main__':
    unittest.main()
