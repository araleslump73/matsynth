"""Collegamenti audio JACK: sorgenti (FluidSynth, Mug-73, tracce audio) -> coppie di uscite della scheda.

Formato salvato in last_state.json, chiave `audio_routes`:
    {"fluidsynth": ["1,2"], "mug73": ["3,4", "5,6"]}
Una sorgente stereo puo' andare su piu' coppie (JACK duplica il segnale) e piu' sorgenti sulla stessa
coppia (JACK le somma). Un'uscita singola ("2") riceve sinistra e destra sommate (mono), per esempio per
lasciare l'altra al click. Lista vuota = sorgente muta.

Equalizzatore (mateq, client JACK stereo con porte in_L/in_R/out_L/out_R): se gira, le sorgenti instradate
sulla coppia `eq_pair` (predefinita "1,2": l'uscita principale) passano da mateq, che esce su quella coppia.
Se mateq non c'e' (non installato, spento, caduto) le sorgenti vanno dritte alle uscite: un guasto
dell'EQ non deve mai togliere l'audio. mateq si tratta come due "uscite" speciali (EQ_IN_L/EQ_IN_R),
cosi' il piano dei collegamenti resta lo stesso.

Riverbero (matrev, stesse porte di mateq, spento di fabbrica: chiave `reverb` e coppia `reverb_pair`): e' un secondo
modulo della stessa famiglia (MODULES, nell'ordine della catena). Su una coppia con piu' moduli le sorgenti entrano nel
primo, ogni modulo esce nel successivo e l'ultimo sulle uscite fisiche: EQ -> riverbero. Ogni modulo vale per la sua
coppia, quindi il riverbero si puo' mettere anche su una coppia diversa da quella dell'EQ. Un modulo assente o
spento viene saltato: la catena si accorcia e, senza nessun modulo, le sorgenti vanno dritte.

Parte pura (validazione, piano dei collegamenti) testata senza JACK. La parte JACK usa libjack via ctypes
(libjack-jackd2-0, installata con jackd2: nessun pacchetto in piu') con un client breve che non si attiva,
quindi non entra nel grafo audio e non puo' causare xrun.

Riga di comando (startfluid.sh, dopo l'avvio di FluidSynth e mug73d):
    python3 jack_routes.py apply /home/matteo/matsynth_web/last_state.json [--wait 8]
"""

import ctypes
import json
import re
import sys
import threading
import time

# Sorgenti note: chiave salvata -> (etichetta, prefisso del client JACK).
SOURCES = {
    'fluidsynth': ('FluidSynth', 'fluidsynth'),
    'mug73': ('Mug-73', 'Mug-73'),
    'organ': ('Organo', 'setBfree'),
    'epiano': ('Piano elettrico', 'EPiano'),
    'solina': ('Solina', 'Solina'),
    'matape': ('Tracce audio', 'matape'),
}
# matape gira solo quando il progetto ha tracce audio (lo collega app.py appena parte): all'avvio la sua
# assenza e' normale e non va aspettata.
ON_DEMAND = ('matape',)
EQ_CLIENT = 'mateq'
REV_CLIENT = 'matrev'
EQ_IN_L, EQ_IN_R = 1001, 1002          # "uscite" speciali: gli ingressi di mateq (le fisiche vanno da 1 a 64)
REV_IN_L, REV_IN_R = 1003, 1004        # e quelli di matrev
# Moduli sul percorso del segnale, nell'ordine della catena: (chiave, client JACK, "uscita" speciale sinistra).
MODULES = (('eq', EQ_CLIENT, EQ_IN_L), ('rev', REV_CLIENT, REV_IN_L))
MODULE_LABELS = {'eq': 'EQ', 'rev': 'Riverbero'}
DEFAULT_EQ_PAIR = '1,2'
DEFAULT_REV_PAIR = '1,2'
MAX_OUTPUTS = 64
MAX_PAIRS_PER_SOURCE = 8
_PAIR = re.compile(r'^(\d{1,2}),(\d{1,2})$')


# ══════════════════ Parte pura ══════════════════

def valid_pair(p):
    """"a,a+1" con a dispari (1,2  3,4  ...), a <= 63."""
    m = _PAIR.match(p) if isinstance(p, str) else None
    if not m:
        return False
    a, b = int(m.group(1)), int(m.group(2))
    return a % 2 == 1 and 1 <= a < MAX_OUTPUTS and b == a + 1


