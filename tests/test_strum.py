"""Strum delle chitarre (strum.py, router) e sustain delle parti interne (NRPN di FluidSynth)."""
import os
import re
import sys
import unittest

import mido

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import midi_router
import project_store
import strum
from helpers import FLUID_NAME, make_router, wait_until

CPP = os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'guitar', 'guitard.cpp')


def _guitar_part(t=0, program=27, strum_v=40, speed=127):
    p = midi_router.default_part(t)
    p['sound'] = {'bank': 0, 'program': program, 'name': 'Clean Guitar'}
    p['cc'][strum.STRUM_KEY] = strum_v
    p['cc'][strum.SPEED_KEY] = speed
    return p


class PureTest(unittest.TestCase):
    def test_constants_match_guitard(self):
        with open(CPP, encoding='utf-8') as f:
            src = f.read()
        m = re.search(r'kStrumWindowMs = ([\d.]+), kStrumMinMs = ([\d.]+), kStrumMaxMs = ([\d.]+), '
                      r'kStrumVelDrop = ([\d.]+)f, kStrumResetMs = ([\d.]+),\s*kStrumLateMs = ([\d.]+);', src)
        self.assertIsNotNone(m, 'costanti GUITAR-STRUM di guitard.cpp')
        self.assertEqual([float(x) for x in m.groups()],
                         [strum.WINDOW_MS, strum.MIN_MS, strum.MAX_MS, strum.VEL_DROP, strum.RESET_MS, strum.LATE_MS])

    def test_spacing_is_exponential(self):
        self.assertAlmostEqual(strum.spacing_ms(127), strum.MIN_MS)
        self.assertAlmostEqual(strum.spacing_ms(0), strum.MAX_MS)
        self.assertAlmostEqual(strum.spacing_ms(64), 25, delta=1)
        self.assertGreaterEqual(strum.WINDOW_MS, 25)       # un accordo suonato a mano sparge le note di 10-40 ms

    def test_steps_match_guitar_params(self):
        import guitar_params
        self.assertEqual(strum.STEPS, guitar_params.STRUM_STEPS)
        self.assertEqual([strum.mode_of(v) for v in strum.STEPS.values()], [0, 1, 2, 3])

    def test_down_up_and_alternate(self):
        chord = [(64, 100, False), (52, 100, False), (59, 100, False)]
        ev, nxt = strum.plan(chord, 1, 127, 10.0, None, True)
        self.assertEqual([n for _d, n, _v, _o in ev], [52, 59, 64])
        self.assertEqual([v for _d, _n, v, _o in ev], [100, 96, 92])
        self.assertAlmostEqual(ev[1][0], strum.MIN_MS / 1000.0)
        ev, _ = strum.plan(chord, 3, 0, 10.0, None, True)
        self.assertEqual([n for _d, n, _v, _o in ev], [64, 59, 52])
        self.assertAlmostEqual(ev[2][0], 2 * strum.MAX_MS / 1000.0)
        # alternato: giu', su, poi dopo una pausa lunga di nuovo giu'
        ev, nxt = strum.plan(chord, 2, 64, 10.0, None, True)
        self.assertEqual(ev[0][1], 52)
        ev, nxt = strum.plan(chord, 2, 64, 10.5, 10.0, nxt)
        self.assertEqual(ev[0][1], 64)
        ev, nxt = strum.plan(chord, 2, 64, 13.0, 10.5, nxt)
        self.assertEqual(ev[0][1], 52)

    def test_only_soundfont_guitars(self):
        p = _guitar_part()
        self.assertEqual(strum.active_for(p), 1)
        p['sound']['program'] = 0
        self.assertEqual(strum.active_for(p), 0)
        p = _guitar_part(strum_v=0)
        self.assertEqual(strum.active_for(p), 0)
        p = _guitar_part()
        p['destination'] = {'kind': 'external', 'device_alias': 'cguitar', 'channel': 0}
        self.assertEqual(strum.active_for(p), 0)

    def test_strummer_note_off_of_queued_note(self):
        now = [0.0]
        s = strum.Strummer(lambda: now[0])
        self.assertTrue(s.note_on(0, 60, 90, 'ctx'))
        self.assertFalse(s.note_on(0, 64, 90, 'ctx'))
        self.assertTrue(s.note_off(0, 64))            # non ancora partita: la chiude lo strum
        self.assertFalse(s.note_off(0, 70))
        gen, ev, _damps = s.collect(0, 1, 127)
        self.assertEqual([(n, v) for _d, n, v, _c in ev], [(60, 90), (64, 86)])
        self.assertEqual(s.fired(0, 60, gen), (True, False, 0.0))
        now[0] = 0.004
        self.assertEqual(s.fired(0, 64, gen), (True, True, 0.0))
        # clear: le note in coda non partono piu'
        s.clear(0)
        s.note_on(0, 60, 90, 'ctx')
        gen, ev, _damps = s.collect(0, 1, 127)
        s.clear(0)
        self.assertEqual(s.fired(0, 60, gen), (False, False, 0.0))

    def test_late_note_joins_the_strum_in_order(self):
        now = [10.0]
        s = strum.Strummer(lambda: now[0])
        for n in (55, 48, 64):                        # accordo in raccolta
            s.note_on(0, n, 100, 'c')
        gen, ev, _damps = s.collect(0, 1, 64)                 # giu': 48 55 64
        gap = strum.spacing_s(64)
        self.assertEqual([n for _d, n, _v, _c in ev], [48, 55, 64])
        now[0] += 0.004                               # 60 arriva 4 ms dopo: ritardataria, va fra 55 e 64
        r = s.note_on(0, 60, 100, 'c')
        self.assertIsInstance(r, tuple)
        g2, delay, note, vel, _c = r
        self.assertEqual((g2, note, vel), (gen, 60, 92))
        self.assertAlmostEqual(delay, 2 * gap - 0.004)
        # 64 slitta di un passo: alla sua ora vecchia deve aspettare ancora
        now[0] = 10.0 + 2 * gap
        ok, _close, wait = s.fired(0, 64, gen)
        self.assertFalse(ok)
        self.assertAlmostEqual(wait, gap)
        self.assertEqual(s.fired(0, 60, gen), (True, False, 0.0))
        now[0] = 10.0 + 3 * gap
        self.assertEqual(s.fired(0, 64, gen), (True, False, 0.0))
        # finita la finestra delle ritardatarie, una nota apre un accordo nuovo
        now[0] += strum.LATE_MS / 1000.0
        self.assertIs(s.note_on(0, 67, 100, 'c'), True)

    def test_late_note_in_an_up_strum(self):
        now = [0.0]
        s = strum.Strummer(lambda: now[0])
        s.note_on(0, 52, 100, 'c')
        s.note_on(0, 64, 100, 'c')
        s.collect(0, 3, 127)                          # su: 64 52
        _g, _d, _n, vel, _c = s.note_on(0, 59, 100, 'c')
        self.assertEqual(vel, 96)                     # posto 1: dopo il 64


