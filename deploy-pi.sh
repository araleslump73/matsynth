#!/bin/bash
# Deploy completo e non interattivo di MatSynth sul Pi: dopo questo script il Pi ha TUTTA l'app di questo PC.
#   1. ricompila i motori il cui sorgente e' cambiato dall'ultima compilazione (Docker; vedi ENGINES)
#   2. controlla la sintassi Python e che sul Pi ci siano i moduli Python che servono
#   3. copia home/matteo/ -> /home/matteo/ (web, motori, startfluid.sh, script), solo i file cambiati, senza sorgenti C
#   4. installa i file di sistema cambiati (regola udev, servizio rete, aiutanti in /usr/local/sbin)
#   5. riavvia matsynth.service (solo se e' cambiato qualcosa), attende HTTP 200 e verifica che Pi e PC coincidano
#
#   ./deploy-pi.sh                   tutto
#   ./deploy-pi.sh --no-restart      copia senza riavviare (basta per js/css/html/lang)
#   ./deploy-pi.sh --no-build        non ricompila: copia i binari come sono (avvisa se qualcuno e' vecchio)
#   ./deploy-pi.sh --force-restart   riavvia anche se non e' cambiato niente
#   ./deploy-pi.sh --dry-run         mostra cosa verrebbe ricompilato e copiato, senza toccare niente
# Variabili: PI_HOST (default matteo@matsynth), PI_KEY (default ~/.ssh/id_matsynth)
#
# Non copia mai: dati dell'utente sul Pi (progetti, preset, last_state.json...: nessun file sul Pi viene cancellato),
# SoundFont e kit di batteria (/usr/share/sounds/sf2, non sono nel repo), pacchetti apt.
# I nastri del Mellotron (mellotron/tapes/, fuori da git) si copiano se qui ci sono; se mancano, quelli del Pi restano.
set -euo pipefail

usage() {
  cat <<'EOF'
Uso: deploy-pi.sh [--no-restart] [--no-build] [--force-restart] [--dry-run] [-h|--help]

Aggiorna tutta MatSynth sul Pi: ricompila i motori cambiati, copia web + motori + script,
installa i file di sistema cambiati, riavvia matsynth.service e verifica.

Opzioni:
  --no-restart     copia soltanto, senza riavvio (basta per js/css/html/lang;
                   il riavvio cancella la sessione Studio non salvata)
  --no-build       non ricompila i motori: copia i binari presenti (avvisa se sono vecchi)
  --force-restart  riavvia anche se sul Pi era gia' tutto aggiornato
  --dry-run        elenca cosa verrebbe ricompilato e copiato, senza toccare niente
  -h, --help       mostra questo aiuto

Variabili:
  PI_HOST       utente@host del Pi (default matteo@matsynth; usa il nome, non l'IP)
  PI_KEY        chiave SSH (default ~/.ssh/id_matsynth)
EOF
}

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/home/matteo"
DEST="/home/matteo"
HOST="${PI_HOST:-matteo@matsynth}"
KEY="${PI_KEY:-$HOME/.ssh/id_matsynth}"
SSH_OPTS=(-i "$KEY" -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=8)
RSH="ssh ${SSH_OPTS[*]}"
pi() { ssh "${SSH_OPTS[@]}" "$HOST" "$@"; }

RESTART=1; BUILD=1; FORCE_RESTART=0; DRY=0
for a in "$@"; do
  case "$a" in
    --no-restart) RESTART=0 ;;
    --no-build) BUILD=0 ;;
    --force-restart) FORCE_RESTART=1 ;;
    --dry-run) DRY=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Opzione sconosciuta: $a" >&2; usage >&2; exit 2 ;;
  esac
done

[ -d "$SRC/matsynth_web" ] || { echo "Cartella non trovata: $SRC/matsynth_web" >&2; exit 1; }
pi true || { echo "SSH verso $HOST non riuscito (chiave: $KEY)" >&2; exit 1; }

