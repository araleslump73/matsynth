#!/bin/bash
# Operazioni di rete che richiedono root, per Impostazioni > Connessione dell'interfaccia web.
# Si installa come /usr/local/sbin/matsynth-net (root:root) con install_network.sh; l'app lo chiama con `sudo -n`.
# Le password arrivano da standard input: cosi' non finiscono nel registro di sudo.
#
#   matsynth-net scan               ricerca delle reti (senza root NetworkManager non fa una scansione nuova)
#   matsynth-net wifi-save          stdin: nome rete, password (vuota = rete aperta), nascosta yes|no
#   matsynth-net hotspot-password   stdin: password
#   matsynth-net set-boot hotspot|wifi [profilo]   modalita' del SOLO prossimo avvio (letta da auto_network.sh)
#   matsynth-net reboot
#
# Uscita: 0 ok, 2 dati non validi, 3 profilo hotspot assente, altro = errore di nmcli/systemctl.
set -euo pipefail

PROFILO="${MATSYNTH_HOTSPOT_PROFILE:-Profilo_Palco}"
SSID_HOTSPOT="${MATSYNTH_HOTSPOT_SSID:-MatSynth}"
FLAG="${MATSYNTH_BOOT_FLAG:-/var/lib/matsynth/boot-mode}"
INTERFACCIA="${MATSYNTH_WIFI_IFACE:-wlan0}"

errore() { echo "$2" >&2; exit "$1"; }

controlla_password() {
    local LC_ALL=C
    (( ${#1} >= 8 && ${#1} <= 63 )) || errore 2 "La password deve avere da 8 a 63 caratteri."
    [[ "$1" != *[^\ -~]* ]] || errore 2 "La password puo' contenere solo caratteri ASCII stampabili."
}

controlla_ssid() {
    local LC_ALL=C
    (( ${#1} >= 1 && ${#1} <= 32 )) || errore 2 "Nome rete non valido."
    [[ "$1" != *[[:cntrl:]]* && "$1" != "$PROFILO" ]] || errore 2 "Nome rete non valido."
}

profilo_esiste() { nmcli connection show id "$1" >/dev/null 2>&1; }

case "${1:-}" in
    scan)
        campi=(-t -f IN-USE,SSID,SIGNAL,SECURITY device wifi list)
        # se una scansione e' appena stata fatta (o la scheda non la permette) vale l'elenco in memoria
        nmcli "${campi[@]}" --rescan yes || nmcli "${campi[@]}" --rescan no
        ;;
    wifi-save)
        IFS= read -r ssid || errore 2 "Nome rete mancante."
        IFS= read -r password || password=""
        IFS= read -r nascosta || nascosta="no"
        controlla_ssid "$ssid"
        [[ -z "$password" ]] || controlla_password "$password"
        [[ "$nascosta" == yes ]] || nascosta=no
        proprieta=(802-11-wireless.hidden "$nascosta" connection.autoconnect yes connection.autoconnect-priority 10)
        if [[ -n "$password" ]]; then
            proprieta+=(wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$password")
        fi
        # Un profilo gia' salvato si modifica (cancellarlo scollegherebbe subito se e' quello in uso).
        if profilo_esiste "$ssid"; then
            nmcli connection modify id "$ssid" 802-11-wireless.ssid "$ssid" "${proprieta[@]}"
            [[ -n "$password" ]] || nmcli connection modify id "$ssid" remove 802-11-wireless-security || true
        else
            nmcli connection add type wifi ifname "$INTERFACCIA" con-name "$ssid" ssid "$ssid" "${proprieta[@]}"
        fi
        ;;
    hotspot-password)
        IFS= read -r password || errore 2 "Password mancante."
        controlla_password "$password"
        if profilo_esiste "$PROFILO"; then
            nmcli connection modify id "$PROFILO" wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$password"
        else
            # `connection add` crea il profilo senza attivarlo (`device wifi hotspot` cambierebbe rete subito).
            nmcli connection add type wifi ifname "$INTERFACCIA" con-name "$PROFILO" autoconnect no ssid "$SSID_HOTSPOT" \
                802-11-wireless.mode ap 802-11-wireless.band bg ipv4.method shared \
                wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$password"
        fi
        ;;
    set-boot)
        modo="${2:-}"
        profilo_scelto="${3:-}"
        [[ "$modo" == hotspot || "$modo" == wifi ]] || errore 2 "Modalita' non valida."
        if [[ "$modo" == hotspot ]]; then
            profilo_esiste "$PROFILO" || errore 3 "Profilo hotspot assente: imposta prima la password dell'hotspot."
            profilo_scelto=""
        elif [[ -n "$profilo_scelto" ]]; then
            controlla_ssid "$profilo_scelto"
            profilo_esiste "$profilo_scelto" || errore 2 "Rete non salvata."
        fi
        mkdir -p -- "$(dirname -- "$FLAG")"
        printf '%s\n%s\n' "$modo" "$profilo_scelto" > "$FLAG"
        ;;
    reboot)
        systemctl reboot
        ;;
    *)
        errore 2 "Uso: matsynth-net scan | wifi-save | hotspot-password | set-boot hotspot|wifi [profilo] | reboot"
        ;;
esac
