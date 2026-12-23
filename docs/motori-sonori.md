# Motori sonori di MatSynth: analisi (2026-12-17)

Ricavata dal grafo (`graphify-out/`, 9619 nodi) e dalla lettura di Solina, epiano, DX7, guitard, engines.py, app.py,
cc_learn, jack_routes. Serve di base alla skill `.claude/skills/new-engine/`.

## 1. I sei motori + FluidSynth

| Chiave | Processo | Cos'e' | DSP | Sorgente | Stato dei comandi |
|---|---|---|---|---|---|
| `fluidsynth` | fluidsynth (startfluid.sh) | SoundFont GM, 16 parti interne | di terzi | sempre acceso | per parte (CC) |
| `mug73` | `mug73d` | sintetizzatore monofonico (Moog-like) | proprio, ha una pagina web sua | `/home/matteo/mug73/` | tiene lui le manopole (`mug73_stash` allo stop) |
| `organ` | `setBfree` + `a2jmidid` | organo Hammond + Leslie | setBfree (patchato: CC7 = master dopo Leslie) | `home/matteo/setbfree/` | `organ_link` (config + MIDI) |
| `epiano` | `epianod` | piano elettrico Rhodes | mda ePiano LV2 (GPL), scaricato da build.sh | `epianod.cpp` = solo host | `epiano_state` |
| `solina` | `solinad` | string machine | proprio (3 saw PolyBLEP + 4 registri + ensemble) | `solinad.cpp` | `solina_state` |
| `mellotron` | `mellotrond` | nastri tipo M400 | proprio (lettura di campioni, tre piste) | `mellotrond.cpp` + `tapes/` (fuori repo) | `mellotron_state` |
| `amsynth` | `amsynth` (stock, senza GUI) | synth sottrattivo 2 osc | di terzi (amsynth 1.13.4, GPL-2+), `build.sh` | nessuno: CC da file `controllers` scritto da `engines.py` | `amsynth_state` |
| `dx7` | `dx7d` | FM a 6 operatori | Synth_Dexed (commit fisso) | `dx7d.cpp` + `dexed-patch.sh` | `dx7_state` + voce via SysEx |
| `cguitar` | `guitard` | chitarra classica | proprio (Karplus-Strong a 2 polarizzazioni + cassa) | `guitard.cpp` (+ `guitard_flat_engine.h`) | `guitar_state[key]` |

Tutti sono **client JACK stereo + una porta MIDI ALSA** con lo stesso nome del client, partono **a richiesta**
(`engines.EngineHub`) quando una traccia attiva li usa e si fermano `LINGER_S` = 60 s dopo l'ultima.
JACK, FluidSynth e matfx restano di `startfluid.sh`.

## 2. Anatomia di un motore (dal grafo e dal codice)

```
 browser: <x>_panel.js  --POST /api/<x>-->  app.py  --mido CC-->  router (alias) --ALSA--> <x>d --JACK--> matfx --> uscite
        ^                                     |  \--> daw.record_device_cc   (registrazione dei movimenti)
        '-- socket 'x_changed' / 'x_presets'--'  \--> save_state('x_settings') + scene/brani (blocco facoltativo)
```

### Strati e responsabilita'

1. **Daemon C++** (`home/matteo/<x>/<x>d.cpp`): client JACK `out_l/out_r`, porta ALSA (`snd_seq_create_simple_port`),
   CC su qualunque canale, `--client`, `--program`, `--jack-connect SX,DX`. Niente allocazioni nel callback,
   flush dei denormali nel thread del callback, silenzio = non calcolare (`quiet_`, soglia -120 dBFS, 0,1 s),
   build `-O3 -mcpu=cortex-a53 -ffast-math` in Docker arm64 (`build.sh` + `Dockerfile`, Debian trixie), `strip`.
   Con `-DX_OFFLINE` il daemon suona un accordo e scrive un WAV: stampa picco, NaN e CPU % (e' il banco di prova
   di Solina; vedi 5).