# ---------------------------------------------------------------------------------------------------------------
# 1. Motori: cartella | binari prodotti | sorgenti (relativi alla cartella). Un motore e' "vecchio" se l'impronta
#    dei sorgenti non e' quella dell'ultima compilazione (.build-src.sha256, scritta qui dopo ogni build riuscito).
#    Senza impronta (primo giro) vale la data: vecchio se un sorgente e' piu' recente di un binario.
#    guitard_flat non ha piu' una ricetta: si copia com'e'.
ENGINES=(
  "mateq|matfx matape matrec matlisten|*.c *.h build.sh Dockerfile"
  "amsynth|amsynth amsynth_factory.bank|matsynth-light.patch build.sh Dockerfile"
  "dx7|dx7d|dx7d.cpp dexed-patch.sh compat/*.h build.sh Dockerfile"
  "epiano|epianod|epianod.cpp build.sh Dockerfile"
  "guitar|guitard|guitard.cpp guitard_flat_engine.h build.sh Dockerfile"
  "setbfree|setBfree|matsynth-volume.patch build.sh Dockerfile"
  "solina|solinad|solinad.cpp build.sh Dockerfile"
  "mellotron|mellotrond|mellotrond.cpp build.sh Dockerfile"
  "matdrum|matdrumd|matdrumd.cpp matdrum_fx.c matdrum_fx.h ../mateq/*.h build.sh Dockerfile"
)
STAMP=.build-src.sha256

src_files() {  # $1 cartella, $2 pattern -> elenco ordinato dei sorgenti esistenti
  ( cd "$SRC/$1" && for p in $2; do [ -f "$p" ] && echo "$p"; done | sort -u )
}
src_hash() { ( cd "$SRC/$1" && src_files "$1" "$2" | xargs -d '\n' sha256sum | sha256sum | cut -d' ' -f1 ); }

engine_stale() {  # $1 cartella, $2 binari, $3 sorgenti -> 0 se da ricompilare
  local d="$SRC/$1" b s
  for b in $2; do [ -f "$d/$b" ] || return 0; done
  if [ -f "$d/$STAMP" ]; then
    [ "$(cat "$d/$STAMP")" != "$(src_hash "$1" "$3")" ]; return
  fi
  for b in $2; do
    for s in $(src_files "$1" "$3"); do [ "$d/$s" -nt "$d/$b" ] && return 0; done
  done
  return 1
}

STALE=()
for e in "${ENGINES[@]}"; do
  IFS='|' read -r dir bins srcs <<<"$e"
  if engine_stale "$dir" "$bins" "$srcs"; then
    STALE+=("$e")
  elif [ "$DRY" = 0 ] && [ ! -f "$SRC/$dir/$STAMP" ]; then
    src_hash "$dir" "$srcs" > "$SRC/$dir/$STAMP"     # primo giro: binario gia' aggiornato, si fissa l'impronta
  fi
done

if [ "${#STALE[@]}" -gt 0 ]; then
  names="$(for e in "${STALE[@]}"; do echo -n "${e%%|*} "; done)"
  if [ "$DRY" = 1 ]; then
    echo "==> Da ricompilare: $names"
  elif [ "$BUILD" = 0 ]; then
    echo "ATTENZIONE: motori con sorgenti piu' nuovi del binario (copiati come sono, --no-build): $names" >&2
  else
    docker info >/dev/null 2>&1 || { echo "Docker non risponde: serve per ricompilare $names(oppure --no-build)" >&2; exit 1; }
    for e in "${STALE[@]}"; do
      IFS='|' read -r dir bins srcs <<<"$e"
      echo "==> Compilo $dir ($bins)"
      bash "$SRC/$dir/build.sh"
      for b in $bins; do
        case "$b" in *.bank) continue ;; esac
        file "$SRC/$dir/$b" | grep -q 'ARM aarch64' || { echo "$dir/$b non e' un binario aarch64" >&2; exit 1; }
      done
      src_hash "$dir" "$srcs" > "$SRC/$dir/$STAMP"
    done
  fi
else
  echo "==> Motori gia' compilati dai sorgenti attuali"
fi

# ---------------------------------------------------------------------------------------------------------------
# 2. Python: sintassi (qui) e moduli esterni (sul Pi, con lo stesso python3 di startfluid.sh)
echo "==> Controllo Python"
find "$SRC/matsynth_web" -name '*.py' -not -path '*/__pycache__/*' -print0 \
  | xargs -0 python3 -c 'import ast, sys
