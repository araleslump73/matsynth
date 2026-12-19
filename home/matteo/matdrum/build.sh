#!/bin/bash
# Compila matdrumd (Matdrum, la batteria a campioni di MatSynth: matdrumd.cpp + matdrum_fx.c con i DSP di ../mateq,
# nessuna sorgente esterna) per il Pi Zero 2 W: Debian 13, aarch64, Cortex-A53. Serve Docker con qemu (come
# home/matteo/epiano/build.sh). Risultato: ./matdrumd, da copiare sul Pi in /home/matteo/matdrum/.
#   bash home/matteo/matdrum/build.sh
set -e -o pipefail
cd "$(dirname "$0")"
docker build --platform linux/arm64 -q -t matdrum-pi-build . >/dev/null 2>&1
# si monta home/matteo: servono anche gli header di mateq
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD/..":/src -e UID_GID="$(id -u):$(id -g)" \
    matdrum-pi-build bash -c '
    set -e
    cd /src/matdrum
    F="-O3 -mcpu=cortex-a53 -ffast-math -fomit-frame-pointer -Wall"
    gcc $F -I../mateq -c matdrum_fx.c -o /tmp/matdrum_fx.o
    g++ $F -I../mateq matdrumd.cpp /tmp/matdrum_fx.o -o matdrumd -ljack -lasound -lpthread -lm
    strip matdrumd
    chown "$UID_GID" matdrumd
    ls -la matdrumd
'
