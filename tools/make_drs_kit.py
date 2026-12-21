"""Batteria DRS per il canale 10 di MatSynth: MatKit_DRS.sf2, con round-robin vero.

    python3 tools/make_drs_kit.py --donor MatSynth.sf2 --out cartella [--source DRSKit2_1.zip]
                                  [--cache cartella] [--no-calibrate] [--g-start dB]

Parte da DRSKit 2.1 (DRSDrums / DrumGizmo.org, CC-BY 4.0): una batteria registrata con 13
microfoni e, per ogni pezzo, 15-30 colpi veri a forza diversa ("power"). Non c'e' niente da
scaricare a mano: senza --source il programma legge dal file zip remoto (richieste HTTP a
intervalli) solo i colpi che servono e solo i primi secondi di ognuno. Serve numpy.

Cosa fa, pezzo per pezzo (PIECES):
- mixa i 13 canali in mono: microfono vicino piu' overhead e ambiente, ognuno allineato in
  polarita' e ritardo al microfono vicino (niente cancellazioni quando si sommano; i microfoni
  dello stesso pezzo entro 1 ms, gli ambienti entro 15 ms);
- toglie il silenzio prima dell'attacco, taglia la coda con una dissolvenza, 16 bit 44,1 kHz;
- cassa, rullante, rim e hi-hat: i colpi, in ordine di forza, si dividono fra i "giri" di
  drum_kits.KITS['drs']['rr']. Ogni giro copre tutte le velocity con registrazioni diverse; il
  giro sta su un tasto alias (0-26), che a runtime sceglie midi_router (drum_kits.RoundRobin);
- tom, piatti: un solo giro, con un colpo ogni `every` (il piu' forte e il piu' piano restano);
- le percussioni che DRSKit non ha (battito di mani, tamburello, campana...) vengono dal kit
  Jazz di --donor (128/32), come in make_avl_kits.py;
- i livelli seguono il kit Jazz strato per strato (calibrazione di make_avl_kits.py): cambiando
  fra kit AVL e DRS il volume non salta, e la dinamica di drummer.py (ghost note) resta quella.
  Dopo make_avl_kits.py passa a --g-start l'abbassamento comune che stampa.

Il SoundFont dichiara nell'ICMT l'origine, la licenza e le modifiche (la CC-BY le richiede).
"""

import argparse
import hashlib
import io
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import urllib.request
import wave
import xml.etree.ElementTree as ET
import zipfile
from collections import namedtuple

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'home', 'matteo', 'matsynth_web'))

import drum_kits  # noqa: E402
import make_avl_kits as K  # noqa: E402

SOURCE_URL = 'https://drumgizmo.org/kits/DRSKit/DRSKit2_1.zip'
KIT_ID = 'drs'
RATE = 44100
G_PAN, G_HOLD, G_RELEASE = 17, 30, 38
HOLD_RELEASE = 7973                    # ~100 s: come nei kit AVL, il note-off non taglia il colpo
MAX_LAG_S = 0.015                      # ritardo massimo cercato fra microfono vicino e overhead/ambiente
MAX_MAIN_LAG_S = 0.001                 # ritardo massimo fra i microfoni 'main' di uno stesso pezzo (fronte/retro cassa, top/bottom rullante): fisicamente sotto 1 ms; piu' ampio aggancia un periodo del corpo (cassa: 12-14 ms = comb a ~75 Hz)
ONSET_DB = -50                         # attacco = primo campione sopra questo livello (dal picco)
PRE_ROLL = 48                          # campioni tenuti prima dell'attacco (~1 ms)
MIN_CORR = 0.15                        # sotto questa correlazione il canale resta com'e' (rumore)
CACHE_VERSION = 3

