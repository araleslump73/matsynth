"""Comandi del DX7 (dx7d): voce scelta e manopole del pannello. Solo funzioni pure.

Stato = {bank: id del banco (dx7_banks), voice: 0..31, cutoff, resonance, mono: 0..127}. La voce non e' un CC: la
manda app.py come SysEx (dx7_banks.voice_sysex_data). Le manopole sono CC che dx7d legge su qualsiasi canale.
Il volume (CC7) non e' qui: e' quello della parte.
"""

import dx7_banks

VOICE_KEYS = ('bank', 'voice')
# nome -> (CC, iniziale)
KNOBS = {
    'cutoff':    (74, 127),   # brillantezza: filtro passa-basso di Dexed, 127 = filtro escluso (il DX7 originale)
    'resonance': (71, 0),     # risonanza del filtro
    'mono':      (75, 0),     # da 64 in su: monofonico (legato)
}
ORDER = VOICE_KEYS + tuple(KNOBS)
DEFAULT_BANK, DEFAULT_VOICE = 'rom1a', 10      # E.PIANO 1, il suono del DX7


def defaults():
    out = {'bank': DEFAULT_BANK, 'voice': DEFAULT_VOICE}
    out.update({k: v[1] for k, v in KNOBS.items()})
    return out


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def valid(name, value):
    if name == 'bank':
        return dx7_banks.valid_bank_id(value)
    if name == 'voice':
        return _int(value) and 0 <= value <= 31
    return name in KNOBS and _int(value) and 0 <= value <= 127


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
    """(CC, valore) di una manopola da mandare a dx7d."""
    return KNOBS[name][0], value


def knob_messages(values):
    return [message(k, values[k]) for k in KNOBS if k in values]


def all_messages(values):
    """Solo le manopole: la voce va come SysEx (vedi app.py)."""
    return knob_messages(values)