2. **`<x>_params.py`** (funzioni pure): `CONTROLS {nome: (CC, iniziale)}`, `ORDER`, `PRESETS` di fabbrica (stessi numeri
   del Program Change del daemon), `valid/normalize/check_changes/message/all_messages/preset/current_preset`.
   Il volume (CC7) NON e' qui: e' della parte. DX7 aggiunge `bank`/`voice` (SysEx), guitar aggiunge `MODELS`.
3. **`<x>_link.py`**: `ALIAS`, `DEVICE = {label, input: None, output: {descriptor: {client, port}}, controls: ['7']}`,
   `ensure_device(router)` (registra, e riallinea `controls` se una versione vecchia concedeva di piu'),
   `State` con lock e `update()` che ritorna solo i valori davvero cambiati.
4. **`<x>_presets.py`**: i preset dell'utente (`u:<n>`, max 50, nome max 32, file JSON `format: matsynth-<x>-presets`
   con `next` per non riusare gli id, scrittura atomica `.tmp` + `os.replace`).
5. **`engines.py`**: `BINARIES`, `PROCESSES` (comm da `/proc`), `LOGS`, `KEYS`, ramo in `commands()`.
6. **`jack_routes.py`**: `SOURCES[key] = (etichetta, client)`, `ON_DEMAND`, default `'1,2'`; **`fx_link.SOURCE_KEYS`**,
   **`mixer_link.ENGINE_KEYS`** (send del mixer), `mix_strip.js` (`known`).
7. **`app.py`**: `<x>_enabled = '<x>' in ENGINES`, `<x>_state`, `_<x>_send_all`, `_<x>_changed` (save in 1 s + socket),
   `ensure_device`, `GET/POST /api/<x>`, `POST /api/<x>/presets`, `DELETE /api/<x>/presets/<pid>`, `cc_learns`,
   regola `/api/<any(...)>/midi`, `_apply_<x>` (scene/brani), `_own_synths`, `send_all` in `_engine_ready`, flag
   nel dizionario di stato (`{k: k in ENGINES ...}`).
8. **Persistenza**: `project_store.validate_<x>`, `SCENE_OPTIONAL_KEYS`, chiavi di `sound`; `daw_recorder` (alias
   in registrazione, `record_device_cc`).
9. **Frontend**: `<x>_panel.js` (`mountConsole`, parte pura testabile in node + DOM), `part_panel.js` (isX +
   mount nella scheda Suono + classe `pp-ep`), `instrument_picker.js` (ORDER, ALIAS, icona, sotto-titolo, frase),
   `live.js` (alias, kind, patch, ordine), `studio.js`, `routing_map.js` (nodo, colore sorgente `SRC_COLORS`),
   `mixer.js` (`ENGINE_ICON`), `engine_status.js` (icona/colore/nome), `cc_learn.js`, `index.html` (script),
   CSS (`live.css` per il pannello, `instrument_picker.css` per la tessera, `studio.css`), `lang/it.json` + `en.json`.
10. **Deploy** (`startfluid.sh`: `killall`, rotazione log; **deploy-pi.sh non copia i binari**), `.gitignore` per il binario.

### Pattern ricorrenti (da non reinventare)

- **Stato unico sul server**, mai nel browser: il pannello fa GET all'apertura, POST con `origin`, e ignora i
  propri echi (`m.origin === me`). I movimenti passano da un *coalescer* (40 ms) per non inondare il Pi.
- **Il daemon non conserva nulla**: ogni avvio rimanda tutto (`_<x>_send_all` in `_engine_ready`).
- **Le parti hanno solo CC7**; ogni altro comando e' dello strumento (uno solo), regolato dal pannello.
- **Preset = solo le manopole**; applicarlo manda CC, mai Program Change.
- **Scene e brani** salvano un blocco facoltativo `{comando: intero}`; a strumento spento un salvataggio non lo cancella.
- **MIDI learn** uniforme (`cc_learn.cc_instrument`): CC nativi come predefiniti, un CC non assegnato e' scartato;
  gli interruttori sono `switches` (modo `press`).
- **Un motore alla volta per processo** ma piu' tracce possono usarlo (eccezione: `cguitar` = una traccia, `409 GUITAR_BUSY`).

