# Proposta: separare gli strumenti di una clip audio

Stato (2026-12-11): **proposta, non iniziata**. Nessun codice scritto.

## 1. Obiettivo

- In Studio, da una clip audio (un brano caricato), ottenere **una traccia audio per strumento**, alla stessa posizione della clip.
- Scegliere ogni volta nel pannello la **modalità**:

| Modalità | Modello Demucs | Stem |
| --- | --- | --- |
| 4 stem | `htdemucs` | voce, batteria, basso, altro |
| 6 stem | `htdemucs_6s` | voce, batteria, basso, chitarra, piano, altro (il piano è meno pulito) |
| Voce + base | `htdemucs --two-stems vocals` | voce, base |

- La traccia originale va **in muto**. Si annulla tutto con un solo Annulla.

### Strade scartate

| Strada | Perché no |
| --- | --- |
| Music.AI (API di Moises) | È un servizio a pagamento separato dall'abbonamento all'app Moises (si paga a minuti di audio). Va bene se un giorno serve separare tastiere, archi o fiati |
| Script che usa il sito Moises "come un umano" | Va probabilmente contro i termini di servizio (rischio per l'account), si rompe a ogni cambio del sito o con un captcha, e sul Pi non gira |
| Demucs sul Pi | Il Pi Zero 2 W non ha la RAM né la CPU per farlo |

### Fuori dalla prima versione

- Separare tastiere, archi e fiati: Demucs non li isola e li mette in "altro".
- Più clip alla volta: si lavora su una clip per volta.

## 2. Dove gira

Demucs 4.0.1 è già installato sul PC (`~/.local`), con i modelli `htdemucs` e `htdemucs_6s` in cache. Il PC ha un i5-8365U, senza GPU: un brano di 4 minuti richiede qualche minuto.

È **il PC a chiedere lavoro al Pi**. Così non serve aprire porte sul PC né scrivere il suo indirizzo nel Pi.

1. In Studio si apre il menu della clip audio, si sceglie "Separa strumenti…", poi la modalità, e si preme Avvia.
2. Il Pi mette il lavoro in coda. Non fa nessun calcolo.
3. Il worker sul PC interroga il Pi ogni ~3 s con `GET /api/stems/worker/next`. Questo segnale vale anche come "PC collegato".
4. Il worker prende il lavoro, scarica il WAV della clip e lo taglia a offset e durata.
5. Lancia Demucs e manda l'avanzamento al Pi.
6. Porta ogni stem alla frequenza JACK del Pi in 16 bit, cioè il formato di matape: così sul Pi non serve sox.
7. Scarta gli stem muti (per esempio il piano in un brano che non ce l'ha) e carica gli altri con PUT.
8. Il Pi controlla i file con `audio_import.wav_info`/`playable` e calcola i picchi.
9. A trasporto fermo, il Pi crea una traccia per stem e mette in muto l'originale.

## 3. File

### Nuovo `home/matteo/matsynth_web/stem_jobs.py` (Pi)

- Parte pura: `MODES` (`'4'`, `'6'`, `'2'`), l'ordine degli stem e i nomi delle tracce, presi con `ui_lang.translate` dalle chiavi `stems.nome_*`.
- `StemJobs`, sul modello di `audio_import.AudioImporter`:
  - dipendenze iniettate, lock, `status()`, `busy()`, `cancel()`, `emit`;
  - stati `queued → working → placing → done | error | cancelled`;
  - `worker_seen()` per mostrare "PC pronto";
  - un lavoro alla volta, che scade se il PC sparisce a metà (circa 2 min senza segni di vita).
- File temporanei `.stem_*` in AUDIO_TRACKS_DIR. I file finali si chiamano `<token32>.wav`, così rispettano `audio_tracks.FILE_RE`.

### `home/matteo/matsynth_web/audio_tracks.py`

- Nuovo `AudioTracksMixin.audio_add_stems(track_id, clip_id, stems)`, tutto sotto `_edit()`:
  - controlla `_audio_busy()` e gli slot liberi (`MAX_TRACKS = 8`);
  - crea le tracce con `new_track(slot)` e il nome dello stem;
  - crea le clip con `_alloc_clip_id()` e le verifica con `invalid_clip`;
  - mette in muto la traccia sorgente;
  - chiama `_push_undo('Separa strumenti')`, `_audio_replace`, `_update_audible`/`_release_silenced` (come fa `audio_update_track`), `audio_forget_files()` e `_emit_state_change()`.

### `home/matteo/matsynth_web/audio_import.py`

- `remove_leftovers`: aggiungere il prefisso `.stem_`.

### `home/matteo/matsynth_web/app.py`

Le route vanno vicino a quelle delle tracce audio.

- **Pannello:**
  - `GET /api/stems`: stato, PC collegato, tracce libere.
  - `POST /api/stems` con {channel, clip_id, mode, expected_revision}: risponde 202 e controlla subito che le tracce libere bastino per la modalità scelta.
  - `POST /api/stems/cancel`.
- **Worker:**
  - `GET /api/stems/worker/next`;
  - `GET .../<job>/source`;
  - `POST .../<job>/progress`, che risponde 409 se il lavoro è stato annullato: allora il worker ferma Demucs;
  - `PUT .../<job>/stem/<name>`, che riusa `audio_import.receive`;
  - `POST .../<job>/done` e `POST .../<job>/fail`.
- Evento socket `stems`.
- `_audio_cleanup` non cancella niente se `stem_jobs.busy()`.

### Nuovo `tools/stem_worker.py` (PC) e servizio utente

- Usa solo la libreria standard più torch/torchaudio, che sono già installati con Demucs. Si avvia con `--pi http://192.168.1.148:5000`.
- Passi del worker:
  - taglia la clip con `wave`;
  - lancia `python3 -m demucs -n <modello> [--two-stems vocals]`;
  - legge l'avanzamento da tqdm su stderr;
  - ricampiona con `torchaudio.functional.resample`;
  - misura il picco per scartare gli stem muti;
  - carica i file sul Pi con PUT.
- `tools/matsynth-stems.service` (systemd --user) fa partire il worker quando si accende il PC.

### Interfaccia

- `templates/partials/studio.html`: bottone `data-st-op="stems"` (`st-audio-only`, `data-for="one"`) accanto a Effetti, in tutte e due le posizioni.
- Nuovo `static/js/studio_stems.js`, sul modello di `studio_fx.js` (parte pura esportata più DOM):
  - tre schede-modalità con icona e glow;
  - pallino "PC pronto / PC spento" che pulsa;
  - barra d'avanzamento animata;
  - pulsanti Avvia, Annulla e Chiudi;
  - un colore d'identità suo (es. ciano), rispettando `prefers-reduced-motion`.
- `static/js/studio.js`: `case 'stems'` accanto a `case 'fx'` e `api.on('stems', …)` con toast.
- `static/css/studio.css`: stili `.st-stems-*`.
- `templates/index.html`: lo script del pannello.
- `static/lang/it.json` e `en.json`: chiavi `stems.*`.

## 4. Verifica

- Test Python:
  - nuovo `tests/test_stem_jobs.py`: coda, worker finto, annullo, scadenza, stem non validi;
  - casi di `audio_add_stems` in `tests/test_audio_tracks.py`: posizione, muto, annulla, limite di tracce.
- Test JS: nuovo `tests/js/studio_stems.test.js`, più tutte le suite esistenti.
- Prova reale: worker sul PC contro l'app in locale, con una clip vera, in modalità 4, 6 e 2 stem.
- Screenshot del pannello a 1280 e 420 px.
- Deploy: cambia anche il Python, quindi serve riavviare il servizio. Il riavvio **cancella la sessione Studio non salvata**: prima va controllato `/api/daw/state` e va chiesto all'utente.
