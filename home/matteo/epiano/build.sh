#!/bin/bash
# Compila epianod (host JACK + ALSA seq di MatSynth, epianod.cpp) con il DSP di mda ePiano da mda-lv2 (GPL),
# scaricato qui sotto e non copiato nel repo. Per il Pi Zero 2 W: Debian 13, aarch64, Cortex-A53.
# Serve Docker; cross-compilazione (aarch64-linux-gnu-g++ su amd64, niente qemu). Risultato: ./epianod, da copiare sul Pi in
# /home/matteo/epiano/.
#   bash home/matteo/epiano/build.sh
set -e -o pipefail
cd "$(dirname "$0")"
MDA_TAG=v1.2.12
docker build -q -t epiano-cross-build . >/dev/null 2>&1
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD":/out -e MDA_TAG="$MDA_TAG" -e UID_GID="$(id -u):$(id -g)" \
    epiano-cross-build bash -c '
    set -e
    cd /tmp && git clone -q --depth 1 --branch "$MDA_TAG" https://gitlab.com/drobilla/mda-lv2.git mda
    cd mda
    aarch64-linux-gnu-g++ -O3 -mcpu=cortex-a53 -fomit-frame-pointer -Wall -Wno-unused-parameter -Ilvz -Isrc \
        /out/epianod.cpp src/mdaEPiano.cpp -o /out/epianod -ljack -lasound -lpthread
    aarch64-linux-gnu-strip /out/epianod
    chown "$UID_GID" /out/epianod
    ls -la /out/epianod
'
