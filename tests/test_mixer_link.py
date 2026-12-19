"""Mixer (mixer_link.py): compilazione dei send per traccia nei livelli di matfx, puro (nessun JACK)."""
import json
import unittest
from array import array

import helpers  # noqa: F401  (mette home/matteo/matsynth_web in sys.path)

import audio_tracks
import fx_link
import mixer_link as ml
import project_store as ps


def rack(*extra):
    return [fx_link.make('eq1', 'eq'), *extra]


def track(key, source, sends=None, kind='midi', n=0):
    return {'key': key, 'kind': kind, 'n': n, 'source': source, 'sends': dict(sends or {})}


class ReturnsTest(unittest.TestCase):
    def test_created_on_demand_with_name_and_not_twice(self):
        insts, inst, made, bad = ml.ensure_return(rack(), 'rev')
        self.assertEqual((bad, made, inst['name'], inst['mode'], inst['id']), (None, True, 'Riverbero', 'send', 'rev1'))
        self.assertIn(inst, insts)
        again, inst2, made2, _ = ml.ensure_return(insts, 'rev')
        self.assertEqual((made2, inst2['id'], len(again)), (False, 'rev1', len(insts)))
        _, eco, _, bad = ml.ensure_return(insts, 'delay')
        self.assertEqual((bad, eco['name'], eco['type']), (None, 'Eco', 'delay'))      # il delay puo' stare in send
        self.assertIsNotNone(ml.ensure_return(insts, 'chorus')[3])

    def test_an_insert_reverb_is_not_a_return(self):
        insts = rack(fx_link.make('rev1', 'rev', 'insert'))
        self.assertIsNone(ml.find_return(insts, 'rev'))
        new, inst, made, _ = ml.ensure_return(insts, 'rev')
        self.assertEqual((made, inst['id']), (True, 'rev2'))


