# Tempi (metri) liberi in MatSynth: spiegazione, implicazioni e piano

## Contesto

Oggi MatSynth accetta solo **4/4 e 3/4** (`beats_per_measure` in {3,4}, denominatore fisso a 4). Matteo vuole impostare il tempo liberamente (es. 5/4, 6/8, 7/8, 12/8) senza rompere drummer, tracce audio, click e progetti salvati. Questo documento spiega in parole semplici cosa vuol dire, cosa cambia in ogni parte dell'app e propone un percorso a fasi.

---

## 1. I tempi in parole semplici

Un tempo si scrive **N/D**:
- **N** (sopra) = quante pulsazioni ci sono in una battuta;
- **D** (sotto) = che "taglia" ha ogni pulsazione: **4 = quarto** (semiminima), **8 = ottavo** (croma, metà di un quarto), 2 = metà nota.

| Tempo | Come si conta | Durata battuta (in quarti) | Esempio di sensazione |
|---|---|---|---|
| 4/4 | **1** 2 3 4 | 4 | rock, pop: quasi tutto |
| 3/4 | **1** 2 3 | 3 | valzer |
| 2/4 | **1** 2 | 2 | marcia, polka |
| 5/4 | **1** 2 3 **4** 5 (3+2) | 5 | "zoppo" lungo |
| 6/8 | **1** 2 3 **4** 5 6 | 3 | due "passi" da tre: ballad, tarantella |
| 12/8 | **1**2 3 **4**5 6 **7**8 9 **10**11 12 | 6 | blues lento / shuffle "vero" |
| 7/8 | **1** 2 **3** 4 **5** 6 7 (2+2+3) | 3,5 | balcanico, prog: "inciampa" |

Formula unica: **durata battuta in quarti = N × 4 / D**. Nei tempi in /8 le pulsazioni si raggruppano a gruppi di 2 o 3 (i "raggruppamenti", es. 7/8 = 2+2+3): servono al click per accentare e al batterista per sapere dove mettere cassa e rullante.

## 2. La buona notizia: come ragiona oggi MatSynth

Tutto il motore conta in **quarti** (`docs/contracts.md §1.2`: "un beat = una semiminima"), e il **BPM = quarti al minuto**. Le note sono salvate in quarti, le clip audio in **secondi** (`audio_tracks.py:7-10`), loop, export audio e sincronizzazione Mug-73 sono in quarti o secondi.

Conseguenza: **cambiare tempo non sposta nessuna nota né nessun campione audio.** Cambia solo:
1. dove cadono le stanghette delle battute (righello, griglia, posizione "battuta.tempo");
2. cosa suona il click (quante pulsazioni, quali accentate);
3. cosa suona il batterista.

**Scelta di progetto:** il BPM resta "quarti al minuto" anche in 6/8 o 7/8 (così nulla di salvato cambia significato). Accanto al BPM si mostra "♩ = 120" per chiarezza.

## 3. Implicazioni per area

| Area | Cosa cambia | Rischio |
|---|---|---|
| Campioni / tracce audio | Niente: sono in secondi, il metro non li tocca | nullo |
| Export audio, Mug-73, loop | Niente (secondi o quarti) | nullo |
| Note MIDI già registrate | Restano dove sono; cambia solo come vengono "lette" in battute | nullo |
| Click e preconteggio | Deve contare le pulsazioni del metro (ottavi in /8) e accentare inizio battuta e inizio gruppo | basso |
| Righello, griglia, posizione, editor | Oggi assumono battute di 3 o 4 quarti interi; il 7/8 dura 3,5 quarti → va calcolato con la formula | medio (molti punti, ma tutti meccanici) |
| Salvataggio progetti/scene | Nuovo campo opzionale; i progetti vecchi si aprono uguali | basso se fatto come sotto |
| Import/export MIDI | Oggi un file 6/8 viene convertito a 4/4; potrà essere importato col suo tempo | basso |
| **Batterista** | Pattern scritti a mano solo per 4/4 e 3/4 (più un "6/8" che in realtà è già un 3/4 da sei ottavi); fill solo da 1, 2, 4 quarti; molta logica usa battute di quarti interi | **alto** |

---

## 4. Piano raccomandato (a fasi, 4/4 e 3/4 restano identici a oggi)

