#!/bin/bash

#!/bin/bash
SF2_PATH="/usr/share/sounds/sf2"
STATE_FILE="/home/matteo/matsynth_web/last_state.json"

# 1. Recupera il font e pulisci le virgolette se presenti
LAST_FONT=$(jq -r '.font // "GeneralUser-GS.sf2"' "$STATE_FILE" 2>/dev/null)

# Se jq fallisce o il file è vuoto, usa un file che SAI esistere in quella cartella
if [ "$LAST_FONT" == "null" ] || [ -z "$LAST_FONT" ]; then
    LAST_FONT="GeneralUser-GS.sf2"
fi

# 2. Recupera le impostazioni hardware
AUDIO_DEVICE=$(jq -r '.audio_device // "plughw:0"' "$STATE_FILE" 2>/dev/null)
if [ "$AUDIO_DEVICE" == "null" ] || [ -z "$AUDIO_DEVICE" ]; then
    AUDIO_DEVICE="plughw:0"
fi
# Scheda per NOME (plughw:CARD=<id>): con piu' dispositivi USB (hub con Fantom e XR18) il numero
# dipende dall'ordine di accensione. Un vecchio valore numerico si converte solo se c'e' UNA sola
# scheda (nessun dubbio su quale fosse); il nome si salva, cosi' vale anche ai riavvii successivi.
if [[ "$AUDIO_DEVICE" =~ ^plughw:([0-9]+)$ ]] && [ "$(ls -d /proc/asound/card[0-9]* 2>/dev/null | wc -l)" = 1 ] \
        && [ -r "/proc/asound/card${BASH_REMATCH[1]}/id" ]; then
    AUDIO_DEVICE="plughw:CARD=$(cat "/proc/asound/card${BASH_REMATCH[1]}/id")"
    jq --arg d "$AUDIO_DEVICE" '.audio_device = $d' "$STATE_FILE" > "$STATE_FILE.tmp" 2>/dev/null \
        && mv "$STATE_FILE.tmp" "$STATE_FILE"
fi

# 3. Recupera il gain (volume master)
GAIN=$(jq -r '.gain // "1.0"' "$STATE_FILE" 2>/dev/null)
if [ "$GAIN" == "null" ] || [ -z "$GAIN" ]; then
    GAIN="1.0"
fi

# 4. Recupera reverb level
REVERB=$(jq -r '."reverb.level" // "0.4"' "$STATE_FILE" 2>/dev/null)
if [ "$REVERB" == "null" ] || [ -z "$REVERB" ]; then
    REVERB="0.4"
fi

# 5. Recupera chorus level
CHORUS=$(jq -r '."chorus.level" // "0.4"' "$STATE_FILE" 2>/dev/null)
if [ "$CHORUS" == "null" ] || [ -z "$CHORUS" ]; then
    CHORUS="0.4"
fi

# 6. MIDI: il router di MatSynth (midi_router.py) collega tastiere e synth. FluidSynth non si collega da solo
#    a nessuna porta (midi.autoconnect=0): la tastiera arriva a FluidSynth solo attraverso il router.

