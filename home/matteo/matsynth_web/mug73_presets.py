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
    con "I miei" cosi' non si mescolano a quelle di fabbrica (gruppo "I miei" nell'elenco di Suona)."""
    out = [sound_of(FACTORY_BANK, i, e) for i, e in enumerate(factory_slots) if e]
    for i, e in enumerate(user_slots):
        if e:
            s = sound_of(USER_BANK, i, e)
            c = s['category']
            # la pagina di Mug-73 mette i tuoi in "Miei preset": un solo gruppo "I miei", con la sottocategoria se c'e'
            if c in ('', 'Miei preset', 'My presets', 'I miei'):
                c = ''
            s['category'] = 'I miei' + ('/' + c if c else '')
            out.append(s)
    return out


def find(slots_by_bank, bank_msb, bank_lsb, program):
    """Voce del preset a quel numero, None se la posizione e' vuota."""
    slots = slots_by_bank.get(bank_msb, [])
    i = (bank_lsb or 0) * 128 + (program or 0)
    return slots[i] if 0 <= i < len(slots) else None


# ---- I tuoi preset (salvati dal pannello, pagina di Mug-73 in modalita' remota) ----
MAX_USER_SLOTS = 512


def clean_entry(e):
    """Voce di preset dal pannello -> voce da salvare, o None se non valida (stessi campi del file)."""
    if not isinstance(e, dict) or not isinstance(e.get('name'), str) or not e['name'].strip():
        return None
    vals = e.get('values')
    if not isinstance(vals, dict) or not vals:
        return None
    clean = {}
    for k, v in vals.items():
        if not isinstance(k, str) or len(k) > 32 or isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
            return None
        clean[k] = v
    out = {'name': e['name'].strip()[:60], 'category': str(e.get('category') or '')[:60], 'values': clean}
    w = e.get('wheel')
    if isinstance(w, (int, float)) and not isinstance(w, bool) and 0 <= w <= 1:
        out['wheel'] = w
    p = e.get('pattern')
    if isinstance(p, list) and len(p) <= 64 and all(isinstance(r, list) and len(r) <= 4 and
                                                    all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in r) for r in p):
        out['pattern'] = p
    return out


def merge_user_slots(old_slots, entries):
    """Nuovo elenco dal pannello (senza posizioni) -> posizioni fisse: un nome gia' presente resta nella sua
    posizione, uno nuovo va in fondo, uno sparito lascia la posizione vuota (None). Cosi' una scena che
    punta a un tuo preset non si ritrova con un suono diverso. -> (posizioni, errore)."""
    if not isinstance(entries, list):
        return None, 'atteso un elenco di preset'
    clean = []
    for e in entries:
        c = clean_entry(e)
        if c is None:
            return None, 'preset non valido: ' + str(e.get('name') if isinstance(e, dict) else e)[:60]
        clean.append(c)
    by_name = {}
    for c in clean:
        by_name[c['name']] = c                      # nome ripetuto: vale l'ultimo
    slots = [None if (s is None or s.get('name') not in by_name) else by_name.pop(s['name']) for s in old_slots]
    for c in clean:
        if c['name'] in by_name:
            slots.append(by_name.pop(c['name']))
    # le posizioni vuote restano anche in fondo: un nuovo preset non prende il numero di uno cancellato
    if len(slots) > MAX_USER_SLOTS:
        return None, f'troppi preset (massimo {MAX_USER_SLOTS})'
    return slots, None


def user_document(slots):
    return {'format': 'mug73-presets', 'version': 1, 'presets': slots}
