"""Aggiungi / togli traccia (max 16 slot attivabili): DAW, progetto, rotte, conflitti, canali incrementali."""

import copy
import unittest

import helpers  # noqa: F401  (percorsi di import)
import midi_router
import project_store as ps
from daw_recorder import MultiTrackDAW
from test_persistence_app import _AppCase


def _daw():
    daw = MultiTrackDAW(bpm=120, router=helpers.make_router()[0])
    daw.load_session(daw.empty_session())
    return daw


class DawTrackTests(unittest.TestCase):

    def test_new_session_has_one_track(self):
        daw = _daw()
        self.assertEqual(daw.active_tracks(), [0])
        self.assertEqual(daw.get_state()['track_active'][0], True)
        self.assertEqual(daw.get_state()['track_active'][1], False)

    def test_add_takes_first_free_slot_and_is_undoable(self):
        daw = _daw()
        self.assertEqual(daw.add_track(), {'channel': 1})
        self.assertEqual(daw.add_track(), {'channel': 2})
        self.assertEqual(daw.active_tracks(), [0, 1, 2])
        self.assertEqual(daw.get_state()['undo_label'], 'Aggiungi traccia')
        self.assertTrue(daw.undo())
        self.assertEqual(daw.active_tracks(), [0, 1])
        self.assertTrue(daw.redo())
        self.assertEqual(daw.active_tracks(), [0, 1, 2])

    def test_limit_16(self):
        daw = _daw()
        for _ in range(15):
            self.assertIsNotNone(daw.add_track())
        self.assertIsNone(daw.add_track())
        self.assertEqual(daw.last_error['code'], 'TRACK_LIMIT')

    def test_remove_clears_data_and_undo_restores_everything(self):
        daw = _daw()
        daw.add_track()
        daw.add_note(1, 60, 100, 0.0, 1.0)
        daw.rename_track(1, 'Basso')
        daw.set_track_color(1, 7)
        self.assertTrue(daw.arm_track(1, True))
        self.assertEqual(daw.remove_track(1)['removed_events'], 2)
        self.assertFalse(daw.track_active[1])
        self.assertEqual(daw.tracks[1], [])
        self.assertEqual(daw.track_names[1], 'Track 2')
        self.assertFalse(daw.armed[1])
        self.assertFalse(daw.has_data[1])
        self.assertEqual(daw._audible[1], 0)             # inerte: niente playback ne' monitor
        self.assertEqual(daw.check_invariants(), [])
        self.assertTrue(daw.undo())
        self.assertTrue(daw.track_active[1])
        self.assertEqual(len(daw.tracks[1]), 2)
        self.assertEqual(daw.track_names[1], 'Basso')
        self.assertEqual(daw.track_colors[1], 7)
        self.assertEqual(daw._audible[1], 1)

    def test_can_remove_last_track_but_not_missing_one(self):
        daw = _daw()
        self.assertIsNotNone(daw.remove_track(0))
        self.assertEqual(daw.active_tracks(), [])
        self.assertIsNone(daw.remove_track(5))
        self.assertEqual(daw.last_error['code'], 'NOT_FOUND')

    def test_remove_resets_solo_so_nothing_stays_silent(self):
        daw = _daw()
        daw.add_track()
        daw.solo_track(1, True)
        self.assertEqual(daw._audible[0], 0)
        daw.remove_track(1)
        self.assertEqual(daw._audible[0], 1)

    def test_arm_refused_on_inactive_slot(self):
        daw = _daw()
        self.assertFalse(daw.arm_track(4, True))
        self.assertFalse(daw.armed[4])
        self.assertEqual(daw.last_error['code'], 'NOT_FOUND')

    def test_session_round_trip_and_old_projects(self):
        daw = _daw()
        daw.add_track()
        daw.add_track()
        daw.add_note(2, 60, 100, 0.0, 1.0)
        daw.remove_track(1)
        snap = daw.snapshot_session()
        doc = ps.build_project_doc(snap, helpers_sound(), {'id': 'p1', 'name': 'T'})
        self.assertEqual([t['active'] for t in doc['tracks']][:4], [True, False, True, False])
        ps.validate_project(doc)
        daw2 = _daw()
        daw2.load_session(ps.project_to_session(doc))
        self.assertEqual(daw2.active_tracks(), [0, 2])
        # progetto vecchio, senza il campo: attive le tracce con note (la prima, se nessuna ne ha)
        for t in doc['tracks']:
            del t['active']
        ps.validate_project(doc)
        daw3 = _daw()
        daw3.load_session(ps.project_to_session(doc))
        self.assertEqual(daw3.active_tracks(), [2])
        # una traccia con note e' sempre attiva anche se il campo dice il contrario
        doc['tracks'][2]['active'] = False
        daw3.load_session(ps.project_to_session(doc))
        self.assertTrue(daw3.track_active[2])

    def test_new_project_has_no_tracks_and_stays_empty_when_reopened(self):
        daw = _daw()
        daw.load_session(daw.empty_session(first_track=False))
        self.assertEqual(daw.active_tracks(), [])
        doc = ps.build_project_doc(daw.snapshot_session(), helpers_sound(), {'id': 'p1', 'name': 'T'})
        ps.validate_project(doc)
        daw2 = _daw()
        daw2.load_session(ps.project_to_session(doc))
        self.assertEqual(daw2.active_tracks(), [])
        self.assertEqual(daw2.add_track(), {'channel': 0})                  # la prima aggiunta e' la traccia 1

    def test_duplicate_activates_destination(self):
        daw = _daw()
        daw.add_note(0, 60, 100, 0.0, 1.0)
        self.assertIsNotNone(daw.duplicate_track(0, 3, include_config=False, confirm_overwrite=False))
        self.assertTrue(daw.track_active[3])
        self.assertTrue(daw.undo())
        self.assertFalse(daw.track_active[3])


