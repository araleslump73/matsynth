"""Motori audio a richiesta: Mug-73, organo, piano elettrico, Solina, Mellotron, DX7, Matdrum (batteria), Amsynth e chitarra classica.

Un motore parte quando una traccia attiva lo usa come destinazione e si ferma LINGER_S secondi dopo che nessuna
traccia lo usa piu'. JACK, FluidSynth e matfx restano di startfluid.sh. Cosa mandare a un motore appena partito
(collegamenti audio, comandi, suoni delle parti) lo decide app.py (`on_ready`): qui solo i processi.

Le chiavi sono insieme alias MIDI, sorgente JACK (jack_routes.SOURCES) e blocco di scene e brani.
"""

import os
import shutil
import signal
import subprocess
import threading
import time

import amsynth_params
import audio_cards
import guitar_link
import organ_link

LINGER_S = 60.0             # quanto resta acceso un motore che nessuna traccia usa (cambi di strumento, annulla)
TICK_S = 0.5
PORT_TIMEOUT_S = 45.0       # setBfree impiega diversi secondi a registrare le porte
RETRY_START_S = 30.0        # dopo un avvio fallito
RETRY_CRASH_S = 2.0         # dopo un motore terminato da solo

BINARIES = {
    'mug73': '/home/matteo/mug73/mug73d',
    'epiano': '/home/matteo/epiano/epianod',
    'solina': '/home/matteo/solina/solinad',
    'mellotron': '/home/matteo/mellotron/mellotrond',
    'dx7': '/home/matteo/dx7/dx7d',
    'matdrum': '/home/matteo/matdrum/matdrumd',
    'amsynth': '/home/matteo/amsynth/amsynth',
    'cguitar': guitar_link.GUITAR_BIN,
}
# nomi dei processi (/proc/<pid>/comm), nell'ordine in cui si fermano
PROCESSES = {
    'mug73': ('mug73d',), 'epiano': ('epianod',), 'solina': ('solinad',), 'mellotron': ('mellotrond',), 'dx7': ('dx7d',), 'matdrum': ('matdrumd',), 'amsynth': ('amsynth',),
    'cguitar': ('guitard',), 'organ': ('setBfree', 'a2jmidid'),
}
LOGS = {
    'mug73': '/tmp/mug73d.log', 'epiano': '/tmp/epianod.log', 'solina': '/tmp/solinad.log', 'mellotron': '/tmp/mellotrond.log',
    'dx7': '/tmp/dx7d.log', 'matdrum': '/tmp/matdrumd.log', 'amsynth': '/tmp/amsynth.log', 'cguitar': '/tmp/guitard-classical.log', 'organ': organ_link.LOG_PATH,
}
KEYS = tuple(PROCESSES)
_OUT_1_2 = 'system:playback_1,system:playback_2'
MATDRUM_KITS = '/home/matteo/matdrum/kits'      # una cartella per kit (matdrum_link.KITS_DIR)
AMSYNTH_HOME = '/home/matteo/amsynth/home'        # HOME di amsynth: config, controllers e banco stanno qui, non in ~
AMSYNTH_POLYPHONY = 8
# un solo preset "vuoto": amsynth carica il preset 0 all'avvio, e quello di fabbrica avrebbe riverbero e volume suoi
_AMSYNTH_BANK = 'amSynth\n<preset> <name> MatSynth\n'
_AMSYNTH_CONFIG = 'midi_driver alsa\naudio_driver jack\nmidi_channel 0\npolyphony %d\n' % AMSYNTH_POLYPHONY


def installed(jack_ok, which=shutil.which, executable=lambda p: os.access(p, os.X_OK)):
    """Motori presenti su questo dispositivo. Senza JACK nessuno."""
    if not jack_ok or not which('jackd'):
        return frozenset()
    keys = {k for k, path in BINARIES.items() if executable(path)}
    if which('setBfree') and which('a2jmidid'):
        keys.add('organ')
    return frozenset(keys)


def _write_if_changed(path, text):
    try:
        with open(path, encoding='utf-8') as f:
            if f.read() == text:
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, path)


def _amsynth_argv(home=AMSYNTH_HOME):
    """Scrive i file di amsynth (controllers dalla tabella dei comandi, config, banco di un preset) e ritorna la riga
    di comando: senza interfaccia (-x), MIDI ALSA, audio JACK, nessun collegamento automatico (li fa jack_routes)."""
    cfg = home + '/.config/amsynth'
    _write_if_changed(cfg + '/controllers', amsynth_params.controllers_file())
    _write_if_changed(cfg + '/config', _AMSYNTH_CONFIG)
    bank = home + '/.local/share/amsynth/banks/matsynth'
    _write_if_changed(bank, _AMSYNTH_BANK)
    _write_if_changed(home + '/.local/share/amsynth/banks/default', _AMSYNTH_BANK)     # evita il messaggio d'errore
    return ['env', 'HOME=' + home, BINARIES['amsynth'], '-x', '-m', 'alsa', '-a', 'jack', '-n', 'Amsynth', '-c', '0',
            '-p', str(AMSYNTH_POLYPHONY), '-b', bank, '--jack_autoconnect=false']


