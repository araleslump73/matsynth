#!/bin/bash
# Supervisore di matrev (riverbero dell'uscita principale). Lo avvia startfluid.sh quando JACK e' acceso.
#   matrev_run.sh <last_state.json>
#
# Avvia matrev con i valori salvati (chiave "reverb" in last_state.json: mix, decay, damp, pre, lowcut da 0 a 1). Resta in
# esecuzione anche a riverbero spento (a mix 0 non costa niente e si puo' accendere dal vivo): il riverbero entra
# nel percorso del segnale solo se "reverb.enabled" e' vero. Se matrev termina (guasto, JACK riavviato) rimette
# SUBITO le sorgenti sul percorso senza di lui (jack_routes.py apply --no-rev: un guasto del riverbero non deve
# togliere l'audio), lo riavvia e le ripassa da lui. Dopo tre uscite ravvicinate (meno di 10 s ciascuna) rinuncia:
# l'audio resta senza riverbero.
STATE_FILE="${1:-/home/matteo/matsynth_web/last_state.json}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROUTES=/home/matteo/matsynth_web/jack_routes.py
LOG=/tmp/matrev.log

val() {  # parametro predefinito -> numero da 0 a 1 (fino a tre decimali), altrimenti il predefinito
    local v
    v=$(jq -r ".reverb.$1 // $2" "$STATE_FILE" 2>/dev/null)
    if [[ "$v" =~ ^[0-9]+(\.[0-9]+)?$ ]] && awk -v x="$v" 'BEGIN { exit !(x >= 0 && x <= 1) }'; then echo "$v"; else echo "$2"; fi
}

[ -s "$LOG" ] && mv -f "$LOG" /tmp/matrev.prev.log
first=1
fails=0
while [ "$fails" -lt 3 ]; do
    started=$(date +%s)
    "$DIR/matrev" --mix "$(val mix 0.15)" --decay "$(val decay 0.5)" --damp "$(val damp 0.5)" --pre "$(val pre 0.25)" --lowcut "$(val lowcut 0.55)" --port 7392 >> "$LOG" 2>&1 &
    pid=$!
    if [ "$first" = 1 ]; then
        first=0                       # la prima volta i collegamenti li applica startfluid.sh
    else
        sleep 1
        /usr/bin/python3 "$ROUTES" apply "$STATE_FILE" --rev || true
    fi
    wait "$pid"
    echo "matrev terminato (codice $?): sorgenti di nuovo senza riverbero" >> "$LOG"
    /usr/bin/python3 "$ROUTES" apply "$STATE_FILE" --no-rev || true
    if [ $(( $(date +%s) - started )) -lt 10 ]; then fails=$((fails + 1)); else fails=0; fi
    sleep 1
done
echo "matrev: troppe uscite ravvicinate, rinuncio (audio senza riverbero)" >> "$LOG"
