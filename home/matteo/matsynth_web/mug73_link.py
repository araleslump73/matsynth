"""Collegamento di MatSynth al synth Mug-73 (mug73d, controllo JSON lines su 127.0.0.1:7373).

mug73d non conserva nulla: a ogni (ri)connessione gli si rimanda lo stato che deve avere: il tempo del DAW
e (tramite `on_connect`) il suono delle parti che suonano con Mug-73, che il router manda come Program Change. Un thread leggero controlla una volta al secondo se il tempo e' cambiato
(il BPM cambia da piu' punti: impostazione, import MIDI, apertura progetto) e se la connessione c'e'.
Le note NON passano da qui: arrivano a mug73d dal router, sulla porta MIDI "Mug-73".
"""

import json
import socket
import threading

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


def ensure_device(router):
    """Registra lo strumento "mug73" (uscita = porta MIDI "Mug-73") se manca. Non tocca un alias gia'
    presente: se l'utente lo ha cambiato, vale la sua scelta. -> True se creato."""
    if MUG73_ALIAS in {d['alias'] for d in router.devices_list()}:
        return False
    router.set_device(MUG73_ALIAS, MUG73_DEVICE)
    return True


class Mug73Link:
    def __init__(self, get_bpm, connect=None, interval=1.0, retry=5.0, on_connect=None):
        self._get_bpm = get_bpm
        self._on_connect = on_connect     # a ogni (ri)connessione: MatSynth rimanda i suoni delle parti
        self._connect = connect or (lambda: socket.create_connection((HOST, PORT), timeout=1.0))
        self._interval, self._retry = interval, retry
        self._sock = None
        self._sent = None            # ultimo messaggio di tempo inviato su questa connessione
        self._stop = threading.Event()
        self._thread = None
        self.connected = False

    def start(self):
        self._thread = threading.Thread(target=self._loop, name='mug73-link', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._close()

    def _close(self):
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock, self._sent, self.connected = None, None, False

    def send(self, msg):
        """Invio diretto (thread chiamante); False se mug73d non e' raggiungibile."""
        try:
            with socket.create_connection((HOST, PORT), timeout=1.0) as s:
                s.sendall((json.dumps(msg) + '\n').encode())
                s.recv(4096)
            return True
        except OSError:
            return False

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
        """Un giro: connette se serve, manda il tempo se e' cambiato (o se la connessione e' nuova).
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
        msg = tempo_message(self._get_bpm())
        if msg and msg != self._sent:
            try:
                self._send(msg)
                self._sent = msg
            except OSError:
                self._close()
                return self._retry
        return self._interval

    def _loop(self):
        while not self._stop.is_set():
            self._stop.wait(self.step())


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
