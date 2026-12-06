# Proposta: traccia audio nel sequencer

Stato (2026-12-03): **P1a installata sul Pi** (sezione 11); **più clip per traccia, tracce in Studio, strumenti e registrazione scritti ma non ancora installati** (sezione 13).

`plan.md` elenca "Registrazione audio USB, waveform audio, mixdown audio" tra i non-obiettivi: approvare questa proposta cambia quella scelta.

## 1. Obiettivo

- Avere **più tracce audio** nel sequencer, fin dalla prima versione.
- Registrare in una traccia del sequencer quello che arriva dalla scheda audio USB (chitarra, basso, microfono, uno strumento con la sua scheda).
- **Caricare in una traccia un file audio** (WAV o MP3), per esempio una base.
- Riascoltare l'audio a tempo con le tracce MIDI.
- Funzionare con **qualsiasi scheda USB con ingressi**. La FANTOM è il primo caso di prova, non un caso speciale.
- Stare nei limiti del Pi Zero 2 W, soprattutto di RAM.

### Rimandato, non escluso

Queste funzioni non sono nella prima versione, ma **l'intenzione è aggiungerle in seguito**. La prima versione non le deve precludere:

| Funzione | Cosa predisporre da subito |
| --- | --- |
| Effetti sull'audio | `matape` ha porte JACK proprie: un effetto si inserisce come fa oggi `mateq` |
| Adattamento al cambio di tempo (time stretch) | ogni file salva il BPM a cui è stato registrato o caricato |
| Editing al campione | modifiche non distruttive: il file non si tocca, il progetto salva inizio e durata |
| Due schede diverse per ingresso e uscita | nel routing, scheda di ingresso e scheda di uscita sono già due impostazioni distinte |
| Uscite diverse per ogni traccia audio | `matape` tiene separate le tracce fino alla somma finale |
| Registrare più tracce insieme | l'ingresso è una proprietà della traccia |
| Ascolto dell'ingresso attraverso il Pi | `matape` ha già ingresso e uscita. Intanto si usa il monitoraggio diretto della scheda o dello strumento |

## 2. Situazione attuale (verificata il 2026-12-03)

| Cosa | Stato |
| --- | --- |
| Scheda collegata | Roland FANTOM-06/07/08, `hw:CARD=F08`, FLOAT_LE 48 kHz |
| Modalità USB offerte | 4 uscite (sincronizzata sui 32 ingressi) oppure 2 uscite (sincronizzata sui 2 ingressi) |
| JACK | `-p 32 ... -p 128 -n 3 -P`: **solo uscita**, al massimo 32 porte (12 in uso) |
| Registratore | `matrec` (client JACK in C) registra il mix delle tracce e funziona |
| RAM | 416 MB totali, circa 116 MB disponibili, 19 MB già in swap |
| SD | 23 GB liberi |

Memoria dei processi audio (PSS, cioè con le pagine condivise divise tra chi le usa):

| Processo | PSS |
| --- | --- |
| FluidSynth | 61 MB |
| jackd | 30 MB |
| Mug-73 | 16 MB |
| mateq (client C piccolo) | 11 MB |

La colonna RSS (40-50 MB per i client) inganna: è quasi tutta memoria condivisa di JACK, che esiste già. Anche il PSS di mateq non è il costo di un processo in più: la sua memoria privata modificata è solo 0,4 MB. Un client C nuovo costa all'incirca le sue pagine private più i suoi buffer, quindi pochi MB.

### Limite di porte di JACK

Memoria condivisa di jackd 1.9.22 (la versione del Pi), misurata il 2026-12-03 in un contenitore Debian trixie sul PC con il driver `dummy`. Con `-p 32` coincide con quella letta sul Pi (39,19 MB), quindi vale anche lì.

| `-p` | Memoria condivisa |
| --- | --- |
| 16 | 38,6 MB |
| 24 | 38,9 MB |
| **32 (oggi)** | **39,2 MB** |
| 64 | 40,3 MB |
| 128 | 42,4 MB |
| 256 | 46,8 MB |
| senza `-p` | 107,3 MB |

