#!/bin/bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR="$(mktemp -d)"
trap 'rm -f -- "$TMP_DIR/nmcli" "$TMP_DIR/sudo" "$TMP_DIR/calls" "$TMP_DIR/boot-mode"; rmdir -- "$TMP_DIR"' EXIT

cat > "$TMP_DIR/nmcli" <<'MOCK'
#!/bin/bash
printf '%s\n' "$*" >> "$CALLS_FILE"
if [[ "$1" == connection && "$2" == show ]]; then
    [[ "${MOCK_PROFILE_EXISTS:-0}" == 1 ]]
elif [[ "$1" == connection && "$2" == up && "${MOCK_FAIL_UP:-0}" == 1 ]]; then
    exit 1
fi
MOCK
cat > "$TMP_DIR/sudo" <<'MOCK'
#!/bin/bash
exec "$@"
MOCK
chmod +x "$TMP_DIR/nmcli" "$TMP_DIR/sudo"
export PATH="$TMP_DIR:$PATH" CALLS_FILE="$TMP_DIR/calls"
unset MATSYNTH_HOTSPOT_SSID MATSYNTH_HOTSPOT_PROFILE MATSYNTH_HOTSPOT_PASSWORD

export MOCK_PROFILE_EXISTS=1
bash "$ROOT/home/matteo/mode_palco.sh" >/dev/null
grep -Fx 'connection up Profilo_Palco' "$CALLS_FILE" >/dev/null

: > "$CALLS_FILE"
export MOCK_PROFILE_EXISTS=0
if bash "$ROOT/home/matteo/mode_palco.sh" </dev/null >/dev/null 2>&1; then
    echo "Hotspot senza password accettato" >&2
    exit 1
fi
if grep -F 'device wifi hotspot' "$CALLS_FILE" >/dev/null; then
    echo "Hotspot creato senza password" >&2
    exit 1
fi

: > "$CALLS_FILE"
if MATSYNTH_HOTSPOT_PASSWORD='short' bash "$ROOT/home/matteo/mode_palco.sh" >/dev/null 2>&1; then
    echo "Password hotspot troppo corta accettata" >&2
    exit 1
fi
if grep -F 'device wifi hotspot' "$CALLS_FILE" >/dev/null; then
    echo "Hotspot creato con password troppo corta" >&2
    exit 1
fi

: > "$CALLS_FILE"
MATSYNTH_HOTSPOT_PASSWORD='test-password' bash "$ROOT/home/matteo/mode_palco.sh" >/dev/null
grep -Fx 'device wifi hotspot ifname wlan0 ssid MatSynth password test-password con-name Profilo_Palco' "$CALLS_FILE" >/dev/null

: > "$CALLS_FILE"
if MOCK_PROFILE_EXISTS=1 MOCK_FAIL_UP=1 bash "$ROOT/home/matteo/mode_palco.sh" >/dev/null 2>&1; then
    echo "Errore di attivazione hotspot non segnalato" >&2
    exit 1
fi

: > "$CALLS_FILE"
export MOCK_PROFILE_EXISTS=1
bash "$ROOT/home/matteo/mode_studio.sh" 'Test Wi-Fi' >/dev/null
grep -Fx 'connection up Test Wi-Fi' "$CALLS_FILE" >/dev/null

: > "$CALLS_FILE"
export MOCK_PROFILE_EXISTS=0
bash "$ROOT/home/matteo/mode_studio.sh" 'Test Wi-Fi' >/dev/null
grep -Fx -- '--ask device wifi connect Test Wi-Fi' "$CALLS_FILE" >/dev/null

if bash "$ROOT/home/matteo/mode_studio.sh" >/dev/null 2>&1; then
    echo "Modalita Studio senza nome rete accettata" >&2
    exit 1
fi

# --- auto_network.sh (solo all'avvio) ---
cat > "$TMP_DIR/nmcli" <<'MOCK'
#!/bin/bash
printf '%s
' "$*" >> "$CALLS_FILE"
case "$*" in
    "-t -f NAME,TYPE connection show --active") printf '%s
