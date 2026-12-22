# Band dal vivo 2: prompt per una nuova sessione

Prompt pronto da incollare in una nuova sessione di Claude Code (scritto il 2026-12-22, dopo le risposte legate
all'accordo e il menu batteria Segue me / Da sola).

```
Lavoriamo sulla "Band dal vivo" di MatSynth (band_player.py, chord_live.py, bassist.py, comper.py,
phrase_answer.py, static/js/band.js, templates/partials/live.html, static/css/band.css; piano storico in
docs/proposte/band-dal-vivo.md). Lo stato attuale è installato sul Pi ma NON committato (ramo matdrum).
Segui CLAUDE.md: dividi il lavoro fra subagenti (opus per la logica musicale e in tempo reale delicata,
sonnet per codice ben specificato e UI, haiku per test, bench e stringhe); a te restano progetto e revisione finale.
Parti in plan mode: esplora, fammi le domande che servono, poi un piano unico con le priorità.
Ragiona da ingegnere del suono + programmatore + UI/UX: le mie sono idee, decidi tu come realizzarle al meglio,
veloci sul Pi Zero 2 W e comode col dito.

IL PI È TUO: puoi usarlo quando vuoi (ssh matsynth, web sulla porta 5000). Puoi installare, riavviare, suonare,
registrare sessioni, fare quello che serve. Per confrontare fai più sessioni, anche più di una per ogni stile/genere
e metro, e confrontale. Unica regola: sul Pi c'è adesso un mio pezzettino registrato con la band, nello Studio,
forse non salvato. Prima del primo riavvio controlla /api/daw/state e salvalo come progetto (non sovrascrivere
niente di mio). Fai le tue prove in progetti separati e alla fine riapri il mio. Il riavvio di matsynth.service
cancella la sessione non salvata.

1. Bench sul Pi: lancia tools/band_bench.py sul Pi (anche con --xrun-url) e riporta jitter, CPU, RAM, xrun.

2. Batteria della band contro batterista: ho registrato con la band, poi ho sostituito la batteria con una clip del
   batterista (drummer.py + drum_follow.py, "Segui" sulle tracce) e quella del batterista è molto più bella e segue
   meglio in molti punti. Analizza il mio pezzo e le sessioni che registri tu: confronta cosa fa la band (genera una
   battuta avanti, SongContext dal vivo ridotto, drum_mode follow/own) con il batterista che vede tutto il brano
   (tail, busy, stacchi, colpi d'insieme, basso, energia). Porta nella band tutto quello che si può stimare dal vivo
   senza vedere il futuro, e dimmi cosa non si può e perché.

3. La band diventa un tab suo, allo stesso livello di Live, Studio, Patchbay e Map (oggi sta dentro Live).

4. Basso: oltre agli stili (walk, octave, ...) un'opzione "fraseggio" che cambia con il metro (anche dispari e a
   impulsi) e con il genere/stile della batteria: frasi da 2/4 battute, riempimenti a fine frase, approcci cromatici.
   Scrivi i fraseggi una volta, relativi a un accordo (gradi/intervalli, ritmo, ruoli), e trasportali sugli altri
   accordi e tipi di accordo senza riscriverli. Fai tantissime variazioni, scelte in modo che non si ripeta.

5. Pad: è troppo statico, sembra solo "fare gli accordi". Dagli movimento (voicing che si muovono, note interne che
   si spostano, dinamica che respira con sezione ed energia, ritmo leggero secondo lo stile) e tantissime
   variazioni, come per il basso.

6. Suono delle frasi della band (risposta e invenzione): oggi è fisso (flauto, BAND_ANSWER_PROGRAM in app.py).
   Proponi buoni suoni lead e pianoforti come predefiniti, ma fammi anche scegliere: dai SoundFont caricati, dai
   nostri motori (DX7, epiano, Solina, amsynth, ...) o prendendo il suono da una traccia esistente. Vale anche per il
   suono del pad/piano della band, se ha senso.

7. Riconoscimento accordi (chord_live.py): basati soprattutto sulla mano destra, centrando l'accordo principale.
   Oggi basta una piccola variazione per far sembrare diverso l'accordo: rendilo stabile (accordo di base più
   abbellimenti, isteresi), senza ritardare i cambi veri.

Verifica: test (da tests/, con /usr/bin/python3 -m unittest, la .venv è vuota; node --test tests/js), bench sul PC
e sul Pi, sessioni di confronto registrate sul Pi, screenshot del nuovo tab. Deploy con deploy-pi.sh.
Nota: test_drummer_bricks ...test_styles_sound_different_in_seven_eight fallisce già da prima (32 stili diversi
su 33 in 7/8): segnalalo, non è legato alla band.
```
