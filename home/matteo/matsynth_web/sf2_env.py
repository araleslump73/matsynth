"""Quanto "resta" un suono di un SoundFont: il tempo in cui una nota tenuta (con
le dita o col pedale) cala di RING_DB rispetto all'attacco.

Un pianoforte si spegne da solo: dopo un po' l'accordo tenuto col pedale e' solo
una coda. Un pad o un organo restano finche' li tieni. Serve al batterista
(drum_follow) per non trattare la coda come musica che suona.

Due cose possono spegnere il suono, e si guardano tutte e due:
- l'inviluppo di volume del preset (sustain basso = si spegne nel tempo di decay);
- il campione stesso: se non e' in loop suona una volta sola, e un pianoforte
  campionato si spegne gia' nella registrazione (spesso con l'inviluppo "aperto").
  Si misura dalla forma d'onda quando cala di RING_DB.
I dati dei preset (chunk pdta, in fondo al file) si leggono all'apertura; dei
campioni solo quelli che servono, quando servono, e con un tetto di durata.
Solo libreria standard.
"""

import math
import os
import struct
import sys
import threading
from array import array

RING_DB = 12.0           # sotto di tanto rispetto all'attacco l'accordo non "tiene" piu'
SUSTAINED = float('inf')
_MAX_SAMPLE_S = 30.0     # di un campione si guardano al massimo tanti secondi
_WINDOW_S = 0.05         # finestre per il picco della forma d'onda

# Generatori SF2 2.04 (sezione 8.1.2)
_KEYNUM_HOLD, _KEYNUM_DECAY = 39, 40
_DELAY, _ATTACK, _HOLD, _DECAY, _SUSTAIN = 33, 34, 35, 36, 37
_INSTRUMENT, _KEY_RANGE, _VEL_RANGE, _SAMPLE_ID, _SAMPLE_MODES, _ROOT_KEY = 41, 43, 44, 53, 54, 58
_DEFAULTS = {_DELAY: -12000, _ATTACK: -12000, _HOLD: -12000, _DECAY: -12000, _SUSTAIN: 0,
             _KEYNUM_HOLD: 0, _KEYNUM_DECAY: 0}
_RANGES = (_KEY_RANGE, _VEL_RANGE)
_UNSIGNED = (_INSTRUMENT, _SAMPLE_ID)


class Sf2Error(Exception):
    pass


def _chunks(f, end):
    """(id, inizio dati, lunghezza) dei chunk fra la posizione attuale e `end`."""
    while f.tell() + 8 <= end:
        head = f.read(8)
        if len(head) < 8:                       # file piu' corto di quanto dichiara
            return
        cid, size = head[:4], struct.unpack('<I', head[4:])[0]
        at = f.tell()
        yield cid, at, size
        f.seek(at + size + (size & 1))


def _read_file(path):
    """({nome sotto-chunk di pdta: bytes}, (inizio, lunghezza) del chunk smpl o None)."""
    pdta, smpl = None, None
    with open(path, 'rb') as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] != b'RIFF' or head[8:12] != b'sfbk':
            raise Sf2Error('non e\' un SoundFont 2')
        end = 8 + struct.unpack('<I', head[4:8])[0]
        for cid, at, size in _chunks(f, end):
            if cid != b'LIST':
                continue
            f.seek(at)
            kind = f.read(4)
            if kind == b'sdta':
                for sub, sat, ssize in _chunks(f, at + size):
                    if sub == b'smpl':
                        smpl = (sat, ssize)
            elif kind == b'pdta':
                pdta = {}
                for sub, sat, ssize in _chunks(f, at + size):
                    f.seek(sat)
                    pdta[sub.decode('latin-1')] = f.read(ssize)
                    f.seek(sat + ssize)
    if pdta is None:
        raise Sf2Error('pdta mancante')
    return pdta, smpl


def _records(raw, fmt):
    size = struct.calcsize(fmt)
    return [struct.unpack_from(fmt, raw, i) for i in range(0, len(raw) - size + 1, size)]


def _zones(bags, gens, first, last):
    """Le zone [first, last) come dict {generatore: valore}; i range come (lo, hi)."""
    out = []
    for b in range(first, last):
        z = {}
        for oper, lo, hi in gens[bags[b][0]:bags[b + 1][0]]:
            if oper in _RANGES:
                z[oper] = (lo, hi)
            elif oper in _UNSIGNED:
                z[oper] = lo | (hi << 8)
            else:
                z[oper] = struct.unpack('<h', bytes((lo, hi)))[0]
        out.append(z)
    return out


