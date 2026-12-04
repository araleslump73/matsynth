"""Lettura delle automazioni di una traccia: GET /api/daw/track/<t>/automation[/<ctrl>] (sola lettura)."""

import unittest
from array import array

import helpers  # noqa: F401  (percorsi di import)
import mug73_params as mp
from test_persistence_app import _AppCase


def cc(beat, num, val, ch=0):
    return (float(beat), [0xB0 | ch, num, val])


def m73(beat, pid, v14, ch=0):
    return [(float(beat), b) for b in mp.group_bytes(ch, mp.INDEX[pid], v14)]


class AutomationViewTests(_AppCase):

    def load(self, events, owners=None):
        """events [(beat, bytes)] gia' in ordine; owners: ID clip per evento (default 0)."""
        daw = self.app.daw
        owners = owners or [0] * len(events)
        with daw._edit():
            daw._set_sorted(0, events, array('H', owners))

    def lst(self, query=''):
        r = self.client.get('/api/daw/track/0/automation' + query)
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()

    def pts(self, ctrl, query=''):
        return self.client.get(f'/api/daw/track/0/automation/{ctrl}{query}')

    def test_list_counts_clips_and_order(self):
        evs = [cc(0, 74, 10), cc(1, 74, 20), cc(2, 74, 30), cc(3, 7, 90),
               (4.0, [0xE0, 0, 64]), (5.0, [0xD0, 50]), (6.0, [0xC0, 3]), (7.0, [0x90, 60, 100])]
        self.load(evs, [5, 5, 0, 5, 0, 0, 0, 0])
        body = self.lst()
        self.assertTrue(body['ok'])
        self.assertEqual(body['revision'], self.app.daw.revision)
        self.assertEqual(body['controllers'], [
            {'ctrl': 'cc:74', 'count': 3, 'clips': [0, 5]},
            {'ctrl': 'cc:7', 'count': 1, 'clips': [5]},
            {'ctrl': 'pb', 'count': 1, 'clips': [0]},
            {'ctrl': 'at', 'count': 1, 'clips': [0]},
        ])

    def test_clip_filter(self):
        self.load([cc(0, 74, 10), cc(1, 74, 20), cc(2, 7, 30)], [5, 6, 5])
        body = self.lst('?clip=5')
        self.assertEqual([(c['ctrl'], c['count']) for c in body['controllers']], [('cc:74', 1), ('cc:7', 1)])
        r = self.pts('cc:74', '?clip=6').get_json()
        self.assertEqual(r['points'], [{'beat': 1.0, 'value': 20, 'clip': 6}])

    def test_cc_points_sorted_raw_beats(self):
        self.load([cc(0.12345678, 74, 10), cc(0.5, 7, 1), cc(0.5, 74, 20), cc(0.5, 74, 30)])
        r = self.pts('cc:74')
        self.assertEqual(r.status_code, 200)
        b = r.get_json()
        self.assertTrue(b['ok'])
        self.assertEqual(b['ctrl'], 'cc:74')
        self.assertEqual([(p['beat'], p['value']) for p in b['points']],
                         [(0.12345678, 10), (0.5, 20), (0.5, 30)])   # beat grezzi, stabile
        self.assertEqual((b['min'], b['max'], b['integer']), (0, 127, True))
        self.assertEqual(b['revision'], self.app.daw.revision)

    def test_pitch_and_aftertouch(self):
        self.load([(0.0, [0xE0, 0, 0]), (1.0, [0xE0, 127, 127]), (2.0, [0xE0, 0, 64]), (3.0, [0xD0, 77])])
        b = self.pts('pb').get_json()
        self.assertEqual([p['value'] for p in b['points']], [-8192, 8191, 0])
        self.assertEqual((b['min'], b['max'], b['integer']), (-8192, 8191, True))
        b = self.pts('at').get_json()
        self.assertEqual([p['value'] for p in b['points']], [77])
        self.assertEqual((b['min'], b['max']), (0, 127))

    def test_mug73_groups_decoded_and_not_reported_as_cc(self):
        evs = [cc(0.5, 74, 40)] + m73(1.0, 'cutoff', 16383) + m73(2.0, 'cutoff', 0) + m73(3.0, 'tune', 8192)
        self.load(evs, [0] + [9] * 4 + [9] * 4 + [0] * 4)
        ctrls = {c['ctrl']: c for c in self.lst()['controllers']}
        self.assertEqual(set(ctrls), {'cc:74', 'm73:cutoff', 'm73:tune'})
        self.assertEqual(ctrls['m73:cutoff'], {'ctrl': 'm73:cutoff', 'count': 2, 'clips': [9]})
        for n in (99, 98, 6, 38):
            self.assertEqual(self.pts(f'cc:{n}').get_json()['points'], [])
        b = self.pts('m73:cutoff').get_json()
        _, lo, hi, is_int = mp.PARAMS[mp.INDEX['cutoff']]
        self.assertEqual([(p['beat'], p['value'], p['clip']) for p in b['points']],
                         [(1.0, float(hi), 9), (2.0, float(lo), 9)])
        self.assertEqual((b['min'], b['max'], b['integer']), (lo, hi, bool(is_int)))
        tune = self.pts('m73:tune').get_json()
        self.assertEqual(tune['points'][0]['value'], mp.decode(mp.INDEX['tune'], 8192)[1])

    def test_invalid_ctrl_422(self):
        self.load([cc(0, 74, 10)])
        for bad in ('cc:128', 'cc:x', 'cc:', 'foo', 'm73:nope', 'pb:1', 'm73:'):
            r = self.pts(bad)
            self.assertEqual((r.status_code, self._code(r)), (422, 'VALIDATION_FAILED'), bad)

    def test_bad_channel_and_bad_clip(self):
        r = self.client.get('/api/daw/track/16/automation')
        self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'))
        r = self.client.get('/api/daw/track/16/automation/pb')
        self.assertEqual((r.status_code, self._code(r)), (400, 'BAD_REQUEST'))
        r = self.client.get('/api/daw/track/0/automation?clip=abc')
        self.assertEqual((r.status_code, self._code(r)), (422, 'VALIDATION_FAILED'))

    def test_empty_track(self):
        body = self.lst()
        self.assertEqual(body['controllers'], [])
        self.assertIn('revision', body)
        b = self.pts('cc:1').get_json()
        self.assertEqual(b['points'], [])


if __name__ == '__main__':
    unittest.main()


class Mug73IdsInSyncTest(unittest.TestCase):
    """La lista MUG73_IDS di editor_model.js deve restare uguale a mug73_params.PARAMS (stesso ordine)."""

    def test_js_ids_match_python_params(self):
        import re as _re
        from pathlib import Path as _Path
        import mug73_params as _mp
        js = (_Path(__file__).resolve().parents[1] / 'home/matteo/matsynth_web/static/js/editor_model.js').read_text(encoding='utf-8')
        block = _re.search(r'var MUG73_IDS = \[(.*?)\];', js, _re.S).group(1)
        self.assertEqual(_re.findall(r"'([^']+)'", block), [p[0] for p in _mp.PARAMS])