class RouterStrumTest(unittest.TestCase):
    def _router(self, part):
        parts = midi_router.default_parts()
        parts[0] = part
        router, be = make_router(parts=parts, console=lambda cmd: True)
        return router, be.outputs[FLUID_NAME]

    def test_chord_comes_out_staggered_low_to_high(self):
        router, out = self._router(_guitar_part(speed=40))    # ~50 ms fra le note
        for n in (64, 52, 59):
            router.send_track(0, mido.Message('note_on', channel=0, note=n, velocity=100))
        self.assertEqual(out.notes(), [])                    # trattenute nella finestra
        self.assertTrue(wait_until(lambda: len(out.notes()) == 3, timeout=2))
        self.assertEqual([m.note for m in out.notes()], [52, 59, 64])
        self.assertEqual([m.velocity for m in out.notes()], [100, 96, 92])

    def test_quick_note_off_closes_after_its_note_on(self):
        router, out = self._router(_guitar_part(speed=0))
        router.send_track(0, mido.Message('note_on', channel=0, note=52, velocity=100))
        router.send_track(0, mido.Message('note_on', channel=0, note=64, velocity=100))
        router.send_track(0, mido.Message('note_off', channel=0, note=64, velocity=0))
        self.assertTrue(wait_until(lambda: len(out.notes()) == 3, timeout=2))
        self.assertEqual([(m.type, m.note) for m in out.notes()], [('note_on', 52), ('note_on', 64), ('note_off', 64)])

    def test_panic_drops_queued_notes(self):
        router, out = self._router(_guitar_part(speed=0))
        for n in (52, 59, 64, 67):
            router.send_track(0, mido.Message('note_on', channel=0, note=n, velocity=100))
        self.assertTrue(wait_until(lambda: len([m for m in out.notes() if m.type == 'note_on']) >= 1, timeout=2))
        router.panic()
        import time
        time.sleep(0.25)
        ons = [m.note for m in out.notes() if m.type == 'note_on']
        self.assertLess(len(ons), 4)

    def test_no_strum_on_other_sounds(self):
        p = _guitar_part()
        p['sound']['program'] = 0
        router, out = self._router(p)
        router.send_track(0, mido.Message('note_on', channel=0, note=60, velocity=100))
        self.assertEqual([m.note for m in out.notes()], [60])

    def test_strum_ccs_never_reach_fluidsynth(self):
        router, out = self._router(_guitar_part())
        router.send_track(0, mido.Message('control_change', channel=0, control=86, value=80))
        router.send_track(0, mido.Message('control_change', channel=0, control=87, value=10))
        self.assertEqual(out.of_type('control_change'), [])


