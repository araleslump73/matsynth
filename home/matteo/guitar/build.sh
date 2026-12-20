#!/bin/bash
# Compila guitard (chitarra classica di MatSynth, guitard.cpp + guitard_flat_engine.h, la classica di prima per il
# tocco "Nessuno": DSP proprio, nessuna sorgente esterna) per il Pi Zero 2 W:
# Debian 13, aarch64, Cortex-A53. Serve Docker; cross-compilazione (aarch64-linux-gnu-g++ su amd64, niente qemu). Risultato: ./guitard,
# da copiare sul Pi in /home/matteo/guitar/.
#   bash home/matteo/guitar/build.sh
set -e -o pipefail
cd "$(dirname "$0")"
docker build -q -t guitar-cross-build . >/dev/null 2>&1
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD":/out -e UID_GID="$(id -u):$(id -g)" \
    guitar-cross-build bash -c '
    set -e
    aarch64-linux-gnu-g++ -O3 -mcpu=cortex-a53 -ffast-math -fomit-frame-pointer -Wall /out/guitard.cpp -o /out/guitard -ljack -lasound -lpthread
    aarch64-linux-gnu-strip /out/guitard
    chown "$UID_GID" /out/guitard
    ls -la /out/guitard
'