def valid_dest(p):
    """Destinazione di una sorgente: coppia stereo ("3,4") o uscita singola in mono ("3")."""
    return valid_pair(p) or (isinstance(p, str) and p.isdigit() and p[0] != '0' and int(p) <= MAX_OUTPUTS)


def _sorted_pairs(pairs):
    return sorted(set(pairs), key=lambda p: (int(p.split(',')[0]), ',' not in p))


def default_routes(state):
    """Collegamenti quando non ne e' stato salvato nessuno: quelli che startfluid.sh fa da sempre
    (FluidSynth su 1-2 con l'autoconnect, Mug-73 sulla coppia `mug73_outputs`)."""
    state = state if isinstance(state, dict) else {}
    m = state.get('mug73_outputs')
    return {'fluidsynth': ['1,2'], 'mug73': [m if valid_pair(m) else '1,2'], 'organ': ['1,2'], 'epiano': ['1,2'], 'solina': ['1,2'], 'matape': ['1,2']}


def routes_view(state):
    """Collegamenti salvati, con i predefiniti per le sorgenti mancanti o non valide."""
    state = state if isinstance(state, dict) else {}
    out = default_routes(state)
    saved = state.get('audio_routes')
    if isinstance(saved, dict):
        for k in SOURCES:
            v = saved.get(k)
            if isinstance(v, list) and len(v) <= MAX_PAIRS_PER_SOURCE and all(valid_dest(p) for p in v):
                out[k] = _sorted_pairs(v)
    return out


def enabled_routes(routes, state):
    """Senza i motori facoltativi spenti (Mug-73, organo, piano elettrico): non vanno aspettati ne' segnalati mancanti."""
    return {k: v for k, v in routes.items() if k not in ('mug73', 'organ', 'epiano', 'solina') or state.get(k) is True}


def routes_update(data):
    """Corpo di POST /api/audio_routes -> (collegamenti, None) oppure (None, messaggio)."""
    if not isinstance(data, dict) or not data:
        return None, 'atteso un oggetto {sorgente: ["1,2", ...]}'
    out = {}
    for k, v in data.items():
        if k not in SOURCES:
            return None, f'sorgente sconosciuta: {k}'
        if not isinstance(v, list) or len(v) > MAX_PAIRS_PER_SOURCE:
            return None, f'{k}: attesa una lista di al massimo {MAX_PAIRS_PER_SOURCE} coppie'
        for p in v:
            if not valid_dest(p):
                return None, f'{k}: uscita non valida {p!r} (esempi: "1,2", "3,4", "2" in mono)'
        out[k] = _sorted_pairs(v)
    return out, None


def wanted_channels(pairs):
    """["1,2", "5,6"] -> ({1, 5}, {2, 6}): uscite del canale sinistro e del destro."""
    left, right = set(), set()
    for p in pairs:
        a, _, b = p.partition(',')
        left.add(int(a))
        right.add(int(b or a))
    return left, right


def plan(current, wanted):
    """Per un canale: uscite collegate ora e volute -> (da collegare, da scollegare), ordinate."""
    return sorted(wanted - current), sorted(current - wanted)


def usable_pairs(pairs, n_out):
    """Coppie che la scheda ha davvero -> (utilizzabili, assenti). Se le volute ci sono ma nessuna esiste
    (per esempio collegamenti preparati per l'XR18 e avvio con il Fantom) si ripiega su 1-2: un synth muto
    per una scheda diversa sarebbe peggio. Lista vuota voluta (synth muto) resta vuota."""
    usable = [p for p in pairs if int(p.split(',')[-1]) <= n_out]
    absent = [p for p in pairs if p not in usable]
    if pairs and not usable and n_out >= 2:
        usable = ['1,2']
    return usable, absent


def live_pairs(left, right):
    """Collegamenti letti da JACK -> (coppie, irregolare). Irregolare = qualcosa che la matrice non
    rappresenta (un canale solo, canali incrociati, coppie pari): va mostrato, non nascosto. Un'uscita che
    riceve sinistra e destra senza far parte di una coppia e' un collegamento mono."""
    pairs = []
    for a in sorted(left):
        if a % 2 == 1 and a + 1 in right:
            pairs.append(f'{a},{a + 1}')
    covered_l, covered_r = wanted_channels(pairs)
    extra = (set(left) - covered_l) | (set(right) - covered_r)
    pairs = _sorted_pairs(pairs + [str(n) for n in extra if n in left and n in right])
    covered_l, covered_r = wanted_channels(pairs)
    return pairs, (set(left) != covered_l or set(right) != covered_r)


