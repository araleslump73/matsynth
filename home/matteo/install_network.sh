#!/bin/bash
# Da eseguire UNA volta sul Pi (e dopo ogni modifica a questi script), nella cartella che li contiene:
#   sudo bash install_network.sh [utente-che-esegue-matsynth.service]
# Installa: l'aiutante root matsynth-net e il permesso sudo per chiamarlo, auto_network.sh e il suo servizio d'avvio.
# Non cambia la rete in uso e non riavvia.
set -euo pipefail

(( EUID == 0 )) || { echo "Esegui con sudo." >&2; exit 1; }
DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
UTENTE="${1:-${SUDO_USER:-matteo}}"

install -m 755 -o root -g root "$DIR/matsynth-net.sh" /usr/local/sbin/matsynth-net

TMP="$(mktemp)"
trap 'rm -f -- "$TMP"' EXIT
printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/matsynth-net\n' "$UTENTE" > "$TMP"
visudo -cf "$TMP" >/dev/null
install -m 440 -o root -g root "$TMP" /etc/sudoers.d/matsynth-net

if ! [[ "$DIR/auto_network.sh" -ef /home/matteo/auto_network.sh ]]; then
    install -m 755 "$DIR/auto_network.sh" /home/matteo/auto_network.sh
fi
install -m 644 "$DIR/matsynth-network.service" /etc/systemd/system/matsynth-network.service
systemctl daemon-reload
systemctl enable matsynth-network.service

echo "Installato per l'utente $UTENTE."
