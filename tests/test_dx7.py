import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'home', 'matteo', 'matsynth_web'))
import dx7_banks
import dx7_link
import dx7_params
from unittest import mock
from test_persistence_app import _AppCase


def pack_voice(v):
    """155 byte di voce -> 128 byte compressi (l'inverso di dx7_banks.unpack_voice, come lo fa il DX7)."""
    p = []
    for op in range(6):
        o = v[op * 21:op * 21 + 21]
        p += o[0:11]
        p += [o[11] | (o[12] << 2), o[13] | (o[20] << 3), o[14] | (o[15] << 2), o[16], o[17] | (o[18] << 1), o[19]]
    p += v[126:134]
    p += [v[134], v[135] | (v[136] << 3), v[137], v[138], v[139], v[140], v[141] | (v[142] << 1) | (v[143] << 4), v[144]]
    p += v[145:155]
    assert len(p) == 128
    return p


def make_voice(seed, name):
    """Una voce con valori nei limiti di ogni campo, diversi per `seed`."""
    v = []
    for op in range(6):
        k = seed + op
        v += [(k * 7 + i * 13) % 100 for i in range(11)]
        v += [k % 4, (k + 1) % 4, k % 8, k % 4, (k + 3) % 8, (k * 11) % 100, k % 2, (k * 5) % 32, (k * 3) % 100,
              (k + 7) % 15]
    v += [(seed * 9 + i) % 100 for i in range(8)]
    v += [seed % 32, seed % 8, seed % 2, (seed * 3) % 100, (seed * 5) % 100, seed % 100, (seed * 2) % 100,
          seed % 2, seed % 6, seed % 8, seed % 49]
    v += [ord(c) for c in name.ljust(10)[:10]]
    assert len(v) == 155
    return v


def make_bank(names, seed=1):
    voices = [make_voice(seed + i, n) for i, n in enumerate(names)]
    data = [b for v in voices for b in pack_voice(v)]
    return bytes([0xF0, 0x43, 0x00, 0x09, 0x20, 0x00] + data + [(-sum(data)) & 0x7F, 0xF7]), voices


class BanksTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.names = ['VOICE %02d' % i for i in range(32)]
        self.names[3] = 'KC Piano\\\\'              # riempitivo con lo yen (0x5C), come la VRC-110
        data, self.voices = make_bank(self.names)
        for fn in ('rom1a.syx', 'vrc101b.syx', 'Mio_Banco.SYX'):
            with open(os.path.join(self.dir, fn), 'wb') as f:
                f.write(data)
        with open(os.path.join(self.dir, 'rotto.syx'), 'wb') as f:
            f.write(data[:-2] + bytes([(data[-2] + 1) & 0x7F, 0xF7]))   # checksum sbagliato: escluso
        with open(os.path.join(self.dir, 'nota.txt'), 'w') as f:
            f.write('x')
        self.banks = dx7_banks.Banks(self.dir)

    def test_listing_groups_names_and_order(self):
        ls = self.banks.listing()
        self.assertEqual([b['id'] for b in ls], ['rom1a', 'vrc101b', 'mio_banco'])
        self.assertEqual([b['group'] for b in ls], ['factory', 'vrc', 'other'])
        self.assertEqual([b['name'] for b in ls], ['ROM 1A', 'VRC-101 B', 'mio_banco'])
        self.assertEqual(ls[0]['title'], 'Master (EU/JP)')
        self.assertEqual(ls[1]['title'], 'Keyboard, Plucked & Tuned Perc.')
        self.assertEqual(ls[0]['voices'][0], 'VOICE 00')
        self.assertEqual(ls[0]['voices'][3], 'KC Piano')
        self.assertNotIn('path', ls[0])

    def test_unpack_is_inverse_of_pack(self):
        for i in (0, 5, 31):
            self.assertEqual(self.banks.voice('rom1a', i), self.voices[i])
        self.assertIsNone(self.banks.voice('rom1a', 32))
        self.assertIsNone(self.banks.voice('nessuno', 0))
        self.assertEqual(self.banks.voice_name('vrc101b', 1), 'VOICE 01')

    def test_sysex_single_voice(self):
        v = self.banks.voice('rom1a', 2)
        d = dx7_banks.voice_sysex_data(v)
        self.assertEqual(len(d) + 2, 163)              # F0 + dati + F7, come lo vuole dx7d
        self.assertEqual(d[:5], [0x43, 0x00, 0x00, 0x01, 0x1B])
        self.assertEqual((sum(d[5:160]) + d[160]) & 0x7F, 0)
        self.assertTrue(all(0 <= b < 128 for b in d))

    def test_new_file_appears(self):
        self.assertEqual(len(self.banks.all()), 3)
        data, _ = make_bank(['X'] * 32, seed=40)
        with open(os.path.join(self.dir, 'rom2b.syx'), 'wb') as f:
            f.write(data)
        os.utime(self.dir, ns=(1, os.stat(self.dir).st_mtime_ns + 10 ** 9))
        self.assertEqual([b['id'] for b in self.banks.all()], ['rom1a', 'rom2b', 'vrc101b', 'mio_banco'])

    def test_missing_dir(self):
        self.assertEqual(dx7_banks.Banks(os.path.join(self.dir, 'no')).listing(), [])

    def test_voice_name_specials(self):
        self.assertEqual(dx7_banks.voice_name(b'A~B\x7f      '), 'A→B←')
        self.assertEqual(dx7_banks.voice_name(b'          '), '-')


