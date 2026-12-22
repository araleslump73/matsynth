"""MIDI learn della band dal vivo: un pedale (CC) o un pad (nota) della tastiera accende/spegne la band o cambia
sezione. Convenzioni come cc_learn.py: assegnazione dell'impianto (last_state.json, chiave `band_learn`).

handle(msg) gira nel thread di rtmidi: un dict lookup per messaggio e basta. Le azioni vere (accendi la band, cambia
sezione) costano, quindi vanno in una coda consumata da un thread a parte.
"""

import queue
import threading
import time

ACTIONS = ('power', 'intro', 'verse', 'chorus', 'fill', 'ending')
LEARN_TIMEOUT_S = 20.0
# CC mai assegnabili: sustain (64) e i messaggi di modo del canale (120-127)
NOT_LEARNABLE = frozenset((64,)) | frozenset(range(120, 128))


def _key(msg):
    """(tipo, canale, numero) per CC e note; None per il resto."""
    t = msg.type
    if t == 'control_change':
        return ('cc', msg.channel, msg.control)
    if t == 'note_on' or t == 'note_off':
        return ('note', msg.channel, msg.note)
    return None


def normalize(saved):
    """Mappa salvata {azione: {type, channel, number}} -> {azione: dict | None} (valori sporchi scartati)."""
    out = {a: None for a in ACTIONS}
    if not isinstance(saved, dict):
        return out
    seen = set()
    for a in ACTIONS:
        e = saved.get(a)
        if not isinstance(e, dict) or e.get('type') not in ('cc', 'note'):
            continue
        try:
            ch, n = int(e['channel']), int(e['number'])
        except (KeyError, TypeError, ValueError):
            continue
        k = (e['type'], ch, n)
        if 0 <= ch <= 15 and 0 <= n <= 127 and k not in seen \
                and not (e['type'] == 'cc' and n in NOT_LEARNABLE):
            seen.add(k)
            out[a] = {'type': e['type'], 'channel': ch, 'number': n}
    return out


class BandControl:
    def __init__(self, saved, save_fn, run_fn):
        """save_fn(mappings): persiste. run_fn(azione): esegue (nel thread worker)."""
        self._save, self._run = save_fn, run_fn
        self._lock = threading.Lock()
        self._map = normalize(saved)
        self._by_key = {}                       # (tipo, canale, numero) -> azione: letto senza lock dal thread MIDI
        self._down = {}                         # chiave -> ultimo valore (fronte di salita dei CC)
        self._learning = None
        self._deadline = 0.0
        self._q = queue.SimpleQueue()
        self._worker = None
        self._rebuild()

    def _rebuild(self):
        self._by_key = {(e['type'], e['channel'], e['number']): a for a, e in self._map.items() if e}

    # ── API ──
    def state(self):
        with self._lock:
            return {a: (dict(e) if e else None) for a, e in self._map.items()}, self._learning_now()

    def _learning_now(self):
        if self._learning and time.monotonic() > self._deadline:
            self._learning = None
        return self._learning

    def learn(self, action):
        with self._lock:
            self._learning, self._deadline = action, time.monotonic() + LEARN_TIMEOUT_S

    def cancel(self):
        with self._lock:
            self._learning = None

    def clear(self, action):
        with self._lock:
            self._map[action] = None
            if self._learning == action:
                self._learning = None
            self._rebuild()
            snap = {a: (dict(e) if e else None) for a, e in self._map.items()}
        self._save(snap)

    # ── thread MIDI ──
    def handle(self, msg):
        """True se il messaggio e' un pedale/pad assegnato (o appena imparato): non deve arrivare alla band."""
        key = _key(msg)
        if key is None:
            return False
        if self._learning is not None and self._try_learn(msg, key):
            return True
        action = self._by_key.get(key)
        if action is None:
            return False
        if key[0] == 'cc':
            # fronte di salita; i pulsanti che mandano solo 127 ripetono comunque dopo mezzo secondo
            prev, t0 = self._down.get(key, (0, 0.0))
            now = time.monotonic()
            self._down[key] = (msg.value, now)
            fire = msg.value >= 64 and (prev < 64 or now - t0 > 0.5)
        else:
            fire = msg.type == 'note_on' and msg.velocity > 0
        if fire:
            self._enqueue(action)
        return True

    def _try_learn(self, msg, key):
        if key[0] == 'cc':
            if key[2] in NOT_LEARNABLE or msg.value < 64:
                return False
        if key[0] == 'note' and not (msg.type == 'note_on' and msg.velocity > 0):
            return False
        with self._lock:
            action = self._learning_now()
            if action is None:
                return False
            self._learning = None
            for a, e in self._map.items():      # un controller per funzione e una funzione per controller
                if e and (e['type'], e['channel'], e['number']) == key:
                    self._map[a] = None
            self._map[action] = {'type': key[0], 'channel': key[1], 'number': key[2]}
            self._rebuild()
            snap = {a: (dict(e) if e else None) for a, e in self._map.items()}
        self._enqueue(None, snap)
        return True

    def _enqueue(self, action, snap=None):
        if self._worker is None:
            self._worker = threading.Thread(target=self._loop, daemon=True, name='band-learn')
            self._worker.start()
        self._q.put((action, snap))

    def _loop(self):
        while True:
            action, snap = self._q.get()
            try:
                if snap is not None:
                    self._save(snap)
                if action is not None:
                    self._run(action)
            except Exception as e:
                print(f'[BandLearn] {e}', flush=True)
