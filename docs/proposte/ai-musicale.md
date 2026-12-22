# Proposta: AI musicale in MatSynth

Stato (2026-12-22): **piano**. Le fasi sono in ordine di consiglio, ma ognuna si può fare da sola (tranne la fase 0, che serve a quasi tutte). Decisioni da prendere nella sezione 6.

**Scelta dell'utente (2026-12-22): si parte dalla "Band dal vivo"**, che concretizza le fasi 1, 4 e 7. Suono la tastiera MIDI, il tempo lo tiene la band, gli accordi vengono da tutta la tastiera, e lui risponde con una frase quando mi fermo. Il piano dettagliato è in [band-dal-vivo.md](band-dal-vivo.md). Fase A (prova di fattibilità) scritta: `chord_live.py`, `bassist.py`, `band_player.py`, `tools/band_bench.py`.

## 1. Obiettivo

Funzioni "intelligenti" che aiutano mentre si suona o si prepara un brano, senza togliere controllo:

- un accompagnamento che **ascolta** come suono e reagisce;
- un brano che si **analizza da solo** e propone le impostazioni giuste (batterista, effetti, mix);
- lavori pesanti (trascrizione, generazione) **fuori dal Pi**, sul PC o in rete.

### Tre tipi di funzione

| Tipo | Come si comporta | Regola |
| --- | --- | --- |
| **Tempo reale** | agisce mentre suono, senza chiedere | non scrive niente nel brano, cambia solo come suona adesso; si spegne con un tocco |
| **Analizza → propone** | calcola, mostra le proposte, io accetto o scarto | niente cambia da solo: anteprima, "Applica" per voce o tutte, **un solo Annulla** |
| **Lavoro lungo** | lo lancio e torno dopo | gira sul PC (o in rete); il Pi riceve il risultato come traccia nuova |

### Fuori da questo piano

| Cosa | Perché |
| --- | --- |
| Modelli di rete neurale sul Pi | Pi Zero 2 W: 512 MB, ~80 MB liberi con Matdrum in Statica. Un runtime ML (onnxruntime, tflite) da solo ne prende 20-40. Sul Pi solo regole, statistica e tabelle imparate prima sul PC |
| Comandi vocali | riconoscimento vocale troppo pesante per il Pi; poco utile col dito già sullo schermo |
| Generazione di audio (MusicGen e simili) | fuori dallo scopo: qui si genera MIDI e si scelgono parametri |

## 2. Cosa c'è già (verificato il 2026-12-22)

| Cosa | Dove | Serve a |
| --- | --- | --- |
| Il batterista legge il brano dalle note: energia per battuta, sezioni nuove (`changes`), sezioni più piene (`lifted` = ritornelli), stacchi, vuoti, colpi d'insieme, finale | `drum_follow.py` (`SongContext`, `build`, `_sections`) | fase 2 parte da qui |
| Batterista con slider Dinamica, Fill, Rullatine, Ghost, piano dei fill | `drummer.py` (`fill_plan`), `drummer_clips.py` | fase 1 muove questi slider |
| Accordi del brano per il Leggio (tutto il brano / principali) | Leggio, lato JS (Leggio accordi + "Suono io") | fasi 2, 3, 4 |
| Mano destra a tempo: accordi → strum, 14 stili, segue la batteria | `strum.py`, `strum_styles.py`, `strum_clock.py` | fasi 3, 4 |
| Ascolto dell'ingresso sulla traccia audio armata, con i suoi effetti | matape direct (ascolto all'armo audio) | fasi 1, 3 |
| Giro dei meter e carico del Pi nella barra alta | `meter.py`, `meter_map.py`, `sys_load.py` | fase 0: i dati di ascolto viaggiano sullo stesso giro |
| Export audio del brano | `audio_export.py` | fase 5 |
| Tempo map, metro e cambi di metro | `tempo_map.py`, `meter.py` | fasi 2, 6 |
| Proposta di un worker sul PC che interroga il Pi | [separa-strumenti.md](separa-strumenti.md) | fase 8 usa lo stesso worker |
| Misura livelli dei motori | `tools/engine_levels.py` | fase 5 |

