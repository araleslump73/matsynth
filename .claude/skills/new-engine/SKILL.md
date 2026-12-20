---
name: new-engine
description: Crea un nuovo motore sonoro (strumento con daemon C++, pannello, preset, MIDI learn, scene) in MatSynth, partendo da Solina come modello. Usala quando l'utente chiede un nuovo strumento/synth/motore per il Pi, o di aggiungere un modello a un motore esistente.
---

# Nuovo motore sonoro MatSynth

Prima di tutto leggi `docs/motori-sonori.md` (anatomia, personalizzazioni, grafica, prestazioni, trappole) e il piano
approvato in `docs/proposte/nuovi-strumenti.md` se lo strumento ci e' elencato. Il motore di riferimento e' **Solina**
(DSP proprio, 9 manopole, preset): copia da li, non da zero. Per DSP di terzi vedi **epiano** (host LV2 mda) e **dx7**
(Synth_Dexed + SysEx per la voce); per strumenti con modelli e gesti vedi **guitar**.

In ogni piano mostra i **tre ruoli** (memoria `tre-ruoli`): tecnico del suono (timbro, gain staging, orecchio + FFT),
UI/UX "wow" (identita' visiva, screenshot a 1280 e 420 px) e ottimizzatore per Pi Zero 2 W (CPU/RAM misurate, touch).

L'etichetta di `scaffold.sh` diventa anche nome del client JACK e della porta ALSA: preferisci una parola sola
(`Solina`), come `Classica`; con spazi `jack_routes.SOURCES` e il descrittore devono usare lo stesso testo.
La chiave non deve coincidere con un modulo esistente (`strings.py` c'e' gia').

`<x>` = chiave breve minuscola (`solina`); `<X>d` = daemon (`solinad`); alias MIDI = chiave = sorgente JACK.

## 0. Decisioni da prendere prima di scrivere codice

1. **DSP**: proprio (come Solina, nessuna dipendenza) oppure di terzi (licenza! GPL ok se scaricato da `build.sh`,
   mai copiato nel repo). Se di terzi, commit/tag fisso.
2. **Comandi**: elenco `nome -> CC` 0..127. Evita CC1, 7, 64, 120, 123 (riservati) e i CC gia' presi nel *proprio*
   strumento. Preset di fabbrica = Program Change 0..N-1 nel daemon, stessi numeri di `<x>_params.PRESETS`.
3. **Polifonia e budget**: voci massime, CPU target su Pi (8 note < 10% di un core, RAM < 50 MB, 0 xrun).
4. **Una traccia o piu'**: di default piu' tracce; "una sola" solo se il DSP e' fisicamente monofonico (vedi `GUITAR_BUSY`).
5. **Identita' visiva**: materiale + colore + spia + una cosa animata. Scegli il colore unico (`#rrggbb`) subito:
   ricorre in pannello, tessera, icona e mappa.
6. **Nomi/lingue**: chiavi `<x>.*` in `it.json` e `en.json`.

Se una decisione cambia il risultato per l'utente (suono, DSP di terzi, licenza), chiedi con AskUserQuestion; il
resto decidilo tu con il modello di Solina.

## 1. Daemon C++ — `home/matteo/<x>/`

File: `<X>d.cpp`, `build.sh`, `Dockerfile` (`scripts/scaffold.sh <x> <Etichetta>` li copia da Solina).

Regole obbligatorie (tutte presenti in solinad.cpp, verificale):
- Client JACK `out_l/out_r` (`JackNoStartServer`), porta ALSA con lo stesso nome del client, `--client`, `--program`,
  `--jack-connect SX,DX`; MIDI su **qualsiasi canale**.
- Nessuna allocazione, nessun `new`/`std::vector` push, nessun lock nel callback. `flushDenormals()` nel *thread del
  callback* (flag per thread).
- Costo per voce: niente `tanh`/`pow`/`exp` per campione; coefficienti ricalcolati solo al cambio CC; LFO a blocchi di 16.
- Silenzio: nessuna voce + uscita < 1e-6 per `kHold` s -> `memset` e ritorna.
- Limitatore morbido razionale in uscita; `CC120/123` = all off; `CC64` = sustain; `CC7` = volume (`pow(v/127,1.5)`).
- Modalita' `-D<X>_OFFLINE`: accordo di 8 note + rilascio -> WAV mono/stereo, stampa picco, NaN/inf e CPU %.
  **Lancia sempre questo prima di compilare per il Pi** e ascolta il WAV (preset per preset: `./test out.wav N`).
- `build.sh`: Docker CROSS-compilazione (immagine `debian:trixie` amd64 con `aarch64-linux-gnu-g++` e le librerie `:arm64`, niente qemu: 4 s contro 50 s), `aarch64-linux-gnu-g++ -O3 -mcpu=cortex-a53 -ffast-math -fomit-frame-pointer`, `aarch64-linux-gnu-strip`,
  `chown "$UID_GID"`. Aggiungi `home/matteo/<x>/<X>d` a `.gitignore`.

Verifica: `bash home/matteo/<x>/build.sh`, copia sul Pi in `/home/matteo/<x>/` con `.new` + `mv`.

## 2. Backend Python — `home/matteo/matsynth_web/`

Crea (modelli: `solina_*.py`): `<x>_params.py`, `<x>_link.py`, `<x>_presets.py` (`scripts/scaffold.sh` li genera da Solina).
Poi tocca, uno per uno (usa `scripts/check_engine.sh <x>` per sapere cosa manca):

| File | Cosa |
|---|---|
| `engines.py` | `BINARIES`, `PROCESSES`, `LOGS` (`/tmp/<X>d.log`), ramo in `commands()` se servono argomenti, docstring |
| `jack_routes.py` | `SOURCES['<x>'] = ('<Etichetta>', '<Client>')`, `ON_DEMAND`, default `['1,2']` in `routes_view` |
| `fx_link.py` | `SOURCE_KEYS` |
| `mixer_link.py` | `ENGINE_KEYS` |
| `app.py` | `<x>_enabled/_state/_send_all/_changed`, `ensure_device`, `GET/POST /api/<x>`, `POST /api/<x>/presets`, `DELETE /api/<x>/presets/<pid>`, riga in `cc_learns`, `<any(...)>` della rotta `/midi`, `_apply_<x>`, `_own_synths`, dizionario `send_all` di `_engine_ready`, blocchi in salvataggio scena/brano (`for key, enabled, state in ...`), `<x>_settings` in `last_state` |
| `project_store.py` | `validate_<x>`, `SCENE_OPTIONAL_KEYS`, chiavi di `sound` |
| `daw_recorder.py` | alias tra i dispositivi registrabili (una traccia per strumento), `record_device_cc` gia' generico |
| `startfluid.sh` | `killall`, lista log (rotazione `.prev.log`), commento "non partono qui" |

Principi (non negoziabili, gia' nel codice di Solina): stato unico sul server; il daemon non conserva nulla e riceve
tutto in `_engine_ready`; alle parti si concede solo CC7 (`controls: ['7']`); POST valida con `check_changes` e
risponde `SYNTH_UNAVAILABLE` se `send_device` fallisce; salvataggio in `router.call_later(1.0, ..., key=)`;
`daw.record_device_cc` per i movimenti in Record.

## 3. Frontend — `static/js`, `css`, `lang`, `templates`

1. `<x>_panel.js` da `solina_panel.js`: parte pura (`knobText`, `GROUPS`, `DEFAULTS`) esportata per i test in node +
   `mountConsole(host, {api, createKnob, createCoalescer, say, errorText})`: preset, salva/cancella tuoi preset,
   gruppi di manopole, interruttori `aria-pressed`, MIDI learn (`ccLearn.mount` + `bind`), `destroy()` che fa
   `coal.flush()` e `unsub`.
2. `index.html`: `<script src="/static/js/<x>_panel.js">` (il server aggiunge `?v=`).
3. `part_panel.js`: `isX(part)` + montaggio nella scheda Suono + `pp-ep` nell'elenco delle classi.
4. `instrument_picker.js` (ORDER, ALIAS, icona `fa-*`, sottotitolo `ipk.sub_<x>`, frase "suona con"),
   `instrument_picker.css` (`.ipk-tile[data-ipk="<x>"]` + `.ipk-plate`), `live.js` (alias, kind, patch, `order`),
   `studio.js` (2 punti), `routing_map.js` (nodo `d:<x>`, `SRC_COLORS`, `<x>On`), `mixer.js` (`ENGINE_ICON`),
   `mix_strip.js` (`known`), `engine_status.js` (icona, colore, nome), `cc_learn.js` se serve un caso speciale.
5. CSS del pannello in `live.css`: **riusa `.ep`** e cambia solo materiale/colore/spia (`.ep.<sigla> ...`). Un
   pannello del tutto nuovo (come `.dx`) solo se lo strumento lo giustifica (LCD, manico, tiranti).
6. `lang/it.json` e `lang/en.json`: **inserisci le righe senza riserializzare il file**. Chiavi minime:
   `<x>.titolo, suono, g_*, c_*, preset_*, salva, nome_preset, cancella, confirm_del, acceso, spento`,
   `ipk.sub_<x>`, `part_panel.il_suono_della_<x>`, `live.suona_con_la_<x>`.

Grafica (memoria `ui-wow`): gradienti, glow, spia che "respira" (`@keyframes`, solo transform/opacity,
`prefers-reduced-motion`), colore d'identita', stati on/off ben visibili, stile console professionale.
Touch (memoria `perf-touch`): bersagli >= 44 px, nessun gesto solo-mouse, un POST per gruppo di cambi.

## 4. Test (devono esserci prima del deploy)

- Python (`tests/`): `test_<x>_link.py` (ensure_device, controls == ['7'], defaults == preset di fabbrica, range),
  `test_<x>_presets.py` (read/save/delete/limiti/duplicati), voce in `test_engines.py` (`for key in (...)`),
  `test_instruments_sound.py`, `test_jack_routes.py`, `test_cc_learn.py`, `test_persistence_app.py`, `test_fx_link.py`.
  Esegui: `python -m unittest discover -s tests` (o il file singolo).
- JS (`tests/js/<x>_panel.test.js`, `instrument_picker.test.js`, `engine_status.test.js`): `node --test tests/js`.
- Contratto: aggiungi il paragrafo `**<Nome>**` in `docs/contracts.md` (accanto a Solina), l'evento `<x>_presets`
  nella tabella eventi, e (se serve) `docs/regression-checklist.md`.
- Screenshot del pannello a 1280 e 420 px (skill `run`/browser); nessun errore in console.

## 5. Pi: misura e deploy

1. Offline: picco < 1, NaN no, CPU % di un core per 8 note, per ogni preset.
2. Sul Pi (le prove le fa Claude, memoria `prove-pi-le-fa-claude`): `top -H` + `/proc/<pid>/status` per CPU/RAM,
   `jack_xrun` o `journalctl`, 8 note + sustain; `tools/pi_baseline.sh` per il confronto. Usa subagenti sonnet/haiku
   per le misure ripetitive.
3. Deploy: `PI_KEY=~/.ssh/id_matsynth bash deploy-pi.sh` — **riavvia il servizio e cancella la sessione non
   salvata**: controlla `/api/daw/state` e `/api/projects/current`, chiedi prima. Solo statico: `--no-restart`.
   Binario e `startfluid.sh` vanno con scp `.new` + `mv`, `ssh matteo@matsynth` (non l'IP). Niente backup (memoria
   `pi-single-backup`).
4. Attivazione: voce nelle Impostazioni (`"<x>": true` nelle rotte); prova a orecchio: l'utente.
5. Salva una memoria `project` con data, stato (locale/sul Pi/committato), cosa resta da provare a orecchio.

## Trappole note

- Dimenticare uno dei quattro elenchi di chiavi (`engines`, `jack_routes`, `fx_link`, `mixer_link`) = motore muto
  solo nel mixer/mappa/catene. `scripts/check_engine.sh` li controlla tutti.
- Il furto di voce e il release lungo possono dare click: prova con accordo + rilascio.
- Un cambio di binario non riavvia il motore gia' acceso (kill, il router si ricollega da solo).
- Aggiungere un modello a un motore (come le chitarre) = `<x>_params.MODELS`, non un nuovo motore: usa
  `guitar_params.py`/`guitar_models.js` come schema.
