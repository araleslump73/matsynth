#!/bin/bash
# Da eseguire UNA volta sul Pi (e dopo ogni modifica a questi file), nella cartella che li contiene:
#   sudo bash install_card.sh
# Installa la regola udev che riavvia MatSynth quando la scheda audio scelta viene ricollegata.
set -euo pipefail

(( EUID == 0 )) || { echo "Esegui con sudo." >&2; exit 1; }
DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

install -m 755 -o root -g root "$DIR/matsynth-card.sh" /usr/local/sbin/matsynth-card
install -m 644 -o root -g root "$DIR/90-matsynth-card.rules" /etc/udev/rules.d/90-matsynth-card.rules
udevadm control --reload-rules

echo "Regola installata."