def commands(key, state):
    """[(argv, log, secondi da aspettare prima del successivo)]. L'uscita scritta qui e' quella di partenza: i
    collegamenti salvati (Impostazioni) li applica poi jack_routes."""
    log = LOGS[key]
    if key == 'mug73':
        left, right = audio_cards.engine_view(state)['mug73_outputs'].split(',')
        d = os.path.dirname(BINARIES[key])
        return [([BINARIES[key], '--backend', 'jack',
                  '--jack-connect', 'system:playback_%s,system:playback_%s' % (left, right),
                  '--presets', d + '/mug73-presets.json', '--user-presets', d + '/mug73-user.json'], log, 0)]
    if key == 'organ':
        # setBfree ha solo JACK MIDI: a2jmidid (-e: anche le porte del kernel) gli porta "Midi Through"
        return [(['a2jmidid', '-e'], '/tmp/a2jmidid.log', 2.0),
                ([organ_link.binary()] + organ_link.DEFAULT_ARGV[1:], log, 0)]
    if key == 'amsynth':
        return [(_amsynth_argv(), log, 0)]
    if key == 'matdrum':
        saved = state.get('matdrum_settings') if isinstance(state, dict) else None
        kit = saved.get('kit') if isinstance(saved, dict) and isinstance(saved.get('kit'), int) else 0
        if isinstance(saved, dict) and saved.get('kit_id'):       # l'id e' stabile, l'indice no (kit composti)
            import matdrum_link
            kit = matdrum_link.kit_index(saved['kit_id'], MATDRUM_KITS) or kit
        return [([BINARIES[key], '--kits', MATDRUM_KITS, '--client', 'Matdrum', '--program', str(max(0, kit)),
                  '--jack-connect', _OUT_1_2], log, 0)]
    argv = [BINARIES[key], '--jack-connect', _OUT_1_2]
    if key == 'cguitar':
        argv[1:1] = ['--model', 'classical']
    return [(argv, log, 0)]


def _pid_ok(pid, name):
    """Il processo `pid` e' ancora `name` e non e' uno zombie: due letture di /proc/<pid>, non una scansione."""
    try:
        with open('/proc/%d/comm' % pid) as f:
            if f.read().strip() != name:
                return False                      # pid riusato da un altro programma
        with open('/proc/%d/stat' % pid) as f:
            return f.read().rsplit(')', 1)[1].split()[0] != 'Z'
    except (OSError, IndexError):
        return False


