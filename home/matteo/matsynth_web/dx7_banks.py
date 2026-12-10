"""Banchi del DX7 (dx7d): file .syx da 32 voci nella cartella dei banchi. Solo lettura, nessuno stato del server.

Ogni file e' un "bulk dump" DX7 da 32 voci (4104 byte: F0 43 0n 09 20 00, 32 x 128 byte compressi, checksum, F7).
L'id di un banco e' il nome del file senza .syx (minuscolo): "rom1a", "vrc101b", ... Un file in piu' messo nella
cartella compare da solo nel gruppo "altri". MatSynth manda a dx7d una voce alla volta, come SysEx "single voice"
(155 byte non compressi): dx7d non legge mai i file.
I banchi di fabbrica non sono nel repo: tools/get_dx7_banks.sh li scarica.
"""

import os
import re
import threading

BANKS_DIR = '/home/matteo/dx7/banks'
MAX_BANKS = 200
BANK_ID_RE = re.compile(r'^[a-z0-9][a-z0-9_.-]{0,39}$')

# Titoli delle cartucce Yamaha (come li riporta l'archivio yamahablackboxes.com)
TITLES = {
    'rom1a': 'Master (EU/JP)', 'rom1b': 'Keyboard & Plucked',
    'rom2a': 'Orchestral & Percussive', 'rom2b': 'Synth, Complex & Effects',
    'rom3a': 'Master (US)', 'rom3b': 'Keyboard & Plucked',
    'rom4a': 'Orchestral & Percussive', 'rom4b': 'Synth, Complex & Effects',
    'vrc101': 'Keyboard, Plucked & Tuned Perc.', 'vrc102': 'Wind Instrument', 'vrc103': 'Sustain',
    'vrc104': 'Percussion', 'vrc105': 'Sound Effect', 'vrc106': 'Synthesizer',
    'vrc107': 'David Bristow Selection', 'vrc108': 'Gary Leuenberger Selection', 'vrc109': 'Studio 64',
    'vrc110': 'Bo Tomlyn Selection', 'vrc111': 'Bo Tomlyn Selection II', 'vrc112': 'Live 64 - Akira Inoue',
}
GROUPS = ('factory', 'vrc', 'other')


def valid_bank_id(bid):
    return isinstance(bid, str) and bool(BANK_ID_RE.match(bid))


def check_bank(data):
    """True se `data` e' un banco DX7 da 32 voci integro."""
    return (len(data) == 4104 and data[0] == 0xF0 and data[1] == 0x43 and (data[3] & 0x7F) == 9
            and data[4] == 0x20 and data[5] == 0x00 and data[-1] == 0xF7
            and (-sum(data[6:4102])) & 0x7F == data[4102])


def voice_name(raw):
    """Nome di 10 caratteri del DX7 -> testo. 0x5C e' lo yen sul display del DX7 (alcune cartucce lo usano come
    riempitivo in fondo: tolto), 0x7E e 0x7F sono frecce; il resto fuori da ASCII stampabile diventa spazio."""
    out = []
    for b in raw:
        b &= 0x7F
        out.append('¥' if b == 0x5C else '→' if b == 0x7E else '←' if b == 0x7F
                   else chr(b) if 32 <= b < 127 else ' ')
    return ''.join(out).rstrip(' ¥') or '-'


def bank_meta(bid):
    """-> (nome breve, gruppo, titolo) per un id di banco."""
    m = re.fullmatch(r'rom([1-4])([ab])', bid)
    if m:
        return 'ROM %s%s' % (m.group(1), m.group(2).upper()), 'factory', TITLES.get(bid, '')
    m = re.fullmatch(r'vrc(\d{3})([ab])', bid)
    if m:
        return 'VRC-%s %s' % (m.group(1), m.group(2).upper()), 'vrc', TITLES.get('vrc' + m.group(1), '')
    return bid, 'other', ''


