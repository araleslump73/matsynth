"""Cambi di suono come Program Change veri, per tutti gli strumenti (docs/contracts.md, "Corsia Suoni").

Un cambio di suono in una traccia e' sempre CC0 (banco MSB) + CC32 (banco LSB) + Program Change allo stesso beat.
- SoundFont, tastiere esterne, Mug-73: il PC va alla destinazione cosi' com'e' (Mug-73 lo capisce da se').
- Motori a preset (organo, piano elettrico, Solina, Mellotron, Amsynth, Classica, DX7): il router NON inoltra banco e PC; li
  passa ad app.py che applica il preset con i CC (o la voce SysEx del DX7) di sempre.

Numerazione dei motori a preset, stabile come quella di Mug-73:
- MSB 0 = di fabbrica, numero = posizione nell'elenco di fabbrica. REGOLA: gli elenchi di fabbrica crescono solo in
  coda (tests/test_sound_marks.py fissa l'ordine), se no i brani salvati cambiano suono.
- MSB 1 = i tuoi, numero = n di "u:<n>" (cresce sempre, mai riusato).
- numero = LSB*128 + PC.
DX7: banco = posizione del banco nell'elenco ordinato (fabbrica, VRC, altri), PC = voce 0..31.
Numero senza preset (cancellato, file mancante) -> None: il suono non cambia.
Solo funzioni pure: gli elenchi li passa chi chiama.
"""

import re

PRESET_ENGINES = ('organ', 'epiano', 'solina', 'mellotron', 'amsynth', 'cguitar', 'dx7')
FACTORY, USER = 0, 1
_USER_RE = re.compile(r'u:(\d+)')


def split(number):
    """numero 0..16383 -> (lsb, pc)."""
    return number // 128, number % 128


def join(lsb, pc):
    return (lsb or 0) * 128 + pc


def number(engine, pid, factory_ids):
    """Id del preset -> (msb, lsb, pc) o None. `factory_ids`: id di fabbrica nell'ordine dell'elenco."""
    if engine == 'dx7':
        return None                                  # il DX7 usa dx7_number
    if isinstance(pid, str):
        m = _USER_RE.fullmatch(pid)
        if m:
            n = int(m.group(1))
            return (USER,) + split(n) if n < 16384 else None
    try:
        i = list(factory_ids).index(pid)
    except ValueError:
        return None
    return (FACTORY,) + split(i)


def preset_id(engine, msb, lsb, pc, factory_ids):
    """(msb, lsb, pc) -> id del preset ("u:<n>" o di fabbrica) o None. Non controlla che il tuo esista."""
    n = join(lsb, pc)
    if (msb or 0) == USER:
        return 'u:%d' % n
    if (msb or 0) == FACTORY:
        ids = list(factory_ids)
        return ids[n] if n < len(ids) else None
    return None


def dx7_number(bank_ids, bank, voice):
    """(banco, voce) del DX7 -> (msb, lsb, pc) o None. Banco = posizione nell'elenco ordinato."""
    try:
        i = list(bank_ids).index(bank)
    except ValueError:
        return None
    if not isinstance(voice, int) or not 0 <= voice < 32:
        return None
    return (i // 128, i % 128, voice)


def dx7_target(bank_ids, msb, lsb, pc):
    """(msb, lsb, pc) -> {'bank', 'voice'} o None."""
    i = (msb or 0) * 128 + (lsb or 0)
    ids = list(bank_ids)
    if i >= len(ids) or not 0 <= pc < 32:
        return None
    return {'bank': ids[i], 'voice': pc}


def choices(engine, listing, factory_ids):
    """Elenco del pannello ({id, name, user?}) -> [{name, msb, lsb, pc, user}] per il selettore della corsia."""
    out = []
    for p in listing:
        num = number(engine, p.get('id'), factory_ids)
        if num is not None:
            out.append({'name': p.get('name') or p.get('id'), 'msb': num[0], 'lsb': num[1], 'pc': num[2],
                        'user': num[0] == USER})
    return out


def marks(events):
    """Eventi di una traccia [(beat, byte)] -> cambi di suono [{beat, msb, lsb, pc, index}] in ordine.
    Il banco e' l'ultimo CC0/CC32 visto PRIMA del PC (anche a beat precedenti, come per il MIDI); `index` e'
    l'indice del PC nella traccia."""
    msb = lsb = None
    out = []
    for i, (beat, data) in enumerate(events):
        if len(data) < 2:
            continue
        kind = data[0] & 0xF0
        if kind == 0xB0 and len(data) >= 3 and data[1] in (0, 32):
            if data[1] == 0:
                msb = data[2]
            else:
                lsb = data[2]
        elif kind == 0xC0:
            out.append({'beat': beat, 'msb': msb, 'lsb': lsb, 'pc': data[1], 'index': i})
    return out


def change_bytes(channel, msb, lsb, pc):
    """I tre messaggi di un cambio di suono, in byte grezzi."""
    ch = channel & 0x0F
    return [bytes((0xB0 | ch, 0, msb & 0x7F)), bytes((0xB0 | ch, 32, lsb & 0x7F)), bytes((0xC0 | ch, pc & 0x7F))]
