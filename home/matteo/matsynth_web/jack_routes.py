"""Collegamenti audio JACK: sorgenti (FluidSynth, Mug-73, tracce audio) -> coppie di uscite della scheda.

Formato salvato in last_state.json, chiave `audio_routes`:
    {"fluidsynth": ["1,2"], "mug73": ["3,4", "5,6"]}
Una sorgente stereo puo' andare su piu' coppie (JACK duplica il segnale) e piu' sorgenti sulla stessa
coppia (JACK le somma). Un'uscita singola ("2") riceve sinistra e destra sommate (mono), per esempio per
lasciare l'altra al click. Lista vuota = sorgente muta.

Effetti (EQ e riverbero, istanze libere): vivono tutti in matfx, un solo client JACK (vedi fx_link.py per il modello e
home/matteo/mateq/fxgraph.h per il protocollo). Una sorgente puo' entrare in un effetto "insert" (il suo collegamento
diretto verso la coppia su cui l'effetto esce sparisce, le altre coppie restano) e/o alimentare un riverbero "send"
con un livello. Se matfx non c'e' (non installato, caduto) o l'istanza e' spenta le sorgenti vanno dritte alle uscite:
un guasto degli effetti non deve mai togliere l'audio. Le catene fra effetti sono interne a matfx.

Stadio Master (master_link.py, anch'esso in matfx): acceso, cio' che andrebbe sulle uscite 1 e 2 va invece in
matfx:master_in_L/R e matfx:master_out_L/R va su 1-2; gli effetti che escono su 1-2 entrano nel Master dall'interno.
Se le sue porte non compaiono resta spento e le sorgenti vanno dritte.

Parte pura (validazione, piano dei collegamenti) testata senza JACK. La parte JACK usa libjack via ctypes
(libjack-jackd2-0, installata con jackd2: nessun pacchetto in piu') con un client breve che non si attiva,
quindi non entra nel grafo audio e non puo' causare xrun.

Riga di comando (startfluid.sh, dopo l'avvio di FluidSynth e mug73d):
    python3 jack_routes.py apply /home/matteo/matsynth_web/last_state.json [--wait 8] [--no-fx]
(--no-fx: matfx e' caduto, le sorgenti tornano dritte alle uscite)
"""

import ctypes
import json
import re
import signal
import sys
import threading
import time

import fx_link
import master_link

# Sorgenti note: chiave salvata -> (etichetta, prefisso del client JACK).
SOURCES = {
    'fluidsynth': ('FluidSynth', 'fluidsynth'),
    'mug73': ('Mug-73', 'Mug-73'),
    'organ': ('Organo', 'setBfree'),
    'epiano': ('Piano elettrico', 'EPiano'),
    'solina': ('Solina', 'Solina'),
    'mellotron': ('Mellotron', 'Mellotron'),
    'dx7': ('DX7', 'DX7'),
    'matdrum': ('Matdrum', 'Matdrum'),
    'amsynth': ('Amsynth', 'Amsynth'),
    'cguitar': ('Chitarra classica', 'Classica'),
    'matape': ('Tracce audio', 'matape'),
}
# matape gira solo quando il progetto ha tracce audio, i motori solo quando una traccia li usa (li collega app.py
# appena partono): all'avvio la loro assenza e' normale e non va aspettata.
ON_DEMAND = ('matape', 'mug73', 'organ', 'epiano', 'solina', 'mellotron', 'dx7', 'matdrum', 'amsynth', 'cguitar')     # idem i motori (engines.py)
FX_CLIENT = 'matfx'
FX_ALIVE = FX_CLIENT + ':alive'      # porta sempre presente: matfx e' in esecuzione anche senza istanze
MAX_OUTPUTS = 64
MAX_PAIRS_PER_SOURCE = 8
_PAIR = re.compile(r'^(\d{1,2}),(\d{1,2})$')
track_outputs = None    # funzione() -> {id traccia: coppia}: tracce audio con uscita scelta, anche senza insert (app.py)
on_direct = None      # funzione(lista di id traccia): app.py la usa per dire a matape quali tracce hanno uscita diretta
AUX_PORT = re.compile(r'^[^:]+:((aux|t)\d_[LR]|rev_[lr])$')   # matape:aux0_L ... (send per traccia audio), matape:t0_L ... (uscita diretta), Matdrum:rev_l (send al riverbero)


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
    return {'fluidsynth': ['1,2'], 'mug73': [m if valid_pair(m) else '1,2'], 'organ': ['1,2'], 'epiano': ['1,2'], 'solina': ['1,2'], 'mellotron': ['1,2'], 'dx7': ['1,2'], 'matdrum': ['1,2'], 'amsynth': ['1,2'], 'cguitar': ['1,2'], 'matape': ['1,2']}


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