def unpack_voice(packed):
    """128 byte compressi del banco -> 155 byte della voce (formato SysEx "single voice")."""
    p = packed
    v = []
    for op in range(6):
        s = p[op * 17:op * 17 + 17]
        v += list(s[0:11])                                   # EG rate/level, breakpoint, profondita' sx/dx
        v += [s[11] & 3, (s[11] >> 2) & 3,                   # curve sx/dx
              s[12] & 7,                                     # rate scaling
              s[13] & 3, (s[13] >> 2) & 7,                   # AMS, sensibilita' alla velocity
              s[14],                                         # livello d'uscita
              s[15] & 1, (s[15] >> 1) & 31, s[16],           # modo, coarse, fine
              (s[12] >> 3) & 15]                             # detune
    v += list(p[102:110])                                    # pitch EG
    v += [p[110] & 31, p[111] & 7, (p[111] >> 3) & 1]        # algoritmo, feedback, osc sync
    v += list(p[112:116])                                    # LFO velocita', ritardo, PMD, AMD
    v += [p[116] & 1, (p[116] >> 1) & 7, (p[116] >> 4) & 7]  # LFO sync, forma, PMS
    v += [p[117]]                                            # trasposizione
    v += list(p[118:128])                                    # nome
    return [b & 0x7F for b in v]


def voice_sysex_data(voice):
    """155 byte di voce -> dati del SysEx "single voice" senza F0/F7 (come li vuole mido): 43 00 00 01 1B ... cs."""
    return [0x43, 0x00, 0x00, 0x01, 0x1B] + list(voice) + [(-sum(voice)) & 0x7F]


class Banks:
    """Elenco dei banchi della cartella, riletto quando la cartella cambia (mtime)."""

    def __init__(self, directory=BANKS_DIR):
        self.directory = directory
        self._lock = threading.Lock()
        self._stamp = None
        self._banks = []          # [{id, name, group, title, voices: [nome x 32], path}]

    def _scan(self):
        out = []
        try:
            names = sorted(os.listdir(self.directory))
        except OSError:
            return []
        for fn in names:
            if not fn.lower().endswith('.syx'):
                continue
            bid = fn[:-4].lower()
            if not valid_bank_id(bid) or any(b['id'] == bid for b in out):
                continue
            path = os.path.join(self.directory, fn)
            try:
                with open(path, 'rb') as f:
                    data = f.read(4105)
            except OSError:
                continue
            if not check_bank(data):
                continue
            name, group, title = bank_meta(bid)
            out.append({'id': bid, 'name': name, 'group': group, 'title': title, 'path': path,
                        'voices': [voice_name(data[6 + 128 * i + 118:6 + 128 * i + 128]) for i in range(32)]})
            if len(out) >= MAX_BANKS:
                break
        order = {g: i for i, g in enumerate(GROUPS)}
        out.sort(key=lambda b: (order[b['group']], b['id']))
        return out

    def all(self):
        try:
            stamp = os.stat(self.directory).st_mtime_ns
        except OSError:
            stamp = None
        with self._lock:
            if stamp != self._stamp or stamp is None:
                self._banks = self._scan()
                self._stamp = stamp
            return self._banks

    def listing(self):
        """Per il pannello: senza il percorso del file."""
        return [{k: b[k] for k in ('id', 'name', 'group', 'title', 'voices')} for b in self.all()]

    def get(self, bid):
        return next((b for b in self.all() if b['id'] == bid), None)

    def voice(self, bid, idx):
        """-> 155 byte della voce `idx` del banco `bid`, o None (banco assente o rovinato)."""
        b = self.get(bid)
        if b is None or not isinstance(idx, int) or not 0 <= idx < 32:
            return None
        try:
            with open(b['path'], 'rb') as f:
                data = f.read(4105)
        except OSError:
            return None
        if not check_bank(data):
            return None
        return unpack_voice(data[6 + 128 * idx:6 + 128 * idx + 128])

    def voice_name(self, bid, idx):
        b = self.get(bid)
        return b['voices'][idx] if b is not None and isinstance(idx, int) and 0 <= idx < 32 else None
