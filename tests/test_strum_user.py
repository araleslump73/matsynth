"""I tuoi strumming: controlli e file (strum_user.py), riga della forza nel motore, anteprima, API."""
import os
import random
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import meter
import meter_map
import midi_router
from helpers import FLUID_NAME, make_router, wait_until
from test_strum import _guitar_part
import strum
import strum_styles
import strum_user
import tempo_map

CHORD = (40, 47, 52, 55, 59, 64)
PART = {'cc': {}, 'destination': {'kind': 'internal'}, 'sound': {'bank': 0, 'program': 25}}


def style(**kw):
    base = {'name': 'Mio', 'meter': '4/4', 'speed': 80, 'bars': [{'g': 'D.du.udu', 'f': '9.3..5..'}]}
    base.update(kw)
    return base


class FileTest(unittest.TestCase):
    def test_clean_rejects_bad_entries(self):
        self.assertIsNone(strum_user.clean(style())[1])
        for bad in (style(name=' '), style(meter='9/4'), style(speed=200), style(bars=[]),
                    style(bars=[{'g': 'D.du.udu', 'f': '9'}]), style(bars=[{'g': 'Dzdu.udu', 'f': '........'}]),
                    style(bars=[{'g': 'D.du', 'f': '....'}]), style(bars=[{'g': 'D.du.udu', 'f': '0.......'}])):
            self.assertIsNotNone(strum_user.clean(bad)[1], bad)

    def test_values_skip_legacy_and_are_not_reused_at_once(self):
        items, nxt = [], strum_user.VALUES[0]
        items, nxt, a, _ = strum_user.save(items, nxt, style())
        items, nxt, b, _ = strum_user.save(items, nxt, style())
        self.assertEqual((a['value'], b['value']), (17, 18))
        items = [e for e in items if e['value'] != 18]
        items, nxt, c, _ = strum_user.save(items, nxt, style())
        self.assertEqual(c['value'], 19)
        self.assertFalse([v for v in strum_user.VALUES if v % 16 == 0 or v < 17])
        _i, _n, entry, bad = strum_user.save(items, nxt, style(value=99))
        self.assertIsNone(entry)
        self.assertTrue(bad)

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 's.json')
            self.assertEqual(strum_user.read(path), ([], 17))
            items, nxt, _e, _b = strum_user.save([], 17, style())
            midi_router.atomic_write_json(path, strum_user.document(items, nxt))
            self.assertEqual(strum_user.read(path), (items, nxt))


class RouterAuditionTest(unittest.TestCase):
    def test_audition_strums_without_keyboard_and_stops(self):
        parts = midi_router.default_parts()
        parts[0] = _guitar_part(speed=100)
        router, be = make_router(parts=parts, console=lambda cmd: True)
        out = be.outputs[FLUID_NAME]
        router.set_beat_clock(lambda at: (None, tempo_map.TempoMap([(0, 120)]), meter_map.MeterMap(meter.normalize(4, 4)), 0.0))
        strum_styles.set_user([dict(style(bars=[{'g': 'DDDDDDDD', 'f': '........'}]), value=17)])
        try:
            self.assertFalse(router.strum_audition(0, 99, CHORD))
            self.assertTrue(router.strum_audition(0, 17, CHORD))
            self.assertTrue(wait_until(lambda: len([m for m in out.notes() if m.type == 'note_on']) >= 12, timeout=3))
            router.strum_audition_stop(0)
            time.sleep(0.6)
            n = len(out.notes())
            time.sleep(0.6)
            self.assertEqual(len(out.notes()), n)                      # fermo davvero
            on = {}
            for m in out.notes():
                on[m.note] = m.type == 'note_on' and m.velocity > 0
            self.assertFalse(any(on.values()), on)                     # niente note appese
        finally:
            strum_styles.set_user([])


