#!/bin/bash
# Compila setBfree 0.8.13 (sorgenti del pacchetto Debian) con il volume generale di MatSynth (matsynth-volume.patch)
# per il Pi Zero 2 W: Debian 13, aarch64, Cortex-A53. Serve Docker con qemu (come home/matteo/mateq/build.sh).
# Solo il programma JACK (niente interfaccia grafica ne' plugin LV2). Risultato: ./setBfree, da copiare sul Pi in
# /home/matteo/setbfree/ (startfluid.sh lo preferisce a /usr/bin/setBfree, che resta come riserva).
#   bash home/matteo/setbfree/build.sh            compila
#   bash home/matteo/setbfree/build.sh bench      in piu' ./bench-debian e ./bench-matsynth, da provare sul Pi
#
# Opzioni: -O3 per il Cortex-A53, con LTO (overdrive, riverbero e Leslie sono in file diversi). Il pacchetto Debian
# usa quelle generiche di dpkg-buildflags (-O2, aarch64 qualsiasi, protezioni): ./bench-debian le riproduce.
# Misurato sul Pi il 2026-12-08 (bench 30 s, organo pieno): Debian 28,3% di un core, queste 21,1%, uscita uguale
# (differenza -126 dB, solo arrotondamenti). -ffast-math (usato da setBfree su x86) toglieva solo un altro 0,5%
# di un core ma cambiava il suono (differenza -20 dB): escluso.
set -e -o pipefail
cd "$(dirname "$0")"
docker build --platform linux/arm64 -q -t setbfree-pi-build . >/dev/null 2>&1
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD":/out -e BENCH="${1:-}" -e UID_GID="$(id -u):$(id -g)" \
    setbfree-pi-build bash -c '
    set -e
    OPT="-O3 -mcpu=cortex-a53 -fomit-frame-pointer -flto=auto"
    DEB="$(dpkg-buildflags --get CFLAGS) $(dpkg-buildflags --get CPPFLAGS)"
    apt-get update -qq && cd /tmp && apt-get source -qq --download-only setbfree=0.8.13+ds-1 2>&1 | grep -v "^W: Download is performed unsandboxed" || true
    dpkg-source -x -q setbfree_0.8.13+ds-1.dsc src >/dev/null
    cd src && patch -s -p1 < /out/matsynth-volume.patch
    make -s -C src VERSION=0.8.13 PREFIX=/usr CFLAGS="$OPT -Wall" setBfree
    strip src/setBfree && cp src/setBfree /out/setBfree
    if [ "$BENCH" = bench ]; then
        SRCS="src/midi.c src/state.c src/vibrato.c src/tonegen.c src/program.c src/pgmParser.c src/cfgParser.c
              src/midnam.c src/memstream.c b_reverb/reverb.c b_whirl/eqcomp.c b_whirl/whirl.c b_overdrive/overdrive.c"
        INC="-DHAVE_MEMSTREAM -Isrc -Ib_overdrive -Ib_whirl -Ib_reverb -DVERSION=\"0.8.13\" -DSHAREDIR=\"/usr/share/setBfree\""
        gcc $DEB -fPIC $INC -o /out/bench-debian /out/bench.c $SRCS -lm -lpthread
        gcc $OPT -fPIC $INC -o /out/bench-matsynth /out/bench.c $SRCS -lm -lpthread
        strip /out/bench-debian /out/bench-matsynth
        echo "prova sotto qemu (tempi non indicativi, serve solo a vedere che suona uguale):"
        /out/bench-debian 5 "" /tmp/deb.raw && /out/bench-matsynth 5 "" /tmp/opt.raw
        echo "(energia uguale = stesso suono; i campioni differiscono solo negli arrotondamenti)"
    fi
    ls -la /out/setBfree
    chown "$UID_GID" /out/setBfree /out/bench-* 2>/dev/null || true
'
