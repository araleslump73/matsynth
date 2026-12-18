"""Legge un banco di preset di amsynth (amsynth_factory.bank) e lo traduce nei comandi di MatSynth.

Il banco non e' nel repo: lo porta build.sh (home/matteo/amsynth/). Formato di amsynth, a righe:
    amSynth
    <preset> <name> Nome
    <parameter> amp_attack 0.15
    ...
Dei parametri restano quelli di amsynth_params.CONTROLS; volume e riverbero del preset si ignorano (volume = parte,
riverbero = send di matfx), cosi' un preset cambia il carattere del suono e mai il livello o la coda.
"""

import re

import amsynth_params

BANK_PATH = '/home/matteo/amsynth/amsynth_factory.bank'
MAX_PRESETS = 128
MAX_BYTES = 1 << 20


def parse(text):
    """Testo del banco -> [(nome, {parametro di amsynth: float})], nell'ordine del file."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('<preset>'):
            m = re.match(r'<preset>\s+<name>\s*(.*)$', line)
            out.append((m.group(1).strip() if m and m.group(1).strip() else 'Preset %d' % (len(out) + 1), {}))
        elif line.startswith('<parameter>') and out:
            parts = line.split()
            if len(parts) == 3:
                try:
                    out[-1][1][parts[1]] = float(parts[2])
                except ValueError:
                    pass
    return out[:MAX_PRESETS]


def to_presets(parsed):
    """-> [{id: 'f<n>', name, values: {comando: CC}}]. Un parametro mancante prende quello iniziale."""
    items = []
    for i, (name, raw) in enumerate(parsed):
        values = amsynth_params.defaults()
        for k, v in raw.items():
            if k in amsynth_params.SPECS:
                values[k] = amsynth_params.to_cc(k, v)
        items.append({'id': 'f%d' % i, 'name': name[:32], 'values': values})
    return items


def read(path=BANK_PATH):
    """-> preset di fabbrica, [] se il banco manca o non e' leggibile (resta solo Init)."""
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return to_presets(parse(f.read(MAX_BYTES)))
    except OSError:
        return []
