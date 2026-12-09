#!/bin/bash
# Chiamato da udev (90-matsynth-card.rules) quando viene collegata una scheda audio:  matsynth-card cardN
# Spegnendo e riaccendendo la scheda USB, jackd e FluidSynth restano legati al dispositivo di prima, che non
# esiste piu': serve riavviare il servizio. Solo se la scheda arrivata e' quella scelta per l'audio
# (audio_device in last_state.json): collegarne un'altra da' solo un avviso nella pagina.
# L'avviso nella pagina c'e' in tutti e due i casi.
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
    # try-restart: se il servizio e' fermo resta fermo. La pausa lascia arrivare l'avviso alle pagine.
    THEN='sleep 1; systemctl try-restart matsynth.service'
    echo "Scheda audio $WANTED collegata: riavvio matsynth.service"
else
    SELECTED=false
    THEN=''
fi
# udev vieta la rete ai programmi che lancia (anche verso il Pi stesso) e non li lascia durare: systemd-run
# esegue avviso e riavvio fuori da quel recinto. Se l'avviso non parte (app ferma) il riavvio avviene lo stesso.
NOTIFY="curl -s -m 3 -o /dev/null -H 'Content-Type: application/json' -d '{\"card\":\"$CARD\",\"selected\":$SELECTED}' http://127.0.0.1:5000/api/audio_devices/added"
systemd-run --quiet --no-block --collect /bin/sh -c "$NOTIFY; $THEN"