class ParamsTest(unittest.TestCase):
    def test_defaults_and_validation(self):
        d = dx7_params.defaults()
        self.assertEqual((d['bank'], d['voice'], d['cutoff'], d['mono']), ('rom1a', 10, 127, 0))
        self.assertIsNone(dx7_params.check_changes({'bank': 'vrc105a', 'voice': 31, 'cutoff': 0}))
        for bad in ({}, None, {'voice': 32}, {'voice': True}, {'bank': '../x'}, {'bank': 3}, {'cutoff': 128},
                    {'volume': 5}):
            self.assertIsNotNone(dx7_params.check_changes(bad), bad)
        self.assertEqual(dx7_params.normalize({'voice': 99, 'bank': 'rom2a'}), dict(d, bank='rom2a'))

    def test_knob_ccs_match_dx7d(self):
        self.assertEqual([dx7_params.message(k, 1)[0] for k in dx7_params.KNOBS], [74, 71, 75])
        self.assertEqual(dx7_params.all_messages(dx7_params.defaults()), [(74, 127), (71, 0), (75, 0)])

    def test_state_update_returns_only_changes(self):
        s = dx7_link.DX7State({'voice': 3})
        self.assertEqual(s.values()['voice'], 3)
        self.assertEqual(s.update({'voice': 3, 'bank': 'rom2a', 'bad': 1}), {'bank': 'rom2a'})

    def test_device(self):
        self.assertEqual(dx7_link.DX7_DEVICE['controls'], ['7', '10'])
        self.assertEqual(dx7_link.DX7_DEVICE['output']['descriptor'], {'client': 'DX7', 'port': 'DX7'})