# 7. JACK e synth Mug-73 (mug73d).
#    JACK e' sempre acceso: FluidSynth esce tramite JACK e i collegamenti si scelgono nella matrice di
#    Impostazioni (audio_routes, applicati da jack_routes.py), per esempio uscite 3-4.
#    "mug73": true   avvia anche Mug-73.
#    JACK serve per condividere la scheda e funziona con qualsiasi scheda (dmix di ALSA no: per esempio
#    il Fantom accetta solo float, che dmix non sa mixare).
#    Se JACK non parte (scheda spenta, frequenza non supportata) si ripiega su FluidSynth da solo su ALSA
#    e il file NO_JACK_FLAG lo segnala al server web, che avvisa nelle pagine.
#    Chiavi facoltative (valori predefiniti tra parentesi):
#      audio_rate (48000)   frequenza della scheda; se non la accetta si prova l'altra (44100/48000).
#                           Con un mixer (XR18) va messa uguale a quella impostata sul mixer.
#      jack_period (128), jack_periods (3)   latenza = periodo x periodi / frequenza (8 ms).
#                           Se si sentono crepitii: jack_period 256.
#      mug73_outputs ("1,2")   uscite della scheda per Mug-73 (FluidSynth resta su 1-2). Con un mixer
#                           multicanale (XR18: ritorni USB 1-18) per esempio "3,4": canale suo sul mixer.
MUG73=$(jq -r '.mug73 // false' "$STATE_FILE" 2>/dev/null)
MUG73_BIN="/home/matteo/mug73/mug73d"
# "epiano": true  avvia il piano elettrico epianod (home/matteo/epiano, mda ePiano).
EPIANO=$(jq -r '.epiano // false' "$STATE_FILE" 2>/dev/null)
EPIANO_BIN="/home/matteo/epiano/epianod"
# "solina": true  avvia la Solina solinad (home/matteo/solina, DSP proprio).
SOLINA=$(jq -r '.solina // false' "$STATE_FILE" 2>/dev/null)
SOLINA_BIN="/home/matteo/solina/solinad"
# "dx7": true  avvia il DX7 dx7d (home/matteo/dx7, motore FM di Dexed); le voci gliele manda MatSynth.
DX7=$(jq -r '.dx7 // false' "$STATE_FILE" 2>/dev/null)
DX7_BIN="/home/matteo/dx7/dx7d"
# "cguitar": true  avvia la chitarra classica guitard (home/matteo/guitar, DSP proprio, porta MIDI ALSA "Classica").
# Le altre chitarre dello strumento Chitarra sono del SoundFont (FluidSynth). La classica di prima (tocco "Nessuno",
# CC83) e' dentro lo stesso guitard.
CGUITAR=$(jq -r '.cguitar // false' "$STATE_FILE" 2>/dev/null)
GUITAR_BIN="/home/matteo/guitar/guitard"
# "organ": true  avvia l'organo Hammond setBfree (apt install setbfree a2jmidid).
ORGAN=$(jq -r '.organ // false' "$STATE_FILE" 2>/dev/null)
command -v setBfree >/dev/null && command -v a2jmidid >/dev/null || ORGAN=false
num_key() {  # num_key chiave default minimo massimo
    local v
    v=$(jq -r ".$1 // empty" "$STATE_FILE" 2>/dev/null)
    if [[ "$v" =~ ^[0-9]+$ ]] && [ "$v" -ge "$3" ] && [ "$v" -le "$4" ]; then echo "$v"; else echo "$2"; fi
}
JACK_RATE=$(num_key audio_rate 48000 8000 192000)
JACK_PERIOD=$(num_key jack_period 128 16 2048)
JACK_PERIODS=$(num_key jack_periods 3 2 8)
MUG73_OUT=$(jq -r '.mug73_outputs // "1,2"' "$STATE_FILE" 2>/dev/null)
[[ "$MUG73_OUT" =~ ^[0-9]+,[0-9]+$ ]] || MUG73_OUT="1,2"
# Ingresso di registrazione delle tracce audio ("audio_input": [n] o [n, n+1]): quanti ingressi aprire, 0 = nessuno
JACK_IN=$(jq -r '(.audio_input // []) | max // 0' "$STATE_FILE" 2>/dev/null)
[[ "$JACK_IN" =~ ^[0-9]+$ ]] && [ "$JACK_IN" -le 64 ] || JACK_IN=0
USE_JACK=0
NO_JACK_FLAG="/tmp/matsynth_no_jack"     # letto da app.py (NO_JACK_FLAG)
rm -f "$NO_JACK_FLAG"

# Pulizia preventiva
sudo killall -9 fluidsynth 2>/dev/null
sudo killall -9 python3 2>/dev/null
pkill -f mateq_run.sh 2>/dev/null
pkill -f matrev_run.sh 2>/dev/null
killall -9 mug73d epianod solinad dx7d guitard mateq matrev matfx matape setBfree a2jmidid jackd 2>/dev/null
# i log della sessione precedente restano leggibili (xrun, limitatore di Mug-73) dopo un riavvio
for LOG in /tmp/jackd.log /tmp/mug73d.log /tmp/epianod.log /tmp/solinad.log /tmp/dx7d.log /tmp/guitard-classical.log /tmp/setbfree.log; do [ -s "$LOG" ] && mv -f "$LOG" "${LOG%.log}.prev.log"; done

