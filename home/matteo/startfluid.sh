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

# 6. Recupera MIDI device (se specificato)
MIDI_DEVICE=$(jq -r '.midi_device // ""' "$STATE_FILE" 2>/dev/null)
if [ "$MIDI_DEVICE" == "null" ]; then
    MIDI_DEVICE=""
fi

# 7. Modalita' MIDI (contracts sez. 10): default legacy, managed solo opt-in
MIDI_MODE=$(jq -r '.midi_mode // "legacy"' "$STATE_FILE" 2>/dev/null)
[ "$MIDI_MODE" = "managed" ] || MIDI_MODE="legacy"
if [ "$MIDI_MODE" = "managed" ]; then AUTOCONNECT=0; else AUTOCONNECT=1; fi
export MATSYNTH_MIDI_MODE="$MIDI_MODE"

# 8. Synth Mug-73 (mug73d): solo se attivato in last_state.json ("mug73": true).
#    FluidSynth e Mug-73 condividono la scheda tramite JACK: il Fantom accetta solo float a 48 kHz,
#    che dmix di ALSA non sa mixare. Se JACK non parte (per esempio scheda spenta) si torna al
#    percorso di sempre, FluidSynth da solo su ALSA. Senza "mug73" non cambia nulla.
MUG73=$(jq -r '.mug73 // false' "$STATE_FILE" 2>/dev/null)
MUG73_BIN="/home/matteo/mug73/mug73d"
USE_JACK=0

# Pulizia preventiva
sudo killall -9 fluidsynth 2>/dev/null
sudo killall -9 python3 2>/dev/null
killall -9 mug73d jackd 2>/dev/null

if [ "$MUG73" = "true" ] && [ -x "$MUG73_BIN" ] && command -v jackd >/dev/null; then
    export JACK_NO_AUDIO_RESERVATION=1
    JACK_DEV="${AUDIO_DEVICE#plug}"          # plughw:0 -> hw:0 (JACK converte da se')
    JACK_SOCK="/dev/shm/jack_default_$(id -u)_0"
    # -p 32 (prima di -d): poche porte, ~100 MB di memoria condivisa in meno rispetto al default.
    # Dopo -d alsa: -p 128 -n 3 = 3 periodi da 128 campioni a 48 kHz (8 ms), -P solo uscita.
    jackd -R -P 75 -p 32 -d alsa -d "$JACK_DEV" -r 48000 -p 128 -n 3 -P > /tmp/jackd.log 2>&1 &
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
    if [ "$USE_JACK" != 1 ]; then
        echo "JACK non partito su $JACK_DEV: FluidSynth da solo su ALSA, Mug-73 spento (vedi /tmp/jackd.log)"
        kill -9 "$JACK_PID" 2>/dev/null
    fi
fi

if [ "$USE_JACK" = 1 ]; then
    AUDIO_OPTS=(-a jack -o audio.jack.autoconnect=1)
    SAMPLE_RATE=48000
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
echo "MIDI Mode:     $MIDI_MODE"
if [ -n "$MIDI_DEVICE" ]; then
    echo "MIDI Device:   $MIDI_DEVICE"
else
    echo "MIDI Device:   Autoconnect"
fi
if [ "$USE_JACK" = 1 ]; then
    echo "Audio:         JACK su $JACK_DEV (48 kHz, 128x3), Mug-73 attivo"
fi
echo "=========================================="

# Avvio FluidSynth con parametri dinamici
fluidsynth -i -s \
  -g "$GAIN" \
  -o shell.prompt="" \
  -o synth.dynamic-sample-loading=1 \
  "${AUDIO_OPTS[@]}" \
  -o synth.cpu-cores=3 \
  -o midi.autoconnect=$AUTOCONNECT \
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

# Connetti il dispositivo MIDI specifico se configurato (solo legacy: in managed il monitor e' del router)
if [ "$MIDI_MODE" = "legacy" ] && [ -n "$MIDI_DEVICE" ]; then
    echo "Connecting MIDI device $MIDI_DEVICE to FluidSynth..."
    # Trova il port di FluidSynth (solitamente 128:0)
    FLUID_PORT=$(aconnect -o | grep -i "FLUID Synth" | head -1 | cut -d' ' -f2 | cut -d':' -f1)
    if [ -n "$FLUID_PORT" ]; then
        aconnect "$MIDI_DEVICE:0" "$FLUID_PORT:0" 2>/dev/null
        echo "MIDI connected: $MIDI_DEVICE -> $FLUID_PORT"
    fi
fi

# Mug-73: porta MIDI "Mug-73" (destinazione per il router), uscita su JACK, controllo su 127.0.0.1:7373.
# Non conserva lo stato: suono e tempo glieli rimanda MatSynth.
if [ "$USE_JACK" = 1 ]; then
    "$MUG73_BIN" --backend jack > /tmp/mug73d.log 2>&1 &
    sleep 1
fi

#web server
/usr/bin/python3 /home/matteo/matsynth_web/app.py


