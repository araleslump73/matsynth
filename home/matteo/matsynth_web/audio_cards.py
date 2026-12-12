"""Schede audio ALSA per nome (funzioni pure, testabili senza hardware).

Con piu' dispositivi USB (per esempio Fantom per il MIDI e XR18 per l'audio,
attraverso un hub) il NUMERO della scheda dipende dall'ordine in cui si
accendono: per questo la scheda si salva per nome, `plughw:CARD=<id>`, dove
<id> e' quello di /proc/asound/cardN/id (la prima parola dopo "card N:" in
`aplay -l`). I vecchi valori numerici (`plughw:0`) restano validi e vengono
mostrati con il nome della scheda che hanno oggi a quel numero.
"""

import re

_CARD_LINE = re.compile(r'^card (\d+): (\S+) \[([^\]]*)\]')
_NUMERIC = re.compile(r'^(?:plug)?hw:(\d+)(?:,\d+)?$')


def parse_aplay(text):
    """Righe `card N: ID [Nome], device ...` di `aplay -l` -> [{index, id, name}], una per scheda."""
    cards, seen = [], set()
    for line in text.splitlines():
        m = _CARD_LINE.match(line)
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            cards.append({'index': int(m.group(1)), 'id': m.group(2), 'name': m.group(3).strip()})
    return cards


def device_id(card):
    """Valore da salvare in `audio_device` per una scheda."""
    return 'plughw:CARD=' + card['id']


def playback_channels(stream_text):
    """Massimo numero di canali in uscita da /proc/asound/cardN/stream0 (schede USB); 0 se non si legge.
    Esempio: Fantom 2 (o 4), XR18 18."""
    best, playback = 0, False
    for line in (stream_text or '').splitlines():
        s = line.strip()
        if s.startswith('Playback:'):
            playback = True
        elif s.startswith('Capture:'):
            playback = False
        elif playback and s.startswith('Channels:'):
            try:
                best = max(best, int(s.split(':', 1)[1]))
            except ValueError:
                pass
    return best


# JACK e synth Mug-73 (letti da startfluid.sh, vedi l'intestazione della sezione 7 dello script).
ENGINE_DEFAULTS = {'mug73': False, 'organ': False, 'epiano': False, 'solina': False, 'dx7': False, 'cguitar': False, 'audio_rate': 48000, 'jack_period': 128, 'jack_periods': 3, 'mug73_outputs': '1,2',
                   'mug73_level_db': 0}
RATES = (44100, 48000)
PERIODS = (64, 128, 256, 512, 1024)
NPERIODS = (2, 3, 4)
_OUTPUTS = re.compile(r'^(\d{1,2}),(\d{1,2})$')


def engine_view(state):
    """Valori correnti (quelli che startfluid.sh userebbe: un valore non valido vale il predefinito)."""
    state = state if isinstance(state, dict) else {}
    out = dict(ENGINE_DEFAULTS)
    out['mug73'] = state.get('mug73') is True
    out['organ'] = state.get('organ') is True
    out['epiano'] = state.get('epiano') is True
    out['solina'] = state.get('solina') is True
    out['dx7'] = state.get('dx7') is True
    out['cguitar'] = state.get('cguitar') is True
    for k, allowed in (('audio_rate', RATES), ('jack_period', PERIODS), ('jack_periods', NPERIODS)):
        v = state.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and v in allowed:
            out[k] = v
    if _valid_outputs(state.get('mug73_outputs')):
        out['mug73_outputs'] = state['mug73_outputs']
    lv = state.get('mug73_level_db')
    # livello di Mug-73 rispetto a FluidSynth (dB): si cambia con POST /api/mug73/level, senza riavvio
    out['mug73_level_db'] = lv if isinstance(lv, (int, float)) and not isinstance(lv, bool) and -12 <= lv <= 12 else 0
    return out


def _valid_outputs(v):
    m = _OUTPUTS.match(v) if isinstance(v, str) else None
    return bool(m) and 1 <= int(m.group(1)) <= 63 and int(m.group(2)) == int(m.group(1)) + 1


def engine_update(data):
    """Campi del motore audio presenti in `data` -> (da salvare, None) oppure (None, (campo, messaggio))."""
    data = data if isinstance(data, dict) else {}
    out = {}
    for k in ('mug73', 'organ', 'epiano', 'solina', 'dx7', 'cguitar'):
        if k in data:
            if not isinstance(data[k], bool):
                return None, (k, 'atteso true o false')
            out[k] = data[k]
    for k, allowed in (('audio_rate', RATES), ('jack_period', PERIODS), ('jack_periods', NPERIODS)):
        if k in data:
            v = data[k]
            if isinstance(v, bool) or not isinstance(v, int) or v not in allowed:
                return None, (k, 'valori ammessi: ' + ', '.join(str(a) for a in allowed))
            out[k] = v
    if 'mug73_outputs' in data:
        if not _valid_outputs(data['mug73_outputs']):
            return None, ('mug73_outputs', 'coppia di uscite consecutive, per esempio "3,4"')
        out['mug73_outputs'] = data['mug73_outputs']
    return out, None


def by_name(device, cards):
    """`plughw:N` / `hw:N` -> `plughw:CARD=<id>` della scheda che oggi ha quel numero; altri valori
    (gia' per nome, o numero senza scheda) restano come sono, con `hw:` normalizzato in `plughw:`."""
    device = (device or '').strip()
    if device.startswith('hw:'):
        device = 'plug' + device
    m = _NUMERIC.match(device)
    if m:
        for c in cards:
            if c['index'] == int(m.group(1)):
                return device_id(c)
    return device
