#!/bin/bash
# Supervisore di matfx (effetti EQ e riverbero a istanze libere). Lo avvia startfluid.sh quando JACK e' acceso.
#   matfx_run.sh <last_state.json>
#
# Avvia matfx (parte vuoto: il grafo e i valori delle manopole glieli manda jack_routes.py). Se matfx termina (guasto,
# JACK riavviato) rimette SUBITO le sorgenti dritte alle uscite (jack_routes.py apply --no-fx: un guasto degli effetti
# non deve togliere l'audio), lo riavvia e rimanda grafo e valori. Dopo tre uscite ravvicinate (meno di 10 s
# ciascuna) rinuncia: l'audio resta dritto, senza effetti.
STATE_FILE="${1:-/home/matteo/matsynth_web/last_state.json}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROUTES=/home/matteo/matsynth_web/jack_routes.py
LOG=/tmp/matfx.log

[ -s "$LOG" ] && mv -f "$LOG" /tmp/matfx.prev.log
first=1
fails=0
while [ "$fails" -lt 3 ]; do
    started=$(date +%s)
    "$DIR/matfx" --port 7393 >> "$LOG" 2>&1 &
    pid=$!
    if [ "$first" = 1 ]; then
        first=0                       # la prima volta i collegamenti li applica startfluid.sh
    else
        sleep 1
        /usr/bin/python3 "$ROUTES" apply "$STATE_FILE" || true
    fi
    wait "$pid"
    echo "matfx terminato (codice $?): sorgenti di nuovo dritte alle uscite" >> "$LOG"
    /usr/bin/python3 "$ROUTES" apply "$STATE_FILE" --no-fx || true
    if [ $(( $(date +%s) - started )) -lt 10 ]; then fails=$((fails + 1)); else fails=0; fi
    sleep 1
done
echo "matfx: troppe uscite ravvicinate, rinuncio (audio senza effetti)" >> "$LOG"
