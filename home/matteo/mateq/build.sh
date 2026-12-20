#!/bin/bash
# Compila matfx (EQ, riverbero, compressore, drive, cassa, chorus, phaser, tremolo, delay, stadio Master), matrec (registratore
# per l'export audio), matape (tracce audio) e matlisten ("Ascolta sul PC") per il Raspberry Pi (aarch64, Debian Bookworm come il
# Pi, ottimizzato per il Cortex-A53 del Pi Zero 2 W). Serve Docker.
# CROSS-COMPILAZIONE: i binari si costruiscono con aarch64-linux-gnu-gcc dentro un'immagine amd64 (nessuna emulazione, qemu e'
# 10-30 volte piu' lento). Le prove offline girano sul PC con gcc nativo (stesso codice C; il "costo" stampato e' del PC).
# Risultato: ./matfx, ./matrec, ./matape e ./matlisten (da copiare sul Pi in /home/matteo/mateq/).
#   sh home/matteo/mateq/build.sh
set -e
cd "$(dirname "$0")"
docker build -q -t mateq-cross-build . >/dev/null
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD":/src -w /src mateq-cross-build bash -c '
    set -e
    T="-O2 -fno-math-errno -Wall -Wextra"                               # prove: sul PC
    CFLAGS="-O2 -mcpu=cortex-a53 -fno-math-errno -Wall -Wextra"         # binari: per il Pi
    CC=aarch64-linux-gnu-gcc
    for t in eq rev fxgraph fxnew master matfx matrec matape listen_ogg; do
        gcc $T -o ${t}_selftest ${t}_selftest.c -lm
        ./${t}_selftest 2>/dev/null
    done
    $CC $CFLAGS -o matfx matfx.c -ljack -lm
    $CC $CFLAGS -o matrec matrec.c -ljack -lpthread -lm
    $CC $CFLAGS -o matape matape.c -ljack -lpthread -lm
    $CC $CFLAGS -DMATLISTEN_OPUS -o matlisten matlisten.c -ljack -lopus -lm
    aarch64-linux-gnu-strip matfx matrec matape matlisten
    ls -la matfx matrec matape matlisten
    aarch64-linux-gnu-objdump -T matfx matrec matape matlisten | grep -o "GLIBC_[0-9.]*" | sort -uV | tail -1
'
rm -f eq_selftest matfx_selftest rev_selftest fxnew_selftest fxgraph_selftest master_selftest matrec_selftest matape_selftest listen_ogg_selftest
