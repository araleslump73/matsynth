"""Estensione di tastiera per parte (`keys`: lo, hi, octave, pedal): router, registrazione, salvataggio.

Router e DAW su FakeBackend; la tastiera finta chiama la vera callback d'ingresso (feed)."""

import copy
import json
import os
import shutil
import tempfile
import threading
import time
import unittest

import mido

import helpers
from helpers import FANTOM_NAME, FLUID_NAME, make_router, wait_until

import cc_learn
import midi_router
import project_store
from daw_recorder import MultiTrackDAW, RECORD_GRACE_S

FANTOM = {'client': 'FANTOM-08', 'port': 'FANTOM-08 MIDI 1'}
PIANO = {'client': 'PIANO', 'port': 'PIANO MIDI 1'}
PIANO_NAME = 'PIANO:PIANO MIDI 1 24:0'


def part(t, keys=None, in_ch=0, out_ch=None, alias='keyboard-main', monitor=True):
    p = midi_router.default_part(t)
    p['input'] = {'device_alias': alias, 'channel': in_ch}
    p['destination']['channel'] = t if out_ch is None else out_ch
    p['monitor'] = monitor
    if keys is not None:
        p['keys'] = dict(midi_router.KEYS_DEFAULT, **keys)
    return p


def parts_of(*special):
    """16 parti: quelle date, le altre su un canale d'ingresso che i test non usano."""
    out = [part(t, in_ch=15) for t in range(16)]
    for p in special:
        out[p['part_id']] = p
    return out


def on(note, ch=0, vel=90):
    return mido.Message('note_on', channel=ch, note=note, velocity=vel)


def off(note, ch=0):
    return mido.Message('note_off', channel=ch, note=note)


def cc(control, value, ch=0):
    return mido.Message('control_change', channel=ch, control=control, value=value)


class Base(unittest.TestCase):

    def setup_router(self, *special, **kw):
        self.router, self.be = make_router(parts=parts_of(*special), **kw)
        self.addCleanup(self.router.close)
        self.kb = self.be.inputs[FANTOM_NAME]
        self.out = self.be.outputs[FLUID_NAME]
        return self.router

    def keys(self, t, **keys):
        self.router.apply_part(midi_router.merge_part_patch(self.router.get_part(t), {'keys': keys}))

    def notes(self):
        return [('on' if m.type == 'note_on' and m.velocity else 'off', m.channel, m.note) for m in self.out.notes()]

    def ccs(self):
        return [(m.channel, m.control, m.value) for m in self.out.sent if m.type == 'control_change']

    def heard(self):
        got = []
        self.router.set_recorder(lambda parts, msg, now: got.append((tuple(parts), msg.type,
                                 getattr(msg, 'note', getattr(msg, 'control', None)),
                                 getattr(msg, 'velocity', getattr(msg, 'value', None)))))
        return got