' $MOCK_ACTIVE_NT ;;
    "connection show Profilo_Palco") [[ "${MOCK_PROFILE_EXISTS:-1}" == 1 ]] || exit 1 ;;
esac
exit 0
MOCK
export MATSYNTH_WIFI_WAIT=0 MOCK_PROFILE_EXISTS=1 MATSYNTH_BOOT_FLAG="$TMP_DIR/boot-mode"
AUTO="$ROOT/home/matteo/auto_network.sh"

# Fuori casa: nessuna rete attiva -> hotspot
: > "$CALLS_FILE"
MOCK_ACTIVE_NT= bash "$AUTO" >/dev/null
grep -Fx 'connection up Profilo_Palco' "$CALLS_FILE" >/dev/null

# A casa: connesso alla rete -> nessuna azione
: > "$CALLS_FILE"
MATSYNTH_WIFI_WAIT=3 MATSYNTH_WIFI_POLL=1 MOCK_ACTIVE_NT=Casa:802-11-wireless bash "$AUTO" >/dev/null
if grep -F 'connection up' "$CALLS_FILE" >/dev/null; then
    echo "Hotspot attivato con rete di casa attiva" >&2
    exit 1
fi

# Profilo hotspot assente -> errore, nessuna attivazione
: > "$CALLS_FILE"
if MOCK_PROFILE_EXISTS=0 MOCK_ACTIVE_NT= bash "$AUTO" >/dev/null 2>&1; then
    echo "Profilo hotspot assente non segnalato" >&2
    exit 1
fi

# --- scelta di rete per un solo avvio (flag scritto da matsynth-net set-boot) ---
export MATSYNTH_BOOT_FLAG="$TMP_DIR/boot-mode" MOCK_PROFILE_EXISTS=1 MATSYNTH_WIFI_WAIT=0

: > "$CALLS_FILE"
printf 'hotspot\n\n' > "$MATSYNTH_BOOT_FLAG"
MOCK_ACTIVE_NT=Casa:802-11-wireless bash "$AUTO" >/dev/null
grep -Fx 'connection up Profilo_Palco' "$CALLS_FILE" >/dev/null     # anche con la rete di casa presente
[[ ! -e "$MATSYNTH_BOOT_FLAG" ]]                                     # vale una volta sola

: > "$CALLS_FILE"
printf 'wifi\nCasa nuova\n' > "$MATSYNTH_BOOT_FLAG"
MATSYNTH_WIFI_POLL=0 bash "$AUTO" >/dev/null
grep -Fx -- '--wait 20 connection up id Casa nuova' "$CALLS_FILE" >/dev/null
if grep -F 'Profilo_Palco' "$CALLS_FILE" | grep -F 'up' >/dev/null; then
    echo "Hotspot attivato dopo il collegamento alla rete scelta" >&2
    exit 1
fi

# --- matsynth-net.sh (aiutante root dell'interfaccia web) ---
NET="$ROOT/home/matteo/matsynth-net.sh"

: > "$CALLS_FILE"
bash "$NET" scan >/dev/null
grep -Fx -- '-t -f IN-USE,SSID,SIGNAL,SECURITY device wifi list --rescan yes' "$CALLS_FILE" >/dev/null

: > "$CALLS_FILE"
MOCK_PROFILE_EXISTS=1 bash "$NET" hotspot-password <<< 'password-nuova'
grep -Fx 'connection modify id Profilo_Palco wifi-sec.key-mgmt wpa-psk wifi-sec.psk password-nuova' "$CALLS_FILE" >/dev/null

: > "$CALLS_FILE"
if bash "$NET" hotspot-password <<< 'corta' 2>/dev/null; then
    echo "Password troppo corta accettata" >&2
    exit 1
fi
[[ ! -s "$CALLS_FILE" ]]

printf 'hotspot\n' > /dev/null
bash "$NET" set-boot hotspot
[[ "$(head -n 1 "$MATSYNTH_BOOT_FLAG")" == hotspot ]]
rm -f -- "$MATSYNTH_BOOT_FLAG"
if bash "$NET" set-boot altro 2>/dev/null; then
    echo "Modalita' sconosciuta accettata" >&2
    exit 1
fi

echo "Network mode tests passed"