## 3. Regole comuni a tutte le fasi

### Ottimizzatore (Pi Zero 2 W)

- **Mai nel percorso audio.** L'analisi audio in tempo reale sta nel processo DSP che vede già l'ingresso (in fase 0 si decide quale tra matape e matfx), su un buffer a parte, **un blocco sì e N no**. Niente processi nuovi sempre accesi.
- **Python: solo libreria standard**, come `drum_follow.py`. Niente numpy/scipy sul Pi se non ci sono già.
- **Modelli = tabelle.** Quello che si "impara" (probabilità delle note del basso, groove, tag dei preset) si calcola sul PC e arriva al Pi come JSON di pochi KB.
- **Caricati a richiesta**, come i motori (`engines.py`): se una funzione è spenta, non occupa RAM né CPU.
- **Budget per fase**: CPU in più misurata sul Pi da Claude (xrun, % core) prima di dire "fatto" ([pi-measurement.md](../pi-measurement.md)). Tetto indicativo: +3% di un core per una funzione in tempo reale, 0 xrun in 10 minuti con il carico tipico.

### Tecnico del suono

- In tempo reale **niente salti**: ogni parametro mosso dall'AI passa per una rampa (almeno 1-2 battute) e cambia **sui confini musicali** (battuta, movimento), mai a metà.
- I ritardi di analisi (100-200 ms) si nascondono **quantizzando la reazione** al movimento successivo, non inseguendo l'ultimo campione.
- Ogni proposta di mix si ascolta **A/B a volume compensato** prima di applicarla, altrimenti "più forte" sembra sempre "meglio".

### UI/UX

- Un **simbolo comune** per "qui sta agendo l'AI": un alone che respira sugli slider mossi da lei, con il valore "fantasma" accanto al mio. Toccando lo slider lo riprendo io, e l'alone si spegne su quello slider fino a nuovo tocco.
- Le proposte stanno in **un pannello Proposte unico**: schede grandi col dito, "Ascolta", "Applica", "Scarta", "Applica tutte", un solo Annulla.
- Tutto si usa col dito (bersagli ≥44 px) e col mouse.

## 4. Fasi

### Fase 0 · Fondamenta (serve a 1, 3, 5, 6)

**Tipo:** infrastruttura.

- **Ascolto dell'ingresso**: nel processo DSP, per l'ingresso della traccia armata (o un ingresso scelto), ogni ~40 ms un pacchetto con:
  - livello (RMS) e picco;
  - attacchi (flusso spettrale → onset) e densità degli attacchi;
  - cromagramma a 12 note (per la fase 3, calcolato solo se serve).
- Il pacchetto viaggia sul **giro dei meter già esistente**, niente canale nuovo.
- **Ascolto della tastiera MIDI**: stessa cosa dalle note live (velocity media, densità, registro). Costa zero e funziona anche senza ingresso audio.
- **Pannello Proposte** comune + meccanismo "un Annulla per un gruppo di modifiche" (riusare quello della selezione multipla / Studio batch).

**Ottimizzatore:** FFT piccola su segnale ridotto (mono, ~12 kHz, 1024 punti) solo quando una funzione la chiede; RMS e onset quasi gratis. Da misurare sul Pi.
**Pronta quando:** in Impostazioni si vede un indicatore "sto ascoltando" che si muove con la chitarra e con la tastiera; CPU misurata.

---

### Fase 1 · Batterista che ascolta ⭐

**Tipo:** tempo reale.

- Il livello e la densità di come suono muovono **Dinamica, Fill, Rullatine, Ghost** del batterista.
  - Suono più forte e fitto → il batterista cresce, più ghost, fill più pieni.
  - Mi fermo su un accordo tenuto → piatto lasciato suonare, niente fill.
  - Stacco secco → stacco anche lui sul movimento dopo.
