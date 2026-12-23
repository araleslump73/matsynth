"""
midi_router.py - unico registro/dispatcher MIDI di MatSynth (fase `ui-routing`).

Contratto: docs/contracts.md sez. 3 (parti, porte, monitor, trasporto) e 10
(avvio e monitor via router). Non e' un secondo motore DAW: tiene solo
registro porte, risoluzione delle destinazioni, invio serializzato,
tracciamento note e cleanup. La DAW (daw_recorder.py) gli passa playback,
click e cleanup; app.py gli passa CC/bank/program, preview e configurazione.

Scelte per il Raspberry Pi Zero 2 W (416 MiB, 4 core lenti):
- Lettura input con la callback di rtmidi (thread C gia' esistente in
  python-rtmidi): nessun thread Python di lettura e nessun polling
  `iter_pending()` a 1 ms, ne' dentro ne' fuori dal Record.
- Percorso caldo (playback/monitor) = due accessi a lista precalcolata + lock
  della porta; nessun dict/tupla creati per evento. Il tracciamento delle
  note usa bytearray preallocati (16x128 contatori per porta).
- Un solo thread ausiliario "deferred" avviato solo al primo uso (note-off
  della preview, coalescenza `input_activity`): dorme su Condition, zero
  risvegli quando non c'e' nulla in coda. Nessun thread per nota/traccia.
- Polling porte (solo enumerazione, nessun I/O MIDI) ogni 2 s solo se
  avviato esplicitamente con `start(poll=True)` (lo fa app.py, non la DAW
  autonoma ne' i test).
- Nessun lock di configurazione tenuto durante l'invio: si risolve la
  destinazione, poi si invia sotto il solo lock della porta. La console
  FluidSynth (TCP 9800) e' chiamata sempre fuori da qualunque lock.

Lock e ordine (mai al contrario: e' cio' che evita i deadlock, M5):
    _enum_lock  ->  _cfg_lock  ->  op.lock
- `_enum_lock` serializza le transizioni delle porte (enumerazione, close(),
  gestione di un invio fallito) e protegge `_dead_outs`, `_failed`,
  `last_recovery`. Puo' essere tenuto durante apertura/chiusura porte e
  invii di cleanup: nessuna callback di input lo prende mai.
- `_cfg_lock` protegge configurazione e tabelle: tenuto solo per copie e
  pubblicazioni brevi, MAI durante I/O MIDI (open/close/send). Motivo: su
  ALSA `closePort` fa join del thread della callback rtmidi; se chi chiude
  tenesse un lock che la callback puo' attendere, l'app si bloccherebbe.
- `op.lock` (uno per porta di uscita) e' una foglia: sotto di esso solo
  `port.send()`, mai altri lock. `close()` di un input si chiama senza
  nessun lock (la callback puo' essere in attesa di `op.lock`).
- La callback di input (thread rtmidi) prende solo `op.lock`: un invio
  fallito viene segnato sulla porta e gestito dal thread differito.
Regole per i chiamanti (app.py, daw_recorder.py, test):
- MAI chiamare refresh_ports/set_device/delete_device/select_port/close
  tenendo `_cfg_lock` o un lock che la callback di input puo' prendere
  (es. il lock di Record della DAW): invertirebbe l'ordine sopra.
- Il recorder agganciato con set_recorder (gira nel thread rtmidi) non deve
  chiamare metodi del router che prendono `_cfg_lock` o `_enum_lock`.

Nessun inoltro di SysEx, clock o realtime; nessun invio di Local Control.
"""

import copy
import heapq
import json
import os
import re
import threading
import time

import mido

import drum_kits
import sound_marks
import strings
import strum

# ── Costanti di contratto (sez. 1.1, 3.1, 3.2, 3.4, 3.5, 10) ────────────

# Reverb (91) e Chorus (93) sono mandate per parte, OPZIONALI: una parte che non le ha non le invia (nessun
# cambio per i progetti, le scene e le tastiere esistenti) finche' non si toccano; le altre sono obbligatorie.
REQUIRED_CC_KEYS = ('7', '10', '71', '72', '73', '74', '75')
# Comandi del router (CC non definiti dal MIDI, facoltativi come 91/93), mai mandati cosi' a FluidSynth:
# 85 sustain delle parti interne (NRPN di FluidSynth sul generatore 37 sustainVolEnv, sustain_nrpn),
# 86/87 strum e sua velocita' per le chitarre del SoundFont (strum.py), 88 corde reali (strings.py),
# 89 tono delle chitarre del SoundFont (NRPN sul generatore 8 initialFilterFc, tone_nrpn).
SUSTAIN_KEY = '85'
TONE_KEY = '89'
# 102-119 forma della pennata e strum "a tempo" (strum.PARAM_KEYS)
# 20 andatura, 21 accordo da chitarra, 90 intensita', 22/23/24 volume, tipo e accordo delle stoppate del Ritmo
# (strum.RHYTHM_KEYS; lo stile e' la 119)
ROUTER_KEYS = (SUSTAIN_KEY, strum.STRUM_KEY, strum.SPEED_KEY, strings.REAL_KEY, TONE_KEY) + strum.PARAM_KEYS + strum.RHYTHM_KEYS
ROUTER_CCS = frozenset(int(k) for k in ROUTER_KEYS)
CC_KEYS = REQUIRED_CC_KEYS + ('91', '93') + ROUTER_KEYS
DEFAULT_CC = {'7': 100, '10': 64, '71': 64, '72': 64, '73': 64, '74': 64, '75': 64}
# Controlli del suono (risonanza, rilascio, attacco, brillantezza, decay): tornano al valore iniziale quando
# cambia il suono di una parte interna. Volume e pan sono del mixer e restano.
SOUND_CC_KEYS = ('71', '72', '73', '74', '75')
CC_NAMES = {7: 'volume', 10: 'pan', 71: 'resonance', 72: 'release',
            73: 'attack', 74: 'cutoff', 75: 'decay', 91: 'reverb', 93: 'chorus', 85: 'sustain', 86: 'strum',
            87: 'strum_speed'}
ALIAS_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,31}$')
DEFAULT_INPUT_ALIAS = 'keyboard-main'
DEFAULT_INPUT_LABEL = 'Tastiera principale'
BOOTSTRAP_KEYWORDS = ('FANTOM', 'SINCO', 'USB')   # usate SOLO dal bootstrap
INTERNAL_CLIENT_PREFIX = 'FLUID Synth'
POLL_INTERVAL_S = 2.0
ACTIVITY_INTERVAL_S = 0.1                          # input_activity max 10 Hz
NOTES_INTERVAL_S = 0.04                            # guitar_notes (dita sul manico) max 25 Hz

# Estensione di tastiera per parte (campo facoltativo `keys`, sez. 3.1): tasti fisici lo..hi, ottava, pedali.
KEYS_DEFAULT = {'lo': 0, 'hi': 127, 'octave': 0, 'pedal': True}
PEDAL_CCS = (64, 66, 67)                           # sustain, sostenuto, una corda
DRUM_ALIAS = 'matdrum'
HELD_MAX = 4                                       # stesso tasto premuto piu' volte senza rilascio: quante se ne ricordano

# Click: destinazione logica interna fissa (sez. 3.5)
CLICK_CHANNEL = 9
CLICK_ACCENT_NOTE = 76
CLICK_NOTE = 77
CLICK_VELOCITY = 100
CLICK_WEAK_VELOCITY = 60                          # pulsazioni dentro un gruppo (6/8: 2, 3, 5, 6)

STATUS_LABELS = {'available': 'disponibile', 'missing': 'assente',
                 'ambiguous': 'ambigua', 'unbound': 'non associato',
                 'offline': 'errore'}

# Solo messaggi di canale: tutto il resto (sysex, clock, start/stop,
# active sensing, song position...) non viene ne' inoltrato ne' registrato.
_CHANNEL_TYPES = frozenset(('note_on', 'note_off', 'polytouch', 'control_change',
                            'program_change', 'aftertouch', 'pitchwheel'))

_ALSA_SUFFIX_RE = re.compile(r'\s\d+:\d+$')
_PID_RE = re.compile(r'\s?\(\d+(:\d+)?\)')


class RouterError(Exception):
    """Errore con codice di contratto (sez. 2.3), tradotto da app.py nella busta."""

    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details if details is not None else {}


# ── Funzioni pure: nomi porta e registro (sez. 3.4) ─────────────────────

def normalize_port_name(name):
    """Descrittore persistibile da un nome runtime mido/rtmidi.

    1) toglie il suffisso ALSA `client:porta` numerico; 2) toglie i PID tra
    parentesi; 3) divide al primo ':' in client/porta. Unica funzione di
    normalizzazione del progetto (contratto 3.4).
    """
    s = _ALSA_SUFFIX_RE.sub('', str(name))
    s = _PID_RE.sub('', s)
    if ':' in s:
        client, port = s.split(':', 1)
        return {'client': client.strip(), 'port': port.strip()}
    return {'client': s.strip(), 'port': ''}


def _desc_key(desc):
    return (desc['client'], desc['port']) if desc else None


def port_exclusion(desc, direction):
    """Motivo per cui una porta non e' proposta normalmente (o None)."""
    client = desc['client']
    if client == 'System':
        return 'system'
    if client.upper().startswith('MIDI THROUGH'):
        return 'through'
    if client.startswith('RtMidi'):
        return 'own'
    if direction == 'input' and client.startswith(INTERNAL_CLIENT_PREFIX):
        return 'internal'
    return None


def is_internal_descriptor(desc):
    return bool(desc) and desc['client'].startswith(INTERNAL_CLIENT_PREFIX)


def bootstrap_registry(input_names):
    """Registro iniziale (solo se midi_devices.json non esiste).

    `keyboard-main` riceve il descrittore della porta che la vecchia selezione
    per parole chiave avrebbe scelto, SOLO se il candidato e' unico per la
    parola chiave vincente; altrimenti input null (stato `unbound`).
    """
    chosen = None
    for kw in BOOTSTRAP_KEYWORDS:
        cands = [n for n in input_names
                 if kw in str(n).upper()
                 and port_exclusion(normalize_port_name(n), 'input') is None]
        if cands:
            if len(cands) == 1:
                chosen = normalize_port_name(cands[0])
            break
    return {'schema_version': 1, 'devices': [{
        'alias': DEFAULT_INPUT_ALIAS, 'label': DEFAULT_INPUT_LABEL,
        'input': chosen, 'output': None, 'controls': None}]}


def _validate_descriptor(d, path):
    if d is None:
        return
    if not isinstance(d, dict) or set(d) != {'client', 'port'} \
            or not isinstance(d['client'], str) or not isinstance(d['port'], str) \
            or not d['client'] or len(d['client']) > 128 or len(d['port']) > 128:
        raise RouterError('VALIDATION_FAILED', 'Descrittore porta non valido',
                          {'path': path, 'reason': '{client, port} stringhe attese'})


def _validate_controls(c, path):
    if c is None:
        return
    if not isinstance(c, list) or any(k not in CC_KEYS for k in c):
        raise RouterError('VALIDATION_FAILED', 'Controlli non validi',
                          {'path': path, 'reason': 'lista di chiavi CC di sez. 3.1 o null'})


def validate_registry(doc):
    """Valida il documento midi_devices.json (schema docs/schemas/midi_devices.json)."""
    if not isinstance(doc, dict) or set(doc) != {'schema_version', 'devices'}:
        raise RouterError('VALIDATION_FAILED', 'Registro dispositivi non valido',
                          {'path': '', 'reason': 'chiavi schema_version/devices attese'})
    if doc['schema_version'] != 1:
        raise RouterError('UNSUPPORTED_VERSION', 'Versione registro non supportata',
                          {'found': doc['schema_version'], 'supported': 1})
    if not isinstance(doc['devices'], list):
        raise RouterError('VALIDATION_FAILED', 'Registro dispositivi non valido',
                          {'path': 'devices', 'reason': 'array atteso'})
    seen = set()
    for i, d in enumerate(doc['devices']):
        p = f'devices[{i}]'
        if not isinstance(d, dict) or set(d) != {'alias', 'label', 'input', 'output', 'controls'}:
            raise RouterError('VALIDATION_FAILED', 'Dispositivo non valido',
                              {'path': p, 'reason': 'chiavi alias/label/input/output/controls attese'})
        if not isinstance(d['alias'], str) or not ALIAS_RE.match(d['alias']) or d['alias'] in seen:
            raise RouterError('VALIDATION_FAILED', 'Alias non valido o duplicato',
                              {'path': p + '.alias', 'reason': 'alias unico, regex 1.1'})
        seen.add(d['alias'])
        if not isinstance(d['label'], str) or not 1 <= len(d['label']) <= 64:
            raise RouterError('VALIDATION_FAILED', 'Etichetta non valida',
                              {'path': p + '.label', 'reason': 'stringa 1..64'})
        _validate_descriptor(d['input'], p + '.input')
        _validate_descriptor(d['output'], p + '.output')
        _validate_controls(d['controls'], p + '.controls')
    return doc