class StringsTest(unittest.TestCase):
    """Corde reali delle chitarre del SoundFont (strings.py, CC88 della parte)."""

    def test_pick_like_guitard(self):
        import strings
        self.assertEqual(strings.pick(40, [None] * 6), 0)            # il Mi basso c'e' solo sulla prima corda
        self.assertEqual(strings.pick(64, [None] * 6), 5)            # Mi acuto a vuoto: la corda libera piu' acuta
        self.assertEqual(strings.pick(64, [None, None, None, None, 1, 2]), 3)   # Mi e Si occupate: il Sol (9° tasto)
        self.assertEqual(strings.pick(64, [None, None, None, 7, 1, 2]), 2)      # anche il Sol occupato: il Re
        self.assertEqual(strings.pick(64, [4, 3, 2, 7, 1, 5]), 4)                # tutte occupate: la piu' vecchia che la raggiunge
        self.assertEqual(strings.fold(30), 42)
        self.assertEqual(strings.fold(100), 88)

    def test_same_note_and_seventh_note(self):
        import strings
        st = strings.Strings()
        self.assertEqual(st.note_on(0, 64), (64, []))
        self.assertEqual(st.note_on(0, 64), (64, [64]))             # stessa nota: ripizzica
        st.note_off(0, 64)
        self.assertEqual(st.note_on(0, 64), (64, []))
        for n in (40, 45, 50, 55, 59):
            self.assertEqual(st.note_on(0, n), (n, []))
        # sei corde piene (La, Re, Sol, Si arrivano al 62): la settima nota ferma la piu' vecchia che la raggiunge
        self.assertEqual(st.note_on(0, 62), (62, [45]))
        st.clear(0)
        self.assertEqual(st.note_on(0, 62), (62, []))

    def test_below_low_e_plays_an_octave_up(self):
        import strings
        st = strings.Strings()
        self.assertEqual(st.note_on(0, 38), (50, []))               # il Re sotto il Mi basso suona un'ottava sopra
        self.assertEqual(st.note_off(0, 38), 50)                    # e il note-off chiude quella
        self.assertEqual(st.note_off(0, 38), 38)

    def test_router_octave_fold(self):
        got = self._played(None, [38])
        self.assertEqual(got, [('note_on', 50)])
        part = _guitar_part(strum_v=0)
        router, out = _router_for(part)
        router.send_track(0, mido.Message('note_on', channel=0, note=38, velocity=90))
        router.send_track(0, mido.Message('note_off', channel=0, note=38, velocity=0))
        self.assertEqual([(m.type, m.note) for m in out.notes()], [('note_on', 50), ('note_off', 50)])
        self.assertEqual(self._played(0, [38]), [('note_on', 38)])    # interruttore spento: la nota com'e'

    def test_on_default_and_switch(self):
        import strings
        self.assertTrue(strings.on({}))
        self.assertTrue(strings.on({strings.REAL_KEY: 127}))
        self.assertFalse(strings.on({strings.REAL_KEY: 0}))

    def _played(self, real, notes):
        part = _guitar_part(strum_v=0)
        if real is not None:
            part['cc'][strings_key()] = real
        router, out = _router_for(part)
        for n in notes:
            router.send_track(0, mido.Message('note_on', channel=0, note=n, velocity=90))
        return [(m.type, m.note) for m in out.notes()]

    def test_router_cuts_the_string(self):
        # E4 (64) poi E3-fretted... le due note 64 e 64 sono la stessa corda: la seconda ferma la prima
        got = self._played(None, [64, 64])
        self.assertEqual(got, [('note_on', 64), ('note_off', 64), ('note_on', 64)])

    def test_router_seventh_note_cuts_oldest(self):
        got = self._played(None, [40, 45, 50, 55, 59, 64, 62])
        self.assertEqual(got[-2:], [('note_off', 45), ('note_on', 62)])   # il La 45 e' la nota piu' vecchia fra le corde che arrivano al 62

    def test_switch_off_plays_everything(self):
        got = self._played(0, [40, 45, 50, 55, 59, 64, 62, 62])
        self.assertTrue(all(t == 'note_on' for t, _n in got))
        self.assertEqual(len(got), 8)

    def test_not_for_other_instruments(self):
        part = _guitar_part(strum_v=0, program=0)                  # pianoforte: niente corde
        router, out = _router_for(part)
        for n in (64, 64):
            router.send_track(0, mido.Message('note_on', channel=0, note=n, velocity=90))
        self.assertEqual([m.type for m in out.notes()], ['note_on', 'note_on'])

    def test_cc88_never_reaches_fluidsynth(self):
        router, out = _router_for(_guitar_part())
        router.send_track(0, mido.Message('control_change', channel=0, control=88, value=0))
        self.assertEqual(out.of_type('control_change'), [])


