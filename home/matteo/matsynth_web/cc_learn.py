"""MIDI learn degli strumenti: quale controller della tastiera comanda quale funzione. Usato da DX7, piano
elettrico, Solina, Mellotron, Mug-73 e organo (organ_link.OrganMidi).

Mappa = {cc: {target, mode}}: un controller per funzione e una funzione per controller. `mode` e' "abs" (il
comando segue il valore: manopole, rotelle, pulsanti a due stati) o "press" (ogni pressione, valore >= 64, fa
scattare il comando al passo dopo: per i pulsanti che mandano solo 127).
L'assegnazione e' dell'impianto (last_state.json), non di scene e brani.
"""

import threading
import time

LEARN_TIMEOUT_S = 20.0
MODES = ('abs', 'press')
# Mai assegnabili: Bank Select, RPN/NRPN e Data Entry, messaggi di modo del canale (Note off, Reset ecc.)
NOT_LEARNABLE = frozenset((0, 6, 32, 38, 98, 99, 100, 101)) | frozenset(range(120, 128))


def normalize_map(saved, targets, default):
    """Mappa salvata ({"cc": {target, mode}}) -> {cc: {...}}; senza nulla di salvato `default`."""
    if not isinstance(saved, dict):
        return {k: dict(v) for k, v in default.items()}
    out, seen = {}, set()
    for key, e in saved.items():
        try:
            cc = int(key)
        except (TypeError, ValueError):
            continue
        if 0 <= cc <= 127 and cc not in NOT_LEARNABLE and isinstance(e, dict) \
                and e.get('target') in targets and e.get('mode') in MODES and e['target'] not in seen:
            seen.add(e['target'])
            out[cc] = {'target': e['target'], 'mode': e['mode']}
    return out


def identity_map(native):
    """{funzione: CC nativo} -> la mappa che lascia ogni CC al suo posto."""
    return {cc: {'target': t, 'mode': 'abs'} for t, cc in native.items()}


def scaled(value, lo, hi, steps=None):
    """Valore del CC 0..127 -> lo..hi. Con `steps` (comandi a scatti) uno dei passi lo..hi interi:
    a due passi la meta' alta del CC e' acceso, come i pulsanti."""
    if steps:
        n = int(hi - lo) + 1
        return lo + min(n - 1, value * n // 128)
    return lo + (hi - lo) * value / 127


def next_step(current, lo, hi):
    """Passo dopo `current` per una pressione (dopo l'ultimo si torna al primo)."""
    c = int(round(current))
    return lo if c >= hi or c < lo else c + 1


def check_request(data, targets):
    """Corpo di POST /api/<strumento>/midi -> (azione, argomenti) oppure (None, motivo).
    {learn: funzione | null} | {target, cc: n | null, mode} | {reset: true}."""
    if not isinstance(data, dict):
        return None, 'corpo JSON atteso'
    if data.get('reset') is True:
        return 'reset', ()
    if 'learn' in data:
        if data['learn'] is not None and data['learn'] not in targets:
            return None, 'funzione sconosciuta'
        return 'learn', (data['learn'],)
    target, cc, mode = data.get('target'), data.get('cc'), data.get('mode', 'abs')
    cc_ok = cc is None or (isinstance(cc, int) and not isinstance(cc, bool) and 0 <= cc <= 127
                           and cc not in NOT_LEARNABLE)
    if target not in targets or not cc_ok or mode not in MODES:
        return None, 'target, cc o mode non validi'
    return 'assign', (target, cc, mode)


class CcLearn:
    """Assegnazioni dei controller di uno strumento e traduzione dei controller diretti a lui.

    apply(entry, canale, valore) -> come `translate` (False / None / (cc, valore)): esegue il comando assegnato.
    block: CC che lo strumento capirebbe da se' (i suoi comandi): senza assegnazione si scartano, cosi' dopo aver
    spostato una funzione su un altro controller quello vecchio non la muove piu'.
    `translate` gira nel thread del MIDI in ingresso: solo ricerche in dizionario sotto un lock proprio."""

    def __init__(self, targets, default_map, apply, saved=None, block=(), on_map=None, now=time.monotonic):
        self.targets = tuple(targets)
        self._default = {k: dict(v) for k, v in default_map.items()}
        self._apply = apply
        self._block = frozenset(block)
        self._lock = threading.Lock()
        self._map = normalize_map(saved, self.targets, self._default)
        self._learn = None                       # (funzione, scadenza)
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

    def view(self):
        return {'midi_map': self.mapping(), 'learning': self.learning(), 'targets': list(self.targets)}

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
            self._map = {k: dict(v) for k, v in self._default.items()}
            self._learn = None

    def handle(self, action, args):
        """Esegue una richiesta gia' controllata da check_request; -> True se la mappa e' cambiata."""
        if action == 'reset':
            self.reset()
            return True
        if action == 'learn':
            self.learn(*args)
            return False
        self.assign(*args)
        return True

    def translate(self, channel, cc, value):
        """Controller in arrivo per il canale `channel` -> False: passa com'e'; None: si scarta;
        (cc, valore): da mandare allo strumento al suo posto."""
        target = self.learning()
        if target and cc not in NOT_LEARNABLE:
            self.learn(None)
            self.assign(target, cc, 'abs')
            self._on_map()
            return None
        with self._lock:
            entry = self._map.get(cc)
        if entry is None:
            return None if cc in self._block else False
        return self._apply(entry, channel, value)


def cc_instrument(native, state, on_change, saved=None, on_map=None, now=time.monotonic, ranges=None):
    """MIDI learn di uno strumento che capisce i propri comandi come CC 0..127 (DX7, piano elettrico, Solina).

    native: {funzione: il suo CC nello strumento}. Mappa iniziale = ogni CC al suo posto (com'era prima del
    learn). Un controller assegnato diventa il CC nativo della funzione, e il pannello si riallinea
    (`on_change({funzione: valore})`, dal thread del MIDI: va rimandato altrove). In "press" la funzione
    alterna spento (0) e acceso (127).

    ranges: {funzione: (min, max)} per i comandi a scatti che non vanno 0..127 (i nastri del Mellotron): il
    controller si scala sui passi, in "press" ogni pressione passa al successivo."""
    ranges = ranges or {}

    def apply(entry, _channel, value):
        name = entry['target']
        steps = ranges.get(name)
        if entry['mode'] == 'press':
            if value < 64:
                return None
            if steps:
                value = next_step(state.values()[name], *steps)
            else:
                value = 0 if state.values()[name] >= 64 else 127
        elif steps:
            value = scaled(value, *steps, steps=True)
        changed = state.update({name: value})
        if changed:
            on_change(changed)
        return native[name], value

    return CcLearn(tuple(native), identity_map(native), apply, saved=saved, block=native.values(),
                   on_map=on_map, now=now)
