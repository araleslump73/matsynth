#!/bin/bash
# Compila guitard (chitarra classica di MatSynth, guitard.cpp + guitard_flat_engine.h, la classica di prima per il
# tocco "Nessuno": DSP proprio, nessuna sorgente esterna) per il Pi Zero 2 W:
# Debian 13, aarch64, Cortex-A53. Serve Docker con qemu (come home/matteo/epiano/build.sh). Risultato: ./guitard,
# da copiare sul Pi in /home/matteo/guitar/.
#   bash home/matteo/guitar/build.sh
set -e -o pipefail
cd "$(dirname "$0")"
docker build --platform linux/arm64 -q -t guitar-pi-build . >/dev/null 2>&1
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD":/out -e UID_GID="$(id -u):$(id -g)" \
    guitar-pi-build bash -c '
    set -e
    g++ -O3 -mcpu=cortex-a53 -ffast-math -fomit-frame-pointer -Wall /out/guitard.cpp -o /out/guitard -ljack -lasound -lpthread
    strip /out/guitard
    chown "$UID_GID" /out/guitard
    ls -la /out/guitard
'
