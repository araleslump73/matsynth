"""Regolazioni dello strumento organo (setBfree 0.8.13): catalogo, valori, file di configurazione. Solo funzioni pure.

Due famiglie di parametri:
- "dal vivo": setBfree li accetta come Control Change. MatSynth assegna loro i CC 21-23 e 102-117 sul canale del
  manuale superiore (righe `midi.controller.upper.<cc>=<funzione>` del file di configurazione) e li manda quando
  cambiano. Il valore segue la griglia del CC (128 passi, formule di setBfree in whirl.c e overdrive.c): la UI riceve
  la griglia. I parametri dell'overdrive vanno SOLO come CC: nel file di setBfree 0.8.13 hanno un altro significato
  (overdrive.inputgain/outputgain sono il guadagno nudo, non la posizione 0..1 che dichiara `setBfree -H`;
  xov.ctl_sagtobias imposta il recupero del sag, non la sua intensita').
- "al riavvio": setBfree li legge solo all'avvio dal file `default.cfg` della sua cartella di configurazione,
  che MatSynth riscrive a ogni modifica. Valgono dopo un riavvio dell'organo.
Le assegnazioni dei CC stanno anch'esse nel file: finche' setBfree non e' ripartito con il file di MatSynth
anche i parametri dal vivo restano fermi (`map_ready` falso).

Stato = {chiave: valore}. Le chiavi sono le proprieta' di setBfree, piu' `osc.wave` (forma d'onda delle ruote,
che diventa le righe `osc.harmonic.<n>`). Esclusi di proposito: tabelle per singola ruota fonica
(osc.eqv.*, osc.taper.*, osc.crosstalk.k*, osc.harmonic.w*), proprieta' solo per il plugin LV2 (whirl.*.width),
il filtro a pettine della tromba (non compilato in 0.8.13), xov.ctl_biased_fb/fb2 (li governa il "Carattere"
dell'overdrive), reverb.wet/dry (li governa il comando Riverbero), percussion bus e canali/porte MIDI e JACK.
"""

import json
import math

# ── Griglie dei CC (setBfree: valore = f(cc), cc 0..127) ─────────────────
_CODECS = {
    'acc_horn': lambda c: 0.01 + c / 80.0,                    # whirl.c setHornAcceleration
    'acc_drum': lambda c: 0.01 + c / 14.0,                    # whirl.c setDrumAcceleration
    'unit': lambda c: c / 127.0,
    'od_in': lambda c: 0.001 + 9.999 * c / 127.0,              # overdrive.c setInputGain
    'od_out': lambda c: 0.1 + 9.9 * c / 127.0,                 # overdrive.c setOutputGain
    'ftype': lambda c: c // 15,                               # tipo di filtro 0..8
    'fhz': lambda c: 250.0 + 7750.0 * (c * c) / 16129.0,
    'fq': lambda c: 0.01 + 5.99 * c / 127.0,
    'fgain': lambda c: -48.0 + 96.0 * c / 127.0,
}


def _grid(codec):
    f = _CODECS[codec]
    if codec == 'ftype':
        return [float(t) for t in range(9)]
    return [round(f(c), 6) for c in range(128)]


def _p(key, section, group, default, lo=None, hi=None, step=None, unit='', scale='lin', cc=None, codec=None,
       choices=None, kind='num'):
    return {'key': key, 'section': section, 'group': group, 'default': default, 'min': lo, 'max': hi, 'step': step,
            'unit': unit, 'scale': scale, 'cc': cc, 'codec': codec, 'choices': choices, 'kind': kind}


FILTER_TYPES = list(range(9))         # 0 LPF 1 HPF 2 BP0 3 BP1 4 notch 5 all-pass 6 peaking 7 low shelf 8 high shelf
WAVES = {                              # osc.harmonic.<n> (pacchetto: osc-*.cfg); 'sine' = ruote foniche, nessuna riga
    'sine': {},
    'triangle': {1: 1.0, 3: 1 / 9, 5: 1 / 25, 7: 1 / 49, 9: 1 / 81, 11: 1 / 121},
    'square': {1: 1.0, 3: 1 / 3, 5: 1 / 5, 7: 1 / 7, 9: 1 / 9, 11: 1 / 11},
    'saw': {n: 1.0 / n for n in range(1, 12)},
    'xwave': {1: 1.0, 2: -0.5, 4: 0.25, 6: 1 / 6, 8: 0.0125, 10: 0.01},
}