## 3. Personalizzazioni (cosa puo' toccare l'utente)

| Livello | Dove | Esempio |
|---|---|---|
| Manopole | pannello `<x>_panel.js` -> POST `/api/<x>` | Solina: 9 (registri, inviluppo, ensemble) |
| Preset di fabbrica | `<x>_params.PRESETS` = Program Change del daemon | Strings/Violin/Viola/Cello/Full |
| Preset propri | `<x>_presets.py`, file JSON a parte | `solina_presets.json`, `cguitar_presets.json` |
| MIDI learn | `cc_learn.py`, `<x>_midi_map` in `last_state.json` | qualunque controller su qualunque manopola |
| Scene / brani / Record | blocco `<x>` in scena e `sound` | le manopole si salvano col brano; Record registra i movimenti |
| Uscita audio | Impostazioni > Collegamenti (`jack_routes`, scheda Catene) | uscite diverse per sorgente, catena effetti per sorgente |
| Mixer | send per traccia (`mixer_link.ENGINE_KEYS`) | livello della sorgente = send della traccia |
| Strumento in traccia | selettore Strumento (`instrument_picker.js`) | griglia di tessere |
| Chitarra (caso speciale) | `guitar_models.js` + `guitar_params.MODELS` | selettore Modello, tocco, strum, corde reali |
| Kit composti (Matdrum) | `matdrum_compose.py` + `matdrum_builder.js`, `/api/matdrum/builder*` | pezzi da kit diversi (rullante Pearl, ride Zeppelin...): note GM = articolazioni, ripieghi segnalati, livelli/RAM; kit in KITS_DIR col file `composed`, stato con `kit_id` stabile |

## 4. Grafica (identita' per motore, tutte sullo stesso scheletro)

- Scheletro condiviso `.ep` (piano elettrico): **listello** (logo MatSynth + nome modello + **spia** `.ep-lamp`),
  **faccia** (`.ep-face`: preset, salva, gruppi di manopole `og-group`), **feltro** in fondo; manopole `createKnob`
  (`size: 'lg'`, colore d'identita'), interruttori `.ep-preset.ep-switch` con `aria-pressed`.
- Ogni motore cambia **materiale e colore**: Solina = legno scuro + ottone + spia ambra (`.ep.sl`), epiano = legno
  e feltro, DX7 = pannello scuro con **LCD verde** a pixel, **LED rosso a 7 segmenti** per il numero voce, tasti a
  membrana teal, cartucce, ricerca, 32 tasti (`.dx`); chitarra = **manico di 19 tasti** con pallini delle dita e
  corde che vibrano (path SVG, un solo rAF, fermo con `prefers-reduced-motion`); organo = tiranti; Mug-73 = la
  sua pagina incorporata.
- Colore d'identita' ripetuto in 4 posti: pannello, tessera dello strumento (`instrument_picker.css`
  `.ipk-tile[data-ipk=...]` con targhetta `.ipk-plate`), icona (`fa-*`) in `engine_status.js`/`mixer.js`/picker,
  colore sorgente nella mappa (`routing_map.js SRC_COLORS`).
- Regole del progetto: effetto wow sempre (gradienti, glow, micro-animazioni solo transform/opacity, spie che
  respirano), stile console professionale; bersagli grandi per il dito; verifica con screenshot a 1280 e 420 px.
- **Mobile**: `.ep` ha un `@media` con manopole da 62 px e `flex-wrap: nowrap`; verificare a 420 px.

## 5. Prestazioni (Pi Zero 2 W, 4 x Cortex-A53, 512 MB)

Misure reali (memoria e commit):

| Motore | 8 note | RAM | Note |
|---|---|---|---|
| epiano (mda) | ~4% di un core | 48 MB (quasi tutti condivisi) | 0 xrun |
| Solina | 7-9% | 47 MB | 0 xrun; dopo il silenzio non calcola nulla |
| DX7 | 10-12% | - | a riposo < 1% |
| Amsynth (amsynth 1.13.4 + `matsynth-light.patch`) | 27% (era 34%) | ~7 MB propri | a riposo 1% (era 7-9%); ~3,2% per voce; 0 xrun (JACK dummy, 12-17) |
| matfx a riposo | 6,2% -> 2,9% | | porta di silenzio dopo 2 s |
| App a riposo | ~6-7% | | i meter non erano il grosso |

