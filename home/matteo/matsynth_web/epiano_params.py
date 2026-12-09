"""Comandi del piano elettrico (epianod, mda ePiano): nomi, CC, preset. Solo funzioni pure.

Stato = {nome: intero 0..127}. epianod trasforma ogni CC nel parametro mda corrispondente (valore / 127) su
qualsiasi canale. Il volume (CC7) non e' qui: e' quello della parte.
"""

# nome -> (CC, iniziale): i valori iniziali sono quelli del preset "Default" di mda ePiano
CONTROLS = {
    'decay':    (75, 64),     # decadimento dell'inviluppo
    'release':  (72, 64),     # rilascio
    'hardness': (73, 64),     # durezza del martelletto (timbro per velocity)
    'treble':   (74, 64),     # acuti
    'tremolo':  (71, 64),     # 64 = niente; sotto autopan, sopra tremolo
    'rate':     (70, 83),     # velocita' dell'LFO
    'touch':    (76, 32),     # sensibilita' al tocco
    'width':    (77, 64),     # larghezza stereo
    'drive':    (79, 0),      # overdrive
}
ORDER = tuple(CONTROLS)

# i cinque programmi di mda ePiano, nell'ordine del Program Change 0-4; i valori sono i suoi (0..1) x 127
_PRESET_ROWS = (
    ('default', 'Default',  (.500, .500, .500, .500, .500, .650, .250, .500, .000)),
    ('bright',  'Bright',   (.500, .500, 1.00, .800, .500, .650, .250, .500, .500)),
    ('mellow',  'Mellow',   (.500, .500, 0.00, 0.00, .500, .650, .250, .500, .000)),
    ('autopan', 'Autopan',  (.500, .500, .500, .500, .250, .650, .250, .500, .000)),
    ('tremolo', 'Tremolo',  (.500, .500, .500, .500, .750, .650, .250, .500, .000)),
)
# ordine dei numeri di una riga di _PRESET_ROWS: decay, release, hardness, treble, tremolo, rate, touch, width, drive
PRESETS = [{'id': pid, 'name': name, 'values': {n: int(round(v * 127)) for n, v in zip(ORDER, row)}}
           for pid, name, row in _PRESET_ROWS]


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
    """(CC, valore) da mandare a epianod."""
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
