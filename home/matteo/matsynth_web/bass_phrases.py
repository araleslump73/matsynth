"""Basso a fraseggio della band dal vivo: lo stile 'phrase' di bassist.py.

Frasi scritte UNA volta, relative all'accordo: ogni nota e' un RUOLO (fondamentale, quinta, terza, grado della
scala, approccio...) che bassist.resolve trasforma in nota MIDI al momento dell'invio, sull'accordo di quell'istante
e su qualunque tipo di accordo (maggiore, minore, settima, sus, dim, aum...): niente da riscrivere per gli altri
accordi. Il ritmo e' in frazioni del MOVIMENTO (gruppo di impulsi), quindi le stesse celle vanno in ogni metro:
4/4, 3/4, 5/4, 6/8, 12/8, 7/8 = 2+2+3 o 3+2+2...

Struttura
- CELLA: le note di un movimento. Due tipi: 'b' (movimento binario: una semiminima, o un gruppo da 2 ottavi) e
  't' (ternario: un gruppo da 3 ottavi, la semiminima puntata di 6/8, 12/8 e del "3" di 7/8). Griglia di 12 tick
  per movimento: in 'b' sedicesimi = 0 3 6 9 (terzine 0 4 8), in 't' ottavi = 0 4 8 e sedicesimi = 2 6 10.
  Scrittura compatta: "R0:5! O6 Au9" = fondamentale sul tick 0 lunga 5 tick accentata, ottava sul 6 (durata fino
  alla nota dopo), approccio cromatico da sotto sul 9. Suffissi: '!' accento, '~' nota morta (velocity bassa).
  Codici: R root, F fifth, U fifth_up, L fifth_low, T third, S seventh, O octave, G ghost, N deg2, Q deg4, X deg6,
  B b7, A chrom, Au chrom_up, Ad chrom_down, D diat, Du diat_up, Dd diat_down, P passing, V approach5.
- POSTI delle celle: 's' inizio battuta, 'm' in mezzo, 'e' ultimo movimento con approccio alla fondamentale dopo,
  'f' riempimento (fine frase, piu' fitto, finisce con un approccio). Sul tick 0 di 's', 'm' e 'f' solo note
  dell'accordo (le note forti stanno nell'accordo); solo le celle 'e' (ultimo movimento, il "4" del walking)
  possono aprire con un passaggio.
- FAMIGLIE per genere (rock, metal, pop, ballad, funk, soul, urban, house, disco, dembow, country, reggae, blues,
  jazz, afro, afrocuban, latin, tango, world, prog), mappa STYLE_FAMILY da ogni stile di drummer.STYLES; ogni
  famiglia ha le sue celle + quelle comuni (GENERIC), swing, articolazione, rapporto con la cassa, sincopi.
- BATTUTA = una cella per movimento (motivo) + MUTAZIONI (ottava, ghost, anticipo, grado, tolta, nota morta).
- FRASE da 2 o 4 battute allineata a gruppi di 4: A A' B F, A A' A'' F, A B A' F, A B A F (2: A F): A' = A
  mutato, B = risposta (motivo diverso), F = riempimento sull'ultima battuta della frase. History ricorda motivi,
  celle e frasi recenti e pesa le scelte per non ripetersi.

Uso (band-gen, una chiamata a battuta; band_player non lo importa: passa da bassist):

    import bassist, bass_phrases
    hist = bass_phrases.History()            # uno per sessione della band, tenuto dal thread band-gen
    events = bassist.plan_bar('phrase', chord, None, age, bar_q, beats_q, kicks, prev_note, rng, intensity,
                              bar_index=bar, drum_style=drum_settings['style'], section='verse', history=hist)
    # -> [(beat_q, ruolo, durata_q, velocity)] come gli altri stili; all'invio:
    note = bassist.resolve(ruolo, accordo_corrente, None, nota_prima)

`bar_index` = numero di battuta del brano (le frasi si allineano a gruppi di 4); `history=None` funziona
(deterministico, ma ogni battuta e' scelta da sola: niente A A' B F fra battute). Cambio di metro o di stile della
batteria -> frase nuova. Dal vivo l'accordo dopo non e' noto: gli approcci puntano alla fondamentale dell'accordo
in corso all'invio (o di next_chord a resolve, se c'e').

Modulo puro, solo libreria standard; bassist lo importa solo per lo stile 'phrase'.
"""

import re
from collections import deque

TICKS = 12

CHORD_ROLES = frozenset(('root', 'fifth', 'fifth_up', 'fifth_low', 'third', 'seventh', 'octave', 'ghost'))
SCALE_ROLES = frozenset(('deg2', 'deg4', 'deg6', 'b7'))
APPROACH_ROLES = frozenset(('chrom', 'chrom_up', 'chrom_down', 'diat', 'diat_up', 'diat_down', 'passing',
                            'approach5'))
ROLES = CHORD_ROLES | SCALE_ROLES | APPROACH_ROLES

CODES = {'R': 'root', 'F': 'fifth', 'U': 'fifth_up', 'L': 'fifth_low', 'T': 'third', 'S': 'seventh',
         'O': 'octave', 'G': 'ghost', 'N': 'deg2', 'Q': 'deg4', 'X': 'deg6', 'B': 'b7', 'A': 'chrom',
         'Au': 'chrom_up', 'Ad': 'chrom_down', 'D': 'diat', 'Du': 'diat_up', 'Dd': 'diat_down', 'P': 'passing',
         'V': 'approach5'}
_TOK = re.compile(r'^([A-Z][a-z]?)(\d+)(?::(\d+))?([!~]?)$')

_FREE16 = {'b': (3, 9), 't': (2, 6, 10)}      # dove si puo' aggiungere una ghost
_LAST16 = {'b': 9, 't': 10}                   # dove va un anticipo del movimento dopo
_ADD = {'b': (6, 3, 9), 't': (4, 8, 2, 6, 10)}  # dove si puo' aggiungere una nota (piu' energia)
_SWING = {3: 4, 6: 8, 9: 10}                  # levare in terzina nelle famiglie swing
_SWING_FREE = (8, 4)                          # ghost e note aggiunte in swing: sulle terzine
_KICK_TOL = 0.13

# ------------------------------------------------------------------------------------------------- celle