def _split_global(zones, terminal):
    """(zona globale, zone locali): la globale e' la prima senza il generatore terminale."""
    if zones and terminal not in zones[0]:
        return zones[0], zones[1:]
    return {}, zones


def _inside(zone, key, vel):
    k, v = zone.get(_KEY_RANGE, (0, 127)), zone.get(_VEL_RANGE, (0, 127))
    return k[0] <= key <= k[1] and v[0] <= vel <= v[1]


def _seconds(tc):
    return 0.0 if tc <= -12000 else 2.0 ** (tc / 1200.0)


def ring_from_generators(g, key):
    """Secondi in cui una nota tenuta cala di RING_DB per l'inviluppo (SUSTAINED se non cala
    tanto). Come FluidSynth: il decadimento scende in modo lineare in dB, 96 dB nel tempo
    di decay, fino al livello di sustain."""
    sustain_db = min(144.0, max(0.0, g[_SUSTAIN] / 10.0))
    if sustain_db <= RING_DB:
        return SUSTAINED
    hold = g[_HOLD] + g[_KEYNUM_HOLD] * (60 - key)
    decay = g[_DECAY] + g[_KEYNUM_DECAY] * (60 - key)
    return (_seconds(g[_DELAY]) + _seconds(g[_ATTACK]) + _seconds(hold)
            + _seconds(decay) * RING_DB / 96.0)


def _waveform_ring(read, rate, frames):
    """Secondi in cui la forma d'onda scende di RING_DB sotto il picco dell'attacco (il primo
    secondo); la durata letta se non ci scende prima. `read(da, quanti)` da' i campioni a
    16 bit: si legge un secondo alla volta e ci si ferma appena si sa."""
    win = max(1, int(rate * _WINDOW_S))
    per_second = win * int(round(1.0 / _WINDOW_S))
    peaks, done, threshold, scan = [], 0, None, 0
    while done < frames:
        data = read(done, min(per_second, frames - done))
        if not data:
            break
        for i in range(0, len(data), win):
            part = data[i:i + win]
            peaks.append(max(max(part), -min(part)))
        done += len(data)
        if threshold is None:
            head = peaks[:int(round(1.0 / _WINDOW_S))]
            top = max(head)
            if top == 0:
                return 0.0
            threshold, scan = top * 10 ** (-RING_DB / 20.0), head.index(top)
        for j in range(scan, len(peaks)):
            if peaks[j] < threshold:
                return j * win / float(rate)
        scan = len(peaks)
    return done / float(rate)


def ring_from_waveform(data, rate):
    """`_waveform_ring` su una forma d'onda gia' in memoria."""
    return _waveform_ring(lambda at, n: data[at:at + n], rate, len(data))


