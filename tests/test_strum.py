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
                      r'kStrumVelDrop = ([\d.]+)f, kStrumResetMs = ([\d.]+);', src)
        self.assertIsNotNone(m, 'costanti GUITAR-STRUM di guitard.cpp')
        self.assertEqual([float(x) for x in m.groups()],
                         [strum.WINDOW_MS, strum.MIN_MS, strum.MAX_MS, strum.VEL_DROP, strum.RESET_MS])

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
        s = strum.Strummer(lambda: 0.0)
        self.assertTrue(s.note_on(0, 60, 90, 'ctx'))
        self.assertFalse(s.note_on(0, 64, 90, 'ctx'))
        self.assertTrue(s.note_off(0, 64))            # non ancora partita: la chiude lo strum
        self.assertFalse(s.note_off(0, 70))
        gen, ev = s.collect(0, 1, 127)
        self.assertEqual([(n, v) for _d, n, v, _c in ev], [(60, 90), (64, 86)])
        self.assertEqual(s.fired(0, 60, gen), (True, False))
        self.assertEqual(s.fired(0, 64, gen), (True, True))
        # clear: le note in coda non partono piu'
        s.note_on(0, 60, 90, 'ctx')
        gen, ev = s.collect(0, 1, 127)
        s.clear(0)
        self.assertEqual(s.fired(0, 60, gen), (False, False))


class RouterStrumTest(unittest.TestCase):
    def _router(self, part):
        parts = midi_router.default_parts()
        parts[0] = part
        router, be = make_router(parts=parts, console=lambda cmd: True)
        return router, be.outputs[FLUID_NAME]

    def test_chord_comes_out_staggered_low_to_high(self):
        router, out = self._router(_guitar_part(speed=0))     # 40 ms fra le note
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