# Celle comuni a tutte le famiglie (peso dimezzato rispetto a quelle della famiglia).
GENERIC = {
    'b': {
        's': ["R0!", "R0:5! R6", "R0:5! F6", "R0:5! O6", "R0:8!", "R0! G9~", "R0:4! R6 R9", "R0:8! R9"],
        'm': ["R0", "F0", "O0", "R0 F6", "F0 R6", "R0 R6", "O0 F6", "T0 F6", "F0 X6", "R0 O6", "-", "T0",
              "F0 F6", "O0 R6", "R0 T6", "F0 G9~", "T0 X6", "O0 X6"],
        'e': ["R0 Au6", "F0 Ad6", "R0 Au9", "F0 F6 Au9", "O0 Ad9", "R0 Du6", "T0 Dd6", "F0 P6", "R0 V6",
              "O0 Ad6", "T0 F6 Au9", "R0 R6 Au9"],
        'f': ["R0 T3 F6 Au9", "O0 X3 F6 Ad9", "F0 X3 F6 Au9", "R0 R3 F6 Au9", "O0 F3 T6 Au9", "T0 F3 X6 Ad9",
              "R0 N3 T6 Au9", "F0 T3 N6 Au9", "O0 O3 F6 Dd9", "R0 F3 O6 Ad9"],
    },
    't': {
        's': ["R0!", "R0:7! F8", "R0:7! O8", "R0! R8", "R0! F4 O8", "R0:3! R4 F8", "R0! G8~", "R0! T4 F8"],
        'm': ["F0", "R0", "O0", "F0 O8", "R0 F8", "T0 F4 O8", "O0 F8", "F0 X8", "R0 R4 R8", "T0 F8", "-",
              "O0 X4 F8", "F0 T4 R8", "R0 F4 T8"],
        'e': ["R0 Au8", "F0 Ad8", "R0 F4 Au8", "O0 F4 Ad8", "T0 Du8", "F0 Dd8", "R0 V8", "F0 P8", "T0 F4 Au8"],
        'f': ["R0 T4 F8 Au10", "O0 X4 F8 Ad10", "F0 X4 O8 Ad10", "R0 N2 T4 F8 Au10", "T0 F4 X8 Au10",
              "O0 F2 T4 N8 Au10", "R0 F4 O8 Ad10"],
    },
}

# swing: ottavi in levare in terzina; art: quanto dura la nota rispetto allo spazio (1 legato, 0.5 staccato);
# kick: ('lock', p) il basso raddoppia la cassa, ('avoid', p) la lascia sola (house), None;
# synco: anticipi; ghost: ghost note; b7: settima minore anche sulle triadi maggiori (blues, rock);
# phrase2: frasi da 2 battute; dens: piu' o meno note; oct: salti d'ottava.
_DEF = dict(swing=False, art=0.85, kick=('lock', 0.5), synco=0.2, ghost=0.15, b7=False, phrase2=0.2, dens=0.0,
            oct=0.3)

