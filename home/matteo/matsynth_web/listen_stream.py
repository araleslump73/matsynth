"""MatSynth - listen_stream.py
"Ascolta sul PC": manda al browser quello che esce dalle casse del Pi (uscite 1-2), per sentirlo da un altro
computer della rete di casa.

Il lavoro lo fa `matlisten` (home/matteo/mateq/matlisten.c), un client JACK leggero che parte SOLO mentre un
browser ascolta: la risposta HTTP e' un flusso senza fine letto dal suo stdout; quando il browser chiude (Stop,
pagina chiusa, rete caduta) la scrittura sul socket fallisce, il generatore si chiude e matlisten viene fermato.
Un ascolto alla volta: chi apre un nuovo ascolto chiude il precedente, cosi' sul Pi non restano mai due client.

Formati (FORMATS):
- 'pcm'  : "MLPC" + frequenza (u32 LE) poi PCM 16 bit stereo. Nessuna codifica sul Pi; ~1,5 Mbit/s a 48 kHz.
- 'opus' : Ogg Opus a 48 kHz (audio/ogg), riprodotto da un <audio>. Poca banda, un po' di CPU, piu' ritardo.
"""
import os
import subprocess
import tempfile
import threading
import time

FORMATS = {'pcm': 'application/octet-stream', 'opus': 'audio/ogg'}
KBPS_MIN, KBPS_MAX, KBPS_DEFAULT = 16, 256, 96
START_TIMEOUT = 4.0      # secondi per il primo blocco di dati (JACK collegato)
READ_BYTES = 16384


class ListenError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def parse_kbps(value):
    try:
        k = int(value)
    except (TypeError, ValueError):
        return KBPS_DEFAULT
    return min(KBPS_MAX, max(KBPS_MIN, k))


class Listener:
    """Un ascolto alla volta. `spawn` e `jack_ok` si possono sostituire nei test."""

    def __init__(self, binary, spawn=subprocess.Popen, jack_ok=lambda: True):
        self.binary, self._spawn, self._jack_ok = binary, spawn, jack_ok
        self._lock = threading.Lock()
        self._proc = None
        self._info = None

    def available(self):
        return os.path.isfile(self.binary) and os.access(self.binary, os.X_OK)

    def status(self):
        with self._lock:
            proc, info = self._proc, self._info
        active = proc is not None and proc.poll() is None
        out = {'available': self.available(), 'active': active}
        if active and info:
            out.update(format=info['format'], kbps=info['kbps'], seconds=round(time.monotonic() - info['since']))
        return out

    def stop(self):
        with self._lock:
            proc, self._proc, self._info = self._proc, None, None
        _end(proc)

    def open(self, fmt, kbps=KBPS_DEFAULT):
        """Avvia matlisten e restituisce (mimetype, generatore dei byte). ListenError se non parte."""
        if fmt not in FORMATS:
            raise ListenError('INVALID', 'Formato non valido: pcm oppure opus.')
        if not self.available():
            raise ListenError('AUDIO_UNAVAILABLE', 'Ascolto non installato sul Pi (manca matlisten).')
        if not self._jack_ok():
            raise ListenError('AUDIO_UNAVAILABLE', "L'ascolto sul PC richiede JACK (Impostazioni > Audio e hardware).")
        kbps = parse_kbps(kbps)
        self.stop()                                          # un solo ascolto: il nuovo sostituisce il vecchio
        cmd = [self.binary, '--format', fmt]
        if fmt == 'opus':
            cmd += ['--kbps', str(kbps)]
        log = os.path.join(tempfile.gettempdir(), 'matlisten.log')
        try:
            with open(log, 'w', encoding='utf-8') as err:
                proc = self._spawn(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err, bufsize=0)
        except OSError as e:
            raise ListenError('AUDIO_UNAVAILABLE', f'Ascolto non avviato: {e}')
        timer = threading.Timer(START_TIMEOUT, proc.kill)
        timer.start()
        try:
            first = os.read(proc.stdout.fileno(), READ_BYTES)
        finally:
            timer.cancel()
        if not first:
            _end(proc)
            raise ListenError('AUDIO_UNAVAILABLE', f'Ascolto non partito (vedi {log}).')
        with self._lock:
            self._proc = proc
            self._info = {'format': fmt, 'kbps': kbps if fmt == 'opus' else None, 'since': time.monotonic()}
        return FORMATS[fmt], self._pump(proc, first)

    def _pump(self, proc, first):
        fd = proc.stdout.fileno()
        try:
            yield first
            while True:
                data = os.read(fd, READ_BYTES)
                if not data:                                 # matlisten uscito (JACK fermato, o sostituito)
                    return
                yield data
        finally:                                             # browser scollegato: Werkzeug chiude il generatore
            with self._lock:
                if self._proc is proc:
                    self._proc, self._info = None, None
            _end(proc)


def _end(proc):
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1.5)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.stdout.close()
    except (AttributeError, OSError):
        pass