def strings_key():
    import strings
    return strings.REAL_KEY


def _router_for(part):
    parts = midi_router.default_parts()
    parts[0] = part
    router, be = make_router(parts=parts, console=lambda cmd: True)
    return router, be.outputs[FLUID_NAME]


class ToneTest(unittest.TestCase):
    def test_nrpn_values(self):
        self.assertEqual(midi_router.tone_nrpn(64), [(99, 120), (98, 8), (38, 0), (6, 64)])      # 8192: nessuno spostamento
        up = midi_router.tone_nrpn(127)
        self.assertGreater((up[3][1] << 7) | up[2][1], 8192)
        down = midi_router.tone_nrpn(0)
        self.assertLess((down[3][1] << 7) | down[2][1], 8192)

    def test_cc89_goes_as_nrpn(self):
        router, out = _router_for(_guitar_part())
        router.send_track(0, mido.Message('control_change', channel=0, control=89, value=127))
        self.assertEqual([(m.control) for m in out.of_type('control_change')], [99, 98, 38, 6])


class SustainTest(unittest.TestCase):
    def test_nrpn_values(self):
        self.assertEqual(midi_router.sustain_nrpn(0), [(99, 120), (98, 37), (38, 0), (6, 64)])     # 8192: nessuno
        d127 = 8192 - 1440
        self.assertEqual(midi_router.sustain_nrpn(127), [(99, 120), (98, 37), (38, d127 & 127), (6, d127 >> 7)])
        lo = midi_router.sustain_nrpn(1)
        self.assertEqual((lo[3][1] << 7) | lo[2][1], 8192 - 1440 + 397)

    def test_console_and_live_cc(self):
        cmds = []
        p = _guitar_part()
        parts = midi_router.default_parts()
        parts[0] = p
        router, be = make_router(parts=parts, console=lambda c: cmds.append(c) or True)
        self.assertEqual(router.send_part_cc(0, 85, 127), 'sent')
        self.assertEqual(cmds, [f'cc 0 {c} {v}' for c, v in midi_router.sustain_nrpn(127)])
        self.assertEqual(router.get_part(0)['cc']['85'], 127)
        self.assertEqual(router.send_part_cc(0, 86, 80), 'sent')       # strum: solo memorizzato
        self.assertEqual(len(cmds), 4)
        out = be.outputs[FLUID_NAME]
        router.send_track(0, mido.Message('control_change', channel=0, control=85, value=127))   # playback, tastiera
        self.assertEqual([(m.control, m.value) for m in out.of_type('control_change')], midi_router.sustain_nrpn(127))

    def test_part_validation_accepts_router_keys(self):
        p = _guitar_part()
        p['cc']['85'] = 30
        midi_router.validate_part(p, 0)
        project_store.validate_part(p, '', 0)

    def test_sound_change_resets_sustain_keeps_strum(self):
        cur = _guitar_part()
        cur['cc']['85'] = 90
        new = midi_router.merge_part_patch(cur, {'sound': {'bank': 0, 'program': 25, 'name': None}})
        changed = midi_router.reset_sound_controls(cur, new, {'sound': {}})
        self.assertIn('85', changed)
        self.assertEqual(new['cc']['85'], 0)
        self.assertEqual(new['cc'][strum.STRUM_KEY], 40)


if __name__ == '__main__':
    unittest.main()


class RetiredControlsTest(unittest.TestCase):
    def test_old_presets_and_scenes_still_load(self):
        import guitar_params
        import guitar_presets
        import project_store
        old = dict(guitar_params.CLASSICAL.defaults(), legato=127, harmonics=90)
        del old['real']
        e = guitar_presets.clean_user(guitar_params.CLASSICAL, {'id': 1, 'name': 'vecchio', 'values': old})
        self.assertEqual(e['values'], guitar_params.CLASSICAL.defaults())
        project_store.validate_guitar('cguitar', {'legato': 127, 'harmonics': 0, 'bright': 70})
        self.assertEqual(guitar_params.CLASSICAL.normalize({'legato': 127, 'bright': 70})['bright'], 70)
        self.assertNotIn('legato', guitar_params.CLASSICAL.normalize({'legato': 127}))