- Uno slider **"Quanto ascolta"** (0 = come oggi, 100 = segue tutto) e i **limiti** min/max per ogni slider, così non va mai sopra o sotto un certo livello.
- Fonte scelta: ingresso audio, tastiera MIDI, o tutte e due.
- (Dopo) **"Fissa quello che ha fatto"**: scrive nella traccia del batterista le scelte dell'ultima esecuzione, con un Annulla.

**Tecnico del suono:** media mobile lunga (2-4 battute) per la dinamica, così una nota forte non fa esplodere tutto. Densità misurata rispetto al tempo del brano (attacchi per movimento, non al secondo).
**UI/UX:** alone che respira sugli slider mossi; un piccolo "VU" di quanto suono accanto a "Quanto ascolta".
**Ottimizzatore:** solo RMS + onset della fase 0, regole in Python sul giro dei meter, nessun processo nuovo.
**Pronta quando:** suonando piano e poi forte sullo stesso giro, il batterista cambia carattere in 1-2 battute, senza scatti; 0 xrun.

---

### Fase 2 · Analisi del pezzo → impostazioni

**Tipo:** analizza → propone (l'analisi si fa una volta, il risultato poi agisce in riproduzione).

- Quando apro un brano, o con "Analizza", ricava dalle tracce MIDI:
  - **mappa delle sezioni** (strofa/ritornello/ponte/intro/finale), estendendo `SongContext` (`changes`, `lifted`) con il riconoscimento delle ripetizioni;
  - **tonalità**, accordi principali (dal Leggio), tempo e metro già noti, **carattere** (lento/medio/veloce, pieno/vuoto).
- Propone, per sezione:
  - stile del batterista, fill ai cambi, crash all'ingresso del ritornello, dinamica che cresce;
  - riverbero più lungo sui brani lenti, chorus sulle ballad, drive sul rock, kit adatto;
  - strum: stile della mano destra per sezione.
- La **mappa si vede sopra la timeline** di Studio: fasce colorate per sezione, che sposto o rinomino col dito. Le proposte si legano alla sezione, non alla battuta: se sposto il confine, si spostano con lei.

**Tecnico del suono:** le scelte vengono da una tabella "carattere → impostazioni" scritta a mano e tarata a orecchio (come i batteristi), non da un modello opaco. Cambi di effetto con rampa a cavallo della sezione.
**UI/UX:** mappa a fasce con animazione d'ingresso quando l'analisi finisce; ogni proposta ha "Ascolta da qui".
**Ottimizzatore:** pochi secondi di Python su un brano tipico, una volta sola, a priorità bassa; risultato salvato nel progetto.
**Pronta quando:** su 5 brani di prova la mappa coincide con le sezioni vere almeno nell'80% dei confini; le proposte applicate si annullano con un tocco.

---

### Fase 3 · Accordi dall'audio

**Tipo:** tempo reale.

- Suono la chitarra vera, il Pi riconosce l'accordo dal cromagramma (fase 0) confrontandolo con modelli di accordo (maggiore, minore, 7, sus, dim…), con un filtro che evita i salti (l'accordo cambia solo se resta stabile per ~1 movimento).
- L'accordo va:
  - al **Leggio**, in evidenza;
  - allo **strum** e al **bassista** (fase 4), che cambiano accordo **sul movimento successivo**.
- Se il brano ha già gli accordi scritti, li usa come "suggerimento": a parità, vince l'accordo atteso.

