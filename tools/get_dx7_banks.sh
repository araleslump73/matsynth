#!/bin/bash
# Scarica i banchi DX7 di MatSynth (non sono nel repo): le 8 cartucce di fabbrica ROM1A-ROM4B e le 24 VRC-101..112
# A/B, 32 voci ciascuna (1024 in tutto), dall'archivio di yamahablackboxes.com. Controlla formato e checksum.
#   bash tools/get_dx7_banks.sh [cartella]      (predefinita: home/matteo/dx7/banks)
# Poi sul Pi:  scp <cartella>/*.syx matteo@matsynth:/home/matteo/dx7/banks/
set -e -o pipefail
DEST="${1:-$(dirname "$0")/../home/matteo/dx7/banks}"
BASE=https://yamahablackboxes.com/patches/dx7
mkdir -p "$DEST"
names=()
for b in rom1a rom1b rom2a rom2b rom3a rom3b rom4a rom4b; do names+=("factory/$b"); done
for n in $(seq 101 112); do names+=("vrc/vrc${n}a" "vrc/vrc${n}b"); done
for p in "${names[@]}"; do
    f="$DEST/$(basename "$p").syx"
    if [ ! -s "$f" ]; then
        curl -sfL --retry 2 -o "$f.part" "$BASE/$p.syx"
        mv -f "$f.part" "$f"
    fi
done
# 4104 byte, F0 43 0n 09 20 00, checksum dei 4096 byte di dati, F7 in fondo
python3 -I - "$DEST" <<'EOF'
import glob, os, sys
bad = 0
files = sorted(glob.glob(os.path.join(sys.argv[1], '*.syx')))
for f in files:
    d = open(f, 'rb').read()
    ok = len(d) == 4104 and d[0] == 0xF0 and d[1] == 0x43 and d[3] == 9 and d[-1] == 0xF7 \
        and (-sum(d[6:4102])) & 0x7F == d[4102]
    if not ok:
        bad += 1
        print('NON VALIDO:', f)
print('%d banchi, %d voci, %d non validi' % (len(files), 32 * (len(files) - bad), bad))
sys.exit(1 if bad else 0)
EOF
