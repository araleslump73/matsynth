"""Band dal vivo, chitarra (band dal vivo 2): la band tiene l'accordo da chitarra sulla sua parte e lo strum "Ritmo"
del router lo pennata a tempo con la band (griglia della band, stile "Segui la batteria"); stop pulito, parte rimessa
com'era, la jam registra le pennate vere."""

import time
import unittest

import mido

import helpers  # noqa: F401

import band_player
import chord_live
import comper
import strum
import strum_styles
from test_band_player import Log, press, release
from test_persistence_app import FLUID_NAME, _AppCase

C = chord_live.Chord(0, '', 0, (0, 4, 7), 1.0)
F = chord_live.Chord(5, '', 5, (5, 9, 0), 1.0)


def balance(msgs):
    """{nota: note-on - note-off} delle note rimaste accese (velocity 0 = note-off)."""
    on = {}
    for m in msgs:
        if m.type in ('note_on', 'note_off'):
            on[m.note] = on.get(m.note, 0) + (1 if m.type == 'note_on' and m.velocity else -1)
    return {n: v for n, v in on.items() if v > 0}


class GuitarChordTest(unittest.TestCase):
    def test_guitar_chord_has_bass_low_and_gives_an_open_shape(self):
        v = comper.guitar_chord(C)
        self.assertEqual(v[0], 48)                                  # Do sulla quinta corda
        self.assertEqual({n % 12 for n in v}, {0, 4, 7})
        self.assertEqual(strum_styles.voicing(v), [48, 52, 55, 60, 64])     # il Do aperto
        am_e = chord_live.Chord(9, 'm7', 4, (9, 0, 4, 7), 1.0)
        self.assertEqual(comper.guitar_chord(am_e)[0], 40)          # slash: il basso e' il Mi
        self.assertEqual(comper.guitar_chord(None), ())

    def test_program_by_drum_style_and_no_pattern(self):
        self.assertIn('guitar', comper.INSTRUMENTS)
        self.assertEqual(comper.guitar_program('funk'), 27)
        self.assertEqual(comper.guitar_program('ballad'), 25)
        self.assertEqual(comper.plan_bar('guitar', C, ())[1], [])


class BandGuitarPlayerTest(unittest.TestCase):
    def setUp(self):
        self.log = Log()
        self.bp = band_player.BandPlayer(self.log)
        self.bp.configure(bpm=240, drum_track=9, bass_track=1, drum_settings={'style': 'rock'}, instrument='guitar',
                          inst_track=2)

    def tearDown(self):
        self.bp.stop()

    def inst(self):
        return [m for _t, tr, m in self.log.sent if tr == 2]

    def test_holds_the_guitar_chord_and_passes_every_change(self):
        self.bp.start()
        press(self.bp, (48, 52, 55))
        time.sleep(0.3)
        self.assertEqual(sorted(m.note for m in self.inst() if m.type == 'note_on'), sorted(comper.guitar_chord(C)))
        self.assertEqual(len({m.velocity for m in self.inst() if m.type == 'note_on'}), 1)     # l'accordo e' unito
        n0 = len(self.inst())
        time.sleep(0.5)
        self.assertEqual(len(self.inst()), n0, 'nessun pattern: la pennata la fa il Ritmo del router')
        release(self.bp, (48, 52, 55))
        press(self.bp, (53, 57, 60))
        time.sleep(0.4)
        self.assertEqual(sorted(balance(self.inst())), sorted(comper.guitar_chord(F)))     # legato: tenuto il Fa
        self.bp.stop()
        self.assertEqual(balance(self.inst()), {}, 'stop: nessuna nota appesa')

    def test_strum_grid_is_the_band_clock(self):
        bp = self.bp
        self.assertIsNone(bp.strum_grid(time.monotonic()))          # ferma
        bp._running, bp.anchor = True, 100.0
        try:
            self.assertIsNone(bp.strum_grid(99.9))                  # prima del battito 0 (conteggio): niente griglia
            beat, tm, mm, cursor = bp.strum_grid(101.0)
            self.assertAlmostEqual(beat, 4.0)                       # 240 BPM: un quarto ogni 0,25 s
            self.assertIsNone(cursor)
            self.assertEqual(tm.bpm_at(beat), 240)
            m = mm.meter_at(beat)
            self.assertEqual((m.num, m.den), (4, 4))
        finally:
            bp._running, bp.anchor = False, None
        self.assertEqual(bp.strum_drum_style(), 'rock')

    def test_odd_meter_grid(self):
        bp = band_player.BandPlayer(self.log)
        bp.configure(bpm=120, num=7, den=8, groups=[2, 2, 3], drum_settings={'style': 'rock'}, instrument='guitar')
        bp._running, bp.anchor = True, 0.0
        _b, _tm, mm, _c = bp.strum_grid(1.0)
        self.assertEqual((mm.meter_at(0).num, mm.meter_at(0).den), (7, 8))
        bp._running = False

    def test_recording_takes_the_strum_notes_not_the_held_chord(self):
        bp = self.bp
        bp.record = True
        bp.set_inst_strum(True)
        bp._out(2, mido.Message('note_on', note=48, velocity=50))          # accordo tenuto: non nella jam
        bp.strum_tap(2, mido.Message('note_on', note=52, velocity=70))     # pennata vera: si'
        bp.strum_tap(5, mido.Message('note_on', note=60, velocity=70))     # un'altra parte: no
        bp.strum_tap(2, mido.Message('control_change', control=80, value=1))
        self.assertEqual([(e[1], e[3]) for e in bp._rec], [('inst', 52)])
        bp._rec.clear()
        bp.set_inst_strum(False)                                           # suono non chitarra: l'accordo tenuto
        bp._out(2, mido.Message('note_on', note=48, velocity=50))
        bp.strum_tap(2, mido.Message('note_on', note=52, velocity=70))
        self.assertEqual([(e[1], e[3]) for e in bp._rec], [('inst', 48)])

    def test_stacco_lets_go_and_resume_takes_the_chord_again(self):
        self.bp.start()
        press(self.bp, (48, 52, 55))
        time.sleep(0.3)
        # stacco e ripresa sono del thread che suona: chiamati qui a band ferma, per non correre col thread
        self.bp.stop()
        bp = self.bp
        bp._active = True
        bp._pad_on, bp._pad_v = set(comper.guitar_chord(C)), comper.guitar_chord(C)
        bp.tracker.current = C
        n0 = len(self.log.sent)
        bp._stop_now(time.monotonic())
        offs = [m.note for _t, tr, m in self.log.sent[n0:] if tr == 2 and m.type == 'note_off']
        self.assertEqual(sorted(offs), sorted(comper.guitar_chord(C)))
        self.assertEqual(bp._pad_v, ())
        bp._resume(time.monotonic())
        ons = [m.note for _t, tr, m in self.log.sent[n0:] if tr == 2 and m.type == 'note_on']
        self.assertEqual(sorted(ons), sorted(comper.guitar_chord(C)))
        bp._inst_off()
        bp._active = False

    def test_switch_instrument_live_leaves_no_notes(self):
        self.bp.start()
        press(self.bp, (48, 52, 55))
        time.sleep(0.3)
        self.bp.set_instrument('pad')
        time.sleep(0.2)
        self.bp.set_instrument('guitar')
        time.sleep(0.2)
        self.bp.resync_instrument()
        time.sleep(0.2)
        self.assertEqual(sorted(balance(self.inst())), sorted(comper.guitar_chord(C)))
        self.bp.stop()
        self.assertEqual(balance(self.inst()), {})


