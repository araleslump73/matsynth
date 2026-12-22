# Band dal vivo 2: piano e contratti fra i moduli (2026-12-22)

Richiesta: docs/proposte/band-dal-vivo-2-prompt.md. Stato di partenza: band dal vivo (fasi A-E) installata sul Pi,
non committata (ramo matdrum). Codice: `band_player.py` (thread che suona + band-gen), `chord_live.py`,
`bassist.py`, `comper.py`, `phrase_answer.py`, `band_learn.py`, `static/js/band.js`, `static/css/band.css`,
pannello oggi in `templates/partials/live.html` (sezione `#bd-band`), API in `app.py` (`/api/band/live`,
`/api/band/learn`, `/api/band/bench`).

Regole per tutti: niente processi nuovi, niente RAM inutile (Pi Zero 2 W), il thread che suona fa solo dict e
confronti (il calcolo sta in band-gen), tutto comodo col dito. Test da `tests/` con `/usr/bin/python3 -m unittest`
(la .venv e' vuota), JS con `node --test tests/js`. Non committare, non installare sul Pi.
`test_drummer_bricks ...test_styles_sound_different_in_seven_eight` fallisce gia' da prima: ignorarlo.

## Correzione gia' fatta (Fase E)

`jam_tracks` produceva eventi `bytes`: "Salva come" falliva (`lista di byte attesa`), il pezzo dell'utente sul Pi
non si poteva salvare. Ora liste di byte (`band_player.jam_tracks`, `daw_recorder.add_jam`) + test di regressione.
Il pezzo dell'utente e' salvato come MIDI sul Pi (`midi/jam_band_2212_salvata_da_claude.mid`) e in
`~/claude_backup/` (piu' lo stato, con le impostazioni del batterista sulla traccia 10).

## Ondata 1 (in parallelo, file separati)

### 1. Accordi stabili — `chord_live.py` (opus)
API pubblica invariata (`ChordTracker.note_on/note_off/set_pedal/ready/update/current/last_on`, `Chord`,
`same_chord`, `FAMILY`, `WINDOW_S`, `chord_name`). Dentro: peso soprattutto alla mano destra (stima dinamica del
punto di divisione fra le mani: la sinistra da' il basso), accordo di BASE + abbellimenti (9, 11, 13, 6, sus di
passaggio non cambiano accordo), isteresi sul nome mostrato; i cambi veri non devono ritardare (il caso "accordo
in ritardo -> basso corretto" resta <= 15 ms). Misura sul suonato vero: traccia "Tastiera" di
`~/matsynth_claude_backup/jam_band_2212_salvata_da_claude.mid` (cambi al minuto, sfarfallii < 1 movimento, prima/dopo).

### 2. Basso a fraseggio — `bass_phrases.py` nuovo + `bassist.py` (opus)
Nuovo stile `'phrase'` in `bassist.STYLES`. Frasi scritte UNA volta, relative all'accordo (ruoli: root, third,
fifth, seventh, octave, gradi di scala, approccio cromatico/diatonico verso la fondamentale del movimento dopo,
nota di passaggio), ritmo in frazioni del movimento/gruppo, durate, accenti; trasportate su ogni accordo e tipo
(minore, settima, sus, dim...) da `bassist.resolve` (che si estende con i ruoli nuovi). Frasi da 2 e 4 battute,
riempimento a fine frase, famiglie per genere/stile della batteria (mappa da `drummer.STYLES`), metro qualsiasi
anche dispari e a impulsi (`beats_q` / gruppi). Tantissime variazioni, scelte senza ripetersi.
`plan_bar(style, chord, next_chord, chord_age_beats, bar_q, beats_q, kick_beats, prev_note, rng, intensity,
bar_index=0, drum_style='rock', section='verse', history=None)`: i nuovi argomenti hanno valori predefiniti
(compatibile). `history` = oggetto opaco del modulo (es. `bass_phrases.History()`) tenuto da band-gen.

### 3. Pad che si muove — `comper.py` (opus)
`comper.plan_bar('pad', chord, prev_voicing, style, intensity, rng, beats_q, bar_q, ..., bar_index=0,
section='verse', history=None)` -> eventi per battuta `[(beat_q, kind, data)]` con kind:
- `'move'`, data = (variante,): voicing alternativo dello STESSO accordo (note interne che si spostano: 9-1,
  sus4-3, 6-5, 7-8, giro di rivolto, apertura/chiusura) risolto all'invio da
  `comper.pad_variant(chord, prev_voicing, variant, low, high) -> (voicing, offs, ons)` (legato: solo note che cambiano);
- `'hit'`, data = (dur_q, vel): riattacco ritmico leggero secondo lo stile (reggae, funk, 6/8, ballad tenuto...);
- `'expr'`, data = (valore 0-127,): CC11 che respira con sezione ed energia (rampa: piu' eventi).
Tantissime variazioni senza ripetersi, come il basso. `pad_change` resta (cambio d'accordo legato).

### 4. Batteria dal vivo contro batterista — `band_context.py` nuovo + `tools/band_vs_drummer.py` (opus)
Analisi del pezzo dell'utente (MIDI sopra: tastiera + basso della band + batteria del batterista su tutto il
brano) e di simulazioni della band sulla stessa tastiera. `band_context.py`: stimatori dal vivo, senza futuro,
leggeri, per riempire il `SongContext` della battuta che band-gen genera: energia media della sessione (al posto di
REF_ENERGY fisso), tail/busy migliori, colpi d'insieme e stacchi previsti dalla ripetizione di frase (4/8 battute
prima), basso della band come `bar_bass`/`has_bass`, reazione a uno stacco suonato adesso. Report: cosa si porta,
cosa no e perche'. Nessuna modifica a `band_player.py` (integrazione in ondata 2).

### 5. Suoni della band — `app.py` (sonnet)
`_band_cfg['sounds'] = {'answer': spec, 'inst': spec, 'bass': spec}`; spec:
`{'kind': 'gm', 'bank': int, 'program': int}` | `{'kind': 'track', 'track': int}` (copia destinazione + suono della
parte di quella traccia) | `{'kind': 'engine', 'alias': str}` (motore nostro: DX7, epiano, Solina, amsynth...).
`null` = predefinito di oggi. La band prende una parte libera, salva la parte INTERA e la rimette al rilascio.
`GET /api/band/sounds` -> `{'presets': {'answer': [...], 'inst': [...], 'bass': [...]}, 'soundfont': [...],
'engines': [...], 'tracks': [...]}` (preset = `{id, kind, bank, program, label_key}`); `POST /api/band/live
{sounds: {...}}` valida e, a band accesa, cambia subito il suono della parte.

### 6. Tab Band — UI (sonnet)
Scheda di primo livello `data-page-target="band"` accanto a Suona/Studio/Patchbay/Mappa (riordinabile come le
altre), pannello spostato da `live.html` a `templates/partials/band.html`, layout a pagina intera, wow (glow,
pulsazione sul movimento), comodo col dito. Opzioni nuove: stile basso `phrase`, scelta suoni (contratto 5).

## Ondata 2
Integrazione in `band_player.py` (+ passaggio parametri in `app.py`): basso a fraseggio (indice di battuta,
stile batteria, sezione, history in band-gen), pad con eventi `move/hit/expr`, `band_context` nel `_context`,
stato per il pannello. Poi bench su PC e Pi, sessioni di confronto sul Pi, deploy.

## Analisi batteria band vs batterista
Pezzo del 22-12 (100 BPM, 4/4, 107 battute: tastiera 1731 note, basso della band 501, batteria della clip
batterista "marco", rock, Segui auto). Strumento: `tools/band_vs_drummer.py` (rifa' il SongContext del brano intero
come l'app, rigenera la clip — 1685/1698 note uguali al MIDI — e simula la band dal vivo con orologio finto sulla
stessa tastiera). Stimatori nuovi: `home/matteo/matsynth_web/band_context.py` (`LiveContext`), test in
`tests/test_band_context.py`.

**Perche' la clip del batterista suona meglio.** Rigenerando la clip battuta per battuta, sostituendo UN campo del
contesto del brano intero con quello che la band sa dal vivo, la batteria si allontana dalla clip (0 = uguale; il
pavimento, cioe' battuta per battuta con tutto il brano, e' 0,151):

| campo dal vivo al posto del brano intero | band oggi | con band_context |
|---|---|---|
| cambi di sezione (fill d'ingresso + crash all'arrivo) | 0,227 | 0,223 |
| energia della battuta e media del brano (forza) | 0,202 | 0,193 |
| colpi d'insieme (crash + cassa sui miei accordi forti, 47 nel pezzo) | 0,189 | 0,189 |
| tail (dove la melodia respira: fill si/no, lunghezza) | 0,160 | 0,160 |
| basso (cassa sugli attacchi del basso) | 0,153 | 0,152 |
| ritornelli (ride: "marco" non lo usa) | 0,151 | 0,151 |

Tutta la band: distanza dalla clip 0,346 oggi, 0,321 con band_context, 0,294 con band_context e senza le
impostazioni di sezione della band (forza decisa solo dal contesto, come fa il batterista). Fill: la clip ne ha
17, la band 7 oggi, 10 dopo; crash 59 contro 17.

**Il contesto, campo per campo (band oggi -> con band_context, contro il brano intero):** errore energia per
battuta 0,24 -> 0,18; forza del batterista 0,113 -> 0,067 (stesso livello pp..ff nel 59% -> 79% delle battute);
tail nella classe giusta 68% -> 70%; cambi di sezione presi/falsi/persi 0/2/20 -> 5/4/15; ritornelli giusti
58% -> 78%; basso (passi uguali) 0,01 -> 0,86; colpi d'insieme 0/0/47 -> 0/0/47 (previsione spenta, vedi sotto).
L'energia media assoluta e' peggiore (0,04 -> 0,10: il vecchio 0,6 fisso per caso era vicino allo 0,64 del pezzo),
ma quello che conta per la forza e' la differenza fra frase e media, che ora sono nella stessa scala.
Costo: `fill_context` ~0,1 ms per battuta sul PC scarico (0,7 ms con la macchina carica), `note_on` < 1 us.

| cosa | si porta nella band? | come / perche' no |
|---|---|---|
| energia per battuta | si' | stessa formula di drum_follow sulle note suonate (pedale e basso della band compresi), scala = 90-esimo percentile delle battute finite finora |
| energia media | si' | media scorrevole della sessione al posto di REF_ENERGY |
| energia della frase da 4 | in parte | il batterista media anche le battute FUTURE della frase; dal vivo sono previste dalle ultime due finite |
| tail / busy | si' (poco guadagno) | mediana pesata di b-4, b-8, b-2; la b-1 non e' ancora suonata quando si genera la b. busy drummer.py non lo legge |
| basso | si' | la band conosce il suo basso: piano della battuta (se pianificato prima) o della precedente |
| ritornelli (lifted) | si' | cambi riconosciuti a posteriori (stessa misura di drum_follow, visibili 2 battute dopo) + sezione sopra la media |
| cambi di sezione | quasi no | drum_follow confronta le 2 battute DOPO con le 2 prima: alla generazione della b servirebbero la b+1 e la b+2, cioe' 2-3 battute di futuro. Si prevedono solo dalla forma (cambio 8 e 16 battute prima): 5 presi su 20, 4 falsi. E' il campo che pesa di piu' |
| colpi d'insieme | no (spento) | li decido io mentre suono. Per ripetizione (4 battute prima) 8 giusti e 35 falsi, con 4 e 8 prima 2 e 6: un crash sbagliato si sente piu' di uno mancato. Resta acceso solo se c'e' a -4, -8 e -16 (riff ripetuti). In reazione arriverebbe tardi (flam sul mio accordo) |
| stacchi | in parte | previsti se c'erano 4 e 8 battute prima; se no reazione: accordo di 3+ note lasciato entro 1,6 movimenti e poi silenzio di tastiera e pedale per 0,5 movimenti (`stop_poll`). Il batterista tace SUL colpo, la band 0,5 movimenti dopo il rilascio. Nel pezzo non ce ne sono (0 segnalazioni false) |
| vuoti | no | il batterista prepara la ripresa sapendo quando arriva |
| finale | no (non serve) | la band ha il suo finale (auto_stop, pad Finale) |

**Sezioni automatiche.** Usare lo spostamento di energia di band_context (`shift()`) invece di `_live_shift` per
scegliere strofa/ritornello non migliora (56% contro 58% di battute d'accordo coi ritornelli del brano): la scelta e'
fatta 2 battute prima con battute di 3-4 battute fa, il ritardo e' strutturale. Meglio lasciare `_live_shift` per le
sezioni e passare al batterista il contesto di band_context.

**Generare piu' tardi** (a meta' della battuta prima) non cambia niente: band_context usa solo battute finite.

## Esito (2026-12-22 sera, sul Pi, non committato)

- **Dinamica dal tocco** (`_touch`, `_part_energy`, `_dyn`, `_expr_now` in band_player): la prima taratura era esagerata (l'utente:
  "si alzavano e abbassavano troppo"). Suonando normale (forza 52-92, ascolto 0,7) il livello per battuta andava su e giu' di
  10 dB sul basso e 19 sul pad; ora 4 e 8 (batteria 9 -> 3, risposta 11 -> 4,5). Tocco = media lenta, circa una battuta.
  Rock pp/mf/ff: batteria 68/80/92, basso 74/84/96, pad 24/28/33. Misure: `tools/band_dynamics.py`, anche `--umano`.
- **Registro del basso**: HIGH 52, REST 40, GRAVITY 1,1, JUMP_TOP 48. Fraseggio sopra Do3: 2-4% (era 13%). Test `RegisterTest`.
- **Volume per striscia**: `/api/band/volume`, e' il CC7 della parte (batteria = traccia 10); ricordato anche a band spenta.
- **Rullo della risposta**: posto fisso, le strisce non cambiano altezza.
- **Tempi sul Pi** (sessioni da 70 s): scarto p99 3,5-4,2 ms, massimo 10-15 ms: SOPRA i limiti scelti (3 / 8), ritardi isolati,
  quasi sempre vicino a un cambio d'accordo. CPU 13-22%, memoria app 82 MB.
- **Non provati col codice nuovo**: DX7/Solina (prova interrotta), 5/4, 12/8, sessione lunga (interrotta).
- **Limite noto**: con le 16 tracce piene, spegnere la band perde le parti della jam senza posto (batteria se la 10 e' occupata,
  tastiera se non c'e' una parte libera).