for f in sys.argv[1:]:
    ast.parse(open(f, encoding="utf-8").read(), f)'
# Exit 255 = ssh non e' riuscito a collegarsi (Wi-Fi, Pi occupato): un nuovo tentativo, poi errore chiaro.
# Altrimenti python3 dice quale modulo manca.
check_py='import importlib, sys
miss = []
for m in ("flask", "flask_socketio", "mido", "rtmidi"):
    try:
        importlib.import_module(m)
    except Exception:
        miss.append(m)
print(" ".join(miss)); sys.exit(3 if miss else 0)'
for try in 1 2; do
  rc=0; miss="$(pi "/usr/bin/python3 -c '$check_py'")" || rc=$?
  [ $rc -ne 255 ] && break
  [ $try -eq 1 ] && { echo "    collegamento SSH al Pi non riuscito, riprovo..." >&2; sleep 3; }
done
case $rc in
  0) ;;
  255) echo "Non riesco a collegarmi al Pi via SSH ($HOST): e' acceso e in rete?" >&2; exit 1 ;;
  3) echo "Sul Pi manca un modulo Python: $miss. Installalo prima" >&2; exit 1 ;;
  *) echo "Controllo dei moduli Python sul Pi fallito (codice $rc)" >&2; exit 1 ;;
esac

# ---------------------------------------------------------------------------------------------------------------
# 3. Copia. Niente --delete: sul Pi restano i dati dell'utente. Niente -p: i permessi li sistema il passo dopo
#    (alcuni .sh nel repo non hanno il bit x). rsync scrive su un file temporaneo e lo rinomina: si possono
#    sostituire anche i binari dei motori in esecuzione.
RSYNC_OPTS=(-rlc --itemize-changes -e "$RSH"
  --exclude=__pycache__ --exclude='*.pyc' --exclude=.git --exclude=venv
  --exclude=last_state.json --exclude=midi_devices.json --exclude='*.log' --exclude='*.bak*'
  --exclude='*.c' --exclude='*.cpp' --exclude='*.h' --exclude='*.patch' --exclude=Dockerfile --exclude=build.sh
  --exclude="$STAMP" --exclude=.dexed-src --exclude=compat --exclude=dexed-patch.sh
  --exclude='*_selftest' --exclude='bench*' --exclude=amsynth/home)
CHANGES="$(rsync -n "${RSYNC_OPTS[@]}" "$SRC/" "$HOST:$DEST/" | grep -v '^\.d' || true)"

if [ "$DRY" = 1 ]; then
  if [ -n "$CHANGES" ]; then echo "==> Verrebbero copiati:"; echo "$CHANGES" | cut -c13-; else echo "==> Sul Pi e' gia' tutto aggiornato"; fi
  exit 0
fi

if [ -n "$CHANGES" ]; then
  echo "==> Copio sul Pi:"; echo "$CHANGES" | cut -c13- | sed 's/^/    /'
  rsync "${RSYNC_OPTS[@]}" "$SRC/" "$HOST:$DEST/" >/dev/null
else
  echo "==> Sul Pi i file erano gia' aggiornati"
fi
pi "cd '$DEST' && chmod 755 *.sh mateq/*.sh 2>/dev/null; chmod 755 mateq/matfx mateq/matape mateq/matrec mateq/matlisten \
  amsynth/amsynth dx7/dx7d epiano/epianod guitar/guitard guitar/guitard_flat setbfree/setBfree solina/solinad mellotron/mellotrond matdrum/matdrumd 2>/dev/null; true"

