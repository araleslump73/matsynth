"""Caricamento di un file audio (WAV o MP3) in una traccia audio.

Il file arriva a pezzi direttamente sulla SD (`receive`): sul Pi /tmp e' in memoria, e un caricamento normale vi
parcheggerebbe i file grandi. Poi si converte UNA volta nel formato di matape (WAV 16 bit, mono o stereo, alla
frequenza di JACK): `lame` decodifica l'MP3, `sox` porta frequenza e formato quando non sono gia' quelli. In
riproduzione non si decodifica niente.

Un caricamento alla volta, a priorita' bassa, in un thread. Dipendenze iniettate (frequenza, aggancio alla
traccia, processi, programmi): provato in tests/test_audio_import.py senza lame e senza sox.
"""

import os
import secrets
import shutil
import subprocess
import tempfile
import threading
import time

import audio_tracks

MAX_UPLOAD = 200 * 1024 * 1024
DISK_MARGIN = 100 * 1024 * 1024
CHUNK = 64 * 1024
CONVERT_TIMEOUT = 900.0
MP3_EXPANSION = 12              # byte di WAV per byte di MP3 (128 kbps a 48 kHz stereo)


class ImportRefused(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details or {}


# ══════════════════ Parte pura ══════════════════

def sniff(head):
    """Primi byte del file -> 'wav', 'mp3' o None."""
    if len(head) >= 12 and head[:4] == b'RIFF' and head[8:12] == b'WAVE':
        return 'wav'
    if head[:3] == b'ID3' or (len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0 and head[1] & 0x06):
        return 'mp3'
    return None


def wav_info(path):
    """{'tag', 'channels', 'rate', 'bits', 'frames'} di un WAV, o None se non si legge."""
    try:
        size = os.path.getsize(path)
        with open(path, 'rb') as f:
            if sniff(f.read(12)) != 'wav':
                return None
            off, fmt = 12, None
            for _ in range(64):
                f.seek(off)
                h = f.read(8)
                if len(h) < 8:
                    return None
                length = int.from_bytes(h[4:8], 'little')
                if h[:4] == b'fmt ':
                    b = f.read(min(length, 40))
                    if len(b) < 16:
                        return None
                    tag = int.from_bytes(b[0:2], 'little')
                    if tag == 0xFFFE and len(b) >= 26:
                        tag = int.from_bytes(b[24:26], 'little')
                    fmt = {'tag': tag, 'channels': int.from_bytes(b[2:4], 'little'),
                           'rate': int.from_bytes(b[4:8], 'little'), 'bits': int.from_bytes(b[14:16], 'little')}
                elif h[:4] == b'data':
                    if not fmt or not fmt['channels'] or fmt['bits'] < 8:
                        return None
                    fmt['frames'] = min(length, size - off - 8) // (fmt['channels'] * (fmt['bits'] // 8))
                    return fmt
                off += 8 + length + (length & 1)
    except OSError:
        return None
    return None


def playable(info, rate):
    """matape lo legge cosi' com'e'?"""
    return bool(info and info['tag'] == 1 and info['bits'] == 16 and info['channels'] in (1, 2)
                and info['rate'] == rate)


def receive(stream, length, directory, free=None):
    """Scrive il corpo della richiesta in un file temporaneo in `directory`, un pezzo alla volta.
    -> percorso. `length`: Content-Length dichiarata (obbligatoria)."""
    if not length or length <= 0:
        raise ImportRefused('BAD_REQUEST', 'File vuoto o lunghezza non dichiarata', {'field': 'file'})
    if length > MAX_UPLOAD:
        raise ImportRefused('PAYLOAD_TOO_LARGE', f'File troppo grande (massimo {MAX_UPLOAD // (1024 * 1024)} MB)',
                            {'limit_bytes': MAX_UPLOAD})
    os.makedirs(directory, exist_ok=True)
    available = (free or (lambda d: shutil.disk_usage(d).free))(directory)
    if available < 2 * length + DISK_MARGIN:
        raise ImportRefused('DISK_FULL', 'Spazio insufficiente sulla SD')
    path = os.path.join(directory, f'.up_{secrets.token_hex(8)}')
    got = 0
    try:
        with open(path, 'wb') as out:
            while got < length:
                block = stream.read(min(CHUNK, length - got))
                if not block:
                    break
                out.write(block)
                got += len(block)
        if got != length:
            raise ImportRefused('BAD_REQUEST', 'Caricamento interrotto', {'field': 'file'})
    except BaseException:
        _remove(path)
        raise
    return path


def copy_local(source, directory, free=None):
    """Copia un file gia' sul Pi (es. un WAV esportato) in un file temporaneo in `directory`, come `receive`:
    l'importatore poi cancella la copia, l'originale resta. -> percorso."""
    try:
        size = os.path.getsize(source)
    except OSError:
        raise ImportRefused('NOT_FOUND', 'File non trovato', {'kind': 'file'})
    with open(source, 'rb') as stream:
        return receive(stream, size, directory, free)


def _remove(path):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError as e:
            print(f'[audio_import] file temporaneo non rimosso: {e}')


def remove_leftovers(directory):
    """Avanzi di un caricamento interrotto (app chiusa a meta')."""
    if os.path.isdir(directory):
        for name in os.listdir(directory):
            if name.startswith(('.up_', '.dec_', '.out_', '.fx_')):
                _remove(os.path.join(directory, name))


def run_tool(spawn, which, args, directory, log, cancel, timeout, poll=0.1):
    """Esegue lame o sox a priorita' bassa, stderr in `log`. Solleva ImportRefused se fallisce o se `cancel`."""
    nice = which('nice')
    cmd = ([nice, '-n', '19'] if nice else []) + args
    env = dict(os.environ, TMPDIR=directory)                    # niente file di appoggio in memoria
    with open(log, 'w', encoding='utf-8') as err:
        proc = spawn(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, env=env)
    deadline = time.monotonic() + timeout
    while proc.poll() is None:
        if cancel.is_set() or time.monotonic() > deadline:
            proc.kill()
            proc.wait(timeout=5)
            raise ImportRefused('CANCELLED' if cancel.is_set() else 'AUDIO_FAILED', 'Conversione interrotta.')
        time.sleep(poll)
    if proc.poll() != 0:
        reason = _last_line(log)                                # il file di log puo' essere cancellato subito dopo
        print(f'[audio_import] {os.path.basename(args[0])} fallito: {reason}')
        raise ImportRefused('AUDIO_FAILED', 'Conversione non riuscita: file danneggiato o non supportato'
                            + (f' ({reason}).' if reason else f' (vedi {log}).'))


def _last_line(path):
    try:
        with open(path, 'rb') as f:
            f.seek(max(0, os.path.getsize(path) - 2000))
            lines = f.read().decode('utf-8', 'replace').split('\n')
    except OSError:
        return ''
    return next((line.strip()[:200] for line in reversed(lines) if line.strip()), '')


# ══════════════════ Conversione ══════════════════

class AudioImporter:
    """`directory()` -> cartella dei file audio; `rate()` -> frequenza di JACK (solleva ImportRefused se spento);
    `attach(traccia, file, nome, canali, secondi)` -> True se agganciato; `emit(stato)` avvisa le pagine."""

    def __init__(self, directory, rate, attach, emit=None, spawn=subprocess.Popen, which=shutil.which, poll=0.1,
                 peaks=None):
        self._directory, self._rate, self._attach, self._emit_fn = directory, rate, attach, emit
        self._peaks = peaks
        self._spawn, self._which, self.poll = spawn, which, poll
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._status = {'state': 'idle', 'track': None, 'name': '', 'error': None}
        self.thread = None

    def status(self):
        with self._lock:
            return dict(self._status)

    def busy(self):
        return self.status()['state'] == 'converting'

    def cancel(self):
        if not self.busy():
            return False
        self._cancel.set()
        return True

    def _set(self, **changes):
        with self._lock:
            self._status.update(changes)
        if self._emit_fn:
            try:
                self._emit_fn(self.status())
            except Exception as e:
                print(f'[audio_import] avviso non inviato: {e}')

    def start(self, track_id, upload, source, beat=0.0):
        """Converte il file `upload` (gia' ricevuto: da qui in poi lo cancella l'importatore) per la traccia."""
        with self._lock:
            if self._status['state'] == 'converting':
                _remove(upload)
                raise ImportRefused('OPERATION_IN_PROGRESS', "C'e' gia' un file in conversione.")
            self._status = {'state': 'converting', 'track': track_id, 'name': source, 'error': None}
            self._cancel.clear()
        try:
            rate = self._rate()
            with open(upload, 'rb') as f:
                kind = sniff(f.read(12))
            if kind is None:
                raise ImportRefused('VALIDATION_FAILED', 'Si possono caricare solo file WAV o MP3.')
            if kind == 'mp3' and not self._which('lame'):
                raise ImportRefused('AUDIO_UNAVAILABLE', "Per gli MP3 serve il pacchetto lame sul Pi.")
        except BaseException:
            _remove(upload)
            with self._lock:
                self._status = {'state': 'idle', 'track': None, 'name': '', 'error': None}
            raise
        self._set()
        self.thread = threading.Thread(target=self._run, args=(track_id, upload, source, kind, rate, beat),
                                       daemon=True)
        self.thread.start()
        return self.status()

    def _command(self, args):
        """Esegue un programma di conversione a priorita' bassa. Solleva ImportRefused se fallisce."""
        log = os.path.join(tempfile.gettempdir(), 'matsynth-import.log')
        run_tool(self._spawn, self._which, args, self._directory(), log, self._cancel, CONVERT_TIMEOUT, self.poll)

    def _need(self, directory, need):
        if shutil.disk_usage(directory).free < need + DISK_MARGIN:
            raise ImportRefused('DISK_FULL', f'Spazio insufficiente: servono circa {need // (1024 * 1024)} MB liberi.')

    def _run(self, track_id, upload, source, kind, rate, beat):
        directory = self._directory()
        token = secrets.token_hex(16)
        decoded = os.path.join(directory, f'.dec_{token}.wav')
        converted = os.path.join(directory, f'.out_{token}.wav')
        final = os.path.join(directory, f'{token}.wav')
        try:
            current = upload
            if kind == 'mp3':
                self._need(directory, os.path.getsize(upload) * MP3_EXPANSION)
                self._command([self._which('lame'), '--silent', '--mp3input', '--decode', upload, decoded])
                _remove(upload)
                current = decoded
            info = wav_info(current)
            if not playable(info, rate):
                sox = self._which('sox')
                if not sox:
                    raise ImportRefused('AUDIO_UNAVAILABLE',
                                        'Per convertire questo file serve sox sul Pi (sudo apt install sox).')
                seconds = info['frames'] / info['rate'] if info and info['rate'] else 0
                self._need(directory, int(seconds * rate * 4) or 4 * os.path.getsize(current))
                mix = ['-c', '2'] if info and info['channels'] > 2 else []
                self._command([sox, '-V1', current, '-b', '16', '-e', 'signed-integer', '-r', str(rate)] + mix
                              + [converted])
                current = converted
                info = wav_info(current)
            if not playable(info, rate) or not info['frames']:
                raise ImportRefused('AUDIO_FAILED', 'Il file convertito non e\' leggibile.')
            seconds = info['frames'] / rate
            if seconds > audio_tracks.MAX_SECONDS:
                raise ImportRefused('VALIDATION_FAILED', 'File troppo lungo (massimo 4 ore).')
            os.replace(current, final)
            if self._peaks:
                self._peaks(final)
            if not self._attach(track_id, os.path.basename(final), source, info['channels'], seconds, beat):
                _remove(final)
                _remove(final + '.peaks')
                raise ImportRefused('NOT_FOUND', 'La traccia non c\'e\' piu\' (o e\' in corso un Record).')
            self._set(state='done')
        except ImportRefused as e:
            self._set(state='cancelled' if e.code == 'CANCELLED' else 'error',
                      error=None if e.code == 'CANCELLED' else {'code': e.code, 'message': e.message})
        except Exception as e:
            print(f'[audio_import] errore: {e}')
            self._set(state='error', error={'code': 'INTERNAL', 'message': str(e)})
        finally:
            for path in (upload, decoded, converted):
                _remove(path)