def helpers_sound():
    parts = midi_router.default_parts()
    return {'soundfont': None, 'globals': {'gain': 1.0, 'reverb_level': 0.4, 'chorus_level': 0.4}, 'parts': parts}


class PartPlanTests(unittest.TestCase):

    def test_channels_are_incremental_and_follow_last_track(self):
        parts = midi_router.default_parts()
        parts[0]['input']['channel'] = 0
        parts[0]['destination']['channel'] = 0
        new = midi_router.new_track_part(parts, {0}, 1)
        self.assertEqual(new['input']['channel'], 1)
        self.assertEqual(new['destination'], {'kind': 'internal', 'device_alias': None, 'channel': 1})
        parts[1] = new
        new = midi_router.new_track_part(parts, {0, 1}, 2)
        self.assertEqual((new['input']['channel'], new['destination']['channel']), (2, 2))

    def test_first_free_channel_skips_taken_ones_and_keeps_device(self):
        parts = midi_router.default_parts()
        parts[0]['input'] = {'device_alias': 'keyboard-main', 'channel': 0}
        parts[0]['destination'] = {'kind': 'external', 'device_alias': 'fantom', 'channel': 2}
        parts[0]['sound'] = midi_router.default_external_sound()
        parts[0]['cc'] = {}
        new = midi_router.new_track_part(parts, {0}, 1)
        self.assertEqual(new['destination'], {'kind': 'external', 'device_alias': 'fantom', 'channel': 0})
        self.assertEqual(new['sound'], midi_router.default_external_sound())
        self.assertEqual(new['cc'], {})

    def test_own_synths_are_not_inherited(self):
        parts = midi_router.default_parts()
        parts[0]['destination'] = {'kind': 'external', 'device_alias': 'organ', 'channel': 0}
        parts[0]['sound'] = midi_router.default_external_sound()
        parts[0]['cc'] = {}
        new = midi_router.new_track_part(parts, {0}, 1, own_synths=('organ', 'mug73'))
        self.assertEqual(new['destination'], {'kind': 'internal', 'device_alias': None, 'channel': 1})
        self.assertEqual(new['sound'], midi_router.default_internal_sound(1))
        self.assertTrue(new['monitor'])

    def test_omni_input_is_not_copied(self):
        parts = midi_router.default_parts()
        parts[0]['input']['channel'] = None
        new = midi_router.new_track_part(parts, {0}, 1)
        self.assertEqual(new['input']['channel'], 0)

    def test_tenth_internal_track_gets_drums(self):
        parts = midi_router.default_parts()
        active = set(range(9))
        for i in active:
            parts[i]['input']['channel'] = i
            parts[i]['destination']['channel'] = i
        new = midi_router.new_track_part(parts, active, 9)
        self.assertEqual(new['destination']['channel'], 9)
        self.assertEqual(new['sound']['bank'], 128)

    def test_conflicts_ignore_inactive_parts(self):
        parts = midi_router.default_parts()
        parts[1]['destination'] = copy.deepcopy(parts[0]['destination'])
        self.assertTrue(midi_router.compute_conflicts(parts))                       # tutte attive: conflitto
        kinds = {c['type'] for c in midi_router.compute_conflicts(parts, {0, 1})}
        self.assertIn('shared_destination', kinds)
        self.assertEqual(midi_router.compute_conflicts(parts, {0, 2}), [])
        self.assertEqual(midi_router.compute_conflicts(parts, {0}), [])


class TrackRouteTests(_AppCase):

    def post(self, path, **body):
        return self.client.post(path, json=body)

    def test_add_route_sets_incremental_channels_and_part(self):
        r = self.post('/api/daw/track/add')
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual(body['channel'], 1)
        self.assertEqual(body['part']['part_id'], 1)
        self.assertEqual(body['part']['input']['channel'], 1)
        self.assertEqual(body['part']['destination']['channel'], 1)
        self.assertEqual(self.app.daw.active_tracks(), [0, 1])
        self.assertEqual(self.client.get('/api/parts').get_json()['parts'][1], body['part'])
        body = self.post('/api/daw/track/add').get_json()
        self.assertEqual((body['channel'], body['part']['input']['channel']), (2, 2))

    def test_add_route_limit_and_record_refused(self):
        for _ in range(15):
            self.assertEqual(self.post('/api/daw/track/add').status_code, 200)
        r = self.post('/api/daw/track/add')
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (409, 'TRACK_LIMIT'))

    def test_remove_route(self):
        self.post('/api/daw/track/add')
        r = self.post('/api/daw/track/1/remove')
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.app.daw.active_tracks(), [0])
        r = self.post('/api/daw/track/0/remove')
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.app.daw.active_tracks(), [])
        self.assertEqual(self.post('/api/daw/track/16/remove').status_code, 400)
        self.post('/api/daw/undo')
        r = self.post('/api/daw/undo')
        self.assertEqual(self.app.daw.active_tracks(), [0, 1])

    def test_state_and_arm_on_inactive(self):
        state = self.client.get('/api/daw/state').get_json()
        data = state.get('data') or state
        self.assertEqual(data['track_active']['0'], True)
        self.assertEqual(data['track_active']['3'], False)
        r = self.post('/api/daw/track/3/arm', armed=True)
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (404, 'NOT_FOUND'))
        self.assertFalse(self.app.daw.armed[3])

    def test_conflicts_only_count_active_tracks(self):
        parts = self.client.get('/api/parts').get_json()
        self.assertEqual(parts['conflicts'], [])           # una sola traccia attiva: nessun avviso


if __name__ == '__main__':
    unittest.main()
