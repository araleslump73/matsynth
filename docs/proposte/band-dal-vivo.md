# Proposta: Band dal vivo (batteria + basso + strumento opzionale) e Risposta alle frasi

Stato (2026-12-22): **piano approvato; Fase A scritta** (chord_live.py, bassist.py, band_player.py, aggancio `set_band_listener` nel router, tools/band_bench.py, 34 test). Misure sul Pi: sezione "Esito Fase A" in fondo.

## Context

L'utente vuole suonare la **tastiera MIDI** e avere sotto, **in tempo reale**, una base completa:
batteria, basso e un terzo strumento opzionale. Vuole anche che, **quando si ferma**, la macchina **risponda con una frase**
nel suo stile. Condizione esplicita: "deve funzionare bene, altrimenti è inutilizzabile e appesantiamo solo il Pi".

Scelte dell'utente (2026-12-22):
- strumento: tastiera MIDI;
- tempo: lo tiene la band (BPM fisso o tap), l'utente segue;
- accordi da **tutta la tastiera** (senza split), melodia compresa;
- frasi: domanda/risposta quando si ferma.

Vincoli: Pi Zero 2 W, ~80 MB liberi con Matdrum in Statica. Il percorso audio non si tocca.
Quindi **prima una prova di fattibilità con misure sul Pi** (Fase A). Se non passa i limiti, ci si ferma lì
e non si costruisce l'interfaccia.

Sostituisce/concretizza le fasi 1, 4 e 7 di [ai-musicale.md](ai-musicale.md).

## Cosa riuso (verificato)

| Cosa | Dove | Uso |
| --- | --- | --- |
| Batterista puro, genera un intervallo di battute con un `context` di ascolto | `drummer.py` `generate(settings, start, end, …, context=)` | la batteria dal vivo: una battuta avanti alla volta, indice di battuta assoluto (le frasi da 4/8/16 restano giuste) |
| `SongContext` (energy, changes, lifted, stops…) | `drum_follow.py` | lo riempio **dal vivo** (energia da velocity/densità, `changes` dai tasti sezione), così fill, crash e dinamica sono quelli già tarati |
| Riconoscimento accordo da pesi + basso | `static/js/score_model.js` `chordOf(weights, bass, fifths, simple)` | porto le stesse regole in Python, così Leggio e band danno lo stesso nome all'accordo |
| Raggruppamento note "insieme" (30 ms), griglia live ancorata al primo colpo | `strum.py` (`WINDOW_MS`), `strum_clock.py` (`Hand`, `locate`, `LIVE_PAUSE_S`) | finestra dell'accordo e griglia a Play fermo |
| Chitarra "Ritmo" che accompagna l'accordo tenuto | `midi_router.py` `_strum_collect` / `_rhythm_tick`, `strum_styles.py` | strumento opzionale "chitarra" senza scrivere un accompagnatore nuovo |
| Attesa fine per eventi puntuali (wait lungo, poi sleep 1 ms) | `daw_recorder.py` `_playback_loop` (`PLAY_FINE_S`, `PLAY_NAP_S`) | stesso schema nel thread della band |
| Invio note a una parte | `midi_router.py` `send_track(t, msg, live=True, …)` | uscita di batteria/basso/strumento/risposta |
| Tempo map / metro / cambi di metro | `tempo_map.py`, `meter.py`, `drummer.drum_meter` | battuta della band |
| Test di temporizzazione con orologio | `tests/test_playback_timing.py`, `tests/helpers.py` `make_daw` | modello per i test del thread della band |

## Architettura

Tutto in `matsynth_web`, **nessun processo nuovo**, modulo importato solo quando la band si accende (come `engines.py`).

