#!/bin/bash
# Deploy non interattivo di MatSynth sul Pi: copia la cartella web, riavvia il servizio, verifica che risponda.
#   ./deploy-pi.sh              copia tutto + riavvia
#   ./deploy-pi.sh --no-restart copia soltanto (basta per i soli file statici: js/css/html)
#   ./deploy-pi.sh --dry-run    mostra cosa verrebbe copiato
#   ./deploy-pi.sh -h|--help    mostra questo aiuto
# Variabili: PI_HOST (default matteo@matsynth), PI_KEY (default ~/.ssh/id_matsynth)
set -euo pipefail

usage() {
  cat <<'EOF'
Uso: deploy-pi.sh [--no-restart] [--dry-run] [-h|--help]

Copia home/matteo/matsynth_web sul Pi, riavvia matsynth.service e attende HTTP 200.

Opzioni:
  --no-restart  copia soltanto, senza riavvio (basta per js/css/html/lang;
                il riavvio cancella la sessione Studio non salvata)
  --dry-run     elenca i file che verrebbero copiati, senza toccare il Pi
  -h, --help    mostra questo aiuto

Variabili:
  PI_HOST       utente@host del Pi (default matteo@matsynth; usa il nome, non l'IP)
  PI_KEY        chiave SSH (default ~/.ssh/id_matsynth)

Non copia i binari C (matfx, matape...) ne' startfluid.sh: vedi docs.
EOF
}

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/home/matteo/matsynth_web"
DEST="/home/matteo/matsynth_web"
HOST="${PI_HOST:-matteo@matsynth}"
KEY="${PI_KEY:-$HOME/.ssh/id_matsynth}"
SSH_OPTS=(-i "$KEY" -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=8)

RESTART=1; DRY=0
for a in "$@"; do
  case "$a" in
    --no-restart) RESTART=0 ;;
    --dry-run) DRY=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Opzione sconosciuta: $a" >&2; usage >&2; exit 2 ;;
  esac
done

[ -d "$SRC" ] || { echo "Cartella non trovata: $SRC" >&2; exit 1; }
ssh "${SSH_OPTS[@]}" "$HOST" true || { echo "SSH verso $HOST non riuscito (chiave: $KEY)" >&2; exit 1; }

EXCLUDES=(--exclude=__pycache__ --exclude='*.pyc' --exclude=.git --exclude=last_state.json)
if [ "$DRY" = 1 ]; then
  tar -C "$SRC" "${EXCLUDES[@]}" -cvf /dev/null . | head -200
  exit 0
fi

echo "==> Copio $SRC -> $HOST:$DEST"
tar -C "$SRC" "${EXCLUDES[@]}" -cf - . | ssh "${SSH_OPTS[@]}" "$HOST" "tar -C '$DEST' -xf -"

if [ "$RESTART" = 1 ]; then
  echo "==> Riavvio matsynth.service"
  ssh "${SSH_OPTS[@]}" "$HOST" "sudo systemctl restart matsynth.service"
  PI_IP="$(ssh "${SSH_OPTS[@]}" "$HOST" "hostname -I | cut -d' ' -f1")"
  for i in $(seq 1 30); do
    code="$(curl -s -m 3 -o /dev/null -w '%{http_code}' "http://$PI_IP:5000/" || true)"
    [ "$code" = 200 ] && { echo "==> Online (http://$PI_IP:5000/) dopo ~$((i*2))s"; exit 0; }
    sleep 2
  done
  echo "Il servizio non risponde dopo 60 s: controlla 'journalctl -u matsynth -n 50' sul Pi" >&2
  exit 1
fi
echo "==> Copiato (senza riavvio)"