**Tecnico del suono:** pesare di più le note basse per la fondamentale; ignorare i primi ~30 ms dopo l'attacco (il rumore della plettrata sporca il cromagramma).
**UI/UX:** nel Leggio, accordo riconosciuto grande con barra di "sicurezza"; se è incerto, è grigio e non comanda l'accompagnamento.
**Ottimizzatore:** FFT solo con la funzione accesa; confronto con ~48 modelli = poche centinaia di moltiplicazioni ogni 40 ms.
**Pronta quando:** sulle 24 triadi suonate a chitarra almeno il 90% è riconosciuto entro un movimento a 100 BPM.

---

### Fase 4 · Bassista

**Tipo:** tempo reale (come il batterista).

- Nuovo modulo gemello di `drummer.py`: legge **gli accordi** (dalla traccia, dal Leggio o dalla fase 3) e **la cassa del batterista**, e suona una linea di basso.
- Stili: fondamentale-quinta, ottave, walking, pedale, funk/sedicesimi, ballad (note lunghe), e quelli dei batteristi nuovi (shuffle, tango…).
- La parte "imparata": tabelle di probabilità (quale nota scegliere, quando anticipare l'accordo, note di passaggio) **calcolate sul PC** da un corpus di MIDI di basso, caricate come JSON.
- Suono: programma di basso FluidSynth (o un motore nostro più avanti). Slider come il batterista: Movimento, Anticipi, Note di passaggio, Dinamica.

**Tecnico del suono:** cassa e basso allineati sui colpi forti (stessa griglia del batterista); registro limitato (E1-G3) per non coprire chitarra e piano.
**UI/UX:** pannello con gli stessi codici visivi del batterista (pad, alone sugli slider), un mini-manico che mostra la nota suonata.
**Ottimizzatore:** una voce monofonica, logica come il batterista: carico trascurabile; tabelle < 50 KB.
**Pronta quando:** su un giro I-vi-IV-V e su un blues la linea suona "da bassista" a orecchio, con cassa e basso a fuoco.

---

### Fase 5 · Mix assistito

**Tipo:** analizza → propone.

- Su richiesta, ascolta 20-30 s del brano (render con `audio_export.py`, a priorità bassa) e ogni traccia per conto suo.
- Propone cose concrete:
  - "basso e cassa si coprono a ~80 Hz: −3 dB lì sul basso?";
  - "il piano è 6 dB sopra il resto";
  - "riverbero troppo lungo per questo tempo".
- Le proposte diventano modifiche a **volumi della Console** e **EQ peq del rack/traccia**, con A/B a volume compensato.

**Tecnico del suono:** spettro per bande in terzi d'ottava per traccia, confronto tra tracce per trovare dove si coprono; livelli di riferimento presi dalla taratura dei motori (`tools/engine_levels.py`).
**UI/UX:** spettri delle tracce sovrapposti con la zona di conflitto che pulsa; "Applica" sposta davvero la manopola nel rack, così si vede cosa è cambiato.
**Ottimizzatore:** render e FFT offline, a priorità bassa, mai durante la riproduzione; in alternativa sul PC col worker della fase 8.
**Pronta quando:** su un brano volutamente "sporco" le proposte trovano i 3 problemi messi apposta.

---

### Fase 6 · Coach di tempo e Quantizza col groove

**Tipo:** tempo reale leggero (coach) + propone (quantizza).

- **Coach**: mentre suono sul click o sul batterista, misura l'anticipo/ritardo per movimento. Nel Leggio: "sei avanti di 15 ms sul 4"; a fine take un riepilogo con la curva.
- **Quantizza col groove**: invece di appiattire sulla griglia, tiene lo swing che ho, o prende il groove da una traccia di riferimento o dal batterista scelto. Con "Forza" 0-100%.

**Tecnico del suono:** confronto sugli attacchi (onset), non sull'inizio della nota MIDI in uscita; compensare la latenza dell'ingresso misurata.
**UI/UX:** puntini davanti/dietro la linea del movimento, verdi vicino, arancio lontano.
**Ottimizzatore:** dati già presenti (note registrate, onset fase 0); quantizza è una funzione pura come le altre di Studio.

---

### Fase 7 · Risposta alle frasi

**Tipo:** tempo reale.

- Suono una frase sulla tastiera MIDI. Quando smetto (pausa di ~1 movimento), lui risponde con una variazione nel mio stile, sullo strumento che scelgo.
- Modello: catena di Markov a ordine variabile sulle mie note (altezza, durata, posizione nella battuta), imparata mentre suono, rispettando tonalità e accordo correnti.
- Manopole: "Quanto mi copia" (fedele ↔ inventa), lunghezza della risposta.

**UI/UX:** la risposta appare come note colorate diverse sul piano roll/Leggio mentre suona.
**Ottimizzatore:** pochi KB di tabelle, calcolo in millisecondi.

---

### Fase 8 · Lavori sul PC

**Tipo:** lavoro lungo. Usa lo stesso worker sul PC di [separa-strumenti.md](separa-strumenti.md) (il PC interroga il Pi, scarica, elabora, rimanda).

- **Audio → MIDI**: una clip audio (chitarra, voce, piano) diventa una traccia MIDI su cui cambiare strumento (Basic Pitch o simile).
- **Separa strumenti**: come da proposta esistente.
- **Continua la traccia**: un modello generativo MIDI propone 4 varianti per le battute vuote o per una parte; le ascolto e ne scelgo una.
- **Allenamento delle tabelle** delle fasi 4 e 7 dai corpus MIDI.

**Ottimizzatore:** sul Pi solo l'invio della clip e la ricezione del risultato.

---

### Fase 9 · Suono a parole (opzionale, serve internet)

**Tipo:** analizza → propone.

- Scrivo "pad caldo anni '80 con un po' di movimento" → arrivano i parametri DX7/Solina/amsynth/epiano e la catena effetti, da ascoltare e applicare.
- Vale anche per il mix: "più aperto e meno fangoso" → proposte EQ/riverbero.
- Funziona con l'API di Claude: il Pi manda **solo** la frase e l'elenco dei parametri del motore (nomi, intervalli, unità), riceve un JSON di valori. Nessun audio inviato.
- Senza rete: ricerca per etichette tra i preset esistenti (tag calcolati una volta sul PC).

**Ottimizzatore:** una richiesta HTTP, pochi KB; nessun carico sull'audio.
**Da decidere:** chiave API e dove salvarla, se l'utente vuole dipendere dalla rete.

## 5. Ordine consigliato e dipendenze

| Ordine | Fase | Dipende da | Peso sul Pi |
| --- | --- | --- | --- |
| 1 | 0 · Fondamenta | — | basso (da misurare) |
| 2 | 1 · Batterista che ascolta | 0 | trascurabile |
| 3 | 2 · Analisi del pezzo | — (usa `drum_follow.py`) | solo all'analisi |
| 4 | 3 · Accordi dall'audio | 0 | basso, solo se accesa |
| 5 | 4 · Bassista | 3 (o accordi scritti) | trascurabile |
| 6 | 5 · Mix assistito | 0 | solo all'analisi |
| 7 | 6 · Coach e groove | 0 | trascurabile |
| 8 | 7 · Risposta alle frasi | — | trascurabile |
| 9 | 8 · Lavori sul PC | worker separa-strumenti | nessuno |
| 10 | 9 · Suono a parole | rete + API | nessuno |

La fase 2 non dipende dalla 0 e si può fare anche per prima.

## 6. Decisioni aperte

1. Da quale fase partire (consiglio: 0 + 1, oppure 2 se si vuole qualcosa senza toccare il DSP).
2. Fase 0: l'analisi dell'ingresso va in matape o in matfx? Da decidere leggendo chi vede l'ingresso armato.
3. Fase 1: "Fissa quello che ha fatto" subito o dopo?
4. Fase 4: suono del basso da FluidSynth o motore nostro?
5. Fase 9: va bene dipendere da internet e da una chiave API?