class ApiTest(unittest.TestCase):
    def setUp(self):
        import app
        self.app, self.dir = app, tempfile.TemporaryDirectory()
        self.old, app.STRUM_USER_FILE = app.STRUM_USER_FILE, os.path.join(self.dir.name, 'u.json')
        self.client = app.app.test_client()

    def tearDown(self):
        self.app.STRUM_USER_FILE = self.old
        strum_styles.set_user([])
        self.dir.cleanup()

    def test_create_edit_delete(self):
        r = self.client.post('/api/strum/styles', json=style()).get_json()
        self.assertEqual(r['value'], 17)
        self.assertEqual(strum_styles.style_of(17), 'u17')
        r = self.client.post('/api/strum/styles', json=style(value=17, name='Due')).get_json()
        self.assertEqual([e['name'] for e in r['styles']], ['Due'])
        self.assertEqual(self.client.get('/api/strum/styles').get_json()['styles'], r['styles'])
        self.assertEqual(self.client.post('/api/strum/styles', json=style(meter='x')).status_code, 400)
        self.assertEqual(self.client.delete('/api/strum/styles/17').get_json()['styles'], [])
        self.assertIsNone(strum_styles.style_of(17) if 17 in strum_styles.USER else None)
        self.assertEqual(self.client.delete('/api/strum/styles/17').status_code, 404)
        self.assertEqual(self.client.post('/api/strum/audition', json={'part': 99}).status_code, 400)


class EngineTest(unittest.TestCase):
    def setUp(self):
        strum_styles.set_user([dict(style(), value=17),
                               dict(style(meter='3/4', bars=[{'g': 'D.du.u', 'f': '......'}]), value=18)])

    def tearDown(self):
        strum_styles.set_user([])

    def test_value_selects_user_style_but_legacy_repeat_wins(self):
        self.assertEqual(strum_styles.style_of(17), 'u17')
        self.assertEqual(strum_styles.style_of(17, synced=True), 'rock')
        self.assertEqual(strum_styles.style_of(16), 'rock')
        self.assertIsNone(strum.rhythm_of(dict(PART, cc={'86': 80, '119': 40})))     # fascia di Ripeti senza "a tempo"
        part = dict(PART, cc={'86': 80, '119': 17})
        self.assertEqual(strum.rhythm_of(part).style, 'u17')

    def test_force_row(self):
        m = meter.normalize(4, 4)
        self.assertEqual(strum_styles.forces('u17', m, 0), '9.3..5..')
        self.assertEqual(strum_styles.forces('rock', m, 0), '')
        self.assertEqual(strum_styles.level_of('9'), 1.0)
        self.assertEqual(strum_styles.level_of('1'), 0.2)
        self.assertIsNone(strum_styles.level_of('.'))

    def test_force_scales_velocity_and_default_is_unchanged(self):
        rh = strum.audition_rhythm(PART, 17)

        def vel(level):
            ev = strum.rhythm_events('D', list(CHORD), 100, rh, 0.25, random.Random(1), level=level)
            return [v for _d, _n, v in ev if v]
        self.assertEqual(vel(None), vel(1.0))
        self.assertLess(max(vel(0.3)), max(vel(1.0)) * 0.5)

    def test_audition_plays_in_the_style_meter_and_stops(self):
        now = [100.0]
        s = strum.Strummer(lambda: now[0])
        s.set_grid(lambda at: (None, tempo_map.TempoMap([(0, 120)]), meter_map.MeterMap(meter.normalize(4, 4)), 0.0))
        rh = strum.audition_rhythm(PART, 18)
        for n in CHORD:
            s.note_on(0, n, 96, (None, False))
        _g, events, arm, step = s.rhythm_collect(0, rh)
        self.assertEqual((step[2], step[3]), ('D.du.u', 3))
        self.assertTrue(events)
        self.assertTrue(s.rhythm_running(0))
        _g, off = s.rhythm_release(0, CHORD, rh)
        self.assertFalse(s.rhythm_running(0))
        self.assertTrue(off and all(e[2] == 0 for e in off if e[1] >= 0))


if __name__ == '__main__':
    unittest.main()