FAMILIES = {
    'rock': dict(b7=True, kick=('lock', 0.7), dens=0.1, cells={
        'b': {'s': ["R0:5! R6", "R0! R3 R6 R9", "R0:5! O6", "R0! R6 R9", "O0:5! R6", "R0:8! R9"],
              'm': ["R0 R6", "R0 R3 R6", "O0 R6", "F0 F6", "R0 B6", "R0 R6 R9", "O0 O6", "R0 G3~ R6",
                    "F0 U6", "O0 B6"],
              'e': ["R0 R6 Au9", "R0 F6 Au9", "O0 F6 Ad9", "F0 F6 Au9", "O0 B6 Au9"],
              'f': ["R0 R3 F6 Au9", "O0 B3 F6 Au9", "R0 F3 O6 Ad9", "O0 O3 F6 Au9", "R0 R3 R6 Au9",
                    "F0 F3 X6 Au9", "T0 F3 B6 Ad9"]},
        't': {'s': ["R0! R4 R8", "R0! R4 O8"], 'm': ["R0 R4 R8", "F0 F4 F8", "O0 R4 R8", "R0 B8"],
              'e': ["R0 R4 Au8", "F0 F4 Ad8"], 'f': ["R0 R2 F4 X8 Au10", "O0 B4 F8 Au10"]}}),
    'metal': dict(b7=True, art=0.8, kick=('lock', 0.85), dens=0.25, oct=0.2, cells={
        'b': {'s': ["R0! R3 R6 R9", "R0:5! R6 R9", "R0! R3 R6", "R0:2! R3 R6:2 R9"],
              'm': ["R0 R3 R6 R9", "R0 R6", "R0 R3 R6", "O0 R6 R9", "F0 F3 R6 R9", "R0 R3 O6 R9", "R0 R6 B9",
                    "R0 G3~ R6 G9~"],
              'e': ["R0 R3 R6 Au9", "R0 R6 Ad9", "F0 F3 F6 Au9", "R0 R3 B6 Au9"],
              'f': ["R0 B3 F6 Au9", "O0 B3 F6 Ad9", "R0 R3 F6 Au9", "R0 O3 R6 Au9", "O0 F3 R6 Au9"]},
        't': {'s': ["R0! R4 R8", "R0! R2 R4 R8"], 'm': ["R0 R4 R8", "R0 R2 R4 R8", "O0 R4 R8", "F0 F4 R8"],
              'e': ["R0 R4 Au8", "R0 R2 R4 Ad8"], 'f': ["R0 R2 F4 B8 Au10", "O0 B4 F8 Au10"]}}),
    'pop': dict(cells={
        'b': {'s': ["R0:5! R6", "R0!", "R0:8! R9", "R0:5! F6", "R0:5! O6", "R0! G6~ R9"],
              'm': ["R0 R6", "F0", "R0 F6", "T0 F6", "O0", "F0 X6", "R0 R9", "-", "F0 R6", "O0 F6", "R0 T6"],
              'e': ["R0 Au9", "F0 Dd6", "R0 F6 Au9", "T0 Du6", "F0 P6", "O0 Ad6", "R0 R6 Au9"],
              'f': ["R0 T3 F6 Au9", "F0 X3 F6 Ad9", "O0 X3 F6 Au9", "R0 N3 T6 Au9", "T0 F3 X6 Ad9",
                    "F0 T3 N6 Au9"]}}),
    'ballad': dict(art=0.95, kick=('lock', 0.35), synco=0.05, ghost=0.03, dens=-0.2, oct=0.15, cells={
        'b': {'s': ["R0:11!", "R0!", "R0:8! R9", "R0:5! F6", "R0:11! "],
              'm': ["-", "F0", "R0", "T0", "O0", "F0 R6", "R6", "T0 X6", "F0 T9"],
              'e': ["R0 Au9", "F0 P9", "T0 Dd9", "F6 Au9", "R0 Ad9"],
              'f': ["R0 T6 Au9", "F0 X6 Au9", "O0 F3 T6 Dd9", "T0 N6 Au9", "R0 F6 Ad9"]},
        't': {'s': ["R0!", "R0:7! R8", "R0! F8"], 'm': ["F0", "-", "T0 F8", "R0", "O0", "F0 X8"],
              'e': ["R0 Au8", "F0 Dd8", "F0 F4 Au8"], 'f': ["R0 T4 F8 Au10", "F0 X4 F8 Au10"]}}),
    'funk': dict(art=0.6, kick=('lock', 0.9), synco=0.5, ghost=0.5, b7=True, phrase2=0.45, dens=0.15, cells={
        'b': {'s': ["R0:2! G3~ O6:2 G9~", "R0:4! O9", "R0:2! R3 G6~ O9", "R0:5! G6~ R9", "R0:2! O3 R6:2",
                    "R0! G9~"],
              'm': ["G0~ R3 O6:2 G9~", "R0:2 G3~ B6 O9", "-", "G0~ G3~ R6 O9", "O0:2 R3 G6~ B9", "R0:2 R9",
                    "R0:2 G3~ G6~ R9", "F0:2 G3~ O6:2", "O0:2 G6~ R9", "R0:2 Q6 T9", "G0~ R6:2 G9~"],
              'e': ["R0:2 G3~ O6 Au9", "G0~ R6 Ad9", "R0:2 G6~ Au9", "O0:2 F6 Au9", "R0:2 R3 B6 Au9"],
              'f': ["O0 B3 F6 Au9", "R0 Q3 T6 Au9", "O0 O3 B6 Au9", "F0 B3 O6 Au9", "R0 G3~ B6 Au9"]}}),
    'soul': dict(b7=True, kick=('lock', 0.6), ghost=0.3, synco=0.3, cells={
        'b': {'s': ["R0:5! R6", "R0:8! R9", "R0:5! O6", "R0:5! F6", "R0:8! G9~"],
              'm': ["F0 R6", "T0 F6", "F0 X6", "O0 X6", "R0 R9", "F0 F9", "T0 R6", "O0 B6", "R0 N6 T9",
                    "F0 G6~ F9", "R0 F6 O9"],
              'e': ["F0 F6 Au9", "R0 F6 Au9", "O0 X6 Ad9", "F0 P6 Au9", "T0 Du6", "R0 Dd9", "F0 V6",
                    "R0 R6 Au9"],
              'f': ["R0 T3 F6 Au9", "O0 X3 F6 Au9", "F0 T3 N6 Au9", "T0 F3 X6 Ad9", "O0 B3 X6 Ad9",
                    "F0 Q3 T6 Dd9"]}}),
    'urban': dict(art=0.95, kick=('lock', 0.95), synco=0.3, ghost=0.05, dens=-0.25, oct=0.25, cells={
        'b': {'s': ["R0:11!", "R0:9!", "R0:5! R9", "R0:8!"],
              'm': ["-", "R6", "R9", "R0", "O9", "R3:5", "F6", "L0", "R6 R9"],
              'e': ["R6 Au9", "R0 Au9", "O6 Ad9", "F6 Dd9"],
              'f': ["R0 R3 O6 Au9", "R0:2 R6 Ad9", "O0 F6 Au9", "R3 R6 Au9"]}}),
    'house': dict(art=0.6, kick=('avoid', 0.85), synco=0.1, ghost=0.2, oct=0.4, phrase2=0.4, cells={
        'b': {'s': ["R0:2! R6", "G0~ R6", "R0! R6", "R6", "R0:2! O6"],
              'm': ["R6", "O6", "R6 R9", "F6", "R3 R6", "O6 R9", "R6:2 O9"],
              'e': ["R6 Au9", "O6 Ad9", "F6 Au9"],
              'f': ["R3 R6 Au9", "O0~ R3 O6 Au9", "R3 O6 Ad9", "F3 R6 Au9"]}}),
    'disco': dict(art=0.7, b7=True, kick=('lock', 0.4), oct=0.5, cells={
        'b': {'s': ["R0:5! O6", "R0:2! R3 O6", "R0! O6 O9"],
              'm': ["R0 O6", "F0 U6", "O0 R6", "R0 O6 R9", "F0 O6", "T0 O6"],
              'e': ["R0 O6 Au9", "F0 F6 Au9", "O0 B6 Ad9"],
              'f': ["R0 T3 F6 Au9", "O0 B3 F6 Au9", "R0 O3 F6 Au9"]}}),
    'dembow': dict(art=0.8, kick=('lock', 0.9), synco=0.3, cells={
        'b': {'s': ["R0:8! R9", "R0! R9"],
              'm': ["R6", "-", "R6 R9", "F6", "O6"],
              'e': ["R6 Au9", "F6 Ad9"],
              'f': ["R0 O6 Au9", "R0 R6 Au9"]}}),
    'country': dict(art=0.8, kick=('lock', 0.3), synco=0.05, ghost=0.05, cells={
        'b': {'s': ["R0!", "R0:5! R6", "R0! T9"],
              'm': ["L0", "F0", "T0", "R0", "F0 L6", "L0 T6", "U0"],
              'e': ["L0 Au6", "F0 Ad6", "T0 P6", "P0", "D0", "A0", "L0 P6", "T0 Dd6"],
              'f': ["R0 T3 F6 Au9", "F0 X3 F6 Au9", "R0 N3 T6 Dd9", "L0 X3 L6 Au9"]}}),
    'reggae': dict(art=0.55, b7=True, kick=('lock', 0.4), synco=0.3, ghost=0.1, phrase2=0.35, cells={
        'b': {'s': ["-", "R0:5! R6", "G0~ R6", "R0:8!", "R6 R9", "-"],
              'm': ["R0 R6", "F6", "R0:3 F6 O9", "T0 F6", "O0 R6", "R0 G6~ R9", "F0", "-", "R6 F9"],
              'e': ["R0 Au6", "F0 F6 Au9", "R6 Ad9", "T0 Du6"],
              'f': ["R0 T3 F6 Au9", "O0 X3 F6 Au9", "R3 F6 Au9"]}}),
    'blues': dict(swing=True, b7=True, kick=('lock', 0.3), synco=0.15, ghost=0.15, cells={
        'b': {'s': ["R0:5! R6", "R0! T6", "R0:5! O6", "R0:5! F6"],
              'm': ["F0 X6", "O0 B6", "F0 F6", "T0 F6", "O0 X6", "F0 B6", "R0 T6", "R0 R6"],
              'e': ["R0 Au6", "F0 Au6", "O0 Ad6", "T0 Du6", "F0 F6 Au9", "X0 Au6"],
              'f': ["R0 T3 F6 Au9", "O0 B3 X6 Au9", "F0 X3 B6 Au9", "R0 N3 T6 Au9", "T0 F3 X6 Au9"]}}),
    'jazz': dict(swing=True, art=0.95, kick=None, b7=True, ghost=0.3, synco=0.05, oct=0.2, cells={
        'b': {'s': ["R0!", "R0! G8~", "R0! R8", "R0:7! F8"],
              'm': ["T0", "F0", "S0", "O0", "F0 G8~", "T0 F8", "S0 G8~", "O0 S8", "T0 N8", "F0 X8"],
              'e': ["Au0", "Ad0", "Dd0", "Du0", "P0", "V0", "F0 Au8", "S0 Ad8", "T0 Du8", "A0", "D0"],
              'f': ["F0 X4 Au8", "T0 N4 Au8", "O0 S4 Ad8", "F0 F4 Au8", "R0 Au8", "S0 X4 Au8"]}}),
    'afro': dict(art=0.7, b7=True, kick=('lock', 0.6), synco=0.5, ghost=0.3, cells={
        'b': {'s': ["R0:2! R3 F9", "R0:5! R9", "R0! O6"],
              'm': ["-", "R3 R6", "F6 R9", "R9", "O6", "R0 B6", "R0:2 F6"],
              'e': ["R6 Au9", "F3 Au9", "O6 Ad9"],
              'f': ["R0 F3 B6 Au9", "R3 O6 Au9"]}}),
    'afrocuban': dict(art=0.75, kick=('lock', 0.4), synco=0.6, cells={
        'b': {'s': ["F6", "R6", "R0! F6"],
              'm': ["R0", "-", "F6", "R0:5 R6", "O0", "F0 R6"],
              'e': ["R0 Au9", "F0 Ad6", "R6 Au9"],
              'f': ["R0 F3 O6 Au9", "F0 X3 F6 Ad9"]}}),
    'latin': dict(art=0.75, kick=('lock', 0.5), synco=0.3, cells={
        'b': {'s': ["R0!", "R0:8! F9", "R0:8! R9", "R0! G6~ R9"],
              'm': ["F6", "F0", "-", "R6", "R0 R9", "F0 F9", "O6", "F0 O6", "T6", "R9"],
              'e': ["R6 Au9", "F0 Ad9", "F6 Au9", "F0 V6"],
              'f': ["R0 R3 F6 Au9", "F0 F3 O6 Ad9", "R0 T6 Au9", "F0 X3 F6 Au9"]}}),
    'tango': dict(art=0.7, kick=('lock', 0.5), synco=0.1, cells={
        'b': {'s': ["R0!", "R0:5!", "R0! F9"],
              'm': ["F0!", "R0", "O0", "F0 G9~", "F0 R6"],
              'e': ["F0 Au9", "R0 Ad9", "Au0", "Dd0"],
              'f': ["F0 X3 F6 Au9", "R0 T3 F6 Au9"]}}),
    'world': dict(art=0.8, kick=('lock', 0.5), synco=0.2, cells={
        'b': {'s': ["R0:5! R6", "R0!"],
              'm': ["-", "R6", "F0", "R0 Q6", "F0 R6"],
              'e': ["R0 Au9", "F0 Ad6"],
              'f': ["R0 N3 T6 Au9", "F0 Q3 T6 Dd9"]},
        't': {'s': ["R0! F4 F8", "R0! F8"], 'm': ["F0 F4 F8", "R0 F4 F8", "O0 F8"],
              'e': ["R0 F4 Au8"], 'f': ["R0 T4 F8 Au10"]}}),
    'prog': dict(art=0.85, kick=('lock', 0.6), synco=0.3, oct=0.4, cells={
        'b': {'s': ["R0:2! R3 O6:2 R9", "R0! F6 O9", "R0:5! T6", "R0:2! O3 F6 R9"],
              'm': ["F0 O6", "T0 F3 O6", "R0 R3 F6 O9", "O0 F6 T9", "F0 R6", "R0 Q6", "U0 O6", "L0 R6", "O0 S6"],
              'e': ["F0 O6 Ad9", "R0 F6 Au9", "O0 F3 T6 Au9", "T0 Du9"],
              'f': ["R0 F3 O6 Au9", "O0 S3 F6 Au9", "U0 T3 N6 Au9", "O0 F3 T6 Dd9"]},
        't': {'s': ["R0! F4 O8", "R0:3! R4 F8", "R0! T4 F8"], 'm': ["O0 F4 T8", "F0 O8", "R0 F4 O8", "L0 R4 F8"],
              'e': ["R0 F4 Au8", "O0 F4 Ad8", "F0 T4 Du8"], 'f': ["R0 F2 O4 F8 Au10", "O0 S4 F8 Au10"]}}),
}

