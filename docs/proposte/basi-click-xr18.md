# Proposta: basi MIDI e click separato in cuffia (XR18)

Stato: idea discussa il 2026-11-23. **Il click separato (P1) è implementato dal 2026-12-08** come traccia Click: lo suona `matape` su qualsiasi uscita (`beat_click.py`, `contracts.md`), non un player a parte; le uscite singole in mono della matrice coprono l'opzione A senza usare il pan. P2 e P3 restano da fare; le verifiche della sezione 6 sul Pi restano valide.

## 1. Obiettivo

- Scaricare le basi MIDI direttamente dall'interfaccia del Pi.
- Dal vivo: la **base** esce in sala, il **click** va solo nelle cuffie del musicista.

## 2. Setup reale

- In cuffia l'utente ascolta dal **Behringer XR18**, con un suo mix (bus aux).
- Oggi l'audio del Pi (FluidSynth) esce nel **Fantom-08** via USB.
- Piano: collegare il Pi all'XR18 via USB. Il Fantom resta collegato al Pi **solo per il MIDI**.
- Il Pi Zero 2 W ha una sola porta USB: serve un **hub USB alimentato**.

```
Fantom ──USB (MIDI)──┐
                     ├── hub USB alimentato ── Pi Zero 2 W
XR18  ──USB (audio)──┘

Pi → ritorni USB 1-2 (base)  → XR18: main LR + mix cuffie
Pi → ritorni USB 3-4 (click) → XR18: solo mix cuffie (LR spento)
```

Perché non il Fantom per il click:
- il Fantom mescola l'audio USB con i suoi suoni, quindi il click finirebbe anche nelle uscite verso la sala;
- l'audio USB del Fantom su Linux non è verificato (`plan.md`, sez. 2).

## 3. Cosa c'è già

| Cosa | Dove |
| --- | --- |
| Caricamento e scaricamento dei file MIDI | `app.py`: `/api/daw/midi/upload`, `/api/daw/midi/download/<file>`, `/api/daw/midi/list` |
| Progetti completi (clip, routing) | `project_store.py`, `/api/projects/...` |
| Metronomo: note MIDI sul canale 10 verso FluidSynth, mai registrate, mai verso destinazioni esterne | `daw_recorder.py` `_metronome_loop`; `midi_router.py` `CLICK_*` |
| Preconteggio (D38) | `daw_recorder.py` |
| Mute per traccia (per togliere dalla base la parte suonata dal vivo) | `daw.mute_track` |
| Scelta della scheda audio | `app.py` `/api/audio_devices`, `/api/save_hardware`; `startfluid.sh` legge `audio_device` da `last_state.json` |

Il limite attuale: click e base escono **dalla stessa uscita stereo** di FluidSynth.

## 4. Opzioni per separare il click

### A. Click a sinistra, base a destra (ripiego immediato)

- Canale 10 (click) con pan tutto a sinistra (CC10 = 0) e mandata riverbero e chorus a zero (CC91 = 0, CC93 = 0).
- Tutti gli altri canali con pan tutto a destra (CC10 = 127).
- Sull'XR18: ritorno sinistro solo nel mix delle cuffie, ritorno destro in sala e in cuffia.
- Pro: costo zero, funziona con qualsiasi uscita stereo.
- Contro:
  - base in mono;
  - riverbero e chorus di FluidSynth sono stereo: una parte dell'effetto della base finisce sul lato del click. Si sente solo in cuffia, ma in sala la base perde un po' di effetto;
  - va gestito il pan "salvato" delle parti, da ripristinare quando l'opzione è spenta.

### B. Ritorni separati sull'XR18 (soluzione scelta)

L'XR18 è una scheda USB 18×18 class-compliant. Dal 2026-11-24 l'audio del Pi passa già da **JACK** (serviva per far suonare FluidSynth e Mug-73 insieme sul Fantom, che accetta solo float a 48 kHz). Le misure sul Pi smentiscono il vecchio "JACK pesa troppo": jackd usa il 2-7 % di CPU con periodo 128 × 3 (8 ms).

Quindi non serve più `dshare` né toccare `/etc/asound.conf`:

- jackd apre tutta la scheda (`hw:CARD=<nome>`): le 18 uscite diventano `system:playback_1` … `system:playback_18`;
- FluidSynth resta su `playback_1`/`playback_2` (base);
- Mug-73 va sulle uscite scelte in Impostazioni (`mug73_outputs`, per esempio 3-4);
- il click diventa un **client JACK** in più, collegato a una sua coppia (per esempio 5-6).

