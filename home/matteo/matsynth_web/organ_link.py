"""Organo Hammond (setBfree, GPL, processo a parte) come strumento di MatSynth.

startfluid.sh avvia setBfree (pacchetto Debian: solo JACK MIDI) e a2jmidid. Il router scrive su ALSA, quindi
lo strumento esce sulla porta "Midi Through", che a2jmidid porta all'ingresso JACK di setBfree.
setBfree ascolta i canali MIDI 1 (upper), 2 (lower) e 3 (pedali). I CC 70-78 sono i drawbar: alla parte si
concede solo il volume (CC7), cosi' attacco, filtro ecc. non spostano i drawbar.
Nel setBfree del pacchetto il CC7 e' il pedale di swell, prima dell'overdrive: cambia anche la distorsione. Quello
compilato da MatSynth (home/matteo/setbfree, `OWN_BINARY`) ne fa il volume generale dopo il Leslie; lo swell
(espressione) resta sul CC11. Se il nostro manca si usa quello del pacchetto.
"""

import os
import signal
import subprocess
import threading
import time

import organ_params
import organ_setup

ORGAN_ALIAS = 'organ'
ORGAN_DEVICE = {'label': 'Organo', 'input': None,
                'output': {'descriptor': {'client': 'Midi Through', 'port': 'Midi Through Port-0'}},
                'controls': ['7']}
SHARED_CC = ('7',)        # il volume e' uno solo per i tre manuali: le parti dell'organo hanno lo stesso volume


def ensure_device(router):
    """Registra lo strumento "organ" se manca (un alias gia' presente resta com'e'). -> True se creato."""
    if ORGAN_ALIAS in {d['alias'] for d in router.devices_list()}:
        return False
    router.set_device(ORGAN_ALIAS, ORGAN_DEVICE)
    return True


class OrganState:
    """Comandi in vigore (setBfree non li conserva): uno solo, e' un solo strumento."""

    def __init__(self, saved=None):
        self._lock = threading.Lock()
        self._values = organ_params.normalize(saved)

    def values(self):
        with self._lock:
            return dict(self._values)

    def update(self, changes):
        """-> solo i valori davvero cambiati."""
        with self._lock:
            new = {k: v for k, v in changes.items() if organ_params.valid(k, v) and self._values[k] != v}
            self._values.update(new)
            return new


LEARN_TIMEOUT_S = 20.0


class OrganMidi:
    """Assegnazioni dei controller (MIDI learn) e traduzione dei messaggi diretti all'organo.
    `translate` gira nel thread del MIDI in ingresso: solo ricerche in dizionario sotto un lock proprio."""

    def __init__(self, state, saved=None, on_change=None, on_map=None, now=time.monotonic):
        self.state = state
        self._lock = threading.Lock()
        self._map = organ_params.normalize_map(saved)
        self._learn = None                       # (bersaglio, scadenza)
        self._on_change = on_change or (lambda changes: None)
        self._on_map = on_map or (lambda: None)
        self._now = now

    def mapping(self):
        with self._lock:
            return {str(cc): dict(e) for cc, e in self._map.items()}

    def learning(self):
        with self._lock:
            if self._learn and self._now() > self._learn[1]:
                self._learn = None
            return self._learn[0] if self._learn else None

    def learn(self, target):
        """Il prossimo controller mosso va a `target`; None annulla."""
        with self._lock:
            self._learn = (target, self._now() + LEARN_TIMEOUT_S) if target else None

    def assign(self, target, cc=None, mode='abs'):
        """Un controller per funzione: `cc` None toglie l'assegnazione."""
        with self._lock:
            self._map = {k: v for k, v in self._map.items() if v['target'] != target and k != cc}
            if cc is not None:
                self._map[cc] = {'target': target, 'mode': mode}

    def reset(self):
        with self._lock:
            self._map = organ_params.normalize_map(None)
            self._learn = None

    def translate(self, channel, cc, value):
        """Controller in arrivo per il manuale `channel` -> False: passa com'e'; None: si scarta;
        (cc, valore): da mandare all'organo al suo posto."""
        target = self.learning()
        if target and cc not in organ_params.NOT_LEARNABLE:
            self.learn(None)
            self.assign(target, cc, 'abs')
            self._on_map()
            return None
        with self._lock:
            entry = self._map.get(cc)
        if entry is None or channel not in (0, 1, 2):
            return False
        change = organ_params.mapped_change(entry, channel, value, self.state.values())
        if change is None:
            return None
        changed = self.state.update(dict([change]))
        if changed:
            self._on_change(changed)
        _ch, out_cc, out_val = organ_params.message(change[0], change[1], channel)
        return out_cc, out_val


# ── Regolazioni dello strumento (organ_setup.py) e riavvio del solo organo ─────────────
# setBfree legge all'avvio $XDG_CONFIG_HOME/setBfree/default.cfg (predefinito ~/.config): MatSynth lo riscrive a ogni
# modifica, sia all'avvio di tutto (startfluid.sh) sia al riavvio del solo organo vale lo stesso file.
def config_path(env=os.environ):
    base = env.get('XDG_CONFIG_HOME') or os.path.join(env.get('HOME') or os.path.expanduser('~'), '.config')
    return os.path.join(base, 'setBfree', 'default.cfg')


def read_text(path):
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except OSError:
        return None


def write_text(path, text):
    """Scrittura atomica; -> True se il contenuto e' cambiato."""
    if read_text(path) == text:
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, path)
    return True


