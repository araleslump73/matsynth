#!/bin/bash
# Compila solinad (string machine di MatSynth, solinad.cpp: DSP proprio, nessuna sorgente esterna) per il Pi Zero 2 W:
# Debian 13, aarch64, Cortex-A53. Serve Docker con qemu (come home/matteo/epiano/build.sh). Risultato: ./solinad,
# da copiare sul Pi in /home/matteo/solina/.
#   bash home/matteo/solina/build.sh
set -e -o pipefail
cd "$(dirname "$0")"
docker build --platform linux/arm64 -q -t solina-pi-build . >/dev/null 2>&1
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD":/out -e UID_GID="$(id -u):$(id -g)" \
    solina-pi-build bash -c '
    set -e
    g++ -O3 -mcpu=cortex-a53 -ffast-math -fomit-frame-pointer -Wall /out/solinad.cpp -o /out/solinad -ljack -lasound -lpthread
    strip /out/solinad
    chown "$UID_GID" /out/solinad
    ls -la /out/solinad
'