PARAMS = [
    # Leslie: velocita' (al riavvio), rampe e freno (dal vivo), suono di tromba (dal vivo) e tamburo, mobile e microfoni
    _p('whirl.horn.slowrpm', 'leslie', 'speed', 40.32, 5, 200, 0.5, 'rpm'),
    _p('whirl.horn.fastrpm', 'leslie', 'speed', 423.36, 100, 900, 2.5, 'rpm'),
    _p('whirl.drum.slowrpm', 'leslie', 'speed', 36.0, 5, 100, 0.5, 'rpm'),
    _p('whirl.drum.fastrpm', 'leslie', 'speed', 357.3, 60, 600, 2.5, 'rpm'),
    _p('whirl.horn.acceleration', 'leslie', 'ramps', 0.161, unit='s', cc=102, codec='acc_horn'),
    _p('whirl.horn.deceleration', 'leslie', 'ramps', 0.321, unit='s', cc=103, codec='acc_horn'),
    _p('whirl.drum.acceleration', 'leslie', 'ramps', 4.127, unit='s', cc=104, codec='acc_drum'),
    _p('whirl.drum.deceleration', 'leslie', 'ramps', 1.371, unit='s', cc=105, codec='acc_drum'),
    _p('whirl.horn.brakepos', 'leslie', 'brake', 0.0, unit='turn', cc=106, codec='unit'),
    _p('whirl.drum.brakepos', 'leslie', 'brake', 0.0, unit='turn', cc=107, codec='unit'),
    _p('whirl.horn.filter.a.type', 'leslie', 'horn_tone', 0, unit='ftype', cc=108, codec='ftype', kind='choice',
       choices=FILTER_TYPES),
    _p('whirl.horn.filter.a.hz', 'leslie', 'horn_tone', 4500.0, unit='hz', scale='log', cc=109, codec='fhz'),
    _p('whirl.horn.filter.a.q', 'leslie', 'horn_tone', 2.7456, cc=110, codec='fq'),
    _p('whirl.horn.filter.a.gain', 'leslie', 'horn_tone', -30.0, unit='db', cc=111, codec='fgain'),
    _p('whirl.horn.filter.b.type', 'leslie', 'horn_tone', 7, unit='ftype', cc=112, codec='ftype', kind='choice',
       choices=FILTER_TYPES),
    _p('whirl.horn.filter.b.hz', 'leslie', 'horn_tone', 300.0, unit='hz', scale='log', cc=113, codec='fhz'),
    _p('whirl.horn.filter.b.q', 'leslie', 'horn_tone', 1.0, cc=114, codec='fq'),
    _p('whirl.horn.filter.b.gain', 'leslie', 'horn_tone', -30.0, unit='db', cc=115, codec='fgain'),
    _p('whirl.drum.filter.type', 'leslie', 'drum_tone', 8, unit='ftype', kind='choice', choices=FILTER_TYPES),
    _p('whirl.drum.filter.hz', 'leslie', 'drum_tone', 811.9695, 20, 8000, 1, 'hz', 'log'),
    _p('whirl.drum.filter.q', 'leslie', 'drum_tone', 1.6016, 0.1, 6.0, 0.05),
    _p('whirl.drum.filter.gain', 'leslie', 'drum_tone', -38.9291, -48, 48, 0.5, 'db'),
    _p('whirl.horn.radius', 'leslie', 'cabinet', 19.2, 9, 50, 0.5, 'cm'),
    _p('whirl.drum.radius', 'leslie', 'cabinet', 22.0, 9, 50, 0.5, 'cm'),
    _p('whirl.mic.distance', 'leslie', 'cabinet', 42.0, 9, 100, 1, 'cm'),
    _p('whirl.horn.mic.angle', 'leslie', 'cabinet', 180.0, 0, 180, 5, 'deg'),
    _p('whirl.horn.offset.x', 'leslie', 'cabinet', 0.0, -20, 20, 1, 'cm'),
    _p('whirl.horn.offset.z', 'leslie', 'cabinet', 0.0, -20, 20, 1, 'cm'),
    _p('whirl.horn.level', 'leslie', 'cabinet', 0.7, 0, 1, 0.01, 'gain'),
    _p('whirl.horn.leak', 'leslie', 'cabinet', 0.15, 0, 1, 0.01, 'gain'),
    _p('whirl.bypass', 'leslie', 'cabinet', 0, 0, 1, 1, kind='switch'),
    # Timbro: forma d'onda, curva di tono (EQ delle ruote), crosstalk, click dei tasti
    _p('osc.wave', 'tone', 'wave', 'sine', kind='choice', choices=list(WAVES)),
    _p('osc.eq.macro', 'tone', 'eq', 'chspline', kind='choice', choices=['chspline', 'peak24', 'peak46']),
    _p('osc.eq.p1y', 'tone', 'eq', 1.0, 0, 2, 0.05),
    _p('osc.eq.r1y', 'tone', 'eq', 0.0, -4, 4, 0.1),
    _p('osc.eq.p4y', 'tone', 'eq', 1.0, 0, 2, 0.05),
    _p('osc.eq.r4y', 'tone', 'eq', 0.0, -4, 4, 0.1),
    _p('osc.compartment-crosstalk', 'tone', 'crosstalk', 0.01, 0, 0.5, 0.001, 'gain'),
    _p('osc.transformer-crosstalk', 'tone', 'crosstalk', 0.0, 0, 0.5, 0.001, 'gain'),
    _p('osc.terminalstrip-crosstalk', 'tone', 'crosstalk', 0.01, 0, 0.5, 0.001, 'gain'),
    _p('osc.wiring-crosstalk', 'tone', 'crosstalk', 0.01, 0, 0.5, 0.001, 'gain'),
    _p('osc.attack.click.level', 'tone', 'click', 0.5, 0, 1, 0.02, 'pct'),
    _p('osc.release.click.level', 'tone', 'click', 0.25, 0, 1, 0.02, 'pct'),
    _p('osc.attack.click.minlength', 'tone', 'click', 0.125, 0, 1, 0.025, 'pct'),
    _p('osc.attack.click.maxlength', 'tone', 'click', 0.625, 0, 1, 0.025, 'pct'),
    _p('osc.attack.model', 'tone', 'click', 'click', kind='choice', choices=['click', 'cosine', 'linear', 'shelf']),
    _p('osc.release.model', 'tone', 'click', 'linear', kind='choice', choices=['click', 'cosine', 'linear', 'shelf']),
    # Percussione
    _p('osc.perc.fast', 'perc', 'perc', 1.0, 0.1, 10, 0.1, 's'),
    _p('osc.perc.slow', 'perc', 'perc', 4.0, 0.1, 10, 0.1, 's'),
    _p('osc.perc.normal', 'perc', 'perc', 1.0, 0, 1, 0.01, 'gain'),
    _p('osc.perc.soft', 'perc', 'perc', 0.5012, 0, 0.89, 0.01, 'gain'),
    _p('osc.perc.gain', 'perc', 'perc', 11.0, 0, 22, 0.5),
    # Vibrato e chorus
    _p('scanner.hz', 'vibrato', 'scanner', 7.25, 4, 22, 0.25, 'hz'),
    _p('scanner.modulation.v1', 'vibrato', 'scanner', 3.0, 0, 12, 0.5),
    _p('scanner.modulation.v2', 'vibrato', 'scanner', 6.0, 0, 12, 0.5),
    _p('scanner.modulation.v3', 'vibrato', 'scanner', 9.0, 0, 12, 0.5),
    # Preamplificatore e overdrive
    # Iniziali = quelli compilati in setBfree (overdrive.c): guadagni 3.5675 e 0.8795, bias 0.5347 = 0.7 * u^2 con
    # u = 0.874 (CC 111), controreazione 0.6214, sag 0.0094 = 0.05 * u con u = 0.188.
    _p('overdrive.inputgain', 'drive', 'drive', 3.5675, unit='gain', cc=21, codec='od_in'),
    _p('overdrive.outputgain', 'drive', 'drive', 0.8795, unit='gain', cc=22, codec='od_out'),
    _p('xov.ctl_biased', 'drive', 'drive', 0.874016, unit='pct', cc=116, codec='unit'),
    _p('xov.ctl_biased_gfb', 'drive', 'drive', 0.6214, unit='pct', cc=117, codec='unit'),
    _p('xov.ctl_sagtobias', 'drive', 'drive', 0.188, unit='pct', cc=23, codec='unit'),
    # Riverbero (la quantita' e' il comando Riverbero del pannello)
    _p('reverb.inputgain', 'reverb', 'reverb', 0.1, 0.01, 0.5, 0.005, 'gain'),
    _p('reverb.outputgain', 'reverb', 'reverb', 1.0, 0.1, 2.0, 0.01, 'gain'),
    # Accordatura
    _p('osc.tuning', 'tuning', 'tuning', 440.0, 400, 480, 0.5, 'hz'),
    _p('osc.temperament', 'tuning', 'tuning', 'gear60', kind='choice', choices=['gear60', 'gear50', 'equal']),
    _p('midi.transpose', 'tuning', 'transpose', 0, -24, 24, 1, 'st'),
    _p('midi.upper.transpose', 'tuning', 'transpose', 0, -24, 24, 1, 'st'),
    _p('midi.lower.transpose', 'tuning', 'transpose', 0, -24, 24, 1, 'st'),
    _p('midi.pedals.transpose', 'tuning', 'transpose', 0, -24, 24, 1, 'st'),
]
BY_KEY = {p['key']: p for p in PARAMS}
SECTIONS = ('leslie', 'tone', 'perc', 'vibrato', 'drive', 'reverb', 'tuning')
for _p_ in PARAMS:
    if _p_['codec']:
        _g = _grid(_p_['codec'])
        _p_['grid'] = _g
        _p_['min'], _p_['max'] = _g[0], _g[-1]
