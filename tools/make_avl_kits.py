"""Batterie AVL per il canale 10 di MatSynth: MatKit_Pearl.sf2 e MatKit_Zeppelin.sf2.

    python3 tools/make_avl_kits.py --pearl Black_Pearl_5-1.1.sf2 \\
        --zeppelin Red_Zeppelin_5-1.1.sf2 --donor MatSynth.sf2 --out cartella [--no-calibrate]

Da ogni kit AVL Drumkits (CC-BY-SA, banco 0 programma 0, mappa non GM) fa un
SoundFont con un solo preset, banco 128 programma 0:
- i pezzi AVL sulle note GM (AVL_MAP), con l'intonazione corretta;
- hi-hat chiuso (42) e pedale (44) fermano l'aperto (46): stessa exclusiveClass;
- le percussioni che AVL non ha copiate dal kit Jazz di MatSynth.sf2 (128/32),
  con campioni, generatori e modulatori;
- volumi: i campioni AVL sono portati a -1 dBFS di picco, poi ogni strato di
  velocity di ogni pezzo suona, alla sua velocity centrale, forte quanto lo
  stesso pezzo del kit Jazz a quella velocity: la dinamica (ghost note comprese)
  segue quella del Jazz. Si misura rendendo le note con FluidSynth (cosi'
  contano modulatori, filtri e il modo in cui FluidSynth applica
  l'attenuazione), poi si corregge e si rimisura. TRIM ritocca a orecchio.

Solo libreria standard (piu' il programma fluidsynth per la calibrazione).
"""

import argparse
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from array import array

# ── Mappa: nota GM -> (nota del kit AVL, semitoni di trasposizione) ──────────
_COMMON = {
    35: (36, 0), 36: (36, 0), 37: (37, 0), 38: (38, 0), 39: (39, 0), 40: (40, 0),
    41: (41, 0), 43: (43, 0),
    42: (42, 0), 44: (44, 0), 46: (46, 0),        # 46 semiaperto; alternativa: 48 (swish)
    49: (49, 0), 51: (51, 0), 53: (53, 0), 54: (54, 0), 55: (55, 0), 56: (56, 0),
    57: (57, 0), 59: (59, 0),
    70: (64, 0),                                   # maracas
}
AVL_MAP = {
    # Pearl: 12" (nota AVL 45) per i tom alti, 13" (47) per i medi
    'pearl': {**_COMMON, 45: (47, 0), 47: (47, 0), 48: (45, 0), 50: (45, 0)},
    # Zeppelin: un solo tom da 14" (45); i tom alti sono lui, 3 semitoni sopra
    'zeppelin': {**_COMMON, 45: (45, 0), 47: (45, 0), 48: (45, 3), 50: (45, 3)},
}
HIHAT_KEYS = (42, 44, 46)

# Ritocchi a orecchio dopo la calibrazione, in dB (+ = piu' forte): {kit: {nota GM: dB}}
TRIM = {'pearl': {}, 'zeppelin': {}}

KITS = {'pearl': ('MatKit_Pearl.sf2', 'MatKit Pearl'),
        'zeppelin': ('MatKit_Zeppelin.sf2', 'MatKit Zeppelin')}
DONOR_BANK, DONOR_PROGRAM = 128, 32                # kit Jazz di MatSynth.sf2
OUT_BANK, OUT_PROGRAM = 128, 0
REF_VELOCITY = 100
WINDOW_S = 0.15                                    # livello: RMS dei primi 150 ms
SPACING_S = 1.0                                    # una nota al secondo nel rendering
RATE = 44100

# Generatori SF2 2.04
G_KEY_RANGE, G_VEL_RANGE, G_INSTRUMENT, G_SAMPLE_ID = 43, 44, 41, 53
G_ATTENUATION, G_EXCLUSIVE, G_ROOT_KEY = 48, 57, 58
_UNSIGNED = (G_INSTRUMENT, G_SAMPLE_ID, 54, 56, 57, 58, 46, 47)
_RANGES = (G_KEY_RANGE, G_VEL_RANGE)
MAX_ATTENUATION = 1440


class Sf2Error(Exception):
    pass