def atomic_write_json(path, obj):
    """Scrittura atomica (contratto 5.5): temporaneo unico nella stessa
    cartella, fsync, os.replace. Il file precedente resta intatto su errore.
    NOTA per ui-persistence: da consolidare in project_store.atomic_write_json.
    """
    d = os.path.dirname(os.path.abspath(path))
    tmp = os.path.join(d, f'.{os.path.basename(path)}.{os.getpid()}.{threading.get_ident()}.tmp')
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(obj, f, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        if hasattr(os, 'O_DIRECTORY'):          # fsync della directory solo su POSIX
            try:
                fd = os.open(d, os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError:
                pass
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def load_registry_file(path):
    """Legge midi_devices.json. Ritorna il documento valido o None se assente.
    File corrotto/non valido: rinominato `.corrupt_<ts>` (come get_last_state)
    e None, cosi' il bootstrap riparte senza perdere il file originale."""
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return validate_registry(json.load(f))
    except Exception as e:
        try:
            bad = f'{path}.corrupt_{int(time.time())}'
            os.rename(path, bad)
            print(f'[Router] Registro dispositivi non valido ({e}): spostato in {bad}')
        except OSError as e2:
            print(f'[Router] Registro dispositivi non valido e non rinominabile: {e2}')
        return None


# ── Funzioni pure: parti (sez. 3.1-3.3, 3.6) ───────────────────────────

def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _vfail(path, reason):
    raise RouterError('VALIDATION_FAILED', f'Parte non valida: {path} ({reason})',
                      {'path': path, 'reason': reason})


def _vjoin(path, key):
    return f'{path}.{key}' if path else str(key)


def _vkeys(obj, path, required, optional=()):
    if not isinstance(obj, dict):
        _vfail(path or '.', 'oggetto atteso')
    for k in required:
        if k not in obj:
            _vfail(_vjoin(path, k), 'campo obbligatorio mancante')
    for k in obj:
        if k not in required and k not in optional:
            _vfail(_vjoin(path, k), 'campo non previsto')


def _vint(v, lo, hi, path, nullable=False):
    if v is None and nullable:
        return
    if not _is_int(v) or not lo <= v <= hi:
        _vfail(path, f'intero {lo}..{hi}' + (' o null' if nullable else '') + ' atteso')


def validate_part(p, index=None):
    """Valida una parte secondo sez. 3.1 (stesso esito di tests/contract_reference.py)."""
    _vkeys(p, '', ('part_id', 'input', 'destination', 'monitor', 'sound', 'cc'), ('keys',))
    _vint(p['part_id'], 0, 15, 'part_id')
    if index is not None and p['part_id'] != index:
        _vfail('part_id', "deve essere uguale all'indice")
    _vkeys(p['input'], 'input', ('device_alias', 'channel'))
    a = p['input']['device_alias']
    if a is not None and (not isinstance(a, str) or not ALIAS_RE.match(a)):
        _vfail('input.device_alias', 'alias non valido')
    _vint(p['input']['channel'], 0, 15, 'input.channel', nullable=True)
    d = p['destination']
    _vkeys(d, 'destination', ('kind', 'device_alias', 'channel'))
    if d['kind'] not in ('internal', 'external'):
        _vfail('destination.kind', 'internal o external atteso')
    if d['kind'] == 'internal' and d['device_alias'] is not None:
        _vfail('destination.device_alias', 'null per destinazione interna')
    if d['kind'] == 'external' and (not isinstance(d['device_alias'], str)
                                    or not ALIAS_RE.match(d['device_alias'])):
        _vfail('destination.device_alias', 'alias obbligatorio per destinazione esterna')
    _vint(d['channel'], 0, 15, 'destination.channel')
    if not isinstance(p['monitor'], bool):
        _vfail('monitor', 'bool atteso')
    s = p['sound']
    if d['kind'] == 'internal':
        _vkeys(s, 'sound', ('bank', 'program', 'name'))
        _vint(s['bank'], 0, 16383, 'sound.bank')
        _vint(s['program'], 0, 127, 'sound.program')
    else:
        _vkeys(s, 'sound', ('bank_msb', 'bank_lsb', 'program', 'name'))
        for k in ('bank_msb', 'bank_lsb', 'program'):
            _vint(s[k], 0, 127, 'sound.' + k, nullable=True)
    if s['name'] is not None and (not isinstance(s['name'], str) or len(s['name']) > 64):
        _vfail('sound.name', 'stringa 0..64 caratteri attesa')
    cc = p['cc']
    if not isinstance(cc, dict):
        _vfail('cc', 'oggetto atteso')
    for k, v in cc.items():
        if k not in CC_KEYS:
            _vfail('cc.' + str(k), 'CC non previsto')
        _vint(v, 0, 127, 'cc.' + k)
    if d['kind'] == 'internal':
        for k in REQUIRED_CC_KEYS:
            if k not in cc:
                _vfail('cc.' + k, 'obbligatorio per parte interna')
    if 'keys' in p:
        k = p['keys']
        _vkeys(k, 'keys', ('lo', 'hi', 'octave'), ('pedal',))
        _vint(k['lo'], 0, 127, 'keys.lo')
        _vint(k['hi'], 0, 127, 'keys.hi')
        if k['lo'] > k['hi']:
            _vfail('keys.hi', 'deve essere >= lo')
        _vint(k['octave'], -4, 4, 'keys.octave')
        if not isinstance(k.get('pedal', True), bool):
            _vfail('keys.pedal', 'bool atteso')
    return p


def is_drum_part(part):
    """La parte suona una batteria: canale 10 o banco 128 di FluidSynth, o Matdrum. L'ottava cambierebbe i pezzi."""
    d = part['destination']
    if d['kind'] == 'internal':
        return d['channel'] == drum_kits.DRUM_CHANNEL or part['sound'].get('bank') == DRUM_BANK
    return d['device_alias'] == DRUM_ALIAS


def pedal_on(part):
    return part.get('keys', KEYS_DEFAULT).get('pedal', True)


def key_filter(part):
    """(nota minima, massima, semitoni) dei tasti che suonano la parte; None = tutta la tastiera com'e'."""
    k = part.get('keys')
    if k is None:
        return None
    f = (k['lo'], k['hi'], 0 if is_drum_part(part) else k['octave'] * 12)
    return None if f == (0, 127, 0) else f


def note_table(match, mon, filters):
    """Tasto fisico -> ((semitoni, parti da suonare, parti che ricevono), ...), un gruppo per nota risultante.
    `match`/`mon` = parti del canale d'ingresso (tutte / col monitor), `filters[t]` = key_filter della parte."""
    if all(filters[t] is None for t in match):
        return (((0, mon, match),),) * 128
    rows, seen = [], {}
    for n in range(128):
        groups = {}
        for t in match:
            lo, hi, shift = filters[t] or (0, 127, 0)
            if lo <= n <= hi and 0 <= n + shift <= 127:
                groups.setdefault(shift, []).append(t)
        row = tuple((shift, tuple(t for t in ts if t in mon), tuple(ts)) for shift, ts in groups.items())
        rows.append(seen.setdefault(row, row))
    return tuple(rows)


def default_internal_sound(channel):
    return {'bank': 128 if channel == 9 else 0, 'program': 0, 'name': None}


def default_external_sound():
    return {'bank_msb': None, 'bank_lsb': None, 'program': None, 'name': None}


def sustain_nrpn(value):
    """Sustain di una parte interna (0..127) -> [(CC, valore)]: NRPN di FluidSynth (CC99=120, CC98=37) che sposta il
    generatore sustainVolEnv (centibel di attenuazione). 0 = come il SoundFont (le chitarre si spengono fino al
    silenzio), 1..127 = la nota resta a un livello da -40 dB a 0 dB (misure con FluidSynth su MatSynth_Eq.sf2: offset
    minori di ~-1000 cB non si sentono, perche' il SoundFont parte gia' dall'attenuazione massima)."""
    off = 0 if value <= 0 else -1440 + int(400 * (1 - value / 127.0) + 0.5)
    data = 8192 + off
    return [(99, 120), (98, 37), (38, data & 0x7F), (6, data >> 7)]   # LSB prima: FluidSynth lo legge al CC6


def tone_nrpn(value):
    """Tono di una parte interna (0..127, 64 = come il campione) -> [(CC, valore)]: NRPN di FluidSynth (CC99=120,
    CC98=8) che sposta il generatore initialFilterFc (cent, +-3600: da cupo a squillante). Il Cutoff (CC74) resta il
    controllo di FluidSynth sullo stesso filtro; il tono ha la sua escursione e non si perde cambiando preset."""
    cents = int(round((value - 64) / 64.0 * 3600))
    data = max(0, min(16383, 8192 + cents // 2))      # scala NRPN del generatore: 2 cent per passo
    return [(99, 120), (98, 8), (38, data & 0x7F), (6, data >> 7)]


NRPN_KEYS = {SUSTAIN_KEY: sustain_nrpn, TONE_KEY: tone_nrpn}


def default_part(n):
    """Parte di default (sez. 3.2): input canale N -> FluidSynth canale N."""
    return {'part_id': n,
            'input': {'device_alias': DEFAULT_INPUT_ALIAS, 'channel': n},
            'destination': {'kind': 'internal', 'device_alias': None, 'channel': n},
            'monitor': True,
            'sound': default_internal_sound(n),
            'cc': dict(DEFAULT_CC)}


def default_parts():
    return [default_part(n) for n in range(16)]


_LEGACY_CC_FIELDS = (('volume', '7'), ('pan', '10'), ('resonance', '71'), ('release', '72'),
                     ('attack', '73'), ('cutoff', '74'), ('decay', '75'))


def part_from_legacy_channel(n, ch_data):
    """Parte interna da una voce legacy `channels[n]` (mappa di sez. 4.3).
    Campi assenti o non validi = default (lo stato non deve impedire l'avvio)."""
    p = default_part(n)
    if not isinstance(ch_data, dict):
        return p
    for key, lo, hi in (('bank', 0, 16383), ('program', 0, 127)):
        v = ch_data.get(key)
        if _is_int(v) and lo <= v <= hi:
            p['sound'][key] = v
    name = ch_data.get('instrument_name')
    if isinstance(name, str) and name and name != 'Not Set':
        p['sound']['name'] = name[:64]
    for field, key in _LEGACY_CC_FIELDS:
        v = ch_data.get(field)
        if _is_int(v) and 0 <= v <= 127:
            p['cc'][key] = v
    return p


def parts_from_state(state):
    """Parti correnti da last_state.json (sez. 3.3): `parts` se valida,
    altrimenti costruite da `channels` (default per i campi assenti)."""
    raw = state.get('parts') if isinstance(state, dict) else None
    if isinstance(raw, list) and len(raw) == 16:
        try:
            for i, p in enumerate(raw):
                validate_part(p, i)
            return copy.deepcopy(raw), 'parts'
        except RouterError as e:
            print(f"[Router] 'parts' in stato non valida ({e.message}): ricostruite da channels")
    channels = state.get('channels', {}) if isinstance(state, dict) else {}
    if not isinstance(channels, dict):
        channels = {}
    parts = []
    for n in range(16):
        ch_data = channels.get(str(n))
        parts.append(part_from_legacy_channel(n, ch_data) if ch_data is not None else default_part(n))
    return parts, 'channels'


def reset_sound_controls(current, new, patch):
    """PATCH che cambia il suono di una parte interna senza dire nulla dei CC: i controlli del suono
    (SOUND_CC_KEYS) tornano ai valori iniziali, cosi' il nuovo strumento non eredita attacco, rilascio,
    filtro... regolati per il precedente. Se la PATCH porta anche `cc` (richiamo scena, progetto)
    valgono quelli. Modifica `new` e ritorna le chiavi azzerate."""
    if not isinstance(patch, dict) or 'sound' not in patch or 'cc' in patch:
        return []
    if new['destination']['kind'] != 'internal' or current['destination']['kind'] != 'internal':
        return []
    s0, s1 = current['sound'], new['sound']
    if (s0.get('bank'), s0.get('program')) == (s1.get('bank'), s1.get('program')):
        return []
    changed = [k for k in SOUND_CC_KEYS if new['cc'].get(k) != DEFAULT_CC[k]]
    for k in SOUND_CC_KEYS:
        new['cc'][k] = DEFAULT_CC[k]
    for k, d in ((SUSTAIN_KEY, 0), (TONE_KEY, 64)):   # sustain e tono sono del suono; strum e corde reali restano (valgono per tutte le chitarre)
        if new['cc'].get(k, d) != d:
            new['cc'][k] = d
            changed.append(k)
    return changed


def input_sound(sound, bank, program):
    """Suono di una parte esterna dopo un Program Change arrivato dalla tastiera: Bank Select latched
    (MSB, LSB; None = non arrivato, resta quello della parte), programma nuovo, nome da rileggere."""
    out = dict(sound)
    if bank[0] is not None:
        out['bank_msb'] = bank[0]
    if bank[1] is not None:
        out['bank_lsb'] = bank[1]
    out['program'] = program
    out['name'] = None
    return out


# ── Banchi del SoundFont (parti interne) ────────────────────────────────

DRUM_BANK = 128
_INST_LINE_RE = re.compile(r'^\s*(?:>\s*)?(\d+)\s*-\s*(\d+)\s+(.+?)\s*$')


def parse_inst_output(text):
    """Uscita del comando console `inst <id>` ("000-005 Nome" per riga) -> {(bank, program): nome}."""
    out = {}
    for line in (text or '').splitlines():
        m = _INST_LINE_RE.match(line)
        if m:
            bank, prog = int(m.group(1)), int(m.group(2))
            if 0 <= bank <= 16383 and 0 <= prog <= 127:
                out.setdefault((bank, prog), m.group(3))
    return out


def resolve_preset(bank, program, presets, channel):
    """Conserva i preset esistenti, anche nei banchi non GM; ripiego solo se assenti."""
    if not presets or (bank, program) in presets:
        return bank, program
    tries = ((DRUM_BANK, program), (DRUM_BANK, 0)) if channel == 9 else ((0, program), (0, 0))
    for k in tries:
        if k in presets:
            return k
    return bank, program


def parse_channel_sounds(text):
    """`channels -verbose`: legge il preset effettivo, senza indovinare lo stile Bank Select."""
    out = {}
    for line in (text or '').splitlines():
        m = re.match(r'^\s*(?:>\s*)?chan (\d+), sfont \d+, bank (\d+), preset (\d+), (.+?)\s*$', line)
        if m:
            ch, bank, program = map(int, m.group(1, 2, 3))
            if 0 <= ch <= 15 and 0 <= bank <= 16383 and 0 <= program <= 127:
                out[ch] = {'bank': bank, 'program': program, 'name': m.group(4)[:64]}
    return out


def legacy_channel_entry(part):
    """Voce legacy `channels[part_id]` per una parte interna (sez. 3.3)."""
    entry = {'bank': part['sound']['bank'], 'program': part['sound']['program']}
    for field, key in _LEGACY_CC_FIELDS:
        entry[field] = part['cc'][key]
    return entry


def merge_part_patch(current, patch):
    """Applica un PATCH (sez. 8.2) a una parte e ritorna la nuova parte validata.

    input/destination/sound sostituiscono il sotto-oggetto, cc fonde le chiavi;
    cambio di `kind` con le regole di default di sez. 3.2. `keys` fonde i campi; tornata al predefinito sparisce.
    """
    if not isinstance(patch, dict):
        raise RouterError('BAD_REQUEST', 'Corpo JSON oggetto atteso', {'field': ''})
    for k in patch:
        if k not in ('input', 'destination', 'monitor', 'sound', 'cc', 'keys'):
            raise RouterError('BAD_REQUEST', f'Campo non modificabile: {k}', {'field': k})
    new = copy.deepcopy(current)
    cc_base = new['cc']
    if 'input' in patch:
        new['input'] = copy.deepcopy(patch['input'])
    if 'destination' in patch:
        dest = copy.deepcopy(patch['destination'])
        new['destination'] = dest
        old_kind = current['destination']['kind']
        new_kind = dest.get('kind') if isinstance(dest, dict) else None
        if new_kind != old_kind and new_kind in ('internal', 'external'):
            if new_kind == 'external':
                new['sound'] = default_external_sound()
                cc_base = {}
                if 'monitor' not in patch:
                    new['monitor'] = False      # esterno: monitor inizialmente spento
            else:
                ch = dest.get('channel')
                new['sound'] = default_internal_sound(ch if _is_int(ch) else -1)
                cc_base = dict(DEFAULT_CC)
            new['cc'] = cc_base
    if 'monitor' in patch:
        new['monitor'] = patch['monitor']
    if 'sound' in patch:
        new['sound'] = copy.deepcopy(patch['sound'])
    if 'cc' in patch:
        if not isinstance(patch['cc'], dict):
            _vfail('cc', 'oggetto atteso')
        merged = dict(cc_base)
        merged.update(patch['cc'])
        new['cc'] = merged
    if 'keys' in patch:
        if not isinstance(patch['keys'], dict):
            _vfail('keys', 'oggetto atteso')
        new['keys'] = {**KEYS_DEFAULT, **current.get('keys', {}), **patch['keys']}
    validate_part(new, current['part_id'])
    if new.get('keys') == KEYS_DEFAULT:
        del new['keys']
    return new


def compute_conflicts(parts, active=None):
    """Conflitti di sez. 3.6 (avvisi: il backend non li risolve). `active` = id delle tracce in uso: le altre
    sono inerti (niente suono, monitor o registrazione) e non confliggono; None = tutte."""
    out = []
    by_dest = {}
    live = [p for p in parts if active is None or p['part_id'] in active]
    for p in live:
        d = p['destination']
        by_dest.setdefault((d['kind'], d['device_alias'], d['channel']), []).append(p['part_id'])
    for (kind, alias, ch), ids in sorted(by_dest.items(), key=lambda kv: kv[1][0]):
        if len(ids) > 1:
            out.append({'type': 'shared_destination', 'parts': ids,
                        'destination': {'kind': kind, 'device_alias': alias, 'channel': ch}})
    groups = {}                  # (alias, parti) -> canali MIDI condivisi
    for alias in sorted({p['input']['device_alias'] for p in live
                         if p['input']['device_alias'] is not None}):
        members = [p for p in live if p['input']['device_alias'] == alias]
        for ch in range(16):
            ids = tuple(p['part_id'] for p in members
                        if p['input']['channel'] is None or p['input']['channel'] == ch)
            if len(ids) > 1:
                groups.setdefault((alias, ids), []).append(ch)
    for (alias, ids), chans in groups.items():
        out.append({'type': 'shared_input', 'parts': list(ids),
                    'input': {'device_alias': alias, 'channels': chans}})
        mon = [i for i in ids if parts[i]['monitor']]
        by_d = {}
        for i in mon:
            d = parts[i]['destination']
            by_d.setdefault((d['kind'], d['device_alias'], d['channel']), []).append(i)
        for (kind, dal, dch), dup in by_d.items():
            if len(dup) > 1:
                out.append({'type': 'double_monitor', 'parts': dup,
                            'destination': {'kind': kind, 'device_alias': dal, 'channel': dch}})
    return out


def new_track_part(parts, active, new_id, own_synths=()):
    """Parte di una traccia appena aggiunta: ingresso e destinazione come l'ultima traccia attiva (stesso
    dispositivo, stesso tipo), canali MIDI incrementali = i primi liberi tra le tracce attive con lo stesso
    dispositivo. Suono e controlli di partenza del nuovo strumento (la batteria sul canale 10).
    `own_synths` = alias degli strumenti che stanno nel Pi (organo, Mug-73): sono uno solo e si scelgono apposta,
    quindi non si ereditano; la traccia nuova suona col Pi."""
    others = [p for p in parts if p['part_id'] in active and p['part_id'] != new_id]
    new = copy.deepcopy(parts[new_id])
    new.pop('keys', None)                    # l'estensione era della traccia che stava in questo posto
    if not others:
        return new
    last = max(others, key=lambda p: p['part_id'])
    alias = last['input']['device_alias']
    used_in = {p['input']['channel'] for p in others
               if p['input']['device_alias'] == alias and p['input']['channel'] is not None}
    d, monitor = last['destination'], bool(last['monitor'])
    redirected = d['kind'] == 'external' and d['device_alias'] in own_synths
    if redirected:
        d, monitor = {'kind': 'internal', 'device_alias': None}, True
    used_out = {p['destination']['channel'] for p in others
                if p['destination']['kind'] == d['kind'] and p['destination']['device_alias'] == d['device_alias']}
    in_ch = next((c for c in range(16) if c not in used_in), 0)
    out_ch = next((c for c in range(16) if c not in used_out), 0)
    if redirected and new_id not in used_out:
        out_ch = new_id                      # il canale FluidSynth della traccia, se libero
    new['input'] = {'device_alias': alias, 'channel': in_ch}
    new['destination'] = {'kind': d['kind'], 'device_alias': d['device_alias'], 'channel': out_ch}
    new['monitor'] = monitor
    if d['kind'] == 'internal':
        new['sound'], new['cc'] = default_internal_sound(out_ch), dict(DEFAULT_CC)
    else:
        new['sound'], new['cc'] = default_external_sound(), {}
    validate_part(new, new_id)
    return new


def external_sound_messages(part, include_sound=True, cc_keys=None):
    """[(etichetta, mido.Message)] per una parte esterna: CC0, CC32, PC, poi CC
    presenti, sempre sul canale di destinazione (sez. 4.5 punto 3)."""
    ch = part['destination']['channel']
    s = part['sound']
    msgs = []
    if include_sound:
        if s.get('bank_msb') is not None:
            msgs.append(('bank_msb', mido.Message('control_change', channel=ch, control=0, value=s['bank_msb'])))
        if s.get('bank_lsb') is not None:
            msgs.append(('bank_lsb', mido.Message('control_change', channel=ch, control=32, value=s['bank_lsb'])))
        if s.get('program') is not None:
            msgs.append(('program', mido.Message('program_change', channel=ch, program=s['program'])))
    for k in (CC_KEYS if cc_keys is None else [k for k in CC_KEYS if k in cc_keys]):
        if k in part['cc'] and k not in ROUTER_KEYS:
            msgs.append(('cc' + k, mido.Message('control_change', channel=ch, control=int(k),
                                                value=part['cc'][k])))
    return msgs


def internal_console_commands(part, sf_id, include_sound=True, cc_keys=None, drum_sf=None):
    """[(etichetta, comando console)] per una parte interna. Via unica scelta
    (D20): bank/program/CC interni passano dalla console 9800 come oggi
    (`select` usa il numero di bank FluidSynth, non esprimibile con CC0/CC32).
    `drum_sf`: ID del kit di batteria caricato (drum_kits), che sul canale 10 vince sul suono della parte."""
    ch = part['destination']['channel']
    cmds = []
    if include_sound:
        cmds.append(('program', drum_kits.select_command(ch, sf_id, part['sound']['bank'],
                                                         part['sound']['program'], drum_sf)))
    for k in (CC_KEYS if cc_keys is None else [k for k in CC_KEYS if k in cc_keys]):
        if k not in part['cc']:
            continue
        if k in NRPN_KEYS:
            cmds.extend(('cc' + k, f'cc {ch} {c} {v}') for c, v in NRPN_KEYS[k](part['cc'][k]))
        elif k not in ROUTER_KEYS:      # strum: lo fa il router, FluidSynth non lo vede
            cmds.append(('cc' + k, f"cc {ch} {k} {part['cc'][k]}"))
    return cmds


def parse_aconnect_list(text):
    """Connessioni da `aconnect -l` (sola lettura): [(client_sorgente, client_destinazione)].
    Formato ALSA da verificare su hardware."""
    clients = {}
    conns = []
    cur = None
    for line in text.splitlines():
        m = re.match(r"^client (\d+): '([^']*)'", line)
        if m:
            cur = int(m.group(1))
            clients[cur] = m.group(2)
            continue
        m = re.match(r'^\s+Connecting To:\s*(.+)$', line)
        if m and cur is not None:
            for part in m.group(1).split(','):
                mm = re.match(r'\s*(\d+):\d+', part)
                if mm:
                    conns.append((cur, int(mm.group(1))))
    return [(clients.get(a, str(a)), clients.get(b, str(b))) for a, b in conns]


def direct_alsa_to_fluid(text, input_clients):
    """Client di input (descrittori) gia' collegati via ALSA a FluidSynth."""
    found = []
    for src, dst in parse_aconnect_list(text):
        src_n = normalize_port_name(src)['client']
        if dst.startswith(INTERNAL_CLIENT_PREFIX) and src_n in input_clients and src_n not in found:
            found.append(src_n)
    return found


# ── Backend porte (sostituibile nei test) ──────────────────────────────

class MidoBackend:
    """Accesso alle porte tramite il modulo mido, risolto a ogni chiamata
    (cosi' tests/helpers.make_daw puo' intercettare le quattro funzioni)."""

    def get_input_names(self):
        return mido.get_input_names()

    def get_output_names(self):
        return mido.get_output_names()

    def open_input(self, name, callback):
        return mido.open_input(name, callback=callback)

    def open_output(self, name):
        return mido.open_output(name)


# ── Stato runtime delle porte ──────────────────────────────────────────

class _OutPort:
    """Porta di uscita aperta, condivisa da tutte le parti che la usano.
    Contatori note/sustain preallocati: tracciamento senza allocazioni.

    Due serie di contatori (M3): "trasporto" (playback, preview, click) e
    "live" (monitor dall'ingresso). Stop/loop/Play rilasciano solo i primi,
    cosi' non tagliano le note che l'utente sta tenendo ne' il suo pedale."""
    __slots__ = ('name', 'desc', 'port', 'lock', 'notes', 'touched', 'sustain',
                 'live_notes', 'live_touched', 'live_sustain', 'failed')

    def __init__(self, name, desc, port):
        self.name = name
        self.desc = desc
        self.port = port
        self.lock = threading.Lock()          # serializza gli invii su questa porta
        self.notes = bytearray(16 * 128)      # note-on attivi per (canale, nota)
        self.touched = bytearray(16)          # canali su cui MatSynth ha suonato
        self.sustain = bytearray(16)          # CC64 >= 64 inviato e non rilasciato
        self.live_notes = bytearray(16 * 128)  # idem, solo eventi del monitor live
        self.live_touched = bytearray(16)
        self.live_sustain = bytearray(16)
        self.failed = False                   # invio fallito: niente altri invii finche' non riaperta


class _InPort:
    __slots__ = ('name', 'desc', 'port', 'aliases', 'match', 'mon', 'closed',
                 'notes', 'held', 'pedal', 'ped', 'ped_wait')

    def __init__(self, name, desc):
        self.name = name
        self.desc = desc
        self.port = None
        self.aliases = set()
        self.match = ((),) * 16      # canale -> parti il cui input corrisponde
        self.mon = ((),) * 16        # canale -> parti con monitor efficace (solo managed)
        self.notes = (note_table((), (), ()),) * 16    # canale -> tasto -> gruppi di parti (note_table)
        self.held = [None] * 2048    # canale << 7 | tasto -> riga di `notes` usata dal note-on (lista se premuto piu' volte)
        self.pedal = (self.match, self.mon)     # (match, mon) senza le parti col pedale spento: un solo assegnamento
        self.ped = bytearray(48)     # canale * 3 + pedale -> ultimo valore arrivato
        self.ped_wait = set()        # (parte, canale, pedale) riaccesi a pedale premuto: si aspetta la pressione dopo
        self.closed = False


class _Deferred:
    """Unico thread ausiliario, avviato al primo uso: esegue funzioni a una
    scadenza (note-off della preview, coalescenza degli eventi). Dorme su
    Condition: nessun risveglio periodico."""

    def __init__(self):
        self._cv = threading.Condition()
        self._heap = []
        self._seq = 0
        self._keys = set()
        self._thread = None

    def call_later(self, delay, fn, key=None):
        with self._cv:
            if key is not None:
                if key in self._keys:
                    return False
                self._keys.add(key)
            self._seq += 1
            heapq.heappush(self._heap, (time.monotonic() + delay, self._seq, fn, key))
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name='midi-deferred', daemon=True)
                self._thread.start()
            self._cv.notify()
        return True

    def _run(self):
        while True:
            with self._cv:
                while not self._heap:
                    self._cv.wait()
                due = self._heap[0][0]
                now = time.monotonic()
                if due > now:
                    self._cv.wait(due - now)
                    continue
                _, _, fn, key = heapq.heappop(self._heap)
                if key is not None:
                    self._keys.discard(key)
            try:
                fn()
            except Exception as e:
                print(f'[Router] Errore funzione differita: {e}')


# ── Router ─────────────────────────────────────────────────────────────

class MidiRouter:
    """Registro porte + risoluzione destinazioni + invio serializzato.

    Costruito senza argomenti e' il router "in memoria" della DAW autonoma
    (registro bootstrap in RAM, parti di default, legacy, nessun disco,
    nessun thread di polling).
    """

    _pc_handler = None          # cambi di suono dei motori a preset (set_preset_pc_handler)

    def __init__(self, backend=None, parts=None, registry=None,
                 devices_file=None, emit=None, console=None, sf_id=None, drum_sf_id=None, internal_sounds=None, drum_rr=None):
        self.backend = backend or MidoBackend()
        self.devices_file = devices_file
        self._emit_fn = emit
        self._console = console            # callable(cmd) -> str ("" = errore socket)
        self._sf_id = sf_id                # callable() -> id SoundFont attivo
        self._drum_sf_id = drum_sf_id      # callable() -> id del kit di batteria caricato o None
        self._drum_rr = drum_rr            # callable() -> giri round-robin del kit caricato (drum_kits.rr_pools) o None
        self._rr = None                    # drum_kits.RoundRobin dei giri correnti
        self._internal_sounds = internal_sounds  # lettura differita dei preset effettivi per canale
        self._sound_revision = [0] * 16
        self._internal_pending = {}
        self._internal_reading = False
        self._enum_lock = threading.Lock()   # ordine: _enum_lock -> _cfg_lock -> op.lock
        self._cfg_lock = threading.RLock()
        self._parts = copy.deepcopy(parts) if parts is not None else default_parts()
        for i, p in enumerate(self._parts):
            validate_part(p, i)
        self._devices = None
        if registry is not None:
            validate_registry(registry)
            self._devices = {d['alias']: copy.deepcopy(d) for d in registry['devices']}
        self._in_names = []
        self._out_names = []
        self._outs = {}                    # nome runtime -> _OutPort aperta
        self._ins = {}                     # nome runtime -> _InPort aperta
        self._dead_outs = {}               # descrittore -> _OutPort persa (note da ripulire al ritorno)
        self._failed = set()               # (nome, direzione) apertura/invio falliti -> offline
        self._selection = {}               # (alias, direzione) -> nome scelto tra ambigui
        self._status = {}                  # (alias, direzione) -> stato
        self._bound = {}                   # (alias, direzione) -> nome runtime se available
        self._candidates = {}              # (alias, direzione) -> nomi se ambiguous
        self._internal_status = 'missing'
        self._internal_name = None
        self._internal_candidates = []
        # parte -> (_OutPort o None, canale di destinazione): porta e canale
        # pubblicati insieme con UN solo assegnamento (L1), cosi' nessun
        # invio puo' vedere il canale nuovo con la porta vecchia.
        self._routes = tuple((None, ch) for ch in range(16))
        self._bootstrap_unsaved = False    # keyboard-main di bootstrap senza ingresso, non su disco (H1)
        self._recorder = None              # callable(parti, msg, t) della DAW
        self._band_ctl = None              # callable(msg) -> bool: MIDI learn della band (True = messaggio consumato)
        self._band = None                  # callable(msg): la band dal vivo ascolta la tastiera (band_player)
        self._live_gate = None             # udibilita' per parte (mute/solo DAW) applicata anche al monitor (D35)
        self._activity = bytearray(16)
        self._gnotes = []                  # note delle chitarre per il manico: (parte, nota, velocity, istante)
        self._gn_lock = threading.Lock()
        # Controlli girati sulla tastiera (CC del mixer/suono, Bank Select + Program Change delle parti
        # esterne): raccolti dal thread di rtmidi sotto un lock minimo, applicati alle parti a 10 Hz.
        self._in_lock = threading.Lock()
        self._in_cc = {}                    # (parte, 'cc') -> valore
        self._in_bank = {}                  # parte -> [msb, lsb] latched
        self._in_pc = {}                    # parte -> programma
        self._on_input_state = None         # callable(parti cambiate, parti con suono cambiato)
        self._tap_alias, self._tap_fn, self._tap_cc = None, None, {}   # set_input_tap
        self._xf = {}                       # alias -> (fn, per canale): set_input_transform
        # Pedali: un lock solo loro (mai quello di configurazione) mette in fila la pressione che arriva dalla tastiera
        # e lo spegnimento chiesto dall'interfaccia, altrimenti il rilascio potrebbe partire prima della pressione.
        self._ped_lock = threading.RLock()
        self._ped_down = bytearray(16)      # parte -> bit dei PEDAL_CCS arrivati premuti fin li'
        self._keys_fn = None                # callable([[tasto, velocity, parti]]): set_keys_listener
        self._keys_seen = []
        self._shared_cc = {}                # alias -> chiavi CC uniche per lo strumento (set_shared_cc)
        self._deferred = _Deferred()
        self._strum = strum.Strummer(time.monotonic)   # strum delle chitarre (strum.py); set_beat_clock gli da' il brano
        self._ring_ctx = {}          # (t, nota) -> (gate, live) delle corde che risuonano (per lo smorzamento)
        self._audition = {}          # t -> (valore dello stile, note) dell'anteprima dell'editor degli strumming
        self._strings = strings.Strings()              # corde reali delle chitarre del SoundFont (strings.py)
        self._poll_stop = threading.Event()
        self._poll_thread = None
        self._last_signature = None
        self.started = False
        self.last_recovery = []
        self.startup_warnings = []
        self._engine_status = None
        self._rebuild_tables()

    # ── ciclo di vita ──────────────────────────────────────────────────

    def start(self, poll=True, check_alsa=True):
        """Enumera e apre le porte; bootstrap del registro se assente; avvia
        il polling solo se richiesto (app.py). Mai eccezioni verso il chiamante."""
        try:
            names_in, names_out = self._enumerate()
            if self._devices is None:
                doc = bootstrap_registry(names_in or [])
                with self._cfg_lock:
                    self._devices = {d['alias']: d for d in doc['devices']}
                    if doc['devices'][0]['input'] is None:
                        # H1: senza tastiera (o con enumerazione fallita/ambigua) il
                        # registro NON va su disco, altrimenti il bootstrap non si
                        # ripeterebbe piu' e Record resterebbe rifiutato per sempre.
                        # Resta in RAM; il polling lo completa quando compare un
                        # candidato unico, e senza file il prossimo avvio lo rifa'.
                        self._bootstrap_unsaved = True
                if self._bootstrap_unsaved:
                    print('[Router] keyboard-main senza ingresso: registro di bootstrap solo in RAM')
                else:
                    try:
                        self._save_registry()
                    except Exception as e:
                        # Registro valido in RAM anche se il disco fallisce: senza file il
                        # prossimo avvio rifa' il bootstrap; un PUT riprova la scrittura.
                        print(f'[Router] Salvataggio registro bootstrap fallito: {e}')
            self._apply_enumeration(names_in or [], names_out or [], fresh_in=names_in is not None)
            self.started = True
        except Exception as e:
            print(f'[Router] Errore avvio: {e}')
        if check_alsa:
            self._check_direct_alsa()
        if poll and self._poll_thread is None:
            self._poll_thread = threading.Thread(target=self._poll_loop, name='midi-ports-poll', daemon=True)
            self._poll_thread.start()

    def close(self):
        """Chiude tutte le porte. Riutilizzabile: un refresh_ports() successivo
        le riapre (lo fanno i test). Chiusure fuori da _cfg_lock (M5)."""
        self._poll_stop.set()
        with self._enum_lock:
            with self._cfg_lock:
                ins = list(self._ins.values())
                outs = list(self._outs.values())
                for ip in ins:
                    ip.closed = True               # la callback ignora da subito ogni evento
                self._ins.clear()
                self._outs.clear()
                self._dead_outs.clear()            # chiusura voluta: nessun ripristino da fare
                self._rebuild_tables()
            for ip in ins:
                self._close_input_port(ip)
            for op in outs:
                self._close_out_port(op)

    def _poll_loop(self):
        # Solo enumerazione ogni 2 s: nessun I/O MIDI, nessuna emissione se nulla cambia.
        while not self._poll_stop.wait(POLL_INTERVAL_S):
            try:
                self.refresh_ports()
            except Exception as e:
                print(f'[Router] Errore polling porte: {e}')

    def _enumerate(self):
        try:
            names_in = list(self.backend.get_input_names())
        except Exception as e:
            print(f'[Router] Enumerazione input fallita: {e}')
            names_in = None
        try:
            names_out = list(self.backend.get_output_names())
        except Exception as e:
            print(f'[Router] Enumerazione output fallita: {e}')
            names_out = None
        return names_in, names_out

    def refresh_ports(self):
        """Rilegge l'elenco porte e riallinea aperture/stati. Ritorna True se
        lo stato visibile e' cambiato (ed emette `ports_status`)."""
        names_in, names_out = self._enumerate()
        fresh_in = names_in is not None
        if names_in is None:
            names_in = self._in_names       # enumerazione fallita: nessun cambio di stato
        if names_out is None:
            names_out = self._out_names
        return self._apply_enumeration(names_in, names_out, fresh_in=fresh_in)

    def _check_direct_alsa(self):
        """managed: segnala (senza rimuovere) un collegamento ALSA diretto
        tastiera -> FluidSynth rimasto attivo (sez. 10.2)."""
        try:
            import subprocess
            text = subprocess.check_output(['aconnect', '-l'], timeout=3).decode('utf-8', 'replace')
        except Exception as e:
            print(f'[Router] aconnect -l non disponibile: {e}')
            return
        clients = set()
        with self._cfg_lock:
            for d in (self._devices or {}).values():
                if d['input']:
                    clients.add(d['input']['client'])
        found = direct_alsa_to_fluid(text, clients)
        if found:
            self.startup_warnings.append({
                'code': 'MONITOR_HANDLED_BY_ALSA',
                'message': 'Collegamento ALSA diretto verso FluidSynth ancora presente: possibili note doppie',
                'details': {'clients': found}})

    # ── risoluzione porte ──────────────────────────────────────────────

    def _apply_enumeration(self, names_in, names_out, fresh_in=True):
        """Riallinea porte e stati a un'enumerazione. Tre passi (M5):
        1) sotto _cfg_lock: calcolo e distacco delle porte da chiudere, tabelle
           pubblicate senza di esse (nessun nuovo invio verso porte in chiusura);
        2) senza _cfg_lock: chiusure, rilasci, aperture e cleanup di ritorno;
        3) sotto _cfg_lock: pubblicazione delle porte aperte e degli stati.
        Il tutto sotto _enum_lock, cosi' due transizioni non si intrecciano."""
        events = []
        with self._enum_lock:
            if fresh_in:
                self._rebind_bootstrap(names_in)
            plan = self._plan_enumeration(names_in, names_out, events)
            self._port_io(plan, events)
            changed, payload = self._publish_enumeration(plan, names_in, names_out)
        self._emit_events(events)
        if changed and payload is not None:
            self._emit('ports_status', payload)
        return changed

    def _rebind_bootstrap(self, names_in):
        """H1: finche' keyboard-main viene dal bootstrap, e' senza ingresso e
        l'utente non l'ha toccato, ripete la stessa regola del bootstrap
        (candidato UNICO per la parola chiave vincente, mai una scelta fra
        candidati ambigui) e, se trova la porta, la associa e salva."""
        with self._cfg_lock:
            if not self._bootstrap_unsaved:
                return
            dev = (self._devices or {}).get(DEFAULT_INPUT_ALIAS)
            if dev is None or dev['input'] is not None:
                self._bootstrap_unsaved = False     # gia' associato (o rimosso) da altri
                return
            chosen = bootstrap_registry(names_in)['devices'][0]['input']
            if chosen is None:
                return
            new = dict(dev)
            new['input'] = chosen
            devices = dict(self._devices)
            devices[DEFAULT_INPUT_ALIAS] = new
            self._devices = devices
            self._bootstrap_unsaved = False
            print(f"[Router] keyboard-main associato a {chosen['client']}:{chosen['port']} (bootstrap)")
            try:
                # Scrittura file (non I/O MIDI) sotto _cfg_lock come set_device:
                # un solo scrittore alla volta del registro.
                self._save_registry()
            except Exception as e:
                # Resta in RAM; senza file il prossimo avvio rifa' il bootstrap.
                print(f'[Router] Salvataggio registro bootstrap fallito: {e}')

    def _plan_enumeration(self, names_in, names_out, events):
        with self._cfg_lock:
            self._in_names = list(names_in)
            self._out_names = list(names_out)
            dkey_in = {n: _desc_key(normalize_port_name(n)) for n in names_in}
            dkey_out = {n: _desc_key(normalize_port_name(n)) for n in names_out}
            # Scelte tra porte ambigue valide solo finche' la porta scelta esiste.
            for k, n in list(self._selection.items()):
                if n not in (dkey_in if k[1] == 'input' else dkey_out):
                    del self._selection[k]
            for k in list(self._failed):
                if k[0] not in (dkey_in if k[1] == 'input' else dkey_out):
                    self._failed.discard(k)
            status, bound, cands = {}, {}, {}
            for alias, dev in (self._devices or {}).items():
                for direction, dk in (('input', dkey_in), ('output', dkey_out)):
                    key = (alias, direction)
                    desc = dev[direction]
                    if desc is None:
                        status[key] = 'unbound'
                        continue
                    want = _desc_key(desc)
                    matches = [n for n, k in dk.items() if k == want]
                    if not matches:
                        status[key] = 'missing'
                    elif len(matches) > 1 and self._selection.get(key) not in matches:
                        status[key] = 'ambiguous'
                        cands[key] = matches
                    else:
                        name = matches[0] if len(matches) == 1 else self._selection[key]
                        status[key] = 'available'
                        bound[key] = name
            internal = [n for n, k in dkey_out.items() if k[0].startswith(INTERNAL_CLIENT_PREFIX)]
            self._internal_candidates = internal if len(internal) > 1 else []
            if len(internal) == 1:
                internal_name, int_status = internal[0], 'available'
            else:
                internal_name, int_status = None, ('missing' if not internal else 'ambiguous')

            # Uscite volute: interna + uscite degli alias disponibili (una apertura per porta).
            want_out = {}
            if internal_name:
                want_out[internal_name] = dkey_out[internal_name]
            for (alias, direction), name in bound.items():
                if direction == 'output':
                    want_out[name] = dkey_out[name]
            close_out = []                  # (op, porta ancora presente -> rilascio prima)
            for name in list(self._outs):
                if name not in want_out:
                    close_out.append((self._outs.pop(name), name in dkey_out))
            # Ingressi voluti: un lettore per porta, condiviso dagli alias.
            want_in = {}
            for (alias, direction), name in bound.items():
                if direction == 'input':
                    want_in.setdefault(name, set()).add(alias)
            close_in = []
            lost_live = {}                  # id(op) -> (op, canali) da rilasciare (M4)
            for name in list(self._ins):
                if name in want_in:
                    continue
                ip = self._ins.pop(name)
                ip.closed = True            # la callback ignora da subito ogni evento
                close_in.append(ip)
                # M4: i tasti tenuti su questo ingresso non manderanno piu' il note-off.
                for chans in ip.mon:
                    for t in chans:
                        op, ch = self._routes[t]
                        if op is not None:
                            lost_live.setdefault(id(op), (op, set()))[1].add(ch)
                if name not in dkey_in:
                    # Ingresso scollegato mentre era in uso: errore visibile (anche
                    # per un Record in corso). Stato reale = `missing` (tab. 3.5).
                    for alias in sorted(ip.aliases):
                        events.append(('midi_error', {
                            'alias': alias, 'port': name, 'direction': 'input',
                            'status': status.get((alias, 'input'), 'missing'),
                            'message': 'Ingresso MIDI scollegato',
                            'at': time.strftime('%Y-%m-%d %H:%M:%S')}))
            for name, aliases in want_in.items():
                ip = self._ins.get(name)
                if ip is not None:
                    ip.aliases = aliases
            plan = {
                'status': status, 'bound': bound, 'cands': cands,
                'internal_name': internal_name, 'int_status': int_status,
                'close_out': close_out, 'close_in': close_in, 'lost_live': list(lost_live.values()),
                'open_out': [(n, dk) for n, dk in want_out.items() if n not in self._outs],
                'open_in': [(n, dkey_in[n], a) for n, a in want_in.items() if n not in self._ins],
                # Copie per il cleanup di ritorno, calcolato fuori dal lock.
                'dests': [dict(p['destination']) for p in self._parts],
                'devices': {a: d['output'] for a, d in (self._devices or {}).items()},
                'opened_out': {}, 'opened_in': {},
            }
            # Pubblicazione provvisoria: le porte appena distaccate spariscono
            # dalle tabelle; quelle ancora da aprire risultano non disponibili
            # per i pochi ms dell'apertura (nessun evento emesso per questo).
            self._internal_name = internal_name
            self._bound = {k: n for k, n in bound.items()
                           if n in (self._ins if k[1] == 'input' else self._outs)}
            self._status = {k: ('missing' if k in bound and k not in self._bound else v)
                            for k, v in status.items()}
            self._candidates = cands
            self._internal_status = int_status if internal_name is None or internal_name in self._outs \
                else 'missing'
            self._rebuild_tables()
        return plan

    def _port_io(self, plan, events):
        """Tutto l'I/O porte, senza _cfg_lock (solo _enum_lock)."""
        for op, still_present in plan['close_out']:
            if still_present:
                # Porta presente ma non piu' usata: rilascio, poi chiusura.
                self._release_out(op, None, scope='all')
                self._close_out_port(op)
            else:
                # Porta sparita: si tiene SEMPRE il descrittore (L2), cosi' al
                # ritorno parte il cleanup anche senza note tracciate.
                self._close_out_port(op)
                self._dead_outs[_desc_key(op.desc)] = op
        for ip in plan['close_in']:
            self._close_input_port(ip)       # join della callback: nessun lock tenuto
        # Dopo la chiusura (nessuna callback in volo): note e pedale live rilasciati.
        for op, chans in plan['lost_live']:
            self._release_out(op, sorted(chans), scope='live')
        for name, dk in plan['open_out']:
            op = self._open_out(name, dk, plan, events)
            if op is not None:
                plan['opened_out'][name] = op
        for name, dk, aliases in plan['open_in']:
            ip = self._open_input(name, dk, aliases, events, plan['bound'])
            if ip is not None:
                plan['opened_in'][name] = ip

    def _publish_enumeration(self, plan, names_in, names_out):
        with self._cfg_lock:
            self._outs.update(plan['opened_out'])
            self._ins.update(plan['opened_in'])
            status, bound = dict(plan['status']), dict(plan['bound'])
            # Apertura fallita -> offline (mai un'altra porta al suo posto).
            for (alias, direction), name in list(bound.items()):
                if name not in (self._ins if direction == 'input' else self._outs):
                    status[(alias, direction)] = 'offline'
                    del bound[(alias, direction)]
            int_status = plan['int_status']
            if plan['internal_name'] and plan['internal_name'] not in self._outs:
                int_status = 'offline'
            self._status, self._bound, self._candidates = status, bound, plan['cands']
            self._internal_name = plan['internal_name']
            self._internal_status = int_status
            self._rebuild_tables()
            signature = (tuple(names_in), tuple(names_out), tuple(sorted(status.items())), int_status)
            changed = signature != self._last_signature
            self._last_signature = signature
            payload = self._ports_status_payload_locked() if changed else None
        return changed, payload

    def _open_out(self, name, dk, plan, events):
        try:
            port = self.backend.open_output(name)
        except Exception as e:
            if (name, 'output') not in self._failed:
                self._failed.add((name, 'output'))
                events.append(('midi_error', self._error_payload(name, 'output', f'Apertura fallita: {e}', plan['bound'])))
            print(f'[Router] Apertura output {name} fallita: {e}')
            return None
        self._failed.discard((name, 'output'))
        op = self._dead_outs.pop(dk, None)
        if op is None:
            op = _OutPort(name, {'client': dk[0], 'port': dk[1]}, port)
            print(f'[Router] Output aperto: {name}')
            return op
        # Ritorno di una porta persa: cleanup delle rotte MatSynth PRIMA di nuovi
        # invii (la porta entra nelle tabelle solo dopo, in _publish_enumeration).
        with op.lock:
            op.name, op.port, op.failed = name, port, False
        routed = {d['channel'] for d in plan['dests'] if self._out_matches_dest(dk, d, plan['devices'])}
        chans = sorted(set(ch for ch in range(16)
                           if op.touched[ch] or op.sustain[ch] or op.live_touched[ch] or op.live_sustain[ch])
                       | routed)
        ok = self._release_out(op, chans, scope='all', force=True)
        entry = {'port': name, 'at': time.strftime('%Y-%m-%d %H:%M:%S'),
                 'cleanup': ('sent' if chans else 'none') if ok else 'failed', 'channels': chans}
        # Lista nuova a ogni ritorno: i lettori (describe_ports) la copiano senza lock.
        self.last_recovery = (self.last_recovery + [entry])[-8:]
        if not ok:
            # Cleanup non riuscito: nessun nuovo invio su questa porta, resta offline.
            self._close_out_port(op)
            self._dead_outs[dk] = op
            self._failed.add((name, 'output'))
            events.append(('midi_error', self._error_payload(name, 'output', 'Cleanup al ritorno fallito', plan['bound'])))
            return None
        print(f'[Router] Output ripristinato: {name} (cleanup canali {chans})')
        return op

    @staticmethod
    def _out_matches_dest(dk, dest, outputs):
        if dest['kind'] == 'internal':
            return dk[0].startswith(INTERNAL_CLIENT_PREFIX)
        out = outputs.get(dest['device_alias'])
        return bool(out and _desc_key(out) == dk)

    @staticmethod
    def _close_out_port(op):
        """Stacca la porta sotto op.lock (gli invii vedono subito None), poi la
        chiude fuori da ogni lock."""
        with op.lock:
            port, op.port = op.port, None
        if port is not None:
            try:
                port.close()
            except Exception:
                pass

    def _open_input(self, name, dk, aliases, events, bound):
        ip = _InPort(name, {'client': dk[0], 'port': dk[1]})
        ip.aliases = aliases
        try:
            # Le tabelle match/mon sono vuote finche' la porta non e' pubblicata:
            # gli eventi dei primi ms dopo l'apertura vengono ignorati.
            ip.port = self.backend.open_input(name, callback=self._make_input_callback(ip))
        except Exception as e:
            if (name, 'input') not in self._failed:
                self._failed.add((name, 'input'))
                events.append(('midi_error', self._error_payload(name, 'input', f'Apertura fallita: {e}', bound)))
            print(f'[Router] Apertura input {name} fallita: {e}')
            return None
        self._failed.discard((name, 'input'))
        print(f'[Router] Input aperto: {name}')
        return ip

    @staticmethod
    def _close_input_port(ip):
        """Chiamare SENZA lock: su ALSA close() fa join della callback (M5)."""
        ip.closed = True
        try:
            if ip.port is not None:
                ip.port.close()
        except Exception:
            pass

    def _rebuild_tables(self):
        """Ricalcola le tabelle del percorso caldo (chiamare sotto _cfg_lock).
        Le strutture nuove sostituiscono le vecchie con un solo assegnamento."""
        routes = []
        for t, p in enumerate(self._parts):
            d = p['destination']
            if d['kind'] == 'internal':
                name = self._internal_name if self._internal_status != 'offline' else None
            else:
                name = self._bound.get((d['device_alias'], 'output'))
            routes.append((self._outs.get(name) if name else None, d['channel']))
        self._routes = tuple(routes)
        filters = [key_filter(p) for p in self._parts]
        pedal = [pedal_on(p) for p in self._parts]
        tables = {}                         # stesse parti su piu' canali: una tabella sola
        for ip in self._ins.values():
            match = [[] for _ in range(16)]
            mon = [[] for _ in range(16)]
            for t, p in enumerate(self._parts):
                if p['input']['device_alias'] not in ip.aliases:
                    continue
                chans = range(16) if p['input']['channel'] is None else (p['input']['channel'],)
                for c in chans:
                    match[c].append(t)
                    if p['monitor']:
                        mon[c].append(t)
            ip.match = match = tuple(tuple(m) for m in match)
            ip.mon = mon = tuple(tuple(m) for m in mon)
            for key in zip(match, mon):
                if key not in tables:
                    tables[key] = note_table(key[0], key[1], filters)
            ip.notes = tuple(tables[key] for key in zip(match, mon))
            ip.pedal = tuple(tuple(tuple(t for t in m if pedal[t]) for m in tab) for tab in (match, mon))

    # ── stato ──────────────────────────────────────────────────────────

    def port_status(self, alias, direction):
        if alias is None:
            return 'unbound'
        with self._cfg_lock:
            if self._devices is None or alias not in self._devices:
                return 'missing'
            if direction == 'output' and self._engine_status is not None:
                status = self._engine_status(alias)     # motore a richiesta spento: 'loading' o 'offline'
                if status:
                    return status
            return self._status.get((alias, direction),
                                    'unbound' if self._devices[alias][direction] is None else 'missing')

    def set_engine_status(self, fn):
        """fn(alias) -> 'loading' | 'offline' | None (vale lo stato della porta). Chiamata sotto _cfg_lock."""
        self._engine_status = fn

    def output_bound(self, alias):
        """La porta d'uscita dell'alias e' aperta (senza il filtro dei motori)."""
        return (alias, 'output') in self._bound

    def internal_status(self):
        return self._internal_status

    def internal_available(self):
        return self._internal_status == 'available' and self._internal_name in self._outs

    def destination_status(self, part):
        d = part['destination']
        if d['kind'] == 'internal':
            return self._internal_status
        return self.port_status(d['device_alias'], 'output')

    def input_status(self, part):
        return self.port_status(part['input']['device_alias'], 'input')

    def internal_port_object(self):
        op = self._outs.get(self._internal_name) if self._internal_name else None
        return op.port if op else None

    def primary_input_port(self):
        """Porta di `keyboard-main` (compatibilita' di MultiTrackDAW.midi_input)."""
        with self._cfg_lock:
            name = self._bound.get((DEFAULT_INPUT_ALIAS, 'input'))
            ip = self._ins.get(name) if name else None
            if ip is None and self._ins:
                ip = next(iter(self._ins.values()))
            return ip.port if ip else None

    def get_parts(self):
        with self._cfg_lock:
            return copy.deepcopy(self._parts)

    def get_part(self, t):
        with self._cfg_lock:
            return copy.deepcopy(self._parts[t])

    def part_runtime(self, t, part=None):
        p = part if part is not None else self.get_part(t)
        in_st = self.input_status(p)
        dest_st = self.destination_status(p)
        effective = bool(p['monitor']) and in_st == 'available' and dest_st == 'available'
        return {'part_id': t, 'input_status': in_st, 'destination_status': dest_st,
                'monitor_effective': effective, 'warnings': []}

    def record_preflight(self, tracks):
        """Tracce armate senza input utilizzabile (Record le rifiuta tutte, D7)."""
        problems = []
        with self._cfg_lock:
            for t in tracks:
                p = self._parts[t]
                alias = p['input']['device_alias']
                st = self.port_status(alias, 'input')
                if st != 'available':
                    problems.append({'track': t, 'alias': alias, 'status': st})
        return problems

    def playback_preflight(self, tracks):
        problems = []
        with self._cfg_lock:
            for t in tracks:
                p = self._parts[t]
                st = self.destination_status(p)
                if st != 'available' or self._routes[t][0] is None:
                    problems.append({'track': t, 'alias': p['destination']['device_alias'],
                                     'status': st if st != 'available' else 'offline'})
        return problems

    # ── invio (percorso caldo) ─────────────────────────────────────────

    def set_recorder(self, fn):
        self._recorder = fn

    def set_band_listener(self, fn):
        """fn(msg) per ogni messaggio dalla tastiera (note, pedale...), nel thread del MIDI in ingresso: deve essere
        brevissima. None la toglie."""
        self._band = fn

    def set_band_control(self, fn):
        """fn(msg) -> bool, sempre agganciata (anche a band spenta): True = il messaggio e' un pedale/pad assegnato
        alla band e non va inoltrato ne' suonato ne' registrato. Stesso thread e stessa leggerezza di set_band_listener."""
        self._band_ctl = fn

    def set_live_gate(self, gate):
        """D35: stessa sequenza per parte del gate di playback (mute/solo della
        DAW), applicata anche al monitor live. Letta sotto il lock della porta in
        send_track: un mute + release_live_tracks concorrente non lascia passare
        un note-on dopo il rilascio. La registrazione NON e' filtrata."""
        self._live_gate = gate

    @staticmethod
    def _send_locked(op, msg, live=False):
        """Invio + tracciamento sotto op.lock. Ritorna True/None (None =
        note-off non tracciato scartato: nulla da spegnere). `live` sceglie i
        contatori del monitor invece di quelli del trasporto (M3)."""
        typ = msg.type
        if typ == 'note_on' or typ == 'note_off':
            idx = (msg.channel << 7) | msg.note
            notes = op.live_notes if live else op.notes
            if typ == 'note_on' and msg.velocity:
                op.port.send(msg)
                if notes[idx] < 255:
                    notes[idx] += 1
                (op.live_touched if live else op.touched)[msg.channel] = 1
                return True
            if not notes[idx]:
                return None         # nessuna nota da chiudere su questa porta
            op.port.send(msg)
            notes[idx] -= 1
            return True
        op.port.send(msg)
        if typ == 'control_change' and msg.control == 64:
            if msg.value >= 64:
                (op.live_sustain if live else op.sustain)[msg.channel] = 1
                (op.live_touched if live else op.touched)[msg.channel] = 1
            else:
                (op.live_sustain if live else op.sustain)[msg.channel] = 0
        return True

    def _send_out(self, op, msg):
        failed = None
        with op.lock:
            if op.port is None or op.failed:
                return False
            try:
                res = self._send_locked(op, msg)
            except Exception as e:
                op.failed = True
                failed, res = e, False
        if failed is not None:
            self._schedule_out_failed(op, failed)
        return res is not False

    def send_track(self, t, msg, mutable=False, gate=None, live=False, _raw=False, _cut=False):
        """Invia `msg` alla destinazione della parte `t`, rimappato sul suo canale.

        `mutable=True`: il messaggio e' usa-e-getta (playback) e il canale viene
        cambiato in place, senza copia. `gate`: sequenza indicizzata per parte
        (es. udibilita' mute/solo) controllata SOTTO il lock della porta, cosi'
        un mute + rilascio concorrente non lascia passare un note-on dopo il
        rilascio. `live=True`: evento del monitor (contatori live, M3).
        Ritorna l'_OutPort usata o None.
        Parti interne: lo strum delle chitarre del SoundFont trattiene e sfalsa le note, il sustain (CC85) diventa la
        NRPN di FluidSynth, i comandi dello strum (CC86/87) non arrivano a FluidSynth. `_raw`: invio gia' preparato.
        """
        if self._pc_handler is not None and (msg.type == 'program_change' or (
                msg.type == 'control_change' and (msg.control == 0 or msg.control == 32))):
            d = self._parts[t]['destination']
            if d['kind'] == 'external' and d['device_alias'] in sound_marks.PRESET_ENGINES:
                self._preset_pc(t, d['device_alias'], msg)
                return self._routes[t][0]
        if msg.type == 'control_change' and msg.control == 74 and strum.is_classical_part(self._parts[t]):
            msg = strum.guitard_msg(msg)                # guitard non pennata da se': lo strum e' del router
            mutable = False
        if not _raw:
            typ = msg.type
            if typ == 'note_on' or typ == 'note_off':
                part = self._parts[t]
                if strum.active_for(part, self._classical_strum()) and self._strum_note(t, msg, gate, live):
                    return self._routes[t][0]
            elif typ == 'control_change' and msg.control in ROUTER_CCS \
                    and self._parts[t]['destination']['kind'] == 'internal':
                nrpn = NRPN_KEYS.get(str(msg.control))
                if nrpn is None:
                    return self._routes[t][0]
                res = None
                for c, v in nrpn(msg.value):
                    res = self.send_track(t, mido.Message('control_change', channel=msg.channel, control=c, value=v),
                                          mutable=True, gate=gate, live=live, _raw=True)
                return res
        if not _cut and (msg.type == 'note_on' or msg.type == 'note_off') and strum.is_guitar_part(self._parts[t]):
            if msg.type == 'note_on' and msg.velocity:
                if strings.on(self._parts[t]['cc']):
                    sent, cut = self._strings.note_on(t, msg.note)     # corde reali: nota nell'estensione, corda presa libera
                    for n in cut:
                        self.send_track(t, mido.Message('note_off', channel=msg.channel, note=n, velocity=0),
                                        mutable=True, gate=gate, live=live, _raw=True, _cut=True)
                    if sent != msg.note:
                        msg = msg.copy(note=sent)
                        mutable = True
            else:
                sent = self._strings.note_off(t, msg.note)             # anche a interruttore spento: la nota piegata si chiude
                if sent != msg.note:
                    msg = msg.copy(note=sent)
        if not _cut and (msg.type == 'note_on' or msg.type == 'note_off') and self._drum_rr is not None:
            rr = self._round_robin(t)
            if rr is not None:
                sent = rr.note_on(t, msg.note) if msg.type == 'note_on' and msg.velocity else rr.note_off(t, msg.note)
                if sent != msg.note:
                    msg = msg.copy(note=sent)
                    mutable = True
        for _ in range(3):
            route = self._routes[t]
            op, ch = route
            if op is None:
                return None
            failed = None
            with op.lock:
                cur = self._routes[t]
                if cur[0] is not op or cur[1] != ch or op.port is None:
                    continue                    # routing cambiato nel frattempo: risolvi di nuovo
                if op.failed:
                    return None                 # gia' fallita: la gestione e' in coda
                if gate is not None and not gate[t]:
                    return None
                if msg.channel != ch:
                    if mutable:
                        msg.channel = ch
                    else:
                        msg = msg.copy(channel=ch)
                try:
                    res = self._send_locked(op, msg, live)
                except Exception as e:
                    op.failed = True
                    failed, res = e, False
            if failed is not None:
                self._schedule_out_failed(op, failed)
                return None
            if res is not False and msg.type == 'program_change' and self._parts[t]['destination']['kind'] == 'internal':
                self._queue_internal_sound(t, route)
            if res is not False and (msg.type == 'note_on' or msg.type == 'note_off') and self._emit_fn is not None \
                    and strum.is_any_guitar(self._parts[t]):
                self._guitar_note(t, msg.note, msg.velocity if msg.type == 'note_on' else 0)
            return op if res is not False else None
        return None

    def _round_robin(self, t):
        """RoundRobin del kit di batteria se la parte `t` suona il canale 10 interno e il kit ha dei giri."""
        d = self._parts[t]['destination']
        if d['kind'] != 'internal' or d['channel'] != drum_kits.DRUM_CHANNEL:
            return None
        pools = self._drum_rr()
        if not pools:
            return None
        rr = self._rr
        if rr is None or rr.pools is not pools:
            rr = self._rr = drum_kits.RoundRobin(pools)
        return rr

    # ── dita sul manico (guitar_panel.js): note vere delle chitarre ──

    def _guitar_note(self, t, note, vel):
        """Una nota partita (o fermata) verso una chitarra: al pannello col manico, raccolte a 25 Hz.
        `t` -1 e nota -1: tutte le corde ferme (stop, panic); nota -1: ferme quelle della parte `t`."""
        if self._emit_fn is None:
            return
        with self._gn_lock:
            if len(self._gnotes) < 256:            # nessuno legge? non cresce oltre
                self._gnotes.append((t, note, vel, time.monotonic()))
        self._deferred.call_later(NOTES_INTERVAL_S, self._flush_guitar, key='gnotes')

    def _guitar_clear(self, tracks=None):
        if tracks is None:
            self._guitar_note(-1, -1, 0)
        else:
            for t in tracks:
                if strum.is_any_guitar(self._parts[t]):
                    self._guitar_note(t, -1, 0)

    def _flush_guitar(self):
        with self._gn_lock:
            notes, self._gnotes = self._gnotes, []
        if notes:
            t0 = notes[0][3]
            # [parte, nota, velocity (0 = ferma), ms dal primo]: il pannello le rimette in fila (lo strum resta visibile)
            self._emit('guitar_notes', {'notes': [[t, n, v, int((at - t0) * 1000)] for t, n, v, at in notes]})

    # ── strum delle chitarre del SoundFont (strum.py) ──

    def set_classical_strum(self, fn):
        """`fn() -> {'strum', 'strum_speed'}`: lo strum della Classica sta nei comandi dello strumento (pannello, preset,
        MIDI learn), non nei CC della parte; lo legge il router a ogni nota."""
        self._classical_fn = fn

    def _classical_strum(self):
        fn = getattr(self, '_classical_fn', None)
        return fn() if fn is not None else None

    def set_beat_clock(self, fn):
        """`fn(istante monotonic) -> (battito | None, TempoMap, MeterMap, battito del cursore)`: dove siamo nel brano.
        Lo strum "a tempo" ci mette le pennate sulla griglia del tempo e del metro (strum_clock.py)."""
        self._strum.set_grid(fn)

    def _strum_note(self, t, msg, gate, live):
        """-> True se lo strum si tiene la nota (note-on raccolto, o note-off di una nota non ancora partita)."""
        if msg.type == 'note_on' and msg.velocity:
            r = self._strum.note_on(t, msg.note, msg.velocity, (gate, live))
            if r is True:
                self._deferred.call_later(strum.WINDOW_MS / 1000.0, lambda: self._strum_collect(t))
            elif r is not False:                   # ritardataria dell'accordo appena pennato
                gen, delay, note, vel, ctx = r
                fire = (lambda: self._strum_fire(t, note, vel, ctx, gen))
                if delay <= 0:
                    fire()
                else:
                    self._deferred.call_later(delay, fire)
            return True
        if self._strum.note_off(t, msg.note):
            return True
        ring = strum.Params(self._parts[t]['cc']).ring_s
        r = self._strum.defer_off(t, msg.note, ring)         # la corda suona ancora un po', o fino alla pennata dopo
        if r is None:
            return False
        gen, token = r
        self._ring_ctx[(t, msg.note)] = (gate, live)         # anche lo smorzamento del plettro deve chiuderla cosi'
        self._deferred.call_later(ring, lambda: self._strum_ring_end(t, msg.note, gen, token, (gate, live)))
        return True

    def _strum_ring_end(self, t, note, gen, token, ctx):
        if not self._strum.ring_end(t, note, gen, token):
            return
        gate, live = ctx
        msg = mido.Message('note_off', channel=self._routes[t][1], note=note, velocity=0)
        self._tap(t, msg)
        self.send_track(t, msg, mutable=True, gate=gate, live=live, _raw=True)

    def set_drum_style(self, fn):
        """`fn(istante monotonic) -> stile della batteria | None`: per il Ritmo "Segui la batteria"."""
        self._drum_style_fn = fn

    def set_strum_tap(self, fn):
        """`fn(parte, mido.Message)` per ogni nota che lo strum manda davvero (pennate e Ritmo), dal thread che la
        manda, prima dell'invio: deve essere brevissima. La usa la band per registrare la chitarra nella jam. None la toglie."""
        self._strum_tap = fn

    def _tap(self, t, msg):
        tap = getattr(self, '_strum_tap', None)
        if tap is not None:
            try:
                tap(t, msg)
            except Exception as e:                 # chi ascolta non deve mai fermare lo strum
                print(f'[Router] strum tap: {e}')

    def _rhythm(self, t):
        """Il Ritmo della parte `t` (strum.Rhythm) o None."""
        heard = self._audition.get(t)
        if heard is not None:
            return strum.audition_rhythm(self._parts[t], heard[0])
        fn = getattr(self, '_drum_style_fn', None)
        return strum.rhythm_of(self._parts[t], self._classical_strum(),
                               (lambda: fn(time.monotonic())) if fn is not None else None)

    def strum_audition(self, t, value, notes, velocity=96, seconds=90.0):
        """Anteprima dell'editor degli strumming: la traccia suona il tuo stile `value` sull'accordo `notes`, nel metro
        dello stile, anche a strum spento. Dopo `seconds` si ferma da sola (browser chiuso). -> False se non puo'."""
        if not strum.is_any_guitar(self._parts[t]) or strum.audition_rhythm(self._parts[t], value) is None:
            return False
        if self._audition.get(t) is None or not self._strum.rhythm_running(t):     # ferma (anche dopo un panic)
            self._audition[t] = (value, tuple(notes))
            for n in notes:
                self._strum_note(t, mido.Message('note_on', channel=self._routes[t][1], note=n, velocity=velocity),
                                 None, False)
        else:
            self._audition[t] = (value, self._audition[t][1])     # gia' in ascolto: cambia solo lo stile
        self._deferred.call_later(seconds, lambda token=self._audition[t]: self._audition.get(t) is token
                                  and self.strum_audition_stop(t))
        return True

    def strum_audition_stop(self, t):
        heard = self._audition.pop(t, None)
        if heard is None:
            return
        rh = strum.audition_rhythm(self._parts[t], heard[0])
        gen, events = self._strum.rhythm_release(t, heard[1], rh)
        if not events:
            return
        self._rhythm_go(t, gen, events, None, rh)
        if self._emit_fn is not None:
            self._emit('strum_step', {'part': t, 'style': None, 'playing': None, 'tokens': '', 'slot': -1, 'bar': -1,
                                      'pulses': 0})

    def _rhythm_go(self, t, gen, events, step, rh):
        stroke = self._strum.new_stroke()             # gli eventi di un passo (o dello stop) sono un colpo solo
        for e in events:
            delay, note, vel, ctx = e[:4]
            gid = e[4] if len(e) > 4 else None        # passata a vuoto: parte solo se nessun accordo l'ha annullata
            fire = (lambda n=note, v=vel, c=ctx, g=gid: (g is None or self._strum.ghost_fire(t, g))
                    and self._strum.stroke_owns(t, n, stroke) and self._rhythm_send(t, n, v, c, gen))
            if delay <= 0:
                fire()
            else:
                self._deferred.call_later(delay, fire)
        if step is not None and rh is not None and self._emit_fn is not None:
            bar, slot, toks, pulses = step
            self._emit('strum_step', {'part': t, 'style': rh.chosen, 'playing': rh.style, 'tokens': toks, 'slot': slot,
                                      'bar': bar, 'pulses': pulses})

    def _rhythm_send(self, t, note, vel, ctx, gen):
        if self._strum.generation(t) != gen:
            return
        gate, live = ctx
        ch = self._routes[t][1]
        if note < 0:                                # comando allo strumento (la stoppata di guitard, strum.DEAD_CC)
            msg = mido.Message('control_change', channel=ch, control=-note, value=vel)
        else:
            msg = mido.Message('note_on' if vel else 'note_off', channel=ch, note=note, velocity=vel)
            self._tap(t, msg)
        self.send_track(t, msg, mutable=True, gate=gate, live=live, _raw=True)

    def _rhythm_tick(self, t, token):
        rh = self._rhythm(t)
        r = self._strum.rhythm_tick(t, token, rh)
        if r is None:
            return
        gen, events, dt, step = r
        self._rhythm_go(t, gen, events, step, rh)
        if dt is not None:
            self._deferred.call_later(dt, lambda: self._rhythm_tick(t, token))
        elif self._emit_fn is not None:
            self._emit('strum_step', {'part': t, 'style': None, 'playing': None, 'tokens': '', 'slot': -1, 'bar': -1,
                                      'pulses': 0})

    def _strum_collect(self, t):
        rh = self._rhythm(t)
        if rh is not None:                         # Ritmo: accompagna a tempo finche' tieni l'accordo
            gen, events, arm, step = self._strum.rhythm_collect(t, rh)
            self._rhythm_go(t, gen, events, step, rh)
            if arm is not None:
                token, dt = arm
                self._deferred.call_later(dt, lambda: self._rhythm_tick(t, token))
            return
        cc = self._parts[t]['cc']
        mode, speed = strum.cfg_of(self._parts[t], self._classical_strum())
        prm = strum.Params(cc)
        gen, events, damps = self._strum.collect(t, mode, speed, prm)
        self._strum_dispatch(t, gen, events, damps)

    def _strum_dispatch(self, t, gen, events, damps):
        for delay, note, vel, ctx in events:
            fire = (lambda n=note, v=vel, c=ctx: self._strum_fire(t, n, v, c, gen))
            if delay <= 0:
                fire()
            else:
                self._deferred.call_later(delay, fire)
        for delay, note, token in damps:               # il plettro smorza le corde che suonavano e non sono nell'accordo
            ctx = self._ring_ctx.get((t, note), (None, False))     # dal vivo e trasporto hanno contatori separati (M3)
            end = (lambda n=note, k=token, c=ctx: self._strum_ring_end(t, n, gen, k, c))
            if delay <= 0:
                end()
            else:
                self._deferred.call_later(delay, end)

    def _strum_fire(self, t, note, vel, ctx, gen):
        ok, close, wait = self._strum.fired(t, note, gen)
        if wait > 0:                               # slittata da una ritardataria
            self._deferred.call_later(wait, lambda: self._strum_fire(t, note, vel, ctx, gen))
            return
        if not ok:
            return
        gate, live = ctx
        ch = self._routes[t][1]
        msg = mido.Message('note_on', channel=ch, note=note, velocity=vel)
        self._tap(t, msg)
        self.send_track(t, msg, mutable=True, gate=gate, live=live, _raw=True)
        if close:
            msg = mido.Message('note_off', channel=ch, note=note, velocity=0)
            self._tap(t, msg)
            self.send_track(t, msg, mutable=True, gate=gate, live=live, _raw=True)

    def send_internal(self, msg):
        """Invio alla destinazione interna (click): nessun fallback esterno."""
        name = self._internal_name
        op = self._outs.get(name) if name else None
        if op is None:
            return False
        return self._send_out(op, msg)

    def _schedule_out_failed(self, op, err):
        """Invio fallito: la porta e' gia' segnata `failed` (nessun altro invio).
        Il resto (stato offline, chiusura, midi_error) richiede _enum_lock e
        _cfg_lock, che il thread della callback rtmidi non deve mai attendere
        (M5): lo esegue il thread differito. Coalescato per porta."""
        self._deferred.call_later(0, lambda: self._handle_out_failed(op, err), key=('outfail', id(op)))

    def _handle_out_failed(self, op, err):
        print(f'[Router] Invio su {op.name} fallito: {err}')
        events = []
        with self._enum_lock:
            with self._cfg_lock:
                # Gia' chiusa/sostituita da una transizione, oppure riaperta e
                # ripulita nel frattempo (op riusato da _dead_outs, failed azzerato).
                if self._outs.get(op.name) is not op or not op.failed:
                    return
                del self._outs[op.name]
                self._failed.add((op.name, 'output'))
                events.append(('midi_error', self._error_payload(op.name, 'output', f'Invio fallito: {err}')))
                for key, name in list(self._bound.items()):
                    if name == op.name and key[1] == 'output':
                        self._status[key] = 'offline'
                        del self._bound[key]
                if op.name == self._internal_name:
                    self._internal_status = 'offline'
                self._rebuild_tables()
                self._last_signature = None
            self._close_out_port(op)
            self._dead_outs[_desc_key(op.desc)] = op    # cleanup al ritorno (sez. 3.5)
        self._emit_events(events)

    def drop_output(self, alias):
        """Lascia l'uscita di `alias`: la riapre il prossimo refresh_ports.

        Serve quando il processo dietro la porta viene rilanciato subito: il nuovo ha lo stesso nome e numero ALSA,
        l'enumerazione non vede differenze e la porta aperta resterebbe collegata a quello vecchio."""
        with self._enum_lock:
            with self._cfg_lock:
                name = self._bound.get((alias, 'output'))
                op = self._outs.pop(name, None) if name else None
                if op is None:
                    return
                for key, bound in list(self._bound.items()):
                    if bound == name and key[1] == 'output':
                        self._status[key] = 'missing'
                        del self._bound[key]
                self._rebuild_tables()
                self._last_signature = None
            self._close_out_port(op)
            self._dead_outs[_desc_key(op.desc)] = op    # cleanup al ritorno, come per una porta persa

    # ── rilascio note / PANIC ──────────────────────────────────────────

    @staticmethod
    def _send_note_offs(op, notes, ch):
        base = ch << 7
        seg = notes[base:base + 128]
        if seg.count(0) != 128:          # scansione in C, non in Python
            for n in range(128):
                for _ in range(seg[n]):
                    op.port.send(mido.Message('note_off', channel=ch, note=n, velocity=0))
            notes[base:base + 128] = bytes(128)

    def _release_out(self, op, channels, scope='transport', force=False):
        """Note-off tracciati + CC64=0 + CC123 sui canali coinvolti. Ritorna True/False.

        scope (M3):
        - 'transport': stop/loop/Play/mute della DAW. Solo le note del
          trasporto. CC64=0 e CC123 agiscono su TUTTO il canale del synth:
          CC64=0 si salta se l'utente tiene il pedale (monitor live), CC123 si
          salta se l'utente tiene note o pedale su quel canale. Cosi' il
          trasporto non taglia mai cio' che l'utente sta suonando dal vivo.
        - 'live': ingresso perso (M4). Simmetrico: solo le note live.
        - 'all': cambio routing, ritorno porta, porta non piu' usata: tutto.
        Con `force` (ritorno porta) invia CC64/CC123 anche se nulla e' tracciato.
        """
        failed = None
        with op.lock:
            if op.port is None or op.failed:
                return False
            try:
                for ch in (range(16) if channels is None else channels):
                    base = ch << 7
                    tr_on = op.touched[ch] or op.sustain[ch]
                    lv_on = op.live_touched[ch] or op.live_sustain[ch]
                    if scope == 'transport':
                        active = tr_on
                        other_sus = op.live_sustain[ch]
                        other_notes = op.live_notes[base:base + 128].count(0) != 128
                    elif scope == 'live':
                        active = lv_on
                        other_sus = op.sustain[ch]
                        other_notes = op.notes[base:base + 128].count(0) != 128
                    else:
                        active = tr_on or lv_on
                        other_sus = other_notes = False
                    if not active and not force:
                        continue
                    if scope != 'live':
                        self._send_note_offs(op, op.notes, ch)
                    if scope != 'transport':
                        self._send_note_offs(op, op.live_notes, ch)
                    if not other_sus:
                        op.port.send(mido.Message('control_change', channel=ch, control=64, value=0))
                        if not other_notes:
                            op.port.send(mido.Message('control_change', channel=ch, control=123, value=0))
                    if scope != 'live':
                        op.touched[ch] = 0
                        op.sustain[ch] = 0
                    if scope != 'transport':
                        op.live_touched[ch] = 0
                        op.live_sustain[ch] = 0
                return True
            except Exception as e:
                op.failed = True
                failed = e
        self._schedule_out_failed(op, failed)
        return False

    def release_tracks(self, tracks):
        """Rilascia note/sustain del TRASPORTO sulle destinazioni (porta, canale)
        delle parti (stop, loop, mute). Le note live del monitor restano (M3)."""
        self._guitar_clear(tracks)
        for t in tracks:
            self._strum.clear(t)                   # niente note dello strum ancora in coda
            self._strings.clear(t)
        routes = self._routes                      # un'unica lettura atomica (L1)
        by_op = {}
        for t in tracks:
            op, ch = routes[t]
            if op is not None:
                by_op.setdefault(id(op), (op, set()))[1].add(ch)
        for op, chans in by_op.values():
            self._release_out(op, sorted(chans), scope='transport')

    def release_live_tracks(self, tracks):
        """Rilascia le note/sustain del MONITOR LIVE delle parti (mute dal vivo, D35).
        Le note del trasporto restano: per quelle c'e' release_tracks."""
        self._guitar_clear(tracks)
        for t in tracks:
            self._strum.clear(t)
            self._strings.clear(t)
        routes = self._routes
        by_op = {}
        for t in tracks:
            op, ch = routes[t]
            if op is not None:
                by_op.setdefault(id(op), (op, set()))[1].add(ch)
        for op, chans in by_op.values():
            self._release_out(op, sorted(chans), scope='live')

    def release_part_notes(self, part_id):
        self.release_tracks((part_id,))

    def release_all(self):
        """Rilascio del trasporto su tutte le porte aperte, solo sui canali
        toccati da MatSynth (avvio/stop di Play e Record)."""
        self._strum.clear()
        self._strings.clear()
        self._guitar_clear()
        with self._cfg_lock:
            ops = list(self._outs.values())
        for op in ops:
            self._release_out(op, None, scope='transport')

    def panic(self):
        """PANIC (sez. 3.7): su ogni destinazione aperta, tutti i 16 canali:
        note-off tracciati (trasporto e live), CC64=0, CC123, CC120. Ritorna
        l'esito per porta."""
        self._strum.clear()
        self._strings.clear()
        self._guitar_clear()
        with self._cfg_lock:
            ops = list(self._outs.values())
        report = []
        for op in ops:
            failed = None
            with op.lock:
                if op.port is None:
                    continue
                if op.failed:
                    report.append({'port': op.name, 'delivery': 'failed'})
                    continue
                try:
                    for ch in range(16):
                        self._send_note_offs(op, op.notes, ch)
                        self._send_note_offs(op, op.live_notes, ch)
                    for ch in range(16):
                        op.port.send(mido.Message('control_change', channel=ch, control=64, value=0))
                        op.port.send(mido.Message('control_change', channel=ch, control=123, value=0))
                        op.port.send(mido.Message('control_change', channel=ch, control=120, value=0))
                    for arr in (op.touched, op.sustain, op.live_touched, op.live_sustain):
                        arr[:] = bytes(16)
                except Exception as e:
                    op.failed = True
                    failed = e
            if failed is not None:
                self._schedule_out_failed(op, failed)
            report.append({'port': op.name, 'delivery': 'sent' if failed is None else 'failed'})
        return report

    # ── ingresso / monitor ─────────────────────────────────────────────

    def _make_input_callback(self, ip):
        send_track = self.send_track
        receive = self._receive

        def _on_message(msg):
            # Eseguita nel thread di rtmidi: nessuna allocazione evitabile,
            # nessun lock di configurazione, eccezioni mai propagate a rtmidi.
            try:
                if ip.closed or msg.type not in _CHANNEL_TYPES:
                    return
                ctl = self._band_ctl
                if ctl is not None and ctl(msg):
                    return                          # pedale/pad della band: non suona e non arriva alla band
                now = time.time()
                band = self._band
                if band is not None:
                    band(msg)                       # solo una coda e una sveglia (BandPlayer.on_input)
                ch = msg.channel
                gate = self._live_gate
                typ = msg.type
                if typ == 'note_on' or typ == 'note_off' or typ == 'polytouch':
                    # estensione di tastiera (note_table): di norma un solo gruppo, senza spostamento
                    row = self._held_row(ip, ch, msg, typ)
                    for shift, mon, _ in row:
                        m = msg if not shift else msg.copy(note=msg.note + shift)
                        for t in mon:               # vuota in legacy: zero reinvii
                            send_track(t, m, gate=gate, live=True)   # copia solo se il canale va rimappato
                    for shift, _, match in row:
                        receive(match, msg if not shift else msg.copy(note=msg.note + shift), now)
                    if self._keys_fn is not None and typ != 'polytouch':
                        self._key_seen(msg.note, msg.velocity if typ == 'note_on' else 0, row)
                    return
                if typ == 'control_change':
                    if msg.control in PEDAL_CCS:
                        self._on_pedal(ip, msg, gate, now)
                    else:
                        self._on_control(ip.mon[ch], ip.match[ch], msg, gate, now)
                    return
                for t in ip.mon[ch]:
                    send_track(t, msg, gate=gate, live=True)
                receive(ip.match[ch], msg, now)
            except Exception as e:
                print(f'[Router] Errore callback input: {e}')
        return _on_message

    @staticmethod
    def _held_row(ip, ch, msg, typ):
        """Gruppi di parti per una nota. Il note-off (e il polytouch) usa la riga del SUO note-on: se intanto range
        o ottava sono cambiati si chiude lo stesso la nota partita. Lo stesso tasto premuto due volte (due tastiere
        sulla stessa porta e canale) tiene le due righe: l'ultima partita si chiude per prima."""
        i = (ch << 7) | msg.note
        held = ip.held
        h = held[i]
        if typ == 'note_on' and msg.velocity:
            row = ip.notes[ch][msg.note]
            if h is None:
                held[i] = row                       # solo un riferimento: niente da allocare
            elif h.__class__ is list:
                if len(h) >= HELD_MAX:
                    del h[0]
                h.append(row)
            else:
                held[i] = [h, row]
            return row
        if h is None:
            return ip.notes[ch][msg.note]
        if h.__class__ is not list:
            if typ != 'polytouch':
                held[i] = None
            return h
        if typ == 'polytouch':
            return h[-1]
        row = h.pop()
        if len(h) == 1:
            held[i] = h[0]
        return row

    def _on_control(self, mon, match, msg, gate, now):
        """Un controller verso le parti: monitor, poi registrazione e stato; con la traduzione del MIDI learn."""
        if not self._xf:
            for t in mon:
                self.send_track(t, msg, gate=gate, live=True)
            self._receive(match, msg, now)
            return
        cache = {}
        mon = self._translate_cc(mon, msg, cache)
        match = self._translate_cc(match, msg, cache)
        for m, parts in mon:
            for t in parts:
                self.send_track(t, m, gate=gate, live=True)
        for m, parts in match:
            self._receive(parts, m, now)

    def _receive(self, parts, msg, now):
        """Un messaggio che le parti ricevono dalla tastiera: registrazione, spia, controlli a schermo."""
        if not parts:
            return
        rec = self._recorder
        if rec is not None:
            rec(parts, msg, now)
        activity = self._activity
        for t in parts:
            activity[t] = 1
        if self._emit_fn is not None:
            self._deferred.call_later(ACTIVITY_INTERVAL_S, self._flush_activity, key='activity')
        typ = msg.type
        if typ == 'control_change' or typ == 'program_change':
            self._note_input_state(parts, msg)

    # ── pedali per parte (keys.pedal) ──

    def _on_pedal(self, ip, msg, gate, now):
        """CC64/66/67 dalla tastiera: solo alle parti col pedale acceso (prima della traduzione del MIDI learn)."""
        ch, v = msg.channel, msg.value
        k = PEDAL_CCS.index(msg.control)
        with self._ped_lock:
            i = ch * 3 + k
            last, ip.ped[i] = ip.ped[i], v
            match, mon = ip.pedal                              # letta qui dentro: vedi _release_pedals
            match, mon = match[ch], mon[ch]
            if ip.ped_wait:
                wait = {t for t in match if (t, ch, k) in ip.ped_wait}
                if wait and last < 64 and v > last:             # il piede e' risceso: da qui il pedale vale
                    ip.ped_wait.difference_update([(t, ch, k) for t in wait])
                elif wait:
                    mon = tuple(t for t in mon if t not in wait)
                    match = tuple(t for t in match if t not in wait)
            down, bit = self._ped_down, 1 << k
            for t in match:
                down[t] = down[t] | bit if v else down[t] & ~bit
            self._on_control(mon, match, msg, gate, now)

    def _hold_pedals(self, t, part):
        """Pedale della parte che si sta riaccendendo: quelli gia' premuti valgono dalla pressione successiva."""
        chan = part['input']['channel']
        with self._cfg_lock:
            ips = [ip for ip in self._ins.values() if part['input']['device_alias'] in ip.aliases]
        with self._ped_lock:
            for ip in ips:
                for ch in (range(16) if chan is None else (chan,)):
                    ip.ped_wait.update((t, ch, k) for k in range(3) if ip.ped[ch * 3 + k])

    def _release_pedals(self, t, part):
        """Pedale della parte appena spento (tabelle gia' nuove): rilascio immediato di quelli premuti, dal vivo e nel
        take. Una pressione in corso nel thread del MIDI o ha gia' finito (la vediamo in _ped_down) o vedra' le tabelle
        nuove. Se un'altra traccia suona lo stesso canale e tiene il pedale, il suono lo tiene: e' un pedale solo."""
        with self._cfg_lock:
            ips = list(self._ins.values())
        with self._ped_lock:
            for ip in ips:
                ip.ped_wait = {w for w in ip.ped_wait if w[0] != t}
            bits, self._ped_down[t] = self._ped_down[t], 0
            for k, cc in enumerate(PEDAL_CCS):
                if not bits & (1 << k):
                    continue
                msg = mido.Message('control_change', channel=part['destination']['channel'], control=cc, value=0)
                for m, parts in self._translate_cc((t,), msg, {}):
                    if part['monitor'] and not (m is msg and self._pedal_held_by_others(t, part, 1 << k)):
                        self.send_track(t, m, live=True)
                    self._receive(parts, m, time.time())

    def _pedal_held_by_others(self, t, part, bit):
        d = part['destination']
        xf = self._xf.get(d['device_alias'])
        one_channel = xf is not None and not xf[1]           # strumento con un pedale solo per tutti i canali
        for i, p in enumerate(self._parts):
            o = p['destination']
            if i != t and self._ped_down[i] & bit and p['monitor'] and (o['kind'], o['device_alias']) == (
                    d['kind'], d['device_alias']) and (one_channel or o['channel'] == d['channel']):
                return True
        return False

    # ── tasti suonati per la finestra "Estensione tastiera" ──

    def set_keys_listener(self, fn):
        """fn([[tasto fisico, velocity (0 = lasciato), parti che lo ricevono]]): a 25 Hz al massimo, dal thread
        differito. None (finestra chiusa) la toglie: nessun lavoro in piu' nel thread del MIDI."""
        self._keys_fn = fn

    def _key_seen(self, note, velocity, row):
        with self._gn_lock:
            if len(self._keys_seen) < 256:
                self._keys_seen.append((note, velocity, row))
        self._deferred.call_later(NOTES_INTERVAL_S, self._flush_keys, key='keys')

    def _flush_keys(self):
        with self._gn_lock:
            seen, self._keys_seen = self._keys_seen, []
        fn = self._keys_fn
        if seen and fn is not None:
            try:
                fn([[n, v, sorted(t for _, _, match in row for t in match)] for n, v, row in seen])
            except Exception as e:
                print(f'[Router] Ascolto dei tasti: {e}')

    def set_input_tap(self, alias, fn):
        """fn([(canale, cc, valore)]): CC arrivati dalla tastiera e inoltrati a parti che suonano con `alias`
        (tutti i controller, non solo quelli della parte). Chiamata sul thread differito, a 10 Hz al massimo."""
        self._tap_alias, self._tap_fn, self._tap_cc = alias, fn, {}

    def _flush_tap(self):
        with self._in_lock:
            ccs, self._tap_cc = self._tap_cc, {}
        if ccs and self._tap_fn is not None:
            try:
                self._tap_fn([(ch, cc, v) for (ch, cc), v in ccs.items()])
            except Exception as e:
                print(f'[Router] Ascolto dei controlli di {self._tap_alias}: {e}')

    def set_input_transform(self, alias, fn, per_channel=True):
        """fn(canale di destinazione, cc, valore) per i controller diretti a parti che suonano con `alias`:
        False = passa com'e', None = scartato, (cc, valore) = sostituito (per monitor e registrazione).
        Una chiamata per messaggio e canale (`per_channel`, i manuali dell'organo) o per messaggio e basta (uno
        strumento con un solo stato: due parti sullo stesso strumento non fanno scattare "press" due volte).
        `fn` None toglie la traduzione. Chiamata nel thread del MIDI in ingresso: deve essere breve."""
        xf = dict(self._xf)
        if fn is None:
            xf.pop(alias, None)
        else:
            xf[alias] = (fn, per_channel)
        self._xf = xf                           # sostituita intera: il thread del MIDI legge senza lock

    def _translate_cc(self, parts, msg, cache):
        """[(messaggio da usare, parti)] per un controller; le parti con il messaggio scartato mancano."""
        same, out = [], []
        xfs = self._xf
        for t in parts:
            d = self._parts[t]['destination']
            xf = xfs.get(d['device_alias'])
            if xf is None:
                same.append(t)
                continue
            ch = d['channel']
            key = (d['device_alias'], ch if xf[1] else None)
            if key not in cache:                # una sola volta per manuale: "press" non scatta due volte
                try:
                    cache[key] = xf[0](ch, msg.control, msg.value)
                except Exception as e:
                    print(f'[Router] Traduzione dei controller di {d["device_alias"]}: {e}')
                    cache[key] = False
            res = cache[key]
            if res is False:
                same.append(t)
            elif res is not None:
                out.append((msg.copy(control=res[0], value=res[1]), (t,)))
        if same:
            out.append((msg, same))
        return out

    def send_device(self, alias, msg):
        """Messaggio allo strumento `alias`, anche se nessuna parte lo usa. False se la sua uscita non c'e'."""
        name = self._bound.get((alias, 'output'))
        op = self._outs.get(name) if name else None
        if alias == strum.CLASSICAL_ALIAS:
            msg = strum.guitard_msg(msg)
        return False if op is None else self._send_out(op, msg)

    def set_input_state_listener(self, fn):
        """fn(parti, parti_con_suono): chiamata a 10 Hz al massimo dopo controlli girati sulla tastiera."""
        self._on_input_state = fn

    def _note_input_state(self, match, msg):
        # thread di rtmidi: solo dizionari piccoli sotto un lock dedicato (mai quello di configurazione)
        if self._tap_fn is not None and msg.type == 'control_change' and (msg.control != 64 or msg.value >= 64):
            for t in match:
                part = self._parts[t]
                d = part['destination']
                if part['monitor'] and d['device_alias'] == self._tap_alias:
                    with self._in_lock:                 # il rilascio del pedale non copre la pressione
                        self._tap_cc[(d['channel'], msg.control)] = msg.value
                    self._deferred.call_later(ACTIVITY_INTERVAL_S, self._flush_tap, key='input_tap')
        with self._in_lock:
            if msg.type == 'program_change':
                for t in match:
                    self._in_pc[t] = msg.program
            elif msg.control == 0 or msg.control == 32:
                for t in match:
                    b = self._in_bank.setdefault(t, [None, None])
                    b[0 if msg.control == 0 else 1] = msg.value
                return
            else:
                key = str(msg.control)
                if key not in CC_KEYS:
                    return
                for t in match:
                    self._in_cc[(t, key)] = msg.value
        self._deferred.call_later(ACTIVITY_INTERVAL_S, self._flush_input_state, key='input_state')

    def _flush_input_state(self):
        with self._in_lock:
            ccs, pcs = self._in_cc, self._in_pc
            self._in_cc, self._in_pc = {}, {}
            banks = {t: list(b) for t, b in self._in_bank.items()}
        if not ccs and not pcs:
            return
        changed, sound = set(), set()
        with self._cfg_lock:
            for (t, key), v in ccs.items():
                part = self._parts[t]
                if part['cc'].get(key) != v:
                    part['cc'][key] = v
                    changed.add(t)
                changed.update(self._share_cc(t, key, v))
            for t, pc in pcs.items():
                part = self._parts[t]
                if part['destination']['kind'] != 'external':
                    continue
                new = input_sound(part['sound'], banks.get(t, [None, None]), pc)
                if new != part['sound']:
                    part['sound'] = new
                    changed.add(t)
                    sound.add(t)
        fn = self._on_input_state
        if changed and fn is not None:
            try:
                fn(sorted(changed), sorted(sound))
            except Exception as e:
                print(f'[Router] Aggiornamento dai controlli della tastiera: {e}')

    def _queue_internal_sound(self, t, route):
        if self._internal_sounds is None:
            return
        with self._in_lock:
            self._sound_revision[t] += 1
            self._internal_pending[t] = (route, self._sound_revision[t])
        self._deferred.call_later(ACTIVITY_INTERVAL_S, self._flush_internal_sounds, key='internal_sound')

    def _flush_internal_sounds(self):
        with self._in_lock:
            if self._internal_reading or not self._internal_pending:
                return
            pending, self._internal_pending = self._internal_pending, {}
            self._internal_reading = True
        # La console puo' attendere il socket: non blocca MIDI, playback o note-off differiti.
        threading.Thread(target=self._read_internal_sounds, args=(pending,), daemon=True).start()

    def _read_internal_sounds(self, pending):
        try:
            sounds = self._internal_sounds()
            changed = []
            with self._cfg_lock:
                with self._in_lock:
                    for t, (route, revision) in pending.items():
                        part = self._parts[t]
                        sound = sounds.get(route[1])
                        if (revision != self._sound_revision[t] or self._routes[t] != route
                                or part['destination']['kind'] != 'internal' or sound is None):
                            continue
                        if part['sound'] != sound:
                            part['sound'] = dict(sound)
                            changed.append(t)
                if any('keys' in self._parts[t] for t in changed):
                    self._rebuild_tables()          # diventata (o non piu') batteria: l'ottava cambia
            if changed and self._on_input_state is not None:
                self._on_input_state(sorted(changed), sorted(changed))
        except Exception as e:
            print(f'[Router] Lettura dei suoni FluidSynth fallita: {e}')
        finally:
            with self._in_lock:
                self._internal_reading = False
                again = bool(self._internal_pending)
            if again:
                self._deferred.call_later(ACTIVITY_INTERVAL_S, self._flush_internal_sounds, key='internal_sound')

    def set_sound_name(self, t, sound, name):
        """Nome del suono letto dopo (preset di Mug-73 scelto dalla tastiera): solo se nel frattempo il
        suono della parte non e' cambiato."""
        with self._cfg_lock:
            part = self._parts[t]
            if all(part['sound'].get(k) == sound.get(k) for k in ('bank_msb', 'bank_lsb', 'program')):
                part['sound']['name'] = name
                return True
        return False

    def mark_activity(self, t):
        """Accende la spia della parte `t` (note suonate dal playback): stesso evento `input_activity`
        della tastiera, coalescato a 10 Hz."""
        self._activity[t] = 1
        if self._emit_fn is not None:
            self._deferred.call_later(ACTIVITY_INTERVAL_S, self._flush_activity, key='activity')

    def _flush_activity(self):
        parts = [t for t in range(16) if self._activity[t]]
        self._activity[:] = bytes(16)
        if parts:
            self._emit('input_activity', {'parts': parts})

    # ── preview ────────────────────────────────────────────────────────

    def preview_note(self, t, note, velocity, length_ms):
        """Nota breve alla destinazione della traccia; il note-off va alla
        stessa porta/canale del note-on (anche se il routing cambia) ed e'
        programmato sul thread differito unico, non su un thread per nota."""
        on = mido.Message('note_on', channel=self._routes[t][1], note=note, velocity=velocity)
        op = self.send_track(t, on, mutable=True)
        if op is None:
            return False
        # on.channel e' il canale effettivamente usato (rimappato in place).
        off = mido.Message('note_off', channel=on.channel, note=note, velocity=0)
        self._deferred.call_later(length_ms / 1000.0, lambda: self._send_out(op, off))
        return True

    # ── cambi di suono dei motori a preset (sound_marks.py) ─────────────

    def set_preset_pc_handler(self, handler):
        """handler: oggetto con apply(t, alias, msb, lsb, pc), save(t, alias) -> stato, restore(t, alias, stato).
        Banco e Program Change verso organo, piano elettrico, Solina, Mellotron, Amsynth, Classica, DX7 non arrivano al
        motore: si traducono qui, dal playback e dalla tastiera."""
        self._pc_bank = {}
        self._pc_pending = {}
        self._pc_lock = threading.Lock()
        self._pc_handler = handler

    def _preset_pc(self, t, alias, msg):
        with self._pc_lock:
            bank = self._pc_bank.setdefault(t, [None, None])
            if msg.type == 'control_change':
                bank[0 if msg.control == 0 else 1] = msg.value
                return
            self._pc_pending[t] = (alias, bank[0], bank[1], msg.program)   # vince l'ultimo
        self._deferred.call_later(0, self._flush_preset_pc, key='preset_pc')

    def _flush_preset_pc(self):
        with self._pc_lock:
            pending, self._pc_pending = self._pc_pending, {}
        for t, (alias, msb, lsb, pc) in pending.items():
            try:
                self._pc_handler.apply(t, alias, msb, lsb, pc)
            except Exception as e:
                print(f"[ROUTER] Cambio di suono non applicato (traccia {t}, {alias}): {e}")

    def save_sound(self, t):
        """Stato del suono della parte `t`, da rimettere con restore_sound (fine playback)."""
        with self._cfg_lock:
            part = copy.deepcopy(self._parts[t])
        d = part['destination']
        if self._pc_handler is not None and d['kind'] == 'external' and d['device_alias'] in sound_marks.PRESET_ENGINES:
            return ('preset', d['device_alias'], self._pc_handler.save(t, d['device_alias']))
        return ('part', None, part['sound'])

    def restore_sound(self, t, saved):
        kind, alias, value = saved
        if kind == 'preset':
            d = self.get_part(t)['destination']
            if d.get('device_alias') == alias and value is not None:
                self._pc_handler.restore(t, alias, value)
            return
        part = self.get_part(t)
        part['sound'] = value
        self.apply_part(part, send='diff', force_sound=True)

    def call_later(self, delay, fn, key=None):
        """Esecuzione differita sul thread unico (usata da app.py per coalescere eventi)."""
        return self._deferred.call_later(delay, fn, key)

    # ── configurazione parti ───────────────────────────────────────────

    def apply_part(self, part, send='diff', cc_keys=None, force_sound=False):
        """Sostituisce la parte e invia cio' che serve alla destinazione.

        send: 'diff' (cio' che e' cambiato), 'all' (suono + tutti i CC, uso
        richiamo scena), 'none'. `force_sound`: con 'diff' il suono si invia
        anche se uguale (un Bank Select/Program Change arrivato da un MIDI puo'
        aver cambiato il canale senza passare dalla parte). Se la destinazione cambia, note e sustain
        vengono rilasciati sulla VECCHIA destinazione dopo il cambio di
        tabella (nessun note-on puo' finire sulla vecchia dopo il rilascio:
        send_track ricontrolla la coppia porta/canale sotto il lock della porta).
        Ritorna il report `applied` di sez. 8.2.
        """
        t = part['part_id'] if isinstance(part, dict) and _is_int(part.get('part_id')) else -1
        if not 0 <= t <= 15:
            _vfail('part_id', 'intero 0..15 atteso')
        validate_part(part, t)
        new = copy.deepcopy(part)
        if pedal_on(new) and not pedal_on(self._parts[t]):
            self._hold_pedals(t, new)              # prima delle tabelle nuove: niente valori a meta' corsa
        with self._cfg_lock:
            old = self._parts[t]
            old_op, old_ch = self._routes[t]       # porta e canale letti insieme (L1)
            dest_changed = old['destination'] != new['destination']
            # Anche input/monitor: un tasto tenuto il cui note-off non arrivera'
            # piu' (input cambiato, monitor spento) resterebbe sospeso.
            route_changed = dest_changed or old['input'] != new['input'] \
                or old['monitor'] != new['monitor']
            self._parts[t] = new
            if old['sound'] != new['sound'] or dest_changed or force_sound:
                with self._in_lock:
                    self._sound_revision[t] += 1
                    self._internal_pending.pop(t, None)
            self._rebuild_tables()
        if route_changed or old['sound'] != new['sound']:
            self._strum.clear(t)
            self._strings.clear(t)
            self._guitar_note(t, -1, 0)
        if route_changed and old_op is not None:
            # Destinazione cambiata: tutto (trasporto e live) sulla vecchia.
            # Solo input/monitor cambiati: solo le note live, il cui note-off
            # non arrivera' piu' a questa destinazione; il playback continua.
            self._release_out(old_op, [old_ch], scope='all' if dest_changed else 'live')
        if old['input'] != new['input']:
            with self._ped_lock:
                self._ped_down[t] = 0              # premuti su un altro ingresso
        if pedal_on(old) and not pedal_on(new):
            self._release_pedals(t, new)
        if send == 'none':
            include_sound, keys = False, []
        elif send == 'all' or dest_changed:
            include_sound, keys = True, None
        else:
            include_sound = force_sound or old['sound'] != new['sound']
            keys = [k for k in CC_KEYS if new['cc'].get(k) != old['cc'].get(k) and k in new['cc']]
        if cc_keys is not None:
            keys = [k for k in CC_KEYS if k in cc_keys and k in new['cc']]
        return self._deliver(t, new, include_sound, keys)

    def _deliver(self, t, part, include_sound, cc_keys):
        status = self.destination_status(part)
        report = {'delivery': 'skipped', 'sent': [], 'destination_status': status}
        if not include_sound and not cc_keys and cc_keys is not None:
            return report
        if part['destination']['kind'] == 'internal':
            if self._console is None:
                return report
            sf = self._sf_id() if callable(self._sf_id) else (self._sf_id or 1)
            drum = self._drum_sf_id() if callable(self._drum_sf_id) else None
            cmds = internal_console_commands(part, sf, include_sound, cc_keys, drum)
            if not cmds:
                return report
            for label, cmd in cmds:          # console fuori da ogni lock
                if not self._console(cmd):
                    report['delivery'] = 'failed'
                    return report
                if label not in report['sent']:    # il sustain sono quattro comandi
                    report['sent'].append(label)
            report['delivery'] = 'sent'
            return report
        if status != 'available':
            return report
        msgs = external_sound_messages(part, include_sound, cc_keys)
        if not msgs:
            return report
        for label, msg in msgs:
            if self.send_track(t, msg, mutable=True) is None:
                report['delivery'] = 'failed'
                return report
            report['sent'].append(label)
        report['delivery'] = 'sent'
        return report

    def set_shared_cc(self, alias, keys):
        """Controller che lo strumento `alias` ha uno solo per tutti i canali (l'espressione dell'organo):
        il valore dato a una parte vale per tutte le parti che suonano quello strumento."""
        with self._cfg_lock:
            self._shared_cc[alias] = frozenset(str(k) for k in keys)

    def cc_siblings(self, t, cc):
        """Altre parti che condividono il controller `cc` della parte `t` (set_shared_cc)."""
        key = str(cc)
        with self._cfg_lock:
            d = self._parts[t]['destination']
            if d['kind'] != 'external' or key not in self._shared_cc.get(d['device_alias'], ()):
                return []
            return [i for i, p in enumerate(self._parts) if i != t and p['destination']['kind'] == 'external'
                    and p['destination']['device_alias'] == d['device_alias']]

    def _share_cc(self, t, key, value):
        # sotto _cfg_lock: copia il valore sulle parti sorelle -> quelle cambiate
        out = []
        for i in self.cc_siblings(t, key):
            if self._parts[i]['cc'].get(key) != value:
                self._parts[i]['cc'][key] = value
                out.append(i)
        return out

    def send_part_cc(self, t, cc, value):
        """CC di una parte (fast path slider, route /cc): stessa risoluzione
        della destinazione. Interno -> console; esterno -> porta. Ritorna
        'sent' | 'failed' | 'skipped'. Un controller condiviso (set_shared_cc) passa anche alle parti sorelle."""
        with self._cfg_lock:
            part = self._parts[t]
            key = str(cc)
            if key in CC_KEYS:
                part['cc'][key] = value
                self._share_cc(t, key, value)
            kind, ch = part['destination']['kind'], part['destination']['channel']
            alias = part['destination']['device_alias']
        if kind == 'internal':
            if key in ROUTER_KEYS and key not in NRPN_KEYS:
                return 'sent'                   # strum, corde reali: li applica il router alle note
            if self._console is None:
                return 'skipped'
            cmds = [f'cc {ch} {c} {v}' for c, v in NRPN_KEYS[key](value)] if key in NRPN_KEYS else [f'cc {ch} {cc} {value}']
            return 'sent' if all(self._console(c) for c in cmds) else 'failed'
        if key in ROUTER_KEYS:
            return 'skipped'
        if self.port_status(alias, 'output') != 'available':
            return 'skipped'
        msg = mido.Message('control_change', channel=ch, control=cc, value=value)
        return 'sent' if self.send_track(t, msg, mutable=True) is not None else 'failed'

    # ── registro dispositivi ───────────────────────────────────────────

    def devices_list(self):
        with self._cfg_lock:
            return [copy.deepcopy(d) for d in (self._devices or {}).values()]

    def _save_registry(self):
        if not self.devices_file or self._devices is None:
            return
        doc = {'schema_version': 1, 'devices': list(self._devices.values())}
        atomic_write_json(self.devices_file, doc)

    def set_device(self, alias, body):
        """Crea/aggiorna un alias (PUT /api/midi/devices/<alias>). Ritorna (creato, device)."""
        if not isinstance(alias, str) or not ALIAS_RE.match(alias):
            raise RouterError('BAD_REQUEST', 'Alias non valido', {'field': 'alias'})
        if not isinstance(body, dict):
            raise RouterError('BAD_REQUEST', 'Corpo JSON oggetto atteso', {'field': ''})
        for k in body:
            if k not in ('label', 'input', 'output', 'controls'):
                raise RouterError('BAD_REQUEST', f'Campo non previsto: {k}', {'field': k})
        with self._cfg_lock:
            devices = dict(self._devices or {})
            old = devices.get(alias)
            dev = copy.deepcopy(old) if old else {'alias': alias, 'label': alias, 'input': None,
                                                  'output': None, 'controls': None}
            if 'label' in body:
                if not isinstance(body['label'], str) or not 1 <= len(body['label']) <= 64:
                    raise RouterError('BAD_REQUEST', 'Etichetta 1..64 caratteri', {'field': 'label'})
                dev['label'] = body['label']
            for direction, names in (('input', self._in_names), ('output', self._out_names)):
                if direction not in body:
                    continue
                v = body[direction]
                if v is None:
                    dev[direction] = None
                elif isinstance(v, dict) and set(v) == {'from_port'}:
                    if v['from_port'] not in names:
                        raise RouterError('BAD_REQUEST', f"Porta {direction} non presente: {v['from_port']}",
                                          {'field': f'{direction}.from_port'})
                    dev[direction] = normalize_port_name(v['from_port'])
                elif isinstance(v, dict) and set(v) == {'descriptor'}:
                    try:
                        _validate_descriptor(v['descriptor'], f'{direction}.descriptor')
                    except RouterError:
                        raise RouterError('BAD_REQUEST', 'Descrittore non valido',
                                          {'field': f'{direction}.descriptor'})
                    dev[direction] = dict(v['descriptor'])
                else:
                    raise RouterError('BAD_REQUEST', f'{direction}: from_port, descriptor o null',
                                      {'field': direction})
            if 'controls' in body:
                try:
                    _validate_controls(body['controls'], 'controls')
                except RouterError:
                    raise RouterError('BAD_REQUEST', 'controls: lista di CC di sez. 3.1 o null',
                                      {'field': 'controls'})
                c = body['controls']
                dev['controls'] = None if c is None else [k for k in CC_KEYS if k in c]
            devices[alias] = dev
            prev = self._devices
            self._devices = devices
            try:
                self._save_registry()
            except Exception:
                self._devices = prev
                raise
            if alias == DEFAULT_INPUT_ALIAS:
                self._bootstrap_unsaved = False   # scelta dell'utente: mai sovrascritta dal bootstrap
        self.refresh_ports()
        return old is None, copy.deepcopy(dev)

    def delete_device(self, alias):
        with self._cfg_lock:
            if not self._devices or alias not in self._devices:
                raise RouterError('NOT_FOUND', f'Dispositivo {alias} inesistente', {'kind': 'device'})
            used = [p['part_id'] for p in self._parts
                    if p['input']['device_alias'] == alias or p['destination']['device_alias'] == alias]
            if used:
                raise RouterError('DEVICE_IN_USE', f'Dispositivo {alias} usato da parti', {'parts': used})
            prev = self._devices
            self._devices = {a: d for a, d in prev.items() if a != alias}
            try:
                self._save_registry()
            except Exception:
                self._devices = prev
                raise
            if alias == DEFAULT_INPUT_ALIAS:
                self._bootstrap_unsaved = False
        self.refresh_ports()

    def select_port(self, alias, direction, port):
        if direction not in ('input', 'output'):
            raise RouterError('BAD_REQUEST', 'direction: input o output', {'field': 'direction'})
        with self._cfg_lock:
            if not self._devices or alias not in self._devices:
                raise RouterError('NOT_FOUND', f'Dispositivo {alias} inesistente', {'kind': 'device'})
            cands = self._candidates.get((alias, direction), [])
            if port not in cands:
                raise RouterError('BAD_REQUEST', 'Porta non tra i candidati ambigui', {'field': 'port'})
            self._selection[(alias, direction)] = port
        self.refresh_ports()
        return self.describe_device(alias)

    def describe_device(self, alias):
        with self._cfg_lock:
            d = copy.deepcopy(self._devices[alias])
            d['status'] = {'input': self.port_status(alias, 'input'),
                           'output': self.port_status(alias, 'output')}
            c = {k[1]: list(v) for k, v in self._candidates.items() if k[0] == alias}
            if c:
                d['candidates'] = c
            return d

    def describe_devices(self):
        with self._cfg_lock:
            return [self.describe_device(a) for a in (self._devices or {})]

    def describe_ports(self, include_all=False):
        with self._cfg_lock:
            def aliases_for(desc, direction):
                k = _desc_key(desc)
                return [a for a, d in (self._devices or {}).items()
                        if d[direction] and _desc_key(d[direction]) == k]
            inputs, outputs = [], []
            for n in self._in_names:
                desc = normalize_port_name(n)
                ex = port_exclusion(desc, 'input')
                if ex and not include_all:
                    continue
                inputs.append({'name': n, 'descriptor': desc, 'aliases': aliases_for(desc, 'input'),
                               'excluded': ex})
            for n in self._out_names:
                desc = normalize_port_name(n)
                ex = port_exclusion(desc, 'output')
                if ex and not include_all:
                    continue
                outputs.append({'name': n, 'descriptor': desc, 'aliases': aliases_for(desc, 'output'),
                                'internal': is_internal_descriptor(desc), 'excluded': ex})
            # Stato di ripristino (sez. 3.5, L2): ultimi ritorni di porta con
            # esito del cleanup. Esposto in GET /api/midi/ports e in `ports_status`.
            return {'inputs': inputs, 'outputs': outputs,
                    'last_recovery': [dict(r) for r in self.last_recovery]}

    def _ports_status_payload_locked(self):
        p = self.describe_ports(False)
        p['devices'] = [{'alias': a, 'status': {'input': self.port_status(a, 'input'),
                                                'output': self.port_status(a, 'output')}}
                        for a in (self._devices or {})]
        p['internal'] = self._internal_status
        return p

    def ports_status_payload(self):
        with self._cfg_lock:
            return self._ports_status_payload_locked()

    # ── emissione eventi (sempre fuori dai lock) ───────────────────────

    def _error_payload(self, name, direction, message, bound=None):
        # `bound`: associazioni del piano in corso (durante l'I/O di una
        # transizione `_bound` pubblicato esclude le porte non ancora aperte).
        alias = None
        for (a, d), n in (self._bound if bound is None else bound).items():
            if n == name and d == direction:
                alias = a
                break
        return {'alias': alias, 'port': name, 'direction': direction, 'status': 'offline',
                'message': message, 'at': time.strftime('%Y-%m-%d %H:%M:%S')}

    def _emit(self, event, payload):
        if self._emit_fn is None:
            return
        try:
            self._emit_fn(event, payload)
        except Exception as e:
            print(f'[Router] Errore emit {event}: {e}')

    def _emit_events(self, events):
        for ev, payload in events:
            self._emit(ev, payload)
