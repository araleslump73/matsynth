# Taratura della Classica (guitard) sui campioni Meta Nylon

Sessione del 2026-12-13. Scopo: avvicinare la classica sintetica ai campioni veri, **nota per nota**, invece che su poche note
come nelle tarature precedenti (`tools/guitar_compare.py`, 7 note).

## Cosa c'e' di nuovo

| File | Cosa fa |
|---|---|
| `tools/guitar_meta_compare.py` | Confronto nota per nota: guitard contro i campioni Meta Nylon (45 note E2-B5 x 3 strati). |
| `tools/guitar_meta_tune.py` | Taratura automatica (ricerca a coordinate) sui float della struct `Tune`. |
| `home/matteo/guitar/guitard.cpp` | Nuovi: modo offline `dump`, `T.tilt[2]` (indici 62-63), `T.slopeTilt` (64), limite `fm >= 1.25*f0`, nuovi default di `T`, `kOutGain` 1.84, `kTouchGain[2]` 1.35. |

Non committato (al 2026-12-13). Gli altri file modificati nel repo (es. `audio_export.py`) non sono di questo lavoro.

## Cosa serve

- Campioni Meta Nylon (CC0, dal pacchetto Meta-open-sound `meta-nylon-guitar`): una cartella con gli `.ogg` e `map.sfz`
  (la sorgente era `.../scratchpad/shootout/meta/nylon`, 135 file = 45 note x 3 strati; lo scratchpad non e' durevole, rimetterla
  da Meta-open-sound se sparisce).