class NoteTests(Base):

    def test_bounds_are_included(self):
        self.setup_router(part(0, {'lo': 48, 'hi': 60}))
        self.kb.feed(on(47), on(48), on(60), on(61))
        self.assertEqual(self.notes(), [('on', 0, 48), ('on', 0, 60)])

    def test_octave_applies_after_the_range_and_drops_out_of_midi(self):
        self.setup_router(part(0, {'lo': 20, 'hi': 127, 'octave': 4}))
        self.kb.feed(on(20), on(79), on(80), off(20), off(79), off(80))
        self.assertEqual(self.notes(), [('on', 0, 68), ('on', 0, 127), ('off', 0, 68), ('off', 0, 127)])
        self.setup_router(part(0, {'octave': -4}))
        self.kb.feed(on(47), on(48))
        self.assertEqual(self.notes(), [('on', 0, 0)])

    def test_split_same_input_channel(self):
        self.setup_router(part(0, {'hi': 59, 'octave': 1}), part(1, {'lo': 60}))
        got = self.heard()
        self.kb.feed(on(59), on(60), off(59), off(60))
        self.assertEqual(self.notes(), [('on', 0, 71), ('on', 1, 60), ('off', 0, 71), ('off', 1, 60)])
        self.assertEqual([g[:3] for g in got], [((0,), 'note_on', 71), ((1,), 'note_on', 60),
                                                ((0,), 'note_off', 71), ((1,), 'note_off', 60)])

    def test_layer_groups_parts_by_resulting_note(self):
        self.setup_router(part(0), part(1, {'octave': 1}), part(2), part(3, {'octave': 1}))
        got = self.heard()
        self.kb.feed(on(60))
        self.assertEqual(sorted(self.notes()), [('on', 0, 60), ('on', 1, 72), ('on', 2, 60), ('on', 3, 72)])
        self.assertEqual([g[:3] for g in got], [((0, 2), 'note_on', 60), ((1, 3), 'note_on', 72)])

    def test_change_while_holding_closes_the_note_that_started(self):
        for change in ({'octave': 2}, {'lo': 72}, {'hi': 40}):
            with self.subTest(change=change):
                self.setup_router(part(0))
                got = self.heard()
                self.kb.feed(on(60))
                self.keys(0, **change)
                self.kb.feed(off(60))
                self.assertEqual(self.notes(), [('on', 0, 60), ('off', 0, 60)])
                self.assertEqual([g[2] for g in got], [60, 60])
                self.assertFalse(any(self.out_live()))

    def out_live(self):
        return self.router._outs[FLUID_NAME].live_notes

    def test_entering_the_range_while_holding_does_not_send_a_stray_off(self):
        self.setup_router(part(0, {'lo': 72}))
        got = self.heard()
        self.kb.feed(on(60))
        self.keys(0, lo=0)
        self.kb.feed(off(60))
        self.assertEqual((self.notes(), got), ([], []))

    def test_note_on_velocity_zero_is_an_off(self):
        self.setup_router(part(0, {'octave': 1}))
        self.kb.feed(on(60))
        self.keys(0, octave=0)
        self.kb.feed(on(60, vel=0))
        self.assertEqual(self.notes(), [('on', 0, 72), ('off', 0, 72)])

    def test_same_key_twice_on_one_port_with_a_change_between(self):
        self.setup_router(part(0))
        self.kb.feed(on(60))
        self.keys(0, octave=1)
        self.kb.feed(on(60), off(60), off(60))
        self.assertEqual(sorted(self.notes()), [('off', 0, 60), ('off', 0, 72), ('on', 0, 60), ('on', 0, 72)])
        self.assertFalse(any(self.out_live()))

    def test_same_note_from_two_inputs_on_one_destination(self):
        reg = {'schema_version': 1, 'devices': [
            {'alias': 'keyboard-main', 'label': 'A', 'input': FANTOM, 'output': None, 'controls': None},
            {'alias': 'piano', 'label': 'B', 'input': PIANO, 'output': None, 'controls': None}]}
        self.setup_router(part(0), part(1, {'octave': 1}, alias='piano', out_ch=0),
                          inputs=(FANTOM_NAME, PIANO_NAME), registry=reg)
        kb2 = self.be.inputs[PIANO_NAME]
        self.kb.feed(on(60))
        kb2.feed(on(48))                               # stessa nota 60 dall'altra tastiera
        self.keys(1, octave=0)
        kb2.feed(off(48))
        self.kb.feed(off(60))
        self.assertEqual(self.notes(), [('on', 0, 60)] * 2 + [('off', 0, 60)] * 2)
        self.assertFalse(any(self.out_live()))

    def test_retrigger_without_off_does_not_grow(self):
        self.setup_router(part(0))
        for _ in range(50):
            self.kb.feed(on(60))
        ip = next(iter(self.router._ins.values()))
        self.assertLessEqual(len(ip.held[60]), midi_router.HELD_MAX)

    def test_polytouch_follows_its_note(self):
        self.setup_router(part(0, {'octave': 1}), part(1, {'lo': 90}))
        touch = mido.Message('polytouch', channel=0, note=60, value=30)
        self.kb.feed(on(60))
        self.keys(0, octave=0)
        self.kb.feed(touch)
        self.assertEqual([(m.channel, m.note) for m in self.out.sent if m.type == 'polytouch'], [(0, 72)])

    def test_other_messages_always_pass(self):
        self.setup_router(part(0, {'lo': 100, 'octave': 2, 'pedal': False}))
        self.kb.feed(mido.Message('pitchwheel', channel=0, pitch=100), mido.Message('aftertouch', channel=0, value=9),
                     cc(1, 50), cc(11, 60))
        self.assertEqual([m.type for m in self.out.sent], ['pitchwheel', 'aftertouch', 'control_change', 'control_change'])

    def test_drum_part_has_range_but_no_octave(self):
        self.setup_router(part(9, {'lo': 36, 'octave': 1}))
        self.kb.feed(on(35), on(36))
        self.assertEqual(self.notes(), [('on', 9, 36)])
        matdrum = part(2, {'octave': 1})
        matdrum['destination'] = {'kind': 'external', 'device_alias': 'matdrum', 'channel': 9}
        self.assertIsNone(midi_router.key_filter(matdrum))

    def test_default_uses_the_same_message_object(self):
        """Percorso veloce: niente copie ne' tabelle nuove se tutte le parti sono al predefinito."""
        self.setup_router(part(0), part(1))
        seen = []
        self.router.set_recorder(lambda parts, msg, now: seen.append((parts, msg)))
        m = on(60)
        self.kb.feed(m)
        self.assertEqual(len(seen), 1)
        self.assertIs(seen[0][1], m)
        ip = next(iter(self.router._ins.values()))
        self.assertIs(ip.notes[0][0], ip.notes[0][127])

    def test_band_hears_the_whole_keyboard(self):
        self.setup_router(part(0, {'lo': 100, 'octave': 1, 'pedal': False}))
        band = []
        self.router.set_band_listener(lambda m: band.append(m))
        msgs = [on(40), cc(64, 127), off(40)]
        self.kb.feed(*msgs)
        self.assertEqual(band, msgs)

    def test_send_track_does_not_filter(self):
        """Playback e band passano da send_track: mai filtrati ne' spostati."""
        self.setup_router(part(0, {'lo': 100, 'octave': 1, 'pedal': False}))
        self.router.send_track(0, on(40))
        self.router.send_track(0, cc(64, 127))
        self.assertEqual(self.notes(), [('on', 0, 40)])
        self.assertEqual(self.ccs(), [(0, 64, 127)])

    def test_keys_listener_gets_physical_keys_and_receiving_parts(self):
        self.setup_router(part(0, {'hi': 59, 'octave': 1}), part(1, {'lo': 50}, monitor=False))
        got = []
        self.kb.feed(on(40), off(40))                  # finestra chiusa: niente raccolto
        self.assertEqual(self.router._keys_seen, [])
        self.router.set_keys_listener(got.append)
        self.kb.feed(on(40), on(55), off(40), on(127))
        self.assertTrue(wait_until(lambda: sum(map(len, got)) == 4))
        self.assertEqual(sum(got, []), [[40, 90, [0]], [55, 90, [0, 1]], [40, 0, [0]], [127, 90, [1]]])
        self.assertLess(len(got), 4)                   # raggruppati