def playback_name(n):
    return f'system:playback_{n}'


def is_ours(port_name):
    """Collegamenti che questo modulo gestisce: uscite fisiche e porte di matfx (altri restano come sono)."""
    return playback_index(port_name) is not None or (port_name or '').startswith(FX_CLIENT + ':')


def input_channels(state):
    """Ingresso di registrazione salvato (`audio_input`): [n] mono, [n, n+1] stereo, [] nessuno."""
    v = state.get('audio_input') if isinstance(state, dict) else None
    if (isinstance(v, list) and 1 <= len(v) <= 2 and all(isinstance(n, int) and not isinstance(n, bool)
                                                         and 1 <= n <= MAX_OUTPUTS for n in v)
            and (len(v) == 1 or v[1] == v[0] + 1)):
        return list(v)
    return []


def fx_of(state):
    """Istanze degli effetti dallo stato salvato (con la migrazione dalle vecchie chiavi eq / reverb)."""
    return fx_link.instances(state, routes_view(state))


_FX_IN = re.compile(r'^matfx:([a-z0-9_]+?)_in_([LR])$')


def physical_view(names, side, fx):
    """Collegamenti letti da JACK (nomi) -> solo uscite fisiche: l'ingresso di un effetto acceso vale la coppia su cui
    esce (`side` 0 = sinistra, 1 = destra). I send non sono un instradamento e non contano."""
    by = {i['id']: i for i in fx or ()}
    out = set()
    for n in names:
        k = playback_index(n)
        if k:
            out.add(k)
            continue
        if n in master_link.IN_PORTS:                # il Master esce su 1-2
            out.add(master_link.IN_PORTS.index(n) + 1)
            continue
        m = _FX_IN.match(n)
        inst = by.get(m.group(1)) if m else None
        if inst and inst['on'] and inst['mode'] == 'insert' and m.group(2) == 'LR'[side]:
            out.add(int(fx_link.final_pair(fx, inst).split(',')[side]))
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
        names = [n for n in names if not AUX_PORT.match(n)]       # i bus aux di matape non sono l'uscita principale
        return (names[0], names[1]) if len(names) >= 2 else None

    def track_ports(self, track):
        """Uscita diretta (sinistra, destra) di una traccia audio di matape, o None se non c'e'."""
        names = self._names(self.lib.jack_get_ports(self.c, f'^matape:t{int(track)}_[LR]$'.encode(), _AUDIO, _JackPortIsOutput))
        left = f'matape:t{int(track)}_L'
        right = f'matape:t{int(track)}_R'
        return (left, right) if left in names and right in names else None

    def port_exists(self, port):
        return bool(self.lib.jack_port_by_name(self.c, port.encode()))

    def connections(self, port):
        """Porte nostre (uscite fisiche e porte di matfx) a cui e' collegata, per nome."""
        p = self.lib.jack_port_by_name(self.c, port.encode())
        if not p:
            return set()
        return {n for n in self._names(self.lib.jack_port_get_all_connections(self.c, p)) if is_ours(n)}

    def physical(self, port):
        """Uscite fisiche a cui e' collegata la porta: {1, 2, ...}."""
        return {i for i in (playback_index(n) for n in self.connections(port)) if i}

    def connect(self, port, dest):
        """`dest`: nome di porta oppure numero di uscita fisica."""
        dest = playback_name(dest) if isinstance(dest, int) else dest
        r = self.lib.jack_connect(self.c, port.encode(), dest.encode())
        return r == 0 or r == _EEXIST

    def disconnect(self, port, dest):
        dest = playback_name(dest) if isinstance(dest, int) else dest
        return self.lib.jack_disconnect(self.c, port.encode(), dest.encode()) == 0

    def fx_ports(self):
        """Porte audio di matfx presenti nel grafo."""
        return set(self._names(self.lib.jack_get_ports(self.c, ('^' + re.escape(FX_CLIENT) + ':').encode(), _AUDIO, 0)))

    def fx_present(self):
        return FX_ALIVE in self.fx_ports()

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
        volute si ripiega su 1-2. Col Master acceso 1 e 2 sono i suoi ingressi. -> True se riuscito."""
        if not self.lib.jack_port_by_name(self.c, port.encode()):
            return False
        n_out = self.outputs()
        want = {n for n in channels if n <= n_out}
        if channels and not want:
            want = {n for n in (1, 2) if n <= n_out}
        m_on = master_link.IN_PORTS[0] in self.fx_ports()
        add, remove = plan(self.connections(port), {master_link.dest(n, m_on) for n in want})
        ok = True
        for n in remove:
            ok &= self.disconnect(port, n)
        for n in add:
            ok &= self.connect(port, n)
        return bool(ok)


def status(jack_factory=None, fx=None, master=None):
    """Stato reale: {'running', 'rate', 'buffer', 'outputs', 'fx': {'present', 'master'}, 'live': {sorgente: {...}}}.
    `fx`: istanze degli effetti, per leggere come "su quella coppia" le sorgenti collegate a un insert (o al Master).
    `master` non serve qui: lo accetta per avere gli stessi argomenti di apply."""
    try:
        with (jack_factory or Jack)() as j:
            live = {}
            for k, (_, client) in SOURCES.items():
                ports = j.source_ports(client)
                if not ports:
                    live[k] = {'present': False, 'pairs': [], 'irregular': False}
                    continue
                pairs, irregular = live_pairs(physical_view(j.connections(ports[0]), 0, fx),
                                              physical_view(j.connections(ports[1]), 1, fx))
                live[k] = {'present': True, 'pairs': pairs, 'irregular': irregular}
            fxp = getattr(j, 'fx_ports', lambda: set())()
            return {'running': True, 'rate': j.rate(), 'buffer': j.buffer(), 'outputs': j.outputs(),
                    'fx': {'present': bool(getattr(j, 'fx_present', lambda: False)()),
                           'master': master_link.IN_PORTS[0] in fxp}, 'live': live}
    except JackUnavailable as e:
        return {'running': False, 'reason': str(e)}


def fx_available(jack_factory=None):
    """matfx e' in esecuzione?"""
    try:
        with (jack_factory or Jack)() as j:
            return bool(getattr(j, 'fx_present', lambda: False)())
    except JackUnavailable:
        return False


