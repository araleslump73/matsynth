# Taratura offline degli effetti (banco fxtune)

Si lavora sul PC, senza JACK e senza Pi: `fxrender` fa passare un WAV dentro i DSP di matfx (`FX_DSP`, blocchi da 256
frame, 48 kHz) e `fxtune.py` misura il risultato. Eseguire i comandi SENZA `python -I` (scipy sta nei pacchetti utente).

## Come si rilancia

```
S=/tmp/fxtune
python3 tools/fxtune.py build --bin $S/fxrender                       # gcc -O2 -I home/matteo/mateq home/matteo/mateq/fxrender.c
python3 tools/fxtune_sources.py --out $S/src                          # DI di chitarra + segnali tecnici (compila guitard offline)
python3 tools/fxtune.py render --src $S/src --out $S/out --fxrender $S/fxrender \
        [--chain "mia=gate:0.5,0.2,0.2,0.4,1 > amp:0.7,0.5,0.5,0.6,0.55,0.5,1,0.75"] [--chains catene.json] [--only di_lead,sweep]
python3 tools/fxtune.py batch --src $S/src --out $S/out --png $S/png --json $S/res.json   # misura tutto (una riga per misura)
python3 tools/fxtune.py report --json $S/res.json --md $S/report.md                       # tabella markdown
python3 tools/fxtune.py measure $S/src/di_lead.wav $S/out/lead/di_lead.wav --tech          # una sola coppia
python3 tools/fxtune.py ab $S/out/crunch/di_strum.wav $S/out/lead/di_strum.wav --out $S/ab   # A.ogg, B.ogg a pari volume + PNG
```

Senza `--chain` `render` usa le tre catene di riferimento (clean, crunch, lead, in `DEFAULT_CHAINS`) piu' `bypass`
(copia passata dalla stessa strada). `fxrender` da solo: `fxrender in.wav out.wav "comp:... > amp:..." [--tail SEC]
[--param-change "SEC:ID:v1,v2"]` (ID = indice nella catena o nome del tipo; vale dal blocco dopo SEC: serve a sentire
scatti e zipper) e `fxrender --bypass in.wav out.wav`. Stampa i ns/campione di ogni istanza. I parametri sono quelli
della riga P (0..1, eq in dB), nell'ordine delle intestazioni dei DSP; il WAV mono va su L=R identico.

## Sorgenti

- DI (picco -6 dBFS): `di_single` (E2..E5), `di_strum` (E A D G), `di_power` (power chord), `di_palm` (ottavi smorzati),
  `di_lead` (fino a E6 = 1318 Hz). Sono rese con la chitarra classica di guitard offline (`-DGUITAR_OFFLINE`, modo
  `note`), non con una chitarra elettrica: per la taratura di guadagno e saturazione conta l'ampiezza e lo spettro
  della nota, non il timbro. Se guitard non si compila c'e' un ripiego Karplus-Strong (`--ks` per forzarlo).
- Tecnici: `sweep` (log 20 Hz-20 kHz, 10 s, -12 dBFS), `sine1318` e `sine220` (-6 dBFS), `noise` (bianco, -20 dBFS RMS),
  `impulse`, `decay` (220 Hz, tau 1 s), `silence` (rumore a -70 dBFS RMS).

## Metriche e obiettivi

| misura | cosa e' | obiettivo |
|---|---|---|
| d RMS / d LUFS | livello uscita meno ingresso (LUFS con pesatura K, stereo); RMS sulla durata dell'ingresso | impostazioni "unity": entro +-1 dB dal bypass |
| peak | picco dell'uscita in dBFS | sotto 0 con margine (-3 o meno) |
| spec out-in | spettro (Welch, lisciato a 1/6 d'ottava) di uscita meno ingresso a 100/250/500/1k/2k/3k/4k/6k/8k/12k Hz | segue la scelta del suono (cassa, tono); PNG con `--png` |
| THD, H2..H9 | su sine1318/sine220: distorsione armonica e livello delle armoniche relative a H1 (dB) | informativo: dice quanta saturazione c'e' |
| alias | su sine: energia non armonica (fino a 16 kHz) in dB sotto quella delle armoniche | a 1318 Hz con impostazioni lead: > 40 dB sotto |
| noise floor | su silence: livello d'uscita e variazione rispetto all'ingresso | niente fruscio aggiunto dagli stadi puliti; con gate chiuso deve calare |
| clicks | massimo della differenza prima rapportata alla differenza prima locale (2 ms); segnala dove supera 8 e 3 volte quello dell'ingresso | 0 segnalazioni, anche con `--param-change` |
| nan | valori non finiti in uscita | 0 (fxrender esce con codice 3 se ce ne sono) |
| gate | transizioni aperto/chiuso del guadagno (uscita/ingresso a finestre da 10 ms, chiude a -6 dB, riapre a -3 dB) sulla `decay` | <= 2 |

Limiti: il livello di una catena con distorsione dipende dal segnale, quindi il "unity" va verificato con le DI e non
con i seni; il click detector e' euristico (un attacco duro di una nota non e' un click perche' c'e' anche nell'ingresso).
CPU: `fxrender` stampa ns/campione; a 48 kHz 1000 ns/campione = 4,8% di un core del PC (sul Pi e' piu' lento).

I risultati delle tarature si aggiungono qui sotto.