class EngineHub:
    """Tiene accesi i motori di `keys` che `wanted()` chiede.

    ports_ready(key) -> il motore ha le sue porte; on_ready(key) dopo (se solleva, l'avvio e' fallito);
    before_stop(key) prima di fermarlo; on_change(key, fase) con fase loading|ready|failed|stopped;
    busy(key) -> non toccarlo (riavvio dell'organo in corso). Un solo thread fa avvii e fermate, uno alla volta:
    sul Pi due caricamenti insieme si disturberebbero."""

    def __init__(self, keys, wanted, commands, ports_ready, on_ready, before_stop=None, on_change=None, busy=None,
                 linger=LINGER_S, popen=subprocess.Popen, pids=organ_link._pids, kill=os.kill, now=time.monotonic,
                 sleep=time.sleep, pid_ok=_pid_ok):
        self.keys = frozenset(keys)
        self._wanted, self._commands, self._ports_ready, self._on_ready = wanted, commands, ports_ready, on_ready
        self._before_stop = before_stop or (lambda key: None)
        self._on_change = on_change or (lambda key, phase: None)
        self._busy = busy or (lambda key: False)
        self._linger = linger
        self._popen, self._pids, self._kill, self._now, self._sleep = popen, pids, kill, now, sleep
        self._pid_ok = pid_ok
        self._known = {}                # (motore, processo) -> pid gia' visto: il controllo costa 2 letture, non /proc intero
        self._phase = {k: 'idle' for k in self.keys}
        self._used = {}                 # ultima volta che una traccia lo voleva
        self._retry_at = {}
        self._children = {k: [] for k in self.keys}
        self._wake = threading.Event()
        self._thread = None

    def phase(self, key):
        """'idle' | 'starting' | 'ready' | 'failed', None se non e' un motore."""
        return self._phase.get(key)

    def status(self, key):
        """Stato della porta da mostrare al posto di quello vero: None = vale quello vero."""
        phase = self._phase.get(key)
        if phase in ('idle', 'starting'):
            return 'loading'
        return 'offline' if phase == 'failed' else None

    def is_ready(self, key):
        """False solo per un motore gestito e non (ancora) acceso."""
        return self.status(key) is None

    def poke(self):
        self._wake.set()

    def start_thread(self):
        if self.keys and self._thread is None:
            self._thread = threading.Thread(target=self._loop, name='engines', daemon=True)
            self._thread.start()

    def _loop(self):
        while True:
            try:
                self.tick()
            except Exception as e:
                print(f'[Motori] Errore: {e}')
            self._wake.wait(TICK_S)
            self._wake.clear()

    def tick(self):
        wanted = set(self._wanted())
        for key in sorted(self.keys):
            if self._busy(key):
                continue
            now = self._now()
            phase = self._phase[key]
            if key in wanted:
                self._used[key] = now
                if phase == 'ready' and not self._alive(key):
                    print(f'[Motori] {key} terminato (vedi {LOGS[key]})')
                    self._fail(key, RETRY_CRASH_S)
                elif phase == 'idle' or (phase == 'failed' and now >= self._retry_at.get(key, 0)):
                    self._start(key)
            elif phase == 'failed':
                self._set(key, 'idle', 'stopped')
            elif phase == 'ready' and now - self._used.get(key, now) >= self._linger:
                self._stop(key)

    def _set(self, key, phase, event):
        self._phase[key] = phase
        try:
            self._on_change(key, event)
        except Exception as e:
            print(f'[Motori] Avviso di {key} non riuscito: {e}')

    def _alive(self, key):
        for child in self._children[key]:
            child.poll()                # raccoglie un figlio gia' terminato
        return all(self._name_alive(key, name) for name in PROCESSES[key])

    def _name_alive(self, key, name):
        """Pid noto: si controlla solo quello. Scansione completa solo se non e' noto o e' appena morto (o riavviato
        con un altro pid: la scansione lo ritrova)."""
        pid = self._known.get((key, name))
        if pid is not None and self._pid_ok(pid, name):
            return True
        found = self._pids(name)
        if found:
            self._known[(key, name)] = found[0]
            return True
        self._known.pop((key, name), None)
        return False

    def _start(self, key):
        t0 = self._now()
        self._set(key, 'starting', 'loading')
        try:
            self._terminate(key)        # un resto di prima raddoppierebbe porte e suono
            env = dict(os.environ, JACK_NO_AUDIO_RESERVATION='1', JACK_NO_START_SERVER='1')
            for argv, log_path, pause in self._commands(key):
                with open(log_path, 'ab') as log:
                    self._children[key].append(self._popen(
                        argv, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                        start_new_session=True, close_fds=True, env=env))
                if pause:
                    self._sleep(pause)
            deadline = self._now() + PORT_TIMEOUT_S
            while not self._ports_ready(key):
                if any(c.poll() is not None for c in self._children[key]):
                    raise RuntimeError('si e\' chiuso subito (vedi %s)' % LOGS[key])
                if self._now() > deadline:
                    raise RuntimeError('non ha aperto le sue porte')
                self._sleep(0.25)
            self._phase[key] = 'ready'  # da qui i messaggi di on_ready arrivano
            self._on_ready(key)
        except Exception as e:
            print(f'[Motori] Avvio di {key} non riuscito: {e}')
            self._terminate(key)
            self._fail(key, RETRY_START_S)
            return
        self._used[key] = self._now()
        print(f'[Motori] {key} pronto in {self._now() - t0:.1f} s')
        self._set(key, 'ready', 'ready')

    def _fail(self, key, retry):
        self._retry_at[key] = self._now() + retry
        self._set(key, 'failed', 'failed')

    def _stop(self, key):
        try:
            self._before_stop(key)
        except Exception as e:
            print(f'[Motori] Stato di {key} non salvato: {e}')
        self._phase[key] = 'idle'
        self._terminate(key)
        print(f'[Motori] {key} fermato: nessuna traccia lo usa')
        self._set(key, 'idle', 'stopped')

    def _terminate(self, key):
        for name in PROCESSES[key]:
            self._known.pop((key, name), None)
        for name in PROCESSES[key]:
            pids = self._pids(name)
            self._signal(pids, signal.SIGTERM)
            deadline = self._now() + 3.0
            while pids and self._now() < deadline:
                for child in self._children[key]:
                    child.poll()
                pids = [p for p in pids if p in self._pids(name)]
                if pids:
                    self._sleep(0.1)
            self._signal(pids, signal.SIGKILL)
        for child in self._children[key]:
            child.poll()
        self._children[key] = []

    def _signal(self, pids, sig):
        for pid in pids:
            try:
                self._kill(pid, sig)
            except OSError:
                pass
