#!/bin/bash
# Uso: bash .claude/skills/new-engine/scripts/scaffold.sh <chiave> <Etichetta> [<prefisso CSS>]
#   es.: scaffold.sh strings "String Ensemble" st
# Copia i file di Solina (daemon, backend, pannello, test) con i nomi cambiati. NON tocca file esistenti e NON
# collega nulla (engines.py, app.py, ecc.): dopo, segui SKILL.md e lancia check_engine.sh. Da lanciare dalla radice.
set -eu
key="${1:?chiave}"; label="${2:?etichetta}"; sigla="${3:-${key:0:2}}"
cd "$(dirname "$0")/../../../.."
Key="$(printf '%s' "${key:0:1}" | tr a-z A-Z)${key:1}"
W=home/matteo/matsynth_web
[ -e "$W/$key.py" ] && { echo "la chiave '$key' coincide con un modulo esistente ($W/$key.py): scegline un'altra"; exit 1; }
# nomi di classi e tipi (SolinaState, class Solina, Solina g_synth) con la chiave; il resto ("Solina" mostrato) con l'etichetta
sub() { sed -e "s/SolinaState/${Key}State/g" -e "s/class Solina/class $Key/g" -e "s/^Solina g_synth/$Key g_synth/" \
    -e "s/solina/$key/g" -e "s/Solina/$label/g" -e "s/SOLINA/${key^^}/g" -e "s/\.ep\.sl/.ep.$sigla/g" "$1"; }
put() {                       # put <da> <a>
    [ -e "$2" ] && { echo "esiste, salto: $2"; return; }
    mkdir -p "$(dirname "$2")"; sub "$1" > "$2"; echo "creato: $2"
}
mkdir -p "home/matteo/$key"
put home/matteo/solina/solinad.cpp   "home/matteo/$key/${key}d.cpp"
put home/matteo/solina/build.sh      "home/matteo/$key/build.sh"
put home/matteo/solina/Dockerfile    "home/matteo/$key/Dockerfile"
for f in params link presets; do put "$W/solina_$f.py" "$W/${key}_$f.py"; done
put "$W/static/js/solina_panel.js"   "$W/static/js/${key}_panel.js"
put tests/test_solina_link.py        "tests/test_${key}_link.py"
put tests/test_solina_presets.py     "tests/test_${key}_presets.py"
put tests/js/solina_panel.test.js    "tests/js/${key}_panel.test.js"
chmod +x "home/matteo/$key/build.sh"
echo
echo "Fatto. Da rivedere a mano: CONTROLS/PRESETS in ${key}_params.py, i CC in ${key}d.cpp, i gruppi in ${key}_panel.js,"
echo "il DSP (render), le chiavi lang e il CSS (.ep.$sigla in live.css). Poi: bash .claude/skills/new-engine/scripts/check_engine.sh $key"
