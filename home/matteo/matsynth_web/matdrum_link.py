"""Matdrum (matdrumd, batteria a campioni): strumento "matdrum" nel registro dei dispositivi MIDI, stato dei comandi,
traduzione dello stato in messaggi per il daemon (Program Change + SysEx) e lettura del suo file di stato.

matdrumd non ha canale di controllo: note, CC7/CC10 e Program Change (= kit) arrivano dal router sulla porta MIDI ALSA
"Matdrum"; tutto il resto e' SysEx `F0 7D 4D 44 <cmd> ... F7` con valori a 14 bit (MSB LSB, 0..16383 -> 0..1)
(home/matteo/matdrum/matdrumd.cpp, docs/contracts.md).
"""

import json
import os
import threading
import time

import drum_eq
import matdrum_params as P

MATDRUM_ALIAS = 'matdrum'
KITS_DIR = '/home/matteo/matdrum/kits'
STATE_FILE = '/dev/shm/matdrum.state'
STATE_MAX_AGE_S = 1.5               # il daemon riscrive ogni 100 ms: un file piu' vecchio e' di un daemon morto
SYSEX_ID = (0x7D, 0x4D, 0x44)       # produttore "educational" 7D + "MD"
# Alle parti si concede solo il volume (CC7); il pan (CC10) e' del pezzo/parte e lo stesso daemon lo capisce. Tutto
# il resto sta nel pannello (POST /api/matdrum).
MATDRUM_DEVICE = {'label': 'Matdrum', 'input': None,
                  'output': {'descriptor': {'client': 'Matdrum', 'port': 'Matdrum'}},
                  'controls': ['7']}


def ensure_device(router):
    """Registra lo strumento "matdrum" se manca. -> True se creato. Se c'e' gia' riallinea solo i controlli."""
    old = next((d for d in router.devices_list() if d.get('alias') == MATDRUM_ALIAS), None)
    if old is None:
        router.set_device(MATDRUM_ALIAS, MATDRUM_DEVICE)
        return True
    if old.get('controls') != MATDRUM_DEVICE['controls']:
        router.set_device(MATDRUM_ALIAS, {'controls': list(MATDRUM_DEVICE['controls'])})
    return False


class MatdrumState:
    """Comandi in vigore (matdrumd non li conserva): uno solo, e' un solo strumento."""

    def __init__(self, saved=None, root=None):
        self._lock = threading.Lock()
        self._root = root
        self._values = P.normalize(resolve_kit(saved, root) if isinstance(saved, dict) else saved)

    def values(self):
        with self._lock:
            return P.normalize(self._values)           # copia profonda

    def update(self, changes):
        """`changes` (anche parziale, gia' validato o da un salvataggio) -> solo quel che e' davvero cambiato, con
        'mode': 'live' se EQ o intonazione hanno riportato in Live. Un blocco completo (scena) va benissimo."""
        with self._lock:
            new, changed = P.apply(self._values, self._prep(changes))
            self._values = new
            return changed

    def plan(self, changes):
        """Cosa cambierebbe `update(changes)`, senza farlo: serve a mandare i messaggi al daemon prima di cambiare lo stato
        (se non risponde, lo stato resta com'era)."""
        with self._lock:
            return P.apply(self._values, self._prep(changes))[1]

    def _prep(self, changes):
        """Un blocco completo (scena, preset) si rilegge con normalize, ma kit e modalita' che non contiene restano quelli
        attuali: un preset non deve riportare il kit al primo (era il bug "scelgo un preset e torna DRS")."""
        changes = resolve_kit(changes, self._root)
        if not _is_full(changes):
            return changes
        full = P.normalize(changes)
        for key in ('kit', 'kit_id', 'mode'):
            if key not in changes:
                full[key] = self._values[key]
        return full

    def resync_kit(self):
        """Dopo un cambio dell'elenco dei kit: l'indice del kit in uso dal suo id. -> cambi (da mandare) o {}."""
        with self._lock:
            kid = self._values.get('kit_id')
            ks = kits(self._root or KITS_DIR)
            idx = next((k['index'] for k in ks if k['id'] == kid), None)
            if idx is None:                       # cancellato: il primo kit
                idx, kid = 0, ks[0]['id'] if ks else None
            new, changed = P.apply(self._values, {'kit': idx, 'kit_id': kid})
            self._values = new
            return changed

    def set_mode(self, mode):
        with self._lock:
            new, changed = P.apply(self._values, {'mode': mode})
            self._values = new
            return changed