class GuitarNotesEventTest(unittest.TestCase):
    """Evento `guitar_notes` (dita sul manico del pannello Chitarra): note vere, quando partono davvero."""

    def _router(self, part, t=0):
        parts = midi_router.default_parts()
        parts[t] = part
        events = []
        router, be = make_router(parts=parts, console=lambda cmd: True, emit=lambda e, p: events.append((e, p)))
        return router, events

    @staticmethod
    def _notes(events):
        return [n for e, p in events if e == 'guitar_notes' for n in p['notes']]

    def test_strummed_chord_arrives_with_real_offsets(self):
        router, events = self._router(_guitar_part(speed=40))   # ~50 ms fra le corde
        for n in (64, 52, 59):
            router.send_track(0, mido.Message('note_on', channel=0, note=n, velocity=100))
        self.assertTrue(wait_until(lambda: len(self._notes(events)) == 3, timeout=2))
        got = self._notes(events)
        self.assertEqual([(t, n, v) for t, n, v, _ in got], [(0, 52, 100), (0, 59, 96), (0, 64, 92)])
        self.assertTrue(all(isinstance(n[3], int) and n[3] >= 0 for n in got))

    def test_note_off_and_folded_note(self):
        router, events = self._router(_guitar_part(strum_v=0))
        router.send_track(0, mido.Message('note_on', channel=0, note=30, velocity=90))   # sotto il Mi basso
        router.send_track(0, mido.Message('note_off', channel=0, note=30, velocity=0))
        self.assertTrue(wait_until(lambda: len(self._notes(events)) == 2, timeout=2))
        self.assertEqual([(n[1], n[2]) for n in self._notes(events)], [(42, 90), (42, 0)])

    def test_classical_part_reported(self):
        p = midi_router.default_part(3)
        p['destination'] = {'kind': 'external', 'device_alias': strum.CLASSICAL_ALIAS, 'channel': 0}
        self.assertTrue(strum.is_any_guitar(p))
        self.assertTrue(strum.is_any_guitar(_guitar_part()))
        self.assertFalse(strum.is_any_guitar(midi_router.default_part(1)))

    def test_other_sounds_silent_and_panic_clears(self):
        p = _guitar_part()
        p['sound']['program'] = 0
        router, events = self._router(p)
        router.send_track(0, mido.Message('note_on', channel=0, note=60, velocity=100))
        router.panic()
        self.assertTrue(wait_until(lambda: len(self._notes(events)) >= 1, timeout=2))
        self.assertEqual(self._notes(events), [[-1, -1, 0, 0]])


def _prm(**cc):
    """Params da nomi (sync=127...) invece che da chiavi CC."""
    return strum.Params({strum.KEY_OF[k]: v for k, v in cc.items()})