# ── Lettura ─────────────────────────────────────────────────────────────────
def _riff_lists(data):
    """{tipo LIST: bytes del contenuto} di un file sfbk."""
    if len(data) < 12 or data[:4] != b'RIFF' or data[8:12] != b'sfbk':
        raise Sf2Error('non e\' un SoundFont 2')
    out, at = {}, 12
    while at + 8 <= len(data):
        cid, size = data[at:at + 4], struct.unpack_from('<I', data, at + 4)[0]
        if cid == b'LIST':
            out[data[at + 8:at + 12]] = data[at + 12:at + 8 + size]
        at += 8 + size + (size & 1)
    return out


def _subchunks(body):
    out, at = {}, 0
    while at + 8 <= len(body):
        cid, size = body[at:at + 4], struct.unpack_from('<I', body, at + 4)[0]
        out[cid] = body[at + 8:at + 8 + size]
        at += 8 + size + (size & 1)
    return out


def _gen_value(op, raw):
    if op in _RANGES:
        return (raw[0], raw[1])
    fmt = '<H' if op in _UNSIGNED else '<h'
    return struct.unpack(fmt, raw)[0]


def _gen_raw(op, value):
    if op in _RANGES:
        return bytes(value)
    return struct.pack('<H' if op in _UNSIGNED else '<h', value)


class Zone:
    def __init__(self, gens=None, mods=None):
        self.gens = dict(gens or {})       # {op: valore}; intervalli come (lo, hi)
        self.mods = list(mods or [])       # record da 10 byte

    def copy(self):
        return Zone(self.gens, self.mods)

    def key_range(self):
        return self.gens.get(G_KEY_RANGE, (0, 127))

    def has_key(self, key):
        lo, hi = self.key_range()
        return lo <= key <= hi

    def has_vel(self, vel):
        lo, hi = self.gens.get(G_VEL_RANGE, (0, 127))
        return lo <= vel <= hi


class SoundFont:
    """SoundFont 2 letto per intero: preset, strumenti, campioni (16 bit)."""

    def __init__(self, path):
        with open(path, 'rb') as f:
            data = f.read()
        lists = _riff_lists(data)
        sdta = _subchunks(lists.get(b'sdta', b''))
        pdta = _subchunks(lists.get(b'pdta', b''))
        for need in (b'phdr', b'pbag', b'pmod', b'pgen', b'inst', b'ibag', b'imod', b'igen', b'shdr'):
            if need not in pdta:
                raise Sf2Error(f'manca il chunk {need.decode()}')
        self.path = path
        self.smpl = sdta.get(b'smpl', b'')
        self.samples = [struct.unpack_from('<20sIIIIIBbHH', pdta[b'shdr'], i)
                        for i in range(0, len(pdta[b'shdr']) - 46 + 1, 46)][:-1]
        for s in self.samples:
            if s[9] & 0x8000:
                raise Sf2Error('campioni in ROM non supportati')
            if s[9] & 0x10:
                raise Sf2Error('campioni compressi (SF3) non supportati')
        self.instruments = [(h[0], z) for h, z in self._headers(pdta, b'inst', b'ibag', b'igen', b'imod', '<20sH', 22)]
        presets = self._headers(pdta, b'phdr', b'pbag', b'pgen', b'pmod', '<20sHHHIII', 38)
        self.presets = {(h[2], h[1]): (h[0], zones) for h, zones in presets}

    @staticmethod
    def _headers(pdta, hdr, bag, gen, mod, fmt, size):
        """[(header con il nome decodificato, [Zone])] di preset o strumenti."""
        heads = [struct.unpack_from(fmt, pdta[hdr], i) for i in range(0, len(pdta[hdr]) - size + 1, size)]
        bags = [struct.unpack_from('<HH', pdta[bag], i) for i in range(0, len(pdta[bag]) - 3, 4)]
        gens = [struct.unpack_from('<H2s', pdta[gen], i) for i in range(0, len(pdta[gen]) - 3, 4)]
        mods = [pdta[mod][i:i + 10] for i in range(0, len(pdta[mod]) - 9, 10)]
        bag_at = 1 if hdr == b'inst' else 3
        out = []
        for h, nxt in zip(heads, heads[1:]):
            zones = []
            for b in range(h[bag_at], nxt[bag_at]):
                (g0, m0), (g1, m1) = bags[b], bags[b + 1]
                zones.append(Zone({op: _gen_value(op, raw) for op, raw in gens[g0:g1]}, mods[m0:m1]))
            out.append(((h[0].split(b'\0')[0].decode('latin1'),) + tuple(h[1:]), zones))
        return out

    def preset(self, bank, program):
        if (bank, program) not in self.presets:
            raise Sf2Error(f'preset {bank}/{program} assente in {os.path.basename(self.path)}')
        return self.presets[(bank, program)]

    def sample_data(self, sid):
        _n, start, end, *_ = self.samples[sid]
        return self.smpl[2 * start:2 * end]


