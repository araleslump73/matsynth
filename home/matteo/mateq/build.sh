#!/bin/bash
# Compila mateq per il Raspberry Pi (aarch64, Debian Bookworm come il Pi, ottimizzato per il Cortex-A53 del
# Pi Zero 2 W) e fa girare la prova del DSP. Serve Docker. Risultato: ./mateq (da copiare sul Pi).
#   sh home/matteo/mateq/build.sh
set -e
cd "$(dirname "$0")"
docker build -q -t mateq-pi-build . >/dev/null
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD":/src -w /src mateq-pi-build bash -c '
    set -e
    CFLAGS="-O2 -mcpu=cortex-a53 -fno-math-errno -Wall -Wextra"
    gcc $CFLAGS -o eq_selftest eq_selftest.c -lm
    ./eq_selftest
    gcc $CFLAGS -o mateq mateq.c -ljack -lm
    strip mateq
    ls -la mateq
    objdump -T mateq | grep -o "GLIBC_[0-9.]*" | sort -uV | tail -1
'
rm -f eq_selftest