def playback_index(port_name):
    """"system:playback_7" -> 7; None per altri nomi."""
    m = re.match(r'^system:playback_(\d+)$', port_name or '')
    return int(m.group(1)) if m else None


def channel_index(port_name):
    """Come playback_index, e inoltre "mateq:in_L" -> EQ_IN_L, "matrev:in_R" -> REV_IN_R, ecc."""
    for _key, client, lo in MODULES:
        if port_name == f'{client}:in_L':
            return lo
        if port_name == f'{client}:in_R':
            return lo + 1
    return playback_index(port_name)


def destination_port(n):
    """Numero di "uscita" -> nome della porta JACK."""
    for _key, client, lo in MODULES:
        if n == lo:
            return f'{client}:in_L'
        if n == lo + 1:
            return f'{client}:in_R'
    return f'system:playback_{n}'


def input_channels(state):
    """Ingresso di registrazione salvato (`audio_input`): [n] mono, [n, n+1] stereo, [] nessuno."""
    v = state.get('audio_input') if isinstance(state, dict) else None
    if (isinstance(v, list) and 1 <= len(v) <= 2 and all(isinstance(n, int) and not isinstance(n, bool)
                                                         and 1 <= n <= MAX_OUTPUTS for n in v)
            and (len(v) == 1 or v[1] == v[0] + 1)):
        return list(v)
    return []


def eq_pair_of(state):
    """Coppia che passa dall'EQ secondo lo stato salvato, o None se l'EQ e' spento (`eq.enabled` false)."""
    state = state if isinstance(state, dict) else {}
    eq = state.get('eq')
    if isinstance(eq, dict) and eq.get('enabled') is False:
        return None
    p = state.get('eq_pair')
    return p if valid_pair(p) else DEFAULT_EQ_PAIR


def rev_pair_of(state):
    """Coppia che passa dal riverbero secondo lo stato salvato, o None se e' spento (di fabbrica lo e':
    serve `reverb.enabled` vero)."""
    state = state if isinstance(state, dict) else {}
    rv = state.get('reverb')
    if not (isinstance(rv, dict) and rv.get('enabled') is True):
        return None
    p = state.get('reverb_pair')
    return p if valid_pair(p) else DEFAULT_REV_PAIR


def expand_eq(conns, eq_pair, side, rev_pair=None):
    """Collegamenti letti da JACK -> solo uscite fisiche: l'ingresso di un modulo vale la coppia di quel modulo
    (`side` 0 = sinistra, 1 = destra)."""
    out = {c for c in conns if c < EQ_IN_L}
    for pair, lo in ((eq_pair, EQ_IN_L), (rev_pair, REV_IN_L)):
        if pair and valid_pair(pair) and any(lo <= c <= lo + 1 for c in conns):
            out.add(int(pair.split(',')[side]))
    return out


# ══════════════════ JACK (ctypes) ══════════════════

_JackNoStartServer = 0x01
_JackPortIsInput, _JackPortIsOutput, _JackPortIsPhysical = 0x1, 0x2, 0x4
_AUDIO = b'32 bit float mono audio'
_EEXIST = 17
_lib = None
_lib_lock = threading.Lock()
_ERR_CB = ctypes.CFUNCTYPE(None, ctypes.c_char_p)
_silent = _ERR_CB(lambda msg: None)   # libjack scrive su stderr se il server non c'e': normale qui


class JackUnavailable(Exception):
    pass


def _load():
    global _lib
    with _lib_lock:
        if _lib is None:
            try:
                lib = ctypes.CDLL('libjack.so.0')
            except OSError as e:
                raise JackUnavailable(f'libjack non trovata ({e})')
            lib.jack_client_open.restype = ctypes.c_void_p
            lib.jack_client_close.argtypes = [ctypes.c_void_p]
            lib.jack_get_ports.restype = ctypes.c_void_p
            lib.jack_get_ports.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_ulong]
            lib.jack_port_by_name.restype = ctypes.c_void_p
            lib.jack_port_by_name.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.jack_port_get_all_connections.restype = ctypes.c_void_p
            lib.jack_port_get_all_connections.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            lib.jack_connect.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
            lib.jack_disconnect.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
            lib.jack_get_sample_rate.restype = ctypes.c_uint32
            lib.jack_get_sample_rate.argtypes = [ctypes.c_void_p]
            lib.jack_get_buffer_size.restype = ctypes.c_uint32
            lib.jack_get_buffer_size.argtypes = [ctypes.c_void_p]
            lib.jack_free.argtypes = [ctypes.c_void_p]
            lib.jack_set_error_function(_silent)
            lib.jack_set_info_function(_silent)
            _lib = lib
        return _lib


