# Proposta: vedere e modificare le automazioni

Stato (2026-12-04): **fasi 1-3 scritte** (lettura, modifica nell'editor MIDI, lane in Studio), test verdi, non provate sul Pi né committate. Decisioni nella sezione 8.

## 1. Obiettivo

- Sotto una traccia, vedere come curva il valore di un controllo registrato: volume, cutoff, resonance, attacco, i parametri di Mug-73 e qualsiasi messaggio MIDI di controllo.
- Scegliere il controllo da una lista con prima quelli **registrati su quella traccia**, poi i più comuni.
- **Correggere la curva senza registrare di nuovo**: per esempio, dopo aver registrato una variazione dell'attacco.
- Avere la stessa lane in Studio, sotto la traccia, e nell'editor MIDI, sotto il piano roll.

### Fuori dalla prima versione

| Cosa | Perché |
| --- | --- |
| Cambio di tempo come curva | Oggi il BPM è uno solo per tutto il brano ([contracts.md](../contracts.md) 1.2: "Nessuna tempo map"). Una curva del tempo tocca playback, metronomo, Record, export MIDI/audio e posizioni in secondi: è un progetto a sé (fatto: [traccia-tempo.md](traccia-tempo.md)) |
| Più lane aperte sulla stessa traccia | Si guarda un controllo alla volta, come in GarageBand. Si può aggiungere dopo |
| Rampe vere | I CC sono a gradini. Una "linea" diventa una scala di gradini fitti (sezione 5.3) |

## 2. Mockup

Canvas: https://claude.ai/artifact/Ns2CuakU9Q94yhsy5umSK6

| Schermata | Link | Cosa mostra |
| --- | --- | --- |
| 1 · Lane aperta e scelta del controllo | [#artboard-Main](https://claude.ai/artifact/Ns2CuakU9Q94yhsy5umSK6#artboard-Main) (cliccabile: [#play-Main](https://claude.ai/artifact/Ns2CuakU9Q94yhsy5umSK6#play-Main)) | Pulsante Automazione nell'intestazione traccia, lane sotto la traccia Basso, menu dei controlli |
| 2 · Modifica della curva | [#artboard-Modifica](https://claude.ai/artifact/Ns2CuakU9Q94yhsy5umSK6#artboard-Modifica) | Strumenti, tratto ridisegnato con la matita, vecchio andamento tratteggiato, barra di conferma |
| 3 · Editor MIDI | [#artboard-Editor](https://claude.ai/artifact/Ns2CuakU9Q94yhsy5umSK6#artboard-Editor) | Lane sotto il piano roll, scelta del controllo a chip accanto a Velocity |

I mockup sono un riferimento per disposizione e comportamento. Colori e misure vengono da `style.css` (`--ms-*`, `--st-head: 236px`, `--st-row: 64px`).

## 3. Cosa c'è già (verificato il 2026-12-04)

| Cosa | Dove |
| --- | --- |
| Ogni traccia è una lista `(beat, byte MIDI)`, con l'ID della clip che possiede ogni evento | `daw_recorder.py`, `self.tracks`, `_ids()` |
| I CC registrati dalle manopole (interfaccia, tastiera esterna) entrano nel take come le note | `record_cc`, `record_control`, `_on_router_input` |
| I parametri di Mug-73 sono gruppi di 4 CC (`CC99=73, CC98=indice, CC6/CC38` a 14 bit), decodificabili in unità della pagina | `mug73_params.py`: `group_at`, `decode`, `encode`, `group_bytes` |
| Sostituzione "latch" di un solo controllo quando lo si registra di nuovo | `_purge_replaced_controllers` |
| Ripartire a metà brano rimanda il valore giusto di ogni controllo | `_chase_controllers` |
| Lettura decodificata degli eventi di una traccia | `get_events_decoded`, `_events_decoded` |
| Modifica di eventi non-nota per indice, atomica, con revisione; rifiutata durante il Record e sulle tracce del batterista | `edit_events_batch`, `_refuse_drum_edit` |
| Undo lato server: una richiesta = un livello di undo = revisione +1 | `/api/daw/undo`, commento in testa a `midi_editor.js` |
| Lane della velocity sotto il piano roll (canvas, trascinamento verticale) | `midi_editor.js` (`velLane`, `onVelDown`), `editor_model.js` (`velocityEdits`) |

Quindi i dati ci sono già tutti. Mancano la lettura "per controllo", la scrittura "sostituisci un tratto" e l'interfaccia.

## 4. Interfaccia

### 4.1 Studio: lane sotto la traccia ([schermata 1](https://claude.ai/artifact/Ns2CuakU9Q94yhsy5umSK6#artboard-Main))

- Nell'intestazione della traccia c'è il pulsante **Automazione** (44×44 px). Un pallino giallo indica che sulla traccia ci sono controlli registrati.
- Toccandolo, la lane si apre sotto le clip e spinge giù le tracce sotto. È alta circa 136 px, 220 px in modifica.
- La **parte sinistra** (larga quanto l'intestazione, 236 px) contiene:
  - il selettore del controllo (nome + sorgente, per esempio "Attack · Mug-73")
  - il valore al cursore, nelle unità vere ("12 ms", "1.2 kHz", "96")
  - il numero di eventi registrati
- La **curva è a gradini**, con i punti dove il valore cambia. Le zone delle clip sono in trasparenza. La testina attraversa la lane. In alto e in basso c'è la scala (minimo e massimo nelle unità del controllo).
- I controlli on/off (Sustain, Poly di Mug-73) usano due livelli invece di una curva.
- Si apre una lane alla volta per traccia. Più tracce possono avere la loro lane aperta insieme.

### 4.2 Menu dei controlli ([schermata 1](https://claude.ai/artifact/Ns2CuakU9Q94yhsy5umSK6#play-Main))

Si apre **sopra** le tracce, quindi non sposta nulla (regola della UI ferma). In cima c'è un campo di ricerca ("cutoff", "CC 74"). Poi, in quest'ordine:

1. **Registrati su questa traccia**: pallino giallo e numero di eventi.
2. **Comuni**: Volume (CC 7), Expression (11), Pan (10), Modulation (1), Sustain (64), Pitch bend, Reverb (91), Chorus (93), Cutoff (74), Resonance (71), Attack (73), Release (72). Sulle tracce Mug-73 gli ultimi quattro restano, ma in fondo al gruppo (sezione 8, decisione 4).
3. **Mug-73**: solo se la traccia suona su Mug-73. Parametri in unità della pagina, nell'ordine di `mug73_params.PARAMS`. Su queste tracce "Cutoff" indica il parametro di Mug-73 e non il CC 74.
4. **Altri CC 0–127…**: un elenco numerato, con i nomi standard dove esistono.

### 4.3 Modifica ([schermata 2](https://claude.ai/artifact/Ns2CuakU9Q94yhsy5umSK6#artboard-Modifica))

Strumenti nella parte sinistra della lane, tutti da 44 px:

| Strumento | Gesto | Effetto |
| --- | --- | --- |
| Seleziona/sposta | trascina un punto | cambia il valore del gradino; con lo snap lo sposta anche nel tempo |
| Seleziona/sposta | trascina sul vuoto | seleziona un tratto |
| Matita | trascina il dito | il tratto percorso viene sostituito da quello disegnato |
| Linea | tocca inizio e fine | rampa a gradini da A a B (sezione 5.3) |
| Cancella | sul tratto selezionato | toglie gli eventi di quel controllo nel tratto |
| Valore fisso | doppio tocco su un gradino | imposta un valore unico su tutto il tratto selezionato |
| Snap / Annulla | | come nell'editor |

- Durante il gesto: il vecchio andamento resta tratteggiato in grigio e un'etichetta sotto il dito mostra valore e posizione ("Attack 85 ms · 5.3.1").
- La barra di conferma sotto la lane dice cosa cambierà ("sostituisce gli eventi di Attack da 5.1 a 6.1, dentro Take 2. Gli altri controlli non cambiano") e offre **Ascolta il tratto**, **Annulla** e **Fatto**. Solo Fatto manda la richiesta al server: un gesto confermato = un livello di undo.

### 4.4 Editor MIDI ([schermata 3](https://claude.ai/artifact/Ns2CuakU9Q94yhsy5umSK6#artboard-Editor))

- La lane della velocity diventa la lane dei controlli, con **chip** al posto del menu: `Velocity`, poi i controlli registrati sulla clip (pallino giallo), poi **+ Altro controllo…**, che apre lo stesso menu della 4.2.
- La lane usa la stessa griglia, lo stesso zoom e la stessa testina del piano roll. Mostra in trasparenza i punti d'inizio delle note.
- Strumenti Matita / Linea / Cancella a destra della fila di chip. Selezione, snap e undo sono quelli dell'editor.
- Mostra solo gli eventi della clip aperta, come fa il piano roll.

## 5. Backend

### 5.1 Identificatore del controllo

Una stringa, uguale in API, client e lang:

| Controllo | ID | Valori |
| --- | --- | --- |
| Control change | `cc:<0-127>` | 0–127 |
| Pitch bend | `pb` | −8192…8191 |
| Aftertouch di canale | `at` | 0–127 |
| Parametro Mug-73 | `m73:<id>` (id di `mug73_params.PARAMS`) | unità della pagina, convertite con `encode`/`decode` |

### 5.2 Lettura

`GET /api/daw/automation/list?channel=N` → controlli presenti sulla traccia, con il numero di eventi e la clip (per il gruppo "Registrati" e per i pallini).

`GET /api/daw/automation?channel=N&ctrl=cc:74[&clip=ID]` → `{revision, ctrl, points: [{beat, value, clip}], min, max, unit}`.

- I gruppi Mug-73 si leggono con `mug73_params.group_at` e diventano un punto ciascuno.
- Il server restituisce tutti i punti. È il client a raggrupparli per pixel quando ce ne sono più di quanti se ne possano disegnare.
- Ricalcolo solo a revisione cambiata, come per la mappa delle note.

### 5.3 Scrittura: sostituisci un tratto

`POST /api/daw/automation/replace` con `{channel, ctrl, from_beat, to_beat, points: [{beat, value}], expected_revision}`.

- Toglie gli eventi di **quel solo controllo** in `[from_beat, to_beat)` e inserisce i nuovi punti. Le note e gli altri controlli non cambiano.
- Cancella = `points: []`. Matita, Linea e Valore fisso producono tutti questa richiesta.
- Linea e matita: il client crea un punto ogni passo di snap, o 1/32 con lo snap libero, e scarta i valori uguali al precedente.
- Ogni nuovo evento appartiene alla clip che contiene il suo beat (D3, sez. 6.4 del contratto).
- Mug-73: ogni punto diventa il gruppo di 4 CC di `group_bytes`, tutti sullo stesso beat.
- Pitch bend: 14 bit, come i byte che arrivano dalla tastiera.
- Atomica, con revisione, un livello di undo, rifiutata durante il Record (`RECORDING_ACTIVE`) e sulle tracce del batterista (`_refuse_drum_edit`), come `edit_events_batch`.
- `_chase_controllers` legge gli eventi, quindi ripartendo a metà brano il valore modificato si sente senza altro lavoro. Va comunque coperto da un test.

- Rifiutata se il playback è attivo e se un punto cade fuori da ogni clip (sezione 8, decisioni 1 e 2).

### 5.4 Ascolta il tratto

Il tratto si conferma prima (Fatto), poi "Ascolta il tratto" fa Play da `from_beat - 1 battuta` a `to_beat`. Se non va, l'undo lo toglie. Nessuna anteprima lato server (sezione 8, decisione 3).

## 6. Fasi

| Fase | Contenuto | Fatto quando |
| --- | --- | --- |
| 1 | API di lettura (5.1, 5.2), lane in sola lettura nell'editor MIDI con i chip e il menu (4.2, 4.4) | Registri l'attacco su Mug-73 e nell'editor vedi la curva con i valori in ms |
| 2 | API `replace` (5.3), strumenti di modifica nell'editor (4.3), undo | Correggi l'attacco senza registrare di nuovo e lo senti in playback, anche ripartendo a metà |
| 3 | Lane in Studio sotto la traccia (4.1), pulsante Automazione con pallino, barra di conferma | Stesso risultato di 2, senza aprire l'editor |
| 4 (separata) | Tempo map e curva del tempo | Proposta a parte |

Per ogni fase:
- test Python in `tests/test_automation_view.py` (lettura, decodifica Mug-73, clip, `replace`, undo, chase)
- test del modello client in `editor_model.js` (diradamento, punti di matita e linea)
- testi in `static/lang/it.json` ed `en.json`

## 7. Prestazioni sul Pi

- La lettura decodifica solo una traccia e solo un controllo, su richiesta. Preparare 16000 eventi per il playback costa circa 180 ms sul Pi Zero 2 W: questa lettura ne tocca una frazione. Va misurata sul Pi con una traccia piena di manopole.
- Il disegno è tutto sul tablet (canvas).
- Una modifica invalida la cache del playback come ogni altra modifica dell'editor. Per ora si modifica solo a trasporto fermo (sezione 8). Per riaprire la modifica durante il play, misurare prima che non produca buchi o xrun.

## 8. Decisioni (2026-12-04)

1. **La matita, la linea e il valore fisso lavorano solo dentro le clip**, per coerenza con il resto (ownership D3). Fuori da una clip la lane mostra la curva ma non accetta gesti di modifica; `replace` rifiuta i punti che non cadono in una clip (`VALIDATION_FAILED`, `details.reason`).
2. **Niente modifica durante il play, per ora.** Gli strumenti di modifica sono disattivati mentre il trasporto va (come l'undo nell'editor), con il motivo scritto accanto senza spostare i comandi. `replace` rifiuta la richiesta se il playback è attivo. Si potrà riaprire dopo la misura della sezione 7.
3. **Ascolta il tratto = conferma e poi undo.** "Fatto" applica il tratto (un livello di undo); "Ascolta il tratto" fa Play da una battuta prima del tratto alla sua fine. Se non va, si annulla con l'undo. Nessuna anteprima non confermata.
4. **Sulle tracce Mug-73 i CC 74/71/73/72 restano nel menu, in fondo** al gruppo "Comuni" (dopo Chorus), non nascosti.