class PedalTests(Base):

    def test_split_with_pedal_off_only_on_the_bass(self):
        self.setup_router(part(0, {'hi': 59, 'pedal': False}), part(1, {'lo': 60}))
        got = self.heard()
        for c in (64, 66, 67):
            self.kb.feed(cc(c, 127), cc(c, 0))
        self.assertEqual({c[0] for c in self.ccs()}, {1})
        self.assertEqual(len(self.ccs()), 6)
        self.assertEqual({g[0] for g in got}, {(1,)})

    def test_switch_off_while_pressed_releases_only_that_part(self):
        self.setup_router(part(0), part(1))
        got = self.heard()
        self.kb.feed(cc(64, 127), cc(67, 80))
        del self.out.sent[:], got[:]
        self.keys(0, pedal=False)
        self.assertEqual(self.ccs(), [(0, 64, 0), (0, 67, 0)])
        self.assertEqual(got, [((0,), 'control_change', 64, 0), ((0,), 'control_change', 67, 0)])
        del self.out.sent[:]
        self.kb.feed(cc(64, 0), cc(67, 0))
        self.assertEqual(self.ccs(), [(1, 64, 0), (1, 67, 0)])

    def test_switch_off_with_pedal_up_sends_nothing(self):
        self.setup_router(part(0))
        self.kb.feed(cc(64, 127), cc(64, 0))
        del self.out.sent[:]
        self.keys(0, pedal=False)
        self.assertEqual(self.ccs(), [])

    def test_switch_on_while_pressed_waits_for_the_next_press(self):
        self.setup_router(part(0, {'pedal': False}))
        self.kb.feed(cc(64, 127))
        self.keys(0, pedal=True)
        self.kb.feed(cc(64, 100), cc(64, 70), cc(64, 0))     # il piede sale (pedale continuo): non conta
        self.assertEqual(self.ccs(), [])
        self.kb.feed(cc(64, 90), cc(64, 0))
        self.assertEqual(self.ccs(), [(0, 64, 90), (0, 64, 0)])

    def test_shared_channel_keeps_the_pedal_of_the_other_track(self):
        self.setup_router(part(0, out_ch=3), part(1, out_ch=3))
        self.kb.feed(cc(64, 127))
        del self.out.sent[:]
        self.keys(0, pedal=False)
        self.assertEqual(self.ccs(), [])                     # stesso canale: il pedale e' uno solo, lo tiene la 1
        self.keys(1, pedal=False)
        self.assertEqual(self.ccs(), [(3, 64, 0)])

    def test_scene_recall_that_switches_it_off_releases_too(self):
        self.setup_router(part(0))
        self.kb.feed(cc(66, 127))
        del self.out.sent[:]
        self.router.apply_part(part(0, {'pedal': False}), send='all')
        self.assertEqual(self.ccs(), [(0, 66, 0)])

    def test_press_racing_with_the_switch_never_stays_down(self):
        """La pressione gira nel thread del MIDI mentre l'interfaccia spegne: l'ultimo valore inviato e' sempre 0."""
        self.setup_router(part(0))
        for i in range(60):
            self.kb.feed(cc(64, 0))
            self.keys(0, pedal=True)
            self.kb.feed(cc(64, 0))
            del self.out.sent[:]
            gate = threading.Barrier(2)
            th = threading.Thread(target=lambda: (gate.wait(), self.kb.feed(cc(64, 127))))
            th.start()
            gate.wait()
            self.keys(0, pedal=False)
            th.join()
            sent = self.ccs()
            self.assertTrue(not sent or sent[-1] == (0, 64, 0), sent)

    def test_screen_state_does_not_see_the_pedal(self):
        """Pedale assegnato con MIDI learn: spento, ne' il comando ne' lo stato a schermo si muovono."""
        self.setup_router(part(0, {'pedal': False}), part(1))
        calls = []

        def learned(channel, control, value):
            calls.append((control, value))
            return (74, value) if control == 64 else False
        self.router.set_input_transform(None, learned)       # parti interne: device_alias None
        got = self.heard()
        self.kb.feed(cc(64, 127))
        self.assertEqual(self.ccs(), [(1, 74, 127)])
        self.assertEqual([g[:3] for g in got], [((1,), 'control_change', 74)])
        self.assertNotIn((0, '74'), self.router._in_cc)
        self.kb.feed(cc(11, 5))
        self.assertIn((0, 11, 5), self.ccs())

    def test_learned_pedal_released_through_its_function(self):
        state = {'v': 0}

        class State:
            def values(self):
                return {'drive': state['v']}

            def update(self, d):
                state['v'] = d['drive']
                return d
        learn = cc_learn.cc_instrument({'drive': 20}, State(), lambda c: None,
                                       saved={'64': {'target': 'drive', 'mode': 'abs'}})
        self.setup_router(part(0))
        self.router.set_input_transform(None, learn.translate, per_channel=False)
        self.kb.feed(cc(64, 127))
        got = self.heard()
        self.keys(0, pedal=False)
        self.assertEqual(state['v'], 0)
        self.assertEqual([g[2:] for g in got], [(20, 0)])


