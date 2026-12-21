"""Pezzi della batteria di Matdrum (il motore batteria di MatSynth) e formato dei suoi kit.

Una sola mappa nota GM -> pezzo, usata da tools/make_matdrum_kit.py (che la scrive nel kit), dal backend e dal
pannello. Il daemon (home/matteo/matdrum/matdrumd.cpp) legge il pezzo dal kit, non da qui.

Pezzi (indice = bus del daemon): 0 cassa, 1 rullante, 2 charlie, 3 tom, 4 piatti, 5 resto (percussioni).

Formato di un kit: cartella `<kit>/` con
- `samples.raw`: PCM int16 little-endian, 48000 Hz, colpi uno dopo l'altro; ogni colpo comincia a un indice int16
  multiplo di ALIGN (cosi' l'attacco si blocca in RAM a pagine intere). Un colpo mono occupa `length` campioni, uno
  stereo `2 * length` (L, R interlacciati).
- `kit.idx`: testo, una voce per riga (per il daemon, letto con sscanf):
      matdrum 2
      name <id>
      rate 48000
      note <nota> <pezzo 0-5> <gl> <gr> <excl> [tune choke]
                                                   gl/gr: guadagni sinistro/destro di un colpo mono (pan); excl:
                                                   gruppo di chiusura (0 = nessuno; stesso gruppo = si fermano);
                                                   facoltativi (kit composti, matdrumd dal 2026-12-21; i daemon
                                                   vecchi li ignorano): tune = rapporto di passo della nota (1 =
                                                   com'e'), choke = gruppo che l'aftertouch polifonico ferma (0 =
                                                   solo la nota stessa)
      layer <nota> <vmin> <vmax> <A_dB> [velcb]    uno strato per zona SF2; A_dB: attenuazione dello strato dai
                                                   generatori (strumento + preset, in dB come la applica FluidSynth:
                                                   cB x 0,4 / 10 + 0,35 dB misurati sul clamp; negativa se il kit
                                                   e' stato alzato); velcb:
                                                   ampiezza in cB del modulatore velocity->attenuazione (default 960)
      hit <nota> <strato> <offset> <length> <canali> <scale>
                                                   offset: indice del primo campione int16 in samples.raw (non
                                                   frame: uno stereo ha 2 int16 per frame), multiplo di ALIGN;
                                                   length in frame; il colpo occupa length*canali int16. Piu' colpi
                                                   nello stesso strato = giro (round-robin), mai lo stesso due volte
                                                   di fila; scale: fattore da rimoltiplicare (il PCM e' a picco 0,98)
  Un colpo suona: campione x scale x 10^(-att/20) x (gl/gr se mono), con
      att = max(0, A + (velcb/960) * 40 log10(127/velocity) + 40 log10(127/CC7))   [dB]
  (velocity e CC7 minimi 1). E' la curva di FluidSynth con il suo clamp a 0 dB. Il PCM salvato e' il render di
  FluidSynth alla velocity centrale dello strato (CC7 127) con l'attenuazione di quel punto tolta.
- `kit.json`: le stesse cose per Python e il pannello, piu' nome, licenza e origine.

Kit composti (matdrum_compose.py, costruttore nel pannello): stessa forma, colpi copiati byte per byte dai kit
sorgente, piu' il file vuoto `composed` (matdrumd li numera dopo quelli di fabbrica, cosi' i Program Change dei kit di
fabbrica non si spostano), in kit.json `composed` (ricetta: kit sorgente, trim, intonazione, alleggerimenti per pezzo)
e per ogni nota `from` (kit, nota, come: vera, ripiego...). Le cartelle che cominciano col punto (`.derived-<kit>`:
articolazioni ricavate; `.tmp-`, `.trash-`: lavoro) non sono kit. `~prova` e' il kit di Prova del costruttore.
"""

PIECES = ('kick', 'snare', 'hihat', 'toms', 'cymbals', 'perc')
KICK, SNARE, HIHAT, TOMS, CYMBALS, PERC = range(6)
ALIGN = 2048                         # int16: 4096 byte = una pagina

_NOTES = {
    KICK: (35, 36),
    SNARE: (37, 38, 39, 40),         # 37 rim, 39 battito di mani (nel drummer sta col rullante: vol_snare)
    HIHAT: (42, 44, 46),
    TOMS: (41, 43, 45, 47, 48, 50),
    CYMBALS: (49, 51, 52, 53, 55, 57, 59),   # ride compreso
}
PIECE_OF = {note: piece for piece, notes in _NOTES.items() for note in notes}


def piece_of(note):
    """Indice del pezzo (bus) di una nota GM; le note non elencate sono percussioni (PERC)."""
    return PIECE_OF.get(int(note), PERC)
