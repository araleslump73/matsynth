"""Batteria del canale 10: dal SoundFont caricato (come sempre) o da un kit AVL.

I kit (MatKit_Pearl.sf2, MatKit_Zeppelin.sf2, fatti da tools/make_avl_kits.py)
stanno in SF2_DIR/drumkits/: non compaiono fra i SoundFont e restano caricati
in FluidSynth accanto al banco degli strumenti, come secondo font. Con un kit
attivo, il canale FluidSynth 9 suona il suo unico preset (128/0); le parti
conservano il proprio suono, che torna quando si sceglie di nuovo "dal SoundFont".

La scelta (`drum_kit`: None, 'pearl', 'zeppelin') sta in last_state.json, nelle
scene e nei progetti. Solo libreria standard.
"""

import os
import re

DRUM_CHANNEL = 9                        # canale FluidSynth (10 per i musicisti)
SUBDIR = 'drumkits'
KIT_BANK, KIT_PROGRAM = 128, 0
KITS = {
    'pearl': {'file': 'MatKit_Pearl.sf2', 'name': 'Black Pearl'},
    'zeppelin': {'file': 'MatKit_Zeppelin.sf2', 'name': 'Red Zeppelin'},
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
