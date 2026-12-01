#!/bin/bash
# Supervisore di mateq (EQ dell'uscita principale). Lo avvia startfluid.sh quando JACK e' acceso.
#   mateq_run.sh <last_state.json>
#
# Avvia mateq con i valori salvati (chiave "eq" in last_state.json). Se mateq termina (guasto, JACK
# riavviato) rimette SUBITO le sorgenti dritte alla scheda (jack_routes.py apply --no-eq: un guasto
# dell'EQ non deve togliere l'audio), lo riavvia e le ripassa da lui. Dopo tre uscite ravvicinate
# (meno di 10 s ciascuna) rinuncia: l'audio resta dritto, senza EQ.
STATE_FILE="${1:-/home/matteo/matsynth_web/last_state.json}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROUTES=/home/matteo/matsynth_web/jack_routes.py
LOG=/tmp/mateq.log

db() {  # db banda -> numero da -12 a 12 (anche con un decimale), altrimenti 0
    local v
    v=$(jq -r ".eq.$1 // 0" "$STATE_FILE" 2>/dev/null)
    if [[ "$v" =~ ^-?[0-9]+(\.[0-9])?$ ]] && awk -v x="$v" 'BEGIN { exit !(x >= -12 && x <= 12) }'; then echo "$v"; else echo 0; fi
}

[ -s "$LOG" ] && mv -f "$LOG" /tmp/mateq.prev.log
first=1
fails=0
while [ "$fails" -lt 3 ]; do
    started=$(date +%s)
    "$DIR/mateq" --low "$(db low)" --mid "$(db mid)" --high "$(db high)" --port 7391 >> "$LOG" 2>&1 &
    pid=$!
    if [ "$first" = 1 ]; then
        first=0                       # la prima volta i collegamenti li applica startfluid.sh
    else
        sleep 1
        /usr/bin/python3 "$ROUTES" apply "$STATE_FILE" --eq || true
    fi
    wait "$pid"
    echo "mateq terminato (codice $?): sorgenti di nuovo dritte alla scheda" >> "$LOG"
    /usr/bin/python3 "$ROUTES" apply "$STATE_FILE" --no-eq || true
    if [ $(( $(date +%s) - started )) -lt 10 ]; then fails=$((fails + 1)); else fails=0; fi
    sleep 1
done
echo "mateq: troppe uscite ravvicinate, rinuncio (audio dritto, senza EQ)" >> "$LOG"
