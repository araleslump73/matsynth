# Matdrum: DRS con microfoni separati e tutte le riprese (da valutare)

Stato: rimandato (decisione del 2026-12-19). Oggi il kit DRS di Matdrum è **mono**. I 13 microfoni di DRSKit
(vicini, overhead, ambiente) sono mescolati in un unico canale, come nel MatKit_DRS di FluidSynth.

## Microfoni separati
- Si potrebbe tenere per ogni colpo una traccia "vicino" e una "stanza" (overhead + ambiente in stereo), con la
  quantità di stanza regolabile per pezzo nella console.
- Costo: RAM ×2–3 (il kit è tutto bloccato in RAM: oggi 30 MB, diventerebbero 60–90 MB). Sul Pi Zero 2 W è troppo
  insieme a FluidSynth, a meno di accorciare le code o di ridurre la stanza a 24 kHz.
- CPU: una voce costerebbe il doppio (due letture). Il resto resta uguale.

## Tutte le riprese
- Oggi `make_drs_kit` tiene un colpo ogni N per ogni strato. Con tutte le riprese (`every=1`) il kit cresce di circa
  30 MB e ci sono più variazioni nel giro dei colpi.
- Da provare a orecchio prima di decidere: si sentono le ripetizioni nei rullati?