LIVE = [p for p in PARAMS if p['cc'] is not None]
MAP_VERSION = 2                       # cambia se cambiano le assegnazioni dei CC qui sopra (2: overdrive su CC 21-23)


# Versione dei valori salvati (`organ_setup_version` in last_state.json). Prima della 2 guadagni e sag dell'overdrive
# erano parametri del file con un altro significato: quei valori non valgono piu' e tornano agli iniziali.
VERSION = 2
_DROPPED_BEFORE_2 = ('overdrive.inputgain', 'overdrive.outputgain', 'xov.ctl_sagtobias')


def migrate(saved, version):
    if not isinstance(saved, dict) or version == VERSION:
        return saved
    return {k: v for k, v in saved.items() if k not in _DROPPED_BEFORE_2}


def grid_value(key, cc):
    """Valore del parametro dal vivo per quel CC."""
    return BY_KEY[key]['grid'][cc]

# Scorciatoie: insiemi di valori con un nome (i testi sono nella UI). Dove serve il valore e' adattato alla griglia.
PRESETS = {
    'ramps': {
        'classic': {'whirl.horn.acceleration': 0.161, 'whirl.horn.deceleration': 0.321,
                    'whirl.drum.acceleration': 4.127, 'whirl.drum.deceleration': 1.371},
        'lazy': {'whirl.horn.acceleration': 0.5, 'whirl.horn.deceleration': 0.9,
                 'whirl.drum.acceleration': 7.0, 'whirl.drum.deceleration': 3.5},
        'snappy': {'whirl.horn.acceleration': 0.1, 'whirl.horn.deceleration': 0.2,
                   'whirl.drum.acceleration': 1.8, 'whirl.drum.deceleration': 0.8},
    },
    'horn_tone': {                     # whirl-mellow.cfg e whirl-sharp.cfg del pacchetto (-60 dB -> -48, il minimo del CC)
        'mellow': {'whirl.horn.filter.a.type': 0, 'whirl.horn.filter.a.hz': 4500.0, 'whirl.horn.filter.a.q': 2.7456,
                   'whirl.horn.filter.a.gain': -30.0, 'whirl.horn.filter.b.type': 7, 'whirl.horn.filter.b.hz': 300.0,
                   'whirl.horn.filter.b.q': 1.0, 'whirl.horn.filter.b.gain': -30.0},
        'sharp': {'whirl.horn.filter.a.type': 0, 'whirl.horn.filter.a.hz': 3900.0, 'whirl.horn.filter.a.q': 1.4,
                  'whirl.horn.filter.a.gain': 0.0, 'whirl.horn.filter.b.type': 7, 'whirl.horn.filter.b.hz': 300.0,
                  'whirl.horn.filter.b.q': 2.0, 'whirl.horn.filter.b.gain': -48.0},
    },
    'eq': {                            # osc-*.cfg del pacchetto
        'flat': {'osc.eq.macro': 'chspline', 'osc.eq.p1y': 1.0, 'osc.eq.r1y': 0.0, 'osc.eq.p4y': 1.0, 'osc.eq.r4y': 0.0},
        'bassy': {'osc.eq.macro': 'chspline', 'osc.eq.p1y': 0.9, 'osc.eq.r1y': 1.0, 'osc.eq.p4y': 0.3, 'osc.eq.r4y': 0.0},
        'middy': {'osc.eq.macro': 'chspline', 'osc.eq.p1y': 0.5, 'osc.eq.r1y': 2.0, 'osc.eq.p4y': 0.5, 'osc.eq.r4y': -2.0},
        'scoop': {'osc.eq.macro': 'chspline', 'osc.eq.p1y': 1.0, 'osc.eq.r1y': -2.0, 'osc.eq.p4y': 1.0, 'osc.eq.r4y': 2.0},
        'trebly': {'osc.eq.macro': 'chspline', 'osc.eq.p1y': 0.2, 'osc.eq.r1y': 0.0, 'osc.eq.p4y': 1.5, 'osc.eq.r4y': 0.0},
    },
    'crosstalk': {
        'clean': {'osc.compartment-crosstalk': 0.0, 'osc.transformer-crosstalk': 0.0,
                  'osc.terminalstrip-crosstalk': 0.0, 'osc.wiring-crosstalk': 0.0},
        'standard': {'osc.compartment-crosstalk': 0.01, 'osc.transformer-crosstalk': 0.0,
                     'osc.terminalstrip-crosstalk': 0.01, 'osc.wiring-crosstalk': 0.01},
        'worn': {'osc.compartment-crosstalk': 0.05, 'osc.transformer-crosstalk': 0.02,
                 'osc.terminalstrip-crosstalk': 0.05, 'osc.wiring-crosstalk': 0.05},
    },
    # Il livello e' la forza del click solo nel setBfree di MatSynth (matsynth-volume.patch, scaleClick: 0 = niente,
    # 1 = l'originale) e solo col modello 'click'. In quello del pacchetto Debian l'attacco e' un gradino pieno anche
    # a livello 0: per questo "none" passa al modello morbido, che va bene con tutti e due.
    'click': {
        'none': {'osc.attack.model': 'cosine', 'osc.release.model': 'linear',
                 'osc.attack.click.level': 0.0, 'osc.release.click.level': 0.0},
        'light': {'osc.attack.model': 'click', 'osc.release.model': 'linear',
                  'osc.attack.click.level': 0.16, 'osc.release.click.level': 0.0},
        'standard': {'osc.attack.model': 'click', 'osc.release.model': 'linear',
                     'osc.attack.click.level': 0.5, 'osc.release.click.level': 0.25},
        'strong': {'osc.attack.model': 'click', 'osc.release.model': 'linear',
                   'osc.attack.click.level': 0.9, 'osc.release.click.level': 0.6},
    },
}


