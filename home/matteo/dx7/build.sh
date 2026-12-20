#!/bin/bash
# Compila dx7d (host JACK + ALSA seq di MatSynth, dx7d.cpp) con il motore FM di Synth_Dexed (codeberg.org/dcoredump,
# GPL 3, msfa Apache 2.0), scaricato qui sotto a un commit fisso e non copiato nel repo. compat/arm_math.h sostituisce
# le poche funzioni CMSIS che Synth_Dexed usa. Per il Pi Zero 2 W: Debian 13, aarch64, Cortex-A53 (kernel NEON di msfa).
# Serve Docker; cross-compilazione (aarch64-linux-gnu-g++ su amd64, niente qemu). I sorgenti si scaricano sull'host (dentro qemu la rete
# TLS a volte cade). Risultato: ./dx7d, da copiare sul Pi in /home/matteo/dx7/.
#   bash home/matteo/dx7/build.sh
set -e -o pipefail
cd "$(dirname "$0")"
DEXED_COMMIT=e3f524c8bd92cdd37d0aea2728ea991254dda8ab   # master del 2025-09-10
SRC_DIR=.dexed-src
if [ ! -f "$SRC_DIR/$DEXED_COMMIT/src/dexed.cpp" ]; then
    rm -rf "$SRC_DIR" && mkdir -p "$SRC_DIR/$DEXED_COMMIT"
    curl -sfL --retry 3 "https://codeberg.org/dcoredump/Synth_Dexed/archive/$DEXED_COMMIT.tar.gz" \
        | tar -xz -C "$SRC_DIR/$DEXED_COMMIT" --strip-components=1
fi
sh dexed-patch.sh "$SRC_DIR/$DEXED_COMMIT/src"     # modifiche di MatSynth (inviluppo senza click)
docker build -q -t dx7-cross-build . >/dev/null 2>&1
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD":/out -e SRC="/out/$SRC_DIR/$DEXED_COMMIT" \
    -e UID_GID="$(id -u):$(id -g)" dx7-cross-build bash -c '
    set -e
    FILES=$(ls "$SRC"/src/*.cpp | grep -v synth_dexed.cpp)
    aarch64-linux-gnu-g++ -O3 -mcpu=cortex-a53 -fomit-frame-pointer -w -I/out/compat -I"$SRC/src" /out/dx7d.cpp $FILES \
        -o /out/dx7d -ljack -lasound -lpthread
    aarch64-linux-gnu-strip /out/dx7d
    chown "$UID_GID" /out/dx7d
    ls -la /out/dx7d
'