class Jack:
    """Client JACK breve (with Jack() as j: ...). Non si attiva: legge e cambia solo i collegamenti."""

    def __enter__(self):
        self.lib = _load()
        status = ctypes.c_int(0)
        self.c = self.lib.jack_client_open(b'matsynth-routes', ctypes.c_int(_JackNoStartServer), ctypes.byref(status))
        if not self.c:
            raise JackUnavailable('JACK non attivo')
        return self

    def __exit__(self, *exc):
        self.lib.jack_client_close(self.c)
        return False

    def _names(self, ptr):
        if not ptr:
            return []
        arr = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_char_p))
        out, i = [], 0
        while arr[i]:
            out.append(arr[i].decode('utf-8', 'replace'))
            i += 1
        self.lib.jack_free(ptr)
        return out

    def rate(self):
        return int(self.lib.jack_get_sample_rate(self.c))

    def buffer(self):
        return int(self.lib.jack_get_buffer_size(self.c))

    def outputs(self):
        """Numero di uscite fisiche (system:playback_N)."""
        idx = [playback_index(n) for n in
               self._names(self.lib.jack_get_ports(self.c, None, _AUDIO, _JackPortIsInput | _JackPortIsPhysical))]
        return max([i for i in idx if i] or [0])

    def source_ports(self, client):
        """Prime due uscite audio del client (sinistra, destra), o None se il client non c'e'."""
        names = self._names(self.lib.jack_get_ports(self.c, ('^' + re.escape(client) + ':').encode(), _AUDIO,
                                                    _JackPortIsOutput))
        return (names[0], names[1]) if len(names) >= 2 else None

    def connections(self, port):
        """Uscite fisiche a cui e' collegata la porta: {1, 2, ...}."""
        p = self.lib.jack_port_by_name(self.c, port.encode())
        if not p:
            return set()
        idx = (channel_index(n) for n in self._names(self.lib.jack_port_get_all_connections(self.c, p)))
        return {i for i in idx if i}

    def connect(self, port, n):
        r = self.lib.jack_connect(self.c, port.encode(), destination_port(n).encode())
        return r == 0 or r == _EEXIST

    def disconnect(self, port, n):
        return self.lib.jack_disconnect(self.c, port.encode(), destination_port(n).encode()) == 0

    def link_midi(self, pattern, dst):
        """Collega a `dst` le uscite MIDI il cui nome corrisponde all'espressione `pattern` (come `midi.port` di
        setBfree). -> porte collegate a `dst` dopo l'operazione."""
        names = self._names(self.lib.jack_get_ports(self.c, None, b'8 bit raw midi', _JackPortIsOutput))
        for n in names:
            if re.match(pattern, n):
                self.lib.jack_connect(self.c, n.encode(), dst.encode())
        p = self.lib.jack_port_by_name(self.c, dst.encode())
        return self._names(self.lib.jack_port_get_all_connections(self.c, p)) if p else []

    def captures(self):
        """Numero di ingressi fisici aperti da JACK (system:capture_N)."""
        names = self._names(self.lib.jack_get_ports(self.c, b'^system:capture_', _AUDIO,
                                                    _JackPortIsOutput | _JackPortIsPhysical))
        return len(names)

    def link_input(self, channels, client='matape'):
        """Collega gli ingressi della scheda scelti (1 = mono, 2 = stereo) a <client>:in_L / in_R, e nient'altro.
        -> True se riuscito."""
        ok = True
        for side, port in enumerate((f'{client}:in_L', f'{client}:in_R')):
            want = f'system:capture_{channels[side]}' if side < len(channels) else None
            p = self.lib.jack_port_by_name(self.c, port.encode())
            have = self._names(self.lib.jack_port_get_all_connections(self.c, p)) if p else []
            for src in have:
                if src != want:
                    ok &= self.lib.jack_disconnect(self.c, src.encode(), port.encode()) == 0
            if want and want not in have:
                r = self.lib.jack_connect(self.c, want.encode(), port.encode())
                ok &= r in (0, _EEXIST)
        return bool(ok)

    def link_click(self, channels, port='matape:click'):
        """Uscita del click (mono) sulle uscite scelte e su nient'altro. Se la scheda non ne ha nessuna di quelle
        volute si ripiega su 1-2. -> True se riuscito."""
        if not self.lib.jack_port_by_name(self.c, port.encode()):
            return False
        n_out = self.outputs()
        want = {n for n in channels if n <= n_out}
        if channels and not want:
            want = {n for n in (1, 2) if n <= n_out}
        add, remove = plan(self.connections(port), want)
        ok = True
        for n in remove:
            ok &= self.disconnect(port, n)
        for n in add:
            ok &= self.connect(port, n)
        return bool(ok)

    def module_present(self, client):
        """Il client (mateq, matrev) e' nel grafo con le sue quattro porte."""
        names = self._names(self.lib.jack_get_ports(self.c, ('^' + re.escape(client) + ':').encode(), _AUDIO, 0))
        return len(names) >= 4

    def eq_present(self):
        return self.module_present(EQ_CLIENT)

    def rev_present(self):
        return self.module_present(REV_CLIENT)

    def link_out(self, client, left, right):
        """Uscite del modulo sulle "uscite" `left` (sinistra) e `right` (destra) e su nient'altro: fisiche o
        ingressi di un altro modulo. -> True se riuscito."""
        ok = True
        for port, want in ((f'{client}:out_L', set(left)), (f'{client}:out_R', set(right))):
            add, remove = plan(self.connections(port), want)
            for n in remove:
                ok &= self.disconnect(port, n)
            for n in add:
                ok &= self.connect(port, n)
        return ok