# Ogni stile della batteria (drummer.STYLES, piu' i nomi vecchi) -> famiglia del basso.
STYLE_FAMILY = {
    'rock': 'rock', 'hardrock': 'rock', 'halftime': 'rock', 'slowrock': 'ballad', 'metal': 'metal',
    'punk': 'metal', 'pop': 'pop', 'ballad': 'ballad', 'funk': 'funk', 'soul': 'soul', 'rnb': 'soul',
    'motown': 'soul', 'gospel': 'soul', 'hiphop': 'urban', 'trap': 'urban', 'dnb': 'urban', 'dance': 'house',
    'disco': 'disco', 'reggaeton': 'dembow', 'country': 'country', 'reggae': 'reggae', 'neworleans': 'blues',
    'blues': 'blues', 'shuffle': 'blues', 'jazz': 'jazz', 'afrobeat': 'afro', 'afrocuban': 'afrocuban',
    'bossa': 'latin', 'samba': 'latin', 'cumbia': 'latin', 'tango': 'tango', 'middleeastern': 'world',
    'tarantella': 'world', 'prog': 'prog', 'latin': 'latin', 'highlife': 'afro',
}
_STYLE_DENS = {'halftime': -0.2, 'hardrock': 0.1, 'punk': 0.1, 'slowrock': -0.05, 'dnb': -0.1, 'trap': 0.05,
               'samba': 0.15, 'gospel': 0.05}
