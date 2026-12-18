#!/bin/bash
# Uso: bash .claude/skills/new-engine/scripts/check_engine.sh <chiave>   (es. solina)
# Confronta i punti di aggancio di un motore nuovo con quelli di Solina (il modello): elenca i file in cui
# Solina compare e <chiave> no. Da lanciare dalla radice del repo.
set -u
key="${1:?uso: check_engine.sh <chiave>}"
ref="${2:-solina}"
cd "$(dirname "$0")/../../../.." || exit 1
excl=(--exclude-dir=graphify-out --exclude-dir=.git --exclude-dir=__pycache__ --exclude-dir=node_modules --exclude-dir=.claude)
files_ref=$(grep -rIli "${excl[@]}" -e "$ref" . | grep -v "/$ref/" | grep -v "${ref}_" | sort)
missing=0
for f in $files_ref; do
    if ! grep -qi -- "$key" "$f"; then
        echo "MANCA  $f"
        missing=$((missing + 1))
    fi
done
for f in "home/matteo/$key" "home/matteo/matsynth_web/${key}_params.py" "home/matteo/matsynth_web/${key}_link.py" \
         "home/matteo/matsynth_web/${key}_presets.py" "home/matteo/matsynth_web/static/js/${key}_panel.js" \
         "tests/test_${key}_link.py" "tests/test_${key}_presets.py" "tests/js/${key}_panel.test.js"; do
    [ -e "$f" ] || { echo "MANCA  $f (da creare)"; missing=$((missing + 1)); }
done
for k in engines.py:PROCESSES jack_routes.py:ON_DEMAND fx_link.py:SOURCE_KEYS mixer_link.py:ENGINE_KEYS; do
    f="home/matteo/matsynth_web/${k%%:*}"
    grep -q "${k##*:}.*'$key'" "$f" || echo "ELENCO $f: '$key' non in ${k##*:}"
done
grep -q "$key" .gitignore || echo "MANCA  .gitignore: home/matteo/$key/${key}d"
echo "Controllo finito: $missing punti mancanti rispetto a $ref."