| File nuovo | Cosa fa | Tipo |
| --- | --- | --- |
| `chord_live.py` | accordo corrente dalle note tenute + pedale | puro, solo stdlib |
| `bassist.py` | note del basso per il prossimo movimento, da accordo + cassa + stile | puro |
| `phrase_answer.py` | Markov a ordine variabile sulle frasi dell'utente → risposta vincolata ad accordo/tonalità | puro |
| `band_player.py` | thread unico: orologio (ancora monotonic + BPM + metro), coda eventi, look-ahead, glue con router e drummer | I/O |
| `static/js/band.js` + parte in `templates/partials/live.html`, `static/css/live.css` | pannello Band nella scheda Suona | UI |

File toccati: `midi_router.py` (aggancio per osservare le note live in ingresso e dare la band come "ascoltatore"), `app.py` (API `/api/band/*` + eventi socket), stato globale per le impostazioni (come `mute_live`), `deploy-pi.sh` se servono file nuovi da copiare.

### Come lavora il thread della band

- **Orologio**: parte al primo accordo (o col conteggio), con BPM fisso o tap. Metro dal cursore.
- **Batteria**: durante il movimento 2 della battuta N si genera la battuta N+1 con `drummer.generate(settings, N+1, N+2, context=ctx_live)`. Il contesto ha l'energia delle ultime 2-4 battute e i `changes` dai tasti sezione.
- **Basso / strumento**: calcolati ~40 ms prima di ogni movimento con l'accordo corrente.
- **Accordo in ritardo**: se il cambio arriva entro ~150 ms *dopo* il movimento, il basso taglia la nota vecchia e suona subito la nuova fondamentale. Suona "insieme", non dopo un movimento intero.
- **Invio**: heap di eventi, `Condition.wait` lungo e poi sleep fine da 1 ms come `_playback_loop`. Le note vanno a parti dedicate via `send_track(live=True)`.
- **Suoni**: batteria su Matdrum se è caricato, altrimenti FluidSynth canale 10. Basso, strumento e risposta su FluidSynth GM, già in RAM, quindi zero RAM in più.
- **Trasporto**: nella prima versione la band suona a Play fermo (jam). Se parte il Play o il Record, la band si ferma pulita (note-off). La registrazione della jam è nella Fase E.

### Accordi da tutta la tastiera (`chord_live.py`): regole perché non sbagli

- Pesi per classe di nota: velocity × durata tenuta, + pedale di sustain. Bonus alla **nota più grave** (fondamentale probabile). Peso basso alle note acute brevi (melodia).
- Confronto con i modelli di `chordOf`: maj, min, 7, maj7, m7, sus2, sus4, dim, aug, 6, add9, 5.
- **Una nota sola di melodia non cambia mai l'accordo.** Per cambiarlo servono ≥3 classi di nota, oppure basso nuovo + 1 nota che lo conferma.
- **Isteresi**: il nuovo accordo deve battere il vecchio di un margine. Vicino al movimento (±¼) il margine è più basso, a metà movimento più alto.
- Accordo incerto = la band tiene il precedente; nel pannello l'accordo appare grigio.

## Fasi

### Fase A · Prova di fattibilità (il cancello)

Senza interfaccia, solo `band_player.py` + `chord_live.py` + un basso minimo (fondamentale sui movimenti) + batteria via `drummer.generate`. Più uno script `tools/band_bench.py` che sul Pi:
1. misura il costo di `drummer.generate` per 1 battuta (stili diversi, 4/4 e 7/8);
2. fa suonare la band 10 minuti con accordi MIDI finti (file di prova) e registra l'istante di invio di ogni nota;
3. legge CPU/RAM/xrun da `sys_load.py` / jack.

**Limiti per passare** (misurati da Claude sul Pi):

| Misura | Limite |
| --- | --- |
| `generate` di 1 battuta | ≤ 25 ms (p99), sempre ≥ 1 battuta di anticipo |
| Scarto degli invii dalla griglia | p99 ≤ 3 ms, max ≤ 8 ms, anche con la UI aperta che manda meter |
| Accordo suonato → nota del basso (caso "in ritardo") | ≤ 15 ms dopo la chiusura della finestra di 30 ms |
| CPU in più | ≤ 5% di un core in media |
| RAM in più | ≤ 10 MB |
| xrun | 0 in 30 minuti |