def _is_full(changes):
    """Blocco di scena/brano: ha tutti i pezzi (va riletto con normalize, che scarta quel che non vale)."""
    return isinstance(changes, dict) and isinstance(changes.get('pieces'), dict) and set(changes['pieces']) == set(P.PIECES)


# ── Messaggi per il daemon ──
# Voce: ('program', n) oppure ('sysex', [byte dati senza F0/F7]). L'invio lo fa app.py (router.send_device).

def v14(x):
    """0..1 -> (MSB, LSB)."""
    n = int(round(max(0.0, min(1.0, float(x))) * 16383))
    return n >> 7, n & 0x7F


def _sx(cmd, *args):
    return ('sysex', list(SYSEX_ID) + [cmd] + list(args))


def stage_params(piece, stage, p):
    """SysEx 01: parametri di uno stadio (piece 0..5, 6 = bus)."""
    data = []
    for x in p:
        data += v14(x)
    return _sx(0x01, piece, P.STAGES[stage][0], len(p), *data)


def stage_enable(piece, stage, on):
    return _sx(0x02, piece, P.STAGES[stage][0], 1 if on else 0)


def mixer(piece, k, v):
    """SysEx 03: k 0 vol, 1 pan, 2 send, 3 mute, 4 solo, 5 tune (bool -> 0/1)."""
    return _sx(0x03, piece, k, *v14(1.0 if v is True else 0.0 if v is False else v))


MIXER_K = {'vol': 0, 'pan': 1, 'send': 2, 'mute': 3, 'solo': 4, 'tune': 5}


def mode_message(mode):
    return _sx(0x04, 1 if mode == 'static' else 0)


def _node_messages(idx, node, stages):
    out = []
    for s in stages:                                      # prima i parametri, poi l'interruttore
        if s in node and 'p' in node[s]:
            out.append(stage_params(idx, s, node[s]['p']))
    for s in stages:
        if s in node and 'on' in node[s]:
            out.append(stage_enable(idx, s, node[s]['on']))
    for k in P.MIXER_NUM + P.MIXER_BOOL:
        if k in node:
            out.append(mixer(idx, MIXER_K[k], node[k]))
    return out


def messages(changes):
    """Cambiamenti (sottoalbero, come lo restituisce MatdrumState.update) -> messaggi minimi per il daemon, nell'ordine
    in cui devono arrivare: kit, pezzi, bus, per ultima la modalita' (Statica applica EQ e intonazione gia' mandati)."""
    out = []
    if 'kit' in changes:
        out.append(('program', changes['kit']))
    for name, node in (changes.get('pieces') or {}).items():
        out += _node_messages(drum_eq.PIECES.index(name), node, P.STAGE_ORDER)
    if changes.get('bus'):
        out += _node_messages(P.BUS, changes['bus'], P.BUS_STAGES)
    if 'mode' in changes:
        out.append(mode_message(changes['mode']))
    return out


def all_messages(values):
    """Tutto lo stato: per un daemon appena avviato (non conserva niente). Il kit va prima: in Statica la modalita'
    resta e si riapplica sul kit nuovo; la modalita' va per ultima."""
    full = {'kit': values['kit'], 'pieces': values['pieces'], 'bus': values['bus'], 'mode': values['mode']}
    return messages(full)


def factory_message():
    """SysEx 05: tutto ai valori di fabbrica del daemon."""
    return _sx(0x05)


# ── Kit e file di stato ──

def kits(root=KITS_DIR):
    """[{index, id, name, license, composed}] dei kit presenti, nell'ordine in cui li numera il daemon: prima quelli di
    fabbrica, poi i composti (file `composed`), ognuno in ordine alfabetico; le cartelle nascoste (.derived-, lavoro)
    e quelle senza kit.idx non contano. Un kit.json assente o rovinato non nasconde il kit: nome = cartella."""
    try:
        names = [n for n in os.listdir(root) if not n.startswith('.')
                 and os.path.isfile(os.path.join(root, n, 'kit.idx'))]
    except OSError:
        return []
    comp = {n: os.path.exists(os.path.join(root, n, 'composed')) for n in names}
    names.sort(key=lambda n: (comp[n], n))
    out = []
    for i, d in enumerate(names):
        info = {}
        try:
            with open(os.path.join(root, d, 'kit.json'), encoding='utf-8') as f:
                info = json.load(f)
        except (OSError, ValueError):
            pass
        info = info if isinstance(info, dict) else {}
        name, lic = info.get('name'), info.get('license')
        out.append({'index': i, 'id': d, 'name': name if isinstance(name, str) and name else d,
                    'license': lic if isinstance(lic, str) else '', 'composed': comp[d]})
    return out