def to_cc(key, value):
    """Valore -> CC (il passo della griglia piu' vicino)."""
    grid = BY_KEY[key]['grid']
    return min(range(len(grid)), key=lambda i: abs(grid[i] - value)) * (15 if BY_KEY[key]['codec'] == 'ftype' else 1)


def _snap(p, value):
    """Valore valido per il parametro (adattato a passo o griglia) oppure None."""
    if p['kind'] == 'choice':
        return value if value in p['choices'] and not isinstance(value, bool) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    if _same(value, p['default']):
        return p['default']                   # l'iniziale resta esatto anche fuori passo o griglia
    if value < p['min'] - 1e-9 or value > p['max'] + 1e-9:
        return None
    if p.get('grid'):
        grid = p['grid']
        i = min(range(len(grid)), key=lambda j: abs(grid[j] - value))
        d = min(range(len(grid)), key=lambda j: abs(grid[j] - p['default']))
        return p['default'] if i == d else grid[i]
    if p['kind'] == 'switch' or isinstance(p['default'], int):
        return int(round(value))
    if p['unit'] == 'gain':                   # la UI li muove in dB: 4 cifre significative invece del passo
        return float('%.4g' % value)
    steps = round((value - p['min']) / p['step'])
    return round(min(p['max'], p['min'] + steps * p['step']), 6)


