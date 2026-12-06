# Proposta: traccia Tempo (cambi di tempo nel brano)

Stato (2026-12-06): **scritta**, test verdi (Python e JS, sox finto), non provata sul Pi né committata. Il rendering con sox vero e l'ascolto delle giunture sono da fare sul Pi (sezione 7).

## 1. Obiettivo

- Cambiare il tempo lungo il brano: un cambio netto ("dalla battuta 33 a 96") o graduale ("alla battuta 17 scendi da 120 a 100 nel giro di una battuta").
- Una **traccia separata** che si aggiunge da "+ Traccia", come il batterista o una traccia audio.
- Decidere cosa succede alle **clip audio**, che `matape` suona così come sono, in secondi.

Il metro resta uno solo (3/4 o 4/4): i cambi di metro sono un'altra cosa (righello, griglia, batterista).

## 2. Modello

- **Tempo map a gradini** `[{beat, bpm}]`: ordinata, primo punto a beat 0, bpm 30..300 a due decimali, al massimo 1000 punti. Dal punto in poi vale il suo tempo fino al successivo.
- Una **rampa** è una scala di gradini fitti, come i `set_tempo` di un file MIDI. La Linea a snap 1/16 fa 16 gradini in una battuta (120, 118.75… arrotondati a interi nella lane).
- Con i gradini battiti e secondi si convertono **esattamente**: secondi cumulati a ogni gradino e ricerca binaria (`tempo_map.py`, gemello `static/js/tempo_map.js`). Con un solo gradino i conti sono bit per bit quelli di prima (`beat * 60 / bpm`).
- **La traccia c'è** se nel progetto c'è `transport.tempo` (anche con un solo gradino). `transport.bpm` resta e vale come il gradino a beat 0.

Tutto il contenuto (note, clip MIDI, loop, automazioni) è già in battiti e segue la map da solo. La map serve dove compaiono i secondi, e lì `daw_recorder.py` non ha più `beat_duration`: playback, metronomo e preconteggio, timbro del Record, seek, loop, fine del brano ed export audio, Mug-73, export e import MIDI, clip audio.

## 3. Le clip audio

Le clip restano in secondi (`start_s/offset_s/dur_s`), quindi `matape` non cambia. È la modifica della map a riscrivere le clip. Se una modifica tocca delle clip audio, cioè se ne finisce almeno una dopo il primo battito cambiato, si sceglie cosa farne:

| Scelta | Cosa succede | Costo |
| --- | --- | --- |
| **Adatta** (`stretch`) | Ogni clip resta con inizio **e** fine sulle sue battute. La clip si divide nei tratti in cui tempo vecchio e nuovo sono costanti; ogni tratto si rende con sox `tempo r` (r = BPM nuovo / vecchio). | Un calcolo sul Pi, a trasporto fermo |
| **Aggancia alla battuta** (`anchor`) | Ogni clip parte sulla battuta di prima, durata e file uguali. Se finisce oltre l'inizio della successiva si accorcia (Annulla la riporta). | Nessuno |
| **Lascia nei secondi** (`keep`) | Le clip non si toccano: le tracce MIDI si spostano rispetto all'audio. | Nessuno |

Dettagli dell'adattamento (`audio_tracks.warp_plan`, `audio_fx._render_tempo`):

- **Catene.** Clip contigue nel file e sulla timeline, cioè i pezzi di un taglio, si rendono in un file solo: restano contigue e Unisci funziona.
- **Tratti a rapporto 1.** Si copiano senza elaborarli. Una catena tutta a rapporto 1 si sposta soltanto: una rampa alla battuta 17 non tocca l'audio delle battute 1-16, e nemmeno quello dopo la rampa se lì il tempo torna uguale.
- **Giunture.** Ogni tratto si prende con 0,2 s di file in più prima e dopo, si passa a `tempo`, poi si ritaglia esatto in campioni. I campioni si arrotondano sulla fine cumulata, così la somma è la durata giusta; i tratti si concatenano con sox.
- **Rendering uguali.** Stesso file, stessi tratti e stessi rapporti si fanno una volta sola: i loop duplicati non costano N volte.
- **Applicazione.** Map e clip cambiano **insieme a calcolo finito**, in un solo Annulla ("Cambia tempo"). Fino ad allora il brano resta com'era. Rifiutato se nel frattempo cambiano clip o tempo, o parte Play/Record.

Il cambio di BPM del chip è un caso particolare: tutti i gradini moltiplicati per lo stesso fattore, un tratto per catena. Passa dallo stesso codice, e la sezione 16 di `traccia-audio.md` resta valida.

## 4. Interfaccia (Studio)