def resolve_kit(changes, root=None):
    """`changes` con kit e kit_id d'accordo: kit_id (stabile) vince sull'indice se il kit c'e' ancora; un indice da
    solo si completa col suo id. Un blocco vecchio senza kit_id (scene, brani di prima dei kit composti) ha l'indice
    fra i kit di fabbrica, che non si spostano. -> copia."""
    if not isinstance(changes, dict) or ('kit' not in changes and 'kit_id' not in changes):
        return changes
    out = dict(changes)
    ks = kits(root or KITS_DIR)
    by_id = {k['id']: k['index'] for k in ks}
    if out.get('kit_id') in by_id:
        out['kit'] = by_id[out['kit_id']]
    elif isinstance(out.get('kit'), int):
        hit = next((k for k in ks if k['index'] == out['kit']), None)
        out['kit_id'] = hit['id'] if hit else None
    else:
        out.pop('kit_id', None)
    return out


def rescan_message():
    """SysEx 06: il daemon rilegge l'elenco dei kit (uno composto nuovo, rinominato, cancellato o riscritto)."""
    return _sx(0x06)


def preview_message(kit_dir=None, notes=()):
    """SysEx 07: anteprima con le sole `notes` del kit `kit_dir` (cartella in KITS_DIR); senza cartella si toglie."""
    name = (kit_dir or '').encode('ascii')
    if len(name) > 40 or any(b >= 0x80 for b in name):
        raise ValueError('cartella non valida per l\'anteprima')
    return _sx(0x07, *name, 0, *[int(n) & 0x7F for n in notes][:40]) if name else _sx(0x07)


def preview_hit_message(note, velocity):
    """SysEx 08: un colpo dell'anteprima."""
    return _sx(0x08, int(note) & 0x7F, max(1, min(127, int(velocity))))


def choke_message(note):
    """Aftertouch polifonico: stoppa il piatto della nota (anche dell'anteprima)."""
    return ('polytouch', int(note) & 0x7F)


def available(root=KITS_DIR):
    """Ci sono kit da suonare? (il batterista parte da Matdrum solo se si)."""
    return bool(kits(root))


def parse_state(text):
    """Testo di /dev/shm/matdrum.state -> {'mode', 'progress', 'kit', 'pieces': [{'act', 'gate', 'comp'}], 'bus'}.
    Righe sconosciute o rotte si saltano."""
    out = {'mode': 'live', 'progress': 0.0, 'kit': '', 'pieces': [None] * len(P.PIECES), 'bus': 0.0, 'preview': ''}
    for line in text.splitlines():
        f = line.split()
        try:
            if f[0] == 'mode':
                out['mode'] = 'static' if f[1] == 'static' else 'live'
            elif f[0] == 'progress':
                out['progress'] = float(f[1])
            elif f[0] == 'kit':
                out['kit'] = line.partition(' ')[2].strip()
            elif f[0] == 'piece' and 0 <= int(f[1]) < len(P.PIECES):
                out['pieces'][int(f[1])] = {'act': float(f[2]), 'gate': float(f[3]), 'comp': float(f[4])}
            elif f[0] == 'bus':
                out['bus'] = float(f[1])
            elif f[0] == 'preview':
                out['preview'] = f[1]
        except (IndexError, ValueError):
            continue
    out['pieces'] = [p or {'act': 0.0, 'gate': 0.0, 'comp': 0.0} for p in out['pieces']]
    return out


def read_state(path=STATE_FILE, now=None, max_age=STATE_MAX_AGE_S):
    """Stato del daemon per i meter, o None se il file manca o e' vecchio (daemon fermo)."""
    try:
        if (now if now is not None else time.time()) - os.stat(path).st_mtime > max_age:
            return None
        with open(path, encoding='ascii', errors='replace') as f:
            return parse_state(f.read(2048))
    except OSError:
        return None


def kit_id(index, root=None):
    """id (cartella) del kit numero `index`, o None se non c'e'."""
    return next((k['id'] for k in kits(root or KITS_DIR) if k['index'] == index), None)


def kit_index(kid, root=None):
    """Numero del kit con id `kid`, o None."""
    return next((k['index'] for k in kits(root or KITS_DIR) if k['id'] == kid), None)