class CompileTest(unittest.TestCase):
    def setUp(self):
        self.insts, self.rev, _, _ = ml.ensure_return(rack(), 'rev')

    def test_engine_level_is_the_send_and_is_shared(self):
        a, b = track('m0', 'mug73', {'rev1': 0.4}, n=0), track('m1', 'mug73', n=1)
        tracks = [a, b, track('m2', 'organ', n=2)]
        self.assertEqual(ml.effective(tracks, b), {'rev1': 0.4})            # il livello e' del motore
        self.assertEqual(ml.shared_with(tracks, a), [1])
        self.assertEqual(ml.shared_with(tracks, tracks[2]), [])
        upd = ml.patch(tracks, b, {'rev1': 0.9})
        self.assertEqual(upd, {'m0': {'rev1': 0.9}, 'm1': {'rev1': 0.9}})      # scritto su tutte le tracce del motore
        self.assertEqual(ml.patch(tracks, b, {'rev1': 0.4}), {'m1': {'rev1': 0.4}})   # b si riallinea, a e' gia' li'
        res = ml.compile_sends(self.insts, [dict(t, sends=upd.get(t['key'], t['sends'])) for t in tracks])
        by = {i['id']: i for i in res['insts']}
        self.assertEqual(by['rev1']['sends'], {'mug73': 0.9})
        self.assertTrue(by['rev1']['on'])
        self.assertTrue(res['structural'])                                     # una sorgente nasce: grafo da rifare

    def test_level_change_is_only_a_datagram(self):
        tracks = [track('m0', 'mug73', {'rev1': 0.4})]
        first = ml.compile_sends(self.insts, tracks)
        tracks[0]['sends']['rev1'] = 0.7
        res = ml.compile_sends(first['insts'], tracks)
        self.assertFalse(res['structural'])
        self.assertEqual(res['levels'], [('rev1', 'mug73', 0.7)])

    def test_return_switches_off_when_every_send_goes_to_zero_and_keeps_params(self):
        tracks = [track('m0', 'mug73', {'rev1': 0.4}), track('m1', 'dx7', {'rev1': 0.2}, n=1)]
        inst = ml.compile_sends(self.insts, tracks)['insts']
        inst = [dict(i, params=dict(i['params'], size=0.8)) if i['id'] == 'rev1' else i for i in inst]
        tracks[0]['sends'] = {}
        res = ml.compile_sends(inst, tracks, touch={'rev1'})
        self.assertTrue({i['id']: i for i in res['insts']}['rev1']['on'])        # dx7 manda ancora
        tracks[1]['sends'] = {}
        res = ml.compile_sends(res['insts'], tracks, touch={'rev1'})
        rev = {i['id']: i for i in res['insts']}['rev1']
        self.assertEqual((rev['on'], rev['sends'], rev['params']['size']), (False, {}, 0.8))
        self.assertTrue(res['structural'])
        tracks[1]['sends'] = {'rev1': 0.1}
        rev = {i['id']: i for i in ml.compile_sends(res['insts'], tracks)['insts']}['rev1']
        self.assertTrue(rev['on'])                                              # al primo send torna acceso

    def test_untouched_manual_return_is_left_alone(self):
        manual = fx_link.make('delay1', 'delay', 'send', True, sends={'mug73': 0.3})
        res = ml.compile_sends(rack(manual), [track('m0', 'mug73')])
        self.assertIs(res['insts'][1], manual)
        self.assertFalse(res['structural'])

    def test_audio_buses_are_stable_and_capped(self):
        prev, over = ml.assign_buses({}, ['rev1', 'delay1'])
        self.assertEqual((prev, over), ({'rev1': 0, 'delay1': 1}, []))
        got, _ = ml.assign_buses(prev, ['delay1'])                              # rev1 non serve piu'
        self.assertEqual(got, {'delay1': 1})                                    # delay1 resta sul suo bus
        got, _ = ml.assign_buses(got, ['rev1', 'delay1'])
        self.assertEqual(got, {'delay1': 1, 'rev1': 0})
        got, over = ml.assign_buses({}, ['a1', 'b1', 'c1', 'd1', 'e1'])
        self.assertEqual((len(got), over), (4, ['e1']))
        self.assertEqual((ml.aux_count({}), ml.aux_count({'delay1': 1})), (0, 2))

    def test_matdrum_feeds_the_default_reverb_return_with_its_rev_ports(self):
        d = track('m9', 'matdrum', {'rev1': 0.3}, n=9)
        res = ml.compile_sends(self.insts, [d])
        rev = res['insts'][1]
        self.assertEqual(rev['sends'], {'matdrum': 0.3, 'matdrum_rev': 1.0})
        self.assertTrue(res['structural'])
        self.assertIn('matfx:rev1_matdrum_rev_L', fx_link.expected_ports([rev]))
        # la batteria senza send: la mandata dei pezzi entra comunque nel ritorno (e' del daemon, per pezzo)
        d['sends'] = {}
        res = ml.compile_sends(res['insts'], [d], touch={'rev1'})
        self.assertEqual(res['insts'][1]['sends'], {'matdrum_rev': 1.0})
        # nessuna traccia sulla Matdrum: la chiave sparisce
        res = ml.compile_sends(res['insts'], [track('m0', 'mug73')], touch={'rev1'})
        self.assertNotIn('matdrum_rev', res['insts'][1]['sends'])
        self.assertIn('matdrum', ml.ENGINE_KEYS)

    def test_audio_track_goes_through_aux_bus(self):
        a = track('a0', 'matape', {'rev1': 0.6}, kind='audio', n=16)
        res = ml.compile_sends(self.insts, [a])
        rev = res['insts'][1]
        self.assertEqual(rev['sends'], {'matape_aux0': 1.0})
        self.assertEqual(res['buses'], {'rev1': 0})
        self.assertEqual(ml.audio_levels([a], res['buses']), {(0, 0): 0.6})
        self.assertEqual(fx_link.expected_ports([rev]) & {'matfx:rev1_matape_aux0_L', 'matfx:rev1_matape_aux0_R'},
                         {'matfx:rev1_matape_aux0_L', 'matfx:rev1_matape_aux0_R'})
        a['sends'] = {}
        res = ml.compile_sends(res['insts'], [a], res['buses'], touch={'rev1'})
        self.assertEqual((res['buses'], res['insts'][1]['sends'], res['insts'][1]['on']), ({}, {}, False))
        self.assertEqual(ml.aux_count(res['buses']), 0)

    def test_fluidsynth_reverb_is_cc91_and_never_touches_matfx(self):
        f = dict(track('m3', 'fluidsynth', n=3), fluid_rev=0.5)
        self.assertEqual(ml.mode_of('fluidsynth'), 'fluid')
        self.assertEqual(ml.compile_fluidsynth_sends([f, track('m0', 'mug73')]), {3: 64})
        self.assertEqual((ml.cc91(0), ml.cc91(1), ml.from_cc91(127), ml.from_cc91(None)), (0, 127, 1.0, None))
        res = ml.apply_all(self.insts, [f])
        self.assertIs(res['insts'], self.insts)                                  # nessun ritorno acceso o cambiato
        self.assertFalse(res['insts'][1]['on'] and res['insts'][1]['sends'])
        self.assertEqual((ml.mode_of('mug73'), ml.mode_of('matape'), ml.mode_of('Fantom')), ('engine', 'audio', 'none'))

    def test_fluidsynth_delay_is_a_shared_source(self):
        insts, _eco, _, _ = ml.ensure_return(self.insts, 'delay')
        a, b = track('m0', 'fluidsynth', n=0), track('m1', 'fluidsynth', n=1)
        tracks = [a, b, track('m2', 'mug73', n=2)]
        self.assertEqual(ml.shared_with(tracks, a), [1])
        upd = ml.patch(tracks, a, {'delay1': 0.3})
        self.assertEqual(upd, {'m0': {'delay1': 0.3}, 'm1': {'delay1': 0.3}})
        tracks = [dict(t, sends=upd.get(t['key'], t['sends'])) for t in tracks]
        res = ml.compile_sends(insts, tracks)
        by = {i['id']: i for i in res['insts']}
        self.assertEqual((by['delay1']['sends'], by['delay1']['on']), ({'fluidsynth': 0.3}, True))
        self.assertEqual(by['rev1']['sends'], {})


