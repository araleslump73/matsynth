# Proposta: mappa Collegamenti modificabile

Stato: **proposta del 2026-12-03, con le scelte della sezione 7; non implementata.**

## 1. Obiettivo

La finestra **Collegamenti** oggi mostra il percorso ingressi → tracce → suono → uscite, ma è in sola lettura: toccando un nodo si apre un'altra schermata. L'obiettivo è **cambiare i collegamenti direttamente sulla mappa**, con effetto ovunque (Suona, Studio, Impostazioni e gli altri tablet collegati).

## 2. Principio: nessun dato nuovo

La mappa non tiene una sua copia dei collegamenti. Scrive con le **stesse API** usate dalle altre schermate e si ridisegna dagli stessi eventi: così non può dire una cosa diversa dal resto dell'app.

| Collegamento | API | Le altre schermate si aggiornano da sole? |
| --- | --- | --- |
| Strumento in ingresso → traccia (dispositivo, canale o tutti) | `PATCH /api/parts/<t>` | sì (`parts_update`) |
| Traccia → chi suona (FluidSynth, Mug-73, strumento esterno, canale) | `PATCH /api/parts/<t>` | sì (`parts_update`) |
| Chi suona → uscite audio | `POST /api/audio_routes` (dal vivo, senza riavvio) | **no**: manca un evento, va aggiunto |
| Ingresso audio → traccia audio | con le [tracce audio](traccia-audio.md) | da progettare lì |
| Scheda di ingresso e scheda di uscita | nuova impostazione (richiede il riavvio dell'audio) | da progettare lì |

Restano valide le regole del server: per esempio l'ingresso di una traccia non si cambia durante la registrazione.

## 3. Come si modifica

Su tablet il trascinamento di una linea è impreciso e si confonde con lo scorrimento. Si propone il **tocco in due tempi**:

1. tocco un nodo: si illuminano solo le destinazioni possibili;
2. tocco la destinazione: il collegamento è fatto.

- Toccando una linea: per il MIDI la scelta del canale; per l'ingresso e per le uscite audio anche **scollega**.
- La linea traccia → chi suona **non si può togliere, solo sostituire**: ogni parte ha sempre una destinazione (interna o esterna).
- Una traccia ha al massimo un ingresso e sempre una destinazione: un collegamento nuovo **sostituisce** quello vecchio. Chi suona può invece andare su più coppie di uscite.
- In modifica compaiono anche i nodi oggi non collegati (strumenti liberi, tutte le coppie della scheda), altrimenti non ci sarebbe niente a cui collegare.

## 4. Sicurezza dal vivo

- La mappa si apre in **sola lettura**. Un pulsante **Modifica** abilita i cambiamenti: un tocco per sbaglio sul palco non sposta niente.
- **Annulla** per l'ultimo cambiamento.
- Conferma prima di lasciare un suono senza uscite (resterebbe muto).
- Gli errori del server si mostrano senza spostare la mappa né i pulsanti.
- Dove si tocca oggi per aprire una traccia o le Impostazioni, in sola lettura continua a funzionare come ora.

## 5. Peso sul Pi

Trascurabile: il disegno è nel browser. Sul Pi si aggiunge solo l'evento per le uscite audio, e nessun controllo periodico.

## 6. Fasi

| Fase | Contenuto |
| --- | --- |
| **M1** | Modalità Modifica per i collegamenti MIDI (ingresso → traccia → suono), annulla |
| **M2** | Uscite audio sulla mappa, con il nuovo evento di aggiornamento |
| **M3** | Scheda di ingresso e di uscita (per ora la stessa); ingresso audio → traccia audio. Va insieme alla registrazione (fase P1b delle tracce audio) |

Fuori da questa proposta, da valutare dopo: aggiungere o togliere tracce dalla mappa, dare un nome alle uscite (Sala, Cuffie), che oggi il backend non conosce.

## 7. Scelte (2026-12-03)

- Si collega con il **tocco in due tempi**, non trascinando.
- La mappa si apre in **sola lettura**; il pulsante **Modifica** abilita i cambiamenti.