_SECT_DENS = {'intro': -0.25, 'verse': 0.0, 'chorus': 0.15, 'bridge': 0.05, 'outro': -0.15, 'solo': 0.05}
_SECT_VEL = {'intro': -6, 'chorus': 5, 'outro': -4}

# Mutazioni di grado (solo note deboli; sul tick 0 restano note dell'accordo).
_SWAP = {'third': ('deg6', 'deg2', 'fifth'), 'deg6': ('third', 'fifth'), 'fifth': ('deg6', 'octave', 'deg4'),
         'deg2': ('third',), 'deg4': ('fifth', 'third'), 'octave': ('fifth', 'b7'), 'b7': ('octave', 'deg6'),
         'root': ('octave', 'fifth'), 'seventh': ('octave', 'deg6')}
_OCT = {'root': 'octave', 'octave': 'root', 'fifth': 'fifth_low', 'fifth_up': 'fifth_low', 'fifth_low': 'fifth_up'}

TEMPLATES = {
    4: ((('A', 'A1', 'B', 'F'), 3), (('A', 'A1', 'A2', 'F'), 2), (('A', 'B', 'A1', 'F'), 2), (('A', 'B', 'A', 'F'), 1)),
    3: ((('A', 'A1', 'F'), 2), (('A', 'B', 'F'), 1)),
    2: ((('A', 'F'), 1),),
    1: ((('F',), 1),),
}


class Cell(tuple):
    """(id, note, densita', peso, posto); note = ((tick, ruolo, durata_tick | None, accento), ...)."""
    __slots__ = ()
    id = property(lambda s: s[0])
    notes = property(lambda s: s[1])
    dens = property(lambda s: s[2])
    w = property(lambda s: s[3])
    slot = property(lambda s: s[4])


def parse_cell(text):
    """Note di una cella dalla scrittura compatta; ValueError se non valida."""
    out = []
    for tok in text.split():
        if tok == '-':
            continue
        m = _TOK.match(tok)
        if not m or m.group(1) not in CODES:
            raise ValueError(f'cella {text!r}: {tok!r}')
        tick = int(m.group(2))
        dur = int(m.group(3)) if m.group(3) else None
        role = CODES[m.group(1)]
        acc = 1 if m.group(4) == '!' else (-1 if m.group(4) == '~' or role == 'ghost' else 0)
        if not 0 <= tick < TICKS or (dur is not None and not 0 < dur <= TICKS - tick):
            raise ValueError(f'cella {text!r}: {tok!r} fuori dal movimento')
        if out and tick <= out[-1][0]:
            raise ValueError(f'cella {text!r}: tick non crescenti')
        out.append((tick, role, dur, acc))
    return tuple(out)


def _density(notes, kind):
    n = sum(0.5 if a < 0 else 1.0 for _, _, _, a in notes)
    return min(1.0, n / (4.0 if kind == 'b' else 3.0))


def _build():
    pools = {}
    for fam, spec in FAMILIES.items():
        for kind in ('b', 't'):
            for slot in ('s', 'm', 'e', 'f'):
                pool, seen = [], set()
                for src, w, cells in ((fam, 1.0, spec.get('cells', {}).get(kind, {}).get(slot, ())),
                                      ('gen', 0.5, GENERIC[kind][slot])):
                    for i, text in enumerate(cells):
                        notes = parse_cell(text)
                        if notes in seen:           # una cella comune uguale a una della famiglia: una sola
                            continue
                        seen.add(notes)
                        pool.append(Cell((f'{src}.{kind}.{slot}.{i}', notes, _density(notes, kind), w, slot)))
                pools[(fam, kind, slot)] = tuple(pool)
    return pools


_POOLS = _build()
_FAM = {f: dict(_DEF, **{k: v for k, v in s.items() if k != 'cells'}) for f, s in FAMILIES.items()}


def check_library():
    """Problemi della libreria (lista vuota = tutto a posto): note forti nell'accordo, approcci a fine cella."""
    bad = []
    for (fam, kind, slot), pool in _POOLS.items():
        for c in pool:
            ns = c.notes
            for t, role, d, a in ns:
                if role not in ROLES:
                    bad.append((c.id, 'ruolo', role))
                if a == 1 and role not in CHORD_ROLES:
                    bad.append((c.id, 'accento fuori accordo', role))
                if t == 0 and slot != 'e' and role not in CHORD_ROLES:
                    bad.append((c.id, 'tick 0 fuori accordo', role))
            if slot in ('e', 'f') and (not ns or ns[-1][1] not in APPROACH_ROLES):
                bad.append((c.id, 'senza approccio finale', slot))
            if slot in ('s', 'm') and any(r in APPROACH_ROLES for _, r, _, _ in ns):
                bad.append((c.id, 'approccio fuori posto', slot))
            if not _FAM[fam]['b7'] and any(r == 'b7' for _, r, _, _ in ns):
                bad.append((c.id, 'b7 in una famiglia senza b7', slot))
    return bad


def family_of(drum_style):
    return STYLE_FAMILY.get(drum_style, 'rock')


def kind_of(length_q):
    """'t' per un movimento ternario (3 ottavi o 3 sedicesimi), 'b' altrimenti."""
    n16 = int(round(length_q * 4))
    return 't' if n16 % 3 == 0 and n16 % 4 != 0 else 'b'


# ---------------------------------------------------------------------------------------------- memoria

