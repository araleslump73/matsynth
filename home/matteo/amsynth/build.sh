#!/bin/bash
# Compila amsynth (synth sottrattivo di Nick Dowell, GPL-2+) SENZA interfaccia grafica per il Pi Zero 2 W:
# Debian 13, aarch64, Cortex-A53. Il sorgente (tag fisso) si scarica qui sotto, non e' copiato nel repo.
# Serve Docker con qemu (come home/matteo/epiano/build.sh). Risultato in questa cartella: ./amsynth e
# ./amsynth_factory.bank (i preset di fabbrica, letti da amsynth_bank.py), da copiare sul Pi in /home/matteo/amsynth/.
# Niente -ffast-math: il sorgente confronta float e lo dice nel codice.
#   bash home/matteo/amsynth/build.sh
set -e -o pipefail
cd "$(dirname "$0")"
AMSYNTH_TAG=release-1.13.4
docker build --platform linux/arm64 -q -t amsynth-pi-build . >/dev/null 2>&1
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD":/out -e AMSYNTH_TAG="$AMSYNTH_TAG" -e UID_GID="$(id -u):$(id -g)" \
    amsynth-pi-build bash -c '
    set -e
    cd /tmp && curl -sfL "https://github.com/amsynth/amsynth/archive/refs/tags/$AMSYNTH_TAG.tar.gz" | tar xz
    cd amsynth-$AMSYNTH_TAG
    # il Makefile.am lega -lX11 anche senza interfaccia: senza GUI non serve, e sul Pi non serve la libreria
    sed -i "/^amsynth_LDADD/s/ -lX11//" Makefile.am
    # patch MatSynth (matsynth-light.patch): stessi calcoli, ma niente pow/log/exp/freeverb per campione quando non servono
    patch -p1 < /out/matsynth-light.patch >/dev/null
    ./autogen.sh >/tmp/autogen.log 2>&1 || { tail -20 /tmp/autogen.log; exit 1; }
    CXXFLAGS="-O3 -mcpu=cortex-a53 -fomit-frame-pointer" CFLAGS="-O3 -mcpu=cortex-a53 -fomit-frame-pointer" \
    ./configure --with-gui=no --with-alsa --with-jack --without-oss --without-lash --without-nsm --without-lv2 \
        --without-dssi --without-vst --without-pandoc --disable-nls --prefix=/home/matteo/amsynth \
        --datadir=/home/matteo/amsynth/share >/dev/null
    make -j4 >/dev/null
    BIN=$(find . -name amsynth -type f -perm -u+x | head -1); test -n "$BIN"; cp "$BIN" /out/amsynth
    strip /out/amsynth
    cp data/banks/amsynth_factory.bank /out/amsynth_factory.bank
    chown "$UID_GID" /out/amsynth /out/amsynth_factory.bank
    ls -la /out/amsynth
'