- Python con numpy, scipy, matplotlib (**senza `python -I`**: scipy e' nel site utente); `ffmpeg` per leggere gli ogg; `g++`.
- Per la build del Pi: Docker, cross-compilazione senza qemu (`bash home/matteo/guitar/build.sh`).

## Come si rifa

```bash
# 1. guitard per il PC (senza JACK)
g++ -O2 -DGUITAR_OFFLINE home/matteo/guitar/guitard.cpp -o OUT/guitar_test

# 2. confronto nota per nota (30 s). Scrive meta_report_TAG.txt, meta_data_TAG.json, meta_TAG.png
python3 tools/guitar_meta_compare.py --guitar-test OUT/guitar_test --meta CARTELLA_META_NYLON --out OUT/mc --tag base
#   --tune "indice=valore,..."  prova una taratura senza ricompilare (variabile GUITAR_TUNE)

# 3. i float di T in fila, come punto di partenza della taratura
OUT/guitar_test dump classical | python3 -c "import sys,json;print(json.dumps({l.split()[0]:float(l.split()[1]) for l in sys.stdin}))" > OUT/base.json

# 4. taratura (8 processi; ~10-40 s per valutazione, ~35 min per passo su tutti i parametri)
python3 tools/guitar_meta_tune.py --guitar-test OUT/guitar_test --meta CARTELLA_META_NYLON --out OUT/tune --base-values OUT/base.json --passes 4
#   --only 57,58,59,64   tara solo questi indici;  --start "62=0.5"  valore iniziale diverso
#   scrive OUT/tune/tune_best.txt (stringa GUITAR_TUNE) dopo ogni passo
```

Indici di `T` (float in fila): anchor 0-35 (9 per ancora: tau, gN, nMs, nFc, fc, click, body, ra, rp; ancore 0 = molto scuro,
1 = polpastrello, 2 = plettro leggero, 3 = plettro forte), touchB 36-41, beat 42-43, glide 44-45, lvl 46-48, t60 corde 49-54,
fret 55, detune 56, slope 57, fm 58-59, rampMs 60-61, tilt 62-63, slopeTilt 64.

## Come funziona il confronto

- Per ogni nota/strato: stessa nota con guitard (CC82 = 20 / 64 / 110 = dito / plettro leggero / plettro forte; velocity 30 / 64 / 110
  dentro le fasce dei tre strati Meta) e con il campione, poi le funzioni di `guitar_compare.py` (`analyse`): decadimento delle
  parziali 1-6, centroide a 0,05/0,5/1/2 s, spettro dell'attacco (30 ms), cassa, livello. Volume normalizzato sui primi 300 ms.
- Il livello e' confrontato col guadagno-velocity di Meta (`amp_veltrack=60`) ma **non entra nella taratura**: i volumi dei tocchi
  li ha regolati l'utente.
- Punteggio J della taratura: per ogni coppia strato x corda (18 gruppi) la **mediana** degli scarti (i campioni veri variano
  di +-40% da una presa all'altra: la mediana lascia solo l'errore sistematico) di centroide (4 istanti), decadimento, decadimento per
  parziale (tetto 1,5) e attacco/20. J e' solo un numero per l'ottimizzatore, non una misura di "bonta'".

## Risultati

- J: 20,2 (partenza) -> 15,5 (giro 1) -> 15,2 (giro 2, fermato) -> 14,7 (giro 3, con `slopeTilt`).
- Meglio: decadimento per corda (D era +39..53% troppo corta, ora +8%; G era -20..-27%, ora +3%); Mi alta ancora -17..-21%.
- Dinamica timbrica (rapporto di centroide vel 120/40) uguale o migliore, tranne il plettro sulle note acute (nota 69: 1,89 -> 1,46).
  Controllare sempre questo dopo una taratura: nel 12-12 un tocco senza dinamica fu respinto dall'utente.
- Il livello scende di ~2 dB con la taratura: compensato con `kOutGain` 1.45 -> 1.84.

## Trappole incontrate

- L'ottimizzatore ha messo `fm[1]` ~1066 Hz: sopra ~1 kHz il filtro di perdita aveva il taglio sotto la fondamentale e
  l'intonazione sbandava (+7,7 cent a E6, soglia 3). I campioni arrivano solo a B5, quindi non lo vedeva. Rimedio nel codice:
  `fm >= 1.25*f0k`. **Dopo ogni taratura far girare `guitar_test tune classical`** (soglia 3 cent) e `level` (nota peggiore < 4 dB),
  `strum`, `cpu`.
- Con la taratura il plettro forte usciva +4,6 dB sulla nota 64: `kTouchGain[2]` 1.5 -> 1.35.
- Il confronto per nota e' rumoroso (presa per presa): giudicare dalle mediane per corda, non dalla singola nota.
- Una modifica di `guitard.cpp` va compilata anche per il Pi (`build.sh`); `deploy-pi.sh` NON copia i binari. Per aggiornare solo
  guitard: `scp` come `guitard.new`, `mv`, poi far ripartire il processo (scegliere un altro strumento e di nuovo Chitarra
  dall'app). Niente backup (regola dell'utente dal 2026-12-09). Non usare `deploy-pi.sh` se il repo ha modifiche non tue.

## Problema aperto (non risolto)

Errore **di registro** nel centroide: corde basse (E2, A, D) circa **-26%** (troppo scure), Si e Mi acuta circa **+20%**.
- Plettro sulle corde basse: dal 0,5 s il centroide e' ~meta' del vero (E2: 230 contro 430 Hz): mancano parziali medio-alte sostenute.
- Mi alta e Si: a 1-2 s il centroide e' 1,9-2,4 volte il vero: le parziali alte (5-6) decadono troppo piano (-60..-86%).
- `tilt` (brillantezza dell'attacco) non lo corregge; `slopeTilt` (perdita alta per registro) poco (J 15,06 -> 14,72).
- Ipotesi **non verificata**: nei campioni veri le corde basse hanno energia sostenuta a 200-500 Hz (risonanza di cassa) che il
  modello non produce. Primo passo: confrontare lo spettro a 1 s per terzi d'ottava (200-500 Hz) tra guitard e Meta sulle corde
  basse; poi, se confermato, aggiungere una risonanza di cassa sostenuta (non solo nell'eccitazione) in `guitard.cpp`.
- L'utente ha scelto di fermarsi qui (2026-12-13); riprendere solo su sua richiesta.

## Stato sul Pi (2026-12-13, 19:17)

`/home/matteo/guitar/guitard` = taratura completa giro 3 (hash `43a77c94d1415874`); installato dopo il deploy dell'app dell'utente
senza sovrascriverlo. L'utente non ha ancora ascoltato il giro 3 (aveva approvato a orecchio il "dopo" del giro 2).