class History:
    """Memoria del fraseggio (una per sessione della band): frase in corso, battute, celle e motivi recenti."""

    def __init__(self, size=16):
        self.bars = deque(maxlen=size)            # firme delle battute recenti
        self.cells = deque(maxlen=size * 3)       # celle recenti (per pesarle meno)
        self.counts = {}
        self.motifs = deque(maxlen=6)             # motivi A delle frasi recenti
        self.cur = None                           # frase in corso
        self.last = None                          # info sull'ultima battuta: part, pos, len, family, sig
        self.prev_bar = None                      # ultimo bar_index visto
        self.last_key = None                      # (posizione, ruolo) delle note dell'ultima battuta

    def reset(self):
        self.__init__(self.bars.maxlen)

    def _push_cells(self, ids):
        for i in ids:
            if len(self.cells) == self.cells.maxlen:
                old = self.cells[0]
                self.counts[old] -= 1
                if not self.counts[old]:
                    del self.counts[old]
            self.cells.append(i)
            self.counts[i] = self.counts.get(i, 0) + 1


# ------------------------------------------------------------------------------------------- generatore

def _wchoice(rng, items, weights):
    x = rng.random() * sum(weights)
    for it, w in zip(items, weights):
        x -= w
        if x < 0:
            return it
    return items[-1]


def _pick(fam, kind, slot, rng, target, counts, avoid=None):
    pool = _POOLS[(fam, kind, slot)]
    ws = []
    get = counts.get
    for cid, _, dens, w0, _ in pool:            # indici diretti: le property costano, qui gira spesso
        dd = (dens - target) * 6.0
        w = w0 / (1.0 + dd * dd)
        n = get(cid)
        if n:
            w *= 0.3 ** n
        if cid == avoid:
            w *= 0.02
        ws.append(w)
    return _wchoice(rng, pool, ws)


def _slots(n, fill, p_end, rng):
    if n == 1:
        return ['f' if fill else 's']
    s = ['s'] + ['m'] * (n - 1)
    s[-1] = 'f' if fill else ('e' if rng.random() < p_end else 'm')
    return s


def _motif(fam, kinds, slots, rng, target, counts):
    return tuple(_pick(fam, k, sl, rng, target, counts) for k, sl in zip(kinds, slots))


def _best_motif(fam, kinds, slots, rng, target, hist, k=4, differ_from=None):
    best, best_score = None, None
    sigs = {tuple(c.id for c in m) for m in hist.motifs}
    for _ in range(k):
        m = _motif(fam, kinds, slots, rng, target, hist.counts)
        ids = tuple(c.id for c in m)
        score = sum(hist.counts.get(i, 0) for i in ids) + (6 if ids in sigs else 0) + rng.random()
        if differ_from is not None:
            same = sum(1 for a, b in zip(ids, differ_from) if a == b)
            if same * 2 > len(ids) or (len(ids) == 1 and same):
                score += 10
        if best is None or score < best_score:
            best, best_score = m, score
    return best


def _materialize(cells, muts, kinds, b7):
    notes = [list(c.notes) for c in cells]
    for m in muts:
        _apply(notes, m, kinds, b7)
    return notes


def _apply(notes, m, kinds, b7):
    """Applica una mutazione (in posto); le mutazioni non valide si saltano (cosi' si rigiocano sempre)."""
    op, i = m[0], m[1]
    if i >= len(notes):
        return False
    mv = notes[i]
    if op == 'antic':
        if i == 0 or not mv or mv[0][0] != 0:
            return False
        prev = notes[i - 1]
        last = _LAST16[kinds[i - 1]]
        if prev and prev[-1][0] >= last:
            return False
        t, role, d, a = mv.pop(0)
        prev.append((last, role, None, 0 if a < 0 else a))
        return True
    if op in ('ghost', 'add'):
        tick = m[2]
        if any(n[0] == tick for n in mv):
            return False
        mv.append((tick, 'ghost', 2, -1) if op == 'ghost' else (tick, m[3], None, 0))
        mv.sort(key=lambda n: n[0])
        return True
    j = m[2]
    if j >= len(mv):
        return False
    t, role, d, a = mv[j]
    if op == 'oct':
        if role not in _OCT:
            return False
        mv[j] = (t, _OCT[role], d, a)
    elif op == 'deg':
        new = m[3]
        if role in APPROACH_ROLES or (t == 0 and new not in CHORD_ROLES) or (a == 1 and new not in CHORD_ROLES):
            return False
        if new == 'b7' and not b7:
            return False
        mv[j] = (t, new, d, a)
    elif op == 'drop':
        if t == 0 and i == 0:
            return False
        mv.pop(j)
    elif op == 'dead':
        if t == 0 or a != 0 or role in APPROACH_ROLES:
            return False
        mv[j] = (t, role, 2, -1)
    return True


def _gen_mut(rng, notes, kinds, F, intensity, section, only=None):
    """Una mutazione valida a caso per lo stato `notes` (che viene aggiornato), o None. `only`: solo quel tipo."""
    intro = section in ('intro', 'outro')
    ops = (('oct', F['oct'] + (0.3 if section == 'chorus' else 0.0) - (0.2 if intro else 0.0)),
           ('ghost', 0.0 if intro else F['ghost'] * (0.5 + intensity)),
           ('antic', 0.0 if intro else F['synco'] * (0.4 + 0.6 * intensity)),
           ('deg', 0.45),
           ('drop', max(0.0, 0.45 - intensity) + (0.3 if intro else 0.0)),
           ('dead', F['ghost'] * 0.5),
           ('add', max(0.0, intensity - 0.35) * 1.5 + (0.25 if section == 'chorus' else 0.0)))
    names = [o for o, w in ops if w > 0 and (only is None or o == only)] or [only]
    ws = [w for o, w in ops if w > 0 and (only is None or o == only)] or [1.0]
    for _ in range(4):
        op = _wchoice(rng, names, ws)
        cands = []
        for i, mv in enumerate(notes):
            if op == 'antic':
                if i and mv and mv[0][0] == 0 and mv[0][1] in CHORD_ROLES:
                    cands.append(('antic', i))
            elif op == 'ghost':
                ticks = {n[0] for n in mv}
                free = _SWING_FREE if F['swing'] and kinds[i] == 'b' else _FREE16[kinds[i]]
                cands += [('ghost', i, t) for t in free if t not in ticks]
            elif op == 'add':
                for t in (_SWING_FREE if F['swing'] and kinds[i] == 'b' else _ADD[kinds[i]]):
                    if any(n[0] == t for n in mv):
                        continue
                    before = [n[1] for n in mv if n[0] < t]
                    if before and before[-1] in APPROACH_ROLES:
                        continue
                    role = before[-1] if before and before[-1] in CHORD_ROLES and before[-1] != 'ghost' else 'root'
                    cands.append(('add', i, t, role))
            else:
                for j, (t, role, d, a) in enumerate(mv):
                    if role in APPROACH_ROLES:
                        continue
                    if op == 'oct' and role in _OCT:
                        cands.append(('oct', i, j))
                    elif op == 'deg' and role in _SWAP:
                        for new in _SWAP[role]:
                            if (t == 0 or a == 1) and new not in CHORD_ROLES:
                                continue
                            if new == 'b7' and not F['b7']:
                                continue
                            cands.append(('deg', i, j, new))
                    elif op == 'drop' and not (t == 0 and i == 0):
                        cands.append(('drop', i, j))
                    elif op == 'dead' and t and a == 0:
                        cands.append(('dead', i, j))
        if cands:
            m = cands[int(rng.random() * len(cands))]
            if _apply(notes, m, kinds, F['b7']):
                return m
    return None