class OrganSetup:
    """Valori delle regolazioni e con quali sta girando setBfree (`running`: letti dal file all'avvio di MatSynth
    o dopo un riavvio dell'organo)."""

    def __init__(self, saved=None, running_text=None):
        self._lock = threading.Lock()
        self._values = organ_setup.normalize(saved)
        self._running, self._map_ready = organ_setup.parse_running(running_text)

    def values(self):
        with self._lock:
            return dict(self._values)

    def update(self, changes):
        """-> solo i valori davvero cambiati."""
        with self._lock:
            new = {k: v for k, v in changes.items() if k in self._values and not organ_setup._same(self._values[k], v)}
            self._values.update(new)
            return new

    def started_with(self, text):
        """setBfree e' ripartito leggendo `text`."""
        with self._lock:
            self._running, self._map_ready = organ_setup.parse_running(text)

    def status(self):
        with self._lock:
            return {'pending': organ_setup.pending(self._values, self._running), 'map_ready': self._map_ready}


# Riga di avvio di startfluid.sh (tenerle uguali). Non si rilegge da /proc: setBfree riscrive la propria riga di
# comando (al posto di "midi.port=..." restano "midi.port" e il valore separati) e rilanciata cosi' perde il MIDI.
DEFAULT_ARGV = ['setBfree', 'midi.port=a2j:Midi Through.*capture.*',
                'jack.out.left=system:playback_1', 'jack.out.right=system:playback_2']
OWN_BINARY = '/home/matteo/setbfree/setBfree'


def binary():
    """Il setBfree di MatSynth se c'e', se no quello del pacchetto (come startfluid.sh)."""
    return OWN_BINARY if os.access(OWN_BINARY, os.X_OK) else 'setBfree'


MIDI_PORT_RE = r'a2j:Midi Through.*capture.*'      # = midi.port qui sopra
MIDI_IN = 'setBfree:midi_in'
LOG_PATH = '/tmp/setbfree.log'


def _pids(name='setBfree'):
    out = []
    for d in os.listdir('/proc'):
        if not d.isdigit():
            continue
        try:
            with open('/proc/%s/comm' % d) as f:
                if f.read().strip() != name:
                    continue
            with open('/proc/%s/stat' % d) as f:
                if f.read().rsplit(')', 1)[1].split()[0] == 'Z':
                    continue                  # gia' terminato, aspetta solo il padre
            out.append(int(d))
        except (OSError, IndexError):
            continue
    return out


class OrganProcess:
    """Riavvia setBfree con la riga di startfluid.sh: lo ferma, lo rilancia, aspetta le sue porte JACK e chiama
    `after` (collegamenti audio e comandi). Un riavvio alla volta; `on_phase(fase, info)` racconta l'avanzamento:
    stopping, starting, connecting, done ({seconds}) o failed ({message})."""

    PORT_TIMEOUT_S = 45.0

    def __init__(self, ports_ready, after, on_phase=None, pids=_pids, popen=subprocess.Popen,
                 kill=os.kill, now=time.monotonic, sleep=time.sleep, log_path=LOG_PATH):
        self._ports_ready, self._after = ports_ready, after
        self._on_phase = on_phase or (lambda phase, info: None)
        self._pids, self._popen, self._kill = pids, popen, kill
        self._now, self._sleep, self._log = now, sleep, log_path
        self._lock = threading.Lock()
        self._busy = False
        self._child = None
        self.last_seconds = None

    def busy(self):
        with self._lock:
            return self._busy

    def start(self):
        """-> False se un riavvio e' gia' in corso."""
        with self._lock:
            if self._busy:
                return False
            self._busy = True
        threading.Thread(target=self.run, daemon=True).start()
        return True

    def run(self):
        t0 = self._now()
        try:
            self._on_phase('stopping', {})
            pids = self._pids()
            argv = [binary()] + DEFAULT_ARGV[1:]
            self._stop(pids)
            self._on_phase('starting', {})
            log = open(self._log, 'ab')
            try:
                self._child = self._popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                          start_new_session=True, close_fds=True)
            finally:
                log.close()
            deadline = self._now() + self.PORT_TIMEOUT_S
            while not self._ports_ready():
                if self._child.poll() is not None:
                    raise RuntimeError('setBfree si e\' chiuso subito (vedi %s)' % self._log)
                if self._now() > deadline:
                    raise RuntimeError('setBfree non ha aperto le sue porte JACK')
                self._sleep(0.5)
            self._on_phase('connecting', {})
            self._sleep(1.0)                  # porta MIDI: setBfree la collega subito dopo quelle audio
            self._after()
            self.last_seconds = round(self._now() - t0, 1)
            self._on_phase('done', {'seconds': self.last_seconds})
        except Exception as e:                # qualunque guasto: la UI deve uscire dall'attesa
            self._on_phase('failed', {'message': str(e)})
        finally:
            with self._lock:
                self._busy = False

    def _stop(self, pids):
        if self._child is not None:
            self._child.poll()                # raccoglie un figlio gia' terminato
        for pid in pids:
            try:
                self._kill(pid, signal.SIGTERM)
            except OSError:
                pass
        deadline = self._now() + 3.0
        while pids and self._now() < deadline:
            if self._child is not None:
                self._child.poll()
            pids = [p for p in pids if p in self._pids()]
            if pids:
                self._sleep(0.1)
        for pid in pids:
            try:
                self._kill(pid, signal.SIGKILL)
            except OSError:
                pass
        if pids:
            self._sleep(0.3)