Più un test di riconoscimento accordi: l'utente registra ~10 minuti di suonato libero (MIDI). Si segnano gli accordi giusti e la band li deve riconoscere per **≥ 90% dei movimenti**, con **0 cambi su note singole di melodia**.

**Se un limite non passa**: mi fermo, riporto i numeri e propongo come ridurre (es. batteria pre-calcolata per stile, oppure logica in C++ nel motore). Nessuna UI finché il cancello non è verde.

### Fase B · Band base (batteria + basso)

- Pannello **Band** in Suona: grande pulsante Accendi/Spegni, BPM + tap, stile (batterista + stile basso), "Parte al primo accordo" / conteggio, accordo corrente grande con anello di sicurezza.
- **Sezioni a tocco**: Intro · Strofa · Ritornello · Fill · Finale. Pad grandi (≥ 64 px) e MIDI learn su pedale/pad della tastiera (`cc_learn.py`). Ritornello = `changes`/`lifted` nel contesto, quindi fill d'ingresso + crash + groove più pieno. Finale = finale "ring" già fatto.
- **Segue la dinamica**: velocity e densità di quello che suono vanno nell'energia del contesto (media su 2-4 battute). Uno slider "Quanto ascolta".
- Opzione "si ferma quando smetto" (2 battute di silenzio → finale).
- UI wow: pulsazione sul movimento nel pannello, alone sugli slider mossi dall'ascolto, accordo che cambia con una transizione morbida.

### Fase C · Basso vero + strumento opzionale

- `bassist.py`: stili fondamentale-quinta, ottave, walking, pedale, funk, ballad. Cassa del batterista come guida (stessa griglia: legge gli hit della battuta generata). Note di passaggio verso l'accordo successivo **solo se** l'accordo è stabile da ≥ 2 movimenti. Registro E1–G3. Slider Movimento, Passaggi, Dinamica.
- **Strumento opzionale** (uno alla volta):
  - **Pad**: archi/Solina/organo che tengono l'accordo, voicing stretto sopra C3, legato ai cambi;
  - **Chitarra**: la parte chitarra con lo strum "Ritmo" esistente, a cui la band passa l'accordo come se fosse tenuto;
  - **Piano**: comping a pattern per stile.