def apply(routes, jack_factory=None, fx=None, with_params=False, fx_wait=1.5, send=fx_link.send_graph, master=None):
    """Porta i collegamenti delle sorgenti presenti a quelli voluti (solo verso le uscite fisiche e matfx; altri
    collegamenti restano). `fx`: istanze degli effetti (None = senza effetti e senza toccare matfx, per esempio
    dopo un suo guasto): si manda il grafo a matfx (con i valori delle manopole se `with_params`), si aspetta le sue
    porte fino a `fx_wait` secondi e un'istanza che non compare conta come assente (le sorgenti vanno dritte).
    `master`: valori dello stadio Master (master_link.view); conta solo con `fx` (matfx) e se le sue porte compaiono.
    -> {'running', 'applied': [sorgenti], 'missing': [...], 'errors': [...], 'fx': bool (almeno un effetto in uso),
    'master': bool (Master in uso)}."""
    res = {'running': False, 'applied': [], 'missing': [], 'errors': [], 'fx': False, 'master': False}
    try:
        with (jack_factory or Jack)() as j:
            res['running'] = True
            n_out = j.outputs()
            eff = []
            m_on = fx is not None and master_link.active(master) and n_out >= 2
            if fx is not None:
                eff = [dict(i) for i in fx]
                too_far = [i['id'] for i in eff if i['on'] and int(fx_link.final_pair(eff, i).split(',')[1]) > n_out]
                for i in eff:
                    if i['id'] in too_far:
                        i['on'] = False
                if m_on:
                    send(eff, with_params, master=master)
                else:
                    send(eff, with_params)
                want = fx_link.expected_ports(eff, master if m_on else None)
                deadline = time.time() + fx_wait
                while want and not want <= j.fx_ports() and time.time() < deadline:
                    time.sleep(0.05)
                have = j.fx_ports()
                for i in eff:
                    if i['on'] and not fx_link.expected_ports([i]) <= have:
                        i['on'] = False                      # matfx non c'e' (o non ha ancora questa istanza)
                res['fx'] = any(i['on'] for i in eff)
                m_on = m_on and set(master_link.IN_PORTS + master_link.OUT_PORTS) <= have
                res['master'] = m_on

            own = dict(track_outputs() or {}) if track_outputs is not None else {}
            if fx is not None and on_direct is not None:     # matape registra le porte; poi richiama apply (on_direct di AudioEngine)
                on_direct(sorted(set(fx_link.separate_tracks(eff)) | set(own)))
            # Sorgenti, piu' le tracce audio con uscita diretta (matape:t<i>), che escono dalla matrice di matape.
            jobs = [(k, SOURCES[k][1], pairs) for k, pairs in routes.items() if k in SOURCES]
            if isinstance(routes.get('matape'), list):
                jobs += [(fx_link.track_key(t), 'matape', [own[t]] if t in own else routes['matape'])
                         for t in sorted(set(fx_link.separate_tracks(eff)) | set(own))]
            for k, client, pairs in jobs:
                track = k in fx_link.TRACK_KEYS
                label = SOURCES['matape'][0] if track else SOURCES[k][0]
                if track:
                    ports = j.track_ports(fx_link.TRACK_KEYS.index(k)) if hasattr(j, 'track_ports') else None
                else:
                    ports = j.source_ports(client)
                if not ports:
                    if k not in ON_DEMAND and not track:
                        res['missing'].append(k)
                    continue
                ok = True
                usable, absent = usable_pairs(pairs, n_out)
                if absent and not track:                 # per le tracce lo dice gia' matape
                    msg = (f'{label}: uscite {", ".join(p.replace(",", "-") for p in absent)} '
                           f'assenti su questa scheda ({n_out} uscite)')
                    if not any(p in pairs for p in usable):
                        msg += ': resta su 1-2'
                    res['errors'].append(msg)
                sp = fx_link.track_plan(k, usable, eff) if track else fx_link.source_plan(k, usable, eff)
                wl, wr = wanted_channels(sp['direct'])
                wants = [{master_link.dest(n, m_on) for n in wl}, {master_link.dest(n, m_on) for n in wr}]
                by = {i['id']: i for i in eff}
                for side in (0, 1):
                    wants[side].update(fx_link.in_port(by[i], side) for i in sp['inserts'])
                    wants[side].update(fx_link.send_port(i, k, side) for i, _lv in sp['sends'])
                for port, want in zip(ports, wants):
                    add, remove = plan(j.connections(port), want)
                    for n in remove:
                        ok &= j.disconnect(port, n)
                    for n in add:
                        ok &= j.connect(port, n)
                if ok:
                    if not track:
                        res['applied'].append(k)
                else:
                    res['errors'].append(f'{label}: collegamento rifiutato da JACK')

            _link_aux(j, eff)

            for i in eff:                                    # uscita di ogni effetto: coppia fisica o niente (catena interna)
                if not i['on']:
                    continue
                kind, v = fx_link.resolve_out(eff, i)
                pair = v.split(',') if kind == 'pair' and not (m_on and v == master_link.PAIR) else ()   # nel Master: dentro matfx
                for side in (0, 1):
                    port = fx_link.out_port(i['id'], side)
                    want = {playback_name(int(pair[side]))} if pair else set()
                    add, remove = plan(j.connections(port), want)
                    ok = all([j.disconnect(port, n) for n in remove] + [j.connect(port, n) for n in add])
                    if not ok:
                        res['errors'].append(f"{i['id']}: uscita non collegata")
            if m_on:                                         # il Master sulle uscite 1-2
                for side in (0, 1):
                    port = master_link.OUT_PORTS[side]
                    add, remove = plan(j.connections(port), {playback_name(side + 1)})
                    if not all([j.disconnect(port, n) for n in remove] + [j.connect(port, n) for n in add]):
                        res['errors'].append('Master: uscita non collegata')
    except JackUnavailable as e:
        res['reason'] = str(e)
    return res