def defaults():
    return {p['key']: p['default'] for p in PARAMS}


def normalize(saved):
    """Stato completo: i valori validi di `saved` (adattati), gli iniziali per il resto."""
    out = defaults()
    if isinstance(saved, dict):
        for k, v in saved.items():
            if k in BY_KEY:
                s = _snap(BY_KEY[k], v)
                if s is not None:
                    out[k] = s
    return out


def check(changes):
    """-> ({chiave: valore adattato}, None) oppure (None, motivo)."""
    if not isinstance(changes, dict) or not changes:
        return None, 'changes: oggetto {parametro: valore} atteso'
    out = {}
    for k, v in changes.items():
        p = BY_KEY.get(k)
        s = _snap(p, v) if p else None
        if s is None:
            return None, f'parametro o valore non valido: {k}'
        out[k] = s
    return out, None


def is_live(key):
    return BY_KEY[key]['cc'] is not None


def live_messages(values, only_changed_from_default=False):
    """[(cc, valore)] sul canale del manuale superiore per i parametri dal vivo."""
    out = []
    for p in LIVE:
        v = values[p['key']]
        if only_changed_from_default and _same(v, p['default']):
            continue
        out.append((p['cc'], to_cc(p['key'], v)))
    return out


def _same(a, b):
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    return abs(a - b) < 1e-6


