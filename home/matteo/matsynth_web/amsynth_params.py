"""Comandi dell'Amsynth (amsynth, synth sottrattivo a due oscillatori): nomi, CC, preset. Solo funzioni pure.

Stato = {nome: intero 0..127}, un CC per ogni parametro di amsynth (tolti volume, che e' quello della parte, e
riverbero, che e' dei send di matfx). amsynth ha CC fissi solo per il volume (CC7); gli altri li assegna il file
`controllers` che engines.py scrive a ogni avvio da questa tabella (CONTROLS), quindi la tabella e il file sono
sempre d'accordo. Per amsynth un CC e' la posizione normalizzata del parametro (min..max): i parametri a scelta
(forma d'onda, tipo di filtro...) sono interi e il CC e' il posto scelto spalmato su 0..127.

I preset di fabbrica sono i 26 di amsynth (amsynth_factory.bank, scaricato da build.sh, letto da amsynth_bank.py):
si caricano con set_factory(), prima non ce n'e' nessuno tranne "Init".
"""

# nome -> (tipo, minimo, massimo, iniziale) con i numeri di amsynth (Parameter.cpp); tipo: knob | choice | switch.
# choice e switch sono interi: opzioni = massimo - minimo + 1.
SPECS = {
    'osc1_waveform':     ('choice', 0, 4, 2),
    'osc1_pulsewidth':   ('knob', 0.0, 1.0, 1.0),
    'osc2_waveform':     ('choice', 0, 4, 2),
    'osc2_pulsewidth':   ('knob', 0.0, 1.0, 1.0),
    'osc2_range':        ('choice', -3, 4, 0),
    'osc2_pitch':        ('knob', -12, 12, 0),
    'osc2_detune':       ('knob', -1.0, 1.0, 0.0),
    'osc2_sync':         ('switch', 0, 1, 0),
    'osc_mix':           ('knob', -1.0, 1.0, 0.0),
    'osc_mix_mode':      ('switch', 0, 1, 0),            # 1 = modulazione ad anello
    'filter_type':       ('choice', 0, 4, 0),            # passa-basso, passa-alto, passa-banda, notch, escluso
    'filter_slope':      ('switch', 0, 1, 1),            # 0 = 12 dB, 1 = 24 dB
    'filter_cutoff':     ('knob', -0.5, 1.5, 1.5),
    'filter_resonance':  ('knob', 0.0, 0.97, 0.0),
    'filter_env_amount': ('knob', -16.0, 16.0, 0.0),
    'filter_kbd_track':  ('knob', 0.0, 1.0, 1.0),
    'filter_vel_sens':   ('knob', 0.0, 1.0, 1.0),
    'filter_attack':     ('knob', 0.0, 2.5, 0.0),
    'filter_decay':      ('knob', 0.0, 2.5, 0.0),
    'filter_sustain':    ('knob', 0.0, 1.0, 1.0),
    'filter_release':    ('knob', 0.0, 2.5, 0.0),
    'amp_attack':        ('knob', 0.0, 2.5, 0.0),
    'amp_decay':         ('knob', 0.0, 2.5, 0.0),
    'amp_sustain':       ('knob', 0.0, 1.0, 1.0),
    'amp_release':       ('knob', 0.0, 2.5, 0.0),
    'amp_vel_sens':      ('knob', 0.0, 1.0, 1.0),
    'lfo_waveform':      ('choice', 0, 6, 0),
    'lfo_freq':          ('knob', 0.0, 7.5, 0.0),
    'freq_mod_amount':   ('knob', 0.0, 1.25992105, 0.0),
    'freq_mod_osc':      ('choice', 0, 2, 0),            # oscillatori modulati dall'LFO: entrambi, 1, 2
    'filter_mod_amount': ('knob', -1.0, 1.0, -1.0),
    'amp_mod_amount':    ('knob', -1.0, 1.0, -1.0),
    'keyboard_mode':     ('choice', 0, 2, 0),            # polifonico, monofonico, legato
    'portamento_time':   ('knob', 0.0, 1.0, 0.0),
    'portamento_mode':   ('switch', 0, 1, 0),            # 0 = sempre, 1 = solo legato
    'distortion_crunch': ('knob', 0.0, 0.9, 0.0),
}

