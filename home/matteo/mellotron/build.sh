#!/bin/bash
# Compila mellotrond (string machine di MatSynth, mellotrond.cpp: DSP proprio, nessuna sorgente esterna) per il Pi Zero 2 W:
# Debian 13, aarch64, Cortex-A53. Serve Docker; cross-compilazione (aarch64-linux-gnu-g++ su amd64, niente qemu). Risultato: ./mellotrond,
# da copiare sul Pi in /home/matteo/mellotron/.
#   bash home/matteo/mellotron/build.sh
set -e -o pipefail
cd "$(dirname "$0")"
docker build -q -t mellotron-cross-build . >/dev/null 2>&1
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD":/out -e UID_GID="$(id -u):$(id -g)" \
    mellotron-cross-build bash -c '
    set -e
    aarch64-linux-gnu-g++ -O3 -mcpu=cortex-a53 -ffast-math -fomit-frame-pointer -Wall /out/mellotrond.cpp -o /out/mellotrond -ljack -lasound -lpthread
    aarch64-linux-gnu-strip /out/mellotrond
    chown "$UID_GID" /out/mellotrond
    ls -la /out/mellotrond
'
