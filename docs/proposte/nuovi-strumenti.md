# Nuovi strumenti per MatSynth (Pi Zero 2 W)

Stato: piano approvato il 2026-12-08, da implementare.

## Ordine

| # | Strumento | Cosa aggiunge | Base | Peso stimato | Lavoro |
|---|---|---|---|---|---|
| 1 | Piano elettrico (Rhodes) | dinamica più viva di un SF2, tremolo, overdrive | mda ePiano (C++) | molto basso | piccolo |
| 2 | FM tipo DX7 | suoni SysEx DX7 | motore di Dexed (Synth_Dexed, `home/matteo/dx7/dx7d.cpp`, 2026-12-10): 12 voci, motore MkI; 1024 voci di fabbrica ROM + VRC (`tools/get_dx7_banks.sh`) | sul PC ~1% di un core per 8 note, ~3% per 16 | fatto in locale, da provare sul Pi |
| 3 | Multieffetto (phaser, chorus, delay, drive) | effetti per strumenti e ingresso audio | DSP proprio, come `mateq` | basso | medio |
| 4 | Accordatore | uso sul palco, ingresso JACK | da zero | quasi nullo | piccolo |
| 5 | Basso TB-303 | slide e accento | Open303 | molto basso | medio |
| 6 | String machine (Solina) | tappeti | DSP proprio (`home/matteo/solina/solinad.cpp`, scelto il 2026-12-09 al posto di jpcima: nessuna dipendenza, ~1% di un core su x86) | molto basso | fatto in locale, da provare sul Pi |
| - | Mellotron (nastri M400/MkII) | archi, flauto, coro, ottoni a nastro | DSP proprio (`home/matteo/mellotron/mellotrond.cpp`), campioni fuori dal repo | da misurare sul Pi (RAM dei nastri) | in sviluppo (2026-12-23) |
| 7 | Chitarre classica ed elettrica | due strumenti separati: 6 corde, strum da accordo, legato/slide, armonici, palm mute, bending; elettrica con pickup, drive e cabinet | DSP proprio (`home/matteo/guitar/guitard.cpp`, un programma con `--model`, due processi), approvato il 2026-12-12 | sul Pi (A53, 6 corde tenute): classica 1,8-2,0% di un core (versione senza tocchi, oggi `guitard_flat_engine.h` dentro guitard, tocco "Nessuno"; quella nuova con i tocchi e la dinamica sul timbro costa circa 3 volte di piu': ~0,7% contro 0,25% sul PC, da misurare sul Pi), elettrica 3,3-4,0%; intonazione entro 0,6 cent | fatto in locale, da provare sul Pi |

Si parte dal piano elettrico, che fa da modello per gli altri strumenti.

## Integrazione

- Ogni strumento è un piccolo programma con uscita JACK e una propria porta MIDI ALSA, come `mug73d`.
- Non usare la strada dell'organo (`a2jmidid` + "Midi Through"): un secondo strumento riceverebbe le stesse note senza un canale o una porta separati.
- Attivazione singola da `last_state.json`, come `"mug73"` e `"organ"`.

## Esclusi

ZynAddSubFX e Yoshimi (CPU e RAM), Guitarix (troppo pesante, ed e' un simulatore d'ampli: al suo posto `guitard`), pianoforti SFZ grandi (512 MB), amsynth (doppia in gran parte Mug-73).

## Da verificare prima di implementare

- Pesi in tabella: stime, non misure. Misurare RAM e CPU libere sul Pi con FluidSynth, Mug-73 e organo accesi.
- Licenze e stato dei sorgenti: non controllati.