[ -x "$MUG73_BIN" ] || MUG73=false
[ -x "$EPIANO_BIN" ] || EPIANO=false
[ -x "$SOLINA_BIN" ] || SOLINA=false
[ -x "$DX7_BIN" ] || DX7=false
[ -x "$GUITAR_BIN" ] || { CGUITAR=false; EGUITAR=false; }
if command -v jackd >/dev/null; then
    export JACK_NO_AUDIO_RESERVATION=1
    JACK_DEV="${AUDIO_DEVICE#plug}"          # plughw:CARD=X -> hw:CARD=X (JACK converte il formato da se')
    JACK_SOCK="/dev/shm/jack_default_$(id -u)_0"
    if [ "$JACK_RATE" = 44100 ]; then OTHER_RATE=48000; else OTHER_RATE=44100; fi
    # Modi, in ordine. Senza ingresso scelto solo "uscita". Con l'ingresso: solo i canali che servono; se la
    # scheda non accetta quella combinazione, tutti; se non va, si
    # torna alla sola uscita (si suona, non si registra).
    if [ "$JACK_IN" -gt 0 ]; then MODES="pochi tutti uscita"; else MODES="uscita"; fi
    for MODE in $MODES; do
        # -p (prima di -d): poche porte, ~70 MB di memoria condivisa in meno rispetto al default.
        # Dopo -d alsa: -p periodo, -n periodi, -P solo uscita, -i numero di ingressi (altrimenti tutti).
        case "$MODE" in
            pochi) PORTS=64; DIR_OPTS=(-i "$JACK_IN") ;;
            tutti) PORTS=64; DIR_OPTS=() ;;
            *)     PORTS=64; DIR_OPTS=(-P) ;;    # 18 uscite (XR18) + synth, EQ, tracce e click superano 32
        esac
        [ "$ORGAN" = "true" ] && PORTS=128   # il ponte MIDI dell'organo registra una porta per ogni porta ALSA
        for RATE in "$JACK_RATE" "$OTHER_RATE"; do
            rm -f "$JACK_SOCK"               # resto di un jackd terminato con kill -9
            jackd -R -P 75 -p "$PORTS" -d alsa -d "$JACK_DEV" -r "$RATE" -p "$JACK_PERIOD" -n "$JACK_PERIODS" \
                "${DIR_OPTS[@]}" > /tmp/jackd.log 2>&1 &
            JACK_PID=$!
            for _ in $(seq 1 20); do
                kill -0 "$JACK_PID" 2>/dev/null || break
                if [ -S "$JACK_SOCK" ]; then
                    sleep 0.5
                    kill -0 "$JACK_PID" 2>/dev/null && USE_JACK=1
                    break
                fi
                sleep 0.25
            done
            if [ "$USE_JACK" = 1 ]; then JACK_RATE=$RATE; break 2; fi
            kill -9 "$JACK_PID" 2>/dev/null
            rm -f "$JACK_SOCK"
            cp -f /tmp/jackd.log "/tmp/jackd.$MODE.log" 2>/dev/null      # perche' questo modo non e' partito
        done
    done
    if [ "$USE_JACK" = 1 ] && [ "$JACK_IN" -gt 0 ] && [ "$MODE" = uscita ]; then
        echo "Ingresso di registrazione non disponibile: JACK parte in sola uscita (vedi /tmp/jackd.pochi.log)"
    fi
    if [ "$USE_JACK" != 1 ]; then
        touch "$NO_JACK_FLAG"
        echo "JACK non partito su $JACK_DEV: FluidSynth da solo su ALSA, Mug-73 e organo spenti (vedi /tmp/jackd.log)"
    fi
fi

if [ "$USE_JACK" = 1 ]; then
    AUDIO_OPTS=(-a jack -o audio.jack.autoconnect=1)
    SAMPLE_RATE=$JACK_RATE
else
    AUDIO_OPTS=(-a alsa -o audio.alsa.device="$AUDIO_DEVICE")
    SAMPLE_RATE=44100
fi

echo "=========================================="
echo "MatSynth Startup Configuration"
echo "=========================================="
echo "Soundfont:     $LAST_FONT"
echo "Audio Device:  $AUDIO_DEVICE"
echo "Master Gain:   $GAIN"
echo "Reverb Level:  $REVERB"
echo "Chorus Level:  $CHORUS"
echo "MIDI:          router MatSynth (FluidSynth senza autoconnect)"
if [ "$USE_JACK" = 1 ]; then
    echo "Audio:         JACK su $JACK_DEV ($JACK_RATE Hz, ${JACK_PERIOD}x$JACK_PERIODS), Mug-73: $MUG73"
fi
echo "=========================================="

# Avvio FluidSynth con parametri dinamici
fluidsynth -i -s \
  -g "$GAIN" \
  -o shell.prompt="" \
  -o synth.dynamic-sample-loading=1 \
  "${AUDIO_OPTS[@]}" \
  -o synth.cpu-cores=3 \
  -o midi.autoconnect=0 \
  -o synth.reverb.active=yes \
  -o synth.reverb.level="$REVERB" \
  -o synth.reverb.room-size=0.9 \
  -o synth.chorus.active=yes \
  -o synth.chorus.level="$CHORUS" \
  -o synth.chorus.nr=2 \
  -o synth.chorus.speed=0.4 \
  -o synth.chorus.depth=8.0 \
  -r "$SAMPLE_RATE" \
  -z 64 \
  "$SF2_PATH/$LAST_FONT" > /dev/null 2>&1 &

# Attendi che FluidSynth si avvii
sleep 2

