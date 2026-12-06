# Handoff `traccia-tempo`

Stato: SCRITTA, non committata, non provata sul Pi. Riferimenti:
- proposta: `docs/proposte/traccia-tempo.md`
- `docs/contracts.md`: 1.2, progetto `transport.tempo`, "Cambio di tempo con l'audio", 7.2

## Cosa c'e'

**Tempo map** (`tempo_map.py`, `static/js/tempo_map.js`): gradini `[{beat, bpm}]` con conversioni esatte `b2s`/`s2b`. Con un solo gradino i risultati sono identici, bit per bit, a quelli di prima.

**DAW** (`daw_recorder.py`):
- `self.tempo` (TempoMap) e `self.tempo_track`. `bpm` diventa una proprieta' di sola lettura (tempo a beat 0) e `beat_duration` non esiste piu'.
- Usano la map: Record, scheduler e loop, chiave della cache degli eventi, seek, metronomo, preconteggio, durate, `song_end_seconds`.
- `set_tempo_map(map, track_on, audio=keep|anchor)`: un livello di annulla. Lo snapshot `transport` porta map e traccia.
- `set_bpm` con la traccia scala i gradini.
- Import ed export MIDI con la tempo map; sessione e progetto con `tempo`; le scene azzerano la map solo a Studio vuoto.
- `get_state.tempo`.

**Audio** (`audio_tracks.py`, `audio_fx.py`):
- Al posto di `file_spans`/`span_of`/`stretch_clip`: `chains`, `warp_plan`, `tempo_renders`, `stretch_clips`, `anchor_clips`, `audio_apply_tempo_map`.
- `AudioFx.start_tempo(old_map, new_map, track_on, before, renders)` rende tratto per tratto (`piece_args`, `piece_frames`) e concatena.

**Route** (`app.py`):
- `_tempo_change` e' comune a `POST /api/daw/bpm` (con `audio: anchor` in piu'), `PUT /api/daw/tempo` e `POST /api/daw/tempo/track`.
- Mug-73 riceve il tempo e il battito alla posizione.

**Pagina**:
- `studio_tempo.js` (nuovo): riga Tempo sotto il righello, con `auto_lane.js` attaccato. Gli agganci facoltativi dell'host sono `ctrlName`, `replace`, `send`, piu' `setPoints` in `attach`.
- Modulo dei valori precisi in `studio_tempo.js` (`parsePos`, `formPoints`, `withoutStep`, puri e testati): cambio netto, rampa, modifica/spostamento/eliminazione del gradino toccato.
- `studio_audio.js`: scelta Tempo in "+ Traccia", `chooseTempo` con 3 scelte, waveform con la map.
- Posizione in battiti con la map in `studio_model.positionBeats`, `midi_editor.posBeat`, `live.js`.
- Chip BPM, `studio.css`, `audio.css`, testi it/en.

## Verifica

| Cosa | Esito |
| --- | --- |
| `python -m unittest discover -s tests -p "test_*.py"` | **Verificato**: 687 OK, di cui nuovi `test_tempo_map.py`, `test_tempo_daw.py`, i casi tempo in `test_audio_tracks.py`, `test_audio_fx.py` e `test_persistence_daw.py` |
| `node --test tests/js` | **Verificato**: 269 OK, nuovo `tests/js/tempo_map.test.js` |
| Riga Tempo nel DOM (jsdom, moduli veri, host finto): rampa con la Linea, popup, PUT, togli traccia, "+ Traccia" | **Verificato** fuori dal repo: prova di fumo, non un test della suite |
| sox vero (argomenti `trim ...s`, `tempo`, concatenazione) | da verificare: sox non c'e' sul PC di sviluppo e Docker non era accessibile |
| Browser vero, Pi (tempi, RAM, giunture, xrun, Mug-73) | da verificare su hardware/browser |