Una porta costa circa **34 KB**. Il grosso del risparmio (68 MB rispetto all'avvio senza `-p`) **c'è già**. Scendere da 32 a 16 libererebbe solo 0,5 MB, e un limite troppo basso fa fallire in modo poco chiaro la registrazione o l'EQ.

Per questo **non si propone un'impostazione** per le porte: `startfluid.sh` calcola il limite da quello che deve avviare (32, oppure di più se la scheda obbliga ad aprire molti ingressi).

## 3. Regole per la RAM

1. **L'audio non si carica mai in memoria.** Si legge e si scrive sulla SD a pezzi, con un piccolo buffer circolare.
2. **Python non tocca i campioni.** Manda solo comandi e riceve stato e livelli.
3. **Un solo processo nuovo** per registrare e riprodurre, non due.
4. **Gira solo quando serve**: progetto con traccia audio, o traccia armata. Altrimenti costa zero.
5. **Forma d'onda già riassunta**: i picchi si calcolano durante la registrazione e si salvano in un file a parte (5 minuti sono poche decine di KB). Il browser non scarica il WAV per disegnarla.
6. **Cache del disco**: le parti di file già scritte o lette si rilasciano (`posix_fadvise`), per non spingere in swap il resto.

Obiettivo: **meno di 20 MB in più** con la traccia audio in uso, comprese le porte aggiunte. Si misura come differenza di `MemAvailable` prima e dopo, più la dimensione di `/dev/shm/jack-*`, non con RSS o PSS. Stima per `matape` con 8 tracce stereo: pochi MB di processo, circa 6 MB di buffer di riproduzione (4 secondi a traccia) e circa 4 MB per la registrazione.

## 4. Il motore: `matape`

Nuovo client JACK in C, accanto a `matrec` e con la stessa struttura (thread audio che copia in un buffer, thread principale che usa il disco, comandi da standard input). Riusa `wav.h`, esteso al mono.

`matrec` **non si modifica**: l'esportazione funziona e resta com'è.

| Comando | Effetto |
| --- | --- |
| carica un file in una traccia | apre il WAV e precarica l'inizio |
| play da una posizione | riproduce allineato al trasporto |
| record | scrive l'ingresso scelto in un nuovo WAV, con il file dei picchi |
| loop; volume, mute ed EQ a 3 bande per traccia | applicati dal vivo |
| stop | chiude il file, anche se muore chi lo ha avviato |

Un solo processo suona **tutte le tracce audio** e le somma in un'unica uscita stereo: ogni traccia in più costa un buffer, non un processo né porte JACK. Tutte le tracce audio vanno quindi alle stesse uscite, come oggi le tracce di FluidSynth.

In uscita comunica posizione, livello di picco dell'ingresso e dell'uscita, blocchi persi.

Formato: WAV 16 bit, alla frequenza di JACK. **Mono** per chitarra, basso o microfono (circa 6 MB al minuto), **stereo** per tastiere e mix (circa 11 MB al minuto).

## 5. Ingresso generico, nel routing

- La scelta si fa **nel routing** (mappa [Collegamenti](mappa-collegamenti-modificabile.md)): quale scheda per l'ingresso, quale per l'uscita, e quale canale (mono) o coppia (stereo) entra in ogni traccia audio. L'elenco viene dalle porte `system:capture_N` che la scheda offre.
- Nella prima versione scheda di ingresso e di uscita **devono coincidere**, perché c'è una sola scheda. Sono comunque due impostazioni distinte.
- Scheda e ingressi aperti sono dell'impianto (`last_state.json`) e richiedono il riavvio dell'audio. Quale canale entra in quale traccia si salva nel progetto e cambia dal vivo, tra gli ingressi già aperti.
- Con "nessuno" JACK parte come oggi, solo in uscita.
- Con un ingresso scelto, `startfluid.sh` avvia JACK in ingresso e uscita. Ripieghi, in ordine:
  1. solo i canali di ingresso che servono (`-i N`);
  2. tutti i canali della scheda, alzando il limite di porte;
  3. solo uscita, come oggi, con l'avviso "ingresso non disponibile".
- Con 2 ingressi il limite di 32 porte basta (circa 20 in uso). Con tutti i 32 ingressi della FANTOM ne servono circa 50: portandolo a 64 costa **circa 1 MB in più** (sezione 2). Il ripiego 1 resta preferibile, perché apre meno canali; il costo in CPU dei 32 ingressi va misurato.
- Sulla FANTOM non è detto che il ripiego 1 esista, perché ingressi e uscite USB vanno a coppie di modalità. Combinazioni da provare in P0:

| Uscite / ingressi | Esito possibile |
| --- | --- |
| 4 / 2 | la migliore; **potrebbe non aprirsi** |
| 4 / 32 | restano le 4 uscite; servono più porte (circa 1 MB) |
| 2 / 2 | leggera, ma si perdono le uscite 3-4 (oggi disponibili per Mug-73) |

- La traccia audio richiede JACK. Senza JACK, o con una scheda senza ingressi, la funzione è disattivata e la UI dice perché.

## 6. La scheda rimanda indietro l'audio del Pi?

**Non lo sappiamo.** Non risulta da nessuna fonte letta e il sito di supporto Roland rifiuta le letture automatiche. Va misurato, ed è la prova più importante: se il ritorno c'è sul canale scelto, nella ripresa finiscono anche i synth del Pi e il metronomo, e in riascolto si sentono doppi.

Il rischio è concreto: la FANTOM mescola l'audio USB ricevuto con i suoi suoni (`basi-click-xr18.md`), quindi se gli ingressi 1-2 portano il mix generale è probabile che lo contengano. Un [forum](https://gearspace.com/board/electronic-music-instruments-and-electronic-music-production/1278003-roland-fantom-6-7-8-a-73.html) accenna a un'impostazione USB che separa i canali invece di mescolarli in due: **non verificato**.

Prova (con `matrec`, senza codice nuovo), con JACK avviato in ingresso e uscita:

1. **Silenzio.** Nessuno suona. Si registra ogni coppia di ingressi per qualche secondo e si annota il picco (rumore di fondo).
2. **Il Pi suona.** Note mandate a FluidSynth **dal Pi** (`aplaymidi` con `tests/fixtures/workload_16x500.mid`, sulla porta di FluidSynth indicata da `aplaymidi -l`), e si ripete la registrazione. FluidSynth deve uscire sia su 1-2 sia su 3-4 (dalla matrice di Impostazioni): la scheda potrebbe rimandare indietro solo una delle due coppie.

   ```bash
   (echo go; sleep 5; echo stop) | /home/matteo/mateq/matrec --out /tmp/in_1_2.wav \
       --left system:capture_1 --right system:capture_2
   ```

   `matrec` stampa `peak=...`: se sale rispetto al silenzio, quella coppia contiene l'audio del Pi.

Attenzione a un falso positivo: durante la prova la FANTOM **non deve suonare i propri suoni** (né tasti premuti, né tracce MIDI instradate verso di lei), altrimenti il picco sale per un motivo che non è il ritorno.

Se il ritorno c'è:

| Caso | Rimedio |
| --- | --- |
| Solo su alcune coppie | si sceglie come ingresso una coppia pulita |
| Dipende da un'impostazione dello strumento | la si cambia sulla FANTOM (da cercare nel manuale) |
| Su tutti gli ingressi, non disattivabile | con quella scheda non si può registrare pulito mentre il Pi suona: il software non può toglierlo in modo affidabile |

Per le altre schede la stessa verifica può diventare un pulsante **Verifica ingresso** (fase P2): il Pi manda un breve segnale di prova e avvisa se lo ritrova in ingresso.

## 7. Sequencer, progetto, esportazione

### Tempo e allineamento

- **Partenza.** Python e `matape` usano lo stesso orologio monotono: "parti all'istante T dalla posizione P", con T poco nel futuro. Il playback MIDI usa lo stesso T come riferimento (oggi usa `time.time()`).
- **Deriva.** L'orologio della scheda e quello del Pi non sono identici. Per ordine di grandezza, 50 parti per milione sono 15 ms in 5 minuti. Va misurata in P0; se è troppa, il playback MIDI prende il tempo dal contatore di campioni di JACK.
- **Latenza.** La ripresa arriva in ritardo (uscita più ingresso, indicativamente 10-20 ms). Si anticipa del valore dichiarato da JACK più una **correzione regolabile**, da tarare con un cavo tra uscita e ingresso.
- **Loop.** In riproduzione la traccia audio segue il loop, con l'inizio del giro precaricato. In registrazione audio il loop è disattivato.

### Traccia e controlli

- Le tracce audio sono **separate dalle 16 tracce MIDI**, che sono legate ai canali. Si aggiungono e si tolgono; tetto iniziale 8, da confermare con le misure.
- In Studio: riga propria con arma, mute, volume, livello di ingresso con avviso di saturazione, elimina.
- Si arma **una traccia audio alla volta**; Record la registra, da sola o insieme alle tracce MIDI armate. Le altre tracce audio suonano.
- Registrare di nuovo sostituisce la ripresa (con annulla di un livello: il file precedente resta fino al salvataggio).
- L'audio non segue il BPM da solo. Con una traccia audio presente, cambiare il BPM **chiede se adattare l'audio** (sezione 16) o lasciarlo com'e'.
- Gli avvisi non spostano i comandi.

### Progetto

- Il progetto riceve un campo facoltativo `audio`, un elenco di tracce (file, posizione di inizio, durata, canali, ingresso, volume, mute, BPM di registrazione). I file stanno in una cartella per progetto, separata dagli export in `matsynth_web/audio/`.
- Salva con nome: collegamento fisico ai WAV (nessuno spazio in più, i file non si modificano mai).
- Elimina progetto, o scarta le modifiche: i file senza più riferimenti si cancellano.
- Prima di registrare si controlla lo spazio libero.
- Le scene non contengono audio.
- Scaricamento e caricamento di un progetto con audio: fase P2. Fino ad allora il download avvisa che l'audio non è incluso.
- `docs/contracts.md` e gli schemi in `docs/schemas/` vanno aggiornati.

### Esportazione e collegamenti

- `matape` diventa una sorgente in `jack_routes.SOURCES`: compare nella matrice delle uscite, passa dall'EQ ed entra nel file esportato.
- `audio_export` va adattato per un brano con solo audio (oggi risponde "niente da riprodurre") e per calcolare la durata includendo le tracce audio.

## 8. Caricare un file audio

- In una traccia audio, **Carica file**: WAV o MP3, scelto dal tablet o dal PC.
- Il file si **converte una volta sola**, al caricamento, nel formato del motore (WAV 16 bit, alla frequenza di JACK, mono o stereo). In riproduzione non c'è nessuna decodifica: `matape` resta semplice e leggero.
- Strumenti: **`lame` (già sul Pi) per decodificare l'MP3** e **`sox` (da installare, approvato il 2026-12-03)** per portare frequenza e formato a quelli del motore. Con `lame` per l'MP3 non serve `libsox-fmt-mp3`. Un MP3 già a 48 kHz non passa da `sox`. La conversione gira a priorità bassa e solo a trasporto fermo, come l'esportazione MP3.

  Prova sul Pi del 2026-12-03 (`lame` 3.100, 30 s stereo a 44,1 kHz, file creato con `lame` stesso):

  | Prova | Esito |
  | --- | --- |
  | decodifica MP3 → WAV | 0,7 s, circa 10 MB di RAM solo durante l'operazione; durata e posizione di un impulso invariate |
  | decodifica con `--resample 48` | l'opzione è ignorata: resta a 44,1 kHz |
  | ricodifica a 48 kHz e poi decodifica (solo `lame`) | funziona, circa 7 s, ma aggiunge una seconda compressione con perdita: **scartata** |

  Da provare con MP3 di altra origine: potrebbero iniziare con qualche decina di millisecondi di silenzio, correggibili con lo spostamento fine.
- **Attenzione alla RAM:** sul Pi `/tmp` è in memoria (`tmpfs`, 208 MB) e un caricamento normale di Flask parcheggerebbe lì i file grandi. Il file va ricevuto a pezzi direttamente sulla SD, con un limite di dimensione e il controllo dello spazio libero.
- Se la frequenza di JACK cambia (altra scheda), i file del progetto si riconvertono all'apertura.
- **Posizione:** si sceglie da dove parte il file, con uno spostamento fine per far coincidere il primo battito con la griglia.
- **Tempo:** il BPM del progetto si imposta a mano su quello del brano caricato; non c'è riconoscimento automatico.
- Caricare e riprodurre un file **non richiede ingressi**: si può fare e provare prima della registrazione, qualunque sia l'esito della prova sul ritorno.

## 9. Fasi

| Fase | Contenuto | Criterio per passare oltre |
| --- | --- | --- |
| **P0** | Prove sul Pi, senza codice dell'app (per P1a bastano RAM e deriva): JACK in ingresso e uscita (combinazioni 4/2, 4/32, 2/2), ritorno (sezione 6), xrun, CPU, RAM (`MemAvailable` e `/dev/shm/jack-*` con `-p 32` e con il valore nuovo), deriva degli orologi | JACK stabile con ingresso, e un ingresso senza ritorno |
| **P1a** | `matape` in sola riproduzione; più tracce audio: aggiungi, carica WAV o MP3, posizione, mute, volume, elimina; salvataggio nel progetto; esportazione | più file riprodotti a tempo con il MIDI, meno di 20 MB in più con 8 tracce, lettura dalla SD senza buchi, nessun xrun nuovo |
| **P1b** | Scelta dell'ingresso nel routing (fase M3 della mappa), registrazione di una traccia alla volta, livello di ingresso, correzione di latenza | un brano registrato e riascoltato a tempo |
| **P2** | Forma d'onda, sposta e accorcia, "Verifica ingresso", taratura guidata della latenza, progetto con audio scaricabile | |
| **P3** | Più riprese per traccia; registrare più tracce insieme | solo dopo aver misurato RAM e SD con P1b |

Le prove sugli ingressi (per P1b) richiedono di riavviare l'audio del Pi: vanno fatte quando non lo si sta usando, con copia di `startfluid.sh` per tornare indietro. La deriva si può misurare **senza riavvio**, con `matrec` sul JACK in funzione: campioni registrati in alcuni minuti contro l'orologio del Pi.

Test senza hardware (come per `matrec`): la parte di `matape` senza JACK con un autotest in C; la parte Python con un processo finto.

## 10. Scelte (2026-12-03)

| Domanda | Scelta |
| --- | --- |
| Cambio di BPM con tracce audio | chiede conferma |
| Registrare di nuovo | sostituisce la ripresa, per ora |
| Tracce audio nella prima versione | più di una |
| Scheda di ingresso e di uscita | impostazione nel routing; per ora la stessa, perché c'è una sola scheda |
| Conversione dei file caricati | `lame` per l'MP3, `sox` per frequenza e formato |
| Registrazione nella prima versione | una traccia alla volta |
| Uscite delle tracce audio | le stesse per tutte, con volume e mute per traccia |

## 11. Stato dell'implementazione (2026-12-03)

Fase **P1a** (caricare e riprodurre): `mateq/matape.c` e `tape.h`, `audio_tracks.py`, `audio_import.py`, modifiche a `daw_recorder.py`, `project_store.py`, `jack_routes.py`, `audio_export.py`, `app.py`; pannello "Tracce audio" (`static/js/audio_panel.js`).

Differenze rispetto a quanto proposto sopra:

- I file stanno in **una cartella comune** (`matsynth_web/audio_tracks/`), non in una per progetto: un progetto senza nome non ha ancora una cartella, e "salva con nome" non deve copiare niente. Si cancellano solo i file che nessun progetto, la sessione o l'annulla nominano.
- L'interfaccia è un **pannello nel menu**, non ancora righe nella timeline di Studio: da rifare secondo la sezione 12.
- Un solo su una traccia MIDI zittisce anche l'audio; le tracce audio hanno il muto, non il solo.
- "Azzera tutto" e l'importazione di un MIDI che sostituisce il brano tolgono anche le tracce audio (con annulla).
- Il download di un progetto non include l'audio e **non lo avvisa ancora**.

Misure:

| Cosa | Esito |
| --- | --- |
| Deriva scheda audio / orologio del Pi (10 minuti, NTP attivo) | -3 ppm, circa 1 ms ogni 5 minuti: nessuna correzione necessaria |
| `matape` sul Pi, 8 tracce stereo non in cache, non collegato alle uscite | 0 dati persi, 0 xrun nuovi, 4,5 MB di memoria privata, 161 colpi a distanza esatta |
| CPU di `matape` | 2,8% di un core con 1 traccia, 4,3% con 8 |
| Riavvolgi e Play immediato, file non in cache | l'inizio del file c'è; Python aspetta la conferma del buffer |
| Partenza rispetto all'istante chiesto | entro ±2,3 ms |
| Riempimento del buffer | 0,04 s con 1 traccia, 0,40 s con 8 |
| `sox`, 4 minuti stereo da 44,1 a 48 kHz | 13 s, 46 MB di RAM durante la conversione |

Prove sull'app installata (uscite scollegate):

| Cosa | Esito |
| --- | --- |
| Click MIDI contro click audio, 32 s senza loop | MIDI in ritardo di 5,2 ms (mediana), da 3,9 a 5,2 ms |
| Lo stesso con loop di una battuta, 15 giri | mediana 5,4 ms, da 4,0 a 10,7 ms, nessuno scivolamento |
| Caricamento di 40 s: WAV 44,1 kHz (`sox`) e MP3 (`lame`) | 2,5 s e 3,4 s |
| Esportazione con tracce audio | riuscita; segnala distorsione, probabilmente per l'EQ allora impostato a +11 / +12 dB (non verificato) |
| Dati persi / xrun in queste prove | 0 / 0 |
| Jitter del MIDI, fixture 16x500 (senza CC e program change) | senza audio p99 7,4 ms, >10 ms 0,2%; con 2 tracce audio p99 8,3 ms, 0,3% (2026-12-02: 8,2-8,5 ms, 0,3-0,5%) |
| `matape` con l'app vera | 12,7 MB di PSS, 4,5 MB di memoria privata |

Le prove hanno trovato un errore, corretto: un muto deciso a trasporto fermo lasciava sentire i primi 3 ms al Play.

**Da approfondire, non legato alle tracce audio:** con la fixture 16x500 JACK registra 300-450 xrun al minuto (ritardano FluidSynth e `mateq`), anche con `matape` spento. Non si sa se succedeva già prima: le misure precedenti non li contavano.

## 12. Requisiti aggiunti il 2026-12-03

### L'audio è una traccia come le altre

- Le tracce audio compaiono **come tracce nella timeline di Studio**, non in un pannello a parte.
- Su **una stessa traccia** ci possono essere **più clip audio**: si caricano, si registrano e si spostano sulla timeline.

### Stessi strumenti delle clip MIDI

Una traccia audio deve avere **gli stessi strumenti di una traccia MIDI**, su qualsiasi clip audio:

| Strumento | Sulle clip audio |
| --- | --- |
| Sposta (anche tra tracce audio) | cambia l'inizio sulla timeline |
| Ridimensiona (inizio e fine) | cambia il tratto di file che si suona |
| Dividi (split) | due clip che puntano a due tratti dello stesso file |
| Taglia, copia, incolla | la copia punta allo stesso file |
| Duplica, elimina | |
| Unisci | vedi il punto da decidere |
| Selezione di più clip e di un intervallo, annulla / ripeti | come per il MIDI |

Trasposizione e quantizzazione riguardano le note e restano solo MIDI.

### Cosa cambia rispetto a quanto fatto

- **Modello:** oggi ogni traccia ha un file solo. Serve un elenco di clip: file, inizio sulla timeline, punto di partenza dentro il file, durata.
- **Modifiche non distruttive:** i file non si toccano mai; tagliare o dividere cambia solo i numeri della clip, quindi non occupa spazio e si annulla. Gli effetti (sez. 15) scrivono un file nuovo.
- **`matape`:** ogni traccia deve suonare una sequenza di clip, non un file.
- **Progetto:** cambia il formato del campo `audio`. È appena stato introdotto, conviene cambiarlo prima che ci siano brani salvati con audio.
- **"Registrare di nuovo sostituisce la ripresa"** (sezione 10) va rivisto: con più clip, la nuova registrazione è una clip nuova.

### Da decidere

1. Se si registra **sopra una clip che c'è già**: la nuova la sostituisce in quel tratto, o va su un'altra traccia?
2. **Unisci** tra clip di file diversi richiede di creare un file nuovo: serve, o basta unire i tratti contigui dello stesso file?

## 13. Secondo giro (2026-12-03): scritto, non ancora installato

Scelte aggiunte: registrando sopra una clip la si **sovrascrive**; "Unisci" vale per **pezzi contigui** dello stesso file; "+ Aggiungi traccia" **chiede MIDI o audio**.

Fatto:

- **Clip:** più clip per traccia, in secondi (un taglio resta senza buchi anche cambiando BPM). Sposta (anche fra tracce audio), ridimensiona, dividi, unisci, taglia, copia, incolla, duplica, elimina, cancella intervallo, annulla. La clip che arriva (spostata, incollata, duplicata, registrata) **sovrascrive** quello che copre; un file caricato invece si accoda se il posto è occupato.
- **Studio:** le tracce audio sono righe con forma d'onda, M / S / R, volume e "Carica file". Il pannello nel menu è stato tolto.
- **Motore:** `matape` suona le clip (dissolvenza di 3 ms sui bordi tagliati, nessuna sulle giunzioni contigue), registra l'ingresso mono o stereo e calcola i picchi.
- **Registrazione:** una traccia armata alla volta, con o senza tracce MIDI armate (un solo annulla). Il loop è disattivato durante la ripresa. La ripresa è anticipata della latenza dichiarata da JACK più la correzione impostata.
- **Pulizia dei file:** un file non più nominato da nessun progetto si cancella solo dopo una settimana (una ripresa non salvata sopravvive a un riavvio, sulla SD).
- **Ingresso:** in Impostazioni > Audio, con la correzione della latenza; compare nella mappa Collegamenti. `startfluid.sh` apre JACK anche in ingresso, con ripieghi fino alla sola uscita.

Installato sul Pi il 2026-12-03 e provato a uscite scollegate:

| Cosa | Esito |
| --- | --- |
| FANTOM con 4 uscite e 2 ingressi | **non si apre** (`cannot set hardware parameters for playback`) |
| Ripiego: 32 ingressi e 4 uscite, `-p 64` | parte; 44 porte, circa 1 MB di memoria condivisa in più, 0 xrun |
| CPU di `jackd` con 32 ingressi | 5,2% di un core |
| CPU di `matape` | 2,8% registrando, 3,4% suonando |
| Registrazione dagli ingressi 1-2 | clip e forma d'onda create; muta perché nessuno suonava (con avviso) |
| Latenza applicata alla ripresa, uscite collegate | 514 campioni, 10,7 ms |
| Dividi e sposta, poi Play | i colpi cadono ai tempi attesi; 0 dati persi, 0 xrun |

**Non ancora verificato:** se la FANTOM rimanda in ingresso l'audio del Pi, e una ripresa con segnale vero.

Verificato senza il Pi: test Python, JavaScript e C; `matape` in un JACK con driver finto (posizioni delle clip, registrazione mono e stereo, partenza in ritardo, picchi); Studio in un browser con un `matape` finto.

**Da provare sul Pi:** le combinazioni di canali della FANTOM e se l'audio del Pi torna in ingresso (sezione 6), la latenza reale, xrun e memoria con l'ingresso aperto, il tablet.

Manca ancora: "Verifica ingresso" e taratura guidata della latenza, avviso nel download di un progetto con audio, più riprese per traccia.

## 14. Suona e schede di Studio (2026-12-03)

- **Suona:** le tracce audio sono strisce nella stessa fila delle parti, dopo un separatore "Audio", in viola: volume, M, S, REC, ingresso e livello. Selezionandone una si apre il suo pannello (nome, volume, carica file, ingresso). Il Rec della barra arma la traccia audio selezionata. Il pan non c'è: `matape` non lo gestisce.
- **Ispettore di Studio:** nelle schede **Clip**, **Traccia** e **Suono** ci sono anche i comandi del menu contestuale e dell'intestazione. Per una traccia audio la scheda Suono contiene ingresso e livello. Regola generale: ogni comando nuovo va anche nelle schede.

## 15. Effetti sulle clip (2026-12-03)

Come le funzioni "offline" dei DAW (Cubase, Logic) e il menu Effetti di Audacity: si sceglie una o piu' clip di una traccia, **Effetti...** (menu sulla selezione e scheda Clip), si applica. Calcola sox sul Pi, a priorita' bassa, un lavoro alla volta, annullabile.

| Gruppo | Effetti |
|---|---|
| Base | Amplifica (dice il massimo senza distorcere), Normalizza, Dissolvenza in entrata e in uscita, Inverti |
| Pulizia | Riduzione rumore (il profilo lo cerca da solo nel mezzo secondo piu' quieto), Taglio basse, Offset DC |
| Dinamica e tempo | Compressore (3 preset), Cambia tonalita', Cambia velocita' senza cambiare tono |
| Spazio | Riverbero, Chorus |

Scelte:
- **L'originale non si tocca.** L'effetto scrive un file nuovo (solo il tratto della clip) e la clip punta li': Annulla torna indietro, un livello per tutte le clip insieme. La pulizia dopo 7 giorni vale come per le altre registrazioni.
- **Riverbero e chorus sono scritti nel file**, non mandate dal vivo con manopole come sulle parti MIDI.
- **Velocita' e riverbero con coda** cambiano la durata: una clip per volta, e quella allungata copre quello che segue (come Sposta).
- **Effetto collaterale:** una clip elaborata non e' piu' contigua alle vicine dello stesso taglio: al confine c'e' la rampa anti-click di 3 ms e "Unisci" rifiuta la coppia.
- Se a fine calcolo e' partito il Play, l'effetto si aggancia subito e si sente dallo Stop; durante un Record viene rifiutato.

Provato con sox 14.4.2 (Debian Bookworm, in Docker su PC): tutti gli effetti su clip mono e stereo, anche a pieno volume. **Non ancora provato sul Pi**: tempi, RAM, ascolto, xrun durante il calcolo.

## 16. Cambio di tempo con l'audio (2026-12-05)

Cambiando il BPM in Studio con clip audio presenti si sceglie: **Adatta l'audio** oppure **Lascia l'audio com'e'** (il comportamento di prima: le tracce MIDI si spostano rispetto all'audio).

- **Adatta:** sox (`tempo`, cambia la durata senza cambiare il tono) calcola sul Pi un file nuovo per ogni tratto di file usato dalle clip; i tratti che si toccano si rendono insieme, cosi' i pezzi di un taglio restano contigui. L'uscita e' riportata alla durata esatta, e ogni clip resta sulla sua battuta.
- BPM e clip cambiano **insieme a calcolo finito**: fino ad allora il brano resta com'era. Un solo Annulla riporta BPM e clip; gli originali non si toccano.
- Avanzamento ed esito nei messaggi di Studio. Rifiutato se nel frattempo cambiano le clip o il BPM, o parte Play/Record.

Con la traccia Tempo (2026-12-06, [traccia-tempo.md](traccia-tempo.md)) lo stesso adattamento lavora a tratti, uno per zona di tempo, e c'e' una terza scelta, "Aggancia alla battuta".

Limiti: ogni cambio rende dal file attuale, quindi piu' cambi di fila sommano gli artefatti (meglio annullare e rifare dal tempo originale); con rapporti forti (oltre circa 0,7-1,4) l'algoritmo si sente. **Non ancora provato sul Pi**: tempi di calcolo e ascolto.

