#!/bin/bash
# Compila matfx (EQ, riverbero, compressore, drive, cassa, chorus, phaser, tremolo e delay a istanze libere, stadio Master), matrec (registratore per l'export audio), matape (tracce audio) e matlisten ("Ascolta sul PC") per il Raspberry Pi (aarch64, Debian Bookworm come il Pi, ottimizzato per il Cortex-A53 del
# Pi Zero 2 W) e fa girare le prove offline. Serve Docker. Risultato: ./matfx, ./matrec, ./matape e ./matlisten (da
# copiare sul Pi in /home/matteo/mateq/).
#   sh home/matteo/mateq/build.sh
set -e
cd "$(dirname "$0")"
docker build -q -t mateq-pi-build . >/dev/null
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD":/src -w /src mateq-pi-build bash -c '
    set -e
    CFLAGS="-O2 -mcpu=cortex-a53 -fno-math-errno -Wall -Wextra"
    gcc $CFLAGS -o eq_selftest eq_selftest.c -lm
    ./eq_selftest
    gcc $CFLAGS -o rev_selftest rev_selftest.c -lm
    ./rev_selftest
    gcc $CFLAGS -o fxgraph_selftest fxgraph_selftest.c
    ./fxgraph_selftest
    gcc $CFLAGS -o fxnew_selftest fxnew_selftest.c -lm
    ./fxnew_selftest
    gcc $CFLAGS -o master_selftest master_selftest.c -lm
    ./master_selftest
    gcc $CFLAGS -o matfx_selftest matfx_selftest.c -lm
    ./matfx_selftest 2>/dev/null
    gcc $CFLAGS -o matfx matfx.c -ljack -lm
    strip matfx
    gcc $CFLAGS -o matrec_selftest matrec_selftest.c -lm
    ./matrec_selftest
    gcc $CFLAGS -o matrec matrec.c -ljack -lpthread -lm
    strip matrec
    gcc $CFLAGS -o matape_selftest matape_selftest.c -lm
    ./matape_selftest
    gcc $CFLAGS -o matape matape.c -ljack -lpthread -lm
    strip matape
    gcc $CFLAGS -o listen_ogg_selftest listen_ogg_selftest.c
    ./listen_ogg_selftest
    gcc $CFLAGS -DMATLISTEN_OPUS -o matlisten matlisten.c -ljack -lopus -lm
    strip matlisten
    ls -la matfx matrec matape matlisten
    objdump -T matfx matrec matape matlisten | grep -o "GLIBC_[0-9.]*" | sort -uV | tail -1
'
rm -f eq_selftest matfx_selftest rev_selftest fxnew_selftest fxgraph_selftest master_selftest matrec_selftest matape_selftest listen_ogg_selftest
