"""Quanto tiene il suono di ogni traccia, per il batterista (drum_follow.build, `ring`).

Per una parte del router: SoundFont caricato in FluidSynth -> inviluppo del preset
(sf2_env); Mug-73 -> inviluppo del preset (aA/aD/aS); altro (FANTOM, synth esterni)
-> None: il suono non si conosce e contano le dita.

`ring_for(part, ...)` da' (chiave, funzione altezza -> secondi | inf | None) oppure None.
La chiave cambia quando cambia il suono: serve alla cache dei contesti del batterista.
"""

import math
import os
import threading

import mug73_link
import mug73_presets
import sf2_env

_SLOTS = {}
_LOCK = threading.Lock()


def _mug73_slots():
    """{banco: posizioni} dei preset di Mug-73, riletti solo se i file cambiano."""
    out = {}
    for bank, path in ((mug73_presets.FACTORY_BANK, mug73_presets.FACTORY_FILE),
                       (mug73_presets.USER_BANK, mug73_presets.USER_FILE)):
        try:
            stamp = os.path.getmtime(path)
        except OSError:
            continue
        with _LOCK:
            hit = _SLOTS.get(path)
        if hit is None or hit[0] != stamp:
            try:
                hit = (stamp, mug73_presets.read_slots(path))
            except (OSError, ValueError):
                hit = (stamp, [])
            with _LOCK:
                _SLOTS[path] = hit
        out[bank] = hit[1]
    return out


def mug73_ring(values):
    """Secondi di tenuta dall'inviluppo d'ampiezza di Mug-73 (aS 0-10 sustain, aA/aD 0-1
    tempi della manopola), inf se il sustain resta sopra -RING_DB; None se mancano i valori.
    I tempi sono una stima: la manopola va da qualche millisecondo a una decina di secondi."""
    try:
        sustain = float(values['aS']) / 10.0
        attack, decay = float(values.get('aA') or 0.0), float(values['aD'])
    except (KeyError, TypeError, ValueError):
        return None
    if sustain >= 10 ** (-sf2_env.RING_DB / 20.0):
        return sf2_env.SUSTAINED
    knob = lambda x: 0.005 * 2000.0 ** min(1.0, max(0.0, x))  # noqa: E731
    return knob(attack) + knob(decay)


def ring_for(part, soundfont_path, on_ready=None):
    """(chiave, altezza -> secondi | inf | None) per una parte del router, None se non si sa.
    Un preset di SoundFont non ancora analizzato vale "non si sa": l'analisi parte in un
    thread e alla fine chiama `on_ready()` (cosi' chi chiede non aspetta mai i campioni)."""
    dest, sound = part.get('destination') or {}, part.get('sound') or {}
    if dest.get('kind') == 'internal':
        if not soundfont_path:
            return None
        font = sf2_env.load(soundfont_path)
        bank, program = sound.get('bank'), sound.get('program')
        if font is None or bank is None or program is None or not font.has(bank, program):
            return None
        if not font.ready(bank, program):
            font.warm(bank, program, on_ready)
            return None
        return (('sf2', soundfont_path, bank, program),
                lambda pitch: font.ring(bank, program, max(0, min(127, int(pitch)))))
    if dest.get('device_alias') == mug73_link.MUG73_ALIAS:
        msb, lsb, program = sound.get('bank_msb') or 0, sound.get('bank_lsb'), sound.get('program')
        entry = mug73_presets.find(_mug73_slots(), msb, lsb, program)
        seconds = mug73_ring(entry['values']) if entry else None
        if seconds is None:
            return None
        return (('mug73', msb, lsb, program, seconds), lambda pitch: seconds)
    return None


def in_beats(fn, bpm):
    """La funzione di `ring_for` in movimenti al tempo `bpm`."""
    def beats(pitch):
        s = fn(pitch)
        return s if s is None or math.isinf(s) else s * float(bpm) / 60.0
    return beats