def _new_phrase(hist, key, bar_index, rng, fam, F, kinds, target, intensity, fixed_start=None):
    rem = 4 - bar_index % 4
    if fixed_start is not None:
        start, length = fixed_start, 4
    else:
        start = bar_index
        length = (2 if rng.random() < F['phrase2'] else 4) if rem == 4 else rem
    tmpl = TEMPLATES[length]
    parts = _wchoice(rng, [t for t, _ in tmpl], [w for _, w in tmpl])
    slots = _slots(len(kinds), False, 0.15 + 0.25 * intensity, rng)
    a = _best_motif(fam, kinds, slots, rng, target, hist)
    a_muts = ()
    if rng.random() < 0.5:
        notes = _materialize(a, (), kinds, F['b7'])
        m = _gen_mut(rng, notes, kinds, F, intensity, 'verse')
        a_muts = (m,) if m else ()
    hist.motifs.append(a)
    ph = dict(key=key, start=start, len=length, parts=parts, A=a, A_muts=a_muts, B=None, slots=slots,
              fill_base='B' if 'B' in parts and rng.random() < 0.35 else 'A')
    hist.cur = ph
    return ph


def _bar(ph, part, hist, rng, fam, F, kinds, target, intensity, section, force_end):
    """(celle, mutazioni) della battuta `part` della frase."""
    a, a_muts = ph['A'], ph['A_muts']
    n = len(kinds)
    if part in ('B', 'F') and ph['B'] is None and (part == 'B' or ph['fill_base'] == 'B'):
        ph['B'] = _best_motif(fam, kinds, ph['slots'], rng, target + 0.08, hist,
                              differ_from=tuple(c.id for c in a))
    if part == 'A':
        cells, muts = list(a), list(a_muts)
    elif part in ('A1', 'A2'):
        cells, muts = list(a), list(a_muts)
        notes = _materialize(cells, muts, kinds, F['b7'])
        for _ in range(1 if part == 'A1' else 2):
            m = _gen_mut(rng, notes, kinds, F, intensity, section)
            if m:
                muts.append(m)
        if len(muts) == len(a_muts) and n > 1:          # niente da mutare: cambia una cella
            i = 1 + int(rng.random() * (n - 1))
            cells[i] = _pick(fam, kinds[i], ph['slots'][i], rng, target, hist.counts, avoid=cells[i].id)
    elif part == 'B':
        cells, muts = list(ph['B']), []
    else:   # 'F': riempimento sull'ultima battuta della frase
        base = ph['B'] if ph['fill_base'] == 'B' and ph['B'] is not None else a
        cells, muts = list(base), []
        cells[-1] = _pick(fam, kinds[-1], 'f', rng, target + 0.25, hist.counts)
        if n >= 3 and intensity > 0.5:
            cells[-2] = _pick(fam, kinds[-2], 'm', rng, min(1.0, target + 0.3), hist.counts, avoid=cells[-2].id)
    if force_end and part != 'F' and n > 1 and cells[-1].slot not in ('e', 'f'):
        cells[-1] = _pick(fam, kinds[-1], 'e', rng, target, hist.counts)
        muts = [m for m in muts if m[1] < n - 1 and not (m[0] == 'antic' and m[1] == n - 1)]
    return cells, muts


def _sig(notes):
    """Firma della battuta: le note (non le celle: due celle uguali o mutazioni diverse con lo stesso esito
    sono la stessa battuta)."""
    return tuple(tuple(mv) for mv in notes)


def _events(notes, mv, kinds, F, kicks, rng, intensity, section, bar_q):
    base_v = 52 + 50 * intensity + _SECT_VEL.get(section, 0)
    evs = []
    for i, (b, d) in enumerate(mv):
        sw = F['swing'] and kinds[i] == 'b'
        for t, role, dt, a in notes[i]:
            if sw:
                t = _SWING.get(t, t)            # se due note cadono insieme resta quella vera (non la ghost)
            evs.append([b + d * t / TICKS, role, None if dt is None else d * dt / TICKS, a, t == 0])
    kick = F['kick']
    if kick and kicks:
        mode, p = kick
        if mode == 'lock':
            p *= 0.5 + 0.5 * intensity
            for k in kicks:
                if not 0 < k < bar_q - 0.1 or abs(k * 4 - round(k * 4)) > 0.05:
                    continue
                if any(abs(e[0] - k) <= _KICK_TOL for e in evs) or rng.random() >= p:
                    continue
                before = [e for e in evs if e[0] < k and e[1] in CHORD_ROLES and e[1] != 'ghost']
                role = before[-1][1] if before else 'root'
                evs.append([k, role, None, 0, False])
        else:
            evs = [e for e in evs if e[0] == 0 or not any(abs(e[0] - k) <= _KICK_TOL for k in kicks)
                   or rng.random() >= p]
    evs.sort(key=lambda e: (e[0], e[3] < 0))
    evs = [e for j, e in enumerate(evs) if j == 0 or e[0] - evs[j - 1][0] > 1e-6]     # una nota per posizione
    out = []
    art = F['art']
    for j, (pos, role, dur, a, strong) in enumerate(evs):
        if pos >= bar_q:
            continue
        nxt = evs[j + 1][0] if j + 1 < len(evs) else bar_q
        gap = min(nxt, bar_q) - pos
        if a < 0:
            dur = min(gap * 0.6, 0.15 if dur is None else dur)
            v = 26 + 24 * intensity
        else:
            dur = gap * art if dur is None else min(dur, gap)
            v = base_v + (8 if a > 0 else 0) + (6 if pos == 0 else 0) + (2 if strong else 0) \
                - (3 if role in APPROACH_ROLES else 0)
        dur = max(0.03, min(dur, bar_q - pos - 0.005))
        v = max(1, min(127, int(v + rng.randint(-3, 3))))
        out.append((round(pos, 6), role, round(dur, 6), v))
    return out