- **Aggiunta.** "+ Traccia" ha una quarta scelta, **Traccia Tempo**, spenta se la traccia c'è già.
- **Riga fissa sotto il righello** (`studio_tempo.js`). Scorre in orizzontale con il righello e resta in vista scorrendo le tracce.
  - **Chiusa:** la curva con il BPM a ogni cambio. L'intestazione mostra il BPM alla testina.
  - **Aperta** (tocco sul nome o sulla curva): gli strumenti della lane delle automazioni (`auto_lane.js` in modalità attaccata), cioè Seleziona, Matita, Linea, Cancella, Valore fisso, la barra di conferma e Ascolta. Si toglie dalla ✕.
- **Regola della lane Tempo.** Il tempo disegnato **resta** fino al gradino successivo. Le automazioni invece ripristinano il valore di prima: dopo una rampa 120→100 il brano continua a 100.
- **Valori precisi**: pannello "Cambio di tempo" (pulsante con i cursori nell'intestazione della riga, oppure tocco su un gradino con Seleziona). Non blocca la pagina: testina e trasporto restano usabili.
  - Due modi, "Cambio netto" (resta fino al gradino dopo) e "Rampa" (Da/A BPM, durata in battute, passo 1/4, 1/8, 1/16; arriva al valore "A" a fine rampa).
  - Dalla battuta `17`, `17.3`, `17.3.2`; BPM con decimali e −1/+1; un riepilogo in tempo reale dice cosa succedera', o perche' Applica e' spento.
  - In un cambio nuovo posizione e tempi **seguono la testina** finche' non si scrive una battuta (il mirino la riaggancia); un "A BPM" scritto a mano non si sovrascrive.
  - Un gradino toccato si modifica, si sposta cambiando la battuta o si elimina.
- La riga aperta ha 180 px di curva; la linea della testina si vede anche sulla riga Tempo.
- **Scala verticale adattiva:** i tempi usati ±10, almeno 40 BPM.
- **"Fatto"** manda tutta la map (`PUT /api/daw/tempo`); prima, se serve, si sceglie cosa fare dell'audio. La modifica è bloccata durante Play/Record e mentre l'audio si adatta.
- **Chip BPM.** Con la traccia mostra il tempo alla testina. Cambiarlo scala tutto il brano in proporzione (nota nel popover); con clip audio si sceglie come sopra.
- **Waveform.** Si disegna con la map: una clip non adattata che attraversa un cambio di tempo resta giusta sotto le battute.

## 5. API

In [contracts.md](../contracts.md) (1.2, progetto, "Cambio di tempo con l'audio", 7.2):

- `PUT /api/daw/tempo` `{points, audio, expected_revision}`
- `POST /api/daw/tempo/track` `{on, audio?, expected_revision}`
- `POST /api/daw/bpm` `{bpm, audio: keep|anchor|stretch}`
- `get_state.tempo`

Import MIDI: un file con cambi di tempo **non è più rifiutato** e diventa la traccia Tempo. Export MIDI: un `set_tempo` per gradino.

## 6. Limiti noti

- **Artefatti che si sommano.** Ogni adattamento parte dai file attuali, quindi più adattamenti di fila sommano artefatti. Per ritoccare una rampa conviene Annulla e rifarla (il popup lo dice). Miglioria possibile: ricordare per ogni clip il file originale e rendere sempre da lì.
- **Rapporti forti.** Oltre circa 0,7-1,4 l'algoritmo di sox si sente (come per il cambio di BPM).
- **Spostamenti senza ricalcolo.** Una clip adattata e poi spostata in un'altra zona di tempo non si ricalcola da sola.
- **Mug-73.** Riceve il tempo ogni 0,3 s: su rampe molto strette segue a scatti, e i resync del battito lo riallineano.
- **Batterista.** L'umanizzazione usa il tempo all'inizio della clip; quanto "tiene" un suono si calcola al tempo del brano (beat 0).
- **Metro.** Resta uno solo.

## 7. Da provare sul Pi

- Tempi di calcolo e RAM di una rampa di una battuta (16 tratti) su una traccia di 3-4 minuti, e di un cambio di BPM su 8 tracce.
- Ascolto delle giunture fra tratti in una rampa: voce, chitarra, batteria. Se si sentono, alternativa: `rubberband --timemap` in un passaggio solo, ma è un pacchetto in più e pesa di più sulla CPU.
- Metronomo, preconteggio e Record su una rampa, Mug-73 che segue, export audio e MIDI riaperto con i cambi.
- Nessun xrun durante il calcolo (gira con `nice 19`, a trasporto fermo).