class ValidationTest(unittest.TestCase):
    def test_check_and_prune(self):
        self.assertEqual(ml.check_sends({'rev1': 0.5, 'delay1': 0}), ({'rev1': 0.5}, None))
        self.assertIsNotNone(ml.check_sends({'rev1': 2})[1])
        self.assertIsNotNone(ml.check_sends({'x': 0.5})[1])
        self.assertIsNotNone(ml.check_sends({'rev1': True})[1])
        self.assertEqual(ml.parse_changes({'rev1': 0})[0], {'rev1': 0.0})
        insts = rack(fx_link.make('rev1', 'rev', 'send'), fx_link.make('rev2', 'rev', 'insert'))
        self.assertEqual(ml.prune({'rev1': 0.5, 'rev2': 0.5, 'delay3': 1}, insts), {'rev1': 0.5})


class StoredTest(unittest.TestCase):
    def session(self):
        s = {'tracks': {t: [] for t in range(16)}, 'event_clips': {t: array('H') for t in range(16)},
             'clips': {t: [] for t in range(16)}, 'track_names': {t: f'Track {t + 1}' for t in range(16)},
             'track_colors': {t: t for t in range(16)}, 'muted': {t: False for t in range(16)},
             'solo': {t: False for t in range(16)}, 'bpm': 120, 'beats_per_measure': 4, 'loop_enabled': False,
             'loop_start': 0.0, 'loop_end': 0.0, 'next_clip_id': 1, 'track_active': {t: t < 2 for t in range(16)},
             'track_sends': {0: {'rev1': 0.5}, 5: {'rev1': 1.0}}}
        return s

    def test_midi_and_audio_sends_round_trip_in_the_project(self):
        sound = {'soundfont': None, 'globals': dict(ps.DEFAULT_GLOBALS), 'parts': [ps.default_part(n) for n in range(16)]}
        audio = [dict(audio_tracks.new_track(0), sends={'rev1': 0.25})]
        session = dict(self.session(), audio=audio)
        doc = json.loads(json.dumps(ps.build_project_doc(session, sound, {'id': 'p-000000000001', 'name': 'x'})))
        self.assertEqual(doc['tracks'][0]['sends'], {'rev1': 0.5})
        self.assertNotIn('sends', doc['tracks'][1])
        self.assertNotIn('sends', doc['tracks'][5])                          # traccia non in uso: non si salva
        self.assertEqual(doc['audio'][0]['sends'], {'rev1': 0.25})
        self.assertEqual(ps.validate_project(doc), [])
        back = ps.project_to_session(doc)
        self.assertEqual(back['track_sends'], {0: {'rev1': 0.5}})
        self.assertEqual(back['audio'][0]['sends'], {'rev1': 0.25})
        doc['tracks'][0]['sends'] = {'rev1': 3}
        with self.assertRaises(ps.ContractError):
            ps.validate_project(doc)
        doc['tracks'][0]['sends'] = {}
        with self.assertRaises(ps.ContractError):
            ps.validate_project(doc)


if __name__ == '__main__':
    unittest.main()