def aux_port(k, side):
    """Porta del bus ausiliario k di matape (send per traccia audio), sinistra 0 / destra 1."""
    return f"matape:aux{k}_{'LR'[side]}"


def _link_aux(j, eff):
    """Bus ausiliari di matape (e send al riverbero della Matdrum) -> ingressi send dei ritorni che li usano (chiave virtuale `matape_aux<k>`, livello 1).
    Collega solo ai ritorni accesi e solo le porte che ci sono (matape girando); toglie i collegamenti verso matfx
    che non servono piu'. Un JACK senza `port_exists` (fake dei test) non ha bus."""
    exists = getattr(j, 'port_exists', None)
    if exists is None:
        return
    for k in range(fx_link.MAX_AUX):
        key = fx_link.AUX_KEYS[k]
        for side in (0, 1):
            port = aux_port(k, side)
            if not exists(port):
                continue
            want = {fx_link.send_port(i['id'], key, side) for i in eff
                    if i['on'] and i['mode'] == 'send' and i['sends'].get(key, 0) > 0}
            add, remove = plan({n for n in j.connections(port) if n.startswith(FX_CLIENT + ':')}, want)
            for n in remove:
                j.disconnect(port, n)
            for n in add:
                j.connect(port, n)
    for side in (0, 1):                                     # Matdrum:rev_l/rev_r -> ritorno riverbero (sorgente `matdrum_rev`)
        port = f"{SOURCES['matdrum'][1]}:rev_{'lr'[side]}"
        if not exists(port):
            continue
        key = fx_link.REV_KEYS[0]
        want = {fx_link.send_port(i['id'], key, side) for i in eff
                if i['on'] and i['mode'] == 'send' and i['sends'].get(key, 0) > 0}
        add, remove = plan({n for n in j.connections(port) if n.startswith(FX_CLIENT + ':')}, want)
        for n in remove:
            j.disconnect(port, n)
        for n in add:
            j.connect(port, n)


