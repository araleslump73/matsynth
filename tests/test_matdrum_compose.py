import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from array import array
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, os.path.join(REPO, 'home', 'matteo', 'matsynth_web'))
import drum_eq as P
import matdrum_compose as C
import matdrum_link

NOTES = range(27, 88)
CYMB = set(P._NOTES[P.CYMBALS])
PERC_EXCL = (54, 56, 70)
# kit sorgente: amp = ampiezza del PCM (per i livelli), alias = {nota: nota di cui condivide i colpi}, missing = note assenti
SPECS = {
    'drs': dict(amp=8000, alias={35: 36, 40: 38, 45: 47, 48: 47, 50: 47}, missing=()),
    'pearl': dict(amp=8000, alias={35: 36}, missing=()),
    'zeppelin': dict(amp=2000, alias={35: 36, 47: 45, 48: 45, 50: 45}, missing=()),
    'zz': dict(amp=4000, alias={}, missing=(35, 52, 53)),
}


def build_kit(root, kid, amp, alias=None, missing=(), long_len=40000):
    """Kit sorgente sintetico nel formato reale: PCM casuale (seme = id colpo), colpi allineati a ALIGN."""
    alias, pcm, notes = alias or {}, bytearray(), {}
    own = {}
    for n in sorted(NOTES, key=lambda n: n in alias):      # prima i colpi propri, poi gli alias
        if n in missing:
            continue
        if n in alias:
            notes[str(n)] = dict(notes[str(alias[n])])
            continue
        bounds = [(1, 31), (32, 63), (64, 95), (96, 127)] if (kid == 'drs' and n == 38) else [(1, 63), (64, 127)]
        layers = []
        for li, (lo, hi) in enumerate(bounds):
            hits = []
            for hi_ in range(2):
                ch = 2 if (kid == 'drs' and n == 57) else 1
                ln = long_len if n in CYMB else 300 + (n % 50)
                seed = '%s/%d/%d/%d' % (kid, n, li, hi_)
                rnd = random.Random(seed)
                a = array('h', (rnd.randint(-amp, amp) for _ in range(ln * ch)))
                pcm += bytes((-len(pcm) // 2) % P.ALIGN * 2)
                hits.append({'offset': len(pcm) // 2, 'length': ln, 'channels': ch,
                             'scale': round(0.5 + 0.01 * ((n + li + hi_) % 30), 3)})
                pcm += a.tobytes()
            layers.append({'vmin': lo, 'vmax': hi, 'a_db': 0, 'velcb': 960, 'hits': hits})
        own[n] = 1
        pc = P.piece_of(n)
        ex = 1 if n in (42, 44, 46) else 5 if n in PERC_EXCL else 0
        notes[str(n)] = {'piece': pc, 'piece_name': P.PIECES[pc], 'gl': 1, 'gr': 1, 'excl': ex, 'layers': layers}
    pcm += bytes((-len(pcm) // 2) % P.ALIGN * 2)
    info = {'format': 'matdrum 2', 'id': kid, 'name': kid.upper(), 'rate': 48000, 'align': P.ALIGN,
            'license': 'LIC-' + kid, 'notes': notes}
    d = os.path.join(root, kid)
    os.makedirs(d)
    with open(os.path.join(d, 'samples.raw'), 'wb') as f:
        f.write(pcm)
    with open(os.path.join(d, 'kit.json'), 'w') as f:
        json.dump(info, f)
    with open(os.path.join(d, 'kit.idx'), 'w') as f:
        f.write(C._write_idx(info))
    return info


def build_root(root, kits=tuple(SPECS), **kw):
    for k in kits:
        build_kit(root, k, **dict(SPECS[k], **kw))


def mk_recipe(base='drs', **slots):
    r = {'slots': {s: C.slot_defaults(base) for s in C.SLOT_IDS}}
    for s, v in slots.items():
        if isinstance(v, str):
            v = {'src': v}
        r['slots'][s].update(v)
    return r


def parse_idx(path):
    """Grammatica del daemon: note, poi layer e hit di quella nota, contigui. -> {nota: {...}}"""
    lines = cat(path, 'r').split('\n')
    assert lines[0] == 'matdrum 2', lines[0]
    out, cur = {}, None
    for ln in filter(None, lines[1:]):
        t = ln.split()
        if t[0] == 'note':
            cur = int(t[1])
            assert cur not in out
            out[cur] = {'f': t[2:], 'layers': [], 'hits': []}
        elif t[0] in ('layer', 'hit'):
            assert cur is not None and int(t[1]) == cur, 'riga %s fuori dalla sua nota' % ln
            out[cur][t[0] + 's'].append(t[2:])
        else:
            assert t[0] in ('name', 'rate'), ln
    return out


def cat(path, mode='rb'):
    with open(path, mode, **({'encoding': 'utf-8'} if 'b' not in mode else {})) as f:
        return f.read()


def sha(path):
    h = hashlib.sha256()
    for dp, dn, fn in sorted(os.walk(path)):
        for f in sorted(fn):
            h.update(f.encode())
            h.update(cat(os.path.join(dp, f)))
    return h.hexdigest()


def hit_bytes(root, kid, h):
    with open(os.path.join(root, kid, 'samples.raw'), 'rb') as f:
        f.seek(h['offset'] * 2)
        return f.read(h['length'] * h['channels'] * 2)


_TMP = None
_N = 0


def setUpModule():
    global _TMP
    _TMP = tempfile.TemporaryDirectory()
    build_root(_TMP.name)


def tearDownModule():
    _TMP.cleanup()


class Base(unittest.TestCase):
    @property
    def root(self):
        return _TMP.name

    def compose(self, name, rec, root=None):
        global _N
        _N += 1
        kid = 'c%d' % _N
        return kid, C.compose(root or self.root, kid, name, rec)

    def src_hit(self, root, o, n, li, hi):
        f = o['notes'][str(n)]['from']
        si = C.kit_info(root, f['kit'])
        return si['notes'][str(f['note'])]['layers'][li]['hits'][hi], f


class ComposeBytesTest(Base):
    def test_bytes_index_and_files(self):
        r = mk_recipe(snare='pearl', ride='zeppelin', china='zz')
        before = {k: sha(os.path.join(self.root, k)) for k in SPECS}
        kid, o = self.compose('Mio', r)
        d = os.path.join(self.root, kid)
        self.assertTrue(os.path.isfile(os.path.join(d, 'composed')))
        raw = cat(os.path.join(d, 'samples.raw'))
        seen = {}
        for n in NOTES:
            v = o['notes'][str(n)]
            self.assertIn(v['from']['how'], ('real', 'alias', 'other', 'donor', 'derived', 'same'))
            sl = C.kit_info(self.root, v['from']['kit'])['notes'][str(v['from']['note'])]['layers']
            self.assertEqual(len(sl), len(v['layers']))
            for li, l in enumerate(v['layers']):
                self.assertEqual(len(l['hits']), len(sl[li]['hits']))
                for hi, h in enumerate(l['hits']):
                    s = sl[li]['hits'][hi]
                    self.assertEqual(h['offset'] % P.ALIGN, 0)
                    n_b = h['length'] * h['channels'] * 2
                    self.assertEqual(raw[h['offset'] * 2:h['offset'] * 2 + n_b], hit_bytes(self.root, v['from']['kit'], s))
                    seen[h['offset']] = h['length'] * h['channels']
        spans = sorted(seen.items())
        for (a, wa), (b, _wb) in zip(spans, spans[1:]):
            self.assertLessEqual(a + wa, b, 'colpi sovrapposti')
        self.assertEqual(len(raw), sum((w + (-w) % P.ALIGN) * 2 for w in seen.values()))
        idx = parse_idx(os.path.join(d, 'kit.idx'))
        self.assertEqual(sorted(idx), list(NOTES))
        for n, v in idx.items():
            self.assertTrue(v['layers'] and v['hits'])
            for h in v['hits']:
                self.assertLessEqual(int(h[1]) + int(h[2]) * int(h[3]), len(raw) // 2)
        for lic in ('LIC-drs', 'LIC-pearl', 'LIC-zeppelin', 'LIC-zz'):
            self.assertIn(lic, o['license'])
        self.assertEqual(json.loads(cat(os.path.join(d, 'kit.json'), 'r'))['id'], kid)
        self.assertEqual(before, {k: sha(os.path.join(self.root, k)) for k in SPECS})

    def test_no_mute_and_slot_blocks(self):
        r = mk_recipe(snare='pearl', ride='zeppelin', kick='drs')
        _, o = self.compose('A', r)
        for n in NOTES:
            self.assertTrue(o['notes'][str(n)]['layers'] and o['notes'][str(n)]['layers'][0]['hits'], n)
            f = o['notes'][str(n)]['from']
            self.assertEqual(f['slot'], C.SLOT_OF[n])
            if f['how'] in ('real', 'alias', 'donor'):
                self.assertEqual(f['kit'], r['slots'][f['slot']]['src'], n)
        for n in (37, 38, 40):
            self.assertEqual(o['notes'][str(n)]['from']['kit'], 'pearl')
        for n in (51, 53, 59):
            self.assertEqual(o['notes'][str(n)]['from']['kit'], 'zeppelin')
        for n in (35, 36):
            self.assertEqual(o['notes'][str(n)]['from']['kit'], 'drs')
        self.assertEqual(o['notes']['35']['layers'], o['notes']['36']['layers'])
        # cambiare il rullante muove 37,38,40 insieme e nient'altro
        _, o2 = self.compose('B', mk_recipe(snare='zeppelin', ride='zeppelin', kick='drs'))
        for n in NOTES:
            a, b = o['notes'][str(n)]['from'], o2['notes'][str(n)]['from']
            if n in (37, 38, 40):
                self.assertEqual(b['kit'], 'zeppelin')
                self.assertNotEqual(a['kit'], b['kit'])
            else:
                self.assertEqual(a, b, n)

    def test_fallbacks(self):
        _, o = self.compose('D', mk_recipe('drs'))
        f = o['notes']['40']['from']
        self.assertEqual((f['how'], f['kit']), ('derived', '.derived-drs'))
        src38 = C.kit_info(self.root, 'drs')['notes']['38']['layers']
        l40 = o['notes']['40']['layers']
        self.assertEqual(len(l40), 2)
        self.assertEqual((l40[0]['vmin'], l40[-1]['vmax']), (1, 127))
        self.assertEqual(l40[1]['vmin'], l40[0]['vmax'] + 1)
        for i, l in enumerate(l40):
            for hi, h in enumerate(l['hits']):
                s = src38[2 + i]['hits'][hi]
                self.assertEqual(h['length'], s['length'])
                d = C.kit_info(self.root, f['kit'])['notes']['40']['layers'][i]['hits'][hi]
                self.assertNotEqual(hit_bytes(self.root, f['kit'], d), hit_bytes(self.root, 'drs', s))
        # nota mancante: da un altro kit che la ha vera (zz non ha 53) e, senza altri kit, suona come il corpo (51)
        p = C.plan_note(self.root, C.sources(self.root), 'zz', 53)
        self.assertEqual((p['how'], p['kit']), ('other', 'drs'))
        self.assertEqual(C.plan_note(self.root, C.sources(self.root), 'zz', 35)['how'], 'same')
        arts = {a['note']: a for c in C.slot_choices(self.root, 'ride') if c['kit'] == 'zz' for a in c['arts']}
        self.assertTrue(arts[53]['fallback'])
        self.assertFalse(arts[51]['fallback'])
        arts = {a['note']: a for c in C.slot_choices(self.root, 'china') if c['kit'] == 'drs' for a in c['arts']}
        self.assertEqual(arts[52]['how'], 'donor')
        self.assertFalse(arts[52]['fallback'])
        with tempfile.TemporaryDirectory() as r2:
            build_root(r2, ('zz',))
            srcs = C.sources(r2)
            p = C.plan_note(r2, srcs, 'zz', 53)
            self.assertEqual((p['how'], p['note'], p['kit']), ('same', 51, 'zz'))
            arts = {a['note']: a for a in C.slot_choices(r2, 'ride')[0]['arts']}
            self.assertTrue(arts[53]['fallback'])
            o = C.compose(r2, 'x', 'X', mk_recipe('zz'))
            self.assertEqual(o['notes']['53']['layers'], o['notes']['51']['layers'])

    def test_choke_and_excl(self):
        r = mk_recipe(hihat='pearl', perc='zeppelin')
        kid, o = self.compose('Ch', r)
        idx = parse_idx(os.path.join(self.root, kid, 'kit.idx'))
        want = {49: 1, 57: 2, 51: 3, 53: 3, 59: 3, 52: 4, 55: 5}
        for n in NOTES:
            self.assertEqual(o['notes'][str(n)]['choke'], want.get(n, 0), n)
            f = idx[n]['f']
            self.assertEqual(int(f[5]) if len(f) > 5 else 0, want.get(n, 0), n)
        for n in (42, 44, 46):
            self.assertEqual(o['notes'][str(n)]['excl'], 1)
            self.assertEqual(int(idx[n]['f'][3]), 1)
        ex = {o['notes'][str(n)]['excl'] for n in PERC_EXCL}
        self.assertEqual(len(ex), 1)
        self.assertGreaterEqual(min(ex), 10)
        for n in NOTES:
            if n not in (42, 44, 46) and o['notes'][str(n)]['excl']:
                self.assertGreaterEqual(o['notes'][str(n)]['excl'], 10)


class LevelsTest(Base):
    def test_trim_tune_scale(self):
        r = mk_recipe('pearl', snare={'trim_db': 3.0, 'tune_st': 2.0})
        _, o = self.compose('T', r)
        self.assertEqual(C.auto_levels(self.root, C.sources(self.root), r), {s: 0.0 for s in C.SLOT_IDS})
        for n in (37, 38, 40):
            v = o['notes'][str(n)]
            self.assertAlmostEqual(v['tune'], round(2 ** (2 / 12), 6), places=6)
            for li, l in enumerate(v['layers']):
                for hi, h in enumerate(l['hits']):
                    s, _ = self.src_hit(self.root, o, n, li, hi)
                    self.assertAlmostEqual(h['scale'], s['scale'] * 10 ** (3 / 20), places=6)
        self.assertEqual(o['notes']['36']['tune'], 1.0)
        _, o = self.compose('T2', mk_recipe('pearl'))
        s, _ = self.src_hit(self.root, o, 36, 0, 0)
        self.assertAlmostEqual(o['notes']['36']['layers'][0]['hits'][0]['scale'], s['scale'], places=6)

    def test_auto_levels_and_base(self):
        srcs = C.sources(self.root)
        r = mk_recipe('drs', ride='zz', crash1='zeppelin', china={'src': 'drs', 'trim_db': 2.0})
        a = C.auto_levels(self.root, srcs, r)
        self.assertAlmostEqual(a['ride'], 6.02, delta=0.5)
        self.assertEqual(a['crash1'], C.AUTO_MAX_DB)      # 12 dB di differenza, limitato
        self.assertEqual(a['kick'], 0.0)
        self.assertTrue(all(abs(v) <= C.AUTO_MAX_DB for v in a.values()))
        _, o = self.compose('L', r)
        s, _ = self.src_hit(self.root, o, 51, 1, 1)
        self.assertAlmostEqual(o['notes']['51']['layers'][1]['hits'][1]['scale'], s['scale'] * 10 ** (a['ride'] / 20), places=5)
        self.assertEqual(o['composed']['auto_db']['ride'], a['ride'])
        self.assertEqual(C.base_kit(r), 'drs')
        self.assertEqual(C.base_kit(mk_recipe('pearl', kick='drs')), 'pearl')
        self.assertEqual(C.base_kit(mk_recipe('drs', hihat='pearl', snare='pearl', ride='pearl', china='pearl', splash='pearl', perc='pearl')), 'drs')


class EstimateTest(Base):
    def real_mb(self, r):
        kid, _ = self.compose('E', r)
        return os.path.getsize(os.path.join(self.root, kid, 'samples.raw')) / 1048576.0

    def test_estimate_matches_size_and_reducers(self):
        srcs = C.sources(self.root)
        base = mk_recipe(snare='pearl', ride='zeppelin')
        sizes = {}
        for tag, r in (('base', base),
                       ('half', mk_recipe(snare={'src': 'drs', 'layers': 'half'}, ride='zeppelin')),
                       ('full', mk_recipe(snare='drs', ride='zeppelin')),
                       ('rr', mk_recipe(snare='drs', ride={'src': 'zeppelin', 'rr': 1})),
                       ('tail', mk_recipe(snare='drs', ride={'src': 'zeppelin', 'tail_s': 0.5}, crash2='drs'))):
            est = C.estimate(self.root, r, srcs)['mb']
            sizes[tag] = self.real_mb(r)
            self.assertAlmostEqual(est, sizes[tag], delta=0.01, msg=tag)
        self.assertLess(sizes['half'], sizes['full'])
        self.assertLess(sizes['rr'], sizes['full'])
        self.assertLess(sizes['tail'], sizes['full'])

    def test_tips_and_hard_limit(self):
        srcs = C.sources(self.root)
        r = mk_recipe('drs')
        mb = C.estimate(self.root, r, srcs)['mb']
        with mock.patch.object(C, 'BUDGET_MB', mb * 0.5):
            e = C.estimate(self.root, r, srcs)
        self.assertTrue(e['tips'])
        for t in e['tips']:
            r2 = json.loads(json.dumps(r))
            r2['slots'][t['slot']][t['change']] = t['value']
            mb2 = C.estimate(self.root, r2, srcs)['mb']
            self.assertLess(mb2, mb)
            self.assertAlmostEqual(mb - mb2, t['save_mb'], delta=0.1)
        self.assertEqual(C.estimate(self.root, r, srcs)['tips'], [])
        with mock.patch.object(C, 'HARD_MB', 0.1):
            with self.assertRaises(C.ComposeError):
                C.compose(self.root, 'toobig', 'T', r)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'toobig')))
        self.assertEqual([n for n in os.listdir(self.root) if n.startswith('.tmp-')], [])


class ManageTest(Base):
    def test_make_id(self):
        self.assertEqual(C.make_id(self.root, 'Città Ünica!'), 'citta-unica')
        self.assertEqual(C.make_id(self.root, 'Pearl'), 'pearl-2')
        self.assertEqual(C.make_id(self.root, 'x', taken=['x', 'x-2']), 'x-3')
        self.assertEqual(C.make_id(self.root, '!!!'), 'kit')
        self.assertTrue(C.valid_id(C.make_id(self.root, 'ä' * 80)))

    def test_rename_duplicate_delete(self):
        kid, o = self.compose('Uno', mk_recipe(snare='pearl'))
        new = C.rename(self.root, kid, 'Due è')
        self.assertEqual(new, 'due-e')
        self.assertFalse(os.path.exists(os.path.join(self.root, kid)))
        d = os.path.join(self.root, new)
        self.assertEqual(json.loads(cat(os.path.join(d, 'kit.json'), 'r'))['name'], 'Due è')
        self.assertIn('name due-e\n', cat(os.path.join(d, 'kit.idx'), 'r'))
        dup = C.duplicate(self.root, new)
        self.assertNotEqual(dup, new)
        self.assertEqual(cat(os.path.join(self.root, dup, 'samples.raw')), cat(os.path.join(d, 'samples.raw')))
        self.assertTrue(C.is_composed(self.root, dup))
        dsrc = C.duplicate(self.root, 'pearl', 'Da Pearl')
        i = C.kit_info(self.root, dsrc)
        self.assertEqual({v['from']['kit'] for v in i['notes'].values()} - {'.derived-pearl'}, {'pearl'})
        for k in ('pearl', 'drs'):
            with self.assertRaises(C.ComposeError):
                C.rename(self.root, k, 'x')
            with self.assertRaises(C.ComposeError):
                C.delete(self.root, k)
            self.assertTrue(os.path.isdir(os.path.join(self.root, k)))
        with self.assertRaises(C.ComposeError):
            C.rename(self.root, dup, '  ')
        for k in (new, dup, dsrc):
            C.delete(self.root, k)
            self.assertFalse(os.path.exists(os.path.join(self.root, k)))
        with self.assertRaises(C.ComposeError):
            C.duplicate(self.root, 'nonesiste')

    def test_cleanup_and_atomic_replace(self):
        for n in ('.tmp-x-1', '.trash-y-2'):
            os.makedirs(os.path.join(self.root, n))
        C.cleanup(self.root)
        self.assertFalse([n for n in os.listdir(self.root) if n.startswith(('.tmp-', '.trash-'))])
        C.compose(self.root, 'atom', 'A', mk_recipe('drs'))
        ino = os.stat(os.path.join(self.root, 'atom')).st_ino
        C.compose(self.root, 'atom', 'A', mk_recipe('pearl'))
        self.assertNotEqual(os.stat(os.path.join(self.root, 'atom')).st_ino, ino)
        self.assertEqual(C.kit_info(self.root, 'atom')['composed']['base'], 'pearl')
        self.assertFalse([n for n in os.listdir(self.root) if n.startswith(('.tmp-', '.trash-'))])
        with self.assertRaises(C.ComposeError):
            C.compose(self.root, 'drs', 'no', mk_recipe('drs'))

    def test_check_recipe(self):
        srcs = C.sources(self.root)

        def bad(**kw):
            r = mk_recipe('drs', snare=kw)
            return C.check_recipe(r, srcs)
        self.assertIsNone(C.check_recipe(mk_recipe('drs'), srcs))
        for kw in ({'src': 'nope'}, {'trim_db': 13}, {'trim_db': -13}, {'trim_db': True}, {'tune_st': 7}, {'layers': 'x'},
                   {'rr': 2}, {'tail_s': 0.1}, {'tail_s': 31}, {'tail_s': 'a'}, {'extra': 1}):
            self.assertIsNotNone(bad(**kw), kw)
        self.assertIsNone(bad(tail_s=2.5, rr=1, layers='half', trim_db=-12, tune_st=6))
        r = mk_recipe('drs')
        del r['slots']['ride']
        self.assertIsNotNone(C.check_recipe(r, srcs))
        self.assertIsNotNone(C.check_recipe({}, srcs))
        r = {'slots': {s: {'src': 'drs'} for s in C.SLOT_IDS}}      # valori mancanti = default
        self.assertIsNone(C.check_recipe(r, srcs))
        self.assertEqual(r['slots']['kick']['rr'], 'all')


class CompatTest(unittest.TestCase):
    def test_kits_listing_and_old_index(self):
        with tempfile.TemporaryDirectory() as root:
            build_root(root)
            C.compose(root, 'aaa-mio', 'Mio', mk_recipe('drs', snare='pearl'))     # crea anche .derived-drs
            self.assertTrue(os.path.isdir(os.path.join(root, '.derived-drs')))
            shutil.rmtree(os.path.join(root, 'aaa-mio'))
            before = {k['id']: k['index'] for k in matdrum_link.kits(root)}
            self.assertEqual(before, {'drs': 0, 'pearl': 1, 'zeppelin': 2, 'zz': 3})
            self.assertEqual(matdrum_link.resolve_kit({'kit': 1}, root)['kit_id'], 'pearl')
            C.compose(root, 'aaa-mio', 'Mio', mk_recipe('drs', snare='pearl'))
            C.compose(root, C.TRY_ID, 'Prova', mk_recipe('pearl'))
            ks = matdrum_link.kits(root)
            self.assertEqual([k['id'] for k in ks], ['drs', 'pearl', 'zeppelin', 'zz', 'aaa-mio', C.TRY_ID])
            self.assertEqual([k['composed'] for k in ks], [False] * 4 + [True] * 2)
            self.assertFalse([k for k in ks if k['id'].startswith('.')])
            self.assertEqual(matdrum_link.resolve_kit({'kit_id': 'aaa-mio'}, root)['kit'], 4)
            self.assertEqual(matdrum_link.resolve_kit({'kit_id': 'pearl', 'kit': 9}, root)['kit'], 1)
            r = matdrum_link.resolve_kit({'kit': 1, 'vol': 3}, root)           # blocco vecchio: solo l'indice
            self.assertEqual((r['kit'], r['kit_id']), (1, 'pearl'))
            self.assertEqual(r['vol'], 3)
            self.assertEqual(matdrum_link.resolve_kit({'kit': 2}, root)['kit_id'], 'zeppelin')
            self.assertIn('LIC-pearl', ks[4]['license'])


@unittest.skipUnless(shutil.which('g++') and shutil.which('gcc'), 'g++ mancante')
class DaemonTest(Base):
    def test_offline_daemon_loads_composed_kit(self):
        kid, _ = self.compose('Daemon', mk_recipe(snare='pearl', ride='zeppelin', china='zz'))
        with tempfile.TemporaryDirectory() as t:
            md = os.path.join(REPO, 'home', 'matteo', 'matdrum')
            run = lambda c: subprocess.run(c, capture_output=True, text=True, timeout=300, cwd=REPO)
            r = run(['gcc', '-O2', '-I', os.path.join(REPO, 'home/matteo/mateq'), '-c', os.path.join(md, 'matdrum_fx.c'),
                     '-o', os.path.join(t, 'fx.o')])
            self.assertEqual(r.returncode, 0, r.stderr)
            exe = os.path.join(t, 'matdrum_test')
            r = run(['g++', '-O2', '-DMATDRUM_OFFLINE', '-I', os.path.join(REPO, 'home/matteo/mateq'),
                     os.path.join(md, 'matdrumd.cpp'), os.path.join(t, 'fx.o'), '-o', exe, '-lm'])
            self.assertEqual(r.returncode, 0, r.stderr)
            r = run([exe, os.path.join(self.root, kid), os.path.join(t, 'out.wav'), '48000', '0'])
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertIn('NaN/inf: no', r.stdout)


if __name__ == '__main__':
    unittest.main()