**Decisioni di Matteo:**
- Si procede a fasi: ora si implementa solo la **Fase 1**; la Fase 2 (batterista su tutti i tempi) si fa in un secondo momento.
- Nei tempi in /8 il click suona **ogni ottavo**, con l'accento sull'1 e sugli inizi dei gruppi.

### Fase 1: fondamenta (metro libero ovunque, batterista solo sui tempi che già conosce)

**1.1 Modello unico del metro**
- Nuovo modulo Python `home/matteo/matsynth_web/meter.py`: `normalize(num, den, groups)`, `bar_beats()` (N×4/D), `pulse_beats()` (4/D), `default_groups()` (/8: multipli di 3 → gruppi da 3; altrimenti 2+…+3), `pulse_accent(i)` (0 = inizio battuta, 1 = inizio gruppo, 2 = altro).
- Validi: N 1..16, D ∈ {2, 4, 8, 16}; gruppi opzionali che sommano a N.
- Stesso helper lato client in `static/js/units.js` (unico posto, come già per le etichette snap).

**1.2 Motore e API** (`daw_recorder.py`, `app.py`)
- Nuovi attributi `beat_unit` (default 4) e `beat_groups` (default None = automatici); `beats_per_measure` resta il numeratore (compatibilità).
- `set_time_signature(num, den=4, groups=None)` usa `meter.normalize` al posto di `not in (3, 4)` (`daw_recorder.py:2486`).
- Route `/api/daw/time_signature` accetta `beat_unit` e `groups` opzionali (client vecchi continuano a funzionare).
- `get_state`, `daw_tick`, note map, density aggiungono `beat_unit`, `beat_groups`, `bar_beats`.
- Sostituire il numeratore con `bar_beats` dove serve la durata: `_clip_free_notes` (`:461`), fallback "4 battute" (`:3653`, `:3684`).
- Snapshot undo: la tupla `transport` (`:1362`, `:1431`) include anche den e gruppi.

**1.3 Click e preconteggio** (`daw_recorder.py:_metronome_loop` ~3752, `_count_in_run` ~727)
- Un click per pulsazione (durata = `beat_duration × 4/D`): in /4 identico a oggi.
- Inizio battuta → nota accento (76); inizio gruppo → nota normale (77) piena; altre pulsazioni → 77 a velocity più bassa.
- Preconteggio: in /4 opzioni invariate; in /8 l'interfaccia offre "1 battuta / 2 battute" e la validazione in `app.py:1451` accetta multipli di pulsazione (anche 3,5).

**1.4 Salvataggio** (`project_store.py:326-329`, `:516-519`, `:684`, `:734`; `daw_recorder.py:4553`, `:4606`, `:4630`)
- `beat_unit` e `beat_groups` chiavi **opzionali**, scritte solo se diverse dal default → i progetti in 4/4 e 3/4 restano byte-identici e leggibili anche dalla versione vecchia.
- Aggiornare `docs/schemas/project_v1.json`, `invalid_cases.json`, `docs/contracts.md` §1.2, scene e progetto.

**1.5 MIDI** (`daw_recorder.py:4257`, `:4375-4400`)
- Export scrive numeratore e denominatore veri.
- Import: un solo metro valido → importato così com'è; più metri nello stesso file → conversione come oggi (si tiene il primo).

**1.6 Interfaccia**
- `units.js`: `beatsToBBT` diventa battuta.pulsazione.sedicesimo calcolato col metro.
- Righello e griglia a passo di pulsazione con rilevamento battuta per indice intero (niente modulo su float): `studio_model.js:109-168`, `midi_editor.js:351, 429, 506, 679`, `studio.js:428` (`--st-measure`/`--st-beat`), `auto_lane.js:667`, `studio_drums.js:50`.
- Selettore `#st-meter` (`templates/index.html:100`): elenco di tempi comuni (2/4, 3/4, 4/4, 5/4, 6/8, 7/8, 9/8, 12/8) + "Altro…" (numeratore e denominatore liberi); chip `N/D` (`studio.js:589` oggi scrive fisso `/4`); etichette in `static/lang/en.json` e `it.json`.

