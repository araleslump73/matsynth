#!/usr/bin/env python3
"""Alza (o abbassa) i pezzi registrati di un kit MatKit_*.sf2 senza ricostruirlo.

    python3 tools/kit_gain.py IN.sf2 OUT.sf2 --cb -150     (centibel di attenuazione da aggiungere: negativo = piu' forte)

Tocca solo le zone di preset senza un'attenuazione propria (generatore 48): nei kit di make_avl_kits.py e
make_drs_kit.py sono i pezzi registrati (AVL o DRS, alias del round-robin compresi). Le percussioni copiate dal kit
Jazz di MatSynth.sf2 hanno gia' la loro attenuazione di preset e restano come sono (suonano gia' come il Jazz).
L'attenuazione di preset si somma a quella dello strumento e ai modulatori (velocity, CC7): FluidSynth limita a 0
solo il totale, quindi alle velocity normali c'e' margine anche dove lo strumento e' a 0; al massimo il pezzo arriva
al fondo scala del suo campione. Se una zona ha gia' il generatore aggiunto da qui, si somma.

Il file si riscrive: si aggiungono record a `pgen`, si spostano gli indici di `pbag` e le dimensioni dei chunk.
Campioni e tutto il resto restano byte per byte.
"""

import argparse
import struct
import sys

G_INSTRUMENT, G_ATTENUATION = 41, 48


def _chunks(body):
    out, at = [], 0
    while at + 8 <= len(body):
        cid, size = body[at:at + 4], struct.unpack_from('<I', body, at + 4)[0]
        out.append([cid, body[at + 8:at + 8 + size]])
        at += 8 + size + (size & 1)
    return out


def _pack(cid, data):
    return cid + struct.pack('<I', len(data)) + data + (b'\0' if len(data) & 1 else b'')


def apply(data, cb, only_new=True):
    """-> (nuovi byte, zone toccate)."""
    if data[:4] != b'RIFF' or data[8:12] != b'sfbk':
        raise ValueError('non e\' un SoundFont 2')
    top = _chunks(data[12:])
    pdta = next(c for c in top if c[0] == b'LIST' and c[1][:4] == b'pdta')
    sub = _chunks(pdta[1][4:])
    d = {c[0]: c for c in sub}
    pbag = [list(struct.unpack_from('<HH', d[b'pbag'][1], i)) for i in range(0, len(d[b'pbag'][1]), 4)]
    pgen = [list(struct.unpack_from('<Hh', d[b'pgen'][1], i)) for i in range(0, len(d[b'pgen'][1]), 4)]
    new_gen, new_bag, touched = [], [], 0
    for z in range(len(pbag) - 1):
        gens = pgen[pbag[z][0]:pbag[z + 1][0]]
        new_bag.append([len(new_gen), pbag[z][1]])
        ops = [g[0] for g in gens]
        if G_INSTRUMENT in ops:
            if G_ATTENUATION not in ops:
                i = ops.index(G_INSTRUMENT)          # l'instrument deve restare l'ultimo generatore della zona
                gens = gens[:i] + [[G_ATTENUATION, cb]] + gens[i:]
                touched += 1
        new_gen.extend(gens)
    new_bag.append([len(new_gen), pbag[-1][1]])       # zona terminale
    new_gen.extend(pgen[pbag[-1][0]:])                # record terminale di pgen
    d[b'pbag'][1] = b''.join(struct.pack('<HH', *b) for b in new_bag)
    d[b'pgen'][1] = b''.join(struct.pack('<Hh', *g) for g in new_gen)
    pdta[1] = b'pdta' + b''.join(_pack(c[0], c[1]) for c in sub)
    body = b'sfbk' + b''.join(_pack(c[0], c[1]) for c in top)
    return b'RIFF' + struct.pack('<I', len(body)) + body, touched


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('src')
    ap.add_argument('dst')
    ap.add_argument('--cb', type=int, required=True, help='attenuazione da aggiungere in centibel (negativo = piu\' forte)')
    a = ap.parse_args(argv)
    if not -1440 <= a.cb <= 1440:
        sys.exit('--cb da -1440 a 1440')
    with open(a.src, 'rb') as f:
        out, n = apply(f.read(), a.cb)
    with open(a.dst, 'wb') as f:
        f.write(out)
    print('%s: %d zone dei pezzi registrati a %+d cB' % (a.dst, n, a.cb))


if __name__ == '__main__':
    main()