def plan_bar(chord, next_chord, chord_age_beats, bar_q, beats_q, kick_beats, rng, intensity, bar_index=0,
             drum_style='rock', section='verse', history=None):
    """Battuta del basso a fraseggio: [(beat_q, ruolo, durata_q, velocity)] (vedi docstring del modulo).
    `beats_q` gia' filtrati (0 <= b < bar_q, ordinati), `intensity` 0-1."""
    if chord is None or bar_q <= 0:
        return []
    beats = list(beats_q) or [0]
    mv = [(b, (beats[i + 1] if i + 1 < len(beats) else bar_q) - b) for i, b in enumerate(beats)]
    kinds = tuple(kind_of(d) for _, d in mv)
    fam = family_of(drum_style)
    F = _FAM[fam]
    target = max(0.05, min(1.0, 0.12 + 0.7 * intensity + F['dens'] + _SECT_DENS.get(section, 0.0)
                           + _STYLE_DENS.get(drum_style, 0.0)))
    hist = history if history is not None else History()
    key = (fam, kinds)
    if hist.prev_bar is not None and bar_index < hist.prev_bar:
        hist.cur = None                                   # si ricomincia (brano da capo)
    hist.prev_bar = bar_index
    ph = hist.cur
    if ph is None or ph['key'] != key or not ph['start'] <= bar_index < ph['start'] + ph['len']:
        ph = _new_phrase(hist, key, bar_index, rng, fam, F, kinds, target, intensity,
                         fixed_start=None if history is not None else bar_index - bar_index % 4)
    pos = bar_index - ph['start']
    part = ph['parts'][pos]
    force_end = (next_chord is not None and chord_age_beats >= 2 and
                 (next_chord.root != chord.root or next_chord.bass != chord.bass))
    cells, muts = _bar(ph, part, hist, rng, fam, F, kinds, target, intensity, section, force_end)
    notes = _materialize(cells, muts, kinds, F['b7'])
    # energia della battuta (non del motivo): note in piu' se spinge, in meno se e' calma
    if intensity > 0.55:
        for _ in range(1 + (rng.random() < 2 * (intensity - 0.55)) + (section == 'chorus')):
            m = _gen_mut(rng, notes, kinds, F, intensity, section, only='add')
            if m:
                muts.append(m)
    elif intensity < 0.3 and rng.random() < 0.9 - 2 * intensity:
        m = _gen_mut(rng, notes, kinds, F, intensity, section, only='drop')
        if m:
            muts.append(m)
    kicks = list(kick_beats or ())
    inten = max(0.0, min(1.0, intensity))
    last_sig = hist.bars[-1] if hist.bars else None
    for tries in range(6):                                # mai due battute uguali di fila
        sig = _sig(notes)
        evs = _events(notes, mv, kinds, F, kicks, rng, inten, section, bar_q)
        key = tuple((e[0], e[1]) for e in evs)
        if (sig != last_sig and key != hist.last_key) or tries == 5:
            break
        m = _gen_mut(rng, notes, kinds, F, intensity, section)
        if m:
            muts.append(m)
        elif len(cells) > 1:
            i = 1 + int(rng.random() * (len(cells) - 1))
            cells[i] = _pick(fam, kinds[i], cells[i].slot, rng, target, hist.counts, avoid=cells[i].id)
            notes = _materialize(cells, muts, kinds, F['b7'])
    hist.bars.append(sig)
    hist.last_key = key
    ids = tuple(c.id for c in cells)
    hist._push_cells(ids)
    hist.last = dict(part=part, pos=pos, len=ph['len'], family=fam, sig=sig, cells=ids, start=ph['start'])
    return evs


def count_variations(drum_style='rock', beats_q=(0, 1, 2, 3), bar_q=4.0):
    """(motivi di battuta possibili, con una mutazione in piu') per uno stile e un metro: quante battute
    diverse puo' scrivere il generatore (stima per difetto: le frasi le combinano ancora)."""
    import random
    beats = list(beats_q)
    mv = [(b, (beats[i + 1] if i + 1 < len(beats) else bar_q) - b) for i, b in enumerate(beats)]
    kinds = tuple(kind_of(d) for _, d in mv)
    fam = family_of(drum_style)
    F = _FAM[fam]
    n = len(kinds)
    motifs = 1
    for i, k in enumerate(kinds):
        if i == 0:
            motifs *= len(_POOLS[(fam, k, 's')]) if n > 1 else len(_POOLS[(fam, k, 's')]) + len(_POOLS[(fam, k, 'f')])
        elif i == n - 1:
            motifs *= len(_POOLS[(fam, k, 'm')]) + len(_POOLS[(fam, k, 'e')]) + len(_POOLS[(fam, k, 'f')])
        else:
            motifs *= len(_POOLS[(fam, k, 'm')])
    rng = random.Random(0)
    tot = 0
    for _ in range(40):
        cells = _motif(fam, kinds, _slots(n, False, 0.5, rng), rng, 0.5, {})
        notes = _materialize(cells, (), kinds, F['b7'])
        c = 0
        for i, mvn in enumerate(notes):
            c += sum(1 for t in _FREE16[kinds[i]] if t not in {x[0] for x in mvn})
            for t, role, d, a in mvn:
                c += (role in _OCT) + len(_SWAP.get(role, ())) + 1
        tot += c
    return motifs, motifs * (1 + tot // 40)