class DX7AppTest(_AppCase):
    def setUp(self):
        super().setUp()
        a = self.app
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        data, self.voices = make_bank(['V%d' % i for i in range(32)])
        for fn in ('rom1a.syx', 'rom2a.syx'):
            with open(os.path.join(self.dir, fn), 'wb') as f:
                f.write(data)
        a.dx7_state = dx7_link.DX7State()
        a.dx7_banks_store = dx7_banks.Banks(self.dir)
        self.sent = []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg.bytes())) or True)
        p.start()
        self.addCleanup(p.stop)

    def test_get_lists_banks_and_current_voice(self):
        b = self.client.get('/api/dx7').get_json()
        self.assertEqual(b['values'], dx7_params.defaults())
        self.assertEqual([x['id'] for x in b['banks']], ['rom1a', 'rom2a'])
        self.assertEqual(b['name'], 'V10')

    def test_voice_change_sends_single_voice_sysex(self):
        r = self.client.post('/api/dx7', json={'changes': {'bank': 'rom2a', 'voice': 4}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(len(self.sent), 1)
        alias, msg = self.sent[0]
        self.assertEqual(alias, 'dx7')
        self.assertEqual(len(msg), 163)
        self.assertEqual(msg[:6], [0xF0, 0x43, 0x00, 0x00, 0x01, 0x1B])
        self.assertEqual(msg[6:161], self.voices[4])
        self.assertEqual(r.get_json()['name'], 'V4')
        self.assertEqual(self.client.get('/api/dx7').get_json()['values']['bank'], 'rom2a')

    def test_knobs_send_cc(self):
        r = self.client.post('/api/dx7', json={'changes': {'cutoff': 60, 'mono': 127}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(sorted(self.sent), [('dx7', [0xB0, 74, 60]), ('dx7', [0xB0, 75, 127])])

    def test_bad_requests(self):
        for body in ({'changes': {'nope': 1}}, {'changes': {'voice': 40}}, {'changes': {'bank': 'vrc199a'}},
                     {}, {'changes': {}}):
            self.assertEqual(self.client.post('/api/dx7', json=body).status_code, 400, body)
        self.assertEqual(self.sent, [])

    def test_unreachable(self):
        with mock.patch.object(self.app.router, 'send_device', lambda alias, msg: False):
            r = self.client.post('/api/dx7', json={'changes': {'voice': 2}})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.get_json()['error']['code'], 'SYNTH_UNAVAILABLE')
        self.assertEqual(self.app.dx7_state.values()['voice'], 10)      # stato invariato


class DX7SceneTest(_AppCase):
    """Voce e manopole del DX7 in scene e brani: salvate, richiamate (SysEx + CC), dirty, avviso a DX7 spento."""

    def setUp(self):
        super().setUp()
        a = self.app
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        data, self.voices = make_bank(['V%d' % i for i in range(32)])
        for fn in ('rom1a.syx', 'vrc105a.syx'):
            with open(os.path.join(self.dir, fn), 'wb') as f:
                f.write(data)
        a.dx7_state = dx7_link.DX7State()
        a.dx7_banks_store = dx7_banks.Banks(self.dir)
        for target, value in (('dx7_enabled', True),):
            p = mock.patch.object(a, target, value)
            p.start()
            self.addCleanup(p.stop)
        self.sent = []
        p = mock.patch.object(a.router, 'send_device', lambda alias, msg: self.sent.append((alias, msg.bytes())) or True)
        p.start()
        self.addCleanup(p.stop)

    def test_validate_block(self):
        import project_store as ps
        ps.validate_dx7(dx7_params.defaults())
        for bad in ({}, {'x': 1}, {'voice': 32}, {'bank': 'A B'}, []):
            self.assertRaises(ps.ContractError, ps.validate_dx7, bad)

    def test_post_marks_dirty_and_records_only_knobs(self):
        self.app.project_state.dirty = False
        taken = []
        with mock.patch.object(self.app.daw, 'record_device_cc', lambda al, m: taken.append((al, m))):
            self.client.post('/api/dx7', json={'changes': {'bank': 'vrc105a', 'voice': 2}})
            self.client.post('/api/dx7', json={'changes': {'resonance': 9}})
        self.assertEqual(taken, [('dx7', [(71, 9)])])
        self.assertTrue(self.app.project_state.public()['dirty'])

    def test_scene_saves_and_restores(self):
        self._load_sf()
        self.client.post('/api/dx7', json={'changes': {'bank': 'vrc105a', 'voice': 5, 'cutoff': 60}})
        r = self.client.post('/api/scenes', json={'name': 'FM'})
        self.assertEqual(r.status_code, 201, r.get_json())
        scene = r.get_json()['scene']
        self.assertEqual((scene['dx7']['bank'], scene['dx7']['voice'], scene['dx7']['cutoff']), ('vrc105a', 5, 60))
        self.client.post('/api/dx7', json={'changes': {'bank': 'rom1a', 'voice': 0, 'cutoff': 127}})
        self.sent.clear()
        r = self.client.post(f"/api/scenes/{scene['id']}/recall", json={'discard_changes': True, 'allow_partial': True})
        self.assertEqual(r.status_code, 200, r.get_json())
        v = self.app.dx7_state.values()
        self.assertEqual((v['bank'], v['voice'], v['cutoff']), ('vrc105a', 5, 60))
        self.assertIn(('dx7', [0xB0, 74, 60]), self.sent)
        sysex = [m for a, m in self.sent if a == 'dx7' and m[0] == 0xF0]
        self.assertEqual(len(sysex), 1)
        self.assertEqual(sysex[0][6:161], self.voices[5])

    def test_disabled_warns(self):
        with mock.patch.object(self.app, 'dx7_enabled', False):
            w = self.app._apply_dx7({'voice': 3})
        self.assertEqual(w['code'], 'DX7_NOT_APPLIED')
        self.assertIsNone(self.app._apply_dx7(None))


if __name__ == '__main__':
    unittest.main()