def status(jack_factory=Jack, eq_pair=None, rev_pair=None):
    """Stato reale: {'running', 'rate', 'buffer', 'outputs', 'eq', 'rev', 'live': {sorgente: {...}}}.
    `eq_pair`, `rev_pair`: coppie dei moduli, per leggere come "su quella coppia" le sorgenti collegate a loro."""
    try:
        with jack_factory() as j:
            live = {}
            for k, (_, client) in SOURCES.items():
                ports = j.source_ports(client)
                if not ports:
                    live[k] = {'present': False, 'pairs': [], 'irregular': False}
                    continue
                pairs, irregular = live_pairs(expand_eq(j.connections(ports[0]), eq_pair, 0, rev_pair),
                                              expand_eq(j.connections(ports[1]), eq_pair, 1, rev_pair))
                live[k] = {'present': True, 'pairs': pairs, 'irregular': irregular}
            has_eq = bool(getattr(j, 'eq_present', lambda: False)())
            has_rev = bool(getattr(j, 'rev_present', lambda: False)())
            return {'running': True, 'rate': j.rate(), 'buffer': j.buffer(), 'outputs': j.outputs(),
                    'eq': {'present': has_eq}, 'rev': {'present': has_rev}, 'live': live}
    except JackUnavailable as e:
        return {'running': False, 'reason': str(e)}


def module_available(client, jack_factory=Jack):
    """Il modulo (mateq, matrev) e' in esecuzione (porte presenti nel grafo JACK)?"""
    key = {c: k for k, c, _lo in MODULES}.get(client)
    try:
        with jack_factory() as j:
            return bool(getattr(j, key + '_present', lambda: False)()) if key else False
    except JackUnavailable:
        return False


def eq_available(jack_factory=Jack):
    """mateq e' in esecuzione (porte presenti nel grafo JACK)?"""
    return module_available(EQ_CLIENT, jack_factory)