# Mix mono: {canale DRSKit: guadagno}. 'main' per primo e' il riferimento di fase.
_ROOM = {'OHL': 0.3, 'OHR': 0.3, 'AmbL': 0.2, 'AmbR': 0.2}
MIX = {
    'kick': {'main': {'Kdrum_front': 1.0, 'Kdrum_back': 1.0}, 'room': _ROOM},
    'snare': {'main': {'Snare_top': 1.0, 'Snare_bottom': 0.5}, 'room': _ROOM},
    'hat': {'main': {'Hihat': 1.0}, 'room': {'OHL': 0.6, 'OHR': 0.2, 'AmbL': 0.15, 'AmbR': 0.15}},
    'tom1': {'main': {'Tom1': 1.0}, 'room': _ROOM},
    'tom2': {'main': {'Tom2': 1.0}, 'room': _ROOM},
    'tom3': {'main': {'Tom3': 1.0}, 'room': _ROOM},
    'ride': {'main': {'Ride': 1.0}, 'room': {'OHR': 0.5, 'OHL': 0.2, 'AmbL': 0.2, 'AmbR': 0.2}},
    'crash_l': {'main': {'OHL': 1.0}, 'room': {'OHR': 0.4, 'AmbL': 0.3, 'AmbR': 0.3}},
    'crash_r': {'main': {'OHR': 1.0}, 'room': {'OHL': 0.4, 'AmbL': 0.3, 'AmbR': 0.3}},
}

# instrument: cartella di DRSKit; keys: ((nota GM, semitoni), ...); tail: secondi tenuti dopo
# l'attacco; pan: decimi di punto percentuale (-500 sinistra, 500 destra, visti dal batterista);
# every: un colpo ogni `every` (solo pezzi senza giro); short: prefisso dei nomi dei campioni.
Piece = namedtuple('Piece', 'short instrument keys mix tail pan every exclusive')
PIECES = (
    Piece('Kick', 'Kdrum_with_contact', ((35, 0), (36, 0)), 'kick', 0.90, 0, 1, False),
    Piece('Snr', 'Snare', ((38, 0), (40, 0)), 'snare', 1.00, 0, 1, False),
    Piece('Rim', 'Snare_rim', ((37, 0),), 'snare', 0.60, 0, 1, False),
    Piece('HHc', 'Hihat_closed', ((42, 0),), 'hat', 0.50, -250, 1, True),
    Piece('HHp', 'Hihat_foot', ((44, 0),), 'hat', 0.40, -250, 1, True),
    Piece('HHo', 'Hihat_open', ((46, 0),), 'hat', 2.20, -250, 2, True),
    Piece('Tom3', 'Tom3', ((41, 0),), 'tom3', 1.40, 350, 2, False),
    Piece('Tom2', 'Tom2', ((43, 0),), 'tom2', 1.40, 200, 2, False),
    Piece('Tom1', 'Tom1', ((45, -2), (47, 0), (48, 2), (50, 4)), 'tom1', 1.40, -250, 2, False),
    Piece('Ride', 'Ride_tip', ((51, 0),), 'ride', 3.00, 300, 2, False),
    Piece('Bell', 'Ride_shank_bell', ((53, 0),), 'ride', 2.50, 300, 2, False),
    Piece('CrL', 'Crash_left_shank', ((49, 0),), 'crash_l', 3.50, -300, 2, False),
    Piece('CrR', 'Crash_right_shank', ((57, 0),), 'crash_r', 3.50, 300, 2, False),
)

COMMENT = ('Batteria DRSKit 2.1 (DRSDrums / DrumGizmo.org, https://drumgizmo.org, licenza CC-BY 4.0, '
           'https://creativecommons.org/licenses/by/4.0/). Modificata per MatSynth: mix mono dei 13 microfoni, '
           'attacco e coda tagliati, livelli e mappa GM ricalcolati, colpi divisi in giri round-robin; '
           'percussioni e livelli dal kit Jazz di %s.')


class DrsError(K.Sf2Error):
    pass


# ── Lettura del file zip (locale o remoto) ──────────────────────────────────
class HttpFile(io.RawIOBase):
    """File di sola lettura su un URL che accetta le richieste a intervalli (Range)."""

    def __init__(self, url):
        self.url = url
        head = urllib.request.urlopen(urllib.request.Request(url, method='HEAD'))
        self.size = int(head.headers['Content-Length'])
        self.pos = 0

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = offset if whence == 0 else self.pos + offset if whence == 1 else self.size + offset
        return self.pos

    def readinto(self, buf):
        n = min(len(buf), self.size - self.pos)
        if n <= 0:
            return 0
        req = urllib.request.Request(self.url, headers={'Range': f'bytes={self.pos}-{self.pos + n - 1}'})
        data = urllib.request.urlopen(req, timeout=60).read()
        buf[:len(data)] = data
        self.pos += len(data)
        return len(data)