class ShapeTest(unittest.TestCase):
    """Forma della pennata e modo "a tempo" (strum.plan, Params)."""
    CHORD = [(64, 100, False), (52, 100, False), (59, 100, False), (55, 100, False)]

    def test_defaults_are_the_old_strum(self):
        a = strum.plan(self.CHORD, 1, 64, 10.0, None, True)
        b = strum.plan(self.CHORD, 1, 64, 10.0, None, True, strum.Params({}))
        self.assertEqual(a, b)
        self.assertEqual([v for _d, _n, v, _o in a[0]], [100, 96, 92, 88])

    def test_params_decode(self):
        p = _prm(sync=127, swing=127, ring=127, profile=0, up_vel=0, up_n=0)
        self.assertTrue(p.is_sync)
        self.assertAlmostEqual(p.swing_frac, 0.75)
        self.assertAlmostEqual(p.ring_s, 0.4)
        self.assertAlmostEqual(p.drop, 0.08)
        self.assertAlmostEqual(p.up_scale, 0.5)
        self.assertEqual(p.n_up, 2)
        self.assertAlmostEqual(strum.Params({}).ring_s, 0.15, delta=0.002)

    def test_alternate_direction_comes_from_the_slot_when_synced(self):
        import strum_clock
        T = strum_clock.tempo_map_mod.TempoMap.constant(120)
        M = strum_clock.meter_map_mod.MeterMap.constant(strum_clock.meter_mod.normalize(4, 4))
        p = _prm(sync=127)
        order = []
        for beat in (0, 0.5, 1.0, 1.5):       # una pennata ogni croma: giu' su giu' su
            slot = strum_clock.locate(beat, T, M)
            ev, _ = strum.plan(self.CHORD, 2, 127, 10.0 + beat, 10.0 + beat - 0.5, True, p, slot)
            order.append(ev[0][1] < ev[-1][1])
        self.assertEqual(order, [True, False, True, False])
        # senza il comando a tempo l'alternato resta quello di prima, anche con lo slot
        ev, nxt = strum.plan(self.CHORD, 2, 127, 10.0, None, True, strum.Params({}), slot)
        self.assertTrue(ev[0][1] < ev[-1][1])
        self.assertFalse(nxt)

    def test_the_hand_skips_a_beat_of_silence(self):
        # giu' su (stesso accordo) con una croma saltata: la seconda pennata e' ancora una giu'
        import strum_clock
        T = strum_clock.tempo_map_mod.TempoMap.constant(120)
        M = strum_clock.meter_map_mod.MeterMap.constant(strum_clock.meter_mod.normalize(4, 4))
        p = _prm(sync=127)
        ev, _ = strum.plan(self.CHORD, 2, 127, 11.0, 10.0, False, p, strum_clock.locate(1.0, T, M))
        self.assertLess(ev[0][1], ev[-1][1])

    def test_accents_follow_the_meter(self):
        import strum_clock
        T = strum_clock.tempo_map_mod.TempoMap.constant(120)
        M = strum_clock.meter_map_mod.MeterMap.constant(strum_clock.meter_mod.normalize(3, 4))
        p = _prm(sync=127, acc_bar=127, acc_pulse=127)
        firsts = []
        for beat in (0, 0.5, 1, 2):      # battere, levare, secondo tempo, terzo tempo
            ev, _ = strum.plan([(60, 80, False)], 1, 64, 10.0, None, True, p, strum_clock.locate(beat, T, M))
            firsts.append(ev[0][2])
        self.assertEqual(firsts, [104, 80, 96, 96])

    def test_accel_keeps_the_total_time_and_tightens_the_last_strings(self):
        flat, _ = strum.plan(self.CHORD, 1, 64, 10.0, None, True)
        acc, _ = strum.plan(self.CHORD, 1, 64, 10.0, None, True, _prm(accel=127))
        gaps = [b[0] - a[0] for a, b in zip(acc, acc[1:])]
        self.assertGreater(gaps[0], gaps[-1])
        self.assertAlmostEqual(acc[-1][0], flat[-1][0], places=6)

    def test_force_makes_a_hard_strum_faster(self):
        soft, _ = strum.plan([(60, 30, False), (64, 30, False)], 1, 64, 10.0, None, True, _prm(force=127))
        hard, _ = strum.plan([(60, 127, False), (64, 127, False)], 1, 64, 10.0, None, True, _prm(force=127))
        self.assertLess(hard[1][0], soft[1][0])

    def test_up_strum_is_lighter_and_keeps_only_the_top_strings(self):
        ev, _ = strum.plan(self.CHORD, 3, 64, 10.0, None, True, _prm(up_vel=0, up_n=0))   # 2 corde, meta' forza
        self.assertEqual([n for _d, n, _v, _o in ev][:2], [64, 59])
        self.assertEqual(len(ev), 4)
        # le basse che non entrano: se suonavano gia' restano li', le nuove partono piano in coda
        ev, _ = strum.plan(self.CHORD, 3, 64, 10.0, None, True, _prm(up_vel=0, up_n=0), ringing={52, 55})
        self.assertEqual([n for _d, n, _v, _o in ev], [64, 59])
        ev, _ = strum.plan(self.CHORD, 3, 64, 10.0, None, True, _prm(up_n=0))
        self.assertEqual([(n, v) for _d, n, v, _o in ev if n in (52, 55)], [(55, 46), (52, 44)])

    def test_down_strum_keeps_the_lowest_strings(self):
        ev, _ = strum.plan(self.CHORD, 1, 64, 10.0, None, True, _prm(down_n=0), ringing={64})
        self.assertEqual([n for _d, n, _v, _o in ev], [52, 55, 59, ])

    def test_profile_and_humanize_are_bounded_and_repeatable(self):
        import random
        crescendo, _ = strum.plan(self.CHORD, 1, 64, 10.0, None, True, _prm(profile=127))
        vels = [v for _d, _n, v, _o in crescendo]
        self.assertEqual(vels, sorted(vels))
        p = _prm(h_time=127, h_vel=127)
        a, _ = strum.plan(self.CHORD, 1, 64, 10.0, None, True, p, rng=random.Random(3))
        b, _ = strum.plan(self.CHORD, 1, 64, 10.0, None, True, p, rng=random.Random(3))
        self.assertEqual(a, b)
        delays = [d for d, _n, _v, _o in a]
        self.assertEqual(delays, sorted(delays))
        self.assertTrue(all(70 <= v <= 120 for _d, _n, v, _o in a))

    def test_soft_strum_below_the_threshold_is_a_chuck(self):
        ev, _ = strum.plan([(60, 30, False), (64, 30, False)], 1, 64, 10.0, None, True, _prm(chuck=40))
        self.assertTrue(all(o for _d, _n, _v, o in ev))
        ev, _ = strum.plan([(60, 90, False), (64, 90, False)], 1, 64, 10.0, None, True, _prm(chuck=40))
        self.assertFalse(any(o for _d, _n, _v, o in ev))


