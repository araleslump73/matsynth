#!/bin/sh
# Modifiche di MatSynth ai sorgenti di Synth_Dexed (cartella src), idempotenti: le applica build.sh.
# Inviluppo: una nota che riusa una voce ancora sonora (polifonia piena, code lunghe, pedale) ripartiva da zero di
# colpo e si sentiva un click. Sul DX7 l'inviluppo riparte dal livello in cui si trova: qui lo stesso.
set -e
cd "$1"
grep -q 'MatSynth: riparte' env.cpp || {
    grep -q '^  level_ = 0;$' env.cpp
    sed -i 's|^  level_ = 0;$|  // level_ = 0;  MatSynth: riparte dal livello attuale, come il DX7 (niente click rubando una voce)|' env.cpp
}
grep -q 'int32_t level_ = 0;' env.h || {
    grep -q '^    int32_t level_;$' env.h
    sed -i 's|^    int32_t level_;$|    int32_t level_ = 0;|' env.h
}
