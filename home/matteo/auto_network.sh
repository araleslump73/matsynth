#!/bin/bash
# Eseguito una sola volta all'avvio da matsynth-network.service (root).
# Attende che NetworkManager si colleghi a una rete Wi-Fi salvata (Studio);
# se entro TIMEOUT secondi non succede, attiva l'hotspot (Palco). Poi termina.
set -euo pipefail

NOME_PROFILO="${MATSYNTH_HOTSPOT_PROFILE:-Profilo_Palco}"
TIMEOUT="${MATSYNTH_WIFI_WAIT:-45}"
INTERVALLO="${MATSYNTH_WIFI_POLL:-3}"
FLAG="${MATSYNTH_BOOT_FLAG:-/var/lib/matsynth/boot-mode}"

if ! command -v nmcli >/dev/null 2>&1; then
    echo "Errore: nmcli non disponibile." >&2
    exit 1
fi

# 0 se c'e' una connessione Wi-Fi attiva diversa dall'hotspot
rete_casa_attiva() {
    local nome tipo
    while IFS=: read -r nome tipo; do
        if [[ "$tipo" == *wireless* && "$nome" != "$NOME_PROFILO" ]]; then
            return 0
        fi
    done < <(nmcli -t -f NAME,TYPE connection show --active)
    return 1
}

# Scelta fatta dall'interfaccia web per QUESTO avvio (matsynth-net set-boot): riga 1 hotspot|wifi, riga 2 rete.
# Si cancella subito: al riavvio successivo torna il comportamento automatico.
MODO=""
PROFILO_SCELTO=""
if [[ -f "$FLAG" ]]; then
    { IFS= read -r MODO || true; IFS= read -r PROFILO_SCELTO || true; } < "$FLAG"
    rm -f -- "$FLAG"
fi

if [[ "$MODO" == hotspot ]]; then
    echo "Hotspot richiesto per questo avvio."
    elapsed=0
    # all'avvio la scheda Wi-Fi puo' non essere ancora pronta: si riprova
    until nmcli connection up "$NOME_PROFILO"; do
        (( elapsed < TIMEOUT )) || { echo "Hotspot non attivato." >&2; exit 1; }
        sleep "$INTERVALLO"
        elapsed=$(( elapsed + INTERVALLO ))
    done
    exit 0
fi

# Rete scelta dall'interfaccia: due tentativi; se fallisce vale il comportamento di sempre (altra rete nota o hotspot).
if [[ "$MODO" == wifi && -n "$PROFILO_SCELTO" ]]; then
    for tentativo in 1 2; do
        if nmcli --wait 20 connection up id "$PROFILO_SCELTO"; then
            echo "Connesso alla rete scelta."
            exit 0
        fi
        sleep "$INTERVALLO"
    done
    echo "Rete scelta non raggiungibile." >&2
fi

elapsed=0
while (( elapsed < TIMEOUT )); do
    if rete_casa_attiva; then
        echo "Connesso alla rete Wi-Fi: modalita Studio."
        exit 0
    fi
    sleep "$INTERVALLO"
    elapsed=$(( elapsed + INTERVALLO ))
done

if ! nmcli connection show "$NOME_PROFILO" >/dev/null 2>&1; then
    echo "Profilo '$NOME_PROFILO' assente: esegui una volta mode_palco.sh per crearlo." >&2
    exit 1
fi

echo "Nessuna rete Wi-Fi dopo ${TIMEOUT}s: attivo l'hotspot (Palco)."
nmcli connection up "$NOME_PROFILO"