class RingTest(unittest.TestCase):
    """La corda suona fino alla pennata dopo (Strummer.defer_off / ring_end / collect)."""

    def setUp(self):
        self.now = [10.0]
        self.s = strum.Strummer(lambda: self.now[0], seed=1)

    def strum(self, notes, mode=1, **cc):
        for n in notes:
            self.s.note_on(0, n, 100, 'c')
        t0 = self.now[0]
        gen, ev, damps = self.s.collect(0, mode, 127, _prm(**cc))
        for d, n, _v, _c in ev:
            self.now[0] = t0 + d
            self.assertEqual(self.s.fired(0, n, gen)[:2], (True, False))
        return gen, ev, damps

    def test_note_off_waits_and_the_timer_ends_it(self):
        gen, _ev, _d = self.strum([52, 64])
        gen2, token = self.s.defer_off(0, 52, 0.15)
        self.assertEqual(gen2, gen)
        self.assertTrue(self.s.ring_end(0, 52, gen, token))
        self.assertFalse(self.s.ring_end(0, 52, gen, token))        # una volta sola

    def test_zero_ring_or_unknown_note_goes_now(self):
        self.strum([52])
        self.assertIsNone(self.s.defer_off(0, 52, 0.0))
        self.assertIsNone(self.s.defer_off(0, 70, 0.15))             # non e' partita dallo strum

    def test_next_strum_repicks_the_common_notes_and_damps_the_others(self):
        gen, _ev, _d = self.strum([52, 59, 64])
        tokens = {n: self.s.defer_off(0, n, 0.4)[1] for n in (52, 59, 64)}
        self.now[0] += 0.2
        # accordo nuovo: 52 e 64 restano, la 59 non c'e' piu' e il plettro la smorza passandoci sopra
        for n in (52, 64):
            self.s.note_on(0, n, 100, 'c')
        gen, ev, damps = self.s.collect(0, 1, 64, _prm())
        self.assertEqual([(n) for _d, n, _t in damps], [59])
        d, note, token = damps[0]
        self.assertEqual(token, tokens[59])
        self.assertAlmostEqual(d, ev[1][0])                          # quando il plettro arriva alla corda del 64
        self.assertFalse(self.s.ring_end(0, 52, gen, tokens[52]))   # il suo note-off e' stato annullato
        self.assertFalse(self.s.ring_end(0, 64, gen, tokens[64]))
        self.assertTrue(self.s.ring_end(0, 59, gen, token))

    def test_damp_can_be_switched_off(self):
        gen, _ev, _d = self.strum([52, 59])
        self.s.defer_off(0, 59, 0.4)
        self.now[0] += 0.2
        self.s.note_on(0, 52, 100, 'c')
        _g, _ev, damps = self.s.collect(0, 1, 64, _prm(damp=0))
        self.assertEqual(damps, [])

    def test_clear_cancels_rings(self):
        gen, _ev, _d = self.strum([52])
        _g, token = self.s.defer_off(0, 52, 0.4)
        self.s.clear(0)
        self.assertFalse(self.s.ring_end(0, 52, gen, token))


