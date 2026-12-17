# Misura della baseline sul Raspberry Pi (da eseguire a mano)

Stato: **preparazione soltanto**. Nessuna misura e' stata eseguita; i numeri della baseline vanno raccolti sul Pi Zero 2 W prima di modificare il codice applicativo (fasi successive a `ui-baseline`) e ripetuti dopo, con la stessa procedura. Il piano (sez. 12, prova 6) richiede: nessun OOM, nessuna nuova crescita persistente oltre il 10% dopo cicli ripetuti, nessuna regressione misurabile del jitter.

## Cosa e' misurato

`tools/pi_baseline.sh` e' di sola lettura: legge `/proc` (e `vcgencmd` se c'e') e stampa un CSV.

| Colonna | Significato |
| --- | --- |
| `app_rss_kb`, `fluid_rss_kb` | RSS del processo Python di MatSynth e di `fluidsynth` |
| `app_cpu_pct`, `fluid_cpu_pct` | CPU come % di UN core (utime+stime nell'intervallo); 400 = tutti e 4 i core |
| `mem_avail_kb`, `swap_used_kb` | `MemAvailable` e swap usato |
| `load1`, `temp_c`, `throttled` | load average, temperatura SoC, flag di throttling (`0x0` = nessuno) |
| `# jitter_*_ms` (con `--jitter`) | ritardo medio/p99/max di uno `sleep(1 ms)` in Python, a inizio e fine prova |

Limite dichiarato: il valore di jitter e' un **proxy** (latenza dello scheduler sotto il carico presente), non il jitter MIDI end-to-end tra evento programmato e ricezione da FluidSynth/tastiera. Il playback attuale (`_playback_loop`, polling a 1 ms) non e' strumentato e misurare il MIDI in uscita richiederebbe un loopback o uno strumento di cattura che oggi non e' definito: se serve, va deciso a parte e annotato come metodo diverso (non confrontabile con questo proxy).

## Procedura

Prerequisiti: Pi con il servizio MatSynth e FluidSynth attivi nella configurazione abituale, nessun altro carico (chiudere browser aperti sul Pi, un solo client web collegato). Il repository sul Pi non e' necessario: bastano lo script e la fixture. Copiali a mano (per esempio con una chiavetta o `scp` dal tuo PC); questa preparazione non li ha copiati.

File da portare:

- `tools/pi_baseline.sh`
- `tests/fixtures/workload_16x500.mid` (16 tracce, 500 coppie nota per traccia, 120 BPM, circa 62 s; 64 KB)

1. **Riposo.** Con l'app avviata e nessuna attivita':

   ```bash
   bash pi_baseline.sh -d 60 -i 2 -l idle -o idle.csv --jitter
   ```

2. **Carico fixture.** Dal browser: menu File > Import from PC, scegliere `workload_16x500.mid`. Poi, subito:

   ```bash
   bash pi_baseline.sh -d 180 -i 2 -l load_import -o load_import.csv --jitter
   ```

   Durante i 180 s premere Play dal browser, lasciar suonare l'intero brano (62 s), fermare, ripetere Play/Stop altre 2 volte. Annotare a mano l'orario di ogni Play/Stop.

3. **Cicli ripetuti (crescita RSS).** Ripetere 5 volte: Clear All, Import della fixture, Play fino alla fine. In parallelo:

   ```bash
   bash pi_baseline.sh -d 900 -i 5 -l cycles -o cycles.csv
   ```

   Si guarda la tendenza di `app_rss_kb` tra la fine di ogni ciclo: la soglia del piano e' +10% persistente.

4. **Registrazione sotto carico** (solo con tastiera MIDI collegata, quindi opzionale): armare un canale, Record con la fixture caricata, suonare 30 s.

   ```bash
   bash pi_baseline.sh -d 60 -i 1 -l rec_over_load -o rec.csv --jitter
   ```

Lo script rifiuta di sovrascrivere un file `-o` esistente. Se non trova i processi stampa un avviso e lascia le colonne vuote; in quel caso passare i PID a mano: `PID_APP=1234 PID_FLUID=567 bash pi_baseline.sh ...`.

## Cosa riportare

Per ciascuna prova: i CSV, la versione del codice (hash git) in esecuzione sul Pi, modello e RAM (`cat /proc/device-tree/model; grep MemTotal /proc/meminfo`), se `throttled` e' sempre `0x0`, e qualsiasi OOM nel `dmesg`/`journalctl -k`. Se il workload 16x500 non regge gia' nella baseline (OOM, swap in crescita, playback che salta), dichiararlo e indicare il carico massimo verificato, come richiede il piano: non e' un fallimento della misura.

I risultati vanno registrati in un file separato (per esempio `docs/handoff/pi-baseline-results.md`) senza dati privati del Pi (hostname, IP, credenziali, backup).

## Mixer: prova FluidSynth per canale (2026-12-15)

Prova su Pi Zero 2 W, FluidSynth 2.4.4, jackd `-p 256 -r 48000 -p 128/256 -n 3`, font MatSynth_Eq.sf2, cpu-cores=3.
A = configurazione attuale (una coppia `left/right`), avviata a mano come B (controllo equo: stesso avvio a freddo,
un passaggio di riscaldamento, poi misura). B = `-o synth.audio-groups=16 -o audio.jack.multi=yes -o synth.audio-channels=16`
(con solo `audio-groups=16` JACK crea una sola coppia `l_00/r_00`: serve anche `audio-channels=16`).
Tutte le porte di B collegate a `matfx:eq1_in_L/R` (somma in JACK). Carico: `aplaymidi` della fixture, 2 giri (120 s).
CPU = % di un core (4 core). Nessun throttling (0x0) in nessuna prova; temperatura massima 71 C.

Carico leggero (6 canali, 3000 note, fixture filtrata sui canali 0-5):

| | A (1 coppia) | B (16 coppie) |
|---|---|---|
| FluidSynth CPU riposo | 6.6 % | 8.6 % |
| FluidSynth CPU carico | 56.7 % | 69.8 % (+23 % relativo) |
| DSP JACK carico (media/max) | 29.7 / 40.4 % | 41.4 / 48.5 % |
| xrun nel carico | 0 | 0 |
| jackd / matfx CPU carico | 6.5 / 4.9 % | 8.8 / 6.7 % |
| MemAvailable min | 99 MB | 96 MB (-3 MB) |
| RSS FluidSynth | 81 MB | 81 MB |
| Porte JACK (limite 256) | 67 (189 libere) | 101 (155 libere) |

Carico pieno (16 canali, workload_16x500.mid):

| | A | B |
|---|---|---|
| FluidSynth CPU | 156.3 % | 178.8 % (+14 %) |
| DSP JACK media/max | 62.9 / 66.6 % | 81.8 / 90.3 % |
| xrun | 4 | 677 (437 e 682 in due altre prove) |

Baseline sul servizio in esecuzione (processo con la sessione utente, prima delle prove): riposo FluidSynth 24.5 %, jackd 5.9 %,
matfx 4.0 %, app 4.4 %, DSP 17.8 %, 67 porte; carico 16 canali FluidSynth 162.7 %, DSP 64.7 %, 9 xrun.

Porte create da B: `fluidsynth:l_00..l_15`, `fluidsynth:r_00..r_15` (canale MIDI n -> coppia `l_NN/r_NN`, NN = canale con 2 cifre,
0-based) e 4 porte effetti `fluidsynth:fx_l_00`, `fx_l_01`, `fx_r_00`, `fx_r_01` (riverbero e chorus separati dal dry:
due coppie fx). A: `fluidsynth:left`, `fluidsynth:right` (riverbero e chorus dentro).

Esito: soglie rispettate per memoria, porte e throttling; NON rispettata la CPU (+23 % a carico leggero, +14 % a pieno) e a 16 canali
gli xrun passano da 4 a ~680 (il Pi non regge con FluidSynth per canale a carico pieno). Conclusione: FluidSynth per canale: NO (ripiego CC91).

Il Pi e' stato riportato come prima (stesso startfluid.sh, collegamenti JACK identici, progetto riaperto).

## Mixer installato: misure (2026-12-15)

Installati sul Pi: binario `matape` (aarch64) e `matsynth_web` (deploy-pi.sh, riavvio servizio, online in ~36 s). Verifica: HTTP 200,
`/` contiene `view-mixer`, `GET /api/mixer` ok, nessun errore nuovo nel journal (solo il "Socket error: timed out" di FluidSynth,
presente anche prima del deploy). Prove nel progetto `prova-mixer-claude` (work6.mid: 5 parti FluidSynth + traccia 5 su DX7,
2 tracce audio con band_bossa.wav / band_funk.wav, loop 0-40 battute). Il progetto dell'utente (`auto-prima-prove-2026-12-15`,
p-f0203fadab7e) e' stato riaperto alla fine. Strumento: /tmp/samp2.py sul Pi (CPU = % di un core; DSP da libjack; xrun da /tmp/jackd.log).
Nessun throttling (0x0) in nessuna prova; temperatura massima 67.7 C. Nota: `rev1` (Riverbero) era gia' acceso nel progetto
dell'utente, quindi anche il caso "senza send" ha un'istanza Riverbero attiva.