class SoundFont:
    """I preset di un file SF2, per (banco, programma)."""

    def __init__(self, path):
        p, self._smpl = _read_file(path)
        self.path = path
        self._phdr = _records(p['phdr'], '<20sHHHIII')
        self._pbag = _records(p['pbag'], '<HH')
        self._pgen = _records(p['pgen'], '<HBB')
        self._inst = _records(p['inst'], '<20sH')
        self._ibag = _records(p['ibag'], '<HH')
        self._igen = _records(p['igen'], '<HBB')
        self._shdr = _records(p.get('shdr', b''), '<20sIIIIIBbHH')
        self._presets = {(h[2], h[1]): i for i, h in enumerate(self._phdr[:-1])}
        self._cache = {}
        self._samples = {}
        self._lock = threading.Lock()

        self._warm = {}                 # {(banco, programma): thread} delle analisi in corso

    def has(self, bank, program):
        return (bank, program) in self._presets

    def ready(self, bank, program, vel=100):
        """True se tutta la tastiera del preset e' gia' analizzata (ring() non legge il file)."""
        with self._lock:
            return all((bank, program, k, vel) in self._cache for k in range(128))

    def warm(self, bank, program, on_ready=None, vel=100):
        """Analizza tutta la tastiera del preset in un thread (leggere i campioni puo' costare
        secondi): poi chiama `on_ready()`. Una sola analisi per preset alla volta."""
        with self._lock:
            if (bank, program) in self._warm:
                return
            th = threading.Thread(target=self._warm_run, args=(bank, program, vel, on_ready),
                                  name='sf2-ring', daemon=True)
            self._warm[(bank, program)] = th
        th.start()

    def _warm_run(self, bank, program, vel, on_ready):
        try:
            for key in range(128):
                self.ring(bank, program, key, vel)
        finally:
            with self._lock:
                self._warm.pop((bank, program), None)
        if on_ready is not None:
            on_ready()

    def ring(self, bank, program, key=60, vel=100):
        """Secondi di tenuta di una nota (inviluppo e campione), None se il preset non c'e'."""
        k = (bank, program, key, vel)
        with self._lock:
            if k in self._cache:
                return self._cache[k]
        value = self._ring(bank, program, key, vel)          # fuori dal lock: puo' leggere il file
        with self._lock:
            return self._cache.setdefault(k, value)

    def _sample_ring(self, sid):
        """Secondi di tenuta di un campione suonato alla sua altezza, None se non si sa."""
        if sid in self._samples:
            return self._samples[sid]
        got = None
        if self._smpl is not None and 0 <= sid < len(self._shdr) - 1:
            _name, start, end, _ls, _le, rate, _pitch, _corr, _link, kind = self._shdr[sid]
            # Campioni compressi (SF3) o in ROM: non si leggono.
            if rate > 0 and end > start and not kind & 0x8010:
                frames = min(end - start, int(rate * _MAX_SAMPLE_S))
                try:
                    with open(self.path, 'rb') as f:
                        def read(at, n):
                            f.seek(self._smpl[0] + 2 * (start + at))
                            raw = f.read(2 * n)
                            data = array('h')
                            data.frombytes(raw[:len(raw) // 2 * 2])
                            if sys.byteorder != 'little':
                                data.byteswap()
                            return data
                        got = _waveform_ring(read, rate, frames)
                except OSError:
                    got = None
        self._samples[sid] = got
        return got

    def _ring(self, bank, program, key, vel):
        i = self._presets.get((bank, program))
        if i is None:
            return None
        pz = _zones(self._pbag, self._pgen, self._phdr[i][3], self._phdr[i + 1][3])
        pglobal, plocal = _split_global(pz, _INSTRUMENT)
        best = None
        for pzone in plocal:
            if not _inside(pzone, key, vel) or _INSTRUMENT not in pzone:
                continue
            n = pzone[_INSTRUMENT]
            if not 0 <= n < len(self._inst) - 1:
                continue
            iz = _zones(self._ibag, self._igen, self._inst[n][1], self._inst[n + 1][1])
            iglobal, ilocal = _split_global(iz, _SAMPLE_ID)
            for izone in ilocal:
                if not _inside(izone, key, vel):
                    continue
                g = {}
                for gen, default in _DEFAULTS.items():
                    value = izone.get(gen, iglobal.get(gen, default))
                    value += pzone.get(gen, pglobal.get(gen, 0))      # il preset somma
                    g[gen] = value
                r = ring_from_generators(g, key)
                looped = izone.get(_SAMPLE_MODES, iglobal.get(_SAMPLE_MODES, 0)) & 1
                sid = izone.get(_SAMPLE_ID)
                if not looped and sid is not None:
                    # Senza loop il campione suona una volta: il suono dura quanto lui (piu'
                    # in fretta per le note sopra la sua altezza originale).
                    s = self._sample_ring(sid)
                    if s is not None:
                        root = izone.get(_ROOT_KEY, iglobal.get(_ROOT_KEY, -1))
                        if not 0 <= root <= 127:
                            root = self._shdr[sid][6] if sid < len(self._shdr) else key
                        r = min(r, s * 2.0 ** ((root - key) / 12.0))
                best = r if best is None else max(best, r)
        return best


_FONTS = {}
_LOCK = threading.Lock()


def load(path):
    """SoundFont in cache per percorso (e data di modifica); None se non si legge."""
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        return None
    with _LOCK:
        hit = _FONTS.get(path)
        if hit is not None and hit[0] == stamp:
            return hit[1]
    try:
        font = SoundFont(path)
    except (OSError, Sf2Error, KeyError, struct.error, IndexError):
        font = None
    with _LOCK:
        if len(_FONTS) > 4:
            _FONTS.clear()
        _FONTS[path] = (stamp, font)
    return font


def ring_seconds_to_beats(seconds, bpm):
    if seconds is None:
        return None
    return SUSTAINED if math.isinf(seconds) else seconds * float(bpm) / 60.0
