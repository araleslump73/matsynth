"""Comandi del Mellotron (mellotrond, riproduttore di nastri tipo M400): nomi, CC, preset. Solo funzioni pure.

Stato = {nome: intero}: 0..127, tranne tape_a/b/c (numero del nastro, 0..9: vedi TAPES). mellotrond legge i CC su
qualsiasi canale. Il volume (CC7) non e' qui: e' quello della parte. I preset di fabbrica sono gli stessi sei di
mellotrond (Program Change 0-5): se cambi uno, cambia l'altro.
"""

# nastri: la posizione e' il valore del CC, l'id e' la cartella in mellotron/tapes/
TAPES = tuple({'id': tid, 'name': name} for tid, name in (
    ('mk2_violins', '3 Violins MkII'), ('m400_strings', 'Strings M400'), ('mk2_flute', 'Flute MkII'),
    ('m400_choir', 'Choir M400'), ('m400_cello', 'Cello M400'), ('mk2_brass', 'Brass MkII'),
    ('gc3_brass', 'GC3 Brass'), ('m400_woodwind', 'Woodwind M400'), ('m300a_violins', 'Violins M300 A'),
    ('m300b_violin', 'Violin M300 B')))
TAPE_CONTROLS = ('tape_a', 'tape_b', 'tape_c')
# interruttori: acceso da 64 in su (valori 0/127)
SWITCHES = ('dyn', 'loop', 'half', 'extend')

# nome -> (CC, iniziale): i valori iniziali sono quelli del preset "Archi MkII"
CONTROLS = {
    'tape_a':  (75, 0),       # nastro della pista A
    'tape_b':  (76, 2),       # pista B
    'tape_c':  (77, 3),       # pista C
    'mix':     (71, 0),       # selettore continuo: 0 solo A, 64 solo B, 127 solo C
    'tone':    (74, 100),     # tono (127 aperto)
    'pitch':   (70, 64),      # intonazione, +-3 semitoni (64 = esatta)
    'attack':  (73, 0),
    'release': (72, 20),
    'wow':     (78, 40),      # wow e flutter
    'age':     (79, 30),      # usura del nastro
    'click':   (80, 30),      # rumore meccanico di tasto e rilascio
    'dyn':     (81, 0),       # dinamica al tocco
    'loop':    (82, 0),       # nastro infinito
    'half':    (83, 0),       # mezza velocita'
    'extend':  (84, 127),     # tasti fuori da 43-77: la nota piu' vicina trasposta
}
ORDER = tuple(CONTROLS)
RANGES = {name: (0, len(TAPES) - 1) for name in TAPE_CONTROLS}      # comandi che non vanno 0..127

# ordine dei numeri: come ORDER
_PRESET_ROWS = (
    ('violins', 'Archi MkII',       (0, 2, 3, 0, 100, 64, 0, 20, 40, 30, 30, 0, 0, 0, 127)),
    ('flute',   'Flauto',           (0, 2, 3, 64, 95, 64, 0, 20, 45, 30, 35, 0, 0, 0, 127)),
    ('choir',   'Coro',             (0, 2, 3, 127, 100, 64, 5, 30, 35, 25, 25, 0, 0, 0, 127)),
    ('stchoir', 'Archi e coro',     (1, 3, 4, 32, 100, 64, 5, 30, 40, 30, 25, 0, 0, 0, 127)),
    ('brass',   'Ottoni e cello',   (5, 4, 1, 32, 105, 64, 0, 20, 40, 30, 30, 0, 0, 0, 127)),
    ('worn',    'Nastro consumato', (0, 2, 3, 32, 70, 64, 0, 25, 100, 100, 70, 0, 0, 0, 127)),
)
PRESETS = [{'id': pid, 'name': name, 'values': dict(zip(ORDER, row))} for pid, name, row in _PRESET_ROWS]


def defaults():
    return {k: v[1] for k, v in CONTROLS.items()}


def valid(name, value):
    if name not in CONTROLS or not isinstance(value, int) or isinstance(value, bool):
        return False
    lo, hi = RANGES.get(name, (0, 127))
    return lo <= value <= hi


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
    """(CC, valore) da mandare a mellotrond."""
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