| prova | app | FluidSynth | dx7d | jackd | matfx | matape | DSP media/max | xrun | MemAvail min |
|---|---|---|---|---|---|---|---|---|---|
| (a) riposo 60 s, Mixer non aperto, ferma | 1.1 | 6.9 | - | 6.0 | 3.1 | 0.7 | 10.7 / 13.7 | 0 | 119 MB |
| (b0) play 120 s, send a zero (senza DX7 attivo) | 6.0 | 60.3 | - | 7.3 | 5.1 | 2.8 | 32.3 / 38.2 | 0 | 117 MB |
| (b0') play 120 s, send a zero, DX7 attivo | 11.1 | 51.5 | n.m. | 7.6 | 5.1 | 3.4 | 30.2 / 34.0 | 0 | 115 MB |
| (b1) play 120 s, send Riverbero+Eco | 11.1 | 52.0 | 16.9 | 7.8 | 12.3 | 4.4 | 38.0 / 42.4 | 0 | 115 MB |
| (c0) play 30 s senza PATCH | 11.1 | 52.5 | 16.9 | 7.6 | 12.4 | 4.5 | 38.5 / 41.8 | 0 | 117 MB |
| (c1) play 30 s, 40 PATCH/s per 10 s | 29.5 | 51.9 | 17.0 | 7.9 | 12.5 | 4.9 | 38.6 / 41.6 | 0 | 114 MB |
| (d) tutti i send a 0, fermo 60 s | 5.8 | 7.0 | 2.7 | 6.3 | 3.0 | 0.9 | 10.9 / 15.7 | 0 | 121 MB |

(b1) scenario: Riverbero (rev1) + Eco (delay2, creato dalla prima PATCH) a 2 tracce audio, Eco sul DX7, `fluid_rev` 0.6 sulla parte 0.
Porte verificate con libjack: `matape:aux0_L/R` -> `matfx:rev1_matape_aux0_L/R` e `matape:aux1_L/R` -> `matfx:delay2_matape_aux1_L/R`
(4 collegamenti, con ritorno nello stesso schema); `/api/mixer`: buses `{rev1: 0, delay2: 1}`, entrambi i ritorni `on=true`. Porte JACK 74 -> 84 con i send.
(c): 400 PATCH `save:false` in 10 s, 0 risposte `structural` (nessuna ricostruzione del grafo), latenza media 19.9 ms, p95 27.7, max 50.7.
(d): ritorni `on=false`, buses `{}`, porte `aux` sparite (84 -> 70 porte), matape resta lo stesso processo.

Soglie:
- xrun: 0 con send, 0 senza -> OK.
- matfx+matape con i due ritorni: +8.2 punti di core (5.1+3.4 -> 12.3+4.4; DSP +7.8) -> NON rispettata (soglia +2).
- app durante (c): 11.1 -> 29.5 medio su 30 s, cioe' circa +55 punti durante i 10 s di PATCH (include il client Python di prova, a 40 richieste/s) -> NON rispettata (soglia +1).
- MemAvailable: -2..-3 MB rispetto a riposo/senza send (min 114-115 vs 117) -> OK (soglia -10).
- (d) matfx torna a 3.0 (3.1 in (a)) -> OK. A riposo l'app resta a 5.8 contro 1.1 in (a): differenza dovuta a dx7d/progetto riaperto, da verificare.

### Seconda tornata (dopo l'ottimizzazione del percorso veloce PATCH `save:false`, client a max 12,5 send/s)

Deploy app rifatto (matape invariato). Progetto di prova con send > 0 (Riverbero+Eco su 2 tracce audio, Eco su DX7), play in loop,
CPU app media su 30 s con i PATCH nei 10 s centrali (xrun 0 in tutte, nessuna risposta `structural`, 0x0 throttling):

| prova | app (media 30 s) | extra app durante i 10 s di PATCH | latenza media / p95 / max | matfx | DSP medio |
|---|---|---|---|---|---|
| (c0) play, nessun PATCH | 11.2 | - | - | 12.1 | 37.3 |
| (c1) 12,5 PATCH/s (125 richieste) | 14.4 | circa +10 punti | 14.0 / 20.7 / 46.9 ms | 12.2 | 37.9 |
| (c2) 40 PATCH/s (400 richieste) | 21.9 | circa +32 punti | 14.0 / 23.1 / 53.0 ms | 12.3 | 38.3 |
| prima dell'ottimizzazione, 40/s | 29.5 | circa +55 punti | 19.9 / 27.7 / 50.7 ms | 12.5 | 38.6 |

Il client Python di prova (una connessione, una richiesta per volta) e' incluso nel conto solo per la parte di rete, non nel processo app.
Al ritmo reale del client (12,5/s) l'extra e' circa +10 punti di core durante il trascinamento (soglia +1 sempre NON rispettata, ma -80 % rispetto a prima).

Riposo, pagina non aperta da me (resta connesso il browser 192.168.1.17, nessuna richiesta HTTP a riposo nell'access log):
- progetto utente (nessun motore a richiesta, nessun matape): app 1.0 %, FluidSynth 6.7, jackd 5.5, matfx 3.0, DSP 10.0 / 13.3, 0 xrun, 67 porte.
- progetto di prova caricato, fermo, send a 0: app 6.0 %, dx7d 2.7, matape 0.8, matfx 2.8, 70 porte.

Causa dei ~5 punti d'app a riposo: il thread `engines` (engines.py `_loop`, `TICK_S = 0.5`). Quando un progetto usa un motore a richiesta (qui DX7),
ogni tick chiama `_alive` -> `_pids(name)` che scandisce tutto /proc (circa 219 voci: openat+read di `/proc/N/comm`): strace di 4 s sul thread
= 765 openat/read in tutto (circa 190 file/s) e 115 tick CPU in 20 s (5,75 %). Senza motori attivi il tick non fa quella scansione.
Nessuna route HTTP e' coinvolta e il thread dei meter (`_meter_loop`) non e' attivo. Possibile rimedio (da non applicato qui): usare `child.poll()`
sui processi figli gia' tracciati, o controllare solo il pid noto, invece di scandire /proc a ogni tick, o allungare TICK_S quando tutti i motori sono `ready`.

### Terza tornata (evento socket.io `mixer_send` senza ack, engines senza scansione di /proc)

Client: python-socketio con trasporto websocket dal PC verso `matsynth:5000` (sul Pi manca `websocket-client`: li' resterebbe solo il polling,
non rappresentativo). Send gia' > 0, play in loop, 10 s di emit nei 30 s misurati (xrun 0 ovunque, 0x0 throttling, temperatura max 65 C):

| prova | app (media 30 s) | extra app nei 10 s | livello rev1 traccia 16 (GET /api/mixer) |
|---|---|---|---|
| play, nessun emit | 6.3 | - | - |
| `mixer_send` 12,5/s (125 emit) | 8.7 | circa +7 punti | 0.5 -> 0.401 (ultimo inviato 0.401) |
| `mixer_send` 40/s (400 emit) | 12.8 | circa +20 punti | 0.401 -> 0.307 (ultimo inviato 0.307) |
| (seconda tornata) PATCH 12,5/s / 40/s | 14.4 / 21.9 su base 11.2 | +10 / +32 | - |

Il livello cambia davvero a ogni prova. A play senza emit l'app e' scesa da 11.2 a 6.3 (scansione di /proc tolta); matfx 12.1-12.5, DSP 37.8-38.1.
Soglia app +1 punto durante il trascinamento ancora NON rispettata (a 12,5/s: circa +7 punti di core durante i soli 10 s, circa +2.4 in media sui 30 s).

Riposo 60 s (fermo, pagina non aperta da me, browser 192.168.1.17 collegato):
- progetto di prova, DX7 acceso, send a 0: app 1.3 % (era 6.0), dx7d 2.7, matape 0.7, matfx 3.0, DSP 10.7 / 14.3, 70 porte, 0 xrun.
- progetto utente (dx7d ancora vivo per il tempo di attesa): app 1.2 %, dx7d 1.6, FluidSynth 6.5, jackd 5.7, matfx 3.0, DSP 9.9 / 13.0, 67 porte, 0 xrun.
