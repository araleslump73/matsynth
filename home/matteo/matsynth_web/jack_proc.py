"""libjack fuori dal processo web.

Quando jackd perde la scheda (Fantom spento) resta vivo ma rifiuta i client: `jack_client_open` fallisce, libjack
annulla il proprio thread e puo' lasciare preso un lock del loader. Da li' in poi ogni dlopen o thread nuovo del
processo si ferma per sempre, e nell'app web si bloccava tutto (porta 5000 compresa). Qui il client JACK vive in un
processo di servizio: `RemoteJack` ha l'interfaccia di jack_routes.Jack e gli passa le chiamate (una riga JSON per
richiesta e per risposta). Se non risponde, o JACK non accetta il client, il processo si butta e il prossimo uso ne
avvia uno pulito.
"""

import json
import os
import select
import subprocess
import sys
import threading
import time

import jack_routes

LocalJack = jack_routes.Jack          # quella vera: app.py sostituisce jack_routes.Jack con RemoteJack
TIMEOUT_S = 8.0
COMMAND = [sys.executable, os.path.abspath(__file__)]


def _pack(v):
    """JSON non ha gli insiemi, e il chiamante li usa come tali (`want <= j.fx_ports()`)."""
    if isinstance(v, (set, frozenset)):
        return {'set': list(v)}
    return v


def _unpack(v):
    return set(v['set']) if isinstance(v, dict) and 'set' in v else v


class _Helper:
    """Il processo di servizio, uno per tutta l'app. `lock` e' tenuto per l'intera durata di un `with`."""

    def __init__(self):
        self.lock = threading.RLock()
        self.proc = None
        self.depth = 0
        self.buf = b''

    def kill(self):
        proc, self.proc, self.buf = self.proc, None, b''
        if proc is None:
            return
        proc.kill()
        proc.stdin.close()
        proc.stdout.close()
        proc.wait()

    def call(self, method, *args):
        try:
            if self.proc is None:
                if method != 'open':                 # caduto a meta' di un `with`: il client di prima non c'e' piu'
                    raise OSError('processo JACK caduto')
                self.proc = subprocess.Popen(COMMAND, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
            self.proc.stdin.write(json.dumps([method, [_pack(a) for a in args]]).encode() + b'\n')
            reply = json.loads(self._line())
        except (OSError, ValueError) as e:
            self.kill()
            raise jack_routes.JackUnavailable(f'JACK non risponde ({e})')
        if 'error' in reply:
            self.kill()                              # dopo un errore di libjack il processo non e' piu' affidabile
            raise jack_routes.JackUnavailable(reply['error'])
        return _unpack(reply['result'])

    def _line(self):
        fd, deadline = self.proc.stdout.fileno(), time.monotonic() + TIMEOUT_S
        while b'\n' not in self.buf:
            if not select.select([fd], [], [], max(0.0, deadline - time.monotonic()))[0]:
                raise OSError('tempo scaduto')
            chunk = os.read(fd, 65536)
            if not chunk:
                raise OSError('processo terminato')
            self.buf += chunk
        line, self.buf = self.buf.split(b'\n', 1)
        return line


_helper = _Helper()


class RemoteJack:
    """with RemoteJack() as j: ... come jack_routes.Jack."""

    def __enter__(self):
        _helper.lock.acquire()
        try:
            if _helper.depth == 0:
                _helper.call('open')
            _helper.depth += 1
        except BaseException:
            _helper.lock.release()
            raise
        return self

    def __exit__(self, *exc):
        try:
            _helper.depth -= 1
            if _helper.depth == 0 and _helper.proc is not None:
                try:
                    _helper.call('close')
                except jack_routes.JackUnavailable:
                    pass                             # gia' buttato: non deve coprire l'esito del blocco
        finally:
            _helper.lock.release()
        return False

    def __getattr__(self, name):
        if name.startswith('_') or not hasattr(LocalJack, name):
            raise AttributeError(name)
        return lambda *args: _helper.call(name, *args)


def serve(factory):
    """Ciclo del processo di servizio: finisce quando l'app chiude la pipe."""
    out = os.fdopen(os.dup(1), 'wb', buffering=0)
    os.dup2(2, 1)                                    # cio' che libjack scrivesse su stdout non sporca le risposte
    client = None
    for line in sys.stdin.buffer:
        try:
            method, args = json.loads(line)
            args = [_unpack(a) for a in args]
            result = None
            if method == 'open':
                client = factory()
                client.__enter__()
            elif method == 'close':
                client.__exit__(None, None, None)
                client = None
            else:
                result = getattr(client, method)(*args)
            reply = {'result': _pack(result)}
        except Exception as e:
            reply = {'error': str(e) or type(e).__name__}
        out.write(json.dumps(reply).encode() + b'\n')


if __name__ == '__main__':
    serve(LocalJack)