def split_global(zones, terminal):
    """(zona globale o None, zone locali): la globale e' la prima senza `terminal`."""
    if zones and terminal not in zones[0].gens:
        return zones[0], [z for z in zones[1:] if terminal in z.gens]
    return None, [z for z in zones if terminal in z.gens]


def keys_of(font, bank, program):
    """Note che il preset suona (unione degli intervalli preset x strumento)."""
    _name, zones = font.preset(bank, program)
    _g, local = split_global(zones, G_INSTRUMENT)
    keys = set()
    for pz in local:
        _iname, izones = font.instruments[pz.gens[G_INSTRUMENT]]
        _ig, ilocal = split_global(izones, G_SAMPLE_ID)
        for iz in ilocal:
            plo, phi = pz.key_range()
            ilo, ihi = iz.key_range()
            keys.update(range(max(plo, ilo), min(phi, ihi) + 1))
    return keys


# ── Costruzione del kit ─────────────────────────────────────────────────────
class KitBuilder:
    """Raccoglie strumenti e campioni da piu' SoundFont e scrive un file nuovo."""

    def __init__(self):
        self.instruments = []        # (nome, [Zone]) con sampleID gia' nel file nuovo
        self.samples = []            # (header, bytes)
        self._sample_ids = {}        # (id font, sid sorgente) -> sid nuovo
        self.preset_zones = []       # Zone con G_INSTRUMENT del file nuovo
        self._base_att = {}          # id(zona preset) -> attenuazione della sorgente
        self.avl_samples = set()     # sid nuovi dei campioni AVL (normalizzabili)
        self.avl_layers = {}         # nota GM -> {(vel lo, vel hi): [(strumento, zona)]}
        self._izone_base = {}        # (strumento, zona) -> attenuazione della sorgente

    def _sample(self, font, sid):
        key = (id(font), sid)
        if key in self._sample_ids:
            return self._sample_ids[key]
        new = len(self.samples)
        self._sample_ids[key] = new
        self.samples.append(None)
        head = font.samples[sid]
        link = head[8]
        if head[9] & 0x0E and link < len(font.samples):       # stereo o collegato: serve anche l'altro
            link = self._sample(font, link)
        self.samples[new] = (head[:8] + (link,) + head[9:], font.sample_data(sid))
        return new

    def add_instrument(self, font, name, glob, zones):
        out = []
        if glob is not None:
            out.append(glob.copy())
        for z in zones:
            c = z.copy()
            c.gens[G_SAMPLE_ID] = self._sample(font, z.gens[G_SAMPLE_ID])
            out.append(c)
        self.instruments.append((name[:20], out))
        return len(self.instruments) - 1

    def add_donor_key(self, font, bank, program, key, cache):
        """La nota `key` del preset sorgente com'e', zone preset e strumento incluse."""
        _name, zones = font.preset(bank, program)
        pglob, plocal = split_global(zones, G_INSTRUMENT)
        added = False
        for pz in plocal:
            if not pz.has_key(key):
                continue
            src = pz.gens[G_INSTRUMENT]
            iname, izones = font.instruments[src]
            iglob, ilocal = split_global(izones, G_SAMPLE_ID)
            chosen = [z for z in ilocal if z.has_key(key)]
            if not chosen:
                continue
            ck = (src, key)
            if ck not in cache:
                cache[ck] = self.add_instrument(font, f'{iname[:15]}-{key}', iglob, chosen)
            out = _merge_preset_zone(pglob, pz)
            out.gens[G_KEY_RANGE] = (key, key)
            out.gens[G_INSTRUMENT] = cache[ck]
            self.preset_zones.append(out)
            added = True
        return added

    def add_avl_key(self, font, src_key, key, shift, exclusive):
        """Il pezzo AVL della nota `src_key` suonato sulla nota `key` (piu' `shift` semitoni)."""
        _name, zones = font.preset(0, 0)
        pglob, plocal = split_global(zones, G_INSTRUMENT)
        added = False
        for pz in plocal:
            if not pz.has_key(src_key):
                continue
            iname, izones = font.instruments[pz.gens[G_INSTRUMENT]]
            iglob, ilocal = split_global(izones, G_SAMPLE_ID)
            chosen = []
            for z in ilocal:
                if not z.has_key(src_key):
                    continue
                c = z.copy()
                root = c.gens.get(G_ROOT_KEY, iglob.gens.get(G_ROOT_KEY, 255) if iglob else 255)
                if not 0 <= root <= 127:
                    root = font.samples[z.gens[G_SAMPLE_ID]][6]
                new_root = key - (src_key - root) - shift
                if not 0 <= new_root <= 127:
                    raise Sf2Error(f'nota {key}: intonazione fuori scala ({new_root})')
                c.gens[G_ROOT_KEY] = new_root
                c.gens[G_KEY_RANGE] = (key, key)
                if exclusive:
                    c.gens[G_EXCLUSIVE] = exclusive
                if iglob is not None and G_ATTENUATION in iglob.gens:
                    c.gens.setdefault(G_ATTENUATION, iglob.gens[G_ATTENUATION])   # la locale la sostituirebbe
                chosen.append(c)
            if not chosen:
                continue
            g = iglob.copy() if iglob else None
            if g is not None:
                g.gens.pop(G_ROOT_KEY, None)        # deciso zona per zona qui sopra
                g.gens.pop(G_KEY_RANGE, None)
            idx = self.add_instrument(font, f'{iname[:14]}-{key}', g, chosen)
            first = 1 if g is not None else 0
            layers = self.avl_layers.setdefault(key, {})
            for pos, z in enumerate(self.instruments[idx][1][first:], first):
                layers.setdefault(z.gens.get(G_VEL_RANGE, (0, 127)), []).append((idx, pos))
                sid = z.gens[G_SAMPLE_ID]
                self.avl_samples.add(sid)
                if self.samples[sid][0][9] & 0x0E:
                    self.avl_samples.add(self.samples[sid][0][8])
            out = _merge_preset_zone(pglob, pz)
            out.gens[G_KEY_RANGE] = (key, key)
            out.gens[G_INSTRUMENT] = idx
            self.preset_zones.append(out)
            added = True
        return added

    def set_attenuation(self, key_gen):
        """Attenuazione aggiunta (valore di generatore) per nota, sopra quella della sorgente."""
        for z in self.preset_zones:
            base = self._base_att.setdefault(id(z), z.gens.get(G_ATTENUATION, 0))
            value = base + key_gen.get(z.key_range()[0], 0)
            if value:
                z.gens[G_ATTENUATION] = max(-MAX_ATTENUATION, min(MAX_ATTENUATION, value))
            else:
                z.gens.pop(G_ATTENUATION, None)

    def set_layer_attenuation(self, layer_gen):
        """Attenuazione aggiunta per strato AVL {(nota, (vel lo, vel hi)): valore}, nelle zone strumento."""
        for key, layers in self.avl_layers.items():
            for vr, where in layers.items():
                add = layer_gen.get((key, vr), 0)
                for idx, pos in where:
                    z = self.instruments[idx][1][pos]
                    base = self._izone_base.setdefault((idx, pos), z.gens.get(G_ATTENUATION, 0))
                    value = max(0, min(MAX_ATTENUATION, base + add))
                    if value:
                        z.gens[G_ATTENUATION] = value
                    else:
                        z.gens.pop(G_ATTENUATION, None)

    def normalize_avl_samples(self, peak_db=-1.0):
        """Porta ogni campione AVL (le coppie stereo insieme) a `peak_db` dBFS di picco: margine
        per la calibrazione, che puo' solo abbassare. Rende {sid: guadagno in dB}."""
        target = 32767 * 10 ** (peak_db / 20)
        gains, done = {}, set()
        for sid in sorted(self.avl_samples):
            if sid in done:
                continue
            group = {sid}
            head = self.samples[sid][0]
            if head[9] & 0x0E and head[8] < len(self.samples):
                group.add(head[8])
            done |= group
            pcm = {s: array('h', self.samples[s][1]) for s in group}
            if sys.byteorder != 'little':
                for a in pcm.values():
                    a.byteswap()
            peak = max((max(abs(min(a)), max(a)) for a in pcm.values() if len(a)), default=0)
            if not peak:
                continue
            gain = target / peak
            if abs(gain - 1) < 1e-3:
                continue
            for s, a in pcm.items():
                out = array('h', (max(-32768, min(32767, int(round(x * gain)))) for x in a))
                if sys.byteorder != 'little':
                    out.byteswap()
                self.samples[s] = (self.samples[s][0], out.tobytes())
                gains[s] = 20 * math.log10(gain)
        return gains

    def write(self, path, preset_name, comment, bank=OUT_BANK, program=OUT_PROGRAM):
        with open(path, 'wb') as f:
            f.write(self.to_bytes(preset_name, comment, bank, program))

    def to_bytes(self, preset_name, comment, bank=OUT_BANK, program=OUT_PROGRAM):
        smpl = bytearray()
        shdr = bytearray()
        for (name, start, end, ls, le, rate, pitch, corr, link, typ), data in self.samples:
            at = len(smpl) // 2
            smpl += data
            smpl += bytes(2 * 46)                              # 46 punti di silenzio dopo ogni campione
            shdr += struct.pack('<20sIIIIIBbHH', name, at, at + (end - start),
                                at + (ls - start), at + (le - start), rate, pitch, corr, link, typ)
        shdr += struct.pack('<20sIIIIIBbHH', b'EOS', 0, 0, 0, 0, 0, 0, 0, 0, 0)

        inst, ibag, imod, igen = bytearray(), bytearray(), bytearray(), bytearray()
        for name, zones in self.instruments:
            inst += struct.pack('<20sH', name.encode('latin1'), len(ibag) // 4)
            for z in zones:
                ibag += struct.pack('<HH', len(igen) // 4, len(imod) // 10)
                igen += _gens_bytes(z.gens, G_SAMPLE_ID)
                imod += b''.join(z.mods)
        inst += struct.pack('<20sH', b'EOI', len(ibag) // 4)
        ibag += struct.pack('<HH', len(igen) // 4, len(imod) // 10)
        imod += bytes(10)
        igen += bytes(4)

        phdr, pbag, pmod, pgen = bytearray(), bytearray(), bytearray(), bytearray()
        phdr += struct.pack('<20sHHHIII', preset_name.encode('latin1')[:20], program, bank, 0, 0, 0, 0)
        for z in sorted(self.preset_zones, key=lambda z: (G_INSTRUMENT in z.gens, z.key_range())):  # globale prima
            pbag += struct.pack('<HH', len(pgen) // 4, len(pmod) // 10)
            pgen += _gens_bytes(z.gens, G_INSTRUMENT)
            pmod += b''.join(z.mods)
        phdr += struct.pack('<20sHHHIII', b'EOP', 0, 0, len(pbag) // 4, 0, 0, 0)
        pbag += struct.pack('<HH', len(pgen) // 4, len(pmod) // 10)
        pmod += bytes(10)
        pgen += bytes(4)

        info = (_chunk(b'ifil', struct.pack('<HH', 2, 1)) + _chunk(b'isng', _zstr('EMU8000'))
                + _chunk(b'INAM', _zstr(preset_name)) + _chunk(b'ICMT', _zstr(comment))
                + _chunk(b'ISFT', _zstr('MatSynth make_avl_kits.py')))
        pdta = b''.join(_chunk(t, bytes(b)) for t, b in (
            (b'phdr', phdr), (b'pbag', pbag), (b'pmod', pmod), (b'pgen', pgen),
            (b'inst', inst), (b'ibag', ibag), (b'imod', imod), (b'igen', igen), (b'shdr', shdr)))
        body = b'sfbk' + _list(b'INFO', info) + _list(b'sdta', _chunk(b'smpl', bytes(smpl))) + _list(b'pdta', pdta)
        return b'RIFF' + struct.pack('<I', len(body)) + body


def _merge_preset_zone(pglob, pz):
    """Zona preset con i generatori e modulatori della zona globale (la locale vince)."""
    out = Zone()
    if pglob is not None:
        out.gens.update(pglob.gens)
        out.mods.extend(m for m in pglob.mods if not any(_same_mod(m, l) for l in pz.mods))
    out.gens.update(pz.gens)
    out.mods.extend(pz.mods)
    return out


def _same_mod(a, b):
    """Stessa identita' di modulatore (sorgenti, destinazione, trasformazione)."""
    return a[0:4] == b[0:4] and a[6:10] == b[6:10]


def _gens_bytes(gens, terminal):
    """Generatori nell'ordine richiesto: keyRange, velRange, ..., terminale per ultimo."""
    order = [op for op in (G_KEY_RANGE, G_VEL_RANGE) if op in gens]
    order += sorted(op for op in gens if isinstance(op, int) and op not in (G_KEY_RANGE, G_VEL_RANGE, terminal))
    if terminal in gens:
        order.append(terminal)
    return b''.join(struct.pack('<H', op) + _gen_raw(op, gens[op]) for op in order)


def _chunk(cid, data):
    return cid + struct.pack('<I', len(data)) + data + (b'\0' if len(data) & 1 else b'')


def _list(kind, data):
    return _chunk(b'LIST', kind + data)


def _zstr(text):
    raw = text.encode('latin1', 'replace') + b'\0'
    return raw + (b'\0' if len(raw) & 1 else b'')


def free_class(used):
    n = 1
    while n in used:
        n += 1
    return n


def build_kit(kit, avl, donor):
    """KitBuilder del kit `kit` ('pearl'/'zeppelin'), senza calibrazione."""
    mapping = AVL_MAP[kit]
    avl_keys = keys_of(avl, 0, 0)
    for gm, (src, _s) in mapping.items():
        if src not in avl_keys:
            raise Sf2Error(f'il kit AVL non ha la nota {src} (per la GM {gm})')
    donor_keys = sorted(keys_of(donor, DONOR_BANK, DONOR_PROGRAM) - set(mapping))
    b = KitBuilder()
    cache = {}
    for key in donor_keys:
        b.add_donor_key(donor, DONOR_BANK, DONOR_PROGRAM, key, cache)
    used = set()
    for _name, zones in b.instruments:
        used.update(z.gens[G_EXCLUSIVE] for z in zones if z.gens.get(G_EXCLUSIVE))
    hihat = free_class(used)
    for gm in sorted(mapping):
        src, shift = mapping[gm]
        b.add_avl_key(avl, src, gm, shift, hihat if gm in HIHAT_KEYS else 0)
    return b


# ── Calibrazione ────────────────────────────────────────────────────────────
def _vlq(n):
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append(0x80 | (n & 0x7F))
        n >>= 7
    return bytes(reversed(out))


def probe_midi(notes, program, path):
    """MIDI: canale 10, programma `program`, una nota [(nota, velocity)] al secondo (con All Sound Off prima)."""
    ppq = 480                                     # 120 bpm: 960 tick al secondo
    tick = int(960 * SPACING_S)
    ev = bytearray()
    ev += b'\x00\xff\x51\x03' + (500000).to_bytes(3, 'big')
    ev += b'\x00\xc9' + bytes([program])
    first = True
    for key, vel in notes:
        ev += _vlq(0 if first else tick - 20) + b'\xb9\x78\x00'          # All Sound Off
        ev += _vlq(20) + bytes([0x99, key, vel])
        first = False
    ev += _vlq(tick) + b'\xb9\x78\x00' + b'\x00\xff\x2f\x00'
    data = (b'MThd' + struct.pack('>IHHH', 6, 0, 1, ppq)
            + b'MTrk' + struct.pack('>I', len(ev)) + bytes(ev))
    with open(path, 'wb') as f:
        f.write(data)


def render_levels(sf2_path, program, notes, workdir, fluidsynth='fluidsynth'):
    """{(nota, velocity): livello in dB} rendendo le note con FluidSynth (riverbero e chorus spenti)."""
    notes = list(notes)
    mid = os.path.join(workdir, 'probe.mid')
    wav = os.path.join(workdir, 'probe.wav')
    probe_midi(notes, program, mid)
    subprocess.run([fluidsynth, '-ni', '-q', '-R', '0', '-C', '0', '-g', '0.2', '-r', str(RATE),
                    '-o', 'synth.verbose=0', '-T', 'wav', '-F', wav, sf2_path, mid],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with wave.open(wav, 'rb') as w:
        ch, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        frames = w.readframes(w.getnframes())
    if width != 2:
        raise Sf2Error('rendering inatteso (non 16 bit)')
    pcm = array('h')
    pcm.frombytes(frames)
    if sys.byteorder != 'little':
        pcm.byteswap()
    out = {}
    start_tick = 20 / 960.0
    for i, note in enumerate(notes):
        a = int((i * SPACING_S + start_tick) * rate) * ch
        b = a + int(WINDOW_S * rate) * ch
        seg = pcm[a:b]
        power = sum(x * x for x in seg) / max(1, len(seg))
        out[note] = 10 * math.log10(power) if power > 0 else None
    return out


def calibration_step(att, got, ref, g, avl_keys, trim, soft=()):
    """Un passo: (nuove attenuazioni in dB per sonda, nuovo abbassamento comune `g`).

    Le sonde sono note (o coppie nota-velocity). Obiettivo di ogni sonda AVL: il livello
    del riferimento, meno `g`, piu' il TRIM. L'attenuazione aggiunta non scende sotto
    zero (non si puo' alzare un pezzo): se una sonda resta piu' piano dell'obiettivo,
    `g` cresce e scende tutto il resto, cosi' le proporzioni restano quelle del
    riferimento. Le sonde non AVL ricevono `g`. Le sonde in `soft` (gli strati piu'
    estremi) restano corte senza muovere `g`: non vale abbassare tutto il kit per loro."""
    att = dict(att)
    short = 0.0
    for k in avl_keys:
        if ref.get(k) is None or got.get(k) is None:
            continue
        target = ref[k] - g + trim.get(k, 0.0)
        want = att.get(k, 0.0) + got[k] - target
        if want < 0:
            if k not in soft:
                short = max(short, -want)
            want = 0.0
        att[k] = want
    if short > 0.2:
        g += short
    for k in list(att) + [k for k in got if k not in att]:
        if k not in avl_keys:
            att[k] = g
    return att, g


DB_TO_GEN = 25.0     # FluidSynth: attenuazione = valore x 0.4 cB -> 1 dB = 25 unita' (si rimisura comunque)


def layer_probes(b):
    """{(nota, velocity centrale): (nota, strato)} per ogni strato di velocity dei pezzi AVL."""
    out = {}
    for key, layers in b.avl_layers.items():
        for lo, hi in layers:
            out[(key, max(1, (lo + hi + 1) // 2))] = (key, (lo, hi))
    return out


def calibrate(b, kit, workdir, fluidsynth, donor_path, log=print, rounds=5, g_start=0.0, alias=None, label='AVL'):
    """Attenuazioni misurate col rendering, strato per strato; scrive la tabella dei livelli.

    I campioni AVL vengono prima portati al massimo livello pulito; poi ogni strato di
    velocity di ogni pezzo e' abbassato fino al livello del pezzo Jazz alla velocity
    centrale dello strato. Cosi' la dinamica (ghost note comprese) segue quella del Jazz.
    `alias`: {nota del kit: nota del Jazz da usare come riferimento} per i tasti che il Jazz non ha;
    `label`: come si chiamano i pezzi calibrati nel log."""
    b.normalize_avl_samples()
    trim = TRIM.get(kit, {})
    layers = layer_probes(b)
    keys = sorted({z.key_range()[0] for z in b.preset_zones})
    probes = sorted(set(layers) | {(k, REF_VELOCITY) for k in keys if k not in b.avl_layers})
    alias = alias or {}
    ref_raw = render_levels(donor_path, DONOR_PROGRAM, sorted({(alias.get(k, k), v) for k, v in probes}), workdir, fluidsynth)
    ref = {p: ref_raw.get((alias.get(p[0], p[0]), p[1])) for p in probes}
    path = os.path.join(workdir, 'kit.sf2')
    att, g = {p: (0.0 if p in layers else g_start) for p in probes}, g_start
    trims = {p: trim.get(p[0], 0.0) for p in layers}
    # Il livello del kit lo decide lo strato che contiene velocity 100 (come prima della
    # calibrazione per strati). Gli altri seguono il Jazz quando possono; se un campione
    # AVL non arriva (cassa pianissimo, accento che non cresce) resta corto e si segnala.
    soft = {p for p in layers if not layers[p][1][0] <= REF_VELOCITY <= layers[p][1][1]}

    def measure():
        b.set_attenuation({p[0]: round(v * DB_TO_GEN) for p, v in att.items() if p not in layers})
        b.set_layer_attenuation({layers[p]: round(v * DB_TO_GEN) for p, v in att.items() if p in layers})
        b.write(path, 'probe', '')
        return render_levels(path, OUT_PROGRAM, probes, workdir, fluidsynth)

    got = measure()
    for _ in range(rounds):
        new, g = calibration_step(att, got, ref, g, set(layers), trims, soft)
        moved = max(abs(new[p] - att.get(p, 0.0)) for p in new)
        att = new
        got = measure()
        if moved < 0.3:
            break
    log('  nota vel       Jazz     kit   diff   attenuazione')
    for p in probes:
        r, f = ref.get(p), got.get(p)
        diff = f'{f - r:+5.1f}' if r is not None and f is not None else '    ?'
        log(f'  {p[0]:3} {p[1]:3} {label if p in layers else "   "} {_fmt(r)} {_fmt(f)} {diff} dB {att.get(p, 0.0):5.1f} dB')
    for p in layers:
        if ref.get(p) is None:
            log(f'  attenzione: nota {p[0]} velocity {p[1]} muta nel riferimento, strato non calibrato')
    for p in sorted(soft):
        r, f = ref.get(p), got.get(p)
        if r is not None and f is not None and f - r < -g - 1.0:
            log(f'  nota {p[0]} velocity {p[1]}: {r - f - g:.1f} dB piu\' piano del Jazz anche al massimo')
    if g:
        log(f'  tutto il kit {g:.1f} dB sotto il Jazz: un pezzo AVL a velocity {REF_VELOCITY} era piu\' piano del riferimento')
    return att, g


def _fmt(v):
    return '      ?' if v is None else f'{v:7.1f}'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--pearl', required=True)
    ap.add_argument('--zeppelin', required=True)
    ap.add_argument('--donor', required=True, help='banco con il kit Jazz 128/32 (MatSynth_Eq.sf2, quello in uso)')
    ap.add_argument('--out', required=True)
    ap.add_argument('--no-calibrate', action='store_true')
    ap.add_argument('--fluidsynth', default='fluidsynth')
    a = ap.parse_args(argv)
    if not a.no_calibrate and not shutil.which(a.fluidsynth):
        ap.error('serve fluidsynth per la calibrazione (oppure --no-calibrate)')
    os.makedirs(a.out, exist_ok=True)
    donor = SoundFont(a.donor)
    comment = ('Batteria AVL Drumkits (Glen MacArthur, CC-BY-SA 4.0) rimappata GM per MatSynth; '
               f'percussioni e livelli dal kit Jazz di {os.path.basename(a.donor)}.')
    built = {}
    with tempfile.TemporaryDirectory() as tmp:
        for kit, src in (('pearl', a.pearl), ('zeppelin', a.zeppelin)):
            print(f'{KITS[kit][1]} da {os.path.basename(src)}')
            b = build_kit(kit, SoundFont(src), donor)
            g = calibrate(b, kit, tmp, a.fluidsynth, a.donor)[1] if not a.no_calibrate else 0.0
            built[kit] = (b, g)
        # Stesso abbassamento comune per tutti i kit: cambiando kit il volume non salta.
        top = max(g for _b, g in built.values())
        for kit, (b, g) in built.items():
            if top - g > 0.2:
                print(f'{KITS[kit][1]}: abbassato come gli altri kit ({top:.1f} dB)')
                calibrate(b, kit, tmp, a.fluidsynth, a.donor, g_start=top)
    for kit, (b, _g) in built.items():
        fname, pname = KITS[kit]
        b.write(os.path.join(a.out, fname), pname, comment)
        print(f'-> {os.path.join(a.out, fname)}')

if __name__ == '__main__':
    main()
