"""Elenco dei suoni di Mug-73 per la vista Suona (stessa numerazione di mug73d, crates/headless/src/library.rs).

- Bank Select MSB 0 = preset di fabbrica (/home/matteo/mug73/mug73-presets.json): indice = LSB*128 + programma.
  Il file di fabbrica cresce solo in fondo: i numeri non si spostano.
- MSB 1 = i tuoi preset (mug73-user.json), a posizioni fisse: uno cancellato resta una posizione vuota
  (null nel file), cosi' scene e progetti salvati ritrovano sempre il loro suono.

Il suono di una parte esterna e' {bank_msb, bank_lsb, program, name}: il router lo manda come CC0, CC32,
Program Change e mug73d carica il preset.
"""

import json

FACTORY_FILE = '/home/matteo/mug73/mug73-presets.json'
USER_FILE = '/home/matteo/mug73/mug73-user.json'
FACTORY_BANK, USER_BANK = 0, 1


def _slots(doc):
    """`presets` di un file -> una voce per posizione (None = vuota), come library::parse."""
    lst = doc.get('presets') if isinstance(doc, dict) else None
    if not isinstance(lst, list):
        raise ValueError('nessun elenco "presets"')
    return [e if isinstance(e, dict) and isinstance(e.get('values'), dict) else None for e in lst]


def read_slots(path):
    """Posizioni di un file; file assente = nessun preset."""
    try:
        with open(path, encoding='utf-8') as f:
            return _slots(json.load(f))
    except FileNotFoundError:
        return []


def sound_of(bank, index, entry):
    """Voce dell'elenco: i campi `sound` di una parte esterna piu' nome e categoria."""
    return {'bank_msb': bank, 'bank_lsb': index // 128, 'program': index % 128,
            'name': str(entry.get('name') or '')[:64], 'category': str(entry.get('category') or '')}


def sound_list(factory_slots, user_slots):
    """[voci] di fabbrica poi tue, senza le posizioni vuote. Le categorie dei tuoi preset si prefissano
    con "I miei" cosi' non si mescolano a quelle di fabbrica."""
    out = [sound_of(FACTORY_BANK, i, e) for i, e in enumerate(factory_slots) if e]
    for i, e in enumerate(user_slots):
        if e:
            s = sound_of(USER_BANK, i, e)
            s['category'] = 'I miei' + ('/' + s['category'] if s['category'] else '')
            out.append(s)
    return out


def find(slots_by_bank, bank_msb, bank_lsb, program):
    """Voce del preset a quel numero, None se la posizione e' vuota."""
    slots = slots_by_bank.get(bank_msb, [])
    i = (bank_lsb or 0) * 128 + (program or 0)
    return slots[i] if 0 <= i < len(slots) else None