def open_source(source):
    if source.startswith(('http://', 'https://')):
        return zipfile.ZipFile(io.BufferedReader(HttpFile(source), 1 << 20))
    return zipfile.ZipFile(source)


Take = namedtuple('Take', 'power name wav channels')     # channels: {canale: indice 0-based nel wav}


def parse_instrument(xml_bytes):
    """[Take] di uno strumento DrumGizmo, dal piu' piano al piu' forte."""
    root = ET.fromstring(xml_bytes)
    takes = []
    for s in root.iter('sample'):
        files = {af.get('file') for af in s.iter('audiofile')}
        if len(files) != 1:
            raise DrsError(f'campione {s.get("name")}: attesi i canali in un solo file wav')
        channels = {af.get('channel'): int(af.get('filechannel')) - 1 for af in s.iter('audiofile')}
        takes.append(Take(float(s.get('power')), s.get('name'), files.pop(), channels))
    if not takes:
        raise DrsError('strumento senza campioni')
    return sorted(takes, key=lambda t: t.power)


def read_wav(fp, max_frames):
    """(float32 [frame, canale], frequenza) dei primi `max_frames` frame di un wav in streaming."""
    if fp.read(4) != b'RIFF':
        raise DrsError('non e\' un wav')
    fp.read(8)
    fmt = None
    while True:
        head = fp.read(8)
        if len(head) < 8:
            raise DrsError('wav senza dati')
        cid, size = head[:4], struct.unpack('<I', head[4:])[0]
        if cid == b'data':
            break
        body = fp.read(size + (size & 1))
        if cid == b'fmt ':
            tag, ch, rate, _br, align, bits = struct.unpack_from('<HHIIHH', body)
            if tag == 0xFFFE:
                tag = struct.unpack_from('<H', body, 24)[0]
            fmt = (tag, ch, rate, align, bits)
    if fmt is None:
        raise DrsError('wav senza fmt')
    tag, ch, rate, align, bits = fmt
    frames = min(max_frames, size // align)
    raw = fp.read(frames * align)
    frames = len(raw) // align
    raw = raw[:frames * align]
    if tag == 3 and bits == 32:
        data = np.frombuffer(raw, '<f4')
    elif tag == 1 and bits == 16:
        data = np.frombuffer(raw, '<i2').astype(np.float32) / 32768
    elif tag == 1 and bits == 24:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        data = (np.where(v & 0x800000, v - (1 << 24), v)).astype(np.float32) / (1 << 23)
    elif tag == 1 and bits == 32:
        data = np.frombuffer(raw, '<i4').astype(np.float32) / (1 << 31)
    else:
        raise DrsError(f'formato wav non supportato (tag {tag}, {bits} bit)')
    return data.reshape(frames, ch).astype(np.float32), rate


# ── Mix e rifinitura ────────────────────────────────────────────────────────
def align_to(ref, x, max_lag):
    """(segno, ritardo) per sommare `x` a `ref` in fase, confrontando la finestra attorno al picco di `ref`.
    Applicare: segno * x[n + ritardo]. (1, 0) se i due segnali non si somigliano."""
    pk = int(np.argmax(np.abs(ref)))
    a, b = max(0, pk - 256), min(len(ref), pk + 1024)
    r = ref[a:b].astype(np.float64)
    pad = np.zeros(max_lag)
    xe = np.concatenate([pad, x.astype(np.float64), pad])[a:b + 2 * max_lag]
    if len(xe) < len(r) + 2 * max_lag or not r.any():
        return 1.0, 0
    c = np.correlate(xe, r, 'valid')
    i = int(np.argmax(np.abs(c)))
    xw = xe[i:i + len(r)]
    nrm = math.sqrt(float(np.dot(r, r)) * float(np.dot(xw, xw)))
    if nrm == 0 or abs(c[i]) / nrm < MIN_CORR:
        return 1.0, 0
    return (1.0 if c[i] >= 0 else -1.0), i - max_lag


def shifted(x, lag):
    """x[n + lag] con zeri fuori dai bordi."""
    if lag == 0:
        return x
    out = np.zeros_like(x)
    if lag > 0:
        out[:len(x) - lag] = x[lag:]
    else:
        out[-lag:] = x[:len(x) + lag]
    return out


def mix_mono(frames, channels, recipe, rate=RATE):
    """Mono dei canali di `frames` [frame, canale]: il primo 'main' e' il riferimento."""
    max_room = int(MAX_LAG_S * rate)
    max_main = int(MAX_MAIN_LAG_S * rate)
    names = [n for n in list(recipe['main']) + list(recipe['room']) if n in channels]
    if not names or names[0] not in recipe['main']:
        raise DrsError('canali del mix assenti nel campione')
    ref = frames[:, channels[names[0]]]
    out = np.zeros(len(frames), np.float32)
    for name in names:
        gain = recipe['main'].get(name, recipe['room'].get(name))
        x = frames[:, channels[name]]
        if name != names[0]:
            # i microfoni 'main' sono sullo stesso pezzo: il ritardo e' fisico, sotto 1 ms; gli ambienti sono lontani
            max_lag = max_main if name in recipe['main'] else max_room
            sign, lag = align_to(ref, x, max_lag)
            x = sign * shifted(x, lag)
        out += gain * x
    return out


def finish(mono, tail_s, rate=RATE):
    """int16 dal mono: via il silenzio prima dell'attacco, coda tagliata con dissolvenza, senza DC."""
    mono = mono - float(np.mean(mono[-max(1, len(mono) // 8):]))       # continua: la coda e' quasi spenta (l'attacco puo' stare al primo campione)
    peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
    if peak <= 0:
        raise DrsError('campione muto')
    start = max(0, int(np.argmax(np.abs(mono) > peak * 10 ** (ONSET_DB / 20))) - PRE_ROLL)
    n = min(len(mono) - start, int(tail_s * rate) + PRE_ROLL)
    seg = mono[start:start + n].copy()
    fade = min(len(seg) // 4, int(0.25 * rate))
    if fade:
        seg[-fade:] *= 0.5 * (1 + np.cos(np.linspace(0, np.pi, fade)))
    seg *= 0.9 * 32767 / peak
    return np.round(seg).astype(np.int16)


# ── Colpi, giri, zone di velocity ───────────────────────────────────────────
def thin(takes, every):
    """Un colpo ogni `every` tenendo sempre il piu' piano e il piu' forte."""
    if every <= 1 or len(takes) <= 2:
        return list(takes)
    m = max(2, math.ceil(len(takes) / every))
    return [takes[i] for i in sorted({round(j * (len(takes) - 1) / (m - 1)) for j in range(m)})]


def split_pools(takes, n):
    """n giri di colpi alternati in ordine di forza: ognuno copre tutta la dinamica."""
    if n > len(takes):
        raise DrsError(f'{len(takes)} colpi non bastano per {n} giri')
    return [takes[p::n] for p in range(n)]


def velocity_of(power, strongest):
    """Velocity MIDI di un colpo. La "power" di DrumGizmo e' proporzionale all'energia (nei colpi di DRSKit
    l'RMS cresce come la sua radice): l'ampiezza e' sqrt(power) e la curva velocity dei banchi SF2 e'
    ampiezza ~ velocity^2, quindi velocity = 127 x (power / power del colpo piu' forte) ^ 1/4."""
    return min(127, max(1, round(127 * (max(power, 0.0) / strongest) ** 0.25)))


def velocity_zones(powers, strongest):
    """[(indice, vel lo, vel hi)]: l'intervallo di ognuno arriva a meta' strada dai vicini,
    il primo parte da 1 e l'ultimo arriva a 127."""
    vel = [velocity_of(p, strongest) for p in powers]
    his = [(a + b) // 2 for a, b in zip(vel, vel[1:])] + [127]
    out, lo = [], 1
    for i, hi in enumerate(his):
        if hi >= lo:
            out.append((i, lo, hi))
            lo = hi + 1
    return out


def process_take(zf, piece, take, cache):
    """int16 mono di un colpo (da cache se c'e')."""
    path = os.path.join(cache, f'{piece.instrument}-{take.name}.wav') if cache else None
    if path and os.path.isfile(path):
        with wave.open(path, 'rb') as w:
            return np.frombuffer(w.readframes(w.getnframes()), '<i2')
    need = int((piece.tail + 2 * MAX_LAG_S + 0.5) * RATE)
    with zf.open(f'DRSKit/{piece.instrument}/{take.wav}') as fp:
        frames, rate = read_wav(fp, need)
    if rate != RATE:
        raise DrsError(f'{take.wav}: frequenza {rate} Hz, attesi {RATE}')
    pcm = finish(mix_mono(frames, take.channels, MIX[piece.mix]), piece.tail)
    if path:
        with wave.open(path, 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm.astype('<i2').tobytes())
    return pcm


def cache_dir(base):
    """Cartella della cache per questi parametri: se il mix cambia, cambia anche lei."""
    cfg = json.dumps([CACHE_VERSION, MIX, [(p.instrument, p.mix, p.tail) for p in PIECES],
                      MAX_LAG_S, MAX_MAIN_LAG_S, ONSET_DB, PRE_ROLL, MIN_CORR], sort_keys=True)
    path = os.path.join(base, hashlib.sha1(cfg.encode()).hexdigest()[:12])
    os.makedirs(path, exist_ok=True)
    return path


# ── Costruzione del kit ─────────────────────────────────────────────────────
def pool_keys(piece):
    """[tasto primario di ogni giro] del pezzo: da drum_kits.KITS['drs']['rr'] (un giro solo se manca).
    Il giro 0 suona sui tasti GM del pezzo, gli altri sugli alias."""
    rr = drum_kits.KITS[KIT_ID].get('rr', {})
    first = piece.keys[0][0]
    return rr.get(first, (first,))


def add_pool(b, piece, key, shift, pool, exclusive):
    """Strumento + zona preset del tasto `key`: una zona di velocity per colpo del giro `pool`
    [(lo, hi, sid)]. Registra gli strati per la calibrazione."""
    zones = []
    for lo, hi, sid in pool:
        gens = {K.G_VEL_RANGE: (lo, hi), K.G_SAMPLE_ID: sid, K.G_ROOT_KEY: key - shift,
                G_PAN: piece.pan, G_HOLD: HOLD_RELEASE, G_RELEASE: HOLD_RELEASE}
        if exclusive:
            gens[K.G_EXCLUSIVE] = exclusive
        zones.append(K.Zone(gens))
    idx = len(b.instruments)
    b.instruments.append((f'{piece.short}-{key}'[:20], zones))
    layers = b.avl_layers.setdefault(key, {})
    for pos, z in enumerate(zones):
        layers.setdefault(z.gens[K.G_VEL_RANGE], []).append((idx, pos))
        b.avl_samples.add(z.gens[K.G_SAMPLE_ID])
    b.preset_zones.append(K.Zone({K.G_KEY_RANGE: (key, key), K.G_INSTRUMENT: idx}))
    return idx


def add_sample(b, name, pcm):
    n = len(pcm)
    b.samples.append(((name.encode('latin1')[:20], 0, n, 0, 0, RATE, 60, 0, 0, 1), pcm.astype('<i2').tobytes()))
    return len(b.samples) - 1


def build_kit(takes_by_piece, pcm_of, donor):
    """(KitBuilder, {tasto alias: tasto GM}) dai colpi scelti.

    takes_by_piece: {strumento: [Take]} gia' in ordine di forza; pcm_of(piece, take) -> int16 mono."""
    b = K.KitBuilder()
    alias = {}
    mapped = set()
    for p in PIECES:
        mapped.update(k for k, _s in p.keys)
        mapped.update(pool_keys(p))
    donor_keys = K.keys_of(donor, K.DONOR_BANK, K.DONOR_PROGRAM)
    clash = {k for p in PIECES for k in pool_keys(p)[1:]} & donor_keys
    if clash:
        print(f'attenzione: i tasti {sorted(clash)} del donatore (sotto la percussione GM) sono presi dai giri', file=sys.stderr)
    cache = {}
    for key in sorted(donor_keys - mapped):
        b.add_donor_key(donor, K.DONOR_BANK, K.DONOR_PROGRAM, key, cache)
    used = set()
    for _name, zones in b.instruments:
        used.update(z.gens[K.G_EXCLUSIVE] for z in zones if z.gens.get(K.G_EXCLUSIVE))
    hihat = K.free_class(used)
    for p in PIECES:
        keys = pool_keys(p)
        takes = thin(takes_by_piece[p.instrument], p.every)
        pools = split_pools(takes, len(keys))
        strongest = max(t.power for t in takes)
        for pool_no, (alias_key, pool) in enumerate(zip(keys, pools)):
            sids = {}
            for t in pool:
                sids[t.name] = add_sample(b, f'{p.short}{pool_no}-{t.name.rsplit("-", 1)[-1]}', pcm_of(p, t))
            zones = [(lo, hi, sids[pool[i].name]) for i, lo, hi in velocity_zones([t.power for t in pool], strongest)]
            excl = hihat if p.exclusive else 0
            if pool_no == 0:
                for gm, shift in p.keys:
                    add_pool(b, p, gm, shift, zones, excl)
            else:
                add_pool(b, p, alias_key, p.keys[0][1], zones, excl)
                alias[alias_key] = keys[0]
    return b, alias


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--donor', required=True, help='banco con il kit Jazz 128/32 (MatSynth_Eq.sf2, quello in uso)')
    ap.add_argument('--out', required=True)
    ap.add_argument('--source', default=SOURCE_URL, help='DRSKit2_1.zip locale o URL (default: drumgizmo.org)')
    ap.add_argument('--cache', default=os.path.join(os.path.expanduser('~'), '.cache', 'matsynth-drs'),
                    help='cartella dei colpi gia\' mixati (si puo\' cancellare)')
    ap.add_argument('--no-calibrate', action='store_true')
    ap.add_argument('--g-start', type=float, default=0.0, help='abbassamento comune di make_avl_kits.py, in dB')
    ap.add_argument('--fluidsynth', default='fluidsynth')
    a = ap.parse_args(argv)
    if not a.no_calibrate and not shutil.which(a.fluidsynth):
        ap.error('serve fluidsynth per la calibrazione (oppure --no-calibrate)')
    os.makedirs(a.out, exist_ok=True)
    cache = cache_dir(a.cache)
    donor = K.SoundFont(a.donor)
    print(f'Sorgente: {a.source}')
    zf = open_source(a.source)
    takes_by_piece, pcm, total = {}, {}, 0
    for p in PIECES:
        if p.instrument in takes_by_piece:
            continue
        takes_by_piece[p.instrument] = parse_instrument(zf.read(f'DRSKit/{p.instrument}/{p.instrument}.xml'))
    for p in PIECES:
        keys = pool_keys(p)
        takes = thin(takes_by_piece[p.instrument], p.every)
        print(f'{p.instrument}: {len(takes)} colpi, {len(keys)} giri')
        for t in takes:
            if (p.instrument, t.name) not in pcm:
                pcm[(p.instrument, t.name)] = process_take(zf, p, t, cache)
            total += len(pcm[(p.instrument, t.name)])
    print(f'Audio dei pezzi DRS: {total / RATE:.0f} s mono')
    b, alias = build_kit(takes_by_piece, lambda p, t: pcm[(p.instrument, t.name)], donor)
    with tempfile.TemporaryDirectory() as tmp:
        if not a.no_calibrate:
            K.calibrate(b, KIT_ID, tmp, a.fluidsynth, a.donor, g_start=a.g_start, alias=alias, label='DRS')
        fname, pname = drum_kits.KITS[KIT_ID]['file'], 'MatKit DRS'
        b.write(os.path.join(a.out, fname), pname, COMMENT % os.path.basename(a.donor))
    print(f'-> {os.path.join(a.out, fname)}')


if __name__ == '__main__':
    main()