class BandGuitarAppTest(_AppCase):
    """Con il router vero: la parte presa dalla band diventa una chitarra col Ritmo, a tempo con la band."""

    def setUp(self):
        super().setUp()
        self.port = self.backend.outputs[FLUID_NAME]
        self.taps = []
        self.addCleanup(self.client.post, '/api/band/live', json={'on': False, 'instrument': None, 'record': False,
                                                                  'sounds': {'inst': None}})

    def start(self, **body):
        b = self.client.post('/api/band/live', json=dict({'on': True, 'bpm': 120, 'style': 'rock',
                                                          'instrument': 'guitar'}, **body)).get_json()
        self.assertTrue(b['on'], b)
        bp = self.app._band_live['bp']
        tap = self.app.router._strum_tap
        self.assertIsNotNone(tap)
        self.app.router._strum_tap = lambda t, m: self.taps.append((time.monotonic(), t, m.copy())) or tap(t, m)
        return b, bp

    def chan_msgs(self, ch):
        return [m for m in self.port.sent if getattr(m, 'channel', None) == ch]

    def test_guitar_strums_in_time_with_the_band_and_stops_clean(self):
        router = self.app.router
        b, bp = self.start()
        t = b['inst_part']
        restore = self.app._band_live['inst_restore']
        part = router.get_part(t)
        self.assertEqual((part['sound']['bank'], part['sound']['program']), (0, 27))     # rock: elettrica pulita
        self.assertTrue(strum.active_for(part))
        self.assertEqual(part['cc'][strum_styles.STYLE_KEY], strum_styles.value_of('drums'))
        self.assertTrue(bp.inst_strum)
        self.assertIs(self.app.daw.band_strum, bp)
        ch = router._routes[t][1]
        for n in (48, 52, 55):
            router._band(mido.Message('note_on', note=n, velocity=90))
        time.sleep(2.2)                                        # piu' di una battuta a 120
        notes = [(at, m) for at, tr, m in self.taps if tr == t and m.type == 'note_on' and m.velocity]
        self.assertGreater(len(notes), 3 * len(comper.guitar_chord(C)), 'il Ritmo pennata piu volte')
        self.assertEqual({m.note % 12 for _a, m in notes}, {0, 4, 7})
        # a tempo con la band: rock 4/4 = 8 passi (crome); l'attacco di ogni pennata cade sulla croma della band
        q = 60.0 / 120
        strokes, last = [], None
        for at, _m in notes:
            if last is None or at - last > 0.12:
                strokes.append(at)
            last = at
        self.assertGreaterEqual(len(strokes), 3)
        for at in strokes[1:]:                                 # la prima e' l'attacco a mano libera sull'accordo
            pos = (at - bp.anchor) / (q / 2)
            self.assertLess(abs(pos - round(pos)) * q / 2, 0.03, (at - bp.anchor, pos))   # umanizzato: <= ~15 ms
        # cambio d'accordo: le pennate passano al Fa
        for n in (48, 52, 55):
            router._band(mido.Message('note_off', note=n))
        for n in (53, 57, 60):
            router._band(mido.Message('note_on', note=n, velocity=90))
        mark = time.monotonic() + 0.6
        time.sleep(1.4)
        later = {m.note % 12 for at, tr, m in self.taps if tr == t and at > mark and m.type == 'note_on' and m.velocity}
        self.assertEqual(later, {5, 9, 0})
        # stop: nessuna nota appesa sul canale della chitarra, parte rimessa com'era, ganci tolti
        self.client.post('/api/band/live', json={'on': False})
        time.sleep(0.6)                                        # eventuali invii in volo del Ritmo (scartati)
        self.assertEqual(balance(self.chan_msgs(ch)), {})
        back = router.get_part(t)
        self.assertEqual((back['cc'], back['sound'], back['destination']),
                         (restore['cc'], restore['sound'], restore['destination']))
        self.assertFalse(strum.active_for(back))
        self.assertIsNone(self.app.daw.band_strum)
        self.assertIsNone(router._strum_tap)

    def test_jam_records_the_strums(self):
        router = self.app.router
        b, bp = self.start(record=True)
        t = b['inst_part']
        for n in (48, 52, 55):
            router._band(mido.Message('note_on', note=n, velocity=90))
        time.sleep(1.6)
        body = self.client.post('/api/band/live', json={'on': False}).get_json()
        jam = body['jam']
        self.assertTrue(jam and jam['ok'], jam)
        names = {x['name']: x['channel'] for x in jam['tracks']}
        self.assertIn('Strumento', names)
        jt = names['Strumento']
        evs = self.app.daw.tracks[jt]
        ons = [d for _b, d in evs if d[0] & 0xF0 == 0x90 and d[2]]
        offs = [d for _b, d in evs if d[0] & 0xF0 == 0x80 or (d[0] & 0xF0 == 0x90 and not d[2])]
        self.assertGreater(len(ons), 2 * len(comper.guitar_chord(C)), 'le pennate, non l\'accordo tenuto')
        self.assertEqual(len(ons), len(offs))
        self.assertEqual(jt, t)
        self.assertEqual(router.get_part(jt)['cc'].get(strum.STRUM_KEY), 0)     # la jam ha gia' le pennate

    def test_non_guitar_sound_plays_the_held_chord(self):
        router = self.app.router
        b, bp = self.start(sounds={'inst': {'kind': 'gm', 'bank': 0, 'program': 48}})
        t = b['inst_part']
        self.assertFalse(bp.inst_strum)
        self.assertFalse(strum.active_for(router.get_part(t)))
        ch = router._routes[t][1]
        for n in (48, 52, 55):
            router._band(mido.Message('note_on', note=n, velocity=90))
        time.sleep(1.2)
        ons = [m.note for m in self.chan_msgs(ch) if m.type == 'note_on' and m.velocity]
        self.assertEqual(sorted(ons), sorted(comper.guitar_chord(C)))          # tenuto, una volta sola
        self.client.post('/api/band/live', json={'on': False})
        self.assertEqual(balance(self.chan_msgs(ch)), {})

    def test_switch_away_from_guitar_live_leaves_no_strings_ringing(self):
        router = self.app.router
        b, bp = self.start()
        t = b['inst_part']
        ch = router._routes[t][1]
        for n in (48, 52, 55):
            router._band(mido.Message('note_on', note=n, velocity=90))
        time.sleep(1.0)
        body = self.client.post('/api/band/live', json={'instrument': 'pad'}).get_json()
        self.assertIs(self.app._band_live['bp'], bp)
        self.assertEqual(body['inst_part'], t)
        time.sleep(0.6)
        self.assertFalse(strum.active_for(router.get_part(t)))
        self.assertEqual(router.get_part(t)['sound']['program'], 48)
        self.assertEqual(sorted(balance(self.chan_msgs(ch))), sorted(bp._pad_on))   # solo il pad, niente corde
        self.client.post('/api/band/live', json={'on': False})
        self.assertEqual(balance(self.chan_msgs(ch)), {})


if __name__ == '__main__':
    unittest.main()