class RecordTests(Base):

    def record(self, *special):
        self.setup_router(*special)
        daw = MultiTrackDAW(bpm=120, router=self.router)
        self.addCleanup(daw.stop_all)
        self.router.set_recorder(daw._on_router_input)
        for p in special:
            daw.arm_track(p['part_id'], True)
        self.assertTrue(daw.start_recording())
        time.sleep(RECORD_GRACE_S + 0.03)
        return daw

    @staticmethod
    def data(daw, t):
        return [list(d) for _, d in daw.tracks[t]]

    def test_records_what_is_heard_and_plays_it_back_unchanged(self):
        daw = self.record(part(0, {'hi': 59, 'octave': 1, 'pedal': False}), part(1, {'lo': 60}))
        self.kb.feed(on(40), on(60), cc(64, 127))
        self.keys(0, octave=2)                               # a nota tenuta
        time.sleep(0.03)
        self.kb.feed(off(40), off(60), cc(64, 0))
        daw.stop_recording()
        self.assertEqual([d[:2] for d in self.data(daw, 0)], [[0x90, 52], [0x80, 52]])
        self.assertEqual([d[:2] for d in self.data(daw, 1) if d[0] & 0xF0 != 0xB0], [[0x91, 60], [0x81, 60]])
        self.assertEqual([d for d in self.data(daw, 1) if d[0] & 0xF0 == 0xB0], [[0xB1, 64, 127], [0xB1, 64, 0]])
        # riproduzione: range che escluderebbe la nota, ottava e pedale spento non toccano il registrato
        self.keys(0, lo=100, hi=127, octave=3)
        self.keys(1, lo=0, hi=1, pedal=False)
        del self.out.sent[:]
        daw.timeline_position = 0.0
        self.assertTrue(daw.start_playback())
        self.assertTrue(wait_until(lambda: len(self.out.notes()) >= 4))
        self.assertEqual(sorted(set(self.notes())), [('off', 0, 52), ('off', 1, 60), ('on', 0, 52), ('on', 1, 60)])
        self.assertIn((1, 64, 127), self.ccs())

    def test_switch_off_while_pressed_is_in_the_take(self):
        daw = self.record(part(0))
        self.kb.feed(on(60), cc(64, 127))
        time.sleep(0.03)
        self.keys(0, pedal=False)
        time.sleep(0.03)
        self.kb.feed(off(60), cc(64, 0))
        daw.stop_recording()
        self.assertEqual([d for d in self.data(daw, 0) if d[0] & 0xF0 == 0xB0], [[0xB0, 64, 127], [0xB0, 64, 0]])


