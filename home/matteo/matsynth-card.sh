#!/bin/bash
# Chiamato da udev (90-matsynth-card.rules) quando viene collegata una scheda audio:  matsynth-card cardN
# Spegnendo e riaccendendo la scheda USB, jackd e FluidSynth restano legati al dispositivo di prima, che non
# esiste piu': il servizio va riavviato, ma NON lo facciamo da soli (dal 2026-12-20: il riavvio cancella la
# sessione e la scheda USB puo' staccarsi da sola mentre si suona). La pagina riceve l'avviso, con
# selected=true se e' la scheda scelta per l'audio (audio_device in last_state.json), e propone il bottone
# "Riavvia audio" (POST /api/audio/restart).
CARD="$1"                                    # cardN
STATE_FILE="${STATE_FILE:-/home/matteo/matsynth_web/last_state.json}"
SYS="${SYS_SOUND:-/sys/class/sound}"

DEVICE=$(jq -r '.audio_device // empty' "$STATE_FILE" 2>/dev/null)
DEVICE="${DEVICE:-plughw:0}"                 # stesso predefinito di startfluid.sh
case "$DEVICE" in
    *CARD=*) WANTED="${DEVICE#*CARD=}"; WANTED="${WANTED%%,*}"; GOT=$(cat "$SYS/$CARD/id" 2>/dev/null) ;;
    *)       WANTED="${DEVICE##*:}";    WANTED="card${WANTED%%,*}"; GOT="$CARD" ;;
esac
if [ "$GOT" = "$WANTED" ]; then
    SELECTED=true
    echo "Scheda audio $WANTED collegata: serve riavviare matsynth.service (lo decide l'utente dalla pagina)"
else
    SELECTED=false
fi
# udev vieta la rete ai programmi che lancia (anche verso il Pi stesso) e non li lascia durare: systemd-run
# esegue l'avviso fuori da quel recinto.
NOTIFY="curl -s -m 3 -o /dev/null -H 'Content-Type: application/json' -d '{\"card\":\"$CARD\",\"selected\":$SELECTED}' http://127.0.0.1:5000/api/audio_devices/added"
systemd-run --quiet --no-block --collect /bin/sh -c "$NOTIFY"