- Tecnico del suono: livelli di partenza tarati con `tools/engine_levels.py` (basso −x dB rispetto al piano dell'utente); niente nota del pad sotto il basso.

### Fase D · Risposta alle frasi

- Una "frase" = note dell'utente fra due pause. Quando si ferma per ≥ 1 movimento (regolabile) dopo ≥ 4 note, `phrase_answer.py` genera una risposta lunga quanto la domanda, a tempo con la band.
- Modello: Markov a ordine variabile (1-3) su intervallo, durata e posizione nel movimento, imparato dalle frasi della sessione. Il modello parte vuoto con una piccola tabella di base nel JSON.
- Vincoli: note forti = note dell'accordo corrente, resto nella scala. Registro della domanda.
- **Si zittisce subito se ricomincio a suonare** (note-off immediati).
- Controlli: Accesa/Spenta, strumento della risposta, "Quanto mi copia" (fedele ↔ inventa), lunghezza.
- UI: la risposta si vede come note di un altro colore nel pannello mentre suona.

### Fase E · (dopo) Registra la jam

Con Record acceso la band scrive le sue parti come tracce (batteria come clip MIDI normale, basso, strumento, risposte), con un solo Annulla.

## Verifica

- **Test unitari** (stdlib, come il resto): `tests/test_chord_live.py` (accordi, melodia che non cambia l'accordo, isteresi, pedale), `tests/test_bassist.py` (note nell'accordo, registro, passaggi solo con accordo stabile), `tests/test_phrase_answer.py` (lunghezza, vincoli d'accordo, determinismo con seed), `tests/test_band_player.py` (orologio finto: look-ahead, accordo in ritardo, stop pulito, Play che ferma la band). Test JS per `band.js` sul modello di `tests/js/state.test.js`.
- `python3 -m pytest tests/` e i test JS esistenti restano verdi.
- **Sul Pi** (Claude): deploy con `deploy-pi.sh`, poi `tools/band_bench.py` con i limiti della Fase A; ripetuto a fine B, C e D (CPU, jitter, xrun 30 min con Matdrum caricato).
- **Orecchio** (utente), lista di prova: giro pop I-V-vi-IV, blues 12 battute, ballad lenta, un 7/8. Il basso è sul cambio? Note sbagliate ai cambi? La batteria cresce col ritornello? La risposta suona "mia"?
- A fine fasi: aggiornare `docs/proposte/ai-musicale.md` e la memoria di progetto.

## Esito Fase A (2026-12-22, Pi Zero 2 W, app in funzione, misure di Claude)

Banco di prova `tools/band_bench.py` eseguito sul Pi da una copia in `/tmp/bandbench`: niente deploy né riavvio, la band non suona (invio finto). Accordi "umani" finti: da 60 ms prima a 90 ms dopo il movimento, legati o staccati, rivolti, settime e sus, melodia sopra.

| Misura | Limite | Pi | Esito |
| --- | --- | --- | --- |
| Batteria, 1 battuta p99 (68 stili x 4/4 e 7/8) | ≤ 25 ms | 9,3 ms (il più lento dnb, 10,5 ms max) | passa |
| Scarto invii p99 / max | ≤ 3 / 8 ms | 0,59 / 4,3 ms | passa |
| Accordo in ritardo → basso corretto | ≤ 15 ms | 6 ms max | passa |
| CPU in più | ≤ 5% di un core | 3,9% | passa |
| RAM in più (oltre a mido e batterista, già caricati dall'app) | ≤ 10 MB | 4,4 MB | passa |
| Basso giusto sul movimento | ≥ 90% | 98,7% (contando anche i 4 movimenti dell'ultimo accordo, che cadono sullo stop) | passa |
| xrun JACK | 0 | 0 (in 10 + 10 + 5 + 5 min) | passa |
| Caso peggiore: un altro thread Python sempre al 100% | p99 ≤ 3, max ≤ 8 ms | p99 2,1 ms, max 35 ms (5 invii su 4933 oltre 8 ms) | max non passa |

Correzioni nate dalle misure:
- la prima nota di un accordo veniva presa per melodia;
- le note dell'accordo di prima tornavano a fare da basso;
- picchi fino a 16-20 ms dovuti al garbage collector (raccolte fino a 32 ms). Mentre la band suona: `gc.freeze`, soglia automatica alta, raccolte dei giovani fatte dalla band nei buchi;
- turno fra i thread Python a 0,5 ms mentre la band suona.

Resta da fare prima della Fase B:
1. misura **dentro l'app**, con il GIL conteso davvero da Flask e dal giro dei meter. Serve un deploy con riavvio, che cancella la sessione non salvata: solo con l'ok dell'utente;
2. riconoscimento accordi su **10 minuti di suonato vero** dell'utente (MIDI registrato), obiettivo ≥ 90% dei movimenti e 0 cambi su note di melodia.

### Misura dentro l'app (2026-12-22, dopo il deploy)

La band ha suonato muta (invii finti) per 600 s dentro `app.py` sul Pi (`POST /api/band/bench`). Nel frattempo
il PC ha fatto 3153 richieste API (`/api/daw/state`, `/api/fx/load`, `/api/mixer`, ogni 0,3 s).

| Misura | Limite | Esito |
| --- | --- | --- |
| Scarto invii p99 / max | ≤ 3 / 8 ms | 1,06 / 3,79 ms: PASSA (7 invii su 9899 oltre 3 ms, 0 oltre 8 ms) |
| Accordo in ritardo -> basso | ≤ 15 ms | max 8,4 ms (266 correzioni): PASSA |
| Batteria 1 battuta | p99 ≤ 25 ms | p99 12,5 ms, max 61,7 ms: PASSA, 0 generazioni forzate (si prepara negli spazi) |
| Basso giusto sul movimento | ≥ 90% | 99,7% (1100 movimenti): PASSA |
| RAM in piu' | ≤ 10 MB | 0,9 MB: PASSA |
| xrun | 0 | 0: PASSA |
| CPU | ≤ 5% di un core (solo band) | 11,7% e' l'app intera, con le 3153 richieste; la band da sola era 3,9% fuori dall'app |

Cancello tecnico: **verde**. Manca solo la prova degli accordi sul suonato vero dell'utente.

### Prova dal vivo e generatore a parte (2026-12-22)

- `/api/band/live` (accendi/spegni da curl, senza pannello) provato dall'utente sul Pi: rock 100 BPM, poi prog 80.
  Nel rock un basso corretto e' arrivato a 36 ms e un invio a 8,1 ms: la batteria si generava nel thread che
  suona (fino a 77 ms con l'app occupata).
- Ora la batteria la genera un thread a parte (`band-gen`), e la battuta 0 si prepara allo start() (la prima
  generazione carica il database: 130 ms in C senza cedere il GIL).
- Dentro l'app sul Pi, 120 s con richieste API in parallelo: scarto p99 1,24 ms, max 4,09 ms; basso corretto
  max 8,7 ms; 0 colpi saltati; 0 xrun.

## Implementazione completa: compiti e modelli (2026-12-22)

Per risparmiare token il lavoro e' diviso in compiti chiusi, ognuno affidato al modello piu' economico che lo fa
bene. Ogni compito tocca solo i suoi file (cosi' quelli della stessa ondata girano in parallelo), scrive i suoi
test e non committa ne' installa sul Pi.

| Ondata | Compito | File | Modello | Perche' |
| --- | --- | --- | --- | --- |
| 1 | B1 Motore sezioni + dinamica + si ferma da sola + metro dispari | `band_player.py`, route `/api/band/live` in `app.py`, test | Sonnet | logica in tempo reale con specifica chiara |
| 1 | C1 Bassista con stili (fondamentale-quinta, ottave, walking, pedale, funk, ballad), cassa come guida, passaggi | `bassist.py`, `tests/test_bassist.py` | Sonnet | modulo puro, regole musicali |
| 1 | C2 Accompagnatore pad / piano (voicing, pattern per stile) | `comper.py` nuovo, test | Sonnet | modulo puro |
| 1 | D1 Risposta alle frasi (Markov ordine 1-3, vincoli d'accordo) | `phrase_answer.py` nuovo, test | Sonnet | modulo puro |
| 1 | A+ Gli ultimi 3 cambi d'accordo dalla melodia | `chord_live.py` | Opus (io) | regole delicate gia' in testa |
| 2 | Integrazione C1+C2+D1 nel thread della band (basso con stile, terzo strumento, risposta quando mi fermo) + route | `band_player.py`, `app.py`, test | Sonnet | dopo l'ondata 1, un solo agente sui file condivisi |
| 3 | Pannello: pad sezioni, Quanto ascolta, Si ferma, metro, stile basso, strumento, risposta + foto di verifica | `band.js`, `band.css`, `live.html`, lingue | Sonnet | UI su modello gia' fatto |
| 3 | MIDI learn per accendi/sezioni da pedale o pad | `cc_learn.py` + aggancio | Sonnet | |
| 4 | E Registra la jam come tracce di Studio (un Annulla) | `band_player.py`, `daw_recorder.py`/`app.py` | Sonnet | |
| 4 | Livelli di basso/strumento con `tools/engine_levels.py` | costanti | Haiku | meccanico |
| ogni ondata | Revisione dei diff, unione, suite completa | tutti | Opus (io) | controllo finale |
| dopo il deploy | Misure sul Pi (`/api/band/bench`, xrun, CPU) | nessuno | Haiku | eseguire e riportare numeri |

### Stato dopo le ondate 1-4 (2026-12-22, locale)

Fatto e provato sul PC (1723 test Python + 495 JS verdi, tranne il vecchio test_drummer_bricks 7/8; banco nel caso
pieno: basso root5 + pad + risposta, scarto max 1,4 ms col GIL occupato):
- sezioni a tocco (intro/strofa/ritornello/fill/finale), dinamica con "Quanto ascolta", si ferma da sola, metri
  4/4 3/4 6/8 7/8 5/4 12/8 (B1);
- basso a stili (`bassist.plan_bar`/`resolve`, note risolte all'invio), pad legato e piano a pattern (`comper.py`),
  risposta alle frasi (`phrase_answer.py`, si zittisce se riprendo) (C, D);
- pannello completo con Opzioni e Learn; MIDI learn (`band_learn.py`, `/api/band/learn`) con pedale/pad che non
  suonano e non cambiano l'accordo;
- "Registra la jam" (`daw.add_jam`): allo stop la band e la tastiera diventano tracce di Studio, un solo Annulla;
- livelli misurati su MatSynth_Eq.sf2: basso 66, pad 40, piano 44 (batteria e risposta gia' a posto).
Limiti noti: dal vivo l'accordo successivo non e' noto, quindi i passaggi del walking non scattano; il ritornello
entra due battute dopo (una di fill); manca la misura sul Pi e l'orecchio dell'utente.

### Risposta: modo "Anche mentre suono" (2026-12-22)

Dal vivo la risposta si sentiva poco: sulla registrazione "4" (4 minuti) 27 risposte su 30 venivano tagliate perche'
riprendevo a suonare, e ne suonava il 21% (6% del tempo). Fatto, solo in locale:
- sensibilita' piu' alta: la frase e' finita dopo mezzo movimento di pausa (prima 1) e bastano 3 note (prima 4);
- `answer_mode`: `pause` (come prima: risponde quando mi fermo e tace se riprendo) o `free` (non tace e in piu'
  la band INVENTA una frase ogni `answer_every` = 1, 2 o 4 battute, anche mentre suono: parte dal registro
  dell'ultima frase che ho suonato, "Quanto mi copia" decide quanto la ricalca; le frasi inventate non si imparano;
  non inventa senza accordi, ne' in chiusura);
- pannello: scelta "Quando suona" e "Inventa una frase ogni"; `phrase_answer.seed_phrase` per inventare senza domanda.

### Risposte legate all'accordo e batteria "Segue me / Da sola" (2026-12-22)

Due correzioni dopo le prove (locale, non sul Pi):
- **Risposte in ritardo**: la risposta arrivava quando l'accordo era gia' cambiato. Ora vale solo sull'accordo della
  frase (quello sotto il suo ultimo attacco): se al fine frase e' ancora quello e ne resta almeno 1 quarto (stimato
  da quanto era durato l'ultima volta) risponde, con lunghezza min(8, frase, rimasto); se no la frase si memorizza
  per quell'accordo (ultime 3, a rotazione) e il modello impara lo stesso. Il cambio d'accordo taglia la risposta in
  corso (note-off, epoca nuova); tornando su un accordo con frasi memorizzate (e senza melodia da 1 quarto, o in
  modo "Anche mentre suono") la band inventa per la durata che l'accordo aveva l'ultima volta. Il modo "free" inventa
  al cambio d'accordo (durata x 0,6) e, su un accordo lungo, a inizio battuta; al massimo una ogni N battute.
  Le decisioni stanno nel thread che suona (dict e confronti), il calcolo resta in band-gen.
- **Batteria**: `drum_mode` 'follow' (Segue me: sezioni dalla dinamica, con isteresi, su confini di 4 battute, piu'
  `tail`/`busy` stimati dalla battuta 4 prima per i fill) o 'own' (Da sola: a ogni confine di 8 battute una catena
  strofa/ritornello/intro dal seme, dinamica ignorata). I pad vincono e sospendono l'automatico per 8 battute;
  `status()` espone `drum_mode` e `section_auto`. Con `listen` 0 "Segue me" non cambia sezione (la dinamica e'
  ignorata).