class ModelTests(unittest.TestCase):

    def test_validators_agree(self):
        full = {'lo': 0, 'hi': 127, 'octave': 0, 'pedal': True}
        good = [full, {'lo': 5, 'hi': 5, 'octave': -4}, dict(full, octave=4, pedal=False)]
        bad = [None, {}, [], dict(full, lo=-1), dict(full, hi=128), dict(full, lo=61, hi=60), dict(full, octave=5),
               dict(full, octave=True), dict(full, pedal=1), dict(full, pedal=None), dict(full, x=1),
               {'lo': 0, 'hi': 127}]
        for keys, ok in [(k, True) for k in good] + [(k, False) for k in bad]:
            p = dict(midi_router.default_part(0), keys=keys)
            with self.subTest(keys=keys):
                if ok:
                    midi_router.validate_part(p, 0)
                    project_store.validate_part(p, '', 0)
                    continue
                with self.assertRaises(midi_router.RouterError) as a:
                    midi_router.validate_part(p, 0)
                with self.assertRaises(project_store.ContractError) as b:
                    project_store.validate_part(p, '', 0)
                self.assertEqual((a.exception.details['path'], a.exception.details['reason']),
                                 (b.exception.path, b.exception.reason if hasattr(b.exception, 'reason')
                                  else b.exception.details['reason']))

    def test_patch_merges_fields_and_default_disappears(self):
        p = midi_router.merge_part_patch(midi_router.default_part(0), {'keys': {'lo': 60}})
        self.assertEqual(p['keys'], {'lo': 60, 'hi': 127, 'octave': 0, 'pedal': True})
        p = midi_router.merge_part_patch(p, {'keys': {'pedal': False}})
        self.assertEqual((p['keys']['lo'], p['keys']['pedal']), (60, False))
        p = midi_router.merge_part_patch(p, {'keys': {'lo': 0, 'hi': 127, 'octave': 0}})
        self.assertEqual(p['keys'], {'lo': 0, 'hi': 127, 'octave': 0, 'pedal': False})   # il pedale non si tocca
        self.assertNotIn('keys', midi_router.merge_part_patch(p, {'keys': {'pedal': True}}))
        with self.assertRaises(midi_router.RouterError):
            midi_router.merge_part_patch(p, {'keys': {'lo': 100, 'hi': 50}})

    def test_instrument_change_keeps_keys(self):
        p = midi_router.merge_part_patch(midi_router.default_part(0), {'keys': {'lo': 60, 'pedal': False}})
        ext = midi_router.merge_part_patch(p, {'destination': {'kind': 'external', 'device_alias': 'organ', 'channel': 0}})
        self.assertEqual(ext['keys'], p['keys'])

    def test_new_track_starts_with_the_whole_keyboard(self):
        parts = midi_router.default_parts()
        parts[1]['keys'] = {'lo': 60, 'hi': 70, 'octave': 0}
        self.assertNotIn('keys', midi_router.new_track_part(parts, {0}, 1))


class AppTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_keys_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.app.send_fluid = lambda command: 'OK'
        r = self.app.router
        r.close()
        r.backend = helpers.FakeBackend(inputs=(FANTOM_NAME,), outputs=(FLUID_NAME,))
        for t in range(16):
            r.apply_part(midi_router.default_part(t), send='none')
        r.refresh_ports()
        self.addCleanup(lambda: [r.apply_part(midi_router.default_part(t), send='none') for t in range(16)])
        self.addCleanup(self.app.daw.stop_all)
        self.client = self.app.app.test_client()

    def patch(self, t, body):
        return self.client.patch(f'/api/parts/{t}', json=body)

    def keys_of(self, t):
        return self.app.router.get_part(t).get('keys')

    def test_patch_saves_the_part(self):
        r = self.patch(1, {'keys': {'lo': 36, 'hi': 59, 'octave': 1, 'pedal': False}})
        self.assertEqual(r.status_code, 200)
        want = {'lo': 36, 'hi': 59, 'octave': 1, 'pedal': False}
        self.assertEqual(r.get_json()['part']['keys'], want)
        with self.app.STATE_LOCK:
            parts, src = midi_router.parts_from_state(self.app.get_last_state())
        self.assertEqual((parts[1]['keys'], src), (want, 'parts'))
        bad = self.patch(1, {'keys': {'lo': 80, 'hi': 59}})
        self.assertEqual(bad.get_json()['error']['details']['path'], 'parts[1].keys.hi')
        self.assertEqual(self.keys_of(1), want)

    def test_instrument_undo_and_duplicate_keep_keys(self):
        self.patch(0, {'keys': {'hi': 59}})
        self.patch(0, {'destination': {'kind': 'external', 'device_alias': 'organ', 'channel': 0}})
        self.assertEqual(self.keys_of(0)['hi'], 59)
        self.patch(0, {'keys': {'hi': 47}})                  # dopo il cambio: Annulla dello strumento non la tocca
        self.app._parts_restore({0: dict(midi_router.default_part(0), keys={'lo': 0, 'hi': 59, 'octave': 0})})
        self.assertEqual(self.app.router.get_part(0)['destination']['kind'], 'internal')
        self.assertEqual(self.keys_of(0)['hi'], 47)
        self.assertIsNone(self.app._copy_part_config(0, 4))
        self.assertEqual(self.keys_of(4), self.keys_of(0))
        self.app._copy_part_config(5, 4)                     # sorgente al predefinito
        self.assertIsNone(self.keys_of(4))

    def test_scene_round_trip_and_old_scenes(self):
        keys = {'lo': 36, 'hi': 59, 'octave': -1, 'pedal': False}
        self.patch(2, {'keys': keys})
        r = self.client.post('/api/scenes', json={'name': 'Split'})
        self.assertIn(r.status_code, (200, 201), r.get_json())
        body = r.get_json()
        sid = (body.get('scene') or body.get('scene_meta') or body)['id']
        self.patch(2, {'keys': dict(midi_router.KEYS_DEFAULT)})
        self.assertIsNone(self.keys_of(2))
        r = self.client.post(f'/api/scenes/{sid}/recall', json={'allow_partial': True, 'discard_changes': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.keys_of(2), keys)
        # la stessa scena com'era nei file vecchi: senza `pedal`, poi senza `keys`
        path = next(os.path.join(d, f) for d, _, fs in os.walk(self.tmp) for f in fs if sid in f)
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
        for mutate, want in ((lambda k: k.pop('pedal'), True), (None, None)):
            old = copy.deepcopy(doc)
            if mutate:
                mutate(old['parts'][2]['keys'])
            else:
                del old['parts'][2]['keys']
            project_store.validate_scene(old)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(old, f)
            self.patch(2, {'keys': {'pedal': False, 'octave': 3}})
            r = self.client.post(f'/api/scenes/{sid}/recall', json={'allow_partial': True, 'discard_changes': True})
            self.assertEqual(r.status_code, 200, r.get_json())
            part2 = self.app.router.get_part(2)
            self.assertTrue(midi_router.pedal_on(part2))
            self.assertEqual('keys' in part2, bool(want))

    def test_project_round_trip(self):
        keys = {'lo': 60, 'hi': 127, 'octave': 0, 'pedal': False}
        self.patch(3, {'keys': keys})
        r = self.client.post('/api/projects/save_as', json={'name': 'Split'})
        self.assertIn(r.status_code, (200, 201), r.get_json())
        pid = r.get_json()['project_state']['id']
        self.patch(3, {'keys': dict(midi_router.KEYS_DEFAULT)})
        r = self.client.post('/api/projects/open', json={'id': pid, 'discard_changes': True, 'allow_partial': True,
                                                         'soundfont': 'keep_current'})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.keys_of(3), keys)

    def test_keys_sub_sends_only_while_the_window_is_open(self):
        ws = self.app.socketio.test_client(self.app.app)
        self.addCleanup(ws.disconnect)
        kb = self.app.router.backend.inputs[FANTOM_NAME]

        def played():
            return [e for e in ws.get_received() if e['name'] == 'keys_played']
        kb.feed(on(60))
        time.sleep(0.1)
        self.assertEqual(played(), [])
        ws.emit('keys_sub', {'on': True})
        kb.feed(off(60), on(61))
        got = []
        self.assertTrue(wait_until(lambda: got.extend(played()) or got))
        self.assertEqual(got[0]['args'][0]['notes'], [[60, 0, [0]], [61, 90, [0]]])
        ws.emit('keys_sub', {'on': False})
        self.assertIsNone(self.app.router._keys_fn)


if __name__ == '__main__':
    unittest.main()