Player di click:
- piccolo client JACK (Python con il modulo `jack`, oppure un modo "click" dentro `mug73d`, che è già un client JACK in Rust con thread realtime). Scrive silenzio e inserisce il campione del click a ogni beat, con un accento sul primo tempo;
- la posizione del beat viene dalla stessa `timeline_position` usata oggi dal metronomo;
- il click non dipende più da FluidSynth e dal soundfont caricato;
- con JACK tutti i client escono con lo stesso buffer, quindi click e base sono allineati senza compensazioni (resta da misurare il ritardo tra l'evento MIDI e il suono di FluidSynth).

Pro: base stereo con i suoi effetti, click indipendente, volume del click regolato dal mix delle cuffie sull'XR18, nessuna configurazione ALSA di sistema.
Contro: un client audio in più; la frequenza di JACK deve essere quella impostata sull'XR18 (`audio_rate` in Impostazioni; all'avvio, se la scheda la rifiuta, si prova l'altra).

### C. Click suonato dal Fantom (scartata)

Note del click via MIDI a una parte del Fantom con uscita sulle SUB OUT. Scartata perché:
- l'audio del Pi non passerà più dal Fantom;
- va contro la regola "click mai sulle destinazioni esterne";
- dipende da un instradamento del Fantom non verificato.

## 5. Implementazione proposta, per fasi

### P0. Scheda audio per nome (necessario con l'hub) — fatto

Fatto nel commit `9b6f531` (`audio_cards.py`, `startfluid.sh`): la scheda si salva come `plughw:CARD=<nome>` e il vecchio valore numerico viene migrato.

### P1. Opzione "Uscita click"

- Nuova impostazione `click_output` in `last_state.json`, con tre valori:
  - `mix`: comportamento attuale;
  - `left`: opzione A;
  - `separate`: opzione B, disponibile solo con JACK attivo e una scheda con almeno 4 uscite.
- UI in Impostazioni, accanto alle uscite di Mug-73 (scelta della coppia di uscite del click).
- `separate`: il player di click esce sulla coppia scelta. `_metronome_loop` e il preconteggio passano dal nuovo player e non mandano più note MIDI.
- Stato del click esposto in `/api/system/status` (campo `click`, già previsto dal contratto).
- Da registrare come deviazione: cambia il modo in cui il click raggiunge l'uscita.

### P2. "Scarica da link"

- `POST /api/daw/midi/fetch` con `{url}`:
  - solo `http` e `https`, con timeout e dimensione massima (per esempio 2 MB);
  - accettare il file solo se inizia con `MThd`;
  - salvarlo con lo stesso codice di sanificazione del nome usato dall'upload.
- Se il Pi è in modalità Palco (hotspot, senza internet), mostrare un messaggio chiaro: "Serve la rete di casa (modalità Studio)".
- UI: campo "Incolla link" nella libreria MIDI, accanto al caricamento già esistente.
- La fonte delle basi la sceglie l'utente.

### P3. Scaletta

- Un brano della scaletta è un **progetto** esistente (clip, routing, BPM) più alcuni campi: preconteggio, click acceso o spento, parti mutate.
- La scaletta è una lista ordinata di progetti, con avanti e indietro a un tocco nella vista Suona o Studio.
- Si richiama solo a trasporto fermo (`plan.md`, decisione 6).
- La si prepara a casa e la si usa sul palco senza rete.

### Idee per dopo

- Comandare l'XR18 via OSC in rete (porta 10024): al cambio di brano richiamare la scena del mixer o accendere e spegnere il ritorno del click.
- Indicazioni vocali in cuffia ("strofa", "ritornello") lette dai marker del file MIDI, sul canale del click.
- Click che segue i cambi di tempo del file MIDI: oggi è fuori dagli obiettivi (`plan.md`, non-obiettivi: tempo map).

## 6. Verifiche da fare prima di iniziare

Sul Pi, con Fantom e XR18 collegati all'hub:

```bash
aplay -l
cat /proc/asound/card*/stream0
aconnect -l
```

- **Nome ALSA dell'XR18** (mi aspetto qualcosa come `X18XR18`), da usare in `asound.conf`.
- **Canali in uscita** (riga `Channels:`, mi aspetto 18): con 2 canali resta solo l'opzione A.
- **Frequenza di campionamento** (44,1 o 48 kHz, impostata sul mixer): FluidSynth deve usare la stessa (`-r`), altrimenti il Pi ricampiona.
- **MIDI del Fantom** ancora visibile attraverso l'hub (`aconnect -l`).
- **CPU** con FluidSynth e il player di click insieme (vedi `docs/pi-measurement.md`).

Da chiarire con l'utente: se oggi l'USB dell'XR18 serve per registrare su un computer, con il Pi collegato quella porta non è più libera.