def _main(argv):
    if len(argv) < 3 or argv[1] != 'apply':
        print('uso: jack_routes.py apply <last_state.json> [--wait secondi] [--no-fx]', file=sys.stderr)
        return 2
    wait = float(argv[argv.index('--wait') + 1]) if '--wait' in argv else 0.0
    # libjack con la scheda sparita puo' bloccarsi per sempre (vedi jack_proc.py): chi ci ha lanciato (startfluid.sh,
    # matfx_run.sh) aspetta, quindi oltre il tempo ragionevole il processo si chiude da solo.
    signal.alarm(int(wait) + 40)
    try:
        with open(argv[2], encoding='utf-8') as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    # Senza --no-fx si manda a matfx il grafo con i valori salvati (avvio o riavvio dopo un guasto); con --no-fx le
    # sorgenti tornano dritte (il supervisore di matfx dopo una caduta).
    fx = None if '--no-fx' in argv else fx_of(state)
    master = master_link.view(state)
    if (not isinstance(state.get('audio_routes'), dict) and '--no-fx' not in argv and not master['on']
            and not any(i['sources'] or i['sends'] for i in fx)):
        print('[jack_routes] nessun collegamento salvato: restano quelli di avvio')
        return 0
    routes = routes_view(state)
    deadline = time.time() + wait
    while True:
        res = apply(routes, fx=fx, with_params=True, fx_wait=3.0, master=master)
        if not res['missing'] or time.time() >= deadline:
            break
        time.sleep(0.5)                  # FluidSynth non ha ancora registrato le porte
    time.sleep(1)                        # un autoconnect in ritardo non deve vincere sui collegamenti salvati
    res = apply(routes, fx=fx, with_params=True, fx_wait=3.0, master=master)
    print('[jack_routes] ' + json.dumps(res, ensure_ascii=False))
    return 0 if res['running'] and not res['errors'] and not res['missing'] else 1


if __name__ == '__main__':
    sys.exit(_main(sys.argv))