class RouterRingTest(unittest.TestCase):
    def _router(self, part):
        parts = midi_router.default_parts()
        parts[0] = part
        router, be = make_router(parts=parts, console=lambda cmd: True)
        return router, be.outputs[FLUID_NAME]

    def test_released_string_rings_until_the_ring_time(self):
        p = _guitar_part(speed=127)
        p['cc'][strum.KEY_OF['ring']] = 40                    # ~126 ms
        router, out = self._router(p)
        router.send_track(0, mido.Message('note_on', channel=0, note=52, velocity=100))
        self.assertTrue(wait_until(lambda: len(out.notes()) == 1, timeout=2))
        router.send_track(0, mido.Message('note_off', channel=0, note=52, velocity=0))
        self.assertEqual(len(out.notes()), 1)                 # il note-off aspetta
        self.assertTrue(wait_until(lambda: len(out.notes()) == 2, timeout=2))
        self.assertEqual(out.notes()[1].type, 'note_off')

    def test_zero_ring_closes_at_once(self):
        p = _guitar_part(speed=127)
        p['cc'][strum.KEY_OF['ring']] = 0
        router, out = self._router(p)
        router.send_track(0, mido.Message('note_on', channel=0, note=52, velocity=100))
        self.assertTrue(wait_until(lambda: len(out.notes()) == 1, timeout=2))
        router.send_track(0, mido.Message('note_off', channel=0, note=52, velocity=0))
        self.assertEqual([m.type for m in out.notes()], ['note_on', 'note_off'])

    def test_the_next_chord_keeps_the_common_string_ringing(self):
        p = _guitar_part(speed=127)
        p['cc'][strum.KEY_OF['ring']] = 127                   # 400 ms
        router, out = self._router(p)
        for n in (52, 59):
            router.send_track(0, mido.Message('note_on', channel=0, note=n, velocity=100))
        self.assertTrue(wait_until(lambda: len(out.notes()) == 2, timeout=2))
        for n in (52, 59):
            router.send_track(0, mido.Message('note_off', channel=0, note=n, velocity=0))
        router.send_track(0, mido.Message('note_on', channel=0, note=52, velocity=100))   # 52 si ripete, 59 no
        self.assertTrue(wait_until(lambda: any(m.type == 'note_off' and m.note == 59 for m in out.notes()), timeout=2))
        # il 59 e' smorzato dal plettro, il 52 e' stato ripizzicato senza che nessuno lo spegnesse prima
        self.assertEqual([(m.type, m.note) for m in out.notes() if m.note == 52], [('note_on', 52), ('note_off', 52), ('note_on', 52)])

    def test_param_keys_are_valid_part_controls(self):
        for k in strum.PARAM_KEYS:
            self.assertIn(k, midi_router.CC_KEYS)
            self.assertIn(k, project_store.CC_KEYS)
            self.assertIn(int(k), midi_router.ROUTER_CCS)


class ClassicalStrumTest(unittest.TestCase):
    """La Classica (guitard, parte esterna `cguitar`) pennata dal router; guitard riceve il suo strum sempre spento."""

    def _router(self, strum_v):
        parts = midi_router.default_parts()
        p = midi_router.default_part(0)
        p['destination'] = {'kind': 'external', 'device_alias': strum.CLASSICAL_ALIAS, 'channel': 0}
        p['sound'] = midi_router.default_external_sound()
        p['cc'] = {}
        parts[0] = p
        router, be = make_router(parts=parts, console=lambda cmd: True)
        router.set_classical_strum(lambda: {'strum': strum_v, 'strum_speed': 127})
        return router, p

    def test_cfg_of(self):
        _router, p = self._router(80)
        self.assertEqual(strum.cfg_of(p, {'strum': 80, 'strum_speed': 90}), (2, 90))
        self.assertEqual(strum.cfg_of(p), (0, 64))                       # senza i comandi dello strumento: spento
        self.assertEqual(strum.cfg_of(midi_router.default_part(1), {'strum': 80}), (0, 64))
        self.assertEqual(strum.cfg_of(_guitar_part(strum_v=112, speed=10), {'strum': 0}), (3, 10))

    def test_guitard_never_strums_by_itself(self):
        import mido
        self.assertEqual(strum.guitard_msg(mido.Message('control_change', control=74, value=80)).value, 0)
        self.assertEqual(strum.guitard_msg(mido.Message('control_change', control=75, value=80)).value, 80)
        self.assertEqual(strum.guitard_msg(mido.Message('note_on', note=60, velocity=80)).velocity, 80)
        self.assertEqual(strum.guitard_msg(mido.Message('control_change', control=74, value=0)).value, 0)

    def test_chord_is_held_and_staggered_by_the_router(self):
        router, _p = self._router(40)
        got = []
        router._send_out = lambda op, msg: got.append(msg) or True       # noqa: SLF001 (solo per vedere cosa parte)
        # la parte esterna senza porta aperta non manda niente: basta vedere che le note sono trattenute
        for n in (64, 52, 59):
            router.send_track(0, mido.Message('note_on', channel=0, note=n, velocity=100))
        self.assertEqual(router._strum._pending.get(0) and len(router._strum._pending[0]), 3)    # noqa: SLF001