# gruppi del pannello e ordine dei comandi (e dei CC, assegnati in quest'ordine)
GROUPS = (
    ('osc1', ('osc1_waveform', 'osc1_pulsewidth')),
    ('osc2', ('osc2_waveform', 'osc2_pulsewidth', 'osc2_range', 'osc2_pitch', 'osc2_detune', 'osc2_sync')),
    ('mix', ('osc_mix', 'osc_mix_mode')),
    ('filter', ('filter_type', 'filter_slope', 'filter_cutoff', 'filter_resonance', 'filter_env_amount',
                'filter_kbd_track', 'filter_vel_sens')),
    ('fenv', ('filter_attack', 'filter_decay', 'filter_sustain', 'filter_release')),
    ('aenv', ('amp_attack', 'amp_decay', 'amp_sustain', 'amp_release', 'amp_vel_sens')),
    ('lfo', ('lfo_waveform', 'lfo_freq', 'freq_mod_amount', 'freq_mod_osc', 'filter_mod_amount', 'amp_mod_amount')),
    ('voice', ('keyboard_mode', 'portamento_time', 'portamento_mode', 'distortion_crunch')),
)
ORDER = tuple(n for _g, names in GROUPS for n in names)
assert set(ORDER) == set(SPECS) and len(ORDER) == len(SPECS)

# CC liberi nello standard MIDI e mai usati da MatSynth per le parti (CC1/7/64/120+ restano ai loro compiti)
CC_POOL = tuple(range(14, 32)) + tuple(range(70, 80)) + (80, 81, 82, 83, 85, 86, 87, 88)


def to_cc(name, raw):
    """Valore di amsynth (come nel file dei preset) -> CC 0..127."""
    _kind, lo, hi, _d = SPECS[name]
    raw = min(max(float(raw), lo), hi)
    return int(round((raw - lo) / (hi - lo) * 127))


def to_raw(name, cc):
    """CC 0..127 -> valore di amsynth, quantizzato come fa amsynth (i parametri a scelta sono interi)."""
    kind, lo, hi, _d = SPECS[name]
    raw = lo + cc / 127.0 * (hi - lo)
    return round(raw) if kind != 'knob' or name == 'osc2_pitch' else raw


CONTROLS = {n: (CC_POOL[i], to_cc(n, SPECS[n][3])) for i, n in enumerate(ORDER)}
assert len(ORDER) <= len(CC_POOL)


def options(name):
    """Numero di posti di un comando a scelta (o interruttore), None per una manopola."""
    kind, lo, hi, _d = SPECS[name]
    return int(hi - lo + 1) if kind != 'knob' else None


def position_cc(name, index):
    """CC che sceglie l'opzione `index` (0..n-1) di un comando a scelta."""
    n = options(name)
    return int(round(index * 127.0 / (n - 1)))


def position_of(name, cc):
    """Opzione (0..n-1) scelta da un CC."""
    n = options(name)
    return int(round(cc / 127.0 * (n - 1)))


# nome -> {nome del comando: valore} + id/nome; si riempiono con set_factory()
INIT = {'id': 'init', 'name': 'Init', 'values': None}
PRESETS = []


def defaults():
    return {k: v[1] for k, v in CONTROLS.items()}


def set_factory(presets):
    """Sostituisce i preset di fabbrica con quelli letti dal banco (lista di {id, name, values}); senza, resta Init."""
    PRESETS[:] = [dict(INIT, values=defaults())] + [p for p in presets if p.get('id') != 'init']


set_factory([])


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
    """(CC, valore) da mandare ad amsynth."""
    return CONTROLS[name][0], value


def all_messages(values):
    return [message(k, values[k]) for k in ORDER]


def controllers_file():
    """Contenuto del file `controllers` di amsynth: una riga per CC 0..127 col nome del parametro, "null" se libero.
    CC7 resta il volume (come amsynth); gli altri sono quelli di CONTROLS."""
    lines = ['null'] * 128
    lines[7] = 'master_vol'
    for name, (cc, _d) in CONTROLS.items():
        lines[cc] = name
    return '\n'.join(lines) + '\n'


def preset(pid):
    for p in PRESETS:
        if p['id'] == pid:
            return p
    return None


def current_preset(values):
    """id del preset che coincide coi valori, o None se sono stati modificati."""
    snap = {k: values.get(k) for k in ORDER}
    for p in PRESETS:
        if p['values'] == snap:
            return p['id']
    return None