Regole che ne escono:

1. **Costo per voce, non fisso**: 32 voci max, furto della piu' vecchia, niente `tanh` (razionale), LFO ogni 16
   campioni con interpolazione lineare, `std::pow/exp` solo al cambio parametro, mai nel loop per campione.
2. **Silenzio gratis**: quando non ci sono voci e l'uscita e' < -120 dBFS per 0,1 s, `render` esce subito.
3. **Partenza a richiesta + LINGER**: un motore spento costa 0 RAM; due caricamenti insieme si disturberebbero,
   quindi **un solo thread** fa avvii/fermate (`EngineHub`). Gli strumenti pesanti (setBfree ~secondi) hanno
   `PORT_TIMEOUT_S` = 45 s.
4. **Comandi coalescati** 40 ms nel browser, salvataggio ritardato di 1 s (`router.call_later(..., key=)` ->
   una sola scrittura).
5. **Dati periodici dal server** (`meters`), non HTTP in polling (HTTP 3,3% vs spinta 1,0% a 5 valori/s).
6. **JACK**: `-p 256`, 16 coppie FluidSynth costano +23% rispetto a una; i nuovi motori sono una coppia.
7. Scartati dopo misura (non riproporli): polling porte MIDI (0,12%), Rust/C per il sequencer.

**RSS ingannevole**: ogni client JACK mappa e blocca la memoria condivisa del server (`/dev/shm/jack-1000-0`,
~105 MB con `-p 256`): VmRSS di un motore JACK sembra > 100 MB ma la parte sua e' `RssAnon` + `RssFile`. Guarda
`/proc/<pid>/status` campo per campo, non solo VmRSS.

**DSP di terzi**: cerca il lavoro fatto a vuoto (effetti a zero, limitatori con log/exp per campione) e toglilo con
una patch applicata da `build.sh` che non cambia i calcoli (prova d'equivalenza delle funzioni prima/dopo). Esempio:
`home/matteo/amsynth/matsynth-light.patch`.

Strumenti di misura: `tools/pi_baseline.sh` (CSV da /proc), banco offline del daemon (`-DX_OFFLINE`), procedure e
trappole in `docs/pi-measurement.md`; xrun/CPU sul Pi li misura Claude (memoria `prove-pi-le-fa-claude`).

## 6. Rischi e trappole gia' viste

- Comandi che non vanno 0..127 (nastri del Mellotron, 0..9): `params.RANGES`, passato a `cc_learn.cc_instrument(ranges=...)`.

- `it.json`/`en.json` vanno modificati **senza riformattare** (diff enorme in git): inserire le righe, non riserializzare.
- Il riavvio del servizio cancella la sessione non salvata dello Studio: per il solo statico `deploy-pi.sh --no-restart`.
- `deploy-pi.sh` non copia binari ne' `startfluid.sh`: scp `.new` + `mv`; cambiare binario non riavvia il motore
  gia' acceso (kill del vecchio, il router si ricollega da solo).
- Tre elenchi paralleli di chiavi (`engines.KEYS`, `jack_routes.SOURCES/ON_DEMAND`, `fx_link.SOURCE_KEYS`,
  `mixer_link.ENGINE_KEYS`) e uno di frontend: dimenticarne uno fa un motore "muto" in un solo posto
  (mixer, mappa, catene). La skill li elenca tutti e propone un grep di controllo.
- CC dei comandi: non usare CC1 (ruota di modulazione) ne' CC7/64/120/123 (riservati); Solina e' 70-78, epiano
  70-79, guitar 70-84 con 74 occupato dallo strum interno.
- Il suono delle note tenute della Solina dipende da sustain e dal furto di voce: il test `-DX_OFFLINE` va fatto
  con accordo + rilascio per vedere code e click.