# ---------------------------------------------------------------------------------------------------------------
# 3b. Wi-Fi sempre sveglio (NetworkManager): vale subito con iw, senza riavviare il servizio (non fa perdere la sessione)
WIFI_CHANGED="$(pi 'set -e; f=~/90-matsynth-wifi-powersave.conf; d=/etc/NetworkManager/conf.d/90-matsynth-wifi-powersave.conf
sudo mkdir -p /etc/NetworkManager/conf.d
if ! cmp -s "$f" "$d"; then sudo install -m 644 -o root -g root "$f" "$d"; echo changed; fi
for w in /sys/class/net/*/wireless; do [ -e "$w" ] || continue; i=$(basename "$(dirname "$w")")
  /sbin/iw dev "$i" get power_save 2>/dev/null | grep -q "on" && sudo /sbin/iw dev "$i" set power_save off && echo changed
done; true')"
[ -n "${WIFI_CHANGED// /}" ] && echo "==> Wi-Fi del Pi: risparmio energetico spento"

# ---------------------------------------------------------------------------------------------------------------
# 4. File di sistema (come install_card.sh / install_network.sh): installati solo se diversi
SYS_CHANGED="$(pi 'set -e; out=""
inst() { cmp -s "$1" "$3" || { sudo install -m "$2" -o root -g root "$1" "$3"; out="$out $3"; }; }
inst ~/90-matsynth-card.rules 644 /etc/udev/rules.d/90-matsynth-card.rules
inst ~/matsynth-card.sh 755 /usr/local/sbin/matsynth-card
inst ~/matsynth-net.sh 755 /usr/local/sbin/matsynth-net
inst ~/matsynth-network.service 644 /etc/systemd/system/matsynth-network.service
case "$out" in *rules*) sudo udevadm control --reload-rules ;; esac
case "$out" in *.service*) sudo systemctl daemon-reload ;; esac
echo "$out"')"
[ -n "${SYS_CHANGED// /}" ] && echo "==> File di sistema aggiornati:$SYS_CHANGED"

# ---------------------------------------------------------------------------------------------------------------
# 5. Verifica: dopo la copia il Pi deve coincidere con il PC
LEFT="$(rsync -n "${RSYNC_OPTS[@]}" "$SRC/" "$HOST:$DEST/" | grep -v '^\.d' || true)"
[ -z "$LEFT" ] || { echo "Dopo la copia sul Pi restano differenze:" >&2; echo "$LEFT" >&2; exit 1; }

# Basta un file non statico cambiato perche' serva il riavvio (Python, motori, startfluid.sh, script)
NEEDS_RESTART="$(echo "$CHANGES" | cut -c13- | grep -vE '^matsynth_web/(static|templates)/' | grep -v '^$' || true)"
[ -n "${SYS_CHANGED// /}" ] && NEEDS_RESTART="${NEEDS_RESTART}x"

if [ "$RESTART" = 0 ]; then
  if [ -n "$NEEDS_RESTART" ]; then
    echo "ATTENZIONE: copiato senza riavvio, ma sono cambiati file che valgono solo dopo il riavvio di matsynth.service" >&2
  fi
  echo "==> Copiato (senza riavvio)"; exit 0
fi
if [ -z "$CHANGES" ] && [ -z "${SYS_CHANGED// /}" ] && [ "$FORCE_RESTART" = 0 ]; then
  echo "==> Niente di cambiato: nessun riavvio (--force-restart per riavviare comunque)"; exit 0
fi

echo "==> Riavvio matsynth.service"
pi "sudo systemctl restart matsynth.service"
PI_IP="$(pi "hostname -I | cut -d' ' -f1")"
for i in $(seq 1 30); do
  code="$(curl -s -m 3 -o /dev/null -w '%{http_code}' "http://$PI_IP:5000/" || true)"
  if [ "$code" = 200 ]; then
    echo "==> Online (http://$PI_IP:5000/) dopo ~$((i*2))s"
    # nessun processo deve girare su un binario sostituito (vuol dire che non e' stato riavviato)
    OLD="$(pi 'for p in /proc/[0-9]*; do l=$(readlink $p/exe 2>/dev/null) || continue; case "$l" in /home/matteo/*"(deleted)") echo "  $l";; esac; done' || true)"
    [ -z "$OLD" ] || { echo "ATTENZIONE: processi ancora sul binario vecchio:" >&2; echo "$OLD" >&2; }
    exit 0
  fi
  sleep 2
done
echo "Il servizio non risponde dopo 60 s: controlla 'journalctl -u matsynth -n 50' sul Pi" >&2
exit 1
