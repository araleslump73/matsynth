"""Batteria del canale 10: dal SoundFont caricato (come sempre) o da un kit acustico.

I kit (MatKit_Pearl.sf2 e MatKit_Zeppelin.sf2 da tools/make_avl_kits.py, MatKit_DRS.sf2
da tools/make_drs_kit.py) stanno in SF2_DIR/drumkits/: non compaiono fra i SoundFont e
restano caricati in FluidSynth accanto al banco degli strumenti, come secondo font.
Con un kit attivo, il canale FluidSynth 9 suona il suo unico preset (128/0); le parti
conservano il proprio suono, che torna quando si sceglie di nuovo "dal SoundFont".

La scelta (`drum_kit`: None, 'pearl', 'zeppelin', 'drs') sta in last_state.json, nelle
scene e nei progetti.

Round-robin: un SoundFont non puo' alternare i campioni di una stessa zona. Il kit DRS ha
per cassa, rullante e hi-hat piu' registrazioni vere dello stesso colpo, ognuna su un
tasto "alias" fuori dalla mappa GM (0-26); `RoundRobin` rimappa il note-on del canale 10
su uno degli alias, e il note-off sullo stesso. I kit senza `rr` non cambiano.
Solo libreria standard.
"""

import os
import random
import re
import threading

DRUM_CHANNEL = 9                        # canale FluidSynth (10 per i musicisti)
SUBDIR = 'drumkits'
KIT_BANK, KIT_PROGRAM = 128, 0
# 'rr': {nota GM: (nota GM, alias, ...)}: le note con la stessa tupla dividono il giro. Gli alias
# stanno sotto la nota 27 (la prima delle percussioni GM): tools/make_drs_kit.py li legge da qui.
_DRS_KICK, _DRS_SNARE = (36, 26, 25), (38, 24, 23)
KITS = {
    'pearl': {'file': 'MatKit_Pearl.sf2', 'name': 'Black Pearl'},
    'zeppelin': {'file': 'MatKit_Zeppelin.sf2', 'name': 'Red Zeppelin'},
    'drs': {'file': 'MatKit_DRS.sf2', 'name': 'DRS Studio',
            'rr': {35: _DRS_KICK, 36: _DRS_KICK, 38: _DRS_SNARE, 40: _DRS_SNARE,
                   37: (37, 22), 42: (42, 21, 20), 44: (44, 19), 46: (46, 18)}},
}
ID_RE = re.compile(r'^[a-z0-9_-]{1,32}$')   # forma valida nei file (un kit sconosciuto si segnala al richiamo)


def kit_dir(sf2_dir):
    return os.path.join(sf2_dir, SUBDIR)


def kit_path(sf2_dir, kit):
    return os.path.join(kit_dir(sf2_dir), KITS[kit]['file'])


def is_kit_path(path):
    """True se `path` (come lo riporta `fonts`) e' un file della cartella dei kit."""
    return os.path.basename(os.path.dirname(path or '')) == SUBDIR


def catalog(sf2_dir):
    """[{'id', 'name', 'available'}] nell'ordine di KITS."""
    return [{'id': k, 'name': v['name'], 'available': os.path.isfile(kit_path(sf2_dir, k))}
            for k, v in KITS.items()]


def bank_font_id(fonts):
    """ID del banco degli strumenti in [(id, percorso)] di `fonts`: il primo che non e' un kit
    (FluidSynth elenca per primo l'ultimo caricato). None se c'e' solo un kit o niente."""
    for fid, path in fonts:
        if not is_kit_path(path):
            return fid
    return None


def kit_font_ids(fonts):
    return [fid for fid, path in fonts if is_kit_path(path)]


def font_id_of(fonts, path):
    for fid, p in fonts:
        if p == path or os.path.basename(p) == os.path.basename(path) and is_kit_path(p):
            return fid
    return None


def uses_kit(channel, drum_sf):
    return drum_sf is not None and channel == DRUM_CHANNEL


def select_command(channel, sf_id, bank, program, drum_sf=None):
    """Comando console `select` per il canale: col kit attivo il canale 10 suona il kit."""
    if uses_kit(channel, drum_sf):
        return f"select {channel} {drum_sf} {KIT_BANK} {KIT_PROGRAM}"
    return f"select {channel} {sf_id} {bank} {program}"


def rr_pools(kit):
    """Giri round-robin del kit ({nota: (nota, alias, ...)}) o None. Lo stesso oggetto a ogni chiamata."""
    return KITS.get(kit, {}).get('rr') if kit else None


class RoundRobin:
    """Sceglie a ogni colpo una registrazione diversa dello stesso pezzo, mai la stessa due volte di fila.

    `note_on(chi, nota)` rende la nota da mandare a FluidSynth (l'originale per i pezzi senza giro);
    `note_off(chi, nota)` rende quella del note-on aperto, cosi' la nota si chiude sul tasto giusto.
    `chi` distingue le sorgenti (la parte) che tengono la stessa nota."""

    def __init__(self, pools, rng=None):
        self.pools = pools
        self._rng = rng or random.Random()
        self._last = {}                     # giro -> indice dell'ultimo colpo
        self._open = {}                     # (chi, nota) -> nota mandata e non ancora chiusa
        self._lock = threading.Lock()

    def note_on(self, who, note):
        pool = self.pools.get(note)
        if pool is None or len(pool) < 2:
            return note
        with self._lock:
            last = self._last.get(pool)
            if last is None:
                i = self._rng.randrange(len(pool))
            else:
                i = self._rng.randrange(len(pool) - 1)
                i += i >= last
            self._last[pool] = i
            self._open[(who, note)] = pool[i]
            return pool[i]

    def note_off(self, who, note):
        with self._lock:
            return self._open.pop((who, note), note)
