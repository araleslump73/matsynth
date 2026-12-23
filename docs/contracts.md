# MatSynth: contratti dati, API ed eventi (fase `ui-contracts`)

Stato: **normativo** per le fasi `ui-shell`, `ui-routing`, `ui-persistence`, `ui-live`, `ui-studio`, `ui-editor`, `ui-offline-settings`, `ui-acceptance`. Nessun codice applicativo e' stato modificato in questa fase: tutto cio' che segue e' da implementare, salvo dove e' scritto "oggi" (comportamento attuale verificato leggendo il sorgente del ramo di lavoro, HEAD `304977b`).

Parole chiave: **DEVE / MUST** = obbligatorio; **NON DEVE / MUST NOT** = vietato; **DOVREBBE / SHOULD** = raccomandato, scostarsi solo con motivo scritto nell'handoff; **PUO' / MAY** = facoltativo. Riferimenti al codice nella forma `file:funzione` (i numeri di riga invecchiano: cercare per nome). Percorsi: `app.py`, `daw_recorder.py`, `index.html` = `home/matteo/matsynth_web/...`; `startfluid.sh` = `home/matteo/startfluid.sh`.

Esempi JSON eseguibili: `docs/schemas/*.json`, verificati da `tests/test_contract_examples.py` con il validatore/migratore di riferimento `tests/contract_reference.py` (specifica eseguibile di sez. 3-6, nessuna dipendenza; `ui-persistence` PUO' portarlo in `project_store.py` e poi far importare al test il modulo reale). In caso di discordanza tra testo ed esempi prevale il testo, e la discordanza va corretta.

## Indice

1. [Convenzioni generali e unita' musicali](#1-convenzioni-generali-e-unita-musicali)
2. [Formato delle risposte, errori, ack e timeout](#2-formato-delle-risposte-errori-ack-e-timeout)
3. [Parte e routing](#3-parte-e-routing)
4. [Scena versionata e migrazione dei preset legacy](#4-scena-versionata-e-migrazione-dei-preset-legacy)
5. [Progetto nativo `.matsynth.json`](#5-progetto-nativo-matsynthjson)
6. [Modello DAW: eventi, coppie, clip, undo, revisioni](#6-modello-daw-eventi-coppie-clip-undo-revisioni)
7. [Import/export MIDI (SMF)](#7-importexport-midi-smf)
8. [API HTTP](#8-api-http)
9. [Eventi Socket.IO](#9-eventi-socketio)
10. [Avvio e MIDI (ex `legacy` / `managed`)](#10-avvio-e-midi-ex-modalita-legacy--managed)
11. [Fasi: ordine, ownership, interfacce; anomalie e test](#11-fasi-ordine-ownership-interfacce-anomalie-e-test)
12. [Criteri di accettazione per fase](#12-criteri-di-accettazione-per-fase)
13. [Deviazioni e punti da confermare con l'utente](#13-deviazioni-e-punti-da-confermare-con-lutente)

---

## 1. Convenzioni generali e unita' musicali

### 1.1 Identificatori

| Oggetto | Tipo / formato | Regola |
| --- | --- | --- |
| Parte, traccia | intero `0..15` | ID logico/API zero-based; etichetta utente = ID + 1. Relazione 1:1: la parte N e' la configurazione sonora della traccia N. |
| Canale MIDI (`input.channel`, `destination.channel`) | intero `0..15` | Campo separato dall'ID della traccia; etichetta utente 1-16. |
| `channel` nelle route DAW esistenti (`/api/daw/track/<ch>/...`, body `channel`) | intero `0..15` | **E' l'ID della traccia**, non un canale MIDI (nome storico conservato per compatibilita'). |
| Clip | intero `>= 1` | Unico nel progetto (contatore globale `next_clip_id`, non per traccia), mai riusato nello stesso progetto (sez. 6.4). |
| Scena | stringa, regex Python `^[\w-]{1,64}$` (Unicode) | Nuove scene: `s-` + 12 cifre esadecimali minuscole (es. `s-3fa91c0b7d22`). Scene legacy: lo *stem* del nome file (es. `legacy_decay`), vedi 4.2. |
| Progetto | stringa, stessa regex | Nuovi progetti: `p-` + 12 cifre esadecimali minuscole. |
| Alias dispositivo | stringa, regex `^[a-z0-9][a-z0-9-]{0,31}$` | Scelto/derivato dall'etichetta utente, unico nel registro dispositivi (sez. 3.4). |

Gli ID sono opachi per il client: NON DEVE costruirli ne' derivarne significato; nelle URL li codifica con `encodeURIComponent`.

### 1.2 Tempo musicale

- Le posizioni sono in **beat** (`float`, `>= 0`); **un beat = una semiminima** (quarto). E' gia' cosi' oggi: `daw_recorder.py:_record_loop` salva `beat = secondi / beat_duration`.
- Tempo: una **tempo map a gradini** (`tempo_map.py`, gemello `static/js/tempo_map.js`; proposta `docs/proposte/traccia-tempo.md`), lista `[{beat, bpm}]` ordinata, primo punto a beat 0, bpm `30..300` a due decimali, al massimo 1000 punti; dal punto in poi vale il suo tempo fino al successivo (una rampa e' una scala di gradini, come i `set_tempo` di un file MIDI). Senza traccia Tempo la map ha un solo punto: il BPM del brano (`bpm`, `daw_recorder.py:set_bpm` fa clamp `30..300`). Metro **N/D** unico per il brano (`meter.py`, gemello in `static/js/units.js`; proposta `docs/proposte/metro-libero.md`): `beats_per_measure` = N `1..16`, `beat_unit` = D in `{2, 4, 8, 16}` (4 = quarto, 8 = ottavo; assente = 4), `beat_groups` = raggruppamento delle pulsazioni (lista di interi che somma N, es. 7/8 = `[2, 2, 3]`; `null`/assente = automatico: /2 e /4 una pulsazione per gruppo, /8 e /16 gruppi da 3 se N e' multiplo di 3, altrimenti da 2 con un 3 in fondo). Durata della battuta in quarti `bar_beats = N * 4 / D` (7/8 = 3.5), pulsazione `4 / D`. Il BPM resta **quarti al minuto** anche in /8: cambiare metro non sposta note ne' audio, cambia solo stanghette, click e batterista. `get_state`, `daw_tick`, note map, density e note dell'editor portano `beats_per_measure`, `beat_unit`, `beat_groups`, `bar_beats` (del metro della battuta 1) e `meter_changes`.
- **Cambi di metro** a meta' brano (`meter_map.py`, gemello `static/js/meter_map.js`): `meter_changes` = `[{bar, beats_per_measure, beat_unit?, beat_groups?}]` ordinati, `bar` = numero di battuta **da 1** (`2..10000`: la battuta 1 e' il metro del brano sopra), al massimo 256; un cambio che ripete il metro precedente sparisce. Il cambio e' ancorato al **numero di battuta**: cambiando un metro prima, i cambi dopo restano alla loro battuta (e si spostano nei battiti). Le note non si spostano mai: cambiano stanghette (righello, griglia, BBT), click (l'accento conta dall'inizio di ogni battuta), preconteggio (metro del punto da cui parte il Record) e batterista (una clip che attraversa cambi suona a tratti, ognuno col suo metro contato dall'inizio del tratto: niente intro ripetuta, fill prima del cambio; un tratto in un metro che non sa suonare resta muto). `PUT /api/daw/meter {changes, expected_revision?}` li sostituisce tutti (annullabile, "Cambia metro"; `[]` li toglie); `POST /api/daw/time_signature` cambia solo la battuta 1.
- Click e preconteggio: un click per pulsazione (ottavi in /8); inizio battuta = nota accentata (76), inizio gruppo = nota normale (77) piena, altre pulsazioni = 77 piu' piano. `count_in_beats` e' in quarti, multiplo della pulsazione (3.5 = una battuta di 7/8). Quando cade il click (preconteggio, Play, Record; tempo map e loop) lo calcola solo `beat_click.py`; lo suona `matape` (porta JACK `matape:click`, suono sintetizzato) e le note 76/77 sono la riserva senza JACK.
- Secondi = `tempo.b2s(beat)` (somma dei gradini; con un solo punto esattamente `beat * 60 / bpm`), battiti = `tempo.s2b(secondi)`. In `daw_recorder.py` non esiste piu' `beat_duration`: ogni conversione passa dalla map. Il campo `timeline_position` di `get_state`/`daw_tick` e' in **secondi**; la posizione in beat si calcola lato client con la map (`tempoMap.of(daw).s2b`, `studio_model.positionBeats`), non esiste un campo `current_beat` (vedi anomalia A8). `get_state` porta `tempo` = i gradini della traccia Tempo, `null` se la traccia non c'e'; `bpm` resta il tempo a beat 0.
- Visualizzazione: `battuta.pulsazione.sedicesimo` (`units.beatsToBBT(b, N, D)`; coi cambi di metro `meterMap.of(daw).bbt(b)`), con `battuta = floor(b / bar_beats) + 1`, `pulsazione = floor((b mod bar_beats) / (4/D)) + 1`, `sedicesimo` = sedicesimi dentro la pulsazione + 1 (in /4: `beat.sedicesimo` di sempre); secondi nel dettaglio.
- I beat NON DEVONO essere arrotondati quando si salvano o si spostano dati (il `repr` dei float Python fa round-trip esatto). L'arrotondamento a 4 decimali esiste solo nelle risposte di visualizzazione (`get_full_note_map`, `get_events_decoded`) e NON DEVE essere riusato come valore di scrittura senza snap esplicito.

### 1.3 Snap e griglie (centralizzazione delle etichette)

Valori in beat, etichette in valori di nota. Tabella unica, DEVE vivere in un solo modulo client (`static/js/units.js`, owner `ui-shell`) e in nessun altro posto:

| Valore (beat) | Etichetta UI | Note |
| --- | --- | --- |
| `0` | Libero | nessuno snap |
| `1` | 1/4 | semiminima |
| `0.5` | 1/8 | croma |
| `0.25` | 1/16 | |
| `0.125` | 1/32 | |
| `0.0625` | 1/64 | |

Migrazione etichette (anomalia A12): oggi `index.html` `#daw-snap-grid` e `#pr-snap-grid` hanno gli stessi `value` ma etichette "frazione di beat" (`1`, `1/2`, `1/4`, `1/8`, `1/16`), mentre `#quant-grid` usa gia' le etichette corrette. Solo le etichette cambiano: i valori restano in beat, nessun dato salvato contiene lo snap (non c'e' persistenza oggi, nessun `localStorage`), quindi **nessuna migrazione dati**. Le griglie di quantizzazione valide restano `{1, 0.5, 0.25, 0.125, 0.0625}` (`app.py:daw_quantize`).

### 1.4 JSON e file

- Codifica UTF-8; file su disco scritti compatti (`separators=(',', ':')`, `ensure_ascii=False`, `allow_nan=False`). Le risposte HTTP restano quelle di `jsonify`.
- Le mappe per traccia nello stato DAW esistente (`armed`, `muted`, `clips`, ...) hanno chiavi stringa `"0".."15"` in JSON (effetto di `jsonify` su chiavi int): il client DEVE accettarle cosi'. I nuovi documenti (scena, progetto) usano **array di 16 elementi** con indice = ID.
- Orari: stringhe `"YYYY-MM-DD HH:MM:SS"` ora locale del Pi (stesso formato dei preset legacy). Il Pi non ha RTC: gli orari sono informativi e NON DEVONO guidare logica (il controllo "file cambiato" usa `st_mtime_ns` + `st_size`, sez. 5.6).

---

## 2. Formato delle risposte, errori, ack e timeout

### 2.1 Busta standard (superset compatibile)

`index.html` oggi controlla `data.status === 'ok'` / `ack.status` e legge `data.message` in circa 40 punti. La busta nuova e' quindi un **superset** di quella attuale.

Successo:

```json
{"ok": true, "status": "ok", "message": "Scena richiamata", "revision": 1700000001234, "warnings": []}
```

- `ok: true` e `status: "ok"` DEVONO essere entrambi presenti in ogni risposta JSON nuova.
- Il payload sta **al primo livello** sotto chiavi con nome (`part`, `parts`, `scene`, `project`, `clips`, ...), come gia' fanno quasi tutte le route attuali. Eccezione storica conservata: `GET /api/daw/state` mette lo stato sotto `data`.
- `message` (italiano, per l'utente) e' facoltativo nei successi.
- `warnings` facoltativo: lista di `{code, message, details}` (codici in 2.4). Un successo con warning DEVE essere mostrato come tale, non come successo pieno.
- Le route DAW che mutano contenuto DEVONO includere `revision` (sez. 6.6).

Errore:

```json
{"ok": false, "status": "error", "message": "Revisione obsoleta: aggiorna e riprova",
 "error": {"code": "REVISION_CONFLICT", "message": "Revisione obsoleta: aggiorna e riprova",
           "details": {"expected_revision": 41, "current_revision": 43}}}
```

- `ok: false`, `status: "error"`, `message` (= `error.message`) e `error: {code, message, details}` DEVONO essere presenti. `details` e' un oggetto (eventualmente `{}`), mai `null`.
- `code` e' un valore della tabella 2.3, in MAIUSCOLO_CON_UNDERSCORE, stabile: il client decide in base a `code`, mai al testo.
- Per gli errori di validazione `details` DEVE contenere `path` (percorso nel documento, es. `parts[3].cc.75`) e `reason`.

Regole di compatibilita':

1. Le route **nuove** DEVONO usare la busta completa.
2. Le route **esistenti** toccate da una fase DEVONO aggiungere `ok` e (sugli errori) `error`, conservando `status`, `message`, i campi di payload attuali e **lo stesso codice HTTP** per le condizioni d'errore gia' esistenti (es. "nessun canale armato" resta 400). Le condizioni d'errore nuove usano i codici di 2.2.
3. Route legacy a testo semplice (`/select_prog`, `/cc`, `/set_effect`, `/reset_channel`, `/load_sf2`) e route che rispondono con un array nudo (`/list_sf2`, `/get_instruments`, `/api/presets/list`, `/api/daw/midi/list`) restano **invariate** finche' esiste un chiamante legacy; i nuovi client usano gli equivalenti JSON di sez. 8. Le route nuove NON DEVONO mai rispondere con array nudi o testo.
4. `static/js/api.js` (owner `ui-shell`) normalizza: esito = `HTTP 2xx` **e** (`body.ok === true` oppure, se `ok` manca, `body.status === 'ok'`, oppure body array/testo per le route legacy elencate al punto 3). Un HTTP non-2xx e' sempre un errore anche se il body e' illeggibile.

### 2.2 Codici HTTP

| HTTP | Quando |
| --- | --- |
| 200 | Successo (anche con `warnings`). |
| 201 | Creazione di una risorsa con ID nuovo (scena, progetto, dispositivo). |
| 202 | Lavoro avviato ma non concluso (solo `POST /api/soundfont/load`): l'esito arriva da stato/evento. |
| 400 | Richiesta malformata: JSON illeggibile, tipo errato, campo obbligatorio mancante, valore fuori intervallo di un parametro. |
| 404 | Risorsa inesistente (scena, progetto, clip, file MIDI/SF2, alias). |
| 409 | Conflitto con lo stato corrente: trasporto attivo, revisione obsoleta, modifiche non salvate, nome esistente, sovrapposizione clip, conferma richiesta. Lo stato del server e' invariato. |
| 413 | File caricato oltre il limite (progetto 2 MiB, sez. 5.8; MIDI 5 MiB come oggi). |
| 422 | Documento (scena, progetto, file MIDI) leggibile ma semanticamente non valido o di versione non supportata. Stato invariato. |
| 500 | Errore interno o di disco (`INTERNAL`, `DISK_ERROR`, `DISK_FULL`). |
| 503 | Dipendenza non disponibile: FluidSynth (console 9800 o porta MIDI interna), porta MIDI esterna, oppure applicazione interrotta a meta' (`PARTIAL_APPLY`, con `details.committed`). |

### 2.3 Codici d'errore (`error.code`)

| Codice | HTTP | Significato / quando |
| --- | --- | --- |
| `BAD_REQUEST` | 400 | Vedi 2.2. `details.field`. |
| `NOTHING_TO_UNDO` | 400 | Undo/redo con pila vuota (HTTP 400 conservato da `app.py:daw_undo`). |
| `NO_ARMED_TRACK` | 400 | Record senza tracce armate (HTTP 400 conservato da `app.py:daw_start_recording`). |
| `NOTHING_TO_PLAY` | 400 | Play senza dati o gia' in Play (HTTP 400 conservato da `app.py:daw_start_playback`). |
| `NOT_FOUND` | 404 | `details.kind` in `scene`, `project`, `clip`, `midi_file`, `soundfont`, `device`. |
| `NAME_EXISTS` | 409 | Nome scena/progetto gia' usato (confronto case-insensitive). `details.existing_id`. |
| `TRACK_LIMIT` | 409 | Aggiungi traccia con tutte le 16 gia' in uso (6.9). |
| `LAST_TRACK` | 409 | Togli traccia sull'ultima rimasta (6.9). |
| `DRUM_CLIP` | 409 | Modifica nota per nota o trasposizione su una clip batterista non bloccata (la trasposizione della clip: anche bloccata, finche' non e' convertita in MIDI). |
| `DRUM_METER` | 409 | Batterista nuovo o modificato in un metro che non sa suonare (battute da una pulsazione: 1/4, 1/8...); `details.meter` = `"N/D"`. |
| `DRUM_LOCKED` | 409 | Modifica (impostazioni o "Altra variante") di una clip batterista bloccata, o blocco chiesto insieme ad altre modifiche; `details.clip_id`. Sbloccarla (`drums.locked: false`) si puo' sempre, anche insieme ad altre modifiche. |
| `TRANSPORT_ACTIVE` | 409 | Serve trasporto fermo (Play o Record attivi). `details.is_playing`, `details.is_recording`. |
| `RECORDING_ACTIVE` | 409 | Operazione vietata solo durante Record (editing indicizzato, cambio input, seek). |
| `GUITAR_BUSY` | 409 | `PATCH /api/parts/<t>` verso la chitarra Classica (`cguitar`) mentre un'altra traccia attiva la usa gia': guitard suona una traccia alla volta. `details.part_id`, `details.track` (0-based). |
| `REVISION_CONFLICT` | 409 | `expected_revision` diversa dalla corrente (sez. 6.6). |
| `UNSAVED_CHANGES` | 409 | Progetto o scena modificati e richiesta senza `discard_changes: true`. `details.scope` in `project`, `scene`. |
| `SOUNDFONT_CHANGE_REQUIRED` | 409 | La scena/progetto richiede un SoundFont diverso da quello caricato. `details.required`, `details.loaded`. |
| `SOUNDFONT_MISSING` | 409 | Il SoundFont richiesto non esiste in `SF2_DIR`. `details.required`. |
| `SOUNDFONT_LOADING` | 409 | Un caricamento SoundFont e' in corso. |
| `SOUNDFONT_IN_USE` | 409 | Il SoundFont e' in uso, salvato per l'avvio o predefinito: non si cancella. `details.file`. |
| `PORTS_UNAVAILABLE` | 409 | Preflight: parti con porta `missing`/`ambiguous`/`unbound`/`offline` e richiesta senza `allow_partial: true`. `details.parts: [{part_id, alias, direction, status}]`. |
| `CLIP_OVERLAP` | 409 | Riservato: con l'ownership per ID (D3, sez. 6.4) le operazioni su clip non lo producono piu'. |
| `CLIP_RESIZE_WOULD_EXCLUDE` | 409 | Ridimensionamento che lascerebbe fuori eventi posseduti. `details.min_end_beat`. |
| `DEST_NOT_EMPTY` | 409 | Duplicazione su traccia con eventi senza `confirm_overwrite: true`. |
| `FILE_CHANGED` | 409 | Salva: il file su disco e' cambiato dall'apertura/ultimo salvataggio. Riprovare con `overwrite: true`. |
| `NO_CURRENT_FILE` | 409 | Salva senza progetto su file: usare Salva come. |
| `DEVICE_IN_USE` | 409 | Eliminazione alias usato da parti. `details.parts`. |
| `FOLDER_NOT_EMPTY` | 409 | Eliminazione di una cartella di Libreria con file o sottocartelle. `details.path`. |
| `EMPTY_CLIPBOARD` | 409 | Incolla con appunti vuoti. |
| `NOT_INTERNAL_PART` | 409 | Comando solo-FluidSynth (route legacy `/select_prog`, `/reset_channel`) su parte esterna. |
| `OPERATION_IN_PROGRESS` | 409 | Un'altra operazione di sessione e' in corso (Salva, Salva come, Apri, Nuovo, Import MIDI sostitutivo/Aggiungi, richiamo scena, PATCH/DELETE/upload progetto: sez. 5.6). Nessuna attesa lato server; stato invariato; il client mostra un avviso breve e NON riprova da solo. |
| `VALIDATION_FAILED` | 422 | `details.path`, `details.reason`. |
| `UNSUPPORTED_VERSION` | 422 | `schema_version` superiore a quella supportata o formato sconosciuto. `details.found`, `details.supported`. |
| `IMPORT_NEEDS_CONVERSION` | 422 | SMF con piu' di 1000 cambi di tempo, metro non 3/4-4/4, metri multipli o BPM fuori da 30..300, con `convert: false` esplicito (assente = conversione, D26). `details.issues`. |
| `PAYLOAD_TOO_LARGE` | 413 | `details.limit_bytes`. |
| `SYNTH_UNAVAILABLE` | 503 | Console FluidSynth non raggiungibile o porta MIDI interna assente. |
| `AUDIO_UNAVAILABLE` | 503 | Esportazione audio impossibile: JACK spento, nessun synth collegato alle uscite, `matrec` non installato o non partito. |
| `NET_NO_HOTSPOT` | 409 | Riavvio in hotspot senza profilo hotspot: va prima impostata la password. |
| `NET_UNAVAILABLE` | 503 | Gestione della rete assente (`nmcli`, aiutante `matsynth-net` o permesso sudo). |
| `NET_FAILED` | 500 | `nmcli`/aiutante non riuscito o in timeout. |
| `PORT_UNAVAILABLE` | 503 | Record senza input utilizzabile, Play senza alcuna destinazione disponibile, invio su porta assente. `details.tracks`/`details.alias`. |
| `DRUM_KIT_FAILED` | 503 | Kit di batteria non caricato in FluidSynth (4.6.1): il canale 10 resta sul SoundFont. |
| `PARTIAL_APPLY` | 503 | Sequenza interrotta a meta' (es. FluidSynth caduto durante un richiamo). `details.committed` (bool: la parte non sonora e' stata applicata?), `details.applied_parts`, `details.failed_parts`. MAI presentato come successo. |
| `DISK_FULL` | 500 | `ENOSPC` in scrittura; file precedente intatto. |
| `DISK_ERROR` | 500 | Altro errore I/O; file precedente intatto. |
| `INTERNAL` | 500 | Eccezione non prevista. |

**HTTP legacy vs tabella.** La colonna HTTP vale per le route nuove e per le condizioni d'errore nuove. Sulle route **esistenti** una condizione d'errore che oggi ha gia' un codice HTTP lo conserva (regola 2.1.2) anche se la tabella ne indica un altro: `api_common.err(code, message, details=None, http=None)` usa la tabella se `http` e' `None` e accetta un override esplicito, usato SOLO per gli override elencati in 8.1 ("Override HTTP legacy"). I client DEVONO decidere su `error.code`, mai sul solo codice HTTP (che serve solo a distinguere successo/errore).

### 2.4 Codici di warning (`warnings[].code`)

`SOUNDFONT_UNSPECIFIED` (scena senza SoundFont: applicata sul SoundFont caricato), `PART_UNAVAILABLE` (parte saltata con consenso `allow_partial`), `SHARED_DESTINATION`, `SHARED_INPUT`, `DOUBLE_MONITOR` (sez. 3.6), `MONITOR_HANDLED_BY_ALSA` (modalita' legacy, sez. 10), `UNPAIRED_NOTE_ON` (note-on senza note-off nel documento), `CLIP_OVERLAP_PRESENT` (progetto aperto con clip sovrapposti ed eventi senza `clip_id`: assegnati con la migrazione di 6.4), `BANK_NOT_REPRESENTABLE` (export SMF, sez. 7.3), `IMPORT_DROPPED_EVENTS` (SysEx/realtime scartati all'import, con conteggi), `ORGAN_NOT_APPLIED` (richiamo/apertura: comandi dell'organo salvati non applicati), `EPIANO_NOT_APPLIED` / `SOLINA_NOT_APPLIED` / `MELLOTRON_NOT_APPLIED` / `AMSYNTH_NOT_APPLIED` / `DX7_NOT_APPLIED` / `MATDRUM_NOT_APPLIED` / `CGUITAR_NOT_APPLIED` (idem per le manopole del piano elettrico, della Solina e della chitarra Classica, e per voce e manopole del DX7), `IMPORT_CONVERTED` (import con `convert: true` o con `convert` assente, D26; `details.issues`), `PLAYBACK_TRACKS_UNAVAILABLE` (Play avviato ma alcune tracce hanno destinazione non disponibile), `LEGACY_FIELD_DEFAULTED` (scena legacy con campi assenti riempiti dai default, sez. 4.3), `MUG73_NOT_SAVED` (Mug-73 non risponde al salvataggio: restano le manopole gia' nel file, se c'erano), `MUG73_NOT_APPLIED` (richiamo/apertura: manopole salvate non applicate), `DRUM_KIT_UNKNOWN` / `DRUM_KIT_MISSING` / `DRUM_KIT_FAILED` (richiamo/apertura: batteria salvata non caricata, il canale 10 usa il SoundFont, 4.6.1).

Esportazione audio (`audio_export.py`): `AUDIO_EXTERNAL_TRACKS` (tracce su strumenti esterni, non nel file), `AUDIO_DROPPED` (disco lento: buchi), `AUDIO_CLIPPED` (volume oltre il massimo), `AUDIO_SILENT` (file muto). `AUDIO_FAILED` non e' un codice HTTP: sta in `export.error.code` quando la registrazione fallisce a meta'.

### 2.5 Socket.IO: ack

- Gli eventi client->server esistenti (`cc_update`, `effect_update`, `transport_cmd`) rispondono con un ack che DEVE seguire la stessa busta di 2.1 (oggi `{status, message?}`: aggiungere `ok`/`error`, conservando `status`/`message`).
- Il client DEVE passare sempre una callback d'ack per i comandi e trattare l'assenza di ack entro il timeout come **esito sconosciuto**.
- Fallback HTTP (gia' presente in `index.html`: se `dawSocket.connected` e' falso usa la route HTTP equivalente) DEVE restare: un comando NON DEVE essere inviato su entrambi i canali.

### 2.6 Timeout e comportamento del client

| Tipo di richiesta | Timeout client |
| --- | --- |
| Ack Socket.IO | 3 s |
| HTTP ordinario | 8 s |
| Apri/Salva/Salva come/upload progetto, richiamo scena, avvio caricamento SoundFont, import MIDI | 30 s |

- **Timeout non significa successo.** Allo scadere il client DEVE mostrare "Esito non confermato", rileggere lo stato autoritativo (`GET /api/daw/state`, `GET /api/parts`, `GET /api/projects/current`, `GET /api/soundfont/status` secondo il dominio) e NON DEVE ripetere automaticamente operazioni non idempotenti (incolla, taglia, aggiungi nota, salva come).
- Ogni azione nuova DEVE attendere l'esito (HTTP o ack) prima di aggiornare l'interfaccia come riuscita; durante l'attesa il controllo e' disabilitato o mostra uno stato "in corso".
- Le richieste di editing DAW dello stesso client DEVONO essere serializzate (una alla volta): ogni risposta porta la nuova `revision` da usare nella successiva (sez. 6.6).
- Su `connect` (anche riconnessione) il client DEVE rileggere lo snapshot completo (stato DAW, parti, progetto, scena, SoundFont, porte) prima di riabilitare i comandi.

---

## 3. Parte e routing

Owner implementazione: `ui-routing` (modulo nuovo `midi_router.py` + route in `app.py`). Consumatori: `ui-persistence` (scene/progetti includono le parti), `ui-live`/`ui-studio` (pannello sonoro e inspector).

### 3.1 Schema della parte (configurazione persistente)

Una parte e' un oggetto con **esattamente** queste chiavi (tutte obbligatorie tranne `keys`; chiavi extra -> `VALIDATION_FAILED`):

| Campo | Tipo | Regole |
| --- | --- | --- |
| `part_id` | int `0..15` | Uguale all'indice nell'array delle 16 parti. |
| `input` | oggetto | `{device_alias, channel}`. |
| `input.device_alias` | stringa alias o `null` | `null` = **nessun ingresso**: la traccia non riceve eventi live, non registra (Record la segnala, sez. 3.7) e non c'e' monitor. NON significa "tutti gli ingressi" ne' "ingresso predefinito". |
| `input.channel` | int `0..15` o `null` | `null` = tutti i canali di quell'ingresso: ogni traccia che corrisponde riceve gli eventi (l'UI DEVE dirlo esplicitamente). |
| `destination` | oggetto | `{kind, device_alias, channel}`. |
| `destination.kind` | `"internal"` \| `"external"` | |
| `destination.device_alias` | `null` se `internal`; alias stringa se `external` | |
| `destination.channel` | int `0..15` | Canale MIDI di uscita; gli eventi di playback/monitor/preview vengono rimappati su questo canale. |
| `monitor` | bool | Inoltro live dell'ingresso alla destinazione (sez. 3.5). |
| `sound` | oggetto, forma dipendente da `destination.kind` | Interno: `{bank, program, name}`; esterno: `{bank_msb, bank_lsb, program, name}`. |
| `sound.bank` (interno) | int `0..16383` | **Numero di bank FluidSynth** cosi' come lo usa la console (`select <ch> <sf_id> <bank> <prog>`, `app.py:select_prog`): tipicamente `0`, `128` = percussioni. NON e' una coppia MSB/LSB. |
| `sound.program` (interno) | int `0..127` | |
| `sound.bank_msb`, `sound.bank_lsb`, `sound.program` (esterno) | int `0..127` o `null` | `null` = non inviare quel messaggio. Nessuna conversione automatica da bank SoundFont a bank Roland. |
| `sound.name` | stringa `<= 64` o `null` | Interno: nome dello strumento FluidSynth (informativo, es. da `inst`). Esterno: nome assegnato dall'utente; NON DEVE essere un nome FluidSynth. |
| `cc` | oggetto | Chiavi stringa in `{"7","10","71","72","73","74","75","91","93","85","86","87","88","89"}` piu' `"102"`..`"119"` e `"20"`, `"21"`, `"22"`, `"23"`, `"24"`, `"90"` (forma della pennata e Ritmo della chitarra, vedi **Mano destra della chitarra**), valori int `0..127`. Interno: le prime 7 chiavi OBBLIGATORIE; `91` (reverb) e `93` (chorus), mandate d'effetto per parte, sono OPZIONALI anche per le interne (assenti = non inviate: progetti, scene e tastiere esistenti non cambiano finche' non si toccano). `85`, `86`, `87` sono comandi del router, OPZIONALI, mai mandati come CC: `85` sustain (0 = quello del SoundFont; 1..127 -> NRPN di FluidSynth sul generatore 37 `sustainVolEnv`, `midi_router.sustain_nrpn`), `86` strum e `87` velocita' dello strum (fasce e tempi di `strum.py`, uguali a guitard; valgono solo per le parti interne con una chitarra del SoundFont, banco 0 programmi 24-31). Esterno: sottoinsieme qualsiasi (chiave assente = non inviato). |
| `keys` | oggetto, FACOLTATIVO | Estensione di tastiera `{lo, hi, octave, pedal}`. Assente = tutta la tastiera, ottava 0, pedale acceso. |
| `keys.lo`, `keys.hi` | int `0..127`, `lo <= hi` | Tasti **fisici** che suonano la parte, estremi compresi. |
| `keys.octave` | int `-4..4` | Applicata dopo il range; una nota che esce da `0..127` non suona. Ignorata (ma conservata) sulle batterie: canale 10 o banco 128 di FluidSynth, Matdrum. |
| `keys.pedal` | bool, facoltativo | `false` = CC64, CC66 e CC67 della tastiera non arrivano alla parte. Assente = `true`. |

Nomi CC (unico mapping, uguale a `app.py:control`/`handle_cc_update`): `7` volume, `10` pan, `71` resonance, `72` release, `73` attack, `74` cutoff, `75` decay, `91` reverb, `93` chorus; comandi del router `85` sustain, `86` strum, `87` velocita' dello strum.

Esempi validi: `docs/schemas/part_internal.json`, `docs/schemas/part_external.json`. Esempi non validi con codice atteso: `docs/schemas/invalid_cases.json`.

### 3.2 Default (anche per la migrazione)

Parte N di default (= comportamento di oggi: input canale N -> FluidSynth canale N, monitor interno via ALSA):

```json
{"part_id": 0,
 "input": {"device_alias": "keyboard-main", "channel": 0},
 "destination": {"kind": "internal", "device_alias": null, "channel": 0},
 "monitor": true,
 "sound": {"bank": 0, "program": 0, "name": null},
 "cc": {"7": 100, "10": 64, "71": 64, "72": 64, "73": 64, "74": 64, "75": 64}}
```

- Unica eccezione: la parte 9 (canale 10) ha `sound.bank = 128` (batteria interna suggerita, non imposta agli esterni).
- `keyboard-main` e' l'alias creato al primo avvio dal bootstrap del registro (3.4).
- Default di una parte che passa a `external` senza `sound`/`cc` nella stessa richiesta: `sound = {bank_msb: null, bank_lsb: null, program: null, name: null}`, `cc = {}`, **`monitor = false`** salvo `monitor: true` esplicito nella stessa richiesta (piano sez. 7: esterno con monitor inizialmente spento). Ritorno a `internal`: `sound`/`cc` = default sopra (con bank 128 se `destination.channel == 9`), monitor invariato.

### 3.3 Dove vive lo stato delle parti

- Stato corrente: `last_state.json`, chiave nuova **`parts`** (array di 16 parti, schema 3.1), scritta con il writer debounced/atomico esistente (`app.py:save_state`/`_schedule_state_flush`, sotto `STATE_LOCK`).
- La chiave legacy `channels` DEVE restare aggiornata per le parti interne (`bank`, `program`, `volume`, `pan`, `attack`, `release`, `decay`, `cutoff`, `resonance`) finche' esistono chiamanti legacy (`restore_settings`, `api_capture_current_config`, `daw_midi_save`, `presets.html`). Unico punto di scrittura: una funzione `save_part(part)` in `app.py` (owner `ui-routing`) che aggiorna entrambe nella stessa scrittura.
- Avvio: se `parts` esiste la si usa; altrimenti la si costruisce da `channels` con la stessa mappa di 4.3 (campi assenti = default 3.2) e routing di default. `restore_settings` applica le parti interne via console come oggi e le esterne via router se la porta e' disponibile.

### 3.4 Registro dispositivi, alias e descrittori porta

File `home/matteo/matsynth_web/midi_devices.json` (scrittura atomica, sez. 5.5; esempio `docs/schemas/midi_devices.json`):

```json
{"schema_version": 1,
 "devices": [
  {"alias": "keyboard-main", "label": "Tastiera principale",
   "input": {"client": "FANTOM-08", "port": "FANTOM-08 MIDI 1"},
   "output": null, "controls": null},
  {"alias": "fantom", "label": "FANTOM-08",
   "input": {"client": "FANTOM-08", "port": "FANTOM-08 MIDI 1"},
   "output": {"client": "FANTOM-08", "port": "FANTOM-08 MIDI 1"},
   "controls": ["7", "10", "74", "71"]}]}
```

- Un alias rappresenta uno strumento; `input`/`output` sono **descrittori** (o `null` = non associato in quella direzione). `controls` = CC sonori dichiarati supportati dall'esterno (chiavi di 3.1); `null` = nessuno dichiarato: l'UI mostra solo l'editor eventi generico (piano sez. 5).
- **Descrittore** = nome porta normalizzato, senza dati runtime. Da un nome mido/rtmidi ALSA (forma attesa `"<client>:<porta> <client_id>:<port_id>"`, es. `"FANTOM-08:FANTOM-08 MIDI 1 20:0"`; FluidSynth: `"FLUID Synth (1234):Synth input port (1234:0) 128:0"`):
  1. togliere il suffisso finale `\s\d+:\d+$` (numero client/porta ALSA, runtime);
  2. togliere ogni `\s?\(\d+(:\d+)?\)` (PID, runtime);
  3. dividere al primo `:` in `client` e `port` (trim). Senza `:` -> `client` = nome intero, `port` = `""`.
  La forma esatta dei nomi sul Pi e' **da verificare su hardware** (`ui-routing` DEVE registrarla nell'handoff); la funzione di normalizzazione DEVE essere una sola (`midi_router.normalize_port_name`) e coperta da test con i nomi di esempio sopra.
- Numero client ALSA, PID e nome runtime completo sono solo dati runtime, MAI persistiti.
- **Bootstrap** (solo se `midi_devices.json` non esiste): crea `keyboard-main` con `input` = descrittore della porta che la selezione legacy (`daw_recorder.py:_init_midi_ports`, parole chiave FANTOM > SINCO > USB, escluso Midi Through) sceglierebbe **se e solo se il candidato e' unico** per la parola chiave vincente; altrimenti `input: null` (stato `unbound`, l'utente associa in Impostazioni). Le parole chiave non vengono piu' usate dopo il bootstrap.
- Porte escluse dalle proposte normali (restano visibili con `?all=1`, con motivo): client `System`, `Midi Through`, client che iniziano con `RtMidi` (porte proprie di mido/rtmidi), e, tra gli input, `FLUID Synth`. In uscita `FLUID Synth` e' marcata `internal: true` e non e' proposta come esterna.
- **Destinazione interna**: risolta dal router come l'unica porta di uscita il cui `client` (dopo normalizzazione) **inizia con** `"FLUID Synth"`. Non si usa piu' `'128:0' in nome` (`_init_midi_ports` oggi). Zero porte -> interno `missing`; piu' di una -> `ambiguous` (nessuna scelta automatica).

### 3.5 Stati porta, monitor, invio

Stato di un alias in una direzione (`input`/`output`), calcolato a runtime dal router:

| Stato | Significato | Etichetta UI |
| --- | --- | --- |
| `available` | esattamente una porta reale corrisponde al descrittore, ed e' aperta | disponibile |
| `missing` | nessuna porta corrisponde | assente |
| `ambiguous` | piu' porte corrispondono (due strumenti identici); serve una scelta esplicita (`POST /api/midi/devices/<alias>/select`), valida solo fino alla prossima riconnessione | ambigua |
| `unbound` | descrittore `null` in quella direzione | non associato |
| `offline` | la porta corrispondeva ma apertura/invio sono falliti; errore registrato ed emesso (`midi_error`) | errore |

- Nessun fallback: con stato diverso da `available` il router NON DEVE inviare/leggere su un'altra porta.
- Un solo lettore per input aperto, attivo anche fuori da Record (svuota la coda di continuo); il recorder si aggancia al flusso del router per le tracce armate. NON DEVE esistere un secondo consumatore `iter_pending()` della stessa porta (oggi `start_recording` e `_record_loop` leggono direttamente `self.midi_input`).
- Polling porte: il router DOVREBBE rileggere l'elenco porte ogni 2 s (solo enumerazione, nessun I/O MIDI) ed emettere `ports_status` **solo se cambia**. Al ritorno di una porta, prima di nuovi invii, DEVE inviare il cleanup (note-off tracciati + CC64=0 + CC123) sulle rotte MatSynth di quella porta e mostrare lo stato di ripristino.
- **Monitor**: ogni evento canale ricevuto da un input disponibile viene confrontato con le parti (`input.device_alias` uguale e `input.channel` uguale o `null`); per ogni parte con `monitor: true` viene inviato **una volta** alla destinazione, con il canale rimappato su `destination.channel`. Monitor e registrazione sono indipendenti: si registra anche con monitor spento; mute/solo NON influenzano la registrazione e (da D35) silenziano anche il monitor della parte, rilasciando subito le note live tenute. Nessun invio di Local Control. Nessun inoltro di SysEx, clock o realtime.
- **Estensione di tastiera** (`keys`, 3.1): vale per il monitor e per la registrazione, che scrive cio' che si sente (note gia' filtrate e spostate). NON vale per playback, preview e band, che passano da `send_track`: il filtro sta nella callback d'ingresso (`_make_input_callback`), prima della traduzione del MIDI learn. Anche `_band_ctl` e l'ascolto della band vengono prima: sentono la tastiera intera.
  - Per ogni porta e canale una tabella precalcolata (`note_table`) da' per ogni tasto i gruppi `(semitoni, parti monitor, parti che ricevono)`; il recorder riceve una chiamata per nota risultante. Il note-off e il polytouch usano la riga del loro note-on (`_InPort.held`), anche se range o ottava sono cambiati nel frattempo.
  - Pitch bend, aftertouch di canale e gli altri CC passano sempre.
  - Spegnere `pedal` a pedale premuto manda subito il valore 0 dei pedali premuti a quella parte (e nel take, se registra), attraverso la traduzione del MIDI learn. Riacceso a pedale premuto, vale dalla pressione successiva. Se un'altra parte tiene il pedale sullo stesso canale della stessa destinazione, il rilascio dal vivo non parte: il pedale e' uno solo (dx7, epiano, solina, mellotron, amsynth, mug73 e cguitar ne hanno uno per tutti i canali).
  - Una traccia che suona con la tastiera stessa (monitor spento, Local Control) non e' limitabile dal Pi: `keys` vale solo per la registrazione.
- Playback, preview note, CC/bank/program e monitor DEVONO passare dalla **stessa** risoluzione della destinazione (`midi_router`). Porte condivise tra tracce, una apertura per porta, invii serializzati (un lock per porta, mai tenuto durante attese di rete o caricamento SF2). Nessun thread per nota o per traccia.
- I comandi sonori interni (bank/program/CC) continuano a passare dalla console 9800 come oggi oppure dalla porta MIDI interna: `ui-routing` sceglie e documenta UNA via per tipo di comando. In entrambi i casi l'esito e' "inviato", non "confermato" (`app.py:send_fluid` per `set/select/cc` ritorna `"OK"` senza leggere risposta; stringa vuota = errore di socket).
- Il router traccia le note inviate per `(porta, canale, nota)`; il note-off DEVE raggiungere la destinazione originale anche se il routing e' cambiato nel frattempo.
- **Click**: traccia propria (muto = `metronome_enabled`, solo, volume, suono, uscite), senza record e senza clip; mai registrato in una traccia e mai inviato a un esterno. Esce da `matape:click` sulle uscite scelte (`click.outputs`, numeri da 1; la matrice e l'EQ non lo toccano). Senza JACK o con un `matape` senza quell'uscita ripiega su FluidSynth, canale 10 = `9`, note 76/77 (nessun cambio program). Il solo zittisce tracce MIDI e audio. `volume` (0..1), `sound` (`beep|wood|cowbell|tick|sticks`) e `outputs` si salvano in `last_state.json` (`click`), mai nel progetto; il solo non si salva. Stato in `daw_state_update.click` = `{outputs, volume, sound, solo}`. API: `GET /api/click` -> `{click: {..., enabled}, sounds, channels, separate}`; `POST /api/click` con uno o piu' di `outputs, volume, sound, solo` (`400 BAD_REQUEST`); `POST /api/click/preview` (una battuta di prova, `409 TRANSPORT_ACTIVE`).
- Interno indisponibile NON impedisce tracce esclusivamente esterne.

### 3.6 Conflitti (avvisi, non errori)

Calcolati su ogni `GET /api/parts` e nella risposta di `PATCH /api/parts/<id>`, lista `conflicts`:

| `type` | Condizione | Significato per l'utente |
| --- | --- | --- |
| `shared_destination` | >= 2 parti con stessa (`kind`, `device_alias`, `channel`) | condividono suono e CC sullo strumento: cambiare l'una cambia l'altra; nessun isolamento audio. |
| `shared_input` | >= 2 parti con stesso `input.device_alias` e canali che si intersecano (uguali o uno `null`) | ogni evento arriva a tutte: se armate registrano entrambe. |
| `double_monitor` | `shared_input` + stessa destinazione + entrambe `monitor: true` | ogni nota suona due volte sulla stessa destinazione. |

Formato: `{"type": "shared_destination", "parts": [1, 4], "destination": {...}}`. Il backend NON DEVE risolvere i conflitti da solo. Contano solo le parti delle tracce attive (6.9): uno slot non in uso non suona e non confligge.

### 3.7 Regole di trasporto legate al routing

- **Record** (`daw_recorder.py:start_recording` + route): DEVE fallire **prima** di impostare `is_recording` se una qualsiasi traccia armata non ha un input utilizzabile (`device_alias` `null` o stato diverso da `available`): `503 PORT_UNAVAILABLE`, `details.tracks: [{track, alias, status}]`. Corregge l'anomalia A3 (oggi `is_recording=True` fittizio). Scelta piu' severa del minimo del piano (vedi D7).
- La traccia N registra gli eventi che corrispondono all'input della **parte N** (alias + canale o `null`), non piu' "canale MIDI == N" (`_record_loop` oggi filtra `msg.channel in recording_channels`; con il routing di default il risultato e' identico).
- Record con Play gia' attivo: `409 TRANSPORT_ACTIVE` (oggi parte un secondo thread di playback: anomalia A23, evidenza statica).
- **Play**: se nessuna traccia da suonare ha destinazione disponibile -> `503 PORT_UNAVAILABLE` e `is_playing` resta `false` (anomalia A3). Se solo alcune: avvio con warning `PLAYBACK_TRACKS_UNAVAILABLE` (`details.tracks`); quegli eventi non vengono inviati.
- **Ritorno al punto di partenza dopo Record (decisione utente, D6)**: per poter registrare altri strumenti sullo stesso intervallo, dopo lo Stop di una registrazione la posizione di trasporto DEVE tornare al punto in cui il Record e' iniziato. Regole: (a) vale SOLO dopo uno Stop di Record (`record_stop`, `stop_all` in Record, errore che interrompe il Record); dopo un semplice Play, Pausa o Stop di Play la posizione resta dov'e' (nessun rewind implicito); (b) lo implementa il **backend** (non il client): all'avvio del Record il DAW memorizza `record_start_beat` (in beat, per restare corretto anche se cambia il BPM) e allo stop imposta `timeline_position` a quel punto, poi emette un solo `daw_state_update`; il client NON deve piu' fare calcoli con `recordStartPosition`; (c) e' un'opzione, ATTIVA di default: parametro `return_to_start` (bool, default `true`) di `record_start` (socket e `POST /api/daw/record/start`); se `false` la posizione resta dove il Record e' stato fermato; la UI Studio espone l'interruttore "Torna all'inizio dopo Record" e ne conserva il valore nelle preferenze (`prefs`, sez. 9) senza stato persistente lato backend; (d) i dati registrati e le clip non cambiano; il ritorno e' solo di posizione. Il backend espone `record_start_beat` (o `null`) in `daw_state_update` finche' il Record e' attivo e fino al ritorno, per diagnostica. Implementazione: `ui-studio` (anomalia A24, corretta cosi'), con test di unita' su `stop_recording`.
- **Stop di Record**: le note ancora aperte (note-on senza note-off) ricevono un note-off al beat di stop, e un CC64 >= 64 non chiuso riceve CC64=0 al beat di stop, prima del sort e della creazione clip. Cosi' nessun take resta con note pendenti.
- Stop, pausa, seek, fine/ripartenza loop, mute/solo durante il playback (che oggi agiscono solo al giro successivo perche' `_collect_playback_events` fotografa gli eventi a inizio giro: anomalia A25, evidenza statica), cambio routing di una parte, PANIC: DEVONO rilasciare note e sustain interessati (note-off tracciati + CC64=0 sui canali coinvolti + CC123).
- **PANIC**: su tutte le destinazioni in uso (interna + esterne aperte), tutti i 16 canali: note-off tracciati, CC64=0, CC123, CC120 (inviati sempre: "dove supportati" non e' rilevabile). Oggi solo CC123 sull'uscita FluidSynth (anomalia A6).
- Cambio `input` di una parte durante Record: `409 RECORDING_ACTIVE`. Cambio destinazione/suono/CC: sempre consentito (con rilascio note sulla vecchia destinazione).
- Inviare MIDI a uno strumento esterno NON conferma il suo stato sonoro: le risposte riportano `delivery: "sent"` o `"failed"`, mai "verificato".

---

## 4. Scena versionata e migrazione dei preset legacy

Owner: `ui-persistence` (modulo nuovo `project_store.py`: schema, validazione, I/O atomico, adattatori legacy; route in `app.py`). Consumatore UI: `ui-live`.

### 4.1 Schema v1

Chiavi esatte (extra -> `VALIDATION_FAILED`):

| Campo | Tipo | Regole |
| --- | --- | --- |
| `format` | `"matsynth.scene"` | Assente o diverso -> non e' una scena v1 (vedi 4.2 per il rilevamento legacy). |
| `schema_version` | int | Supportata: `1`. Maggiore -> `422 UNSUPPORTED_VERSION`, file non toccato. |
| `id` | stringa ID (1.1) | Stabile: non cambia con rinomina. |
| `name` | stringa `1..64` | Unica tra le scene (case-insensitive). |
| `created`, `modified` | stringa orario (1.4) | `created` legacy conservato verbatim (anche `"Unknown"`). |
| `soundfont` | `{"file": "<nome>.sf2"}` o `null` | `file` = nome base in `SF2_DIR` (`/usr/share/sounds/sf2/`), niente separatori di percorso. `null` = scena senza SoundFont richiesto. |
| `globals` | `{gain, reverb_level, chorus_level}` | `gain` 0..10, `reverb_level` 0..1, `chorus_level` 0..10 (limiti FluidSynth; l'UI attuale usa 0..3 / 0..1 / 0..1). Solo FX **interni**: NON controllano l'audio degli esterni. |
| `parts` | array di esattamente 16 parti (3.1) | `parts[i].part_id == i`. Routing incluso. |

Favoriti e ordine NON stanno nella scena: file `home/matteo/matsynth_web/library.json` `{"schema_version":1,"scene_favorites":[id...],"scene_order":[id...]}` (owner `ui-persistence`, scrittura atomica). Fuori da `PRESETS_DIR` per non comparire nell'elenco legacy (`app.py:api_presets_list` elenca ogni `*.json` di `PRESETS_DIR`).

Esempio completo: `docs/schemas/scene_v1.json`.

**Chiavi facoltative (2026-12-02, "salvare tutto")**. Assenti nei file precedenti: il richiamo allora non tocca la cosa corrispondente. Una versione precedente di MatSynth rifiuta i file che le hanno (`VALIDATION_FAILED`).

| Campo | Dove | Contenuto |
| --- | --- | --- |
| `mug73` | scena, e `sound` del progetto | `{values: {id: numero}, wheel?, pattern?, name?, level_db?}`: risposta di mug73d a `{"t":"get"}` piu' il livello rispetto a FluidSynth (-12..12 dB). |
| `mix` | solo scena | 16 voci `{active, mute, solo, name, color}`. |
| `transport` | solo scena | `{bpm, beats_per_measure, beat_unit?, beat_groups?}` (metro come in 1.2; `beat_unit` e `beat_groups` scritti solo se diversi da 4 e automatici). |
| `drum_kit` | scena, e `sound` del progetto | `"pearl"`, `"zeppelin"` o `"drs"` (4.6.1). Scritto solo con un kit attivo; **eccezione alla regola qui sopra**: assente = batteria dal SoundFont, e il richiamo la rimette. |
| `fx` | solo `sound` del progetto | `{v: 2, instances: [{id, type: "eq"\|"rev"\|"comp"\|"drive"\|"cab"\|"chorus"\|"phaser"\|"trem"\|"delay", mode: "insert"\|"send", on, params, sources, sends, out}]}`: EQ multibanda (`eq`: 18 manopole 0..1 di `peq.h`, taglia-bassi + 4 bande con tipo/frequenza/guadagno/Q; `peq` e' un sinonimo storico), riverbero (0..1, `pre` e `lowcut` come da rev_link) e pedali da chitarra (solo manopole 0..1, chiavi e predefiniti in `fx_types.py`, formule in unita' vere in `static/js/fx_pedals.js` e nei DSP di `home/matteo/mateq`) a istanze libere (al massimo 16, con un limite per tipo e un budget di carico `fx_types.BUDGET`: il carico e' la somma dei `cost`, misurati contro il riverbero = 1). `insert`: le `sources` entrano nell'effetto; `send` (solo rev, chorus e delay): `sends` = livello 0..1 per sorgente; `out` = coppia (`"1,2"`) o `fx:<id>` (catena). Non nelle scene. All'apertura si applicano a matfx e si salvano in `last_state.json`; un progetto senza `fx` lascia com'e' lo stato. Formato dei progetti precedenti `{eq: {enabled, low, mid, high}, reverb: {enabled, mix, decay, damp, pre, lowcut}}`: ancora letto (le istanze eq1 e rev1 si ricavano dalle coppie salvate); i dB `low/mid/high` non si convertono: l'EQ multibanda parte piatto. Validazione: `project_store.validate_fx`; modello in `fx_link.py`. |

Richiamo/apertura: per ogni parte FluidSynth suono e CC, e `91`/`93` a 0 se la parte non li ha. Solo all'apertura di un progetto (e in Nuovo) si invia prima `cc <ch> 121 0`: nel richiamo di una scena no, per non rilasciare le note tenute col pedale. `mix` e `transport` si applicano prima del suono; una traccia con note resta attiva e tiene nome e colore, e se in Studio ci sono note `transport` non si applica. Il richiamo non crea una voce di Annulla. Le manopole di Mug-73 si mandano (`{"t":"preset"}`) dopo le parti, con 0,3 s di attesa se una parte suona con Mug-73 (il suo Program Change ricarica il preset). Una manopola girata nel pannello di Mug-73 segna scena e progetto modificati; mute, solo e tempo segnano modificato il progetto ma non la scena. L'EQ del main resta dell'impianto: non e' in scene ne' progetti.

**Cartelle di Libreria**: virtuali, in `library.json` (`folders: {scenes: [percorso], songs: [percorso]}`, `folder_of: {scenes: {id: percorso}, songs: {...}}`). I file non si spostano e gli ID non cambiano. Percorso `A/B`, al massimo 6 livelli, nomi `1..40` senza `/` e `\\`.

### 4.2 File, ID e coesistenza con i preset legacy

- Le scene v1 stanno in `PRESETS_DIR` (`/home/matteo/matsynth_web/presets/`) come `<id>.json`. Una sola libreria: le API legacy `/api/presets/*` e le nuove `/api/scenes/*` leggono la stessa cartella.
- **Rilevamento**: file con `format == "matsynth.scene"` -> v1; file senza `format` con almeno una tra `channels`/`global_settings`/`font` -> **legacy**; altro -> elencato con `valid: false`, `error.code = VALIDATION_FAILED`.
- ID di un file legacy = stem del nome file (`legacy_decay.json` -> `legacy_decay`). Stem che non rispetta la regex 1.1 -> `valid: false` (resta usabile dalla pagina legacy).
- La lettura NON DEVE mai riscrivere un file legacy. La migrazione avviene in memoria a ogni lettura (funzione pura `migrate_legacy_preset(data, file_stem) -> scene_v1`).
- **Salva** (PUT) su una scena legacy: prima copia il file originale in `PRESETS_DIR/.legacy_backup/<nome file>` (solo se la copia non esiste gia'), poi scrive la v1 **nello stesso file** (stesso ID = stem). `.legacy_backup` e' una cartella: `api_presets_list` la ignora (filtra `endswith('.json')`).
- Rinomina (PATCH `name`) cambia solo `name` nel file: ID e nome file restano. Corregge per le scene nuove la sovrascrittura silenziosa di `app.py:api_presets_rename` (anomalia A10b); la route legacy di rinomina DEVE comunque rispondere `409 NAME_EXISTS` invece di sovrascrivere un file esistente.
- Adattatore inverso per la pagina legacy (`presets.html` resta attiva fino a `ui-offline-settings`): `GET /api/presets/load/<file>` su un file v1 DEVE restituire la **forma legacy** (`scene_to_legacy_preset`: `name`, `created`, `font`, `channels[16]` con `channel, bank, program, volume, pan, attack, release, decay, cutoff, resonance, instrument_name` solo per parti interne, `global_settings`); su un file legacy restituisce il contenuto verbatim (test `test_load_returns_file_content`). `api_presets_list` su un file v1 riporta `font = soundfont.file` (o `"N/A"`).

### 4.3 Mappa di migrazione legacy -> v1 (campo per campo)

Forma legacy (da `app.py:api_presets_save` e `api_capture_current_config`, fixture `tests/fixtures/presets/*.json`):
`{name, created, font, channels: [{channel, bank, program, attack, release, decay, cutoff, resonance, volume, instrument_name, pan?}], global_settings: {gain, reverb_level, chorus_level}}`.

| Legacy | v1 | Se assente | Note |
| --- | --- | --- | --- |
| (nome file) | `id` | — | stem del file. |
| `name` | `name` | stem del file | |
| `created` | `created` | `"Unknown"` | verbatim (come `api_presets_list`). |
| (nessuno) | `modified` | = `created` | |
| `font` | `soundfont` | `null` | `""` o assente -> `null`; altrimenti `{"file": font}`. |
| `global_settings.gain` | `globals.gain` | `1.0` | default identici a `api_presets_apply`. |
| `global_settings.reverb_level` | `globals.reverb_level` | `0.4` | |
| `global_settings.chorus_level` | `globals.chorus_level` | `0.4` | |
| `channels[k].channel` | indice della parte | voce ignorata se `null` (come oggi) | valore fuori `0..15` -> `VALIDATION_FAILED`. Duplicati: vince l'ultima voce (equivale all'applicazione sequenziale legacy). |
| `channels[k].bank` | `parts[ch].sound.bank` | `0` (`128` per ch 9) | numero di bank FluidSynth, invariato (`select ch sf bank prog`). |
| `channels[k].program` | `parts[ch].sound.program` | `0` | |
| `channels[k].instrument_name` | `parts[ch].sound.name` | `null` | `"Not Set"` -> `null`. |
| `channels[k].volume` | `parts[ch].cc["7"]` | `100` | |
| `channels[k].pan` | `parts[ch].cc["10"]` | `64` | Oggi mai salvato da `api_capture_current_config` (vedi D1). |
| `channels[k].resonance` | `parts[ch].cc["71"]` | `64` | |
| `channels[k].release` | `parts[ch].cc["72"]` | `64` | |
| `channels[k].attack` | `parts[ch].cc["73"]` | `64` | |
| `channels[k].cutoff` | `parts[ch].cc["74"]` | `64` | |
| `channels[k].decay` | `parts[ch].cc["75"]` | `64` | **CC75 conservato** (non CC72/CC73). |
| (nessuno) | `parts[ch].input/destination/monitor` | default 3.2 | I preset legacy erano solo interni per costruzione. |
| canale non elencato | `parts[ch]` | default 3.2 completa | Vedi D2. |
| chiavi sconosciute | — | ignorate | restano nel file originale/backup. |

Valori non interi o fuori `0..127` (bank fuori `0..16383`, globali fuori limite) -> la scena e' `valid: false` con `VALIDATION_FAILED` e `details.path`; nessun clamp silenzioso. Ogni campo riempito da default produce, nella risposta di `GET /api/scenes/<id>`, un warning `LEGACY_FIELD_DEFAULTED` con `details.paths` (cosi' l'UI puo' segnalare "pan non salvato nel preset originale: verra' centrato").

Esempio eseguibile: `tests/fixtures/presets/legacy_decay.json` migrato = `docs/schemas/scene_from_legacy_decay.json` (verificato dal test).

**La route legacy `POST /api/presets/apply` mantiene la propria semantica** (applica solo i canali elencati e solo i campi presenti: test `test_apply_minimal_uses_defaults_and_no_channel_commands`), con due correzioni assegnate a `ui-persistence`: invia `cc <ch> 10 <pan>` se `pan` e' presente (test `test_DESIRED_apply_pan_sends_cc10`) e persiste lo stato effettivo dei canali applicati in `last_state.json` (`parts` + `channels`). Il SoundFont resta non caricato da quella route (test `test_apply_does_not_load_soundfont`).

### 4.4 Cattura (Salva / Salva come)

- Il backend cattura lo stato **corrente autoritativo** (`last_state.json` `parts`, SoundFont caricato, globali): il client NON invia le parti (diversamente da `presets.html` oggi, che fa `GET /api/capture_current_config` e poi rimanda tutto in `POST /api/presets/save`).
- `soundfont` catturato = SoundFont realmente caricato secondo lo stato SF (4.6), non solo la chiave `font` dello stato.
- Salva come con nome gia' esistente -> `409 NAME_EXISTS` (`details.existing_id`); la sovrascrittura richiede `overwrite_id` esplicito (dopo conferma utente). Nessun suffisso silenzioso, nessuna perdita del nome corrente. (La route legacy `api_presets_save` conserva il suffisso `_2` solo per `presets.html`: vedi D16.)
- Dopo Salva/Salva come la scena salvata diventa la **scena corrente** e `scene_state.dirty = false`.
- `api_capture_current_config` (legacy) DEVE aggiungere `pan` per canale (additivo) cosi' anche i preset salvati dalla pagina legacy conservano il pan.

### 4.5 Preflight e richiamo

`POST /api/scenes/<id>/preflight` (nessun effetto collaterale) e `POST /api/scenes/<id>/recall` (rifa' il preflight, poi applica). Body (tutti facoltativi): `{"discard_changes": false, "allow_partial": false}`.

Ordine dei controlli del preflight (il primo che fallisce determina l'errore):

1. Scena valida (4.1/4.3) -> altrimenti `422 VALIDATION_FAILED`/`UNSUPPORTED_VERSION`.
2. Play o Record attivi -> `409 TRANSPORT_ACTIVE`. **Il backend NON ferma il trasporto**; l'UI mostra la spiegazione e un comando Stop. Il cambio vista resta consentito.
3. Caricamento SoundFont in corso -> `409 SOUNDFONT_LOADING`.
4. Scena corrente modificata (`scene_state.dirty`) e `discard_changes` non vero -> `409 UNSAVED_CHANGES` (`details.scope: "scene"`): l'UI propone Salva / Scarta / Annulla (Salva = salva la scena corrente e riprova; Scarta = riprova con `discard_changes: true`).
5. `soundfont` della scena: `null` -> ok con warning `SOUNDFONT_UNSPECIFIED`; uguale al caricato -> ok; diverso ed esistente in `SF2_DIR` -> `409 SOUNDFONT_CHANGE_REQUIRED` (`details.required`, `details.loaded`); inesistente -> `409 SOUNDFONT_MISSING`. Nessuna sostituzione silenziosa con un altro SoundFont/General MIDI.
6. Porte: per ogni parte esterna (e per l'interno se usato) stato `available`; altrimenti, senza `allow_partial: true` -> `409 PORTS_UNAVAILABLE` con l'elenco. Con `allow_partial: true` le parti indisponibili sono saltate (warning `PART_UNAVAILABLE`), mai reindirizzate altrove.

Risposta del preflight riuscito: `{"ok": true, "status": "ok", "preflight": {"soundfont": {"required": "...", "loaded": "...", "match": true}, "parts": [{"part_id": 0, "action": "apply" | "skip_unavailable", "destination_status": "available"}]}, "warnings": [...]}`.

**Cambio SoundFont = due passi orchestrati dal client** (vedi D9): (a) conferma utente dell'interruzione possibile del suono, `POST /api/soundfont/load`, attesa dello stato `loaded` (4.6); (b) `recall`. Un solo SoundFont globale; nessun precaricamento.

Applicazione (`recall`), in quest'ordine, senza tenere lock durante l'I/O verso FluidSynth o le porte:

1. Per ogni parte il cui routing cambia: rilascio note/sustain sulla vecchia destinazione (3.7).
2. Globali interni (`set synth.gain`, `set synth.reverb.level`, `set synth.chorus.level`).
3. Per ogni parte applicata: interno -> `select <ch> <sf_id> <bank> <program>` + i 7 CC; esterno -> CC0 (`bank_msb` se non `null`), CC32 (`bank_lsb` se non `null`), Program Change (se non `null`), poi i CC presenti; sempre sul `destination.channel`.
4. Persistenza dello **stato effettivo** (parti applicate + parti saltate con la loro configurazione desiderata conservata, globali, scena corrente) in `last_state.json` in UNA scrittura.

Risposta: `200` con `{"recall": {"scene_id": "...", "parts": [{"part_id": 0, "result": "sent" | "skipped_unavailable" | "failed", "delivery": "sent"}]}, "warnings": [...]}` se nessuna parte e' `failed`. Se una qualsiasi parte e' `failed` (es. console 9800 caduta a meta') -> `503 PARTIAL_APPLY` con `details.applied_parts`, `details.failed_parts`, `details.committed: true` (la configurazione desiderata e' stata comunque salvata) e la scena corrente diventa `dirty: true`. Una sequenza parzialmente fallita NON DEVE essere mostrata come riuscita.

Dopo un richiamo riuscito: scena corrente = `id`, `scene_state.dirty = false`, evento `scene_state` + `parts_update`. Il **progetto** diventa `dirty` (il suo snapshot sonoro e' cambiato).

### 4.6 Stato SoundFont

Owner: `ui-persistence`. Stato in memoria (unico job alla volta):

```json
{"state": "loaded", "file": "GeneralUser-GS.sf2", "sf_id": 1, "error": null,
 "started_at": "2026-11-22 10:00:00", "finished_at": "2026-11-22 10:00:07"}
```

- `state` in `idle` (avvio, nessuna verifica ancora), `loading`, `loaded`, `failed`, `unknown` (risposta della console 9800 mancante o esito non confermato).
- `loaded` SOLO dopo verifica: l'output di `fonts` (gia' interrogato da `app.py:get_active_sf_id`) contiene il percorso del file richiesto; `sf_id` = ID letto da li'. Nessun ritardo fisso usato come verifica (oggi `send_fluid` per `load` fa `sleep(0.1)` e un solo `recv`).
- Il caricamento gira in un thread dedicato, sequenziale; nessun lock DAW/stato tenuto durante il caricamento. Richiesta durante `loading` -> `409 SOUNDFONT_LOADING`. Con Play/Record attivi -> `409 TRANSPORT_ACTIVE`.
- La console attende fino a 300 s la risposta al comando `load`; un timeout non dimostra che il caricamento sia fallito. Il client rilegge periodicamente lo stato mentre attende e non presenta un esito sconosciuto come fallimento certo.
- Ogni transizione emette `soundfont_status` (sez. 9). La chiave `font` di `last_state.json` si aggiorna solo a `loaded`.
- La route legacy `GET /load_sf2/<file>` (usata da `settings.html`) resta sincrona e testuale, aggiorna lo stesso stato e restituisce 503 se il caricamento non e' verificato.
- All'avvio `restore_settings` DEVE impostare lo stato (`loaded`/`failed`/`unknown`) con la stessa verifica.

### 4.6.1 Batteria del canale 10 (`drum_kits.py`)

- `drum_kit`: `null` = batteria del SoundFont caricato (comportamento storico), oppure `"pearl"` / `"zeppelin"` / `"drs"`: kit AVL rimappati GM (`tools/make_avl_kits.py`) e kit DRS Studio (`tools/make_drs_kit.py`), file `MatKit_Pearl.sf2` / `MatKit_Zeppelin.sf2` / `MatKit_DRS.sf2` in `SF2_DIR/drumkits/` (non compaiono fra i SoundFont, non si cancellano da li').
- Il kit e' un **secondo font** caricato accanto al banco, dopo di lui: il caricamento di un SoundFont scarica tutto, carica il banco e poi ricarica il kit. `sf_id` resta l'ID del banco (`get_active_sf_id` salta i font della cartella dei kit, perche' `fonts` elenca per primo l'ultimo caricato).
- Con un kit attivo, ogni `select` sul canale FluidSynth 9 (`drum_kits.select_command`: parti via router, ripristino all'avvio, preset legacy) diventa `select 9 <id kit> 128 0`. Il suono salvato nella parte non cambia e torna con `null`. Dopo ogni load/unload il canale 9 viene riapplicato.
- La scelta sta in `last_state.json` (`drum_kit`, il kit caricato davvero), nelle scene (chiave facoltativa di primo livello) e nel blocco `sound` dei progetti. Si scrive solo se e' un kit: **assente = `null`** (le scene salvate prima suonavano col SoundFont, e il richiamo ve le riporta). Valida se `null` o stringa `^[a-z0-9_-]{1,32}$`: un id sconosciuto non rende il file illeggibile.
- Richiamo scena / apertura progetto: il kit si cambia prima delle parti, solo se diverso. Kit sconosciuto, file mancante o non caricato -> si resta sul SoundFont con warning `DRUM_KIT_UNKNOWN` / `DRUM_KIT_MISSING` / `DRUM_KIT_FAILED`.
- Interfaccia: si sceglie dal menu Suono della parte FluidSynth sul canale 10 (`part_panel.js`), che si apre sulla categoria Batterie con le schede dei kit MatSynth in testa e sotto i kit del SoundFont. Scegliere un kit del SoundFont, o scorrere i suoni con le frecce, torna a `null`. `soundTitle` mostra il kit attivo (pannello, Suona, Studio); stato client nel dominio `drumkit`.
- **Round-robin del kit DRS.** Il formato SF2 non ha round-robin: `drs` ha, per ogni pezzo con piu' registrazioni, una zona per ogni "giro" su una **nota alias** (18-26, sotto la prima nota GM percussiva, 27) con campioni diversi (colpi veri registrati alla stessa dinamica, non la stessa velocity ritoccata). La tabella `rr` del kit in `drum_kits.KITS` elenca i giri: `{nota GM: (nota GM, alias, ...)}`; `drum_kits.rr_pools` la restituisce, `None` per i kit senza `rr` (AVL: un solo campione per strato, comportamento invariato). In `MidiRouter.send_track` (unico punto di invio) i note on/off delle parti **interne sul canale 10** diventano la nota del giro scelto da `drum_kits.RoundRobin`: mai lo stesso giro due volte di fila nel pool, il note off ritrova il giro aperto dal note on (note on con velocity 0 = note off). Non toccano la rimappatura: altri canali, destinazioni esterne, note fuori tabella, tutto cio' che passa da `_cut`. Il router non salva nulla: scene, progetti e `drummer.py` vedono solo le note GM. I giri sono pool di registrazioni intercalate per potenza, quindi ogni giro copre tutte le velocity. Le note alias non compaiono nell'interfaccia.
- Costruzione (sul PC, fuori dal repo): `python3 tools/make_drs_kit.py --donor MatSynth_Eq.sf2 --out <cartella> --g-start <abbassamento comune stampato da make_avl_kits.py>`. Legge da `drumgizmo.org` solo l'inizio di ogni registrazione del DRSKit 2.1 (zip da 2,8 GB con HTTP Range; `--source` accetta uno zip locale), somma i 13 microfoni in mono (fase e ritardo allineati), toglie la continua, calibra i livelli sul kit Jazz del donatore e scrive `MatKit_DRS.sf2` (~25 MB). **Licenza:** DRSKit 2.1 (DRSDrums / DrumGizmo.org) e' CC-BY 4.0; l'attribuzione e le modifiche (mix mono, tagli, livelli, mappatura) sono nel commento (ICMT) del SoundFont: va mantenuta, e citata dove il kit viene distribuito. Il file non e' nel repository.
- Confronto A/B riproducibile: `python3 tools/ab_drum_kits.py --a MatKit_Pearl.sf2 --b MatKit_DRS.sf2 --out <cartella>` (stesso pattern di `drummer.py`, livelli pareggiati; scrive wav e `report.md` con livelli, centroide spettrale, variazione fra colpi identici e campioni distinti per nota). Sono misure oggettive: non sostituiscono l'ascolto.
- Limite noto: un Program Change MIDI sul canale 10 (tastiera o brano) e' risolto da FluidSynth per numero fra tutti i font; il kit ha solo 128/0.

### 4.7 Scena corrente e flag "modificata"

- Stato backend `scene_state = {"scene_id": "s-..." | null, "name": "..." | null, "dirty": false}`, persistito in `last_state.json` chiave `scene` (debounced).
- `dirty` diventa `true` per ogni modifica di parte (suono, CC, routing, monitor), dei globali o del **SoundFont caricato** (`POST /api/soundfont/load` o `/load_sf2` riusciti: lo snapshot sonoro contiene `soundfont`), da qualunque client e via qualunque route (anche `cc_update`, `/cc`, `/select_prog`, `/set_effect`, `effect_update`). Le stesse modifiche rendono `dirty` anche il progetto (5.6). Torna `false` solo con Salva/Salva come/richiamo riuscito della scena. Mai "auto-salvataggio" della scena.
- Richiamo in due passi (D9): il preflight controlla `UNSAVED_CHANGES` **prima** del SoundFont, quindi l'utente sceglie Salva/Scarta prima del cambio SF; il caricamento SF del passo (a) rende di nuovo `dirty` la scena, percio' il client DEVE riportare nel passo (b) la decisione gia' presa (`discard_changes: true`) invece di richiederla.
- Dopo Apri progetto: `scene_id = null`, `name = null` ("Suono del progetto"), `dirty = false`.
- Evento `scene_state` solo quando un campo cambia (non a ogni CC).

---

## 5. Progetto nativo `.matsynth.json`

Owner: `ui-persistence` (`project_store.py` + route). Consumatore UI: `ui-studio` (Libreria > Progetti).

### 5.1 Schema v1

File `PROJECTS_DIR/<id>.matsynth.json`, con `PROJECTS_DIR = /home/matteo/matsynth_web/projects/` (nuova costante in `app.py`, da aggiungere a `tests/helpers.redirect_app_paths`). Chiavi esatte della radice (extra -> `VALIDATION_FAILED`; `devices`, `source_scene` e `event_clip_ids` facoltative):

| Campo | Tipo | Regole |
| --- | --- | --- |
| `format` | `"matsynth.project"` | Altro -> `422 UNSUPPORTED_VERSION`. |
| `schema_version` | int | Supportata `1`; maggiore -> `422 UNSUPPORTED_VERSION` (`details.found`, `details.supported`). |
| `id` | stringa ID | |
| `name` | stringa `1..64` | Unica tra i progetti (case-insensitive). |
| `created`, `modified` | stringa orario | |
| `transport` | oggetto | `{"bpm": 30..300 (numero), "beats_per_measure": 1..16, "beat_unit"?: 2|4|8|16, "beat_groups"?: [int], "loop": {"enabled": bool, "start_beat": >=0, "end_beat": >=0}, "tempo"?: [{"beat", "bpm"}], "meter_changes"?: [{"bar", "beats_per_measure", "beat_unit"?, "beat_groups"?}]}`; `meter_changes` come in 1.2, scritto solo se ci sono cambi; metro come in 1.2: `beat_unit` e `beat_groups` si scrivono solo se diversi da 4 e automatici, cosi' un progetto in 4/4 o 3/4 resta identico e si apre anche con le versioni vecchie (un progetto in 7/8 no: "campo non previsto"); `enabled: true` richiede `end_beat > start_beat` (come `daw_recorder.py:toggle_loop`). `tempo` (facoltativo) = la traccia Tempo: gradini come in 1.2, il primo a beat 0 con lo stesso `bpm` del trasporto; assente = nessuna traccia (un progetto con la traccia non si apre con una versione che non la conosce: "campo non previsto"). |
| `sound` | oggetto | **Snapshot sonoro completo**: `{"soundfont", "globals", "parts"}` con lo stesso schema del corpo della scena (4.1). Non e' un riferimento a una scena modificabile. |
| `source_scene` | `{"id", "name"}` o `null` | Solo informativo (da quale scena era partito il suono); MAI usato per ricaricare il suono. |
| `tracks` | array di esattamente 16 | `tracks[i].id == i`. Chiave opzionale `active` (bool): la traccia e' in uso (6.9). Assente (progetti scritti prima) = attive le tracce con note o clip, o la prima se nessuna ne ha; una traccia con dati e' comunque attiva. |
| `tracks[i].name` | stringa `1..32` | Come `rename_track` (tronca a 32). Default `"Track N"` (codice attuale). |
| `tracks[i].color` | int `0..15` | Indice palette (`set_track_color`). |
| `tracks[i].mute`, `tracks[i].solo` | bool | |
| `tracks[i].events` | array di `[beat, [b0, b1(, b2)]]` | Vedi 5.2. |
| `tracks[i].clips` | array di `{"id", "start_beat", "end_beat", "name", "created_at"}` | `id` int >= 1 unico nel progetto; `0 <= start_beat < end_beat`; `name` stringa `<= 64`; `created_at` numero (epoch s, come oggi). |
| `next_clip_id` | int | `>` di ogni `clips[].id`. |
| `event_clip_ids` | bool | Facoltativo (D27). `true` = documento con ownership per ID (D3): gli eventi senza terzo elemento sono liberi e la migrazione per intervalli di 6.4 NON si applica. Il writer lo scrive sempre `true`; assente o `false` = documento pre-D3 (migrato se nessun evento ha il terzo elemento). Tipo diverso da bool -> `VALIDATION_FAILED`. |
| `audio` | array di al massimo 8 tracce audio | Facoltativo: presente solo se il progetto ne ha (una versione precedente del codice lo rifiuta con `VALIDATION_FAILED`). Chiavi esatte di tracce e clip: vedi "Tracce audio" sotto la tabella. I file non sono nel documento. |
| `devices` | oggetto alias -> `{"label", "input", "output"}` | Facoltativo, informativo: descrittori (3.4) degli alias usati, per proporre l'associazione su un altro Pi. MAI associazione automatica. |

Esempio: `docs/schemas/project_v1.json`.

**Tracce audio** (`audio_tracks.py`, `docs/proposte/traccia-audio.md`). Fino a 8, numerate in Studio e nelle richieste delle clip `16 + id`. Nel documento `audio` e' un elenco di `{id, name, volume, mute, solo, clips, eq?}` (`eq` = `{low, mid, high}` in dB da -12 a 12, presente solo se non piatto; bande come l'EQ del main; `peq?` = EQ parametrico XR18, 18 valori 0..1 (`peq_link.py`, DSP `peq.h`), se presente vale al posto di `eq`; `PATCH {peq: [...]}` (anche piu' corto: il resto e' di fabbrica) o `{peq: null}` per tornare a `eq`; matape: comando `peq <traccia> v1..v18`, `GET /api/mixer` porta `peq` (lista o null) accanto a `eq` nelle strisce audio) e ogni clip e' `{id, file, name, channels, file_s, start_s, offset_s, dur_s}`: posizioni in SECONDI (l'audio non segue il BPM), `id` unici anche rispetto alle clip MIDI e minori di `next_clip_id`, `file` nella cartella comune `matsynth_web/audio_tracks/` (assente = clip `missing`, il progetto resta valido). Lo stato DAW ha `audio = {tracks, max, base, armed, input, error, underruns}` e le clip, in battiti, anche in `clips[16 + id]`; `clipboard.audio` dice di che tipo sono gli appunti. Route: `POST /api/audio_tracks`; `PATCH|DELETE /api/audio_tracks/<id>` (`name`, `volume`, `mute`, `solo`, `eq` anche con alcune sole bande; non annullabili); `POST /api/audio_tracks/<id>/arm` `{armed}`; `PUT /api/audio_tracks/<id>/file?name=&beat=` (corpo = il file) poi evento `audio_import`; `POST /api/audio_clips/<copy|cut|paste|move|resize|resize_start|split|merge|delete|duplicate|clear_range|clear_track>` con gli stessi corpi delle richieste MIDI (battiti, `channel` 16+); `GET /api/audio_peaks/<file>`; `GET|POST /api/audio_input` `{channels: [] | [n] | [n, n+1], latency_ms}` (in `last_state.json`: `audio_input`, `audio_latency_ms`); evento `audio_level`. Su una traccia le clip non si sovrappongono: quella spostata, incollata, duplicata o registrata toglie il pezzo che copre. Il file scaricato di un progetto non contiene l'audio. **Ascolto all'armo**: armata, una traccia audio (anche vuota) fa sentire subito l'ingresso, a trasporto fermo, in Play e in Record, passando per volume, mute/solo, EQ e send della traccia: insert su matape e ritorni si sentono gia' prima di registrare. Si registra l'ingresso asciutto. Comando matape `monitor 1 <traccia> <canali>` (`AudioEngine.sync(monitor=(traccia, guadagno, eq, canali))`, `_audio_monitor()`); disarmando sfuma in un periodo.

**Effetti per traccia audio** (uscite dirette di matape). Una traccia audio puo' avere insert solo suoi: nelle `sources` di un'istanza `insert` compare `matape_t<id>` (id 0..7, `fx_link.TRACK_KEYS`) al posto di `matape` (che resta il mix condiviso). Le chiavi `matape_t<id>` valgono solo in `sources` (mai in `sends` ne' in `audio_routes`): i send sono per traccia e passano sui bus aux. Una traccia con insert o uscita personale esce dalle porte `matape:t<id>_L/R` (comando matape `direct <maschera>`, bit i = traccia i; `AudioEngine.set_direct`, hook `jack_routes.on_direct`) e NON dal mix `out_L/R`; volume, mute/solo, EQ, ascolto all'armo e send restano della traccia. `jack_routes.apply` la collega ai suoi effetti (`fx_link.track_plan`): con tutti gli insert spenti va direttamente alla sua uscita personale, se presente, altrimenti alle uscite del mix. Una traccia sparita perde la chiave dalle `sources` (`fx_link.prune_tracks`, in `_mixer_reconcile`); prima di pubblicare una nuova traccia si scollegano eventuali riferimenti orfani, senza eliminare effetti o parametri. I file progetto salvati non sono modificati. I nuovi insert non possono essere condivisi con altre sorgenti; quelli condivisi nei progetti precedenti restano compatibili. `POST /api/fx/chain/matape_t<id>` e `POST /api/audio_graph` con `src:matape_t<id>` richiedono una traccia esistente; i collegamenti ai ritorni modificano i send della traccia. `GET /api/mixer` porta `inserts.chains.matape_t<id>` per ogni traccia audio. In Patchbay ogni traccia esistente ha il suo nome; il cavo tratteggiato verso "Tracce audio" indica il mix interno, non un collegamento JACK modificabile. L'esportazione audio prende anche le porte dirette.

**Effetti sulle clip audio** (`audio_fx.py`, `docs/proposte/traccia-audio.md` sez. 15). `POST /api/audio_fx` `{channel: 16+, clip_ids, effect, params?, expected_revision?}` -> `202 {fx}`; `GET /api/audio_fx` -> `{fx}`; `POST /api/audio_fx/cancel`; `GET /api/audio_fx/info?channel=&clip_id=&effect=amplify|noise` -> `{peak_db, max_gain_db}` oppure `{noise_at}` (secondi dall'inizio della clip, `null` = nessun tratto di solo rumore). Evento `audio_fx` = `fx` = `{state: idle|working|done|error|cancelled, track, effect, done_n, total_n, error}`. `effect` (parametri, predefinito): `amplify` (`db` -24..24, 3), `normalize` (`db` -12..0, -1), `fade_in`/`fade_out` (`seconds` 0.05..30, 2; `curve` t|l|h), `reverse`, `noise` (`amount` 0.05..0.5, 0.21), `lowcut` (`freq` 40|80|120), `dc`, `compressor` (`preset` light|voice|strong), `pitch` (`semitones` -12..12, 1), `speed` (`percent` 50..200, 90), `reverb` (`amount` 5..90, 35; `room` small|medium|large; `tail` bool), `chorus` (`preset` light|wide). `speed` e `reverb` con `tail` accettano una sola clip. Rifiuti: `BAD_REQUEST`, `NOT_FOUND`, `TRANSPORT_ACTIVE`, `REVISION_CONFLICT`, `OPERATION_IN_PROGRESS`, `VALIDATION_FAILED`, `AUDIO_UNAVAILABLE` (manca sox o JACK); durante il calcolo (`fx.error`): `AUDIO_FAILED`, `DISK_FULL`, `VALIDATION_FAILED`, `REVISION_CONFLICT` (clip cambiata), `RECORDING_ACTIVE`. Mentre calcola sono rifiutati caricamento di file, esportazione, Nuovo, Apri e Import sostitutivo.

**Cambio di tempo con l'audio** (sez. 16 della proposta audio e `docs/proposte/traccia-tempo.md`). Ogni cambio di tempo con clip audio dice cosa farne con `audio`: `keep` (predefinito: l'audio resta in secondi, le tracce MIDI si spostano rispetto all'audio), `anchor` (ogni clip parte sulla battuta di prima, durata e file uguali; chi finisce oltre la successiva sulla stessa traccia si accorcia), `stretch` (ogni clip resta con inizio e fine sulle sue battute: sox rende a tratti, dove tempo vecchio e nuovo sono costanti, un file per catena di clip contigue; i tratti a rapporto 1 si copiano e le catene tutte a rapporto 1 si spostano soltanto). Con `stretch` e qualcosa da rendere la risposta e' `202 {fx}` e parte lo stesso lavoro degli effetti con `fx.effect = "tempo"` e `fx.bpm` = BPM a beat 0 chiesto: map e clip cambiano insieme a calcolo finito, in un solo livello di annulla ("Cambia tempo", che riporta anche la map); senza niente da rendere cambia subito (200). Route:
- `POST /api/daw/bpm` `{bpm, audio?: keep|anchor|stretch}`: il BPM del brano; con la traccia Tempo scala tutti i gradini in proporzione (`VALIDATION_FAILED` se un gradino uscirebbe da `30..300`). Con `keep` come prima (non annullabile, non cambia `revision`); `anchor`/`stretch` con clip audio passano dal cambio di tempo annullabile.
- `PUT /api/daw/tempo` `{points: [{beat, bpm}], audio?, expected_revision?}`: tutti i gradini della traccia Tempo (`NOT_FOUND` `{kind: "tempo_track"}` se la traccia non c'e'; `VALIDATION_FAILED` `{path, reason}` per punti non validi). Annullabile, cambia `revision`.
- `POST /api/daw/tempo/track` `{on: bool, audio?, expected_revision?}`: aggiunge la traccia (un gradino, il BPM attuale) o la toglie (il brano torna al tempo a beat 0, con la scelta `audio` come sopra). Annullabile ("Aggiungi/Togli traccia Tempo").
Rifiuti comuni: `BAD_REQUEST` (`audio` diverso da `keep|anchor|stretch`), `TRANSPORT_ACTIVE`, `REVISION_CONFLICT`, `OPERATION_IN_PROGRESS` (un cambio di tempo gia' in calcolo, anche con `keep`; un'altra operazione audio); durante il calcolo (`fx.error`): `REVISION_CONFLICT` (clip o tempo cambiati), `TRANSPORT_ACTIVE` (Play o Record partiti).

### 5.2 Eventi

- Ogni evento e' `[beat, bytes]` oppure `[beat, bytes, clip_id]` (D3): `clip_id` int >= 1 = ID di un clip della stessa traccia che possiede l'evento; assente o `0` = evento libero. Il writer scrive il terzo elemento solo se != 0. Un `clip_id` che non corrisponde a un clip della traccia -> `422 VALIDATION_FAILED`. `beat` numero finito `0 <= beat <= 100000`; `bytes` lista di interi = esattamente `mido.Message.bytes()` (che restituisce una **lista** di int: verificato), cioe' la stessa rappresentazione di `daw_recorder.py:self.tracks[ch]` (tuple `(beat, list)` che `json` serializza gia' come array: nessuna conversione).
- Solo messaggi di canale: status `0x80..0xEF`; lunghezza 3 per note-off/note-on/poly pressure/CC/pitch bend (`0x8n, 0x9n, 0xAn, 0xBn, 0xEn`), 2 per program change/channel pressure (`0xCn, 0xDn`); byte dati `0..127`. E' cio' che il DAW puo' contenere (`_record_loop` e `import_midi` scartano i messaggi senza `channel`).
- Ordine: `beat` non decrescente nell'array (il DAW li tiene ordinati; `sort` stabile). Il writer DEVE scrivere nell'ordine in memoria.
- Il **nibble di canale** nei byte NON e' significativo (il playback rimappa sulla traccia/destinazione: `_playback_loop`, `export_midi`). Il loader DEVE accettarlo qualunque sia; il writer DOVREBBE normalizzarlo all'ID traccia.
- I beat NON DEVONO essere arrotondati in scrittura.
- Le liste di byte sono immutabili per contratto: nessun codice DEVE modificarle in place (oggi nessuno lo fa: si crea sempre un nuovo `msg.bytes()`); per questo copie superficiali bastano per snapshot e salvataggio.

### 5.3 Validazione: "carica e valida tutto prima di sostituire"

Il loader DEVE costruire in memoria la nuova sessione completa (tracce, clip, nomi, colori, mute/solo, trasporto, parti) **senza toccare** la sessione corrente; solo se tutto e' valido avviene lo scambio (5.6). Qualsiasi errore (file illeggibile, JSON invalido, versione futura, evento invalido, errore disco) -> errore esplicito e sessione precedente **intatta**.

La validazione NON DEVE essere piu' severa di cio' che il DAW puo' contenere, altrimenti un progetto salvato potrebbe non riaprirsi. Quindi sono **accettati con warning** (mai rifiutati, mai modificati):

- note-on senza note-off (`UNPAIRED_NOTE_ON`, con conteggio per traccia);
- clip sovrapposti sulla stessa traccia (consentiti, D3; `CLIP_OVERLAP_PRESENT` solo se mancano i `clip_id`, sez. 6.4);
- eventi fuori da ogni clip;
- nibble di canale diverso dall'ID traccia.

Rifiutati (`422 VALIDATION_FAILED`, `details.path` es. `tracks[3].events[120]`): tipi/chiavi errati o mancanti, chiavi extra, numero di tracce/parti diverso da 16, beat non finiti/negativi/fuori limite o non ordinati, byte non conformi a 5.2, clip con `end_beat <= start_beat` o ID duplicati, `next_clip_id` non maggiore degli ID, parti non conformi a 3.1. Versione futura -> `422 UNSUPPORTED_VERSION`.

Ordine: `format` e `schema_version` si controllano **prima** di ogni altro campo (una versione futura con campi nuovi DEVE dare `UNSUPPORTED_VERSION`, non `VALIDATION_FAILED`); stessa regola per le scene. Il primo errore trovato determina la risposta (non serve elencarli tutti).

**Invariante salvataggio/caricamento**: tutto cio' che il writer puo' produrre dallo stato in memoria DEVE essere accettato dal loader (test di round-trip obbligatorio in `ui-persistence`).

### 5.4 Cosa NON serializzare

Porte aperte, nomi runtime/numero client/PID, thread, note attive, cache (`_cached_note_map`, densita'), appunti, cronologia undo/redo, `revision`, posizione della timeline, stato Play/Record, `armed`, `metronome_enabled`, stato SoundFont runtime, preferenze di vista (tracce nascoste, zoom, altezza, snap, vista corrente: client, `localStorage` chiave `matsynth.prefs.v1`, mai nel progetto), selezione, credenziali di rete o qualunque dato di sistema.

### 5.5 Scrittura atomica (progetti, scene, registro dispositivi, libreria)

Una sola funzione (`project_store.atomic_write_json(path, obj)`), usata per tutti i file nuovi:

1. Serializzare in un file temporaneo **nella stessa directory** del file finale, con nome unico (`.<nome>.<pid>.<thread_id>.tmp`: oggi `app.py:_write_state_atomic` usa un nome fisso `last_state.json.tmp`, sicuro solo perche' tutte le chiamate stanno sotto `STATE_LOCK`).
2. `json.dump(..., separators=(',', ':'), ensure_ascii=False, allow_nan=False)` direttamente sul file (scrittura a blocchi, nessuna stringa intera in RAM).
3. `f.flush()`, `os.fsync(f.fileno())`, `os.replace(tmp, finale)`, poi `fsync` della directory (solo POSIX; su Windows si salta).
4. Su qualunque eccezione: rimuovere il temporaneo, lasciare intatto il file precedente, rispondere `500 DISK_FULL` (`errno.ENOSPC`) o `500 DISK_ERROR`.
5. Lo snapshot dei dati da salvare si prende sotto il lock DAW (6.7) con copie superficiali (liste di riferimenti, ~128 KB misurati per 16x500); la serializzazione e l'I/O avvengono **fuori** dal lock.

### 5.6 Operazioni sul progetto e flag "modificato"

Stato backend `project_state = {"id": "p-..." | null, "name": "Senza titolo", "dirty": false, "file_stat": [mtime_ns, size] | null}` (owner `project_store`), esposto da `GET /api/projects/current` ed evento `project_state`.

**Chi mantiene `dirty`**: solo il backend. `dirty = true` a ogni mutazione del contenuto del progetto, da qualunque client:

- DAW: ogni percorso che passa da `_push_undo`, undo/redo, fine registrazione con eventi, import MIDI, BPM, metro, punti/stato loop, mute/solo, nome/colore traccia. `MultiTrackDAW` DEVE chiamare un hook `self.on_content_change()` (default no-op, collegato da `app.py` a `project_store.mark_dirty`) in questi punti.
- Suono: ogni modifica di parte, globali o SoundFont caricato (le stesse che rendono la scena `dirty`, 4.7) e ogni richiamo di scena.
- `dirty = false` solo dopo Salva, Salva come, Apri, Nuovo riusciti. Un undo che riporta allo stato salvato NON azzera `dirty` (semplicita').
- Arm, posizione, Play/Record, click, preferenze di vista NON rendono `dirty`.
- L'evento `project_state` si emette solo quando un campo cambia (il passaggio `false -> true` una volta, non a ogni mutazione).

**Una operazione di sessione alla volta.** Salva, Salva come, Apri, Nuovo, Import MIDI (sostitutivo e Aggiungi, `load` e `upload`), richiamo scena, PATCH/DELETE/upload progetto prendono un lock di operazione a livello di modulo (`_session_op_lock`, `acquire(blocking=False)`): se e' occupato rispondono subito `409 OPERATION_IN_PROGRESS`, senza attesa e senza effetti. Senza questo lock una Salva intrecciata con Apri/Import/Nuovo scriveva nel file A il contenuto di B (review `ui-persistence` H1). Non e' il lock DAW (6.7) e la callback MIDI non lo prende mai: tenerlo durante l'I/O e' ammesso.

Regole comuni a Nuovo / Apri / Import sostitutivo: trasporto fermo (altrimenti `409 TRANSPORT_ACTIVE`, nessuno stop automatico) e, se `dirty` e manca `discard_changes: true`, `409 UNSAVED_CHANGES` (`details.scope: "project"`). L'UI propone **Salva / Scarta / Annulla** (Salva = Salva o Salva come, poi ripete la richiesta; Scarta = ripete con `discard_changes: true`).

| Operazione | Comportamento |
| --- | --- |
| **Nuovo** (`POST /api/projects/new`) | Tracce/clip vuote, nomi `Track N`, colori `i`, mute/solo off, BPM 120, 4/4, loop off 0/0, `next_clip_id = 1`, undo/redo vuoti, posizione 0, arm off. Il suono corrente resta (diventa lo snapshot del nuovo progetto), salvo `reset_parts: true` ("Azzera tutto" dal menu in alto): ogni parte con destinazione interna, organo o Mug-73 torna alla parte di default del suo numero (FluidSynth sul proprio canale, suono e CC iniziali, canale 10 = batteria), conservando l'ingresso; le parti verso strumenti esterni (tastiera, expander) restano come sono. `id = null`, `name = "Senza titolo"`, `dirty = false`. Non annullabile (la conferma Salva/Scarta lo protegge). |
| **Apri** (`POST /api/projects/open`) | 1) controlli comuni; 2) lettura (limite 5.8) e validazione completa (5.3) fuori lock; 3) preflight del suono come 4.5 punti 5-6 (`soundfont`: `"require_match"` default -> `409 SOUNDFONT_CHANGE_REQUIRED`/`SOUNDFONT_MISSING`, oppure `"keep_current"` -> warning; porte -> `409 PORTS_UNAVAILABLE` salvo `allow_partial`); 4) scambio atomico sotto il lock DAW: tracce, clip, nomi, colori, mute/solo, BPM, metro, loop, `next_clip_id`; undo/redo svuotati; `revision` incrementata; posizione 0; Play/Record fermi; **arm tutti off**; click non avviato (il flag `metronome_enabled` resta quello corrente, il click suona solo con il trasporto); 5) applicazione del suono come 4.5 "Applicazione"; 6) `project_state` = file aperto, `dirty = false`, `scene_state.scene_id = null`. Se il punto 5 fallisce a meta' -> `503 PARTIAL_APPLY` con `details.committed: true` (il contenuto musicale e' gia' aperto). |
| **Salva** (`POST /api/projects/save`) | Sovrascrive il file del progetto corrente. `id == null` -> `409 NO_CURRENT_FILE` (l'UI usa Salva come). Se `os.stat` del file differisce da `file_stat` registrato all'apertura/ultimo salvataggio (altro client, upload) -> `409 FILE_CHANGED` salvo `overwrite: true` dopo conferma. Aggiorna `modified`, `file_stat`, `dirty = false`. |
| **Salva come** (`POST /api/projects/save_as`) | Nuovo `id`, nuovo file, `name` dato. Nome esistente -> `409 NAME_EXISTS` (`details.existing_id`) salvo `overwrite_id` esplicito (che sovrascrive QUEL file mantenendone l'id). Il progetto corrente diventa la copia. Il file precedente resta invariato. |
| **Import MIDI sostitutivo** | Come Apri riguardo a trasporto/`dirty`; dopo l'import il progetto e' **staccato** dal file: `id = null`, `name = <stem del file MIDI>`, `dirty = true` (evita di sovrascrivere per errore il progetto originale con il contenuto importato: D12). Import **Aggiungi** (merge): stesso progetto, `dirty = true`. |
| **Elimina** (`DELETE /api/projects/<id>`) | Se e' il corrente: il contenuto in memoria resta, `id = null`, `dirty = true`. |
| **Esporta/scarica** (`GET /api/projects/<id>/download`) | Allegato `<nome sanificato>.matsynth.json`, contenuto identico al file. |
| **Carica da PC** (`POST /api/projects/upload`) | multipart `file`; limite 5.8 (`413`); validazione completa 5.3; salvato come nuovo progetto con **nuovo id** (mai sovrascrive); nome esistente -> `409 NAME_EXISTS` (il client puo' ripetere con il campo form `name`). NON apre il progetto. |

### 5.7 Dimensioni e RAM (fixture 16 x 500 coppie)

Misure su PC (CPython 64 bit, `tracemalloc`, `tests/fixtures/workload_16x500.mid` = 16000 eventi), **da rimisurare sul Pi** (sistema operativo e bitness del Pi non verificati; su 32 bit gli oggetti sono piu' piccoli):

| Voce | Misura |
| --- | --- |
| Eventi in `daw.tracks` dopo import | ~2.6 MB (picco import ~6.4 MB) |
| JSON compatto degli eventi `[beat,[b0,b1,b2]]` | ~309 KB (variante esadecimale ~266 KB: scartata, richiede conversioni) |
| `json.loads` del JSON eventi | +~2.7 MB |
| Uno snapshot undo senza eventi modificati | ~128 KB (solo riferimenti) |
| `get_state()` serializzato | ~1.8 KB; `get_full_note_map()` ~215 KB |

Stima picco di Apri: file letto (~0.3 MB) + documento parsato (~2.7 MB) + nuova sessione (~2.6 MB) + sessione vecchia con undo (~2.6 MB + fino a 10 livelli) prima del rilascio: **~10-35 MB nel caso peggiore**, contro 416 MiB del Pi. Lo scambio libera la vecchia sessione (undo compreso).

Budget: undo 10 livelli; un livello costa ~128 KB se nessun evento cambia, fino a ~2.6 MB se un'operazione riscrive tutti gli eventi (quantizza tutto): <= ~26 MB. Nessuna estensione del limite di 10 senza misura sul Pi.

### 5.8 Limiti

- `MAX_PROJECT_BYTES = 2 MiB` (circa 7 volte la fixture 16x500; ~20 MB di picco di parse) per lettura da disco e upload; oltre -> `413 PAYLOAD_TOO_LARGE` (upload) o `422 VALIDATION_FAILED` (`details.reason: "file troppo grande"`) in apertura.
- `MAX_EVENTS_TOTAL = 120000` per progetto (validazione).
- Limite e soglie DEVONO essere costanti in `project_store.py` e ridefinibili solo dopo misura sul Pi (`docs/pi-measurement.md`).

---

## 6. Modello DAW: eventi, coppie, clip, undo, revisioni

Stato in `daw_recorder.py:MultiTrackDAW`. Owner: `ui-persistence` per revisione, lock, hook `dirty`, import/export e regole di accoppiamento; `ui-studio` per le operazioni su clip/intervalli/appunti e le nuove route di editing (sez. 11).

### 6.1 Eventi e tracce

- `self.tracks[t]` = lista di tuple `(beat, bytes_list)` ordinata per beat, una per traccia logica `t`, con accanto `self.event_clips[t]`: `array('H')` parallelo (stessa lunghezza, stesso ordine) con l'ID del clip proprietario di ogni evento (`0` = libero; D3). Ogni mutazione che inserisce, rimuove o riordina eventi DEVE aggiornare le due strutture insieme (riordino: un solo `sort` su indici, poi permutazione di entrambe). Nessun ID univoco per evento (vedi 6.6: bastano revisione + indice).
- L'indice di un evento e' la sua posizione in `self.tracks[t]`. E' significativo SOLO insieme a `(t, revision)`.
- Ogni mutazione che cambia l'ordine DEVE riordinare con `sort(key=beat)` stabile prima di rilasciare il lock.

### 6.2 Regola unica di accoppiamento note-on/note-off

**Canonica: FIFO per altezza.** Scorrendo la traccia in ordine, un note-off (o note-on con velocity 0) chiude il note-on **piu' vecchio** ancora aperto della stessa nota. E' la regola di `_build_notes_full` e `get_events_decoded` (oggi). `quantize_tracks` e `get_track_activity`/`_build_intervals_full` oggi usano un dizionario che **sovrascrive** il note-on precedente della stessa nota (accoppiamento diverso con note sovrapposte della stessa altezza: anomalia A26): `ui-persistence` DEVE allinearli a una sola funzione condivisa (`_pair_notes(events) -> [(note, vel, on_beat, off_beat, on_idx, off_idx)]`, `off_idx = -1` se aperta).

Il piano roll e l'editor usano le coppie `(on_idx, off_idx)` restituite da `get_full_note_map` (`notes: [note, vel, start, end, on_idx, off_idx]`).

### 6.3 Appartenenza di un evento a un intervallo/clip (ownership)

**Clip (D3): per ID.** Un evento appartiene al clip il cui ID e' in `event_clips[t]`; il note-off ha sempre lo stesso ID del suo note-on (coppia FIFO, 6.2). Le operazioni su clip (sposta, elimina, trasponi, copia/duplica clip) agiscono SOLO sugli eventi con quell'ID, anche se altri clip si sovrappongono. Gli eventi aggiunti nel piano roll dentro un clip ricevono l'ID del clip piu' recente (ID maggiore) che contiene il loro beat; le note aggiunte o incollate fuori da ogni clip ne allungano uno (quello che termina nella stessa battuta o al suo inizio, mai del batterista) oppure ne creano uno di battute intere, senza sovrapporsi ai vicini, nello stesso livello di undo; il clip prende anche le altre note libere della parte nuova, e vengono sistemate così anche le note già libere della traccia.

**Intervalli** (copia/taglia/cancella intervallo, trasponi/quantizza intervallo, e scelta degli eventi da assegnare a un clip nuovo): regola unica gia' implementata da `_get_note_pair_indices_in_range` (oggi usata da `clear_range`, `move_clip`, `delete_clip`, `transpose_notes` con intervallo):

- una **nota** appartiene a `[start, end)` se il suo **note-on** cade in `[start, end)`; con lei viaggia **sempre** il suo note-off, anche se fuori intervallo;
- un note-off la cui nota inizia prima di `start` NON appartiene all'intervallo (resta dov'e');
- un **evento non-nota** (CC, sustain, pitch bend, pressure, program change) appartiene se il suo beat cade in `[start, end)`.

Conseguenze normative: copiare, tagliare, spostare, cancellare un intervallo o un clip opera sempre su coppie complete; nessun note-off orfano viene creato o eliminato da solo. **Split non cambia il playback** (marca solo un confine). Tagliare/ritriggerare una nota a cavallo di un confine e' un'azione esplicita futura, NON prevista nella prima versione.

Sustain: copia/taglio di un intervallo il cui ultimo CC64 posseduto e' `>= 64` DEVE aggiungere negli appunti un CC64=0 a `end - start` (relativo), cosi' l'incolla non lascia il pedale premuto. Per gli spostamenti di clip non si inseriscono eventi: il rilascio a stop/loop/seek (3.7) copre il caso.

### 6.4 Clip

Un clip e' un **marcatore di intervallo** sulla traccia (`{id, start_beat, end_beat, name, created_at}`), non un contenitore separato: gli eventi stanno in `self.tracks[t]` e appartengono al clip secondo 6.3. Possono esistere eventi fuori da ogni clip ("liberi": dati vecchi, eventi non-nota); suonano normalmente e la timeline DEVE mostrarli (la mappa densita' li include gia').

**Clip sovrapposti consentiti (D3).** Con l'ownership per ID (6.3) spostare un clip non trascina mai gli eventi di un altro clip (corregge A18). L'intervallo `[start_beat, end_beat)` del clip e' la sua cornice visiva: DEVE contenere tutti i note-on e gli eventi non-nota posseduti (i note-off possono uscirne). `CLIP_OVERLAP` non viene piu' prodotto dalle operazioni su clip; `CLIP_OVERLAP_PRESENT` resta solo come warning informativo all'apertura di progetti v1 senza `clip_id` (vedi "Migrazione" sotto).

- Migrazione: si applica solo ai documenti pre-D3 (nessun evento con terzo elemento e `event_clip_ids` diverso da `true`, D27). Eventi senza `clip_id` (progetti salvati prima di D3, sessione importata, dati vecchi) ricevono l'ID con la regola 6.3 "intervalli", applicata clip per clip in ordine di ID crescente: un evento gia' assegnato non cambia clip. Gli eventi che restano fuori sono liberi.
- `next_clip_id` non decresce mai: undo/redo ripristinano clip con i loro ID ma il contatore resta `max(corrente, snapshot)` (oggi `_restore_snapshot` lo riporta indietro: un ID potrebbe essere riassegnato dopo un undo, anomalia A19).

Operazioni. Ogni operazione che modifica dati: un solo livello di undo, un solo `daw_state_update`, `revision` incrementata, progetto `dirty`. Durante Play o Record: `409 TRANSPORT_ACTIVE` per tutte le operazioni su clip, taglia, incolla, duplica e cancella intervallo (le route clip lo fanno gia'; `paste_at` oggi ritorna 0 in silenzio). Copia e' sempre consentita. Svuota traccia/tutto restano come oggi (nessun controllo di trasporto). Aggiungi/modifica/elimina nota ed eventi restano vietati solo durante Record (come oggi), consentiti in Play: il playback in corso usa la copia di eventi presa a inizio giro.

| Operazione | Semantica normativa | Oggi |
| --- | --- | --- |
| Fine Record | Per ogni traccia registrata con eventi nuovi: chiusura note/sustain (3.7), poi un clip nuovo `[primo beat, ultimo beat + 0.125)`, nome `Take <id>`, a cui appartengono **solo gli eventi di questo take** (gli eventi gia' presenti nell'intervallo mantengono il loro clip). Il margine `+0.125` (lunghezza minima di clip gia' usata dal codice) resta: la cornice deve contenere anche il CC64=0 di chiusura. Gli eventi che cadono dentro un clip **gia' presente** (note e variazioni dei controlli) entrano in QUEL clip (spostandolo si spostano con lui); un note-off segue il clip della sua nota, CC64=0 quello del CC64>=64. Solo gli eventi fuori da ogni clip formano il take nuovo (decisione utente 2026-11-28, sostituisce "un overdub resta un clip separato", D3). Vedi "Registrazione dei controlli" sotto. | `_finalize_recording_clips` usa `[primo, ultimo)` (l'ultimo evento resta fuori) e crea sempre un clip nuovo, anche sovrapposto. |
| Sposta (`clip/move`) | Delta su tutti gli eventi con l'ID del clip; il clip mantiene ID e durata. Gli eventi liberi o di altri clip nella zona di arrivo NON cambiano proprietario. Destinazione con `start_beat < 0` -> `400 BAD_REQUEST`. | ownership per intervallo: trascina anche eventi di clip sovrapposti (A18). |
| Ridimensiona (`clip/resize`, fine) | Estensione: non assegna eventi. Riduzione: gli eventi del clip che restano fuori (note-on con il loro note-off, non-note) vengono **cancellati** (un solo undo; `removed` nella risposta); i note-off di note che iniziano dentro possono uscire. Riallungando le note non tornano (solo Annulla). Minimo `start_beat + 0.125`. Sostituisce D4 per decisione dell'utente (2026-11-28). | Riduzione "non distruttiva": le note fuori restano e suonano, senza clip. |
| Ridimensiona inizio (`clip/resize_start`, in: `{channel,clip_id,new_start_beat}`) | Speculare a `clip/resize`: estensione a sinistra senza effetti sugli eventi; riduzione: gli eventi del clip prima del nuovo inizio vengono cancellati (`removed`). Limiti `0` e `end_beat - 0.125`. | Nuova. |
| Dividi (`clip/split`) | Clip originale `[start, split)` stesso ID, nuovo clip `[split, end)` nuovo ID, nome `"<nome> (split)"`; margine 0.01 beat dai bordi. Gli eventi del clip con note-on (o beat, se non-nota) `>= split` passano al nuovo ID; una nota a cavallo resta del clip sinistro. Eventi non spostati, playback invariato. | ownership per intervallo. |
| Unisci (`clip/merge`) | Stessa traccia, >= 2 ID; risultato `[min start, max end)` con **nuovo ID**, nome `"Merged <id>"` (come oggi); gli eventi dei clip uniti passano al nuovo ID, quelli di altri clip no. | ownership per intervallo. |
| Elimina (`clip/delete`) | Rimuove il clip e gli eventi con il suo ID (coppie complete). | ownership per intervallo. |
| Trasponi clip | Note possedute (on e off). | invariato. |
| Crea clip da intervallo (nuova, `clip/create`) | `[start, end)` qualsiasi; prende gli eventi **liberi** dell'intervallo (regola 6.3 "intervalli"), non quelli di altri clip. Permette di rendere selezionabili eventi liberi. | non esiste. |
| Copia (`copy`) | Intervallo `{channel, start_beat, end_beat}` oppure clip `{channel, clip_id}`. Insieme copiato = ownership 6.3 (coppie complete + sustain 6.3). Non modifica il progetto (ne' `revision` ne' `dirty`). Appunti in memoria del server, uno solo, condiviso tra client, mai salvati. Copia di un clip memorizza anche la durata e il nome del clip. | `copy_selection` copia ogni evento con beat nell'intervallo: note-off di note iniziate prima, note-off mancanti per note che finiscono dopo (anomalia A15). |
| Taglia (nuova, `cut`) | Copia + rimozione dello **stesso** insieme di indici, atomica, un solo undo. I clip interamente contenuti nell'intervallo sono rimossi; quelli parzialmente sovrapposti restano (solo i loro eventi nell'intervallo spariscono). | non esiste (copia + `clear_range` = insiemi diversi). |
| Cancella intervallo (`clear_range`) | Stesso insieme e stessa regola clip di Taglia, senza appunti. | elimina anche i clip **parzialmente** sovrapposti (i loro eventi restanti diventano liberi: anomalia A16). |
| Incolla (`paste`) | Dichiara traccia e beat. Appunti da intervallo: eventi inseriti (beat relativi + destinazione), nessun clip creato, nessun controllo sovrapposizione. Appunti da clip: crea un clip nuovo (nuovo ID, stessa durata e nome + " (copia)") in `[beat, beat+durata)`, proprietario degli eventi incollati; sovrapposizioni consentite (D3). Appunti vuoti -> `409 EMPTY_CLIPBOARD`. Nibble canale normalizzato alla traccia di destinazione. | inserisce solo eventi, mai clip. |
| Duplica clip (nuova, `clip/duplicate`) | Copia del clip (eventi con il suo ID) incollata a `end_beat` dello stesso clip sulla stessa traccia, nuovo ID; un solo undo. | non esiste. |
| Duplica traccia (`track/<t>/duplicate`) | Campo `include_config` (`false` = variante legacy "solo MIDI"; `true` = anche la parte: routing/suono/CC copiati sulla parte destinazione). Copia eventi **e clip** (nuovi ID). Destinazione con eventi -> `409 DEST_NOT_EMPTY` salvo `confirm_overwrite: true`. Compatibilita': se il client NON invia ne' `include_config` ne' `confirm_overwrite` (index.html attuale), comportamento legacy (sostituzione senza clip) finche' `ui-studio` non rimuove la vecchia UI. | copia solo eventi, sostituisce in silenzio, nessun clip (anomalia A17). |
| Svuota traccia / tutto | Come oggi (`clear_track`, `clear_all_tracks`), con conferma esplicita lato UI; vietato in Record (`409 RECORDING_ACTIVE`, D22). | invariato. |
| Quantizza, Trasponi intervallo | Come oggi, accoppiamento FIFO (6.2). | quantize accoppia diversamente. |

**Registrazione dei controlli (manopole) e sovraincisione** (2026-11-28). Durante il Record entrano nel take, come le note: i CC della tastiera (gia' dal router), le manopole girate nell'interfaccia (`cc_update`, `/cc/...`: volume, pan, cutoff, risonanza, attacco, rilascio, decadimento, reverb, chorus; `daw.record_cc`) e le manopole del pannello di Mug-73 (sotto). Regole:
- **Overdub.** Se una traccia armata ha gia' eventi, durante il Record suonano gli eventi PRECEDENTI al take (si gira una manopola sentendo la traccia); il take in corso non si riascolta.
- **Sostituzione.** Alla prima mossa di una manopola (CC che non sia interruttore/banco/NRPN: `daw_recorder.knob_cc`) nel take, il vecchio andamento *della stessa manopola sulla stessa traccia* tace subito; allo Stop gli eventi vecchi di quella manopola tra la prima mossa e lo stop sono cancellati (come il "latch" di un DAW). Altre manopole, note, sustain e pitch bend non si toccano. Un solo livello di undo per tutto il take.
- **Partenza.** A ogni inizio di playback (Play, salto, giro di loop, Record con tracce) le manopole automatizzate partono dall'ultimo valore precedente al punto di partenza, anche fuori dal loop; se l'automazione comincia piu' avanti, dal valore del suo primo punto (prima del primo punto la curva resta piatta). A fine playback i CC tornano al valore della parte (quello degli slider).
- **Mug-73.** Le sue manopole non sono MIDI (`{"t":"p"}` a mug73d, 120 parametri, `mug73_params.py`): nel take diventano un gruppo di 4 CC sullo stesso beat (`CC99=73, CC98=indice, CC6/CC38 = valore a 14 bit`), sulla prima traccia in registrazione che suona con Mug-73. In riproduzione il gruppo non va mai alla porta MIDI: torna `{"t":"p"}` a mug73d (thread `ParamSender`, mai dal thread di playback) solo se la traccia suona con Mug-73 e non e' mutata. Il gruppo si esporta come NRPN nel MIDI. Non si ripristina il valore a fine playback (il pannello ha il suo).
- Non registrati: Vol/Rev/Cho del **Master** (globali di FluidSynth, non di una traccia), tasti e rotelle del pannello di Mug-73.

### 6.5 Undo / redo

- Un **gesto completato = un livello** (`_push_undo` una volta), inclusi editing batch, taglia, incolla clip, import MIDI (sostitutivo o aggiungi: oggi l'aggiungi non e' annullabile e il sostitutivo passa da `clear_all_tracks`: anomalia A13), rinomina e colore traccia (oggi fuori cronologia ma ripristinati dallo snapshot di un undo successivo: anomalia A14).
- Limite **10** livelli (`_MAX_UNDO`), snapshot leggeri come oggi (`_take_snapshot`: copie di liste, tuple condivise). Un trascinamento produce un livello solo al rilascio, mai durante.
- Una sola cronologia per Studio ed editor. Undo/redo vietati durante Play/Record (come oggi).
- La validazione DEVE precedere `_push_undo` (oggi `edit_event` e `edit_note_pair` possono lasciare un livello vuoto se `from_bytes` fallisce: anomalia A21).
- Apri/Nuovo progetto svuotano undo e redo.

### 6.6 Revisione

`MultiTrackDAW.revision`: intero globale (non per traccia), inizializzato all'avvio a `int(time.time() * 1000)` (non si ripete tra riavvii del servizio, nessun ABA con client vecchi; < 2^53, sicuro in JS), poi **+1** a ogni cambiamento che puo' spostare indici di eventi o validita' di ID clip:

- ogni chiamata a `_push_undo` (quindi ogni mutazione di editing, comprese rinomina/colore dopo A14);
- `_restore_snapshot` (undo/redo);
- fine Record (dopo sort e creazione clip), import MIDI, Apri, Nuovo.

Non cambia MAI: tick, posizione, Play/Stop, arm/mute/solo, BPM, metro, loop, click, durante la registrazione (gli eventi accodati durante il Record non toccano la revisione; incrementa una sola volta allo stop). Un incremento "di troppo" (mutazione poi fallita) e' innocuo: invalida solo selezioni.

Contratto:

- `revision` compare in `daw_state_update`/`GET /api/daw/state`, in `GET /api/daw/full_note_map`, `GET /api/daw/track/<t>/events`, `GET /api/daw/track/<t>/clips` e in ogni risposta di mutazione DAW (valore **dopo** la mutazione).
- Le richieste che usano indici (`events/<index>` PUT/DELETE, `edit_note_pair`, `delete_note_pair`, `notes/batch`) e tutte le nuove operazioni di editing accettano `expected_revision`. Se presente e diverso dalla revisione corrente -> `409 REVISION_CONFLICT` con `details.expected_revision`, `details.current_revision`, **nessuna modifica**.
- Se `expected_revision` e' **assente** il controllo e' saltato (compatibilita' con `index.html` attuale). I client nuovi (`ui-studio`, `ui-editor`) DEVONO sempre inviarlo per le operazioni indicizzate e per le nuove route batch/cut/paste; le route nuove `notes/batch` lo rendono **obbligatorio** (`400 BAD_REQUEST` se manca).
- Le note del campo `rec` di `daw_tick` (durante il Record) sono solo per visualizzazione: non portano indici e non DEVONO essere usate per modifiche (l'ex `midi_event_new.idx` e' stato rimosso).
- Comportamento del client al `409 REVISION_CONFLICT`: rileggere note map/eventi, **invalidare** la selezione di note/eventi (mai riapplicarla per indice), mostrare "Le note sono cambiate: selezione annullata", non ripetere in automatico. Selezioni di clip (ID) e di intervallo (beat) restano se gli ID esistono ancora.
- Gli ID clip sono stabili per le operazioni che non eliminano il clip (sposta, ridimensiona, trasponi, rinomina; dividi conserva l'ID a sinistra); per le route clip `expected_revision` e' facoltativo ma i client nuovi DEVONO inviarlo.

### 6.7 Lock DAW

Oggi `MultiTrackDAW` non ha lock: controlli e mutazioni da thread Flask diversi possono intrecciarsi. `ui-persistence` DEVE introdurre `self._edit_lock = threading.RLock()` e tenerlo per "controllo `expected_revision` + mutazione + incremento revisione + sort", e per gli snapshot di salvataggio. Il lock NON DEVE essere tenuto durante I/O (disco, rete, console FluidSynth, invii MIDI) ne' durante `socketio.emit`: l'emissione di `daw_state_update` avviene dopo il rilascio. Il thread di playback legge copie (`_collect_playback_events`) e non prende il lock per ogni evento.

### 6.8 Selezione (client)

La selezione e' **solo client** (`static/js/state.js`, owner `ui-shell`), per pagina, mai sul server (piu' client = selezioni indipendenti):

```js
selection = {kind: 'none'|'track'|'clip'|'range'|'notes'|'events',
             track: 0, clip_ids: [3], start_beat: 4.0, end_beat: 8.0,
             notes: [{on_idx: 10, off_idx: 11}], event_indices: [], revision: 1700000001234}
```

- Ogni comando dichiara il suo oggetto (traccia, ID clip, intervallo o coppie) nel body: niente "ultimo clip" (`index.html:getLastClip` oggi; rimosso da `ui-studio`). Senza selezione valida il comando e' disabilitato con motivazione visibile.
- A ogni nuova `revision` ricevuta: `notes`/`event_indices` invalidati; `clip_ids` filtrati su quelli esistenti; `range` conservato.

---

### 6.9 Tracce attive (aggiungi / togli traccia)

Le tracce restano 16 slot (`part_id` = indice dello slot = traccia del recorder); `track_active` dice quali sono **in uso** (max 16). Come GarageBand: l'utente aggiunge e toglie tracce, gli slot non in uso non si vedono in Studio ne' in Suona.

- `daw.track_active` `{ch: bool}`: in `daw_state_update`/`GET /api/daw/state`, negli snapshot di undo/redo, nel progetto (`tracks[].active`, 5.1). Un progetto nuovo (`empty_session`) e l'avvio dell'app hanno **una sola** traccia attiva (la prima); il costruttore di `MultiTrackDAW` le attiva tutte (compatibilita' con i test).
- Uno slot inattivo e' **inerte**: il gate `_audible` (mute/solo, D35) lo include, quindi niente playback ne' monitor live (le note tenute si rilasciano); non si arma (`arm` -> `404 NOT_FOUND`); `compute_conflicts(parts, active)` lo ignora (nessun avviso su parti che non suonano).
- **Aggiungi** (`POST /api/daw/track/add`): attiva il primo slot libero, azzera nome/colore/mute/solo di quello slot, **una** operazione annullabile ("Aggiungi traccia"). La parte dello slot prende ingresso e destinazione **dell'ultima traccia attiva** (stesso dispositivo e stesso tipo, interna/esterna) con canali MIDI incrementali: il primo canale libero tra le tracce attive con lo stesso dispositivo (in ingresso) e con la stessa destinazione (in uscita); un ingresso "tutti i canali" dell'ultima non si copia. Suono e CC sono quelli di partenza del nuovo strumento (batteria sul canale 10). Organo e Mug-73 **non si ereditano** (sono strumenti del Pi, uno solo ciascuno): la traccia nuova suona col Pi, sul canale del suo numero se libero. Risposta `{channel, part, conflicts, revision}`. Oltre 16: `409 TRACK_LIMIT`. Durante il Record: `409 RECORDING_ACTIVE`.
- **Togli** (`POST /api/daw/track/<t>/remove`): cancella note e clip dello slot, lo disattiva, riporta nome/colore/mute/solo/arm ai valori iniziali; una operazione annullabile ("Elimina traccia"; Annulla riporta anche l'attivazione). La parte NON viene toccata (resta com'era: e' inerte). L'ultima traccia attiva non si toglie (`409 LAST_TRACK`), uno slot gia' inattivo -> `404 NOT_FOUND`, in Record `409 RECORDING_ACTIVE`.
- Duplica traccia su uno slot inattivo lo attiva (stesso undo). Import MIDI: la sostituzione attiva solo i canali del file (o la prima se e' vuoto), l'unione attiva i canali che ricevono note.
- Il client sceglie ingresso e uscita di ogni traccia dal pannello del suono (`PATCH /api/parts/<t>`, "Tutti i canali" = ingresso `null`); non esiste "omni" in uscita (serve un canale).

## 7. Import/export MIDI (SMF)

Owner: `ui-persistence` (`daw_recorder.py:import_midi`/`export_midi`, `app.py:daw_midi_*`). Le route SMF esistenti restano; nell'UI diventano esplicitamente **Importa MIDI** ed **Esporta MIDI**, separate da Salva progetto. Un SMF non e' un progetto: alias porte e confini clip non sono portabili (l'export lo dice all'utente).

### 7.1 Rappresentazione neutra di bank/program

Il dizionario `channel_programs` scambiato con `export_midi`/`import_midi` ha la forma `{ch: {"bank": (MSB << 7) | LSB, "program": p}}` (14 bit, come oggi in `export_midi` e come atteso da `test_DESIRED_import_keeps_bank_msb1_lsb2_program7`, che confronta il dizionario **esatto** `{'bank': 130, 'program': 7}`: nessuna chiave in piu').

### 7.2 Import

- **Suono iniziale**: per ogni canale, il **primo** Program Change, se cade a un tick `<=` del primo note-on del canale (stesso tick incluso), e' "iniziale": va in `channel_programs` con il bank dato dagli ultimi CC0/CC32 visti **prima** di esso (assenti = 0). Quei CC0/CC32 e quel PC sono consumati (non entrano nelle tracce). Fixture `bank_program_cc.mid` -> `{0: {"bank": 130, "program": 7}}`.
- **Tutti gli altri** Program Change e CC0/CC32 restano **eventi nel tempo** al loro beat (fixture: `(4.0, [0xC0, 12])` in `tracks[0]`). Il PC a beat non zero non e' piu' perso e non "vince" sul suono iniziale (anomalia A1).
- Restano compatibili: `test_workload_import_export_import_is_stable` (PC iniziali consumati: `total_events == 16000`), `test_sustain_and_pitchbend_survive_round_trip`.
- Note, CC, sustain, pitch bend, poly/channel pressure preservati. Messaggi senza canale (SysEx, realtime, meta non gestiti) scartati e **contati**: warning `IMPORT_DROPPED_EVENTS` con `details.counts`.
- Tempo/metro: i `set_tempo` diventano la **traccia Tempo** (gradini al loro battito, `tick / ticks_per_beat`; prima del primo set_tempo vale 120, lo standard MIDI; un solo tempo = nessuna traccia, il BPM del brano). I `time_signature` diventano il metro del brano e i **cambi di metro** (1.2; prima del primo vale 4/4, lo standard MIDI; allo stesso tick vale l'ultimo; uno che ripete il metro in corso non conta); nessun `time_signature` -> resta il metro del brano. Un cambio a meta' battuta o un metro non supportato (`{"type":"meter","value":"3/4","beat":1.0}`), o piu' di 1000 cambi di tempo -> `422 IMPORT_NEEDS_CONVERSION` con `details.issues` (es. `[{"type":"tempo_map","count":1500},{"type":"meter","value":"7/32"}]`) salvo `convert: true` (query/form), che salta quei cambi di metro (resta il metro di prima) e, con troppi cambi, il **primo** tempo, e risponde con warning `IMPORT_CONVERTED`. `convert` assente (client legacy, D26) = come `convert: true`; solo `convert: false` esplicito da' il 422. Un tempo fuori da `30..300` BPM (il primo o un gradino) e' anch'esso una conversione (`{"type":"tempo_range","value":<bpm>}` in `details.issues`, BPM riportato nell'intervallo), mai un clamp silenzioso. L'import si annulla con la sua tempo map. L'export scrive un `set_tempo` per ogni gradino sulla prima traccia e il `time_signature` vero (N/D, `clocks_per_click` = 96/D: in /4 il 24 di sempre), piu' uno per ogni cambio di metro all'inizio della sua battuta.
- **Clip**: l'import crea un clip per traccia importata, `[primo beat, ultimo beat + 0.125)` (stesso margine della fine Record, 6.4: ogni evento importato e' posseduto; anomalia A7). Gli eventi importati appartengono al clip creato; con Aggiungi resta un clip separato anche se interseca clip esistenti (D3).
- Un solo livello di undo per l'intero import (A13); `revision` +1; progetto `dirty` (5.6, staccato dal file se sostitutivo).
- Nomi traccia: con Sostituisci, se una traccia SMF contiene un solo canale e un meta `track_name`, quel nome DOVREBBE diventare il nome della traccia (troncato a 32).
- Applicazione del suono iniziale (route `daw_midi_load`/`daw_midi_upload`), per traccia `t` secondo la sua parte:
  - **interna** -> bank FluidSynth secondo la convenzione 7.3 (`MSB`, con percussioni su canale 9), `select` via console, parte e `channels` aggiornati;
  - **esterna** -> `sound.bank_msb = bank >> 7`, `sound.bank_lsb = bank & 127`, `sound.program`; invio CC0/CC32/PC alla porta solo se `available`. NON DEVE essere applicato nulla a FluidSynth per parti esterne (oggi `select` incondizionato a FluidSynth: anomalia A22).
  - Il test `test_midi_upload_applies_bank_msb_only_to_synth` diventa: parte 0 interna -> `select 0 <sf_id> 1 7`.

### 7.3 Export e conversione bank per parti interne

- `export_midi(channel_programs)` resta neutro (scrive `CC0 = bank >> 7`, `CC32 = bank & 127`, PC a tick 0) e i suoi test restano validi. La conversione dal **bank FluidSynth** di una parte interna al valore neutro e' fatta dal chiamante con **una sola** funzione (`project_store.fluid_bank_to_smf(bank, channel)` e inversa `smf_to_fluid_bank(bank14, channel)`), secondo la modalita' di default di FluidSynth `synth.midi-bank-select = gs` (CC0 = numero di bank, CC32 ignorato; `startfluid.sh` non la cambia):
  - bank interno `0..127` -> neutro `bank << 7` (MSB = bank, LSB = 0);
  - bank interno `128` su canale `9` -> neutro `0` (in GS il canale 10 e' batteria: FluidSynth seleziona le percussioni);
  - bank interno `>= 128` su altri canali -> non rappresentabile: si scrive solo il PC (`{"bank": None, "program": p}`) e si aggiunge il warning `BANK_NOT_REPRESENTABLE`;
  - import su parte interna: bank FluidSynth = MSB (`bank14 >> 7`); se `destination.channel == 9` -> `128`.
  Oggi `daw_midi_save` passa il bank FluidSynth direttamente come valore a 14 bit (bank 128 -> MSB 1/LSB 0; bank 5 -> MSB 0/LSB 5) e l'import legge solo il MSB: asimmetrico. La convenzione GS e' **da verificare con FluidSynth reale** (D5).
- Estensione di `export_midi` (compatibile): una voce del dizionario PUO' avere `"bank": None` (nessun CC0/CC32 iniziale) e/o `"program": None` (nessun PC iniziale). Un canale **assente** dal dizionario mantiene il comportamento di oggi (CC0=0, CC32=0, PC 0: test `test_export_structure`).
- Parti esterne: neutro = `(bank_msb << 7) | bank_lsb`; entrambi `null` -> `"bank": None`; uno solo `null` -> scritto come 0 (in SMF il bank select e' la coppia CC0+CC32); `program null` -> `"program": None`. Round-trip garantito: MSB 1, LSB 2, PC 7 -> stessi valori (piano sez. 12).
- Export su 16 canali logici, canale = ID traccia (come oggi); nomi traccia = nomi DAW (oggi `"Channel N"`); i PC/bank nel tempo esportati al loro tick (gia' oggi: sono eventi).

---

## 8. API HTTP

Legenda colonna "Cambia": **=** invariata; **+** estensione additiva (campi nuovi in risposta/richiesta facoltativi, busta 2.1, stessi codici HTTP per gli errori esistenti); **S** semantica cambiata (descritta). Colonna "Fase" = chi la modifica. Inventario completo di partenza: `docs/regression-checklist.md` sez. 2 (corretto qui dove serviva: la route legacy `/set_effect` non ha whitelist, quella socket si').

### 8.1 Route esistenti

| Metodo, path | Cambia | Fase | Contratto |
| --- | --- | --- | --- |
| GET `/`, `/settings`, `/presets` | = | — | Restano; `/settings` e `/presets` aprono il pannello della shell tramite i loro template (owner `ui-offline-settings`), senza modificare `app.py`. |
| GET `/list_sf2`, `/get_instruments` | = | — | Array nudi (legacy). Nuovo equivalente: `GET /api/soundfonts`. |
| GET `/load_sf2/<file>` | S | persistence | Testo invariato; aggiorna lo stato SoundFont (4.6). |
| GET `/select_prog/<chan>/<bank>/<prog>` | S | routing | `chan` = ID parte; solo parti interne (esterna -> HTTP 409 testo `"Parte esterna"`); scrive via `save_part`; rende `dirty` scena e progetto. |
| GET `/set_effect/<type>/<val>` | S | routing | Whitelist `gain`, `reverb.level`, `chorus.level` (altro -> 400 testo), come `handle_effect_update` (anomalia A10a). |
| GET `/cc/<chan>/<cc>/<val>` | S | routing | `chan` = ID parte, inviato alla destinazione della parte sul suo canale; persistenza debounced in `parts`. |
| GET `/reset_channel/<chan>` | S | routing | Solo parti interne (esterna -> 409 testo). UI con conferma (`ui-live`). |
| GET `/refresh_status`, `/get_state` | + | routing | `/get_state` aggiunge chiavi `parts`, `scene` (additivo). |
| GET `/api/capture_current_config` | + | persistence | Aggiunge `pan` per canale. |
| GET `/api/presets/list` | + | persistence | Include le scene v1 (`font` = `soundfont.file`); ignora `.legacy_backup/`. |
| GET `/api/presets/load/<file>` | + | persistence | File v1 -> forma legacy (4.2); legacy -> verbatim. |
| POST `/api/presets/save` | = | — | Deprecata (suffisso `_N` conservato solo per `presets.html`, D16). |
| DELETE `/api/presets/delete/<file>` | = | — | |
| POST `/api/presets/rename` | S | persistence | Nome file di destinazione esistente (diverso dall'origine) -> `409 NAME_EXISTS`, nessuna sovrascrittura (A10b). |
| POST `/api/presets/apply` | S | persistence | Invia anche `pan` se presente; persiste lo stato effettivo; resto invariato (4.3). |
| GET `/api/network` | = | — | Il vecchio `GET /api/midi_devices` (`aconnect -i`) e' stato rimosso con la modalita' `legacy`; il registro e' `/api/midi/*`. |
| GET `/api/audio_devices`, POST `/api/save_hardware` | + | audio (Mug-73) | Schede per nome `plughw:CARD=<id>` (i numeri vengono convertiti), `devices[].channels`, campo `engine` (`mug73`, `audio_rate`, `jack_period`, `jack_periods`, `mug73_outputs`, `available` = jackd installato, `mug73_available`, `fallback` = JACK non partito, suona solo FluidSynth su ALSA; JACK e' sempre acceso, non c'e' una chiave per spegnerlo). Per l'organo: `organ` (anche in `save_hardware`) e `organ_available` (jackd, `setBfree` e `a2jmidid` installati). `save_hardware` accetta gli stessi campi di `engine`: un valore non valido -> `400 BAD_REQUEST` con `details.field`, nulla salvato, nessun riavvio. |
| GET `/api/daw/state` | + | persistence | `data.revision` (6.6). |
| POST `/api/daw/record/start` | S | routing | Preflight input (3.7): `503 PORT_UNAVAILABLE`; Play attivo -> `409 TRANSPORT_ACTIVE`; "nessun canale armato" resta 400. Accetta `return_to_start` (bool, default `true`): vedi "Ritorno al punto di partenza dopo Record" (implementato da `ui-studio`). |
| POST `/api/daw/record/stop` | S | routing | Chiude note/sustain aperti (3.7); risposta + `revision`. |
| POST `/api/daw/play/start` | S | routing | Nessuna destinazione -> `503 PORT_UNAVAILABLE`; warning `PLAYBACK_TRACKS_UNAVAILABLE`. |
| POST `/api/daw/play/stop`, `/stop_all`, `/rewind` | + | routing | Rilascio note/sustain tracciati. |
| POST `/api/daw/panic` | S | routing | Contenuto PANIC 3.7, tutte le destinazioni. |
| POST `/api/daw/seek_beat` | + | routing | Rilascio note se in Play; 409 durante Record come oggi. |
| POST `/api/daw/bpm`, `/time_signature` | + | persistence | DEVONO emettere `daw_state_update` (oggi `set_bpm`/`set_time_signature` non lo fanno: anomalia A20) e rendere `dirty`. |
| POST `/api/daw/metronome/toggle`, `/loop_points`, `/loop/toggle` | + | persistence | `dirty` per i loop; il click non rende `dirty`. |
| POST `/api/daw/undo`, `/redo` | + | persistence | + `revision`; `error.code = NOTHING_TO_UNDO` (HTTP 400 invariato). |
| POST `/api/daw/track/<t>/arm` | = | — | Non rende `dirty`. |
| POST `/api/daw/track/<t>/mute`, `/solo` | + | routing | Effetto immediato in playback con rilascio note (A25); `dirty`. |
| POST `/api/daw/track/<t>/clear`, `/api/daw/clear_all` | + | studio | + `revision`. |
| POST `/api/daw/track/<t>/clear_range` | S | studio | Regola clip 6.4 (A16); `expected_revision`; + `revision`. |
| POST `/api/daw/track/<t>/duplicate` | S | studio | `{dest_channel, include_config?, confirm_overwrite?}` (6.4, A17). |
| POST `/api/daw/track/add` | + | studio | `{expected_revision?}` -> `{channel, part, conflicts, revision}`; `409 TRACK_LIMIT` (6.9). |
| POST `/api/daw/track/<t>/remove` | + | studio | `{expected_revision?}` -> `{channel, removed_events, revision}`; `409 LAST_TRACK`, `404 NOT_FOUND`, `409 RECORDING_ACTIVE` (6.9). |
| POST `/api/daw/track/<t>/rename`, `/color` | S | persistence | Un livello di undo (A14); `dirty`; + `revision`. Errore con busta 2.1 (oggi `status:error` senza messaggio). |
| GET `/api/daw/track/<t>/clips` | + | persistence | + `revision`. |
| GET `/api/daw/track/<t>/activity` | S | persistence | Accoppiamento FIFO (6.2). |
| GET `/api/daw/full_density_map`, `/full_note_map` | + | persistence | + `revision` (fuori da `map`). Nessuna chiamata a ogni tick. |
| POST `/api/daw/quantize` | S | persistence | Accoppiamento FIFO; + `revision`. |
| POST `/api/daw/transpose` | + | persistence | `expected_revision`; + `revision`. |
| POST `/api/daw/preview_note` | S | routing | Inviata alla **destinazione della traccia** via router (oggi `noteon`/`noteoff` su console FluidSynth); stessa durata 40-400 ms. |
| POST `/api/daw/copy` | S | studio | Pair-aware + sustain; `{channel, start_beat, end_beat}` oppure `{channel, clip_id}`; risposta `{copied, clipboard: {kind: "range"|"clip", length_beats, source_track}}`. Non cambia `revision`. |
| POST `/api/daw/paste` | S | studio | `{channel, beat, expected_revision?}`; risposta `{pasted, new_clip_id|null, revision}`; `409 EMPTY_CLIPBOARD`. Con appunti vuoti oggi ritorna `{status: ok, pasted: 0}`: i client legacy ricevono ora 409 (accettabile: era un falso successo). |
| POST `/api/daw/clip/move`, `/resize`, `/split`, `/merge`, `/delete`, `/transpose` | S | studio | Regole 6.4; `expected_revision?`; + `revision`; codici esistenti (400/404/409) invariati. |
| GET `/api/daw/track/<t>/events` | + | persistence | + `revision`. |
| PUT/DELETE `/api/daw/track/<t>/events/<index>` | + | persistence | `expected_revision?`; `RECORDING_ACTIVE` mappato sul 400 esistente per compatibilita'; + `revision`. |
| POST `/api/daw/track/<t>/add_note` | + | persistence | + `revision`. |
| PUT `/api/daw/track/<t>/edit_note_pair`, DELETE `/delete_note_pair` | + | persistence | `expected_revision?`; + `revision`. |
| POST `/api/daw/midi/save` | S | persistence | Conversione bank 7.3; nomi traccia; warning `BANK_NOT_REPRESENTABLE`. |
| GET `/api/daw/midi/list`, DELETE `/delete/<f>`, GET `/download/<f>` | = | — | |
| GET `/api/daw/midi/load/<f>`, POST `/api/daw/midi/upload` | S | persistence | Import 7.2; parametri nuovi facoltativi `convert`, `discard_changes` (query per `load`, form per `upload`). Controllo `dirty` solo se il parametro `discard_changes` e' presente: `false` + progetto `dirty` + Sostituisci -> `409 UNSAVED_CHANGES`; `true` -> procede. Parametro assente (client legacy) = comportamento attuale senza controllo (D13); i client nuovi DEVONO inviarlo sempre. `convert` assente = conversione automatica con warning (D26); i client nuovi DEVONO inviarlo (`false` per chiedere conferma all'utente). `409` durante transport invariato. |

**Override HTTP legacy** (unici casi in cui `error.code` e HTTP non seguono la tabella 2.3; tutto il resto la segue):

| Route esistente | Condizione | `error.code` | HTTP conservato |
| --- | --- | --- | --- |
| PUT/DELETE `/api/daw/track/<t>/events/<index>`, PUT `/edit_note_pair`, DELETE `/delete_note_pair`, POST `/add_note` | durante Record | `RECORDING_ACTIVE` | 400 |
| stesse route | indice non valido | `BAD_REQUEST` (`details.field`) | 400 |
| POST `/api/daw/bpm` | durante Play/Record | `TRANSPORT_ACTIVE` | 400 |
| POST `/api/daw/track/<t>/duplicate` | trasporto attivo (oggi stesso messaggio di "sorgente vuota") | `TRANSPORT_ACTIVE` | 400 |
| POST `/api/daw/record/start` | gia' in Record | `TRANSPORT_ACTIVE` | 400 |
| POST `/api/daw/undo`, `/redo` | durante Play/Record (oggi indistinguibile da pila vuota) | `TRANSPORT_ACTIVE` | 400 |
| POST `/api/daw/clip/split` | punto fuori dal clip (oggi stesso 404 di "clip non trovato") | `BAD_REQUEST` (`details.field: "split_beat"`) | 404 |
| POST `/api/daw/record/stop`, `/play/stop` | niente da fermare | `BAD_REQUEST` | 400 |

Le route nuove NON DEVONO usare override. Le route legacy a testo (`/select_prog`, `/reset_channel`) restano testo: il 409 per parte esterna e' un `409` con corpo testo.

### 8.2 Route nuove (minime)

Tutte con busta 2.1. `<t>` = ID traccia, `<id>` = ID scena/progetto, `<alias>` = alias dispositivo.

**Sistema e modalita'** (owner `ui-routing`)

| Metodo, path | Richiesta | Risposta (`200` salvo indicazione) |
| --- | --- | --- |
| GET `/api/system/status` | — | `{synth: {console: "available"|"missing", midi_port: <stato 3.5>, click: <stato>}, soundfont: <stato 4.6>, revision}` |

**Lingua dell'interfaccia** (owner `ui-shell`; deviazione D39)

| Metodo, path | Richiesta | Risposta (`200` salvo indicazione) |
| --- | --- | --- |
| GET `/api/ui_lang` | — | `{lang: "it"|"en", langs: [{id, label}]}`. `lang` = chiave `ui_lang` di `last_state.json` (assente o sconosciuta -> `it`). |
| POST `/api/ui_lang` | `{lang: "it"|"en"}` | `{lang}`. Valore diverso -> `400 BAD_REQUEST` con `details.field = "lang"`, nulla salvato. Vale per tutto il dispositivo (ogni telefono/tablet) e per il pannello di Mug-73. Il browser ricarica la pagina dopo la risposta: nessun evento Socket.IO. |
| GET `/lang.js` | — | Script `window.MS_LANG = "it"|"en"; window.MS_STRINGS = {chiave: testo}`: i testi della lingua scelta (l'italiano completa le chiavi che mancano in inglese). `index.html` lo carica per primo con `?l=<lingua>&v=<versione>`: il contenuto segue `?l=` (senza, la lingua salvata); con `v` uguale alla versione attuale dei file dei testi la risposta e' `Cache-Control: public, max-age=31536000, immutable`, altrimenti `no-cache`. In inglese aggiunge `window.MS_MUG73 = {groups, subs, names}` (nomi e categorie dei preset di Mug-73, solo per la visualizzazione). |
| GET `/mug73/panel` | — | In piu': nella `<head>` e' iniettato uno script che unisce `lang` a `localStorage["ladder72.settings"]` prima che la pagina di Mug-73 lo legga, e `<html lang>` segue la lingua. |

**Porte e dispositivi** (owner `ui-routing`)

| Metodo, path | Richiesta | Risposta |
| --- | --- | --- |
| GET `/api/midi/ports[?all=1]` | — | `{inputs: [{name, descriptor, aliases: [..], excluded: null|"system"|"through"|"own"}], outputs: [{name, descriptor, aliases, internal: bool, excluded}]}`. `name` = nome runtime (non persistere). |
| GET `/api/midi/devices` | — | `{devices: [{alias, label, input, output, controls, status: {input: <stato>, output: <stato>}, candidates: {input: [name...], output: [...]}}]}` (`candidates` solo se `ambiguous`). |
| PUT `/api/midi/devices/<alias>` | `{label, input: {from_port: "<name runtime>"} | {descriptor: {...}} | null, output: (idem), controls: [..]|null}` | `201` se nuovo, `200` se aggiornato: `{device}`. Alias non conforme -> 400. |
| DELETE `/api/midi/devices/<alias>` | — | `{}`; usato da parti -> `409 DEVICE_IN_USE`. |
| POST `/api/midi/devices/<alias>/select` | `{direction: "input"|"output", port: "<name runtime>"}` | Scelta tra candidati ambigui, solo runtime: `{device}`. Porta non tra i candidati -> 400. |

**Parti** (owner `ui-routing`)

| Metodo, path | Richiesta | Risposta |
| --- | --- | --- |
| GET `/api/parts` | — | `{parts: [16 parti 3.1], runtime: [{part_id, input_status, destination_status, monitor_effective, warnings: [..]}], conflicts: [3.6]}` |
| GET `/api/parts/<t>` | — | `{part, runtime}` |
| PATCH `/api/parts/<t>` | sottoinsieme di `{input, destination, monitor, sound, cc, keys}`: `input`/`destination`/`sound` sostituiscono l'intero sotto-oggetto; `cc` e `keys` fondono le chiavi (`keys` tornata al predefinito sparisce dalla parte); regole di default 3.2 al cambio di `kind` | `{part, runtime, conflicts, applied: {delivery: "sent"|"failed"|"skipped", sent: ["program","cc7",...], destination_status}}`. Parte risultante non valida -> `422 VALIDATION_FAILED`; cambio `input` in Record -> `409 RECORDING_ACTIVE`; destinazione non disponibile -> `200` con `applied.delivery: "skipped"` e config salvata (la destinazione configurata si conserva). |

Il fast path degli slider resta `cc_update` (Socket.IO, `chan` = ID parte). Per i globali interni resta `effect_update`.

**SoundFont** (owner `ui-persistence`)

| Metodo, path | Richiesta | Risposta |
| --- | --- | --- |
| GET `/api/soundfonts` | — | `{files: ["GeneralUser-GS.sf2", ...], current: <stato 4.6>, default: "GeneralUser-GS.sf2"}` |
| POST `/api/soundfonts/<nome>` | corpo = il file, `application/octet-stream` | `201 {file}` (nome ripulito, estensione minuscola); nome non `.sf2`/`.sf3` -> `400`; esiste già -> `409 NAME_EXISTS` (mai sovrascrive); non è un SoundFont intero -> `422`; oltre 1 GB -> `413`; spazio -> `500 DISK_FULL`; altro upload -> `409 OPERATION_IN_PROGRESS`; Play/Record -> `409 TRANSPORT_ACTIVE`. |
| DELETE `/api/soundfonts/<percorso>` | — | `{file}`; inesistente -> `404`; caricato, in caricamento, salvato per l'avvio o predefinito -> `409 SOUNDFONT_IN_USE`. |
| POST `/api/soundfont/load` | `{file}` | `202 {job: <stato 4.6 con state "loading">}`; inesistente -> `404 NOT_FOUND`; in corso -> `409 SOUNDFONT_LOADING`; Play/Record -> `409 TRANSPORT_ACTIVE`. |
| GET `/api/soundfont/status` | — | `{soundfont: <stato 4.6>}` |
| GET `/api/drumkit` | — | `{drum_kit: {kit: null\|"pearl"\|"zeppelin"\|"drs", kits: [{id, name, available}]}}` (4.6.1) |
| POST `/api/drumkit` | `{kit: null\|"pearl"\|"zeppelin"\|"drs"}` | `{drum_kit}` come GET; scena e progetto modificati se cambia; `kit` assente o sconosciuto -> `400`; file del kit assente -> `404 NOT_FOUND` (`kind: "drum_kit"`); Play/Record -> `409 TRANSPORT_ACTIVE`; SoundFont in caricamento -> `409 SOUNDFONT_LOADING`; caricamento non verificato -> `503 DRUM_KIT_FAILED` (si resta sul SoundFont). |

**Scene** (owner `ui-persistence`)

| Metodo, path | Richiesta | Risposta |
| --- | --- | --- |
| GET `/api/scenes` | — | `{scenes: [{id, name, created, modified, soundfont, source: "v1"|"legacy", favorite, order, valid, error?}], current: <scene_state>}`, ordinate per `order` poi nome. |
| GET `/api/scenes/current` | — | `{scene_state}` |
| GET `/api/scenes/<id>` | — | `{scene: <v1, migrata se legacy>, source, warnings}` |
| POST/PATCH/DELETE `/api/library/<kind>/folders` (`kind` = `scenes` o `songs`) | `{path}`; PATCH `{path, new_path}` (rinomina/sposta con il contenuto) | `{folders, folder_of}`; `409 NAME_EXISTS`/`FOLDER_NOT_EMPTY`, `404 NOT_FOUND`. |
| PUT `/api/library/<kind>/place` | `{id, folder}` (`''` = radice) | `{folders, folder_of}` |
| GET `/api/library/<kind>` (`kind` = `midi`, `audio` o `soundfonts`) | — | `{folders, items: [{id, filename, name, folder, size, modified}]}`. Cartelle VERE sul disco (`file_store.py`): l'ID e' il percorso relativo alla radice del tipo (`"Rock/intro.mid"`); `drumkits/` dei SoundFont e' riservata. Per questi tipi anche `.../folders` e `.../place` agiscono sul disco e rispondono con l'albero (piu' `id` per `place`). |
| PATCH `/api/library/<kind>/item` (`midi`, `audio`, `soundfonts`) | `{id, name}` | Rinomina nella stessa cartella (l'estensione resta): `{folders, items, id}`; `409 NAME_EXISTS`. |
| GET `/api/library/soundfonts/refs?path=` | — | `{refs: {scenes, projects}}`: quanti file cambierebbero spostando/rinominando quel SoundFont o cartella. Spostare o rinominare un SoundFont riscrive `soundfont.file` (o `font` legacy) in scene e progetti, il font di `last_state` e lo stato 4.6. |
| PUT `/api/library/audio/upload?name=&folder=` | corpo = il file (`.wav`/`.mp3`) | `201 {id}`; contenuto non WAV/MP3 -> `422 VALIDATION_FAILED`; Play/Record -> `409 TRANSPORT_ACTIVE`. |
| POST `/api/scenes` | `{name, overwrite_id?, folder?}` | Salva come (cattura 4.4): `201 {scene}`; `409 NAME_EXISTS`. |
| PUT `/api/scenes/<id>` | `{}` | Salva (sovrascrive con lo stato corrente, conserva id/nome/created; backup se legacy): `{scene}`. |
| PATCH `/api/scenes/<id>` | `{name?, favorite?, order?}` | `{scene_meta}`; nome esistente -> `409 NAME_EXISTS`. `favorite`/`order` in `library.json`. |
| DELETE `/api/scenes/<id>` | — | `{}`; se era la corrente -> `scene_state.scene_id = null`, `dirty = true`. |
| POST `/api/scenes/<id>/preflight` | `{discard_changes?, allow_partial?}` | 4.5 |
| POST `/api/scenes/<id>/recall` | `{discard_changes?, allow_partial?}` | 4.5 |

**Progetti** (owner `ui-persistence`)

| Metodo, path | Richiesta | Risposta |
| --- | --- | --- |
| GET `/api/projects` | — | `{projects: [{id, name, modified, size_bytes, valid, error?, folder}], current: <project_state>, folders}` (anche GET `/api/scenes` da' `folder` per voce e `folders`; `save_as` e `upload` accettano `folder?`) |
| GET `/api/projects/current` | — | `{project_state, revision}` |
| POST `/api/projects/new` | `{discard_changes?, reset_parts?}` | `{project_state, revision}` |
| POST `/api/projects/open` | `{id, discard_changes?, allow_partial?, soundfont?: "require_match"|"keep_current"}` | `{project_state, revision, sound: <come recall 4.5>, warnings}`; errori 5.6. |
| POST `/api/projects/save` | `{overwrite?}` | `{project_state}`; `409 NO_CURRENT_FILE`/`FILE_CHANGED`; `500 DISK_*`. |
| POST `/api/projects/save_as` | `{name, overwrite_id?}` | `201 {project_state}`; `409 NAME_EXISTS`. |
| PATCH `/api/projects/<id>` | `{name}` | `{project_meta}`; `409 NAME_EXISTS`. |
| DELETE `/api/projects/<id>` | — | `{project_state}` |
| GET `/api/projects/<id>/download` | — | allegato `application/json` |
| POST `/api/projects/upload` | multipart `file`, `name?` | `201 {project_meta}`; `413`, `422`, `409 NAME_EXISTS`. |

**Editing DAW atomico** (owner `ui-studio`; usate da `ui-studio` e `ui-editor`)

| Metodo, path | Richiesta | Risposta |
| --- | --- | --- |
| POST `/api/daw/cut` | `{channel, start_beat, end_beat, expected_revision}` | `{copied, removed, clipboard, revision}` (6.4) |
| POST `/api/daw/clip/create` | `{channel, start_beat, end_beat, expected_revision}` | `201 {clip, revision}` |
| POST `/api/daw/clip/duplicate` | `{channel, clip_id, expected_revision}` | `201 {new_clip_id, revision}`; `404` |
| PUT `/api/daw/track/<t>/notes/batch` | `{expected_revision, edits: [{on_idx, off_idx, on_beat?, off_beat?, note?, velocity?}]}` (`expected_revision` obbligatoria) | `{modified, revision}`; tutte le modifiche applicate in un solo passaggio sugli indici della revisione attesa, un sort, un undo (`daw_recorder.py:edit_notes_batch`, oggi senza route). Indice fuori intervallo o `on_idx` che non punta a un note-on -> `422 VALIDATION_FAILED` e nessuna modifica (oggi `edit_notes_batch` salta in silenzio le voci invalide). |
| DELETE `/api/daw/track/<t>/notes/batch` | `{expected_revision, pairs: [{on_idx, off_idx}]}` | `{removed, revision}` (`delete_notes_batch`). |

**Editor note/eventi** (owner `ui-editor`, D28-D31)

| Metodo, path | Richiesta | Risposta |
| --- | --- | --- |
| GET `/api/daw/track/<t>/notes` | — | `{channel, revision, notes: [[note, vel, start, end, on_idx, off_idx, clip_id]], clips, max_beat, beats_per_measure, beat_unit, beat_groups, bar_beats}`: note di UNA traccia accoppiate FIFO (6.2), una copia sotto lock (`get_track_notes`). |
| GET `/api/daw/track/<t>/automation[?clip=ID]` | — | `{controllers: [{ctrl, count, clips: [id]}], revision}` per `count` decrescente; `ctrl` = `cc:<0-127>`, `pb`, `at`, `m73:<id>` (i gruppi Mug-73 non compaiono come `cc:99/98/6/38`); `clips` = ID unici ordinati, 0 = libero. Sola lettura, snapshot coerente. |
| GET `/api/daw/track/<t>/automation/<ctrl>[?clip=ID]` | — | `{ctrl, points: [{beat, value, clip}], min, max, integer, revision}`; punti per beat (stabile), beat non arrotondati; `pb` -8192..8191, `m73` in unita' della pagina (un punto per gruppo, clip del primo evento). `ctrl` non valido -> `422 VALIDATION_FAILED`; traccia fuori 0-15 -> `400 BAD_REQUEST`. |
| PUT `/api/daw/track/<t>/automation/<ctrl>` | `{from_beat, to_beat, points: [{beat, value}], clip?, expected_revision}` | `{removed, added, revision}`. Sostituisce gli eventi di UN controllo in `[from_beat, to_beat)` (vuoto = cancella); beat assoluti crescenti nell'intervallo, valori in `min..max` (interi se `integer`), max 8192 punti. Ogni punto dentro una clip non batterista (con `clip`: dentro quella, e si tolgono solo i suoi eventi), altrimenti `422` `reason: "fuori clip"`. Se il valore in vigore a `to_beat` cambierebbe, si aggiunge un punto di ripristino a `to_beat`. `TRANSPORT_ACTIVE` durante Play/Record; un livello di undo ("Modifica automazione"). |
| POST `/api/daw/copy`, `/api/daw/cut` con `pairs` | `{channel, pairs: [{on_idx, off_idx}], expected_revision}` (`expected_revision` obbligatoria con `pairs`) | `{copied, removed, clipboard, revision}`: appunti `range` con origine = primo note-on; incolla con `paste_at` (regola ID di `add_note`). Taglia = un undo, i clip restano. `409 RECORDING_ACTIVE` in Record. |
| PUT `/api/daw/track/<t>/events/batch` | `{expected_revision, edits: [{index, beat?, cc_num?, cc_value?, program?, pitch?, value?}]}` | `{modified, revision}`; indice di nota, ripetuto, fuori intervallo o campo non applicabile al tipo -> `422 VALIDATION_FAILED`, nessuna modifica. |
| DELETE `/api/daw/track/<t>/events/batch` | `{expected_revision, indices: [..]}` | `{removed, revision}`; un evento di nota porta con se' il partner FIFO dello stesso clip. |

**Collegamenti audio JACK** (owner audio, `jack_routes.py`)

| Metodo, path | Richiesta | Risposta |
| --- | --- | --- |
| GET `/api/audio_routes` | — | `{routes: {fluidsynth: ["1,2"], mug73: ["3,4"]}, saved, sources: [{id, label}], mug73, jack: {running, rate, buffer, outputs, live: {<sorgente>: {present, pairs, irregular}}}}`. `routes` = salvati in `audio_routes`, con i predefiniti (FluidSynth 1-2, Mug-73 su `mug73_outputs`) per le sorgenti mancanti. Sorgente `organ` (client JACK `setBfree`, predefinito 1-2) e campo `organ` (motore acceso) come per `mug73`. |
| POST `/api/audio_routes` | `{routes: {<sorgente>: ["a,a+1", ...]}}` (solo le sorgenti da cambiare; coppie con `a` dispari oppure uscite singole `"n"` = sinistra e destra sommate in mono; massimo 8) | Come GET, piu' `applied: {running, applied, missing, errors}`. Salva e, se JACK gira, applica subito (Mug-73 solo se attivo). Nessun riavvio. Valore non valido -> `400 BAD_REQUEST`, nulla salvato. |
| POST `/api/audio_graph` | `{op: "connect"|"disconnect", from: "src:<sorgente>"|"fx:<id>", to: "fx:<id>"|"out:<a,a+1 o n>", level?}` | Patchbay della finestra Collegamenti (come il Graph di qjackctl): un cavo tirato o tolto. `fx_link.graph_edit` lo traduce in `audio_routes` + istanze di `fx`, salvati insieme e applicati una volta sola; risposta come GET `/api/audio_routes`, con `message` se un collegamento diretto passa ora da un insert. L'uscita di un effetto si sposta, non si toglie (`400`). Emette `fx_changed`. |
| POST `/api/fx/chain`, GET `/api/fx/<id>/meter` | POST `{chain: "clean"\|"crunch"\|"lead"\|"ambient"}` | Catena chitarra pronta (`fx_presets.CHAINS`): crea in un colpo `comp1 -> drive1 -> cab1 -> chorus1 -> delay1` con i preset di fabbrica indicati (accesi solo quelli della catena, gli altri pronti e spenti), la Classica (`cguitar`) entra nel primo e l'ultimo esce dove usciva lei; risponde come `/api/audio_routes` piu' `added: [id]`; 400 se supera i limiti o il budget. Il meter (solo compressore): `{gr: dB <= 0 \| null}`, chiesto a matfx con `r <id>` (la pagina lo chiede ogni 160 ms solo a scheda aperta, accesa e visibile). `GET /api/fx/load`: `{ok: true, cpu, xruns}` (`cpu` = carico DSP di JACK, tutto il sistema audio e non solo matfx; `xruns` dall'avvio di matfx) dal comando `c` di matfx (UDP, risponde `c <cpu %> <xrun dall'avvio>`: `jack_cpu_load` e contatore del callback xrun), `{ok: false}` se matfx non risponde (la pagina lo chiede ogni 3 s solo a rack visibile). `GET /api/fx` e `/api/audio_routes` portano anche `types` (`fx_types.schema()`), `budget`, `load`. |
| GET/POST `/api/fx/presets`, DELETE `/api/fx/presets/<u:n>` | POST `{fx_id, name}` | Preset degli effetti (`fx_presets.py`): `{presets: {eq: [...], rev: [...]}}`, di fabbrica e tuoi (`u:<n>`, file `fx_presets.json`). Il POST salva i parametri attuali dell'istanza (stesso nome = sostituito); emette `fx_presets`. Applicarne uno = POST `/api/fx/<id>` `{params}`. Le istanze hanno anche `name` (testo, massimo 24 caratteri; vuoto = nome automatico). |
| GET/POST `/api/master`, GET `/api/master/meter` | POST `{on?, db?, limit?, save?}` | Volume generale (`master_link.py`, stadio Master di matfx su tutto cio' che esce su 1-2): `{master: {on, db (-40..18), limit}, db_min, db_max, available?}`. `on` cambia grafo e collegamenti (spento = nessuna porta, audio dritto); `db`/`limit` vanno a matfx con un datagramma; `save: false` non scrive (trascinamento). Se matfx non c'e' risponde `applied: false, available: false`. Emette `master_changed`. Il meter: `{meter: {on, peak: [dBFS L, R], gr: dB del limitatore} | null}`, picchi da l'ultima richiesta. Stato in `last_state.json` `master` (impianto, non progetto). |

**Esportazione audio in WAV e MP3** (owner audio, `audio_export.py`; registratore JACK `home/matteo/mateq/matrec.c`; MP3 con `lame`)

| Metodo, path | Richiesta | Risposta |
| --- | --- | --- |
| GET `/api/audio_export` | — | `{export: {state: "idle"\|"recording"\|"converting"\|"done"\|"error"\|"cancelled", kind: "export"\|"convert", job, filename, elapsed, duration, warnings, error}}`. |
| POST `/api/audio_export` | `{name, click?}` | Suona il brano dall'inizio (senza loop) e lo registra; `{export}`. `click`: `"none"` (default), `"mix"` (sommato ai due lati), `"left"`/`"right"` (click su quel lato, musica in mono a meta' volume sull'altro); con il click il solo della traccia Click non vale. Rifiuti: `AUDIO_UNAVAILABLE`, `TRANSPORT_ACTIVE`, `NOTHING_TO_PLAY`, `DISK_FULL`, `OPERATION_IN_PROGRESS`. Errore durante la registrazione: `export.error.code = AUDIO_FAILED`. Stop, salto o Rec = `cancelled`. Avvisi: `PLAYBACK_TRACKS_UNAVAILABLE`, `AUDIO_EXTERNAL_TRACKS`, `AUDIO_DROPPED`, `AUDIO_CLIPPED`, `AUDIO_SILENT`. |
| GET `/api/net/status`, GET `/api/net/scan` | — | `{available, helper, active:{mode,name}, hotspot:{exists,ssid,address}, saved}`; `{networks:[{ssid,signal,secured,in_use}]}`. |
| POST `/api/net/wifi` | `{ssid, password, hidden}` | Salva la rete senza collegarsi. La password non torna mai al client. |
| POST `/api/net/hotspot_password` | `{password}` | 8–63 caratteri ASCII; vale dal prossimo avvio dell'hotspot. |
| POST `/api/net/reboot` | `{mode: "hotspot"\|"wifi", profile?}` | Riavvia il dispositivo; la modalità vale per quel solo avvio. Rifiuto `TRANSPORT_ACTIVE` in Play/Record. |
| POST `/api/audio_export/cancel` | — | `{export}`; annulla e scarta il file (se registrava, ferma il trasporto). |
| GET `/api/audio_files` | — | `{files: [{filename, name, size, modified}]}`. |
| GET, DELETE `/api/audio_files/<filename>` | — | Scarica (`audio/wav`, `audio/mpeg`) o elimina; `NOT_FOUND`. |
| POST `/api/audio_files/<filename>/mp3` | — | Crea l'MP3 (192 kbit/s) di un WAV, che resta; `{export}`. Rifiuti: `NOT_FOUND`, `AUDIO_UNAVAILABLE` (manca `lame`), `TRANSPORT_ACTIVE`, `DISK_FULL`, `OPERATION_IN_PROGRESS` (una sola operazione audio alla volta). |

**Organo Hammond** (`organ_link.py`): setBfree (GPL, pacchetto Debian, processo a parte), acceso con `"organ": true`. Il pacchetto ha solo JACK MIDI: il router scrive sulla porta ALSA "Midi Through", che `a2jmidid -e` porta a setBfree. Strumento `organ` nel registro, `controls: ["7"]` perche' i CC 70-78 sono i drawbar. Ascolta i canali 1 (upper), 2 (lower), 3 (pedali). Il volume della traccia e' il CC7: nel setBfree compilato da MatSynth (`home/matteo/setbfree`, patch `matsynth-volume.patch`, funzione MIDI `master.volume`, curva (v/127)^2) agisce dopo overdrive, riverbero e Leslie, quindi non cambia la distorsione; l'espressione (swell, prima dell'overdrive) e' il CC11, comando `expression` (0..127, iniziale 127, su tutti e tre i manuali): manopola Espressione nella console e nel pannello della traccia, segue il pedale della tastiera, si assegna con il MIDI learn, sta in scene e progetti ma non nei preset (come il Leslie, `organ_presets.LIVE_ONLY`). startfluid.sh e il riavvio dell'organo usano `/home/matteo/setbfree/setBfree` se c'e', altrimenti `/usr/bin/setBfree` del pacchetto, dove il CC7 torna a essere lo swell. Il volume e' uno solo per tutto l'organo: `router.set_shared_cc('organ', ['7'])` lo copia su tutte le parti che suonano l'organo, sia da `/cc` e `cc_update` sia dalla tastiera, e `parts_changed` le riporta tutte; in Suona i loro fader si muovono insieme (icona a catena) e la sorgente mostra la tastiera (Sup/Inf/Ped). Comandi (`organ_params.py`) tenuti da MatSynth in `organ_settings` e rimandati all'avvio; scene e progetti li salvano nel blocco facoltativo `organ` (`{comando: intero}`; assente = l'organo resta com'e'; warning `ORGAN_NOT_APPLIED` a organo spento). `GET /api/organ` -> `{enabled, values}`; `POST /api/organ {part, changes, origin?}` (la parte deve suonare con l'organo) invia, salva e, durante il Record, scrive i CC nella traccia. Ogni comando va al suo manuale: dalla parte stessa se il suo canale lo accetta, altrimenti da una traccia attiva dell'organo su quel manuale (e finisce nel suo take), altrimenti direttamente allo strumento sul primo canale che lo accetta (senza registrazione). Cosi' la Console organo (`organ_panel.js mountConsole`) regola le tre tastiere da una traccia qualsiasi: in Suona sta in fondo alla vista (`#lv-organ`, visibile quando la parte selezionata suona l'organo) e il pulsante del pannello della traccia ci scorre. Nel mixer di Suona le tracce vicine dell'organo formano un mobile di legno (`live.js organRuns`): la sorgente nomina la tastiera, ogni striscia mostra i drawbar del suo manuale in miniatura e sotto c'e' una targhetta col Leslie che gira con velocita' e rampe di setBfree (`rotorStep`, `whirl.*` dalle regolazioni; fermo con prefers-reduced-motion); toccarla porta alla console. Le tracce vicine di Mug-73 hanno il loro mobile (classi `mg-*`, stile del pannello di Mug-73: frontale ardesia e fianchi di noce) con una targhetta: logo e un oscilloscopio ambra che si accende con le note in arrivo (`input_activity`, `scopePath`); toccarla apre il pannello di Mug-73; altrove `openConsole` la apre nel pannello `organ-console`. Passando una traccia all'organo, se e' l'unica dell'organo Suona propone una, due tastiere o l'organo completo e aggiunge le tracce mancanti (`/api/daw/track/add` + `PATCH /api/parts/<n>` sul canale del manuale); evento `organ_changed {values, origin}`. I controller della tastiera diretti all'organo aggiornano lo stesso stato. MIDI learn: `organ_midi_map` in `last_state.json` (`{cc: {target, mode: abs|press}}`, predefinita per il Fantom: CC80 Leslie e CC81 percussione a pressione, CC17 overdrive, CC91 vibrato superiore, CC93 armonica della percussione); il router traduce il controller assegnato prima di monitor e registrazione. `POST /api/organ/midi` con `{learn: funzione|null}` (scade in 20 s), `{target, cc: n|null, mode}` o `{reset: true}`; `GET /api/organ` riporta anche `midi_map, learning, targets`; evento `organ_midi`. **Tracce organo in Suona**: il tocco sulla sorgente assegna la prima tastiera libera (sup, inf, pedali) e con tre tracce organo l'organo non viene piu' proposto; lasciando l'organo la parte riprende il canale del proprio numero. Nel mixer le tracce organo sono sempre disegnate vicine, in ordine di tastiera (solo ordine CSS: i numeri di traccia non cambiano, Studio resta in ordine numerico). La console in pagina (`#lv-organ`) si vede solo quando la parte selezionata suona l'organo. In Studio l'intestazione delle tracce organo e Mug-73 prende lo stesso materiale (`.st-head[data-inst]`, `studio.js` `renderHeadSound`) e la pillola della sorgente dice la tastiera dell'organo o "Mug-73".

**MIDI learn degli strumenti** (`cc_learn.py`, `static/js/cc_learn.js`): DX7, piano elettrico, Solina, Mellotron, Mug-73 e organo usano lo stesso meccanismo. Nel pannello il pulsante **Learn** accende la modalita': i comandi assegnabili hanno un contorno e il CC in un bollino, toccarne uno lo sceglie senza cambiarne il valore, il prossimo controller mosso sulla tastiera (sul canale di una parte che suona quello strumento) gli viene assegnato; il fumetto accanto al comando permette di togliere l'assegnazione e, per i comandi a due stati, di scegliere "a pressione" (`press`) o "segue il valore" (`abs`). **Predefiniti** ripristina la mappa iniziale. Un controller per funzione e una funzione per controller; mai assegnabili CC0/32, 6/38, 98-101 e 120-127. Le mappe sono dell'impianto, non di scene e brani: `<strumento>_midi_map` in `last_state.json` (`{cc: {target, mode}}`). Il router traduce (`set_input_transform(alias, fn, per_channel)`, una traduzione per strumento) prima di monitor e registrazione. DX7, piano elettrico e Solina: mappa iniziale = i CC nativi dello strumento (DX7 74 brillantezza, 71 risonanza, 75 mono; epiano 70-79; Solina 70-78), il controller assegnato diventa il CC nativo della funzione e il pannello si riallinea (`<strumento>_changed` con origin vuota); un CC nativo non assegnato viene scartato, cosi' una funzione spostata su un altro controller non risponde piu' al vecchio. Mug-73: mug73d non legge i CC, quindi il controller assegnato diventa un parametro `{"t":"p"}` in unita' della pagina (interi a scatti, a due stati da 64 in su), registrato nelle tracce come i movimenti del pannello; mappa iniziale CC5 glide, CC71 emph, CC74 cutoff (quella della pagina di Mug-73, senza la rotella); i comandi si scelgono nella pagina incorporata (`mug73_embed.js`, messaggi `mug73Learn`/`mug73LearnSel`), pulsanti e fumetto stanno nella scheda di Suona. API: `GET /api/<dx7|epiano|solina|mellotron|mug73|cguitar>/midi` -> `{midi_map, learning, targets}`; `POST` stessa route con `{learn: funzione|null}` (scade in 20 s), `{target, cc: n|null, mode}` o `{reset: true}`; evento `<strumento>_midi`. L'organo mantiene `POST /api/organ/midi` ed `organ_midi`.

**Regolazioni dell'organo** (`organ_setup.py`, pannello `#ms-panel-organ` di `organ_setup.js`, aperto dal pannello dell'organo): parametri dello strumento setBfree 0.8.13 (Leslie, timbro, percussione, vibrato, preamplificatore, riverbero, accordatura). Sono dell'impianto (`organ_setup` in `last_state.json`, con `organ_setup_version`: 2; i valori salvati prima della versione 2 perdono guadagni e sag dell'overdrive, che tornano agli iniziali), non di scene e brani. Due famiglie: *dal vivo* (`live: true`: rampe e freno del Leslie, filtri della tromba, guadagno d'ingresso e d'uscita, polarizzazione, controreazione e sag dell'overdrive) viaggiano come CC 21-23 e 102-117 sul canale 1, con il valore sulla griglia del CC (`grid`, formule di `whirl.c` e `overdrive.c`); i parametri dell'overdrive vanno solo come CC perche' nel file di setBfree 0.8.13 hanno un altro significato (guadagni nudi, iniziali 3.5675 e 0.8795; `xov.ctl_sagtobias` = recupero del sag) e la polarizzazione e' `u` con bias = 0.7·u² (iniziale u = 0.874); *al riavvio* vanno in `default.cfg` di setBfree (`$XDG_CONFIG_HOME/setBfree/`, predefinito `~/.config`; `MATSYNTH_ORGAN_CFG` lo sposta), che MatSynth riscrive e che contiene anche le assegnazioni dei CC. `GET /api/organ/setup` -> `{values, params, sections, presets, waves, enabled, pending, map_ready, restarting, last_restart_s}` (`pending` = parametri al riavvio diversi da quelli con cui gira setBfree; `map_ready` falso finche' setBfree non e' ripartito con il file di MatSynth). `POST /api/organ/setup` con `{changes}`, `{preset: {group, name}}` o `{reset: sezione|"all"}` (+ `origin`) -> stessi campi di stato + `values`, `changed`; evento `organ_setup`. `POST /api/organ/restart` riavvia solo setBfree con la sua riga di comando (organo muto per qualche secondo), ricollega le uscite della matrice e rimanda comandi e regolazioni; `SYNTH_UNAVAILABLE` a organo spento, `RECORDING_ACTIVE` durante il Record, `OPERATION_IN_PROGRESS` se gia' in corso; avanzamento con l'evento `organ_restart {phase: stopping|starting|connecting|done|failed, seconds?, message?}`. Nel pannello Suono dell'organo (`organ_panel.js`) le regolazioni dal vivo hanno anche le loro manopole (overdrive accanto a Carattere, Leslie in "rampe, freno e suono della tromba"), sullo stesso stato.

**Preset dell'organo** (`organ_presets.py`): suoni scelti dal menu e dalle frecce della parte, applicati da MatSynth con i CC (mai Program Change: i programmi interni di setBfree cambierebbero l'organo a sua insaputa). `f:<n>` = registrazioni del pacchetto setBfree (`pgm/default.pgm`): drawbar sul manuale della parte, percussione e vibrato del superiore se la parte e' sul canale 1; Leslie e overdrive restano. `u:<n>` = i tuoi (file `organ_presets.json` accanto a `last_state.json`, numeri mai riusati): tutti i comandi tranne il Leslie piu' i parametri dell'overdrive; lo stesso nome (maiuscole a parte) sostituisce. `drive:light|medium|heavy` = tre overdrive pronti (overdrive acceso, Carattere 0, ingresso/uscita/bias sulla griglia), misurati sul motore di setBfree allo stesso volume del suono pulito; non cambiano il preset in uso. `GET /api/organ/presets` -> `{presets: [{id, name, group, user}], groups, drives, current: {id, name, modified}|null, drive: nome|null}` (`modified` = un valore del preset cambiato dopo; `drive` = overdrive pronto riconosciuto nello stato). `POST /api/organ/presets/apply {part, id, origin?}` (la parte deve suonare con l'organo) -> `{values, setup, current, drive}`; `NOT_FOUND` per un id sconosciuto, `SYNTH_UNAVAILABLE` a organo spento o non raggiungibile. `POST /api/organ/presets {name}` salva l'organo com'e' (diventa il preset in uso) -> `{id, presets, groups, drives, current, drive}`; `DELETE /api/organ/presets/u:<n>` cancella (`NOT_FOUND` se non c'e'). Il preset in uso sta in `organ_preset` di `last_state.json`. Eventi `organ_preset {current, drive}` (a ogni cambio di comandi o dell'overdrive) e `organ_presets` (elenco cambiato).

**Piano elettrico** (`epiano_link.py`, `epiano_params.py`, `epiano_presets.py`): mda ePiano in `epianod`, acceso con `"epiano": true`. Lo stato è uno solo, sul server: nove manopole 0..127 (`decay`, `release`, `hardness`, `treble`, `tremolo`, `rate`, `touch`, `width`, `drive`), ciascuna mandata come CC (70-79) su qualunque canale; il volume è quello della parte (CC7). Alle parti non si concede altro che il CC7. `GET /api/epiano` -> `{enabled, values, presets, preset}`: `presets` = i cinque di fabbrica (`default`, `bright`, `mellow`, `autopan`, `tremolo`, `user: false`) poi i tuoi (`u:<n>`, `user: true`), con i valori di ciascuno; `preset` = id di quello in uso (o `null` se le manopole sono state mosse). `POST /api/epiano` `{changes: {comando: 0..127}, origin?}` o `{preset: id, origin?}` -> `{values, presets, preset}`; `BAD_REQUEST` per comandi o valori fuori schema o id sconosciuto, `SYNTH_UNAVAILABLE` se epianod non è raggiungibile. `POST /api/epiano/presets {name}` salva le manopole attuali come preset tuo (nome senza spazi doppi, massimo 32 caratteri; lo stesso nome, maiuscole a parte, sostituisce quel preset; massimo 50) -> `{id, presets, preset}`; `BAD_REQUEST` per nome vuoto o non valido, `DISK_ERROR` se il file non si scrive. `DELETE /api/epiano/presets/u:<n>` cancella uno dei tuoi -> `{presets, preset}`; `NOT_FOUND` se non c'è (i preset di fabbrica non si cancellano). I tuoi stanno in `epiano_presets.json` accanto a `last_state.json` (`format: matsynth-epiano-presets`, `version: 1`, `next`: numero mai riusato); un file rovinato dà nessun preset e non viene sovrascritto finché non si salva. Un preset applicato manda i nove CC (mai Program Change). Eventi `epiano_changed {values, origin}` (a ogni cambio di manopole, origine esclusa) e `epiano_presets {presets, preset}` (elenco cambiato).

**Solina** (`solina_link.py`, `solina_params.py`, `solina_presets.py`): string machine `solinad` (DSP proprio, `home/matteo/solina/`), accesa con `"solina": true`. Stesso schema del piano elettrico: stato unico sul server, nove manopole 0..127 (`violin`, `viola`, `cello`, `bass`, `attack`, `release`, `ensemble` acceso da 64 in su, `rate`, `depth`), mandate come CC 70-78 su qualunque canale; il volume è il CC7 della parte, l'unico concesso alle parti. `GET /api/solina`, `POST /api/solina` `{changes}` o `{preset, origin?}`, `POST /api/solina/presets {name}` e `DELETE /api/solina/presets/u:<n>` hanno gli stessi corpi, errori e limiti di `/api/epiano` (cinque preset di fabbrica: `strings`, `violin`, `viola`, `cello`, `full`; i tuoi in `solina_presets.json`, `format: matsynth-solina-presets`). Eventi `solina_changed {values, origin}` e `solina_presets {presets, preset}`. Salvato in `last_state.json` come `solina_settings`; come l'epiano non entra in scene e progetti.

**Mellotron** (`mellotron_link.py`, `mellotron_params.py`, `mellotron_presets.py`): riproduttore di nastri tipo M400, `mellotrond` (DSP proprio, `home/matteo/mellotron/`), alias `mellotron` (client JACK e porta ALSA `Mellotron`), acceso con `"mellotron": true`, piu' tracce. I nastri stanno nella cartella `tapes/` accanto al binario (una cartella per nastro con `tape.raw` e `tape.idx`, note MIDI 43-77, scritte da `tools/make_mellotron_tapes.py`), fuori dal repo. Schema della Solina: stato unico sul server, comandi mandati come CC su qualunque canale, alle parti solo CC7 e CC10 (pan). Comandi: `tape_a` 75, `tape_b` 76, `tape_c` 77 (numero del nastro, **0..9**); gli altri 0..127: `mix` 71 (0 = solo pista A, 64 = solo B, 127 = solo C), `tone` 74, `pitch` 70 (64 = esatto, +-3 semitoni), `attack` 73, `release` 72, `wow` 78, `age` 79, `click` 80 e gli interruttori (acceso da 64 in su) `dyn` 81, `loop` 82, `half` 83, `extend` 84. Il daemon capisce anche CC64, CC120/123 e il pitch bend (+-2 semitoni). `GET /api/mellotron` risponde come la Solina piu' `tapes` = `[{id, name}]` (posizione = valore del CC); `POST /api/mellotron` `{changes}` o `{preset, origin?}`, `POST /api/mellotron/presets {name}`, `DELETE /api/mellotron/presets/u:<n>`, `GET/POST /api/mellotron/midi` (un controller assegnato a un nastro si scala su 0..9; a pressione passa al nastro successivo). Preset di fabbrica = Program Change 0-5: `violins`, `flute`, `choir`, `stchoir`, `brass`, `worn`; i tuoi in `mellotron_presets.json` (`format: matsynth-mellotron-presets`, max 50). Eventi `mellotron_changed {values, origin}` e `mellotron_presets {presets, preset}`. Salvato come `mellotron_settings`; in scene, brani e Record come la Solina (blocco facoltativo `mellotron`, warning `MELLOTRON_NOT_APPLIED`).

**Matdrum** (`matdrum_link.py`, `matdrum_params.py`, `matdrum_presets.py`, daemon `home/matteo/matdrum/matdrumd`, kit fatti da `tools/make_matdrum_kit.py`): batteria a campioni a strati di dinamica (round robin fatto dal daemon: il router non applica il suo ai pezzi esterni), alias `matdrum` (client JACK e porta ALSA `Matdrum`), acceso con `"matdrum": true`, piu' tracce. Argomenti: `--kits /home/matteo/matdrum/kits --client Matdrum --program <kit salvato> --jack-connect SX,DX`. Un kit per cartella, numerato in ordine alfabetico (Program Change = indice; `kit.json` ha `name`, `license`). Porte JACK: `out_l/out_r` (uscita principale, collegata come ogni motore) e `rev_l/rev_r` (mandata al riverbero dei pezzi): le seconde entrano nel ritorno Riverbero predefinito del mixer come sorgente virtuale `matdrum_rev` a livello 1 (`fx_link.REV_KEYS`, `mixer_link.compile_sends`, `jack_routes._link_aux`) e il livello vero e' `send` di ogni pezzo; se il ritorno e' spento (nessun send acceso) non si sente. Alle parti si concede solo il CC7. **Stato** (`matdrum_settings`, uno solo, in scene e brani come blocco facoltativo `matdrum`, warning `MATDRUM_NOT_APPLIED`): `{kit: int, mode: "live"|"static", pieces: {kick|snare|hihat|toms|cymbals|perc: {eq|gate|trans|comp|drive: {on: bool, p: [n numeri 0..1]}, vol, pan, send, tune: 0..1, mute, solo: bool}}, bus: {comp: {on, p}}}`; `p` ha 18 valori per `eq` (peq.h), 5 `gate`, 2 `trans`, 6 `comp`, 6 `drive` (`matdrum_fx.h`); `vol` 0 = muto altrimenti -60..+6 dB (0 dB = 0,909), `pan` 0,5 centro, `tune` 0,5 = 0 (+-12 semitoni). Il daemon non conserva niente: `_engine_ready` rimanda tutto (`matdrum_link.all_messages`). **Daemon**: note-on, CC7, CC10, CC120/123 e Program Change su qualunque canale; il resto SysEx `F0 7D 4D 44 <cmd> ... F7` con valori a 14 bit (MSB LSB): `01 p s n v1..vn` parametri dello stadio s (0 gate, 1 transient, 2 EQ, 3 comp, 4 drive) del pezzo p (0-5 nell'ordine kick snare hihat toms cymbals perc, 6 = bus del kit, solo comp), `02 p s on`, `03 p k v` (k 0 vol, 1 pan, 2 send, 3 mute, 4 solo, 5 tune), `04 m` (0 Live, 1 Statica = Applica), `05` fabbrica. **Live/Statica**: Statica applica EQ e intonazione ai campioni (ricalcolo in background, `progress` 0..1); toccare EQ (parametri o interruttore) o intonazione riporta in Live e il server lo rispecchia (`mode: "live"` nel cambio). Un POST con `mode: "static"` e EQ/tune insieme resta Statica (la modalita' va per ultima). **API**: `GET /api/matdrum` -> `{enabled, values, kits: [{index, id, name, license}], presets, preset}`; `POST /api/matdrum` `{changes}` (albero parziale della stessa forma dello stato, le liste `p` sempre intere, anche `kit`), `{preset: id}` (applica `pieces` e `bus` del preset, non kit e modalita') o `{reset: true}`, piu' `origin?`: manda solo la differenza (`400` se non valido, `SYNTH_UNAVAILABLE` se il daemon non risponde, lo stato resta com'era) e risponde come il GET; `POST /api/matdrum/mode` `{mode: "static"|"live"}` (con Statica gia' attiva rifa' Applica); `POST /api/matdrum/presets {name}`, `DELETE /api/matdrum/presets/u:<n>` come la Solina (cinque preset di fabbrica `naturale`, `rock`, `jazz`, `pop_secco`, `parallela_ny`, da tarare a orecchio; i tuoi in `matdrum_presets.json`, `format: matsynth-matdrum-presets`, max 50, un preset = `{pieces, bus}`). **Meter**: id `matdrum` in `meters_sub`; il valore dei `meters` e' lo stato del daemon (`/dev/shm/matdrum.state`, riscritto ogni 100 ms, letto solo a motore acceso e se il file ha meno di 1,5 s) come `{mode, progress, kit, pieces: [{act, gate, comp}] x6, bus}` (`act` attivita' 0..1, `gate`/`comp` riduzione di guadagno in dB <= 0), `null` se spento. Eventi `matdrum_changed {values, origin}` (sottoalbero cambiato) e `matdrum_presets {presets, preset}`. Il **batterista** (`POST /api/daw/drummer/track`) manda le tracce nuove su Matdrum se il motore e' installato e `/home/matteo/matdrum/kits` ha dei kit; il canale 10 di FluidSynth resta scelta dal selettore strumento e i brani esistenti tengono la destinazione. Niente MIDI learn (la batteria non ha manopole a CC).

**Amsynth** (`amsynth_link.py`, `amsynth_params.py`, `amsynth_bank.py`, `amsynth_presets.py`): synth sottrattivo a due oscillatori, amsynth 1.13.4 (GPL-2+, Nick Dowell) compilato **senza interfaccia** da `home/matteo/amsynth/build.sh` (Docker arm64, con `matsynth-light.patch` che toglie il lavoro a vuoto senza cambiare i calcoli; binario e `amsynth_factory.bank` non stanno nel repo), alias `amsynth` (client JACK `Amsynth`, porta ALSA `MIDI IN`), acceso con `"amsynth": true`, piu' tracce, 8 voci. amsynth ha CC fissi solo per CC1 e CC7: gli altri li legge dal file `$HOME/.config/amsynth/controllers` (128 righe, nome del parametro o `null`) che `engines._amsynth_argv` riscrive dalla tabella `amsynth_params.CONTROLS`, con `HOME=/home/matteo/amsynth/home`; avvia anche un banco `matsynth` di un solo preset a default, cosi' il preset 0 di fabbrica non imposta volume e riverbero. 36 comandi 0..127 (tutti i parametri tranne volume e riverbero, che e' dei send di matfx; scelte a posti = posizione normalizzata, interruttori da 64 in su), CC 14-31, 70-83, 85-88; il volume e' il CC7 della parte, l'unico concesso alle parti. Preset di fabbrica: "Init" + i 26 del banco di fabbrica, letti a runtime (`f<n>`); i tuoi in `amsynth_presets.json` (`format: matsynth-amsynth-presets`, max 50). `GET /api/amsynth` (con `defaults`), `POST /api/amsynth` `{changes}` o `{preset, origin?}`, `POST /api/amsynth/presets {name}`, `DELETE /api/amsynth/presets/u:<n>`, `GET/POST /api/amsynth/midi`: stessi corpi ed errori della Solina. Eventi `amsynth_changed {values, origin}` e `amsynth_presets {presets, preset}`. Salvato come `amsynth_settings`; in scene, brani e Record come la Solina (blocco facoltativo `amsynth`, warning `AMSYNTH_NOT_APPLIED`).

**Chitarra** (`guitar_link.py`, `guitar_params.py`, `guitar_presets.py`, `strum.py`, `static/js/guitar_models.js`): uno strumento con un selettore **Modello**. **Classica** = `guitard` (DSP proprio, `home/matteo/guitar/`, solo `--model classical`), alias `cguitar` (porta ALSA e client JACK "Classica"), acceso con `"cguitar": true`, **una traccia alla volta** (`409 GUITAR_BUSY`). Gli altri modelli sono le chitarre del SoundFont, parti interne banco 0 programmi 24-31 (Nylon, Acciaio, Jazz, Clean, Muted, Overdrive, Distorsione, Armonici), senza limite di tracce: ogni modello ha una ricetta di CC della parte e un livello di CC7 misurato su MatSynth_Eq.sf2, e cambiando modello il volume della parte si scala del rapporto fra i livelli. Classica: 6 corde = 6 voci (Karplus-Strong esteso con due polarizzazioni per corda, cassa con risonatori sull'uscita; l'eccitazione e' generata a ogni nota dal tocco e dalla forza su un asse continuo polpastrello-unghia-plettro leggero-plettro forte, costanti tarate sui campioni nylon CC0 di Meta-open-sound: la velocity cambia anche il timbro, non solo il volume; attacco che sale in pochi ms, battimenti lenti, glide d'intonazione col pizzico forte, decadimento piu' rapido delle parziali alte e dei tasti premuti). Tocco **Nessuno** = la Classica di prima, senza tocchi, congelata in `guitard_flat_engine.h` e compilata nello stesso `guitard`: comando `flat` (CC83, da 64 in su), si cambia al volo senza riavvii (le note gia' partite finiscono nel loro motore); i preset di fabbrica hanno `flat` 0. Livello d'uscita del motore coi tocchi allineato a quello di prima (unghia, velocity 40-120). Manopole 0..127 mandate come CC su qualunque canale: `bright` 70, `pluck` 71, `body` 72, `decay` 73, `strum` 74, `strum_speed` 75, `real` 76, `noise` 77, `bend_range` 79, `palm` 81, `touch` 82, `flat` 83, `vel_touch` 84. A scatti: `strum` (0-31 spento, 32-63 giu', 64-95 alternato, 96-127 su; acceso, le note entro 30 ms dalla prima sono un accordo e partono ordinate e sfalsate di 4-160 ms, scala esponenziale `MIN·(MAX/MIN)^(1-v/127)`, 64 ≈ 25 ms, con velocity -4% per corda; una nota che arriva entro 60 ms dalla chiusura e' una ritardataria dello stesso accordo: prende il suo posto nella pennata in corso, le note non ancora partite slittano di un passo, la direzione non cambia), `touch` (0-42 polpastrello, 43-85 unghia, 86-127 plettro; `flat` da 64 = Nessuno, prevale), `bend_range` (2/5/12 semitoni); `vel_touch` interruttore da 64 = tocco secondo la velocity di ogni nota (1-32 polpastrello, 33-64 unghia, 65-96 plettro, 97-127 Nessuno; vale al posto di `touch`/`flat`, solo per la Classica); `real` (corde reali) interruttore da 64, iniziale 127 (acceso): ogni nota sulla sua corda e tasto (E2 A2 D3 G3 B3 E4, 19 tasti, la corda acuta 24; la stessa nota ripizzica la sua corda, sei corde piene: la nuova nota prende la piu' vecchia che la raggiunge); spento, le sei voci suonano qualunque nota senza vincoli di corda e tasto (vale per il motore coi tocchi). Legato e armonici non ci sono piu' in guitard (resta il modello SoundFont "Armonici", GM 31).  **Corde reali per il SoundFont**: stesso comportamento via router, comando della parte `88` (`strings.py`, mai mandato a FluidSynth, da 64 acceso, assente = acceso): le note tenute di una parte interna con una chitarra (banco 0, programmi 24-31) stanno ognuna sulla sua corda (`strings.pick`, le stesse regole di `pick()` di guitard.cpp, note fuori estensione piegate per ottave anche nella nota mandata: sotto il Mi basso suona un'ottava sopra, come guitard); prima di un note-on il router spegne la nota che occupava la corda scelta (o la stessa nota, che si ripizzica), quindi al massimo sei note insieme; dopo lo strum, cioe' al momento in cui la nota parte davvero. Rilascio tracce, stop, panic e cambio di parte azzerano le corde. **Tono** delle chitarre del SoundFont: nel pannello la manopola "Tono" e' il Cutoff (CC74, modulatore del campione sul filtro, +-4800 cent); il comando `89` (sotto) fa lo stesso sullo stesso filtro e non ha piu' una manopola, resta nel router per i salvataggi esistenti e torna a 64 cambiando suono. Comando `89` (0..127, 64 = come il campione, mai mandato cosi' a FluidSynth), NRPN sul generatore initialFilterFc (`midi_router.tone_nrpn`, +-3600 cent), accanto a Cutoff (CC74) e Risonanza (CC71); torna a 64 cambiando suono come il sustain. Strum e corde reali seguono la parte cambiando modello. Lo **strum vale per tutti i modelli** con lo stesso comportamento, ed e' sempre del router (`MidiRouter.send_track`, `strum.Strummer`; panic, stop, rilascio tracce e cambio di parte svuotano le code; la registrazione salva le note come suonate): per il SoundFont legge i CC `86`/`87` della parte, per la Classica i comandi `strum`/`strum_speed` dello strumento (pannello, preset, MIDI learn: `MidiRouter.set_classical_strum`). guitard riceve sempre CC74 = 0 (`strum.guitard_msg`, in `send_device` e `send_track`): il suo strum interno resta nel codice ma spento, per non pennare due volte. Dalla tastiera arrivano anche pitch bend, CC64 e CC1 (palm mute dal vivo, si somma a `palm`); alle parti si concede solo il CC7. `GET/POST /api/cguitar`, `POST /api/cguitar/presets {name}`, `DELETE /api/cguitar/presets/u:<n>`: stessi corpi, errori e limiti di `/api/solina` (`GET` riporta anche `enabled`; preset di fabbrica `nylon`, `dark`, `flamenco`, `arpeggio`, `pick`; i tuoi in `cguitar_presets.json`, `format: matsynth-guitar-presets`, con `model`). Eventi `cguitar_changed {values, origin}`, `cguitar_presets {presets, preset}`, MIDI learn come gli altri (`cguitar_midi_map`). Salvate in `last_state.json` come `cguitar_settings`; in scene, brani e Record come le manopole della Solina (blocco facoltativo `cguitar`). Riverbero: send di matfx (preset di fabbrica "Chitarra") per la Classica, CC91 della parte per il SoundFont. Interfaccia: casella unica "Chitarra" nel selettore Strumento (ultimo modello della traccia, pref `liveGuitarModel`, se no Classica se libera, se no Nylon); pannello `guitar_panel.js` (`guitar.css`) con manico di 19 tasti: le dita (pallini) sulle corde e sui tasti delle note che suonano davvero (evento `guitar_notes`; corda scelta con le regole di `strings.py`/guitard.cpp, `Fingers`) e il tratto di corda fra il dito e il ponte che vibra (un path SVG per corda, un solo rAF, smorzato; fermo con prefers-reduced-motion; le note arrivano dal router gia' sfalsate, per ogni modello), schede dei modelli a tema, strum in cima per ogni modello, per la Classica preset, tocco (Nessuno, polpastrello, unghia, plettro), palm mute da tenere premuto e MIDI learn, per il SoundFont corde reali (accanto allo strum), filtro con tono, inviluppo con sustain ed effetti.

**Mano destra della chitarra: Libera e Ritmo** (`strum.py`, `strum_styles.py`, `strum_clock.py`; comandi della parte del router, mai mandati a FluidSynth ne' a guitard, tutti opzionali: assenti = lo strum di prima, tranne la risonanza `116`, che assente vale ~150 ms). Tre modi nel pannello (`guitar_panel.js`, sezione "Mano destra"): **Spento** (`86`/`strum` spento: le note come suonate), **Libera** (ogni accordo una pennata: giu', alternato, su) e **Ritmo** (strum acceso + uno stile in `119`: la chitarra accompagna a tempo finche' tieni l'accordo).

*Libera*: il router tiene le note di un accordo (finestra 30 ms, ritardatarie 60 ms) e le sfalsa secondo `106` accelerazione lungo le corde, `107` forza -> velocita', `108`/`109` corde della su e della giu' (2..6), `110` forza della su (50..100%), `111` profilo di velocity lungo le corde (48 = -4%, 0 = -8%, 96 = piatto), `114`/`115` umanizzazione di tempo (15 ms) e forza (+-20%), `116` risonanza (0..400 ms), `117` smorza (da 64), `118` stoppata (soglia di velocity). `102`, `103`, `105`, `112`, `113` (griglia "a tempo" della pennata singola) restano letti dal router per i salvataggi di prima ma il pannello non li mostra piu'.

*Ritmo*: `119` = stile (`strum_styles.STYLES`, valore = posizione + 1: 1 Segui la batteria, 2 rock, 3 pop, 4 ballad, 5 folk, 6 country, 7 valzer, 8 reggae, 9 funk, 10 blues shuffle, 11 arpeggio, 12 Travis, 13 bossa nova, 14 rumba, 15 rasgueado; da 16 in su sono le fasce di "Ripeti" di prima, lette come rock/folk/pop/rock/reggae/valzer/ballad e solo con `102` da 64), `20` andatura (0-42 meta', 43-84 normale, 85-127 doppia; assente = normale), `90` intensita' (0..127, 64 = 1x, da 0,55x a 1,45x), `21` accordo da chitarra (da 64 o assente acceso), stoppate: `22` volume (64 = 1x, da 0,25x a ~1,74x), `23` tipo (0-42 dello stile, 43-84 sempre con la sinistra, 85-127 sempre col palmo), `24` quanto accordo si sente sotto la stoppata con la sinistra (0 secca, 64 = 1x, 127 = 2x) (riga "Stoppata" del pannello, nascosta per gli stili con le dita), `104` swing (50..75%, solo sulle griglie pari), `114`+`115` umanizza (il pannello li muove insieme), `87`/`strum_speed` durata della pennata (12..70 ms su sei corde, la Classica +25%, mai oltre il 45% del passo); valgono anche `106`, `107`, `110`, `111`, `116`. Ogni stile ha uno **schema** per metro (una stringa, un carattere per passo: la lunghezza fa la griglia, 8 = crome in 4/4, 16 semicrome, 12 terzine; piu' stringhe = giro di piu' battute): `D`/`d` giu' su tutte le corde (maiuscola = accento), `U`/`u` su su 4/3 corde alte, `X`/`x` stoppata (35 ms, mai uguale: 4-6 corde passate in 16-30 ms, forza e durata variano con Umanizza; sui passi dispari e' in su, 4 corde dall'acuto, piu' leggera; per la Classica il Ritmo manda prima CC86 = Umanizza (quanto cambia una stoppata dall'altra) e CC80 = 64..127 (quanto preme la mano: 127 ben appoggiata, piu' giu' un po' di corda; il Ritmo manda ~80-115, cosi' sotto il colpo resta un'ombra dell'accordo che cambia ogni volta), dopo CC80 = 0: guitard suona stoppate le note che arrivano entro 100 ms, mano sinistra appoggiata, corda cupa ferma in ~80 ms, colpo sulla cassa e raschio del plettro 80-1100 Hz, costanti `Tune.dead` tarate sullo spettro di stoppate campionate (Gtr. Cut Noise GS: ~55% sotto 300 Hz, ~30% 300-1000 Hz, pochissimo sopra 3 kHz), ogni corda con durata, colpo e banda un po' diversi; solo nel motore coi tocchi, il motore di prima non riceve CC80), negli stili con `chuck: 'palm'` (rumba) `X` e' invece la stoppata col palmo (apagado): pennata giu' piena, l'accordo suona 30-60 ms (mai oltre il 60% del passo) e il palmo lo spegne, per la Classica con le corde ripizzicate piano e stoppate (CC80) come colpo del palmo, per il SoundFont col solo taglio; `x` resta la stoppata con la sinistra, `c` accordo senza basso, `k` skank (tre corde alte, 90 ms), `B`/`A` basso col pollice (fondamentale / alternato), `1`/`2`/`3` indice, medio, anulare sulle tre corde alte, `T` i-m-a insieme, `P` pollice + anulare, `R` rasgueado (quattro dita in fila), `.` pausa. Metri senza schema scritto (5/4, 7/8, 11/8...) = cellule da 2 e 3 pulsazioni sui gruppi del metro (i gruppi dopo il primo senza accento, basso alternato). **Accordo da chitarra** (`strum_styles.voicing`): le note tenute diventano l'accordo come lo mette un chitarrista (basso = la nota piu' grave suonata, poi le note dell'accordo corda per corda in prima posizione con le corde a vuoto, altrimenti in una posizione piu' su col barre'; la quinta si puo' omettere; una nota sola o un bicordo restano come sono). **Tempi**: alla prima nota dopo una pausa il passo in cui cade suona subito (su una pausa: il passo d'inizio dello stile), poi `MidiRouter._rhythm_tick` si riprogramma a ogni passo col BPM e il metro di quel punto (griglia di `strum_clock` con `slots_fn` = numero di passi dello schema). Un accordo nuovo mentre il Ritmo gira non pennata fuori tempo: entra al passo dopo, o rifa' il passo appena suonato se arriva entro 120 ms; un passo che cade mentre si stanno premendo i tasti aspetta l'accordo intero. Dita staccate per cambiare accordo: col plettro la mano passa e smorza (stoppata piano, 50 ms dopo il passo, annullata se intanto arriva l'accordo), con le dita il giro continua sull'accordo di prima; oltre 350 ms senza note il Ritmo si ferma e le corde si spengono dopo la risonanza `116`. I note-off dei tasti non vanno allo strumento (suona l'accordo del Ritmo, che spegne lui le sue note); panic, stop, rilascio tracce e cambio di parte lo fermano; sicurezza 10 minuti. **Segui la batteria**: lo stile corrisponde a quello della clip batterista nel punto (quella che c'e', se no la prossima, se no l'ultima; `MultiTrackDAW._strum_drum_style` -> `MidiRouter.set_drum_style`; tabella `strum_styles.FROM_DRUMS`, senza batteria pop). Evento `strum_step {part, style (scelto), playing (suonato: con Segui la batteria quello della batteria), tokens (passi della battuta), slot, bar, pulses}` a ogni passo (anche le pause), `slot: -1` quando si ferma: il pannello accende la scheda dello stile e ci fa scorrere il cursore. **Griglia** (`strum_clock.py`): la posizione nel brano viene dal trasporto (`MultiTrackDAW._strum_beat_info` -> `MidiRouter.set_beat_clock`: riferimento del click, tempo map, meter map, loop); col trasporto fermo (si suona dal vivo) la mano si ancora alla prima pennata dopo una pausa (2 s o 2 battiti), che vale battere, e tiene la griglia al BPM e al metro sotto il cursore. Prova offline: `guitar_test play classical eventi.txt out.wav` (guitard compilato con `-DGUITAR_OFFLINE`) suona una lista di eventi `secondi n|f|c numero valore`.

**DX7** (`dx7_link.py`, `dx7_params.py`, `dx7_banks.py`): sintetizzatore FM `dx7d` (motore di Dexed, `home/matteo/dx7/`), acceso con `"dx7": true`. Stato unico sul server: `bank` (id del banco = nome del file `.syx` in minuscolo, es. `rom1a`, `vrc105b`), `voice` 0..31 e tre manopole 0..127: `cutoff` (CC74, 127 = filtro escluso), `resonance` (CC71), `mono` (CC75, da 64 in su). I banchi sono i file da 32 voci (bulk dump DX7 da 4104 byte, checksum controllato) in `/home/matteo/dx7/banks/` (non nel repo: `tools/get_dx7_banks.sh` scarica le 8 ROM di fabbrica e le 24 VRC, 1024 voci); un file valido aggiunto compare da solo nel gruppo `other`. La voce scelta va a dx7d come SysEx "single voice" (163 byte), mai Program Change; il volume è il CC7 della parte, l'unico concesso alle parti. `GET /api/dx7` -> `{enabled, values, name, banks: [{id, name, group: factory|vrc|other, title, voices: [32 nomi]}]}` (`name` = nome della voce in uso, `null` se il banco non c'è). `POST /api/dx7 {changes: {bank?, voice?, cutoff?, resonance?, mono?}, origin?}` -> `{values, name}`; `BAD_REQUEST` per comandi o valori fuori schema o banco che non c'è, `SYNTH_UNAVAILABLE` se dx7d non è raggiungibile (stato invariato). Evento `dx7_changed {values, origin}`. Salvato in `last_state.json` come `dx7_settings`; scene e brani lo salvano nel blocco facoltativo `dx7` come l'epiano (sotto). Nel Record entrano solo le manopole (CC), non il cambio di voce.

**Manopole di epiano e Solina in scene, brani e Record**: ogni POST `/api/epiano` / `/api/solina` con valori davvero cambiati segna scena e progetto come modificati; scene e brani le salvano nei blocchi facoltativi `epiano` e `solina` (`{comando: intero}`, assente = lo strumento resta com'e'; a strumento spento un salvataggio conserva il blocco gia' nel brano o nella scena precedente) e il richiamo le riapplica (warning `EPIANO_NOT_APPLIED` / `SOLINA_NOT_APPLIED` a strumento spento). Durante il Record i valori cambiati entrano come CC nella prima traccia in registrazione che suona con quello strumento (`daw_recorder.record_device_cc`); senza una tale traccia non si registra nulla.

**Synth Mug-73** (`mug73_presets.py`, `mug73_link.py`; numerazione dei suoni = mug73d `crates/headless/src/library.rs`)

| Metodo, path | Richiesta | Risposta |
| --- | --- | --- |
| GET `/api/mug73/sounds` | — | `{sounds: [{bank_msb, bank_lsb, program, name, category}], categories}`: MSB 0 = fabbrica (indice = LSB*128 + PC), MSB 1 = i tuoi a posizioni fisse. File di fabbrica illeggibile -> `503 SYNTH_UNAVAILABLE`. Il suono di una parte con destinazione `mug73` usa questi tre numeri. |
| GET `/mug73/panel`, `/mug73/remote.js` | — | Pannello: la pagina `web/ladder72.html` del repo Mug-73 in modalità remota (`web/remote.js`). 404 se non installata. |
| GET `/mug73/panel?embed=1&tab=osc\|filter\|fx\|arp&vh=<px>` | — | Pannello incorporato in Suona (sezione `#lv-mug73`, iframe creato da `live.js`): in fondo alla pagina uno stile che nasconde tastiera, sequencer, aiuto e impostazioni e `static/js/mug73_embed.js`, che usa i globali della pagina (`MODS`, `MODS2`, `FXMODS`, `MODEL`, `S`, `fit`, `applySettings`, `saveSettings`). Mostra solo i moduli della linguetta (Oscillatori, Filtro e inviluppi, Effetti, Arpeggiatore), scala manuale con manopole grandi (100%, pinch a due dita tra 60% e 200% ricordato in `localStorage["matsynth.mug73.scale"]`; durante il gesto le manopole non si muovono), impostazioni solo in memoria (il pannello a tutto schermo tiene le sue). `vh` = altezza della vista su cui si sceglie la disposizione dei moduli. Messaggi con il genitore (`postMessage`, stessa origine): in `{mug73Tab}`, `{mug73View: px}`; out `{mug73Height: px}` (l'iframe prende l'altezza del contenuto, si scorre la vista) e `{mug73Saved: true}` dopo un PUT riuscito su `/api/mug73/panel/user` (l'elenco dei suoni si rilegge). |
| POST `/api/mug73/panel/send` | `{msgs: [1..64 messaggi del protocollo di mug73d con t = p, key, bend, wheel, panic]}` | `{warnings}` (errori riportati da mug73d). Altro -> 400; mug73d spento -> `503 SYNTH_UNAVAILABLE`. |
| GET `/api/mug73/panel/state` | — | `{values, name, wheel, pattern}`: il suono che mug73d sta suonando. |
| GET/PUT `/api/mug73/panel/user` | PUT `{presets: [voci del formato preset]}` | `{presets}` (senza posizioni vuote). Un nome già presente resta nella sua posizione, uno nuovo va in fondo, uno sparito lascia la posizione vuota (`null` nel file). Poi `{"t":"reload"}` a mug73d. Voce non valida -> 400. |

Selezione esplicita: non serve una route; ogni operazione riceve l'oggetto nel body (6.8). Stato "dirty": `GET /api/projects/current`, `GET /api/scenes/current` + eventi 9.2. Stato del sistema: `GET /api/system/status`.

Esempi di richieste/risposte: `docs/schemas/api_examples.json` (verificati dal test per forma della busta e codici).

---

## 9. Eventi Socket.IO

Un solo socket per pagina (`io()` una volta, owner `static/js/api.js`/`state.js` di `ui-shell`); nessun listener duplicato dopo cambio vista. Namespace `/`, `async_mode='threading'` come oggi.

### 9.1 Esistenti (restano)

| Direzione | Evento | Payload | Frequenza | Cambia |
| --- | --- | --- | --- | --- |
| c->s | `cc_update` | `{chan, cc, val}`; `chan` = **ID parte** | coalescato dal client: max ~1 ogni 40 ms per slider + valore finale al rilascio | S (routing per parte); ack busta 2.1 |
| c->s | `effect_update` | `{type in gain/reverb.level/chorus.level, val}` | come sopra | + ack busta |
| c->s | `transport_cmd` | `{cmd, ...}`: `play_start`, `play_stop`, `record_start` (`channel?`, `return_to_start?` bool default `true`, vedi "Ritorno al punto di partenza dopo Record"), `record_stop`, `stop_all`, `panic`, `rewind`, `seek` (`position` s, solo da fermo), `seek_beat` (`beat`), `undo`, `redo`, `toggle_loop` | su azione | + ack busta con gli stessi `code` delle route HTTP equivalenti |
| s->c | `daw_state_update` | stato completo come `GET /api/daw/state` `data`: `is_recording, is_playing, timeline_position (s), bpm, metronome_enabled, beats_per_measure, beat_unit, beat_groups, bar_beats, drums_meter, armed, muted, solo, any_solo, has_data, track_counts, track_durations, max_duration, loop_enabled, loop_start, loop_end, can_undo, can_redo, undo_label, redo_label (nome dell'ultima azione annullabile/ripristinabile, o null), track_names, track_colors, track_active (6.9), clips` (mappe con chiavi `"0".."15"`) + **`revision`** | a ogni cambio di stato DAW, mai periodico | + `revision` |
| s->c | `daw_tick` | `{t, is_playing, is_recording, bpm, beats_per_measure, beat_unit, beat_groups, bar_beats[, track_counts, track_durations, max_duration][, rec]}`; `rec` = note registrate da mostrare `[[traccia, beat, nota, velocity (0 = rilascio)]...]` (solo note, max 256 per tick) | 4 Hz in Play e Record (costante del tick in `daw_recorder.py`): i client stimano la posizione tra i tick (`state.clockNow`); contatori al massimo ogni 0.25 s | S (prima 10/20 Hz; `rec` nuovo) |
| s->c | `record_activity` | — | rimosso (2026-11-24): nessun client lo ascoltava | S |
| s->c | `midi_event_new` | — | rimosso (2026-11-24): nessun client lo ascoltava; le note in arrivo durante il Record viaggiano nel campo `rec` di `daw_tick` | S |
| s->c | `midi_playback_beat` | — | rimosso (2026-11-24): nessun client lo ascoltava (10 Hz in Play) | S |

### 9.2 Nuovi

| Evento (s->c) | Payload | Quando / frequenza | Owner |
| --- | --- | --- | --- |
| `ports_status` | `{inputs: [...], outputs: [...], devices: [{alias, status: {input, output}}], internal: <stato>}` (forme di 8.2) | solo quando cambia (polling 2 s lato server) | routing |
| `parts_update` | `{parts: [parte 3.1...], runtime: [...], conflicts: [...]}` con solo le parti cambiate | coalescato: max 10 Hz, ultimo valore vince (gli slider non producono un evento per messaggio) | routing |
| `input_activity` | `{parts: [part_id...]}` parti che hanno ricevuto input nell'ultimo intervallo | max 10 Hz, solo se c'e' attivita' (Record o no) | routing |
| `keys_played` | `{notes: [[tasto fisico, velocity (0 = lasciato), [part_id che lo ricevono]], ...]}` | max 25 Hz, solo alle pagine iscritte con `keys_sub {on: true}` (rinnovo ogni 2 s, scade dopo 3; `{on: false}` toglie). Senza iscritti il router non raccoglie nulla | estensione tastiera |
| `guitar_notes` | `{notes: [[part_id, nota, velocity, ms]...]}` note partite davvero verso una chitarra (SoundFont GM 24-31 o Classica), dopo strum e corde reali (nota gia' piegata nell'estensione); velocity 0 = ferma; `ms` dal primo evento del gruppo; nota -1 = corde della parte ferme (rilascio, cambio di parte), parte -1 = tutte (stop, panic) | max 25 Hz, solo se c'e' attivita' | routing |
| `midi_error` | `{alias, direction, status: "offline", message, at}` | a ogni transizione verso `offline` | routing |
| `soundfont_status` | stato 4.6 | a ogni transizione | persistence |
| `drum_kit` | `{kit, kits}` come GET `/api/drumkit` | quando cambia la batteria del canale 10 (route, richiamo, apertura, kit sparito al ricaricamento del banco) | persistence |
| `scene_state` | `{scene_id, name, dirty}` | quando un campo cambia | persistence |
| `project_state` | `{id, name, dirty, file_stat}` | quando un campo cambia | persistence |
| `sound_applied` | `{}` | dopo un richiamo scena o l'apertura di un progetto: i fader master e l'EQ delle pagine si rileggono | persistence |
| `mug73_changed` | `{reason: "sound"}` · `{reason: "volume", vol: 0..10}` · `{reason: "params", origin}` | suono o CC7 di una parte che suona con Mug-73 cambiati (nel flush di `parts_update`), oppure manopole girate in un pannello (max ~3 Hz, `origin` = id del pannello). Lo ascolta il pannello di Mug-73 | audio (Mug-73) |
| `epiano_presets` | `{presets, preset}` come GET `/api/epiano` | a ogni salvataggio o cancellazione di un preset del piano elettrico | persistence |
| `solina_presets` | `{presets, preset}` come GET `/api/solina` | a ogni salvataggio o cancellazione di un preset della Solina | persistence |
| `mellotron_presets` | `{presets, preset}` come GET `/api/mellotron` | a ogni salvataggio o cancellazione di un preset del Mellotron | persistence |
| `matdrum_changed` | `{values, origin}` (sottoalbero cambiato) | a ogni cambio di stato della Matdrum | persistence |
| `matdrum_presets` | `{presets, preset}` come GET `/api/matdrum` | a ogni salvataggio o cancellazione di un preset della Matdrum | persistence |
| `amsynth_presets` | `{presets, preset}` come GET `/api/amsynth` | a ogni salvataggio o cancellazione di un preset dell'Amsynth | persistence |
| `cguitar_presets` | `{presets, preset}` come GET `/api/cguitar` | a ogni salvataggio o cancellazione di un preset della Classica | persistence |
| `audio_export` | lo stesso oggetto `export` di GET `/api/audio_export` | avvio, circa una volta al secondo durante la registrazione, esito | audio |

Controlli girati sulla tastiera (CC 7, 10, 71-75; per le parti esterne anche Bank Select + Program Change) aggiornano le parti che ricevono da quell'ingresso e canale, raccolti a 10 Hz: `parts_update` come per gli slider, parte salvata. Il Program Change di una parte interna non cambia il suono mostrato (il banco dipende dallo stile di Bank Select di FluidSynth). Una PATCH che cambia il suono di una parte interna senza `cc` riporta i controlli del suono (CC 71-75) a 64; volume e pan restano.

Regole: nessun evento nuovo periodico in assenza di cambiamenti; il client NON DEVE chiamare `full_note_map`/`full_density_map` a ogni tick (solo dopo `daw_state_update` con `revision` cambiata, con debounce come `scheduleDensityRefresh` oggi, 150 ms).

---

## 10. Avvio e MIDI (ex modalita' `legacy` / `managed`)

Owner: `ui-routing` (`startfluid.sh`, `app.py`, `midi_router.py`).

La modalita' `legacy` (tastiera collegata a FluidSynth dal collegamento ALSA diretto, `midi.autoconnect=1` e `aconnect` allo startup) e' stata **rimossa**: resta solo il comportamento che prima si chiamava `managed`.

- `startfluid.sh` avvia FluidSynth con `midi.autoconnect=0` e non esegue nessun `aconnect`. Le chiavi `midi_mode` e `midi_device` di `last_state.json`, se presenti, vengono ignorate (`/get_state` non restituisce piu' `midi_mode`).
- Il monitor live e' sempre del router, per parte (`monitor`); `part_runtime.monitor_effective` = monitor acceso con ingresso e destinazione disponibili.
- All'avvio il router controlla con `aconnect -l` (sola lettura) che non esista un collegamento ALSA diretto tastiera -> FluidSynth rimasto da fuori (per esempio fatto a mano): se c'e', lo segnala in `/api/system/status` (`warnings: [{code: "MONITOR_HANDLED_BY_ALSA"}]`) senza rimuoverlo. Rimosse: `GET /api/midi_devices`, `PUT /api/system/mode`, la scelta "Modalita'" e quella della tastiera ALSA nelle Impostazioni.
- Il vecchio rollback a `legacy` non esiste piu': per tornare indietro serve il commit precedente a questa rimozione.

## 11. Fasi: ordine, ownership, interfacce; anomalie e test

### 11.1 Ordine e regola dei file condivisi

```text
ui-contracts
  |-- ui-shell (solo frontend) ......................\
  |-- ui-routing (backend) -> ui-persistence (backend) -> ui-live (solo frontend)
                                                     -> ui-studio (backend editing + frontend) -> ui-editor
      ui-shell -> ui-offline-settings (solo frontend/template/asset)
  ui-live + ui-editor + ui-offline-settings -> ui-acceptance
```

- **Backend seriale**: `app.py`, `daw_recorder.py`, `startfluid.sh` sono modificati SOLO, e in quest'ordine, da `ui-routing` -> `ui-persistence` -> `ui-studio` -> (`ui-editor`, solo correzioni alle route di editing di `ui-studio`, quando nessun'altra fase backend e' attiva). `ui-shell`, `ui-live`, `ui-offline-settings` NON DEVONO modificare file Python ne' `startfluid.sh`: se scoprono una mancanza backend, la scrivono nell'handoff e il coordinatore la assegna alla fase backend successiva o a un intervento dedicato.
- Codice backend nuovo in moduli nuovi (`midi_router.py`, `api_common.py`, `project_store.py`) con funzioni pure testabili senza importare `app.py`; in `app.py` solo route sottili e cablaggio. Niente blueprint obbligatori (le route restano in `app.py`, raggruppate in sezioni commentate per fase) perche' i test esistenti sostituiscono globali di `app.py` (`send_fluid`, `PRESETS_DIR`, `MIDI_DIR`, `STATE_FILE`, `sf_id`: `tests/helpers.py:redirect_app_paths`) e devono continuare a funzionare. Ogni nuova globale di percorso (`PROJECTS_DIR`, `DEVICES_FILE`, `LIBRARY_FILE`) DEVE essere aggiunta a `redirect_app_paths` dalla fase che la introduce; l'avvio del router DEVE essere neutralizzabile in `helpers.import_app` (niente rtmidi nei test).
- **Frontend per file**: ogni fase possiede file propri (tabella 11.2). La pagina resta una (`index.html`) con include Jinja di `templates/partials/*.html`; CSS per vista in `static/css/<vista>.css` caricati da `index.html` (deviazione D11 rispetto a un unico `style.css` a sezioni).
- Nessuna fase modifica `app.old.py`, `app.old2.py`, `indexold.html`, `loop.html`.

### 11.2 Ownership e interfacce per fase

**`ui-shell`** (solo frontend)
- Possiede: `templates/index.html` (struttura shell, `<head>`, navigazione Suona | Studio, Libreria e Impostazioni secondari, barra globale con connessione/trasporto/modificato/PANIC, punti di include), `templates/partials/` (crea `live.html`, `studio.html`, `editor.html`, `settings.html` vuoti/placeholder e sposta il markup DAW attuale in `studio_legacy.html`), `static/js/api.js`, `state.js`, `shell.js`, `units.js`, `part_panel.js` (pannello sonoro unico, estratto da `#panel-mixer`: schede Mix/Suono), `library.js` (finestra Libreria con sezioni registrabili), `static/js/legacy_daw.js` (JS inline attuale spostato **senza cambi di comportamento**, adattato solo per usare il socket/stato unici), `static/css/style.css` (token/base) e `static/css/{live,studio,editor,settings}.css` vuoti.
- Consuma: sez. 1.3, 2, 6.8, 9 (con le route esistenti: il backend nuovo puo' non esserci ancora; `api.js` gestisce entrambe le buste).
- Interfaccia esposta (globale `window.MatSynth`, unica):
  - `api.request(method, url, body?, {timeout?}) -> Promise<{ok, http, body, error, warnings, unknown_outcome}>`: non rigetta mai per errori HTTP; timeout/rete -> `ok: false`, `error.code` client `CLIENT_TIMEOUT`/`NETWORK_ERROR`, `unknown_outcome: true` (2.6).
  - `api.emit(event, payload, {timeout?})` (stessa forma, ack 3 s); `api.on(event, fn) -> unsubscribe`; un solo `io()`.
  - `state.get(domain)`, `state.subscribe(domain, fn) -> unsubscribe`, domini `connection`, `transport`, `daw`, `parts`, `scene`, `project`, `soundfont`, `ports`, `selection`, `prefs`, `clock`; `transport` notifica solo i cambi veri (flag, tempo, posizione da snapshot), la posizione che avanza in Play/Rec e' `clock`: `state.clockNow()` (secondi, stimata tra i tick, mai all'indietro salvo salti) e `state.onFrame(fn) -> unsubscribe` (un solo ciclo di fotogrammi per pagina, acceso solo col trasporto in moto); `state.setSelection(sel)` (forma 6.8); `prefs` in `localStorage` `matsynth.prefs.v1` con try/catch.
  - `shell.showView('live'|'studio'|'editor')`, `shell.openPanel('library'|'settings', section?)`: nessun comando musicale inviato.
  - `partPanel.mount(container, {partId}) -> {setPart(id), destroy()}`.
  - `library.registerSection(id, {title, render(container), onShow?})`.
  - `units.SNAP_OPTIONS`, `units.beatsToBBT(b, bpm_misura)`, `units.beatsToSeconds(b, bpm)`, `units.secondsToBeats(s, bpm)`.
  - `i18n.t(chiave, {nome: valore}?)`, `i18n.tn(chiave, n, params?)` (chiavi `x.one`/`x.other`), `i18n.lang()`, `i18n.locale()` (`it-IT`/`en-US`, per `toLocaleString`): testi in `static/lang/it.json` e `en.json` (stesse chiavi e stessi segnaposto `{nome}`, provato da `tests/js/i18n.test.js` e `tests/test_ui_lang.py`). Caricato per primo, dopo `/lang.js`; nel codice ogni file lo usa come `tx(...)`. Nessun testo dell'interfaccia sta fuori da quei file.
- NON tocca: file Python, `startfluid.sh`, `settings.html`, `presets.html`.
- Corregge: A9 (ID duplicato `midi-file-input`), A12 (etichette snap).

**`ui-routing`** (backend)
- Possiede: nuovo `midi_router.py` (registro porte, normalizzazione nomi, alias/registro `midi_devices.json`, lettori input, risoluzione destinazioni, invio serializzato, tracciamento note, cleanup, PANIC, monitor, polling porte), nuovo `api_common.py` (`ok(**payload)`, `err(code, message, http, details=None)`, mappa codice -> HTTP di 2.3, helper ack), in `daw_recorder.py`: `_init_midi_ports`, `start_recording`/`stop_recording` (precondizioni, chiusura note/sustain), `_record_loop`, `_collect_playback_events`/`_playback_loop` (mute/solo immediati), `_click_source`, `_send_all_notes_off`, `panic`, `stop_*`; in `app.py`: `restore_settings`/`startup_init_once` (parti + modalita'), `save_part`, `select_prog`, `set_effect`, `control`, `reset_channel`, `daw_preview_note`, route record/play/stop/panic/seek/mute/solo, `handle_cc_update`, `handle_effect_update`, `handle_transport_cmd`, route nuove `/api/system/*`, `/api/midi/*`, `/api/parts*`; `startfluid.sh` (sez. 10); `tests/helpers.py` (estensioni porte finte).
- Consuma: sez. 2, 3, 9, 10.
- **DAW autonomo**: `MultiTrackDAW(bpm, socketio)` senza argomento router DEVE continuare a funzionare come oggi, creando un router di default **solo in memoria** (registro bootstrap in RAM dalle porte enumerate con le quattro funzioni mido che `tests/helpers.make_daw` intercetta, parti di default 3.2, nessuna scrittura su disco). `app.py` passa invece il router configurato (registro `midi_devices.json`, parti da `last_state.json`). Cosi' i test "invariati" di 11.4 che istanziano il DAW direttamente restano validi.
- Espone a `ui-persistence`: `midi_router` API Python `get_parts()`, `apply_part(part) -> report`, `release_part_notes(part_id)`, `port_status(alias, direction)`, `send_internal(msg)`, `send_track(track_id, msg)`; `app.save_part(part)`.
- NON tocca: import/export, undo, clip, preset/scene/progetti, frontend.
- Corregge: A3, A4, A5, A6, A10a, A23, A25.

**`ui-persistence`** (backend)
- Possiede: nuovo `project_store.py` (schemi scena/progetto, validatore, `migrate_legacy_preset`, `scene_to_legacy_preset`, `atomic_write_json`, `fluid_bank_to_smf`/`smf_to_fluid_bank`, `project_state`/`scene_state`/`mark_dirty`, `library.json`, stato SoundFont); in `daw_recorder.py`: `revision`, `_edit_lock`, hook `on_content_change`, `_push_undo`/`_restore_snapshot` (revisione), funzione di accoppiamento unica (6.2) e suoi utenti (`quantize_tracks`, `get_track_activity`, `_build_intervals_full`), `import_midi`, `export_midi`, `edit_event`/`delete_event`/`edit_note_pair`/`delete_note_pair`/`add_note`/`transpose_notes` (solo `expected_revision`, validazione prima dell'undo), `rename_track`/`set_track_color` (undo), `set_bpm`/`set_time_signature` (emit), serializzazione/caricamento dello stato DAW; in `app.py`: route preset legacy, `api_capture_current_config`, `load_sf2`, `daw_midi_*`, route scene/progetti/SoundFont nuove, `revision` nelle route DAW elencate in 8.1 con fase "persistence".
- Consuma: sez. 2, 3 (via API Python di `ui-routing`), 4, 5, 6.1-6.3, 6.5-6.7, 7, 9.
- Espone a `ui-studio`: `daw.revision`, `daw._edit_lock`, helper `check_revision(expected)` -> errore 409, funzione di accoppiamento e `_get_note_pair_indices_in_range`, `project_store.mark_dirty`.
- NON tocca: operazioni clip/appunti/duplica/cut (di `ui-studio`), router, frontend.
- Corregge: A1, A2 (backend), A7, A10b, A13, A14, A20, A21, A22, A26, A29.

**`ui-live`** (solo frontend)
- Possiede: `templates/partials/live.html`, `static/js/live.js`, `static/js/library_scenes.js` (sezioni Scene e SoundFont della Libreria), `static/css/live.css`; e' l'**unica** fase che estende `static/js/part_panel.js` dopo `ui-shell` (scheda Routing, campi suono esterno, `controls` dichiarati, avvisi conflitti/legacy).
- Consuma: 2, 3, 4, 8.2 (parti, porte, scene, SoundFont), 9.2.
- NON tocca: file Python, `legacy_daw.js`, `studio*.js`, `midi_editor.js`.
- Corregge: A2 (nessun reload: richiamo dalla shell), A11 (preferiti, reset canale con conferma, uscita MIDI selezionabile nell'UI).

**`ui-studio`** (backend editing + frontend)
- Possiede: in `daw_recorder.py`: `copy_selection`, `paste_at`, nuove `cut`, `create_clip`, `duplicate_clip`, `clear_range`, `duplicate_track`, `move_clip`, `resize_clip`, `split_clip`, `merge_clips`, `delete_clip`, `transpose_clip`, `_finalize_recording_clips` (take separato), `get_clips`, `event_clips` (ID clip per evento, D3), `next_clip_id` monotono, `edit_notes_batch`/`delete_notes_batch`; in `app.py`: route clip, copy/paste/cut, duplicate, clear/clear_range, nuove `notes/batch`; frontend `templates/partials/studio.html`, `static/js/studio.js`, `static/js/library_projects.js` (sezioni Progetti e MIDI), `static/css/studio.css`; rimuove da `legacy_daw.js` le parti timeline/tracce/trasporto sostituite.
- Consuma: 2, 5.6 (operazioni progetto), 6, 7 (import/export UI), 8, 9; monta `part_panel.js` senza modificarlo.
- NON tocca: router, `project_store.py` (salvo chiamare la sua API), `part_panel.js`, `live.js`.
- Corregge: A8, A11 (punti A/B diretti, Taglia), A15, A16, A17, A18, A19, A24, A27, A28.

**`ui-editor`** (frontend; backend solo correzioni coordinate)
- Possiede: `templates/partials/editor.html`, `static/js/midi_editor.js`, `static/css/editor.css`; rimuove da `legacy_daw.js` piano roll ed event viewer (rinviato a `ui-acceptance`, D34).
- Consuma: 1.2-1.3, 2, 6 (coppie, revisione, selezione note, batch, cut/paste), 8.1-8.2, 9.
- NON tocca: `studio.js` salvo il punto di apertura/ritorno concordato, router, `project_store.py`.

**`ui-offline-settings`** (solo frontend/template/asset)
- Possiede: `static/vendor/` (client Socket.IO, Bootstrap, icone indispensabili, con licenze), i link di asset nel `<head>` di `index.html`/`settings.html`/`presets.html` (solo quelli), la prima riga di `static/css/style.css` (font remoto), `templates/settings.html` e `templates/presets.html` (diventano pagine che aprono il pannello della shell), `templates/partials/settings.html`, `static/js/settings.js`, `static/css/settings.css`.
- Consuma: 2, 3.4-3.5 (associazione dispositivi), 8.2 sistema/porte/dispositivi, 10 (UI della modalita' con stato effettivo/configurato e riavvio esplicito).
- NON tocca: file Python (le route `/settings`, `/presets` restano), `startfluid.sh`.

### 11.3 Anomalie: dove si correggono

| # | Anomalia (baseline `docs/handoff/ui-baseline.md` 1-11, poi nuove trovate in questa fase) | Fase | Test che cambia |
| --- | --- | --- | --- |
| A1 | Import SMF: LSB perso, ultimo PC vince, PC nel tempo persi | ui-persistence | `test_DESIRED_import_keeps_bank_msb1_lsb2_program7` e `test_DESIRED_program_change_at_nonzero_beat_is_kept_at_that_beat` -> normali; `test_import_bank_lsb_is_dropped_and_last_program_change_wins` rimosso/invertito; `test_midi_upload_applies_bank_msb_only_to_synth` -> `select 0 1 1 7` |
| A2 | Preset: pan ignorato, canali non persistiti, SF non caricato, reload pagina | ui-persistence (backend), ui-live (no reload) | `test_DESIRED_apply_pan_sends_cc10` -> normale; `test_apply_pan_is_ignored_today` rimosso; `test_apply_persists_globals_but_not_channels_in_state_file` aggiornato (canali persistiti) |
| A3 | Record/Play fittizi senza porte | ui-routing | `test_DESIRED_record_without_input_port_is_refused` -> normale; `test_record_without_input_port_sets_is_recording_but_records_nothing` e `test_playback_without_output_port_exits_leaving_is_playing_true` sostituiti dai test di rifiuto |
| A4 | Porta ambigua: vince la prima | ui-routing | `test_input_selection_ambiguous_takes_first_no_error` -> stato `ambiguous`, nessuna apertura |
| A5 | Nessun invio live in Record (monitor ALSA) | ui-routing | Risolta: il monitor e' del router. `test_record_monitor_goes_through_router` e i test monitor ON/OFF |
| A6 | PANIC solo CC123 | ui-routing | `test_panic_sends_cc123_on_all_16_channels` aggiornato (filtrare `type == 'control_change'`: con note-off espliciti `m.control` non esiste) |
| A7 | Import senza clip | ui-persistence | `test_import_does_not_create_clips` -> un clip per traccia importata |
| A8 | "Cut Clip at Playhead" usa `dawState.current_beat` mai valorizzato | ui-studio | test browser/JS (beat = `timeline_position * bpm / 60`) |
| A9 | ID DOM duplicato `midi-file-input` | ui-shell | verifica statica (nessun ID duplicato nella pagina composta) |
| A10a | `/set_effect` senza whitelist | ui-routing | nuovo test 400 |
| A10b | `api_presets_rename` sovrascrive | ui-persistence | nuovo test `409 NAME_EXISTS`; `test_rename_and_delete` resta |
| A11 | Funzioni senza UI (preferiti, reset canale, uscita MIDI, A/B diretti, Taglia) | ui-persistence (backend preferiti), ui-live, ui-studio | checklist browser |
| A12 | Etichette snap ambigue (`#daw-snap-grid`, `#pr-snap-grid`) | ui-shell | verifica statica/JS di `units.SNAP_OPTIONS` |
| A13 | Import Aggiungi non annullabile; Sostituisci via `clear_all_tracks` | ui-persistence | nuovo test: un undo annulla l'intero import |
| A14 | Rinomina/colore fuori cronologia ma ripristinati dagli snapshot | ui-persistence | nuovo test |
| A15 | `copy_selection` non rispetta le coppie | ui-studio | nuovo test taglia/incolla a cavallo del confine |
| A16 | `clear_range` elimina clip parzialmente sovrapposti | ui-studio | nuovo test |
| A17 | `duplicate_track` senza clip, sostituzione silenziosa | ui-studio | nuovo test |
| A18 | Clip sovrapposti (overdub, move, paste): ownership ambigua | ui-studio | nuovi test ownership per ID (D3): move/delete di un clip sovrapposto non tocca l'altro |
| A19 | `next_clip_id` ripristinato dall'undo (ID riusabili) | ui-studio | nuovo test |
| A20 | `set_bpm`/`set_time_signature` senza `daw_state_update` | ui-persistence | nuovo test con socket finto |
| A21 | `_push_undo` prima della validazione (`edit_event`, `edit_note_pair`) | ui-persistence | nuovo test |
| A22 | Import applica `select` a FluidSynth per tutti i canali, anche esterni | ui-persistence | nuovo test con parte esterna |
| A23 | Record durante Play avvia un secondo thread di playback (evidenza statica) | ui-routing | nuovo test `409 TRANSPORT_ACTIVE` |
| A24 | Il client riporta la posizione all'inizio del Record dopo lo stop (`index.html` handler `daw_state_update`, `recordStartPosition`). **Decisione utente (D6): il comportamento resta** (serve a registrare piu' strumenti sullo stesso intervallo), ma passa al backend come opzione `return_to_start` (default on) valida solo dopo Stop di Record | ui-studio | test unittest su `stop_recording` (ritorno solo dopo Record, non dopo Play; opzione off; BPM cambiato) + test browser. Nel frattempo `legacy_daw.js` (ui-shell) conserva il comportamento attuale |
| A25 | Mute/solo in playback agiscono solo al giro successivo (evidenza statica) | ui-routing | nuovo test |
| A26 | Accoppiamento note diverso tra funzioni (FIFO vs sovrascrittura) | ui-persistence | nuovo test con note sovrapposte della stessa altezza |
| A27 | `paste` con appunti vuoti risponde `ok` con `pasted: 0` (falso successo) | ui-studio | nuovo test `409 EMPTY_CLIPBOARD` |
| A28 | `edit_notes_batch` salta in silenzio voci invalide; nessuna route batch | ui-studio | nuovo test `422` |
| A29 | Nessun lock nel DAW (controllo + mutazione non atomici) | ui-persistence | test di concorrenza leggero (due thread, una revisione attesa) |

### 11.4 Destino dei 40 test di `tests/test_baseline_smoke.py`

Restano **invariati** (devono continuare a passare dopo ogni fase): `test_instantiate_without_ports`, `test_input_not_found_leaves_none` (semantica: input `unbound`/assente), `test_record_note_pair_creates_events_and_clip`, `test_record_filters_unarmed_channels_and_non_channel_messages`, `test_record_does_not_thru_to_output` (legacy), `test_record_requires_armed_track`, `test_add_note_undo_redo`, `test_mute_excludes_track_from_playback`, `test_workload_fixture_shape`, `test_workload_import_export_import_is_stable`, `test_export_structure`, `test_import_refused_while_playing_or_recording`, `test_sustain_and_pitchbend_survive_round_trip`, `test_export_writes_bank_msb1_lsb2_program7_from_channel_programs`, `test_list_sorted_by_name_case_insensitive`, `test_load_returns_file_content`, `test_load_missing_is_404`, `test_apply_decay_cc75_bank_program_and_globals`, `test_apply_does_not_load_soundfont`, `test_apply_minimal_uses_defaults_and_no_channel_commands`, `test_apply_missing_preset_is_400`, `test_save_produces_legacy_shape_and_dedupes_name`, `test_rename_and_delete`.

"Invariati" = stesse asserzioni. Il **setup** PUO' cambiare solo in `tests/helpers.py` (es. nomi delle porte finte resi realistici, `"FLUID Synth (1234):Synth input port (1234:0) 128:0"`; oggi `FakeMidiOutput` si chiama `"FLUID Synth Fake"`, compatibile con la regola "inizia con"), mai nel corpo dei test.

Cambiano (la fase indicata aggiorna il test nello stesso intervento e lo scrive nell'handoff):

| Test | Fase | Nuova aspettativa |
| --- | --- | --- |
| `test_ports_opened_through_real_selection_logic` | ui-routing | apertura tramite registro/bootstrap |
| `test_input_selection_keyword_priority_and_midi_through` | ui-routing | diventa test del bootstrap (priorita' usata solo per creare `keyboard-main`) |
| `test_input_selection_ambiguous_takes_first_no_error` | ui-routing | A4 |
| `test_output_selection_fluid_or_128_0` | ui-routing | interno = `client` che inizia con `"FLUID Synth"`, niente `128:0` |
| `test_record_without_input_port_sets_is_recording_but_records_nothing` | ui-routing | rimosso (A3) |
| `test_DESIRED_record_without_input_port_is_refused` | ui-routing | togliere `expectedFailure` |
| `test_playback_sends_note_pair_on_track_channel_then_all_notes_off` | ui-routing | resta la coppia note-on/off; l'asserzione sui CC123 si adatta al nuovo cleanup |
| `test_panic_sends_cc123_on_all_16_channels` | ui-routing | A6 |
| `test_playback_without_output_port_exits_leaving_is_playing_true` | ui-routing | rimosso (A3) |
| `test_import_does_not_create_clips` | ui-persistence | A7 |
| `test_import_bank_lsb_is_dropped_and_last_program_change_wins` | ui-persistence | rimosso (A1) |
| `test_DESIRED_import_keeps_bank_msb1_lsb2_program7` | ui-persistence | togliere `expectedFailure` |
| `test_DESIRED_program_change_at_nonzero_beat_is_kept_at_that_beat` | ui-persistence | togliere `expectedFailure` |
| `test_apply_pan_is_ignored_today` | ui-persistence | rimosso (A2) |
| `test_DESIRED_apply_pan_sends_cc10` | ui-persistence | togliere `expectedFailure` |
| `test_apply_persists_globals_but_not_channels_in_state_file` | ui-persistence | i canali applicati sono persistiti |
| `test_midi_upload_applies_bank_msb_only_to_synth` | ui-persistence | `select 0 1 1 7` |

`tests/test_contract_examples.py` (questa fase) DEVE continuare a passare; se `ui-persistence` porta il validatore in `project_store.py`, il test DEVE importare quello reale e conservare tutti i casi.

---

## 12. Criteri di accettazione per fase

Comando di test unico (brief): `python -m unittest discover -s tests -p "test_*.py" -v`, 0 fallimenti; i test non richiedono rtmidi, hardware o rete (porte `FakeMidiInput`/`FakeMidiOutput` con `mido.Message` reali, `send_fluid` registrato). Ogni fase compila la colonna Verifica di `docs/regression-checklist.md` per le righe che tocca e scrive `docs/handoff/<fase>.md`. "Verificato" solo per cio' che e' stato eseguito; il resto e' "da verificare su hardware/browser".

**ui-shell**
- [ ] Pagina composta senza errori JS (`node --check` su ogni `static/js/*.js`; nessun ID duplicato nel markup composto, A9).
- [ ] Un solo `io()` nel codice; `api.request`/`api.emit` gestiscono busta nuova, busta legacy, array/testo legacy, timeout = `unknown_outcome` (test JS o test Python che estrae ed esegue con Node).
- [ ] Tutte le funzioni della checklist sez. 1 raggiungibili come prima (nessuna rimossa); cambio vista non invia richieste musicali (verifica statica: `shell.showView` non chiama `api`).
- [ ] `units.SNAP_OPTIONS` = tabella 1.3; le select snap la usano (A12).
- Da verificare in browser: 20 cambi Suona/Studio/editor con un solo socket e nessun listener/timer duplicato; viewport di piano sez. 10.

**ui-routing**
- [ ] Traccia logica 0 -> una sola coppia note-on/off su FluidSynth canale 0; traccia 1 instradata a esterno canale 4 -> solo output esterno canale 4 (playback, preview, monitor).
- [ ] Monitor esterno OFF: eventi registrati, zero reinvii; ON: un solo invio per evento.
- [ ] Porta mancante/ambigua: stato corretto, nessun fallback, Record rifiutato prima di `is_recording` (`test_DESIRED_record_without_input_port_is_refused` normale), Play senza destinazioni rifiutato.
- [ ] Stop/loop/seek/PANIC/cambio routing/mute in playback con note tenute e sustain: dopo l'operazione ogni note-on inviato ha il suo note-off sulla stessa porta/canale e CC64=0 inviato (contabilita' su `FakeMidiOutput`).
- [ ] Click solo su destinazione interna canale 9 note 76/77, mai registrato, mai su esterni.
- [ ] `normalize_port_name` sui nomi d'esempio di 3.4; bootstrap `keyboard-main` (unico / ambiguo / assente).
- [ ] `startfluid.sh`: `bash -n`; FluidSynth parte con `midi.autoconnect=0` e senza `aconnect`.
- [ ] Busta 2.1 su route nuove e ack socket; `/set_effect` con whitelist (A10a).
- Da verificare su hardware: nomi porte reali sul Pi, FANTOM-08 in input e output, Local ON + monitor OFF / Local OFF + monitor ON senza note doppie, scollegamento/ricollegamento con note e sustain attivi, riavvio del servizio con la tastiera collegata, jitter.

**ui-persistence**
- [ ] Preset legacy: stessi bank/program, CC, globali, pan quando presente e decay CC75 (via route legacy e via migrazione v1: `scene_from_legacy_decay.json`); `test_DESIRED_apply_pan_sends_cc10` normale.
- [ ] Bank MSB 1, LSB 2, PC 7: export/import mantiene i valori (parte esterna esatta; `channel_programs` = 130/7); PC a beat 4 resta a beat 4 (due test DESIRED normali).
- [ ] Progetto round-trip: eventi (beat esatti), clip/ID, `next_clip_id`, nomi/colori, mute/solo, parti/routing, snapshot suono, BPM/metro/loop equivalenti; all'apertura trasporto fermo, arm off, `revision` cambiata, undo vuoto.
- [ ] File invalido / versione futura / errore disco simulato (eccezione in `os.replace` o `ENOSPC` simulato): sessione precedente intatta, errore esplicito con codice 2.3, nessun file parziale sostituisce il precedente, temporaneo rimosso.
- [ ] Richiesta indicizzata con revisione obsoleta: `409 REVISION_CONFLICT`, nessuna modifica.
- [ ] `dirty`: impostato da ogni mutazione elencata in 5.6 e da modifiche di parte; azzerato solo da salva/apri/nuovo; `409 UNSAVED_CHANGES` su Nuovo/Apri senza `discard_changes`.
- [ ] Richiamo scena: `409 TRANSPORT_ACTIVE` con Play/Record attivi; SoundFont diverso/mancante -> 409 senza effetti; porte assenti -> 409 o parziale con consenso; fallimento a meta' -> `503 PARTIAL_APPLY`.
- [ ] Stato SoundFont `loaded` solo dopo verifica `fonts` (con `send_fluid` registrato).
- [ ] Workload 16x500: apertura/salvataggio di un progetto da 16000 eventi sotto `MAX_PROJECT_BYTES`; misura RSS su PC annotata come tale.
- Da verificare su hardware: tempi di caricamento SF2 reali, picco RAM su Pi in Apri, convenzione bank GS con FluidSynth reale (D5).

**ui-live**
- [ ] Cambio suono e richiamo scena senza reload/navigazione e senza riavvio servizio (test statico: nessun `location.href`/`reload` nel flusso; `fetch` verso `/api/scenes/<id>/recall`).
- [ ] Play/Record attivi: richiamo bloccato con spiegazione e Stop, cambio vista consentito.
- [ ] Salva / Scarta / Annulla su `UNSAVED_CHANGES`; Salva come con nome esistente chiede conferma (`overwrite_id`); nessun suffisso silenzioso.
- [ ] Parte esterna: campi MSB/LSB/PC, nome utente, solo i CC dichiarati; nessun nome FluidSynth mostrato per l'esterno; avvisi conflitti e `MONITOR_HANDLED_BY_ALSA`.
- Da verificare in browser/hardware: smartphone 360x800 e 390x844, target >= 44 px, nessun gesto nascosto.

**ui-studio**
- [ ] Taglia/incolla note a cavallo di un confine: coppie complete, beat/durata corretti, un solo undo; split/move/merge senza note-off orfani; clip sovrapposti: ogni operazione tocca solo gli eventi del proprio ID (D3).
- [ ] Nessun comando riferito all'"ultimo clip"; comandi disabilitati senza selezione (verifica statica: nessun uso di `getLastClip`).
- [ ] Duplica traccia: `include_config` e `confirm_overwrite` rispettati; variante legacy conservata.
- [ ] Stop di Play/Pausa senza rewind implicito; Stop di Record riporta la posizione al punto di inizio Record se `return_to_start` (default on), non se off (A24/D6, decisione utente); seek in Record non offerto.
- [ ] Progetti: Nuovo/Apri/Salva/Salva come/upload/download dalla Libreria con gestione di tutti gli errori 5.6.
- Da verificare in browser/hardware: tablet 768x1024 e 1024x768, registrazione e selezione clip con touch, prova musicale sez. 12 del piano (interno + esterno, overdub, click, mute/solo).

**ui-editor**
- [ ] Modifica batch, trascinamento, velocity: una richiesta `notes/batch` con `expected_revision` per gesto, un livello di undo.
- [ ] `409 REVISION_CONFLICT` -> selezione note invalidata e note map riletta, mai applicata a note diverse.
- [ ] Strumenti seleziona/disegna/cancella espliciti; zoom/scroll non creano note (test di logica dei gestori dove possibile).
- [ ] Eventi (CC, sustain, pitch bend, pressure, bank/program) visualizzati e modificabili per indice con revisione.
- Da verificare in browser: editing touch su tablet, nessuna azione solo hover/tasto destro/pressione lunga.

**ui-offline-settings**
- [ ] Nessun riferimento a CDN o Google Fonts nei template e nel CSS (grep); asset in `static/vendor/` con licenze.
- [ ] `/settings` e `/presets` aprono il pannello della shell; impostazione modalita' mostra effettiva/configurata e richiede riavvio esplicito.
- Da verificare: app aperta dall'hotspot con tutte le richieste esterne bloccate; viewport di piano.

**ui-acceptance**: checklist completa, prove hardware sez. 12 del piano (1-6), misura 16x500 su Pi con `tools/pi_baseline.sh` prima/dopo, documentazione utente/deployment/rollback.

---

## 13. Deviazioni e punti da confermare con l'utente

Ogni voce: scelta adottata in questo contratto (le fasi la implementano) e raccomandazione. Se l'utente decide diversamente, aggiornare questo documento prima della fase interessata.

| # | Punto | Scelta adottata / raccomandazione |
| --- | --- | --- |
| D1 | I preset legacy non contengono mai `pan` (`api_capture_current_config` non lo produce). Il piano chiede "default espliciti". | Nella migrazione v1 `pan` assente = **64 (centro)**: il richiamo di un vecchio preset con la nuova UI centra il pan (prima restava invariato). Warning `LEGACY_FIELD_DEFAULTED` visibile. Alternativa: "invariato" (richiede campi opzionali nelle parti: piu' complesso). **Confermato dall'utente.** |
| D2 | Canali non elencati in un preset legacy (es. `legacy_decay.json` ha solo 0, 3, 9). | Migrazione v1 = parte di default completa (piano: default espliciti); la route legacy `/api/presets/apply` continua a non toccarli. Il richiamo dalla nuova UI resetta quei canali al default. **Confermato dall'utente.** |
| D3 | Clip sovrapposti: il piano non li vieta, ma con ownership per intervallo producono spostamenti sbagliati. | **DECISIONE UTENTE (sostituisce la raccomandazione iniziale "invariante + fusione"): ID clip per evento.** Ogni evento porta l'ID del clip che lo possiede (0 = libero); i clip possono sovrapporsi. **Aggiornamento 2026-11-28:** un take registrato entro un clip esistente ENTRA in quel clip; solo gli eventi fuori da ogni clip formano un "Take N" (vedi 6.4). Vedi 5.2, 6.1, 6.3, 6.4. Costo: +1 intero per evento (fixture 16 x 500 coppie: ~16000 eventi, ordine di 100-200 KiB in piu'); ogni mutazione degli eventi DEVE preservare l'ID. |
| D4 | Ridimensionamento in riduzione: oggi "non distruttivo" ma le note fuori continuano a suonare senza clip. | Riduzione consentita solo fino all'ultimo evento posseduto (`409 CLIP_RESIZE_WOULD_EXCLUDE`). Per accorciare davvero: Taglia/Cancella intervallo, poi ridimensiona. Alternativa: riduzione distruttiva. **Confermato dall'utente.** |
| D5 | Bank interni in SMF: export di oggi `(bank>>7, bank&127)` (bank 128 -> MSB 1; bank 5 -> LSB 5), import solo MSB. | Convenzione GS di FluidSynth (`synth.midi-bank-select=gs`, default): MSB = bank, LSB 0; percussioni 128 su canale 10 -> MSB 0; bank >= 128 su altri canali non rappresentabile (warning). **Da verificare con FluidSynth reale** prima di chiudere `ui-persistence`. |
| D6 | `index.html` dopo lo stop del Record riporta la posizione all'inizio del take (`recordStartPosition`); il piano vieta il rewind implicito allo Stop. | **DECISIONE UTENTE (sostituisce la raccomandazione iniziale): il ritorno al punto di partenza dopo Record si MANTIENE**, per registrare altri strumenti sullo stesso intervallo. Solo dopo Stop di Record (mai dopo Play), opzione `return_to_start` attiva di default e disattivabile, implementata nel backend (vedi sez. 6, "Ritorno al punto di partenza dopo Record"). Deroga esplicita al "senza rewind implicito" del piano, limitata a questo caso. |
| D7 | Record con alcune tracce armate senza input: il piano chiede di fallire se *nessun* input e' utilizzabile. | Si rifiuta se **una qualsiasi** traccia armata non ha input utilizzabile (nessun take parziale silenzioso). **Confermato dall'utente** (implementato in `ui-routing`). |
| D8 | Record premuto durante Play. | `409 TRANSPORT_ACTIVE` (nessun punch-in nella prima versione); oggi avvia un secondo playback (A23). |
| D9 | Richiamo scena con SoundFont diverso. | Due passi lato client (carica SF con stato osservabile, poi richiama), non una transazione backend unica: piu' semplice, nessun lock lungo, esito di ciascun passo visibile. Tra i due passi i canali suonano col nuovo SF e i vecchi programmi. |
| D10 | Flag `legacy/managed`. | Superata: la modalita' `legacy` e' stata rimossa, resta solo il router (sez. 10). |
| D11 | Struttura CSS. | Un file per vista in `static/css/` invece di sezioni in un unico `style.css`, per permettere fasi frontend parallele senza conflitti. |
| D12 | Import MIDI sostitutivo con progetto aperto. | Il progetto viene staccato dal file (`id = null`, nome = file MIDI): Salva non sovrascrive per errore il progetto originale. |
| D13 | Compatibilita' con `index.html` attuale. | Campi nuovi assenti = comportamento legacy (`expected_revision`, `discard_changes`, `include_config`/`confirm_overwrite`) finche' la vecchia UI esiste; i client nuovi DEVONO inviarli. Comporta che la vecchia UI non riceve le nuove protezioni. |
| D14 | Rinomina/colore traccia diventano livelli di undo. | Coerente con "un gesto = un livello" e corregge A14; consuma livelli dei 10 disponibili. |
| D15 | PANIC "dove supportati". | Il supporto non e' rilevabile: si inviano sempre CC64=0, CC123, CC120 e note-off tracciati. Efficacia sugli strumenti esterni da verificare su hardware. |
| D16 | "Niente suffissi silenziosi" vs `api_presets_save` (suffisso `_2`, test `test_save_produces_legacy_shape_and_dedupes_name`). | La route legacy resta invariata finche' serve `presets.html`; la nuova UI usa solo `/api/scenes` (409 + conferma). |
| D17 | Orari e Pi senza RTC. | Orari solo informativi; il controllo "file cambiato" usa `st_mtime_ns` + dimensione. |
| D18 | Campi sconosciuti nei documenti v1. | Rifiutati (`VALIDATION_FAILED`): ogni aggiunta futura incrementa `schema_version`. I preset legacy invece li tollerano (restano nel file originale). |
| D19 | Ingresso "di default". | `input.device_alias: null` = nessun ingresso; il default migrato usa l'alias esplicito `keyboard-main` creato dal bootstrap. |
| D20 | Destinazione dei comandi sonori interni (console 9800 o porta MIDI interna). | Lasciata a `ui-routing` purche' sia una sola via per tipo di comando e documentata; esito sempre "inviato", non "confermato". |
| D21 | Misure RAM. | Fatte su PC 64 bit (5.7); le soglie (`MAX_PROJECT_BYTES`, `MAX_EVENTS_TOTAL`) vanno confermate con la misura sul Pi (`docs/pi-measurement.md`), non ancora eseguita. |
| D22 | Svuota traccia/tutto durante il Record (`ui-studio`, review M2). | 6.4 diceva "come oggi"; ora `409 RECORDING_ACTIVE` in Record (svuotare rompeva gli indici del take e l'ownership dei clip). In Play resta consentito. |
| D23 | Duplica traccia con `include_config: true` (`ui-studio`). | Copiati destinazione, suono, CC e monitor; l'ingresso della parte destinazione NON viene copiato (evita due parti sullo stesso ingresso); per destinazione interna il canale resta quello della parte destinazione. Da confermare con l'utente. |
| D24 | File fuori dall'ownership di `ui-live` (11.2) toccati da `ui-live`. | `shell.js`: vista predefinita = Suona (`DEFAULT_VIEW = 'live'`, `prefs.lastView`/hash restano prioritari), rimosso il segnaposto `initLive`, guardia delle scorciatoie legacy spostata in fase di bubble con `stopImmediatePropagation` (prima, in cattura, bloccava anche i tasti nei pannelli, nella barra globale e nella vista Suona: Esc, Invio nei dialoghi, frecce). `settings.js`: la scheda SoundFont delle Impostazioni e' sostituita da Libreria > SoundFont (un solo posto per caricare un SF, con il flusso a due passi D9); `openPanel('settings','soundfont')` rimanda li'. Nessun file Python toccato. |
| D25 | Categorie del browser suoni (piano: "ricerca/categorie"). | Il SoundFont non espone categorie: si usano le famiglie General MIDI (`program / 8`) e "Batterie" per bank >= 120. Sui SoundFont non GM sono solo indicative; la ricerca per nome/bank-program resta sempre disponibile. |
| D26 | Import SMF da client legacy senza `convert` (review `ui-persistence` M3): con `convert` assente = `false`, la vecchia UI non importava piu' file con piu' tempi o metro 6/8 e non aveva modo di convertire. | Come D13: `convert` assente = conversione automatica (primo tempo, 4/4, BPM in 30..300) con warning `IMPORT_CONVERTED` e `details.issues`; solo `convert: false` esplicito da' `422 IMPORT_NEEDS_CONVERSION`. I client nuovi DEVONO inviare `convert`. **Da confermare con l'utente.** |
| D27 | Documenti D3 senza eventi posseduti (review `ui-persistence` L4): un progetto con clip ma nessun evento con terzo elemento era indistinguibile da un pre-D3, e alla riapertura la migrazione assegnava ai clip gli eventi liberi nella loro cornice. | Chiave di radice facoltativa `event_clip_ids: true` (5.1), sempre scritta dal writer: disattiva la migrazione di 6.4. Eccezione esplicita a 5.1/D18 (chiavi extra rifiutate) senza incrementare `schema_version`: i file nuovi aperti da una versione precedente del codice danno `VALIDATION_FAILED` (nessuna versione rilasciata la precede). **Da confermare con l'utente.** |

| D28 | Editor note su tutta la traccia e note spostate fuori dalla cornice del clip (`ui-editor`). | Nuova route `GET track/<t>/notes` (lettura di una sola traccia, non l'intero stato DAW). Spostare/ridimensionare note possedute oltre i bordi del clip **allarga la cornice** nello stesso undo (6.4 vietava di uscire); oltre `MAX_BEAT` -> `422` `reason: max_beat`. Alternativa: rifiutare lo spostamento. **Da confermare con l'utente.** |
| D29 | `notes/batch` che cambia l'accoppiamento FIFO (es. nota spostata dopo un'altra uguale sovrapposta). | Rifiutata con `422 VALIDATION_FAILED` `reason: pairing` e nessuna modifica: l'editor rilegge e avvisa. Evita che dopo il sort note-on/note-off si riaccoppino diversamente (note "fuse" o più lunghe). |
| D30 | Limite eventi in `add_note` e `paste`. | `MAX_EVENTS_TOTAL` verificato anche qui (prima solo all'import/apertura): `422` `reason: max_events`. |
| D31 | Copia/Taglia di note scelte e modifica/eliminazione batch degli eventi. | Estese `copy`/`cut` con `pairs` (nessuna route nuova) e aggiunte `PUT/DELETE events/batch` (8.2). |
| D32 | Selezione note dell'editor (6.8). | Locale all'editor (non condivisa con Studio), riselezionata per contenuto (nota/inizio/clip) dopo ogni modifica propria; dopo modifiche altrui o `409` viene azzerata e la mappa riletta. Quantizza/Trasponi/Velocity agiscono sulla selezione con una sola `notes/batch`; Quantizza senza selezione = tutte le note visibili della traccia. |
| D33 | Editor durante il Record; incolla fuori da un clip. | Editor in sola lettura durante il Record (comandi disabilitati, il backend risponde comunque `409`). Le note incollate fuori da qualsiasi clip sono eventi liberi (`clip_id` 0, regola di `add_note`): note-on e note-off restano sempre nello stesso clip. |
| D34 | 11.2 prevede che `ui-editor` rimuova piano roll ed editor eventi da `legacy_daw.js`. | **Non rimossi**: la Vista classica resta disponibile (con il vecchio editor) finché `ui-acceptance` non decide; il nuovo editor ne copre le funzioni di editing. Toccati `studio.html`/`studio.js` solo per il punto di apertura (pulsanti "Editor note" e "Modifica note") e `index.html` per i due tag script. |
| D35 | 3 (monitor): mute/solo non influenzano il monitor; 11.2: `ui-live` non tocca Python. | **Decisione dell'utente (redesign Suona, 2026-11-23)**: un solo mute per parte, lo stesso di Studio (`/api/daw/track/<t>/mute`, `/solo`), vale anche per il monitor live. `midi_router.set_live_gate` riceve il gate `_audible` della DAW, letto sotto il lock della porta in `send_track` (nessun controllo di configurazione nel callback); al mute `release_live_tracks` spegne le note live tenute. La registrazione non e' filtrata. In modalita' `legacy` (monitor = collegamento ALSA diretto) il mute non puo' agire sul monitor. Commit backend separato; test `test_d35_*` in `tests/test_routing.py`. |
| D36 | 6.4/8.2: `POST /api/daw/clip/move` sposta solo sulla stessa traccia. | **Decisione dell'utente (redesign Studio, 2026-11-23)**: campo facoltativo `target_channel` (0-15). Se diverso da `channel`, clip ed eventi posseduti passano alla traccia di arrivo in un solo passo (un undo), con il nibble di canale riscritto e lo stesso ID clip (unico nel progetto). Gli eventi liberi e gli altri clip della traccia di partenza restano. Test `test_d36_*`. |
| D37 | D34: la vista classica (piano roll ed editor eventi legacy) resta finché `ui-acceptance` non decide. | **Decisione dell'utente (2026-11-23): rimossa** (`legacy_daw.js`, `studio_legacy.html`, `legacy_modals.html`, modalità `legacy` di `part_panel.mount`, guardia delle scorciatoie legacy della shell). Funzioni che c'erano solo lì: menu File e Gestione MIDI → Libreria › Brani MIDI (`library_midi.js`: Nuovo, Salva, Salva come, Importa, Apri, Scarica, Elimina; Ctrl+S in Studio); Quantizza → pannello in Studio (stessa route `/api/daw/quantize`). `POST /api/daw/midi/save` accetta `overwrite: true` (Salva del brano aperto riscrive lo stesso file; senza flag resta il suffisso `_2`). Piano roll ed eventi → Editor note. |
| D38 | 6 / 8.2: Record parte subito. | **Richiesta dell'utente (2026-11-23)**: `count_in_beats` (quarti, assente = 0; prima intero 0-16, ora multiplo della pulsazione del metro fino a 16 o a 2 battute, vedi 1.2) su `POST /api/daw/record/start` e `transport_cmd record_start`. Controlli (arm, porte) subito; poi un click per pulsazione sul canale del metronomo (destinazione interna, accenti come il click di 1.2 contando dalla partenza) e solo allora il Record. Durante il preconteggio `is_counting_in: true` nello stato DAW: trasporto occupato (Play/modifiche rifiutate), Stop/`record_stop`/`stop_all` lo annullano. Le note suonate durante il preconteggio non vengono registrate. UI: preferenza `rec.countIn` (0, 2, 4, 8) nel menu ⋯ di Studio, usata anche dal Rec di Suona. Test `test_d38_*`. |
| D39 | 11.2: `ui-shell` non tocca Python; i testi dell'interfaccia sono scritti nei file. | **Richiesta dell'utente (2026-11-28)**: tutti i testi dell'interfaccia stanno in `static/lang/it.json` (lingua di partenza) e `en.json`; scelta in Impostazioni > Lingua, una per tutto il dispositivo, che vale anche per il pannello del synth Mug-73. Toccato Python in modo minimo: `ui_lang.py` (lettura dei file, nessuno stato), `app.py` (`/api/ui_lang`, `/lang.js`, funzione `t()` nei template, `ui_lang` in `last_state.json`, iniezione nel pannello Mug-73). **Fuori da questa fase**: i messaggi di errore che il backend scrive in `error.message` / `message` (circa 160 chiamate `err(...)` in `app.py`) restano in italiano e compaiono cosi' nei toast anche in inglese; la risposta ha gia' `error.code`, quindi un passo successivo puo' tradurli lato client con una mappa codice -> chiave. Anche i nomi dei suoni (SoundFont, preset Mug-73) non si traducono. |

Nessuna contraddizione bloccante trovata nel piano. Le tensioni principali (D1/D2 default espliciti vs compatibilita' legacy, D6 rewind dopo Record: deciso dall'utente di mantenerlo come opzione, D16 suffissi legacy) sono risolte dando priorita' al piano per la UI nuova e conservando il comportamento legacy solo sulle route legacy.

## Batterista (drummer.py, drummer_clips.py)

Una clip batterista e' una clip MIDI con in piu' `drums`: `{v:2, style, drummer, complexity, loudness, fill, swing, ghosts, humanizer, cymbals, dynamics, vol_kick, vol_snare, vol_hihat, vol_ride, vol_toms, vol_perc, intro:'auto'|'none'|'always', ending:'auto'|'none'|'always', follow:'auto'|'none'|0-15, pace:'half'|'normal'|'double', kit:{kick_snare, toms, hats_ride, percussion}, seed, locked}`. `pace` (default `normal`) e' l'andatura del groove: `half` stende il disegno di una battuta su due, `double` ne mette due in una (sfoltendo piatti e ghost troppo fitti); anche fill, intro e la preparazione dei finali la seguono (a meta' velocita' un fill e' uno piu' corto disteso, al doppio uno piu' lungo stretto; se non ce n'e' uno che ci sta, niente fill), mentre battute, crash d'arrivo, finali sull'accordo tenuto e stacchi restano al tempo del brano. `ghosts` (0-1, default 0.5) e' quante ghost notes sul rullante (0 = nessuna: via anche quelle scritte nel groove, nei fill e nei finali, flam, drag e la rullatina di fine coppia di battute; i rulli in crescendo restano); segue lo slider anche l'abbellimento (flam o drag) sul backbeat: a 0 non c'e', e mai nella prima battuta della clip. Gli abbellimenti sono fissi in ms (flam ~18 ms, drag ~30 e ~15 ms prima del colpo, a 0.3 della sua velocity), a qualunque tempo. `humanizer` (0-1, default 0.5) e' l'ampiezza della variazione casuale di velocity e tempo; regola anche la tasca del batterista (vedi **Carattere**): a 0 tutti i colpi sono sulla griglia, da 0.5 in su la tasca e' intera. `cymbals` (0-1, default 0.8) scala la velocity di crash, splash e china; cambiato su una clip vale per tutte le clip batterista della traccia, e le clip nuove lo ereditano. `dynamics` (0-1, default 0.5) e' quanto la forza (`loudness`) cambia il volume dei colpi: a 0 il volume non cambia (restano la scelta dei groove e dei dettagli), a 1 l'escursione piano-forte e' la massima; la forza di base 0.6 suona uguale a ogni valore. Come `cymbals`, vale per tutte le clip batterista della traccia e le clip nuove lo ereditano. `vol_kick` (cassa), `vol_snare` (rullante, cross-stick e clap, ghost comprese), `vol_hihat` (hi-hat chiuso, pedale e aperto), `vol_ride` (ride e campana), `vol_toms` e `vol_perc` (tutte le altre percussioni) (0-1, default 1 = nessun cambiamento) scalano la velocity del loro pezzo come `cymbals` fa con i piatti d'accento; anche loro valgono per tutta la traccia (pannello: "Volumi del kit" sotto "Tutta la traccia"). Campo facoltativo delle clip nel progetto v1. Le impostazioni salvate prima (senza `v`, con `engine`/stile registrato) si aprono lo stesso: lo stile diventa quello scritto con lo stesso nome (`latin` -> `samba`, `highlife` -> `afrobeat`), intro e finale `none` diventano `auto`.

- **Database** (`drum_patterns.py`, scritto per il progetto; `drum_db.py` lo prepara): 22 stili, ognuno con groove su tre livelli di dinamica, da 37 a oltre 100 fill (scritti + orchestrazioni derivate), 24 intro e 15 finali. In 3/4 ogni stile usa una famiglia di valzer (`waltz`, `jazzwaltz`, `sixeight`, `afro68`). Blues, jazz e gospel sono su griglia a terzine.
- **Carattere** (`drummer.DRUMMERS`): i quattro batteristi seguono le stesse regole e gli stessi slider (che contano sempre piu' del carattere), ma ognuno ha il suo vocabolario e il suo tocco. Con le stesse impostazioni, fra due batteristi cambia in media circa meta' delle note.
  - Marco (preciso): sulla griglia, accenti regolari, il groove piu' semplice del livello, fill di rullante puliti e corti, cassa essenziale, pochi abbellimenti.
  - Sara (energica): cassa e crash qualche ms avanti, battere accentato, ride dal livello forte, giri di tom lunghi e fill `power`/`push`, casse doppie in ottavi, piu' crash a inizio frase.
  - Luca (funky): hi-hat avanti e rullante dietro, accenti in levare, un po' di swing sui sedicesimi (negli stili a sedicesimi), il groove piu' ricco del livello, fill lineari e funk, cassa sull'ultimo sedicesimo prima del movimento e piu' attaccata al basso, ghost e hi-hat aperto a fine frase.
  - Anna (delicata): tutto un filo dietro, piatti leggeri, ride gia' dal livello medio (anche al posto del tappeto di hi-hat aperto), cross-stick nelle parti piano, splash al posto del crash negli arrivi piano, fill brevi e morbidi, cassa rada.
- **Ascolto** (`drum_follow.py`): con `follow` `auto` il batterista ascolta tutte le tracce MIDI attive senza clip batterista, tranne il canale 10; con un numero, solo quella traccia. Ne ricava per battuta la dinamica, dove la melodia respira, gli attacchi del basso, gli stacchi, i colpi d'insieme, l'inizio e la fine del brano.
- **Regole**: fill a fine frase (4/8/16 battute dall'inizio della musica), piu' probabili e lunghi dove la melodia tace, rari dove e' fitta; la dinamica della band sposta quella della batteria (e il livello del groove), con fill in crescendo e crash quando sale; negli stacchi colpo con la band, silenzio e lancio; intro automatica solo se la clip parte prima della musica; finale automatico sull'ultimo attacco della musica, scelto da come finisce (accordo lungo -> rullata fino al rilascio, colpi staccati -> li segue, piano -> chiusura morbida); dopo il finale la batteria tace. Fra clip batterista attaccate: fill di passaggio e crash solo se la sezione cambia davvero (stile, forza, complessita').
- **Clip bloccata** (`locked: true`, pulsante "Blocca" nel pannello, lucchetto sulla clip): le note restano quelle che c'erano quando e' stata bloccata, qualunque cosa cambi nel brano (musica ascoltata, clip vicine, metro, tempo, apertura del progetto). Sposta, ridimensiona, dividi, duplica, copia e incolla la trattano come una clip MIDI (le note viaggiano con lei; copie e meta' restano bloccate; unendo clip batterista, se una e' bloccata lo e' anche l'unione). Le sue impostazioni non si cambiano (`409 DRUM_LOCKED`), tranne `cymbals`/`dynamics`/`vol_*` cambiati da un'altra clip della traccia, che arrivano nelle impostazioni senza toccare le note; bloccare non riscrive nulla (in Play non interrompe). Sbloccarla la fa tornare a seguire il brano: si riscrive subito. Una clip nuova nasce sempre sbloccata. Bloccare e sbloccare sono un livello di Annulla ciascuno ("Blocca batterista", "Sblocca batterista").
- Le note sono eventi della traccia con l'ID della clip; si riscrivono quando una modifica cambia cio' che le determina (impostazioni, posizione, clip batterista vicine, metro, tempo all'inizio della clip, e la musica ascoltata: una nota cambiata nella melodia riscrive le clip che la sentono). Aprire un progetto e finire una registrazione le ricalcolano tutte. Il cambio di metro le riscrive, ma Annulla puo' riportare note scritte per il metro precedente (il metro non e' nello snapshot).
- **Metro** (`drummer.drum_meter` -> `DrumShape`, unica funzione per motore, generazione e pagina):
  - 4/4 e 2/2 col materiale in 4, 3/4 con la famiglia in 3 dello stile, 6/8 con le famiglie in 6/8 (`sixeight`, `afro68` per gli stili afro; 6/8 raggruppato 2+2+2 come 3/4): identici a prima;
  - N/4 e N/2: battuta "a mattoncini" da 2, 3 e 4 quarti (4 = groove in 4 dello stile, 3 = i suoi primi tre quarti, 2 = mezzo groove in 4; niente valzer: 7/4 rock = K S K S K S K): 5/4 = 3+2, 7/4 = 4+3, 3/2 = 4+2, oppure i gruppi del metro se scelti a mano;
  - /8 e /16 a gruppi di 2 e 3 (5/8 = 2+3, 7/8 = 2+2+3 -> 4+3, 11/8): il batterista conta una pulsazione per movimento (posizioni x 4/D, BPM virtuale = BPM / scala, cosi' l'umanizzazione resta in millisecondi) e suona il groove in 4 dello stile alla sua velocita', a impulsi (`drum_db._pulse_bar`): ogni quarto del groove = due crome, i quarti si susseguono sui gruppi, un gruppo da 3 = un quarto + una croma di coda (il rullante di ripresa se chiude la battuta su un backbeat, se no solo piatti): 7/8 2+2+3 = K . S . K . S, 3+2+2 = K . . S . K ., 5/8 3+2 = K . . S .; piatti, ghost e percussioni restano sulle pulsazioni, cassa e rullante sui sedicesimi solo con complessita' >= 0.6, niente swing; fill, intro e finali alla velocita' del brano;
  - /8 e /16 a gruppi di 3 (9/8, 12/8, 15/8): tre pulsazioni per movimento, in terzine (posizioni x 1.5 in /8): blues, jazz e gospel suonano il loro shuffle, gli altri stili la loro famiglia in 6/8 di seguito, con i fill in terzine;
  - la musica ascoltata (`drum_follow`) e' riscalata allo stesso modo (`drummer.generate_in`).

  Solo le battute da una pulsazione (1/4, 1/8, 1/16) non si suonano: `get_state.drums_meter` e' `false`, "Aggiungi batterista" e le modifiche alle clip batterista rispondono `409 DRUM_METER`, le note gia' scritte restano come sono (non si rigenerano) e tornano a seguire il brano appena si torna a un metro supportato; "Converti in MIDI" resta possibile.
- Una clip che inizia a meta' battuta entra con un lancio; se si sovrappone alla clip batterista precedente, da quel punto suona solo la nuova.
- Modifiche nota per nota: `409 DRUM_CLIP` se la clip non e' bloccata. In una clip bloccata note, eventi e automazioni si modificano come in una clip MIDI, e le note aggiunte o incollate al suo interno le appartengono; sbloccandola le modifiche si perdono (Annulla le riporta). La trasposizione della clip resta `409 DRUM_CLIP`. Quantizza, trasposizione di traccia e Cancella intervallo non toccano le note delle clip batterista, bloccate o no (Cancella intervallo toglie solo le clip interamente dentro, con le loro note). Registrazione e note aggiunte restano libere.
- Le impostazioni di una clip batterista esistente (`POST /api/daw/drummer/clip` con `clip_id`) si possono cambiare anche durante il Play: le note si riscrivono subito e il playback riparte dall'elenco nuovo alla posizione attuale, senza fermare. Creare una clip, cambiarne l'entrata (ridimensionarla) e "Converti in MIDI" restano `409 TRANSPORT_ACTIVE` a trasporto attivo.
- Ascolto sul PC: `python tools/drummer_demo.py catalog <cartella>` (un .mid per stile con tutto il database e i nomi come marker), `python tools/drummer_demo.py song <file.mid> <stile>` (band + batterista che la segue) e `python tools/drummer_demo.py drummers <cartella> <stile>` (lo stesso brano una volta per batterista, per sentirne il carattere).

| Route | Corpo -> risposta |
|---|---|
| GET `/api/daw/drummer/options` | `{styles:[{id, drummer, grooves, fills, intros, endings}], drummers, intros, endings, kit}` |
| POST `/api/daw/drummer/track` | `{name?, expected_revision?}` -> `201 {channel, clip, new_track, part, revision}` |
| POST `/api/daw/drummer/clip` | `{channel, clip_id?, start_beat?, end_beat?, drums?, reroll?, expected_revision?}` -> `{clip, revision}` (201 se crea) |
| POST `/api/daw/drummer/convert` | `{channel, clip_id, expected_revision?}` -> `{clip, revision}` |