def apply(routes, jack_factory=Jack, eq_pair=None, rev_pair=None):
    """Porta i collegamenti delle sorgenti presenti a quelli voluti (solo verso le uscite fisiche e mateq; altri
    collegamenti restano). Con `eq_pair` / `rev_pair` e il modulo presente, le sorgenti su quella coppia passano da
    lui (EQ prima, riverbero dopo se stanno sulla stessa coppia).
    -> {'running', 'applied': [sorgenti], 'missing': [...], 'errors': [...], 'eq': bool, 'rev': bool}."""
    res = {'running': False, 'applied': [], 'missing': [], 'errors': [], 'eq': False, 'rev': False}
    try:
        with jack_factory() as j:
            res['running'] = True
            n_out = j.outputs()
            mod_pair = {}                  # moduli in uso: chiave -> coppia
            for key, pair in (('eq', eq_pair), ('rev', rev_pair)):
                if (pair and valid_pair(pair) and int(pair.split(',')[1]) <= n_out
                        and getattr(j, key + '_present', lambda: False)()):
                    mod_pair[key] = pair
                    res[key] = True
            first_in = {key: lo for key, _client, lo in MODULES}

            def chain(pair):
                return [key for key, _client, _lo in MODULES if mod_pair.get(key) == pair]
            for k, pairs in routes.items():
                if k not in SOURCES:
                    continue
                ports = j.source_ports(SOURCES[k][1])
                if not ports:
                    if k not in ON_DEMAND:
                        res['missing'].append(k)
                    continue
                ok = True
                usable, absent = usable_pairs(pairs, n_out)
                if absent:
                    msg = (f'{SOURCES[k][0]}: uscite {", ".join(p.replace(",", "-") for p in absent)} '
                           f'assenti su questa scheda ({n_out} uscite)')
                    if not any(p in pairs for p in usable):
                        msg += ': resta su 1-2'
                    res['errors'].append(msg)
                direct = [p for p in usable if not chain(p)]
                wants = wanted_channels(direct)
                for p in usable:
                    if chain(p):
                        wants[0].add(first_in[chain(p)[0]])
                        wants[1].add(first_in[chain(p)[0]] + 1)
                for port, want in zip(ports, wants):
                    add, remove = plan(j.connections(port), want)
                    for n in remove:
                        ok &= j.disconnect(port, n)
                    for n in add:
                        ok &= j.connect(port, n)
                if ok:
                    res['applied'].append(k)
                else:
                    res['errors'].append(f'{SOURCES[k][0]}: collegamento rifiutato da JACK')
            for key, client, _lo in MODULES:
                if key not in mod_pair:
                    continue
                pair = mod_pair[key]
                ch = chain(pair)
                if ch.index(key) + 1 < len(ch):          # esce nel modulo successivo della catena
                    nxt = first_in[ch[ch.index(key) + 1]]
                    left, right = {nxt}, {nxt + 1}
                else:                                    # ultimo: sulle uscite fisiche
                    left, right = {int(pair.split(',')[0])}, {int(pair.split(',')[1])}
                if not j.link_out(client, left, right):
                    res['errors'].append(f'{MODULE_LABELS[key]}: uscita di {client} non collegata')
    except JackUnavailable as e:
        res['reason'] = str(e)
    return res


def _main(argv):
    if len(argv) < 3 or argv[1] != 'apply':
        print('uso: jack_routes.py apply <last_state.json> [--wait secondi] [--eq | --no-eq] [--rev | --no-rev]', file=sys.stderr)
        return 2
    wait = float(argv[argv.index('--wait') + 1]) if '--wait' in argv else 0.0
    try:
        with open(argv[2], encoding='utf-8') as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    # --eq / --rev: startfluid.sh ha avviato il modulo (con questi flag si applica anche senza collegamenti salvati);
    # --no-eq / --no-rev: il supervisore dopo un guasto del modulo (le sorgenti tornano dritte). Un modulo non
    # nominato conta se e' acceso nello stato; se manca dal grafo JACK la catena lo salta da sola.
    eq_pair = None if '--no-eq' in argv else eq_pair_of(state)
    rev_pair = None if '--no-rev' in argv else rev_pair_of(state)
    # Senza collegamenti salvati si applica solo se un flag lo chiede: un modulo appena avviato e acceso, oppure
    # caduto (le sorgenti collegate a lui hanno perso il collegamento e vanno rimesse sulle uscite).
    wanted = (('--eq' in argv and eq_pair) or ('--rev' in argv and rev_pair)
              or '--no-eq' in argv or '--no-rev' in argv)
    if not isinstance(state.get('audio_routes'), dict) and not wanted:
        print('[jack_routes] nessun collegamento salvato: restano quelli di avvio')
        return 0
    routes = routes_view(state)
    routes = enabled_routes(routes, state)
    deadline = time.time() + wait
    while True:
        res = apply(routes, eq_pair=eq_pair, rev_pair=rev_pair)
        if not res['missing'] or time.time() >= deadline:
            break
        time.sleep(0.5)                  # mug73d o FluidSynth non hanno ancora registrato le porte
    time.sleep(1)                        # un autoconnect in ritardo non deve vincere sui collegamenti salvati
    res = apply(routes, eq_pair=eq_pair, rev_pair=rev_pair)
    print('[jack_routes] ' + json.dumps(res, ensure_ascii=False))
    return 0 if res['running'] and not res['errors'] and not res['missing'] else 1


if __name__ == '__main__':
    sys.exit(_main(sys.argv))
