#!/usr/bin/env python3
"""Curva di velocity del rullante di un kit Matdrum: quanto la velocity abbassa il colpo (velcb, 960 = FluidSynth).

    python3 tools/kit_snare_curve.py KIT_DIR [--velcb N]     senza --velcb: quello di SNARE_VELCB per il kit

Perche': le ghost del batterista (velocity 27-40) devono sentirsi sopra il charleston allo stesso modo su ogni kit.
Misurate il 2026-12-21 col suono salvato di ogni kit (banda 1-8 kHz, dove si sente la cordiera), la ghost stava 7 dB
sotto il charleston nel Pearl, alla pari nello Zeppelin e 16 dB sotto nel DRS, che ha il charleston molto piu'
brillante. Con velcb 740 sul rullante del DRS la ghost sale di ~5 dB (v35) e il backbeat di ~1 dB (v100): la
dinamica del rullante si stringe come con un compressore, l'equilibrio del kit (charleston, piatti) non cambia.

Si cambia solo `velcb` degli strati delle note del rullante (38, 40), in kit.idx e kit.json; campioni e livelli
restano. tools/make_matdrum_kit.py lo applica da se' dopo la verifica (che confronta il kit con FluidSynth, dove la
curva e' quella del SoundFont). I kit composti copiano velcb dagli strati del kit sorgente quando si ricompongono.
"""

import argparse
import json
import os
import sys

SNARE_NOTES = (38, 40)
DEFAULT_VELCB = 960
SNARE_VELCB = {'drs': 740}               # kit -> velcb del rullante (gli altri kit: quello del SoundFont)


def _layer_line(parts, velcb):
    """Riga `layer` con velcb nuovo (omesso se 960, come scrive make_matdrum_kit)."""
    base = parts[:5]
    return ' '.join(base + ([] if velcb == DEFAULT_VELCB else [str(velcb)]))


def apply(kit_dir, velcb, notes=SNARE_NOTES):
    """Riscrive velcb degli strati di `notes` in kit.idx e kit.json di `kit_dir`. Ritorna quanti strati ha cambiato.
    Scrittura atomica (file temporaneo + rename): il daemon legge kit.idx solo al cambio kit."""
    idx = os.path.join(kit_dir, 'kit.idx')
    with open(idx) as f:
        lines = f.read().splitlines()
    changed = 0
    for i, line in enumerate(lines):
        parts = line.split()
        if len(parts) >= 5 and parts[0] == 'layer' and int(parts[1]) in notes:
            old = int(float(parts[5])) if len(parts) > 5 else DEFAULT_VELCB
            if old != velcb:
                lines[i] = _layer_line(parts, velcb)
                changed += 1
    js = os.path.join(kit_dir, 'kit.json')
    with open(js) as f:
        info = json.load(f)
    for n in notes:
        for layer in info.get('notes', {}).get(str(n), {}).get('layers', []):
            layer['velcb'] = velcb
    for path, text in ((idx, '\n'.join(lines) + '\n'), (js, json.dumps(info, ensure_ascii=False))):
        tmp = path + '.tmp'
        with open(tmp, 'w') as f:
            f.write(text)
        os.replace(tmp, path)
    return changed


def apply_default(kit_dir, kit_id):
    """La curva di SNARE_VELCB per `kit_id`, se ne ha una; None se il kit resta com'e'."""
    v = SNARE_VELCB.get(kit_id)
    return None if v is None else apply(kit_dir, v)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('kit')
    ap.add_argument('--velcb', type=int)
    a = ap.parse_args(argv)
    kit_id = os.path.basename(os.path.normpath(a.kit))
    velcb = a.velcb if a.velcb is not None else SNARE_VELCB.get(kit_id)
    if velcb is None:
        print(f'{kit_id}: nessuna curva in SNARE_VELCB, niente da fare')
        return 0
    if not 200 <= velcb <= 1440:
        ap.error('velcb fra 200 e 1440')
    print(f'{kit_id}: rullante a velcb {velcb}, {apply(a.kit, velcb)} strati cambiati')
    return 0


if __name__ == '__main__':
    sys.exit(main())
