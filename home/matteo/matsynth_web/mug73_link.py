"""Collegamento di MatSynth al synth Mug-73 (mug73d, controllo JSON lines su 127.0.0.1:7373).

mug73d non conserva nulla: a ogni (ri)connessione gli si rimanda lo stato che deve avere: il tempo del DAW
e (tramite `on_connect`) il suono delle parti che suonano con Mug-73, che il router manda come Program Change. Un thread leggero controlla una volta al secondo se il tempo e' cambiato
(il BPM cambia da piu' punti: impostazione, import MIDI, apertura progetto) e se la connessione c'e'.
Le note NON passano da qui: arrivano a mug73d dal router, sulla porta MIDI "Mug-73".
"""

import json
import socket
import threading
import time

import cc_learn
import mug73_params

HOST, PORT = '127.0.0.1', 7373
MUG73_ALIAS = 'mug73'
MUG73_DEVICE = {'label': 'Mug-73', 'input': None,
                'output': {'descriptor': {'client': 'Mug-73', 'port': 'Mug-73'}},
                'controls': ['7']}


def tempo_message(bpm):
    """{"t":"tempo"} con il BPM nei limiti di mug73d (20-300); None se non e' un numero."""
    if isinstance(bpm, bool) or not isinstance(bpm, (int, float)) or bpm != bpm:
        return None
    return {'t': 'tempo', 'bpm': round(max(20.0, min(300.0, float(bpm))), 3)}


# Livello di Mug-73 rispetto a FluidSynth, misurato il 2026-11-24 (50 ms piu' forti, RMS, nota tenuta):
# - Mug-73, 190 preset di fabbrica a volume 7: mediana -14,0 dBFS (render_check del repo Mug-73). Il
#   volume iniziale di una parte (CC7 100) e' proprio 7 in mug73d (il livello per cui sono fatti i preset:
#   di piu' spingerebbe il limitatore d'uscita, che a -3,5 dBFS ferma i picchi);
# - FluidSynth, MatSynth_Eq.sf2, 12 strumenti GM, CC7 100, velocity 100, guadagno 0,9: mediana -22,9 dBFS,
#   cioe' -22,0 a guadagno 1,0.
# Uscita di Mug-73 = 10^((TRIM_DB + livello scelto)/20) x guadagno master di FluidSynth: allo stesso fader
# le due sorgenti suonano uguali, e il fader Master del Pi le muove insieme.
TRIM_DB = -8.0


def out_gain(fluid_gain, level_db=0.0):
    """Guadagno d'uscita lineare per mug73d ({"t":"out"}), nei suoi limiti 0..4."""
    try:
        g = float(fluid_gain)
    except (TypeError, ValueError):
        g = 1.0
    if g != g or g < 0:
        g = 1.0
    try:
        lv = float(level_db)
    except (TypeError, ValueError):
        lv = 0.0
    lv = max(-24.0, min(12.0, lv)) if lv == lv else 0.0
    return round(min(4.0, 10 ** ((TRIM_DB + lv) / 20) * g), 4)


def ensure_device(router):
    """Registra lo strumento "mug73" (uscita = porta MIDI "Mug-73") se manca. Non tocca un alias gia'
    presente: se l'utente lo ha cambiato, vale la sua scelta. -> True se creato."""
    if MUG73_ALIAS in {d['alias'] for d in router.devices_list()}:
        return False
    router.set_device(MUG73_ALIAS, MUG73_DEVICE)
    return True


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float('inf')


def patch_from_state(reply, level_db=0):
    """Risposta di mug73d a {"t":"get"} -> blocco `mug73` di scene e brani; None se non e' uno stato."""
    values = reply.get('values') if isinstance(reply, dict) else None
    if not isinstance(values, dict):
        return None
    clean = {k: v for k, v in values.items() if isinstance(k, str) and len(k) <= 32 and _is_number(v)}
    if not clean:
        return None
    out = {'values': clean}
    wheel = reply.get('wheel')
    if _is_number(wheel):
        out['wheel'] = max(0.0, min(1.0, float(wheel)))
    pattern = reply.get('pattern')
    if isinstance(pattern, list) and len(pattern) <= 64 and \
            all(isinstance(r, list) and len(r) <= 4 and all(_is_number(x) for x in r) for r in pattern):
        out['pattern'] = pattern
    if isinstance(reply.get('name'), str):
        out['name'] = reply['name'][:60]
    if _is_number(level_db):
        out['level_db'] = max(-12, min(12, level_db))
    return out