# Mug-73: porta MIDI "Mug-73" (destinazione per il router), uscita su JACK, controllo su 127.0.0.1:7373.
# Non conserva lo stato: suono e tempo glieli rimanda MatSynth.
if [ "$USE_JACK" = 1 ] && [ "$MUG73" = "true" ]; then
    # preset: Bank Select + Program Change (0 = fabbrica, 1 = i tuoi, mug73_presets.py)
    "$MUG73_BIN" --backend jack --jack-connect "system:playback_${MUG73_OUT%,*},system:playback_${MUG73_OUT#*,}"         --presets /home/matteo/mug73/mug73-presets.json --user-presets /home/matteo/mug73/mug73-user.json         > /tmp/mug73d.log 2>&1 &
    sleep 1
fi
# Piano elettrico: porta MIDI ALSA "EPiano" (destinazione per il router), uscita JACK; le note arrivano dal router.
if [ "$USE_JACK" = 1 ] && [ "$EPIANO" = "true" ]; then
    "$EPIANO_BIN" --jack-connect "system:playback_1,system:playback_2" > /tmp/epianod.log 2>&1 &
    sleep 1
fi
# Solina: porta MIDI ALSA "Solina", uscita JACK; le note arrivano dal router.
if [ "$USE_JACK" = 1 ] && [ "$SOLINA" = "true" ]; then
    "$SOLINA_BIN" --jack-connect "system:playback_1,system:playback_2" > /tmp/solinad.log 2>&1 &
    sleep 1
fi
# DX7: porta MIDI ALSA "DX7", uscita JACK; note e voci (SysEx) arrivano dal router.
if [ "$USE_JACK" = 1 ] && [ "$DX7" = "true" ]; then
    "$DX7_BIN" --jack-connect "system:playback_1,system:playback_2" > /tmp/dx7d.log 2>&1 &
    sleep 1
fi
# Chitarra classica: porta MIDI ALSA "Classica", uscita JACK; le note arrivano dal router.
if [ "$USE_JACK" = 1 ] && [ "$CGUITAR" = "true" ]; then
    "$GUITAR_BIN" --model classical --jack-connect "system:playback_1,system:playback_2" > /tmp/guitard-classical.log 2>&1 &
    sleep 1
fi
# Organo setBfree: il pacchetto Debian ha solo JACK MIDI. a2jmidid (-e: anche le porte del kernel) porta in
# JACK la porta ALSA "Midi Through", su cui scrive il router (organ_link.py).
ROUTES_WAIT=8
if [ "$USE_JACK" = 1 ] && [ "$ORGAN" = "true" ]; then
    a2jmidid -e > /tmp/a2jmidid.log 2>&1 &
    sleep 2
    # setBfree di MatSynth (home/matteo/setbfree: CC7 = volume generale dopo il Leslie), se no quello del pacchetto
    SETBFREE_BIN=/home/matteo/setbfree/setBfree
    [ -x "$SETBFREE_BIN" ] || SETBFREE_BIN=setBfree
    "$SETBFREE_BIN" "midi.port=a2j:Midi Through.*capture.*" jack.out.left=system:playback_1 jack.out.right=system:playback_2 \
        > /tmp/setbfree.log 2>&1 &
    ROUTES_WAIT=20   # setBfree impiega diversi secondi a registrare le porte
fi
# Effetti (matfx: EQ e riverbero a istanze libere, un solo client JACK; istanze, collegamenti e valori in "fx" di
# last_state.json, o ricavati dalle vecchie chiavi "eq" / "reverb"). Parte se JACK e' acceso e il programma e'
# installato. Il supervisore lo riavvia e, se cade, rimette le sorgenti dritte alle uscite. Se non gira, l'audio va
# dritto come prima.
MATFX_DIR="/home/matteo/mateq"
if [ "$USE_JACK" = 1 ] && [ -x "$MATFX_DIR/matfx" ]; then
    bash "$MATFX_DIR/matfx_run.sh" "$STATE_FILE" > /dev/null 2>&1 &
    sleep 1
fi
if [ "$USE_JACK" = 1 ]; then
    # Collegamenti della matrice di Impostazioni (audio_routes) e grafo degli effetti. Se non riesce restano quelli qui
    # sopra: FluidSynth su 1-2 (autoconnect) e Mug-73 su MUG73_OUT.
    /usr/bin/python3 /home/matteo/matsynth_web/jack_routes.py apply "$STATE_FILE" --wait "$ROUTES_WAIT" \
        || echo "Collegamenti audio salvati non applicati del tutto (vedi riga [jack_routes] qui sopra)"
fi

#web server
/usr/bin/python3 /home/matteo/matsynth_web/app.py


