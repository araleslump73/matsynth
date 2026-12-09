"""Comandi dell'organo (setBfree): nomi, valori, CC e codifica. Solo funzioni pure.

Stato = {nome: intero}. I manuali sono i canali MIDI di setBfree: 0 upper, 1 lower, 2 pedali. I drawbar
valgono per il manuale del canale; Leslie e overdrive acceso rispondono su tutti e tre; il resto solo sul
canale 0 (mappa CC predefinita di setBfree 0.8.13, elencata con `setBfree -d`).
"""

MANUALS = ('upper', 'lower', 'pedal')
DRAWBARS = 9
DRAWBAR_CC = 70                                  # 70..78, da 16' a 1'
LESLIE_SLOW, LESLIE_STOP, LESLIE_FAST = 0, 1, 2

# nome -> (CC, massimo, iniziale, canali che lo accettano)
_ALL, _UPPER = (0, 1, 2), (0,)
CONTROLS = {
    'leslie':     (1, 2, LESLIE_SLOW, _ALL),
    'expression': (11, 127, 127, _ALL),          # pedale di swell: prima dell'overdrive, cambia anche la distorsione
    'od_on':      (65, 1, 0, _ALL),
    'od_char':    (93, 127, 0, _UPPER),
    'reverb':     (91, 127, 13, _UPPER),
    'perc_on':    (80, 1, 0, _UPPER),
    'perc_soft':  (81, 1, 0, _UPPER),
    'perc_fast':  (82, 1, 0, _UPPER),
    'perc_third': (83, 1, 0, _UPPER),
    'vib_mode':   (92, 5, 5, _UPPER),            # V1 C1 V2 C2 V3 C3
    'vib_upper':  (31, 1, 0, _UPPER),
    'vib_lower':  (30, 1, 0, _UPPER),
}
_DEFAULT_DRAWBARS = {'upper': (8, 8, 8, 0, 0, 0, 0, 0, 0), 'lower': (8, 3, 8, 0, 0, 0, 0, 0, 0),
                     'pedal': (8, 6, 0, 0, 0, 0, 0, 0, 0)}
for _ch, _m in enumerate(MANUALS):
    for _i in range(DRAWBARS):
        CONTROLS['%s.%d' % (_m, _i)] = (DRAWBAR_CC + _i, 8, _DEFAULT_DRAWBARS[_m][_i], (_ch,))


def defaults():
    return {k: v[2] for k, v in CONTROLS.items()}


def valid(name, value):
    c = CONTROLS.get(name)
    return bool(c) and isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= c[1]


def normalize(saved):
    """Stato completo: i valori validi di `saved`, gli iniziali per il resto."""
    out = defaults()
    if isinstance(saved, dict):
        out.update({k: v for k, v in saved.items() if valid(k, v)})
    return out


def check_changes(changes, channel):
    """-> None se tutti i comandi sono validi sul canale (None: su uno qualsiasi), altrimenti il motivo."""
    if not isinstance(changes, dict) or not changes:
        return 'changes: oggetto {comando: valore} atteso'
    for name, value in changes.items():
        if not valid(name, value):
            return f'comando o valore non valido: {name}'
        if channel is not None and channel not in CONTROLS[name][3]:
            return f'{name} non disponibile sul canale {channel + 1}'
    return None


def cc_value(name, value):
    """Valore interno -> valore del CC."""
    if '.' in name:
        return round(127 - value * 127 / 8)      # drawbar: 0 = tutto tirato fuori, 127 = chiuso
    if name == 'leslie':
        return (0, 64, 127)[value]
    if name == 'vib_mode':
        return value * 23 + 11
    if name == 'perc_third':
        return 0 if value else 127               # per setBfree >= 64 e' la seconda armonica
    if CONTROLS[name][1] == 1:
        return 127 if value else 0
    return value


def message(name, value, channel=None):
    """(canale, cc, valore). Senza `channel`: il primo che accetta il comando."""
    c = CONTROLS[name]
    return (c[3][0] if channel is None else channel, c[0], cc_value(name, value))