def restore_messages(block):
    """Blocco `mug73` salvato -> messaggi per mug73d: {"t":"preset"} carica tutte le manopole tranne il volume
    (il preset conserva quello attuale), che si rimanda quindi a parte."""
    preset = {'t': 'preset'}
    preset.update({k: block[k] for k in ('values', 'wheel', 'pattern', 'name') if k in block})
    vol = block['values'].get('vol')
    return [preset] if vol is None else [preset, {'t': 'p', 'v': {'vol': vol}}]


class Mug73Link:
    # Riallineamento della griglia dei passi mentre il trasporto gira: all'avvio subito, poi ogni BEAT_RESYNC_S
    # (l'orologio audio di mug73d e quello del sistema divergono di pochi millisecondi al minuto).
    BEAT_RESYNC_S = 8.0

    def __init__(self, get_bpm, connect=None, interval=1.0, retry=5.0, on_connect=None, get_out=None,
                 get_beat=None, clock=time.monotonic):
        self._get_bpm = get_bpm
        self._get_beat = get_beat         # posizione del trasporto in battiti, None se fermo
        self._clock = clock
        self._beat_sent = None            # quando e' stata mandata l'ultima posizione (None = trasporto fermo)
        self._get_out = get_out           # guadagno d'uscita voluto (out_gain), None = non gestito
        self._on_connect = on_connect     # a ogni (ri)connessione: MatSynth rimanda i suoni delle parti
        self._connect = connect or (lambda: socket.create_connection((HOST, PORT), timeout=1.0))
        self._interval, self._retry = interval, retry
        self._sock = None
        self._sent = {}              # ultimo messaggio inviato per tipo su questa connessione
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self.connected = False

    def kick(self, resync_beat=False):
        """Giro subito invece di aspettare l'intervallo (Play, Rec, salto del trasporto): la griglia dei passi
        di Mug-73 si allinea dal primo battito. `resync_beat` forza il rinvio della posizione."""
        if resync_beat:
            self._beat_sent = None        # il prossimo invio e' una partenza ("start": un passo appena passato suona)
        self._wake.set()

    def start(self):
        self._thread = threading.Thread(target=self._loop, name='mug73-link', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        self._close()

    def _close(self):
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock, self._sent, self.connected, self._beat_sent = None, {}, False, None

    def _send(self, msg):
        self._sock.sendall((json.dumps(msg) + '\n').encode())
        self._sock.recv(4096)        # una riga di risposta per messaggio: si legge, cosi' il buffer non si riempie

    def _alive(self):
        """La connessione e' ancora aperta? (recv senza attesa: b'' = chiusa dall'altra parte)."""
        try:
            self._sock.setblocking(False)
            try:
                data = self._sock.recv(4096)
            finally:
                self._sock.settimeout(1.0)
        except (BlockingIOError, socket.timeout):
            return True
        except OSError:
            return False
        return data != b''

    def step(self):
        """Un giro: connette se serve, manda tempo e guadagno d'uscita se sono cambiati (o se la connessione
        e' nuova).
        -> secondi da attendere prima del prossimo giro."""
        if self._sock is None:
            try:
                self._sock = self._connect()
                self._sock.settimeout(1.0)
                self.connected = True
            except OSError:
                self._close()
                return self._retry   # mug73d spento o non ancora partito
            if self._on_connect:
                try:
                    self._on_connect()
                except Exception as e:
                    print(f"[Mug-73] Invio dei suoni alla riconnessione non riuscito: {e}")
        elif not self._alive():
            self._close()            # mug73d riavviato: al prossimo giro si riconnette e gli rimanda tutto
            return self._interval
        msgs = [tempo_message(self._get_bpm())]
        if self._get_out is not None:
            msgs.append({'t': 'out', 'gain': self._get_out()})
        if self._get_beat is not None:
            b = self._get_beat()
            now = self._clock()
            if b is None:
                self._beat_sent = None
            elif self._beat_sent is None or now - self._beat_sent >= self.BEAT_RESYNC_S:
                msg = {'t': 'beat', 'pos': round(float(b), 6)}
                if self._beat_sent is None:
                    msg['start'] = True           # trasporto appena partito o spostato
                try:
                    self._send(msg)
                    self._beat_sent = now
                except (OSError, TypeError, ValueError):
                    self._close()
                    return self._retry
        for msg in msgs:
            if msg and msg != self._sent.get(msg['t']):
                try:
                    self._send(msg)
                    self._sent[msg['t']] = msg
                except OSError:
                    self._close()
                    return self._retry
        return self._interval

    def _loop(self):
        while not self._stop.is_set():
            self._wake.wait(self.step())
            self._wake.clear()


class PanelConn:
    """Connessione fissa a mug73d per il pannello (molti messaggi di fila mentre si gira una manopola).
    Una richiesta alla volta (lock); se mug73d si e' riavviato si riconnette una volta e riprova."""

    def __init__(self, connect=None):
        self._connect = connect or (lambda: socket.create_connection((HOST, PORT), timeout=2.0))
        self._sock = None
        self._buf = b''
        self._lock = threading.Lock()

    def _line(self):
        while b'\n' not in self._buf:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise ConnectionError('mug73d ha chiuso la connessione')
            self._buf += chunk
        line, self._buf = self._buf.split(b'\n', 1)
        return json.loads(line.decode())

    def _drop(self):
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock, self._buf = None, b''

    def request(self, msgs):
        """Manda i messaggi e ritorna le risposte; OSError se mug73d non c'e'."""
        with self._lock:
            for attempt in (0, 1):
                try:
                    if self._sock is None:
                        self._sock = self._connect()
                    self._sock.sendall(''.join(json.dumps(m) + '\n' for m in msgs).encode())
                    return [self._line() for _ in msgs]
                except (OSError, ValueError):
                    self._drop()
                    if attempt:
                        raise OSError('Mug-73 non raggiungibile')


class ParamSender:
    """Manda a mug73d i parametri suonati dall'automazione di una traccia (riproduzione).

    Il thread del playback non deve aspettare la rete: `submit` mette i valori in coda e torna subito; un
    thread li manda a blocchi (l'ultimo valore di ogni parametro vince, al massimo ~50 volte al secondo).
    Se mug73d non c'e' i valori si perdono: l'automazione e' un controllo, non uno stato da conservare."""

    def __init__(self, request, interval=0.02):
        self._request = request
        self._interval = interval
        self._pending = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread = None
        self._last_log = 0.0

    def submit(self, values):
        with self._lock:
            self._pending.update(values)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
        self._wake.set()

    def _run(self):
        while True:
            self._wake.wait()
            self._wake.clear()
            time.sleep(self._interval)            # raccoglie le variazioni ravvicinate in un solo messaggio
            with self._lock:
                values, self._pending = self._pending, {}
            if values:
                try:
                    self._request([{'t': 'p', 'v': values}])
                except Exception as e:
                    now = time.time()
                    if now - self._last_log > 10.0:        # mug73d spento: una riga ogni tanto, non 50 al secondo
                        self._last_log = now
                        print(f'[Mug-73] Parametri non inviati: {e}')


# ── MIDI learn (cc_learn.py): i controller della tastiera comandano le manopole della pagina ─────────────
# mug73d non legge i CC: le assegnazioni le traduce MatSynth in parametri {"t":"p"}. La pagina di Mug-73 ha un
# suo learn, ma usa il MIDI del browser (nascosto in MatSynth): qui vale quello della tastiera collegata al Pi.
# Mappa iniziale = quella della pagina (MAP_DEF di ladder72.html), senza la rotella di modulazione.
LEARN_DEFAULT = {5: {'target': 'glide', 'mode': 'abs'}, 71: {'target': 'emph', 'mode': 'abs'},
                 74: {'target': 'cutoff', 'mode': 'abs'}}


class Mug73Learn(cc_learn.CcLearn):
    """submit({id: valore}): da mandare a mug73d senza aspettare (ParamSender); on_change({id: valore}): per
    registrazione e pannelli, dal thread del MIDI. I controller assegnati non arrivano a mug73d."""

    def __init__(self, submit, on_change, saved=None, on_map=None, now=time.monotonic):
        self._submit = submit
        self._on_change = on_change
        self._last = {}                          # ultimo valore noto per parametro (per "press")
        self._last_lock = threading.Lock()
        targets = tuple(p[0] for p in mug73_params.PARAMS)
        super().__init__(targets, LEARN_DEFAULT, self._apply_entry, saved=saved, on_map=on_map, now=now)

    def remember(self, values):
        """Valori mandati dal pannello: il prossimo "press" parte da li'."""
        if isinstance(values, dict):
            with self._last_lock:
                self._last.update({k: v for k, v in values.items() if k in mug73_params.INDEX
                                   and isinstance(v, (int, float)) and not isinstance(v, bool)})

    def _apply_entry(self, entry, _channel, value):
        pid = entry['target']
        _id, lo, hi, is_int = mug73_params.PARAMS[mug73_params.INDEX[pid]]
        if entry['mode'] == 'press':
            if value < 64:
                return None
            with self._last_lock:
                cur = self._last.get(pid, lo)
            v = float(cc_learn.next_step(cur, int(lo), int(hi))) if is_int else (lo if cur > (lo + hi) / 2 else hi)
        elif is_int:
            v = float(cc_learn.scaled(value, int(lo), int(hi), steps=True))
        else:
            v = round(cc_learn.scaled(value, lo, hi), 5)
        with self._last_lock:
            self._last[pid] = v
        self._submit({pid: v})
        self._on_change({pid: v})
        return None
