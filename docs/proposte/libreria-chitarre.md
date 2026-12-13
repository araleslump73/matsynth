# Libreria Chitarre: un solo "ambiente" con le chitarre migliori, leggero sul Pi

## Contesto
Oggi lo strumento Chitarra ha la Classica (guitard, sintesi) e le 8 GM di MatSynth_Eq.sf2. Sul Pi ci sono altre
~50 chitarre sparse in 12 SoundFont (Timbres of Heaven 376 MB, SGM v2.01 309 MB, FluidR3, GeneralUser, GMExtBank,
SC-55, Merlin...), raggiungibili solo cambiando tutto il banco; in piu' su Meta-open-sound ci sono Nylon (348) e
Acciaio (375) campionati veri, CC0. L'utente vuole un unico ambiente che racchiuda tutto, che suoni come una chitarra
vera, ottimizzato per **CPU e memoria** del Pi Zero 2 W (~110 MB liberi; FluidSynth con dynamic-sample-loading).

Approccio scelto: **libreria compilata `MatGuitars.sf2`** (come i kit AVL: script sul PC, file in una sottocartella
riservata, caricato come secondo font accanto al banco), preceduta da una **prova d'ascolto alla cieca** in cui
l'utente sceglie 8-12 modelli in tutto.

## Fase 1 — Prova d'ascolto (solo PC, Pi non toccato) ← si parte da qui
- Copiare dal Pi nello scratchpad i SoundFont con chitarre (solo lettura sul Pi, scp) e scaricare i set Meta
  (ogg + .sfz, verifica SHA256SUMS) in una cartella dedicata.
- Meta -> SF2 provvisorio per la prova (un campione per nota, prima posizione, 3 dinamiche a soglia, nessun loop: qui
  conta il suono, non la memoria).
- Script `tools/guitar_shootout.py`: per ogni candidato rende con FluidSynth offline (48 kHz) tre clip uguali per
  tutti: arpeggio, strum di accordi (strum.py, ~25 ms), nota lunga + legato; livello pareggiato in LUFS, mp3/opus.
  Misura e annota per ogni preset la RAM dei suoi campioni (somma dei campioni usati dalle zone).
- Categorie e candidati (dall'elenco phdr del Pi): Classiche (Nylon di MatSynth, FluidR3, GMExt, SC-55, Merlin,
  ToH Solo/Velo, SGM, Meta Nylon, guitard Classica resa con guitar_test), Acustiche acciaio (ToH, SGM, FluidR3, Rover,
  Dobro, 12 corde, Meta Acciaio), Elettriche pulite (Jazz/Clean/Strat/Twangster/Harmony Rocket/Chorus), Crunch e
  distorte (Overdrive, Distortion, Rock Rhythm 1/2, Dist Rhythm, Power, Destroyer), Speciali (ukulele, mandolino,
  hawaiian, muted, funk, armonici, feedback, rumori).
- Pagina d'ascolto (artifact privato con i file audio): per categoria i candidati con nomi nascosti (A, B, C...),
  stelle/voto e "tieni", rivelazione dei nomi alla fine, riepilogo da copiare. L'utente sceglie 8-12 modelli.
- Licenze: controllare per i preset vincenti (Timbres, SGM) che si possano rimettere in un altro file per uso personale;
  il file generato non va su GitHub.

## Fase 2 — `tools/make_mat_guitars.py` -> `MatGuitars.sf2`
- Copia i preset scelti (campioni, zone, generatori, modulatori) dai SoundFont d'origine + i Meta; mappa fissa
  categoria -> banco/programma; livelli pareggiati con render FluidSynth (come make_avl_kits) -> `level` per modello.
- **Memoria**: campioni mono 16 bit; code lunghe -> ~1-1,5 s veri + loop di pochi periodi + decadimento
  dell'inviluppo misurato sul campione intero (confronto alla cieca loop vs intero sui Meta); tetto per modello
  (obiettivo ≤ ~15-20 MB), stampato dallo script. Niente SF3.
- **CPU**: una voce per nota (strati di velocity a soglia, niente crossfade, niente stereo doppio), exclusiveClass
  per corda, rilascio breve; corde reali del router -> ≤ 6 voci per parte.

## Fase 3 — Server e interfaccia
- `guitar_fonts.py` sul modello di `drum_kits.py` (SUBDIR `guitars`, file, banco riservato della parte); app.py lo
  carica dopo il banco e il kit (`_FONTS_LOCK`), `SF2_RESERVED += guitars`, `bank_font_id`/`kit_font_ids` lo ignorano;
  `drum_kits.select_command` (unico punto: app.py:707, 1211, midi_router:682) manda le parti del banco riservato al
  font delle chitarre (`guitar_sf_id` passato al router come `drum_sf_id`).
- `strum.is_guitar_part`: vale anche il banco riservato -> strum e corde reali per tutti i modelli.
- `guitar_models.js`: modelli con `bank`, `level`, `category`; `modelOf`/`plan` usano `m.bank`. `guitar_panel.js` /
  `guitar.css`: selettore a categorie (grafica wow, comodo col dito), Classica di guitard dentro la libreria; file
  assente -> modelli spenti con avviso. it/en.json, docs/contracts.md, test (test_strum, guitar_models.test.js,
  instrument_picker.test.js, select_command).

## Verifica
1. Fase 1: clip ascoltabili, livelli pareggiati (LUFS stampati), pagina che funziona col dito e col mouse.
2. Fase 2: RAM per modello stampata; confronto alla cieca loop vs intero.
3. Fase 3: pytest + node --test; screenshot del selettore.
4. Pi (deploy solo su richiesta, sessione Studio vuota): `free -m` e RSS di fluidsynth con 1, 2, 3 modelli in uso;
   CPU e xrun di JACK durante strum ripetuti, confronto con la Nylon GM attuale; poi ascolto dell'utente.