def all_messages(state):
    """Tutto lo stato, per un organo appena avviato: ogni comando sul suo primo canale."""
    return [message(k, state[k]) for k in CONTROLS]


def from_cc(channel, cc, value, state):
    """CC arrivato dalla tastiera su un canale dell'organo -> {nome: valore} ({} se non e' un comando)."""
    if channel not in (0, 1, 2):
        return {}
    if DRAWBAR_CC <= cc < DRAWBAR_CC + DRAWBARS:
        return {'%s.%d' % (MANUALS[channel], cc - DRAWBAR_CC): round((127 - value) * 8 / 127)}
    if cc == 64:                                 # pedale: alterna lento e veloce (solo alla pressione)
        if value < 64:
            return {}
        return {'leslie': LESLIE_FAST if state.get('leslie') == LESLIE_SLOW else LESLIE_SLOW}
    if cc == 95 and channel == 0:
        r = value // 32
        return {'vib_lower': r & 1, 'vib_upper': (r >> 1) & 1}
    for name, (n, top, _d, channels) in CONTROLS.items():
        if n != cc or '.' in name or channel not in channels:
            continue
        if name == 'leslie':
            return {name: min(2, value // 43)}
        if name == 'vib_mode':
            return {name: min(5, value // 23)}
        if name == 'perc_third':
            return {name: 0 if value >= 64 else 1}
        if top == 1:
            return {name: 1 if value >= 64 else 0}
        return {name: value}
    return {}


# ── MIDI learn: un controller della tastiera comanda una funzione ───────
# Bersagli senza manuale: il drawbar e' quello del manuale della parte che riceve.
TARGETS = tuple('drawbar.%d' % i for i in range(DRAWBARS)) + tuple(k for k in CONTROLS if '.' not in k)
# abs = il comando segue il valore (manopole, rotelle, pulsanti a due stati); press = ogni pressione cambia
MODES = ('abs', 'press')
# Mappa iniziale per il Fantom, dai comandi a scatto che trasmette (misurati il 2026-12-07): CC80 e CC81 mandano
# solo 127 a ogni pressione; CC17, CC91 e CC93 alternano 0 e 127. La leva di modulazione (CC1) resta libera:
# senza assegnazione setBfree la usa da se' per il Leslie.
DEFAULT_MAP = {80: {'target': 'leslie', 'mode': 'press'}, 81: {'target': 'perc_on', 'mode': 'press'},
               17: {'target': 'od_on', 'mode': 'abs'}, 91: {'target': 'vib_upper', 'mode': 'abs'},
               93: {'target': 'perc_third', 'mode': 'abs'}}
NOT_LEARNABLE = frozenset((0, 6, 32, 38, 98, 99, 100, 101)) | frozenset(range(120, 128))


def normalize_map(saved):
    """Mappa salvata ({"cc": {target, mode}}) -> {cc: {...}}; senza nulla di salvato quella iniziale."""
    if not isinstance(saved, dict):
        return {k: dict(v) for k, v in DEFAULT_MAP.items()}
    out = {}
    for key, e in saved.items():
        try:
            cc = int(key)
        except (TypeError, ValueError):
            continue
        if 0 <= cc <= 127 and cc not in NOT_LEARNABLE and isinstance(e, dict) \
                and e.get('target') in TARGETS and e.get('mode') in MODES:
            out[cc] = {'target': e['target'], 'mode': e['mode']}
    return out


def mapped_change(entry, channel, value, state):
    """Controller assegnato, arrivato per il manuale `channel` -> (nome, valore) oppure None."""
    target = entry['target']
    name = '%s.%s' % (MANUALS[channel], target[8:]) if target.startswith('drawbar.') else target
    if channel not in CONTROLS[name][3]:
        return None
    top = CONTROLS[name][1]
    if entry['mode'] == 'press':
        if value < 64:
            return None
        if name == 'leslie':
            return name, LESLIE_FAST if state[name] == LESLIE_SLOW else LESLIE_SLOW
        return name, 0 if state[name] >= top else state[name] + 1
    if name == 'leslie':
        return name, min(2, value // 43)
    return name, round(value * top / 127)