**1.7 Batterista in fase 1** (`drummer.py:593`, `drummer_clips.py:109`, `studio_drums.js:50`, `drum_db.py:409`)
- Le tre copie di `3 if bpm == 3 else 4` diventano un'unica funzione `drum_meter(meter)` che dice "come suonare" o "non supportato".
- Supportati: 4/4, 3/4 (invariati), 2/2 (materiale 4/4), **6/8** (usa le famiglie `sixeight`/`afro68` già esistenti, che sono già battute da 3 quarti).
- Altri tempi: pulsante "Aggiungi batterista" disattivato con messaggio; le clip batteria esistenti **non vengono rigenerate** (restano com'erano) e tornano a seguire il brano appena si torna a un tempo supportato.

### Fase 2: batterista per tutti i tempi (fatta)

Stato: `drummer.drum_meter` restituisce una `DrumShape` per ogni metro con almeno due pulsazioni (contracts.md, sezione batterista). Rispetto al piano: nei /8 dritti piatti e ghost restano sulle crome (al doppio l'hi-hat a sedicesimi sarebbe troppo fitto) e cassa/rullante vanno sui sedicesimi solo con groove complessi; nei /8 composti gli stili dritti suonano la loro famiglia in 6/8 riletta in terzine; il wrapper e' `drummer.generate_in`, `drummer_clips.py` riscala la musica ascoltata.

- **Tempi in /4 con N qualsiasi** (2, 5, 6, 7…): battuta costruita "a mattoncini" da gruppi di 2, 3 o 4 quarti, riusando il materiale esistente (4 = groove 4/4 dello stile, 3 = famiglia valzer dello stile, 2 = mezza battuta 4/4). Da generalizzare i rami `bar_len == 4` (`drummer.py:318, 340`; `drum_db.py:253, 267`).
- **Tempi in /8 per riscalatura**: il batterista genera in un tempo "equivalente" e poi riscala le posizioni, così il suo motore vede sempre battute di quarti interi:
  - /8 "dritti" (5/8, 7/8, 11/8) → generati come N/4 a BPM doppio, posizioni × 0,5;
  - /8 "composti" (9/8, 12/8) → generati come (N/3)/4 con terzine a BPM ÷ 1,5, posizioni × 1,5 (il 12/8 diventa il vero shuffle dei blues/jazz già presenti).
  - L'umanizzazione in millisecondi resta corretta passando il BPM virtuale (`drummer.py:782-795`). Il wrapper vive in `drummer_clips.py`, che riscala anche le note degli altri strumenti per `drum_follow.build`.
- Fill, intro e finali: già filtrati per lunghezza della battuta (`drum_db.py:155-168`); da verificare intro e finali con battute da 2, 5, 7.

### Fase 3 (facoltativa)
- Editor dei raggruppamenti (7/8 = 2+2+3 oppure 3+2+2).
- Swing di quantizzazione calcolato dall'inizio della battuta (oggi in 7/8 sposterebbe i "1" delle battute dispari: `daw_recorder.py:1841-1865`, `editor_model.js:256`).
- Snap "battuta"; BPM mostrato anche nell'unità di pulsazione.

---

## 5. Verifica

- Python: `python -m pytest tests/` (in particolare `test_drummer*.py`, `test_persistence_*.py`, `test_full_recall.py`, `test_routing.py` per il click, `test_studio_app.py` per il preconteggio).
- JS: `node --test tests/js` (`units.test.js` per battuta.pulsazione, `studio.test.js` per righello e selettore).
- Nuovi test:
  - `meter.py`: normalize, durata, gruppi automatici;
  - click: 6/8 → 6 click con accenti 1 e 4; 7/8 → accenti 1, 3, 5;
  - progetto 4/4 e 3/4 salvato identico a prima; progetto 7/8 andata e ritorno;
  - import di un MIDI 6/8 senza conversione;
  - batterista: tempo non supportato → nessuna rigenerazione.
- Aggiornare i test che fissano il comportamento attuale: `test_persistence_daw.py:344-358` e `test_persistence_app.py:917-927` (6/8 oggi convertito a 4/4).
- Sul Pi: deploy, impostare 7/8 con il click e ascoltare gli accenti; aprire un progetto vecchio in 4/4 e verificare che sia identico; aggiungere il batterista in 6/8.
