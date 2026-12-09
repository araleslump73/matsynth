"""Comandi della Solina (solinad, string machine): nomi, CC, preset. Solo funzioni pure.

Stato = {nome: intero 0..127}. solinad legge i CC su qualsiasi canale. Il volume (CC7) non e' qui: e' quello della
parte. I preset di fabbrica sono gli stessi cinque di solinad (Program Change 0-4): se cambi uno, cambia l'altro.
"""

# nome -> (CC, iniziale): i valori iniziali sono quelli del preset "Strings"
CONTROLS = {
    'violin':   (70, 100),    # registro Violin (saw brillanti)
    'viola':    (71, 0),      # registro Viola (banda media)
    'cello':    (72, 60),     # registro Cello (caldo)
    'bass':     (73, 0),      # registro Bass (profondo)
    'attack':   (74, 40),     # attacco: 5 ms .. 1.5 s
    'release':  (75, 50),     # rilascio: 30 ms .. 3 s
    'ensemble': (76, 127),    # ensemble acceso (da 64 in su) o spento
    'rate':     (77, 64),     # velocita' dell'ensemble
    'depth':    (78, 80),     # profondita' dell'ensemble
}
ORDER = tuple(CONTROLS)

# ordine dei numeri: violin, viola, cello, bass, attack, release, ensemble, rate, depth
_PRESET_ROWS = (
    ('strings', 'Strings', (100, 0, 60, 0, 40, 50, 127, 64, 80)),
    ('violin',  'Violin',  (127, 0, 0, 0, 30, 40, 127, 64, 90)),
    ('viola',   'Viola',   (0, 127, 40, 0, 50, 60, 127, 50, 80)),
    ('cello',   'Cello',   (0, 40, 127, 60, 50, 70, 127, 45, 70)),
    ('full',    'Full',    (90, 80, 90, 70, 60, 90, 127, 70, 100)),
)
PRESETS = [{'id': pid, 'name': name, 'values': dict(zip(ORDER, row))} for pid, name, row in _PRESET_ROWS]


def defaults():
    return {k: v[1] for k, v in CONTROLS.items()}


def valid(name, value):
    return name in CONTROLS and isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 127


def normalize(saved):
    """Stato completo: i valori validi di `saved`, gli iniziali per il resto."""
    out = defaults()
    if isinstance(saved, dict):
        out.update({k: v for k, v in saved.items() if valid(k, v)})
    return out


def check_changes(changes):
    """-> None se validi, altrimenti il motivo."""
    if not isinstance(changes, dict) or not changes:
        return 'changes: oggetto {comando: valore} atteso'
    for name, value in changes.items():
        if not valid(name, value):
            return f'comando o valore non valido: {name}'
    return None


def message(name, value):
    """(CC, valore) da mandare a solinad."""
    return CONTROLS[name][0], value


def all_messages(values):
    return [message(k, values[k]) for k in ORDER]


def preset(pid):
    for p in PRESETS:
        if p['id'] == pid:
            return p
    return None


def current_preset(values):
    """id del preset che coincide coi valori, o None se sono stati modificati."""
    for p in PRESETS:
        if p['values'] == {k: values.get(k) for k in ORDER}:
            return p['id']
    return None