def _fmt(v):
    if isinstance(v, str):
        return v
    if isinstance(v, int):
        return str(v)
    return repr(round(float(v), 6))


def restart_values(values):
    """Solo i parametri letti all'avvio."""
    return {p['key']: values[p['key']] for p in PARAMS if p['cc'] is None}


def config_text(values):
    """Contenuto di default.cfg: riga di riconoscimento, assegnazioni dei CC, parametri diversi dall'iniziale."""
    head = {'matsynth': MAP_VERSION, 'values': restart_values(values)}
    lines = ['# Scritto da MatSynth (organ_setup.py): le modifiche fatte a mano si perdono.',
             '# matsynth: ' + json.dumps(head, sort_keys=True, separators=(',', ':')),
             '# Comandi dal vivo: CC sul canale del manuale superiore']
    lines += ['midi.controller.upper.%d=%s' % (p['cc'], p['key']) for p in LIVE]
    for p in PARAMS:
        k, v = p['key'], values[p['key']]
        if p['cc'] is not None or _same(v, p['default']):
            continue
        if k == 'osc.wave':
            lines += ['osc.harmonic.%d=%s' % (n, _fmt(a)) for n, a in sorted(WAVES[v].items())]
        else:
            lines.append('%s=%s' % (k, _fmt(v)))
    return '\n'.join(lines) + '\n'


def parse_running(text):
    """Contenuto del default.cfg letto all'avvio di setBfree -> (valori al riavvio, assegnazioni pronte).
    Senza file o con un file non di MatSynth: (None, False)."""
    if not isinstance(text, str):
        return None, False
    for line in text.splitlines():
        if line.startswith('# matsynth: '):
            try:
                head = json.loads(line[len('# matsynth: '):])
            except ValueError:
                return None, False
            vals = head.get('values') if isinstance(head, dict) else None
            return restart_values(normalize(vals)), head.get('matsynth') == MAP_VERSION
    return None, False


def pending(values, running):
    """Parametri al riavvio cambiati rispetto a quelli con cui gira setBfree (`running` None = ignoti: i diversi
    dall'iniziale)."""
    base = running if isinstance(running, dict) else restart_values(defaults())
    return sorted(k for k, v in restart_values(values).items() if not _same(v, base.get(k, BY_KEY[k]['default'])))


def catalog():
    """Descrizione dei parametri per la UI (senza le funzioni)."""
    out = []
    for p in PARAMS:
        d = {k: p[k] for k in ('key', 'section', 'group', 'default', 'min', 'max', 'step', 'unit', 'scale', 'kind',
                                'choices')}
        d['live'] = p['cc'] is not None
        if p.get('grid'):
            d['grid'] = p['grid']
        out.append(d)
    return out


def preset_changes(group, name):
    """Valori della scorciatoia, adattati -> dict oppure None."""
    ch = PRESETS.get(group, {}).get(name)
    if ch is None:
        return None
    return {k: _snap(BY_KEY[k], v) for k, v in ch.items()}


def section_defaults(section):
    return {p['key']: p['default'] for p in PARAMS if section is None or p['section'] == section}
