"""Batterista automatico: dalle impostazioni di una clip (e da cio' che suona
il resto del brano) alle note di batteria.

Funzione pura (solo libreria standard): stesse impostazioni, stesso `seed` e
stesso brano danno le stesse note. Il risultato ha la forma degli eventi di una
traccia del DAW, [(beat, [status, nota, velocity])], con note-on 0x9n e
note-off 0x8n ordinati per beat (a parita' di beat, prima i note-off).

I pattern stanno in drum_patterns.py / drum_db.py; qui ci sono le regole, cioe'
cosa farebbe un batterista vero:

- Groove. Piano/forte sceglie fra tre famiglie di groove molto diverse
  (cross-stick e hi-hat, rullante pieno, ride/crash); semplice/complesso sceglie
  il groove della famiglia e quante ghost notes e abbellimenti aggiungere.
- Andatura (`pace`). 'half' stende il disegno di una battuta di groove su due
  (in 4/4 il rullante cade sul 3), 'double' ne mette due in una. Anche fill,
  intro e preparazione dei finali la seguono (a meta' velocita' un fill e' uno
  piu' corto disteso, al doppio uno piu' lungo stretto); battute, crash d'arrivo,
  finali sull'accordo tenuto e stacchi restano al tempo del brano.
- Frasi. Le battute si contano dall'inizio della musica: a fine frase da 4 una
  piccola variazione o un fill, a fine 8 e 16 un fill piu' probabile e lungo.
- Ascolto (`context`, da drum_follow.py). Il fill va dove la melodia respira e
  si accorcia se la melodia e' fitta; la dinamica segue quella della band (una
  parte piu' piena suona piu' forte e passa al groove forte, con un fill in
  crescendo e il crash d'arrivo; una piu' vuota scende con un fill morbido);
  negli stacchi suona il colpo con la band e tace fino alla ripresa; i colpi
  d'insieme li accenta; la cassa segue gli attacchi del basso.
- Intro e finale automatici: l'intro solo se la batteria parte prima della
  musica (lunga quanto lo spazio libero), il finale sull'ultimo colpo della
  musica, scelto da come finisce (accordo lungo, colpi secchi, chiusura piano).
- Clip vicine. Un confine di clip da solo non fa nulla: fill di passaggio e
  crash d'arrivo solo se la clip successiva (o precedente) e' davvero diversa.
  Una clip che finisce senza un'altra attaccata chiude comunque una frase: la
  sua ultima battuta ha un fill piu' spesso di una fine da 4 (secondo lo slider).
- Carattere (DRUMMERS). Le stesse regole, ma ognuno col suo vocabolario: quali
  fill preferisce, se prende il groove piu' semplice o piu' ricco, da quando
  passa al ride, dove accenta i piatti, dove mette la cassa, quali piatti a
  inizio frase, e la sua tasca (chi sta avanti, chi dietro). Gli slider contano
  sempre piu' del carattere.
"""

import math
import random
from collections import namedtuple

import drum_db
import drum_patterns as P
import meter

# Note GM (canale 10), usate anche da test e demo.
KICK, RIM, SNARE, CLAP = 36, 37, 38, 39
HAT_CLOSED, HAT_PEDAL, HAT_OPEN = 42, 44, 46
TOM_LOW, TOM_MID, TOM_HIGH, TOM_FLOOR = 41, 45, 48, 43
CRASH, RIDE, RIDE_BELL, CRASH_2, SPLASH, CHINA = 49, 51, 53, 57, 55, 52
TAMBOURINE, COWBELL = 54, 56

SETTINGS_VERSION = 2
STYLES = tuple(P.STYLES)
INTROS = ('auto', 'none', 'always')
ENDINGS = ('auto', 'none', 'always')
PACES = ('half', 'normal', 'double')
KIT_PARTS = ('kick_snare', 'toms', 'hats_ride', 'percussion')
_KICK_SNARE = {35, 36, 37, 38, 39, 40}
_TOMS = {41, 43, 45, 47, 48, 50}
_CYMBALS = {42, 44, 46, 49, 51, 52, 53, 55, 57, 59}
# I piatti degli accenti, con il volume a parte (impostazione 'cymbals').
_ACCENT_CYMBALS = {CRASH, CRASH_2, SPLASH, CHINA}
CYMBALS_DEFAULT = 0.8
# Volume di ogni pezzo del kit (0-1, default 1 = com'era): impostazione -> corsie. Crash, splash e china
# hanno il loro ('cymbals'); le corsie che non sono qui sono percussioni ('vol_perc').
VOLUME_PARTS = {
    'vol_kick': ('k',),
    'vol_snare': ('s', 'x', 'cl'),
    'vol_hihat': ('h', 'p', 'o'),
    'vol_ride': ('r', 'b'),
    'vol_toms': ('t1', 't2', 't3', 'tf'),
    'vol_perc': (),
}
VOLUME_DEFAULT = 1.0
DYNAMICS_DEFAULT = 0.5
HUMANIZER_DEFAULT = 0.5
GHOSTS_DEFAULT = 0.5
# Rullatine: quante e quanto veloci (0 = mai). Sotto meta' poche e a sedicesimi, sopra piu' spesso, a
# trentaduesimi e piu' lunghe.
ROLLS_DEFAULT = 0.4
RUNGS = 6                   # gradini della scala di complessita' (drum_patterns: ladder)
LOUD_STEPS = 5              # livelli di forza: pp, p, mf, f, ff
_ACCENT_LANES = {'c', 'c2', 'ch', 'sp'}


def _crash_every(who, L):
    """Ogni quante battute il piatto sull'1 a inizio frase: 8 a mf, 4 a f e a ff (a ff il tempo e' gia' sul ride:
    un crash ogni 2 battute sopra il ride suonava a raffica), lo spazioso il doppio piu' spesso a ff."""
    return {2: 8, 3: 4, 4: 2 if who['play'] == 'space' else 4}.get(L)


def pad_info():
    """Cosa mostra il pad di ogni punto: le etichette dei gradini di complessita' di ogni stile (rungs3: in 3/4), il backbeat
    delle parti piano di ogni stile, e per ogni batterista e livello di forza chi tiene il tempo, ogni quante
    battute entra il crash e se a 'p' va sul cerchio."""
    rungs = {k: [g['label'] for g in st['ladder']] for k, st in P.STYLES.items()}
    rungs3 = {k: [g['label'] for g in P.WALTZ_FAMILIES[st['meter3']]['ladder']] for k, st in P.STYLES.items()}
    soft = {k: st['soft'] for k, st in P.STYLES.items()}
    loud = {}
    for name, who in DRUMMERS.items():
        loud[name] = [{'time': who['time'][L],
                       'crash': _crash_every(who, L),
                       'xstick': L == 0 or (L == 1 and who['xstick'])} for L in range(LOUD_STEPS)]
    return {'rungs': rungs, 'rungs3': rungs3, 'soft': soft, 'loud': loud, 'steps': [RUNGS, LOUD_STEPS]}


def part_of(note):
    if note in _KICK_SNARE:
        return 'kick_snare'
    if note in _TOMS:
        return 'toms'
    if note in _CYMBALS:
        return 'hats_ride'
    return 'percussion'


_KNEE = 90                  # velocity oltre cui i colpi si comprimono invece di schiacciarsi su 127
NOTE_LEN = 0.125            # beat; i suoni GM di batteria ignorano il note-off
_MIN_LEN = 0.001
_SAME_HIT = 0.004           # due colpi sullo stesso pezzo quasi insieme sono uno (le doppie in secondi le toglie _humanly; i flam a 60 bpm stanno a 0.0175)

# I batteristi: cinque modi di suonare, non cinque generi. Ognuno suona tutti gli stili, ma a modo suo
# (_Player.play_style): quali pezzi usa a ogni forza, cosa aggiunge a ogni gradino di complessita',
# quali fill, dove sta rispetto al tempo. Gli slider contano sempre piu' del carattere: a complessita' 0
# tutti suonano l'essenziale.
#
# Tocco:
#   humanize  quanto si allarga l'umanizzatore (1 = scarto tipico ~7 ms a slider pieno)
#   power     forza dei colpi                      lay       rullante in ritardo (+) o anticipo (-), ms
#   pocket    {corsia: ms} cassa (k), hi-hat (h), ride (r), piatti d'accento (c) in ritardo (+) o anticipo (-)
#   swing16   swing personale sui sedicesimi (solo negli stili a sedicesimi), sopra quello dello slider
#   swing8    swing personale sugli ottavi (negli stili a ottavi)
#   hats      accenti di hi-hat e ride sulle suddivisioni del movimento: (battere, e, &, a)
# Il tempo (lay, pocket, swing) segue l'umanizzatore: a 0 tutto sulla griglia, da 0.5 in su per intero.
#
# Scelte:
#   play      il modo di suonare: clean, space, prog, virt, jazz (_Player.play_style)
#   time      il pezzo che tiene il tempo a ogni forza (pp, p, mf, f, ff): h charleston chiuso, o aperto,
#             r ride, b campana; dove lo stile scrive gia' un altro pezzo (ride del jazz, campana latina)
#             resta il suo
#   ride      voglia di ride nelle sezioni piu' piene del brano (i ritornelli)
#   xstick    il backbeat sul cerchio (cross-stick) anche a forza 'p', non solo a 'pp'
#   ghost     gusto per le ghost notes
#   rolls     rullatine: (quante, quanto veloci), 1 = come dice lo slider
#   fill      voglia di fill; fills: preferenze per le etichette dei fill (1 = neutro); vocab: i fill suoi,
#             in piu' di quelli dello stile
#   fill_dense  spinta verso fill piu' fitti (+) o piu' radi (-); fill_len: movimenti in piu' o in meno
#   kick      voglia di casse in controtempo; double: cassa doppia; synco: cassa sull'ultimo sedicesimo
#             prima del movimento; bass: quanto segue gli attacchi del basso
#   crash     voglia di crash a inizio frase; splash: splash e campana come colori
#   vary      voglia di abbellimenti a fine frase; ends: pesi di (cassa, hi-hat aperto, ghost, splash)
DRUMMERS = {
    # Essenziale: da session, sulla griglia, accenti regolari, fill di rullante puliti, niente di troppo.
    'marco': {'play': 'clean', 'humanize': 0.75, 'power': 1.0, 'lay': 0, 'pocket': {}, 'swing16': 0.0, 'swing8': 0.0,
              'hats': (1.0, 0.82, 0.92, 0.82), 'time': ('h', 'h', 'h', 'h', 'r'),
              'ride': 0.4, 'xstick': False, 'ghost': 0.6, 'rolls': (0.7, 0.35),
              'fill': 0.8, 'fills': {'core': 1.8, 'soft': 1.2, 'dance': 1.2, 'toms': 0.8, 'power': 0.7,
                                     'linear': 0.5, 'funk': 0.6, 'push': 0.6},
              'vocab': '', 'fill_dense': -0.15, 'fill_len': 0.0,
              'kick': 0.8, 'double': 0.0, 'synco': 0.3, 'bass': 1.0,
              'crash': 1.0, 'splash': 0.0, 'vary': 0.6, 'ends': (3, 1, 0.5, 0.3)},
    # Spazioso (rock psichedelico anni '70): dietro il tempo, pochi colpi, charleston che respira, tom profondi
    # e timpano, fill lenti e larghi, crash lunghi nelle parti forti.
    'nico': {'play': 'space', 'humanize': 1.1, 'power': 0.96, 'lay': 12, 'pocket': {'k': 6, 'h': 8, 'r': 8, 'c': 10},
             'swing16': 0.05, 'swing8': 0.0, 'hats': (1.0, 0.72, 0.84, 0.72), 'time': ('h', 'h', 'h', 'o', 'r'),
             'ride': 0.7, 'xstick': False, 'ghost': 0.3, 'rolls': (0.45, 0.2),
             'fill': 0.7, 'fills': {'space': 3.0, 'toms': 1.6, 'drop': 1.5, 'soft': 1.3, 'ttoms': 1.6, 'core': 0.6,
                                    'linear': 0.2, 'funk': 0.2, 'metal': 0.1, 'virt': 0.1, 'power': 0.5},
             'vocab': 'space ttoms', 'fill_dense': -0.35, 'fill_len': 0.8,
             'kick': 0.5, 'double': 0.0, 'synco': 0.0, 'bass': 0.6,
             'crash': 1.2, 'splash': 0.2, 'vary': 0.5, 'ends': (0.5, 3, 0.3, 0.5)},
    # Prog: accenti spostati a gruppi di 3, cassa che si sposta di un ottavo nella seconda battuta, campana del
    # ride e splash come colori, giri di tom melodici.
    'luca': {'play': 'prog', 'humanize': 0.85, 'power': 1.0, 'lay': 2, 'pocket': {'h': -2}, 'swing16': 0.0, 'swing8': 0.0,
             'hats': (1.0, 0.8, 0.9, 0.8), 'time': ('h', 'h', 'h', 'r', 'r'),
             'ride': 0.6, 'xstick': False, 'ghost': 0.8, 'rolls': (1.0, 0.75),
             'fill': 1.1, 'fills': {'prog': 3.0, 'toms': 2.0, 'linear': 1.5, 'gospel': 1.2, 'core': 0.8, 'soft': 0.6,
                                    'drop': 0.6, 'metal': 0.6, 'ttoms': 1.5},
             'vocab': 'prog ttoms', 'fill_dense': 0.15, 'fill_len': 0.4,
             'kick': 1.1, 'double': 0.2, 'synco': 0.6, 'bass': 1.2,
             'crash': 1.0, 'splash': 1.0, 'vary': 1.3, 'ends': (1, 1, 1, 2)},
    # Virtuoso (prog metal): avanti sul tempo, doppia cassa, china e splash, fill lineari a sestine, molto fitto.
    'sara': {'play': 'virt', 'humanize': 0.7, 'power': 1.1, 'lay': -3, 'pocket': {'k': -3, 'c': -3},
             'swing16': 0.0, 'swing8': 0.0, 'hats': (1.15, 0.85, 0.95, 0.85), 'time': ('h', 'h', 'h', 'h', 'r'),
             'ride': 0.5, 'xstick': False, 'ghost': 0.6, 'rolls': (1.2, 1.0),
             'fill': 1.4, 'fills': {'virt': 3.0, 'metal': 2.0, 'linear': 1.8, 'toms': 1.6, 'power': 1.6, 'gospel': 1.4,
                                    'push': 1.2, 'core': 0.6, 'soft': 0.2, 'space': 0.2, 'tpower': 1.6},
             'vocab': 'virt metal gospel tpower', 'fill_dense': 0.4, 'fill_len': 0.8,
             'kick': 1.3, 'double': 1.0, 'synco': 0.4, 'bass': 0.9,
             'crash': 1.3, 'splash': 0.8, 'vary': 1.2, 'ends': (3, 0.5, 0.3, 2)},
    # Jazzista: guida col ride (dalla forza media in su, col pedale sul 2 e sul 4), cassa piuma, rullante che
    # commenta invece di ghost fisse, cross-stick nelle parti piano, fill in terzine, dinamica ampia.
    'anna': {'play': 'jazz', 'humanize': 1.0, 'power': 0.9, 'lay': 5, 'pocket': {'r': -2, 'k': 3},
             'swing16': 0.15, 'swing8': 0.15, 'hats': (0.9, 0.75, 0.85, 0.75), 'time': ('h', 'h', 'r', 'r', 'r'),
             'ride': 1.0, 'xstick': True, 'ghost': 1.0, 'rolls': (0.9, 0.6),
             'fill': 0.9, 'fills': {'jazzf': 3.0, 'jazz': 3.0, 'soft': 1.5, 'tsoft': 1.5, 'core': 0.8, 'funk': 1.0,
                                    'power': 0.2, 'metal': 0.1, 'virt': 0.1},
             'vocab': 'jazzf jazz tsoft', 'fill_dense': -0.1, 'fill_len': -0.3,
             'kick': 0.7, 'double': 0.0, 'synco': 0.3, 'bass': 1.1,
             'crash': 0.8, 'splash': 0.6, 'vary': 1.3, 'ends': (1, 0.5, 3, 1)},
}
# Le corsie che si spostano insieme nella tasca (pocket) del batterista.
_POCKET = {'k': 'k', 'h': 'h', 'o': 'h', 'p': 'h', 'r': 'r', 'b': 'r', 'c': 'c', 'c2': 'c', 'sp': 'c', 'ch': 'c'}


def _unit(value, default):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    return min(1.0, max(0.0, value)) if math.isfinite(value) else default


def is_legacy(settings):
    """Impostazioni complete salvate prima della versione 2 (motore registrato,
    intro/finale scelti a mano). Una richiesta parziale non lo e' mai."""
    return (isinstance(settings, dict) and 'v' not in settings
            and ('engine' in settings or ('seed' in settings and 'kit' in settings)))


def normalize_settings(settings=None):
    """Impostazioni complete e nei limiti, a partire da un dict anche parziale.
    Le impostazioni vecchie (senza 'v') diventano quelle nuove: lo stile
    registrato diventa quello scritto con lo stesso nome, intro e finale
    'nessuno' (il vecchio default) diventano automatici."""
    settings = dict(settings or {})
    if is_legacy(settings):
        for key in ('intro', 'ending'):
            settings[key] = {'none': 'auto', 'count': 'always', 'build': 'always', 'hit': 'always'}.get(
                settings.get(key), settings.get(key))
    style = settings.get('style')
    style = P.LEGACY_STYLES.get(style, style)
    style = style if style in P.STYLES else 'rock'
    drummer = settings.get('drummer')
    drummer = drummer if drummer in DRUMMERS else P.STYLES[style]['drummer']
    kit = settings.get('kit') or {}
    try:
        seed = int(settings.get('seed', 1))
    except (TypeError, ValueError, OverflowError):
        seed = 1
    follow = settings.get('follow', 'auto')
    if not (follow in ('auto', 'none') or (isinstance(follow, int) and not isinstance(follow, bool)
                                           and 0 <= follow < 16)):
        follow = 'auto'
    intro, ending = settings.get('intro'), settings.get('ending')
    pace = settings.get('pace')
    return {
        'v': SETTINGS_VERSION,
        'style': style,
        'drummer': drummer,
        # Il pad ha punti: complessita' sui gradini della scala, forza sui 5 livelli (pp..ff). Valori salvati
        # prima (continui) vanno al punto piu' vicino.
        'complexity': round(rung_of(_unit(settings.get('complexity'), 0.4)) / (RUNGS - 1.0), 4),
        'loudness': round(loud_step(_unit(settings.get('loudness'), 0.5)) / (LOUD_STEPS - 1.0), 4),
        'fill': _unit(settings.get('fill'), 0.5),
        'swing': _unit(settings.get('swing'), P.STYLES[style]['swing']),
        'cymbals': _unit(settings.get('cymbals'), CYMBALS_DEFAULT),
        'dynamics': _unit(settings.get('dynamics'), DYNAMICS_DEFAULT),
        **{key: _unit(settings.get(key), VOLUME_DEFAULT) for key in VOLUME_PARTS},
        'humanizer': _unit(settings.get('humanizer'), HUMANIZER_DEFAULT),
        'ghosts': _unit(settings.get('ghosts'), GHOSTS_DEFAULT),
        'rolls': _unit(settings.get('rolls'), ROLLS_DEFAULT),
        'intro': intro if intro in INTROS else 'auto',
        'ending': ending if ending in ENDINGS else 'auto',
        'follow': follow,
        'pace': pace if pace in PACES else 'normal',
        'kit': {part: bool(kit.get(part, True)) for part in KIT_PARTS},
        'seed': seed,
        # Bloccata: le note restano quelle scritte, qualunque cosa cambi nel brano (drummer_clips).
        'locked': settings.get('locked') is True,
    }


def _differs(a, b):
    """Due sezioni sono diverse abbastanza da meritare un passaggio?"""
    return (a['style'] != b['style'] or a['pace'] != b['pace'] or abs(a['loudness'] - b['loudness']) >= 0.12
            or abs(a['complexity'] - b['complexity']) >= 0.15)


def loud_step(loudness):
    """Il livello di forza (0 pp .. 4 ff) di un valore 0-1."""
    return max(0, min(LOUD_STEPS - 1, int(math.floor(loudness * (LOUD_STEPS - 1) + 0.5))))


def _level_of(loudness):
    """I tre livelli di energia di fill, intro e finali: pp/p, mf, f/ff."""
    step = loud_step(loudness)
    return 0 if step <= 1 else (1 if step == 2 else 2)


def rung_of(complexity, rungs=RUNGS):
    """Il gradino della scala di complessita' di un valore 0-1."""
    return max(0, min(rungs - 1, int(math.floor(complexity * (rungs - 1) + 0.5))))


# Le corsie dei colpi che tengono il tempo, che la forza puo' passare ad altri piatti.
_TIME = {'h'}
_GHOST_MAX = P.DIGIT_VELOCITY['3']       # sul rullante: fino a qui e' una ghost


def _is_ghost(lane, velocity):
    return lane == 's' and velocity <= _GHOST_MAX


def _ghost_amount(g):
    """Quante ghost per lo slider 0-1: fino a meta' (il predefinito) come sempre, sopra cresce tre volte piu' in
    fretta (a 1 vale 2: il doppio delle ghost aggiunte, tutte quelle scritte)."""
    return g if g <= 0.5 else 0.5 + 3.0 * (g - 0.5)


def _ghost_taste(who, slider):
    """Il gusto del batterista per le ghost, che pesa sempre meno sopra il predefinito: a slider pieno conta per
    meta' (il batterista spazioso, 0,3, ne fa come uno da 0,65). Chi lo alza vuole le ghost con chiunque."""
    t = who['ghost']
    return t + (1.0 - t) * max(0.0, min(1.0, (slider - 0.5) * 2)) * 0.5


# ── due mani: la dinamica di fill e rullate ───────────────────────────
_HAND_LANES = frozenset(('s', 't1', 't2', 't3', 'tf'))
_RUN_GAP = 0.34             # movimenti: piu' lontani di cosi' due colpi non sono la stessa frase di mani
_HAND_FLOOR = _GHOST_MAX + 6  # un colpo pieno del rullante, anche il piu' debole, non diventa una ghost
_HAND_WEAK = (0.04, 0.09)   # quanto e' piu' debole la mano che non guida (per frase, entro questi due)


def _beat_weight(pos):
    """Il peso del punto nel movimento: battere pieno, levare un po' meno, sedicesimi e terzine piu' leggeri,
    trentaduesimi ancora meno. Si somma al metro gia' scritto nei fill (drum_db._metric), che da solo e' poco."""
    f = pos % 1.0
    near = lambda x: abs(f - x) < 0.02 or abs(f - x - 1) < 0.02  # noqa: E731
    if near(0.0):
        return 1.0
    if near(0.5):
        return 0.95
    if near(1 / 3.0) or near(2 / 3.0):
        return 0.9
    if near(0.25) or near(0.75):
        return 0.88
    return 0.8


def _hand_shape(hits, key, amount=1.0):
    """Toglie la mitragliata a fill e rullate: nelle frasi di colpi fitti su rullante e tom (almeno 4 colpi,
    a meno di _RUN_GAP l'uno dall'altro) le due mani non battono uguali. Il battere pesa piu' del levare e
    delle suddivisioni, la mano che non guida e' piu' debole (ogni frase un po' diversa), il primo colpo su
    un tamburo nuovo ha un accento, gli accenti scritti (piu' forti dei vicini) restano e si staccano di piu',
    gli ultimi colpi spingono verso l'arrivo e ogni colpo ha un suo scarto. Le ghost restano ghost (si
    muovono solo dentro la loro fascia), un colpo pieno non scende fra le ghost. `amount` 0 = come scritto.
    Le estrazioni dipendono da `key`: lo stesso fill nello stesso posto suona uguale."""
    if amount <= 0:
        return hits
    idx = sorted((i for i, h in enumerate(hits) if h[1] in _HAND_LANES and h[2] > 0), key=lambda i: hits[i][0])
    if len(idx) < 4:
        return hits
    # Colpi -> battute di mano (colpi insieme, es. due tom, sono un colpo solo) -> frasi.
    strokes = []
    for i in idx:
        if strokes and abs(hits[i][0] - strokes[-1][0]) < 0.02:
            strokes[-1][1].append(i)
        else:
            strokes.append([hits[i][0], [i]])
    runs, cur = [], [strokes[0]]
    for st in strokes[1:]:
        if st[0] - cur[-1][0] > _RUN_GAP:
            runs.append(cur)
            cur = []
        cur.append(st)
    runs.append(cur)
    rnd = random.Random(key)
    out = list(hits)
    lo_ghost, ghost_top = P.DIGIT_VELOCITY['1'], _GHOST_MAX
    for run in runs:
        weak = _HAND_WEAK[0] + (_HAND_WEAK[1] - _HAND_WEAK[0]) * rnd.random()
        lead = 0 if rnd.random() < 0.8 else 1          # quasi sempre la destra sul primo colpo
        if len(run) < 4:
            for _ in run:
                rnd.random()
            continue
        n = len(run)
        vel = [max(hits[i][2] for i in st[1]) for st in run]
        prev_lane = None
        for j, (pos, members) in enumerate(run):
            jit = (rnd.random() + rnd.random() - 1.0) * 0.07   # ~±3% tipico, punte al 7%
            lane = hits[members[0]][1]
            # Accento scritto: piu' forte della media dei vicini (il contorno del fill escluso).
            near = [vel[k] for k in (j - 1, j + 1) if 0 <= k < n]
            written = bool(near) and vel[j] > 1.12 * (sum(near) / len(near))
            f = 1.0
            if written:
                f *= 1.06
            else:
                f *= _beat_weight(pos)
                if (j + lead) % 2:
                    f *= 1.0 - weak
                if prev_lane is not None and lane != prev_lane:
                    f *= 1.07                          # il primo colpo sul tamburo nuovo
            if j >= n - 2:
                f = max(f, 1.0) * (1.04 if j == n - 1 else 1.0)   # gli ultimi spingono verso l'arrivo
            f = 1.0 + (f * (1.0 + jit) - 1.0) * amount
            prev_lane = lane
            for i in members:
                p, ln, v, g = out[i]
                ghost = g == 'ghost' or _is_ghost(ln, v)
                nv = v * (1.0 + (f - 1.0) * (0.5 if ghost else 1.0))
                if ghost:
                    nv = min(ghost_top, max(lo_ghost, nv))
                elif ln == 's' and nv < _HAND_FLOOR + 24:
                    # Pavimento morbido: vicino alle ghost i colpi si stringono ma restano diversi fra loro.
                    nv = _HAND_FLOOR + 24 * math.exp((nv - _HAND_FLOOR - 24) / 24.0)
                out[i] = (p, ln, int(min(127, max(1, round(nv)))), g)
    return out


class _Player:
    """Le decisioni di un batterista con certe impostazioni su un certo brano.
    Ogni decisione dipende solo dalla battuta del brano (non dalla clip): due
    clip uguali una dopo l'altra suonano come una sola."""

    def __init__(self, s, bar_len, ctx, feel=None, shape=None):
        self.s = s
        self.bar_len = bar_len
        self.feel = feel
        self.ctx = ctx
        if shape is not None and shape.bricks:
            self.db = drum_db.style_db(s['style'], bar_len, None, shape.bricks, shape.mode)
        else:
            self.db = drum_db.style_db(s['style'], bar_len, feel)
        self.who = DRUMMERS[s['drummer']]
        # Il gradino della scala di complessita' (il pad ha un punto per gradino).
        self.rung = rung_of(s['complexity'], len(self.db['ladder']))
        self.cx = self.rung / float(max(1, len(self.db['ladder']) - 1))
        # Passo piu' fitto per i colpi del groove (None = la griglia dello stile): negli ottavi un movimento
        # e' una croma, e i sedicesimi del materiale diventerebbero trentaduesimi. Piatti, ghost e percussioni
        # restano sulle pulsazioni (gli ottavi): l'hi-hat a sedicesimi in 7/8 sarebbe una mitragliatrice.
        # Cassa e rullante fuori dalle pulsazioni (sedicesimi) solo con un groove complesso.
        self.step = shape.step if shape is not None else None
        self.light_step = max(1.0, self.step) if self.step is not None else None
        if self.step is not None and self.cx < 0.6:
            self.step = self.light_step
        # La suddivisione degli abbellimenti di fine frase: un sedicesimo del brano, una croma in terzine.
        compound = shape is not None and shape.mode == 'compound'
        self.triplets = compound
        # Una croma del brano in movimenti: la griglia su cui cade il colpo finale (la musica suonata a mano
        # non e' quantizzata). Metro dispari (5/8, 7/8, 5/4...): niente finali a gesti in quarti di 4/4.
        self.eighth = 1 / 3.0 if compound else 0.5 / (shape.scale if shape is not None else 1.0)
        self.odd = shape is not None and bool(shape.bricks) and bar_len not in (3, 4)
        self.sub = 1 / 3.0 if compound else max(0.25, shape.step if shape is not None and shape.step else 0.25)
        # La croma in levare del movimento: a meta' nei metri dritti, l'ultima terzina negli stili in terzine.
        self.off8 = 2 / 3.0 if compound or self.db['grid'] == 3 else 0.5
        # Al doppio restano i colpi leggeri sulla griglia dello stile o sulle crome (in terzine solo la griglia).
        self.dense = (self.db['grid'],) if compound else (self.db['grid'], 2)
        self.origin = ctx.music_bar() if ctx else 0
        # Lo slider conta piu' del carattere: il carattere sposta un poco quanto spesso, molto quali e quanto lunghi.
        self.F = min(1.0, s['fill'] * (0.8 + 0.2 * self.who['fill']))
        # Quanto le due mani si sentono in fill e rullate: con lo slider Dinamica (a 0,5 per intero).
        self.hands = min(1.4, 0.4 + 1.2 * s['dynamics'])
        self._loud = {}
        # Quanto piu' lenti suonano fill, intro e finali: l'andatura del groove, vista dal tempo.
        self.stretch = {'half': 2.0, 'double': 0.5}.get(s['pace'], 1.0) * (shape.stretch if shape is not None else 1)
        # I fill: quelli dello stile piu' quelli del batterista.
        self.fills = _fills_for(self.db, self.who['vocab'])
        self.db = dict(self.db, fills=self.fills)
        self.set_tempo(120.0)

    def set_tempo(self, bpm):
        """I passi delle rullatine al tempo `bpm` (movimenti al minuto): un sedicesimo e un trentaduesimo del
        brano (negli stili in terzine una terzina di croma e una sestina). Il trentaduesimo piu' fitto di
        ~48 ms non lo suona nessuno pulito: li' la rullatina veloce torna a sedicesimi."""
        if self.db['grid'] == 3 and not self.triplets:
            self.roll16, self.roll32 = 1 / 3.0, 1 / 6.0
        else:
            self.roll16, self.roll32 = self.eighth / 2, self.eighth / 4
        ms = 60000.0 / max(1.0, float(bpm))
        self.roll_fast = self.roll32 if self.roll32 * ms >= 48 else self.roll16
        # Quanto si muovono nel tempo i colpi di una rullatina (oltre all'umanizzatore del _render): al massimo
        # meta' del suo scarto tipico, in movimenti; a umanizzatore 0 niente.
        self.roll_loose = 0.5 * HUMAN_MS * self.who['humanize'] * self.s['humanizer'] / ms

    def on_step(self, pos, light=False):
        """La posizione cade sul passo del metro (sempre, senza passo); `light` per piatti, ghost e percussioni."""
        step = self.light_step if light else self.step
        return step is None or abs(pos / step - round(pos / step)) < 1e-6

    def keeps(self, hit):
        """Il colpo del groove sta sul passo del metro."""
        return self.on_step(hit[0], _light(hit))

    def phrase(self, bar):
        """La battuta nella frase, da 1, contata dall'inizio della musica."""
        return bar - self.origin + 1

    # ── dinamica ──────────────────────────────────────────────────────
    def loudness(self, bar):
        """Forza effettiva: quella della clip, spostata dalla dinamica della band
        nella frase da 4 battute (la musica piu' piena spinge, la piu' vuota frena)."""
        got = self._loud.get(bar)
        if got is None:
            got = self.s['loudness']
            ctx = self.ctx
            if ctx is not None and ctx.mean_energy > 0:
                first = self.origin + (bar - self.origin) // 4 * 4
                values = [ctx.bar_energy(b) for b in range(first, first + 4)]
                # Una battuta quasi vuota (uno stacco) non abbassa tutta la frase.
                values = [e for e in values if e > 0.4 * max(values)] if max(values) > 0 else []
                if values:
                    got += 0.55 * (sum(values) / len(values) - ctx.mean_energy)
            got = min(1.0, max(0.0, got))
            self._loud[bar] = got
        return got

    def ld(self, bar):
        """Il livello di forza della battuta: 0 pp, 1 p, 2 mf, 3 f, 4 ff."""
        return loud_step(self.loudness(bar))

    def level(self, bar):
        """L'energia di fill, intro e finali: 0 piano, 1 medio, 2 forte."""
        return _level_of(self.loudness(bar))

    # ── groove ────────────────────────────────────────────────────────
    def groove(self, bar, rng):
        """Colpi di una battuta di groove, prima dell'orchestrazione: [(pos, corsia, velocity, abbellimento)].
        Il gradino di complessita' decide le note; il batterista il modo; lo slider delle ghost quante ghost."""
        groove = self.db['ladder'][self.rung]
        hits = [(pos, lane, vel, 0) for pos, lane, vel, orn in self.pattern(groove, bar)
                if not orn or self.rung >= 3]
        hits = self.play_style(bar, hits)
        hits = self.ghosts(bar, hits)
        hits = self.details(bar, hits)
        hits = self.rolls(bar, hits)
        return _exclusive(hits)

    def pattern(self, groove, bar):
        """Il disegno scritto di `groove` che cade nella battuta `bar` del brano,
        letto all'andatura chiesta."""
        pace, rel, bars = self.s['pace'], bar - self.origin, groove['bars']
        if pace == 'half':
            half = self.bar_len / 2.0
            first = rel % 2 * half
            return [((pos - first) * 2, lane, vel, orn)
                    for pos, lane, vel, orn in groove['hits'][rel // 2 % bars]
                    if first <= pos < first + half]
        if pace != 'double':
            return groove['hits'][rel % bars]
        out, grid = [], self.db['grid']
        for part in range(2):
            for pos, lane, vel, orn in groove['hits'][(2 * rel + part) % bars]:
                pos = (part * self.bar_len + pos) / 2.0
                # Piatti e ghost piu' fitti della griglia dello stile (o degli ottavi)
                # diventerebbero una mitragliatrice: si lasciano.
                light = lane in ('h', 'o', 'r') or (lane == 's' and vel < 50)
                if light and all(abs(pos * n - round(pos * n)) > 1e-6 for n in self.dense):
                    continue
                out.append((pos, lane, vel, orn))
        return out

    def play_style(self, bar, hits):
        """Il modo di suonare del batterista sul gradino scritto. A gradino 0 resta l'essenziale per tutti."""
        play, rung, bar_len = self.who['play'], self.rung, self.bar_len
        k = self.phrase(bar)
        quarter = lambda p: abs(p - round(p)) < 1e-6  # noqa: E731
        eighth = lambda p: abs(p * 2 - round(p * 2)) < 1e-6  # noqa: E731
        rnd = random.Random(f"{self.s['seed']}:play:{bar}")
        r = [rnd.random() for _ in range(8)]
        out = list(hits)
        if play == 'space':
            # Mezzo tempo dal gradino 1 (in 4/4 a griglia dritta): il rullante sul 3 invece che sul 2 e sul 4,
            # la cassa lascia il 3 al rullante.
            if rung >= 1 and bar_len == 4 and self.db['grid'] == 4 and not self.db['bricks']:
                backs = [h for h in out if h[1] in ('s', 'x') and not _is_ghost(h[1], h[2]) and h[0] in (1.0, 3.0)]
                if backs:
                    lane, vel = backs[0][1], max(h[2] for h in backs)
                    out = [h for h in out if h not in backs and not (h[1] == 'k' and abs(h[0] - 2.0) < 0.02)]
                    out.append((2.0, lane, vel, 0))
            # Pochi colpi: fino al gradino 3 il charleston in quarti, mai sedicesimi; le casse in controtempo
            # solo dal gradino 3; ogni due battute il charleston si apre sull'ultima croma e respira.
            if rung <= 3:
                out = [h for h in out if not (h[1] in ('h', 'o', 'r') and not quarter(h[0]))]
            else:
                out = [h for h in out if not (h[1] == 'h' and not eighth(h[0]))]
            if rung <= 2:
                out = [h for h in out if not (h[1] == 'k' and not quarter(h[0]))]
            if rung >= 1 and k % 2 == 0 and bar_len >= 3:
                at = bar_len - 1 + self.off8
                out = [h for h in out if not (abs(h[0] - at) < 0.02 and h[1] == 'h')] + [(at, 'o', 90, 0)]
        elif play == 'prog':
            # Accenti a gruppi di 3 crome che scavalcano la battuta (dal gradino 1; sul ride sono campana).
            # Cassa a gruppi di crome 3+3+2 (gradini 1-3, in 4/4 dritto): 1, 2&, 4. Negli stili in terzine
            # l'emiolia: terzine di quarto sugli ultimi due movimenti.
            if 1 <= rung <= 3 and bar_len == 4 and not self.db['bricks'] and any(h[1] == 'k' for h in out):
                spots = (1.5, 3.0) if self.db['grid'] == 4 else (2.0, 8 / 3.0, 10 / 3.0)
                lo = 1e-9 if self.db['grid'] == 4 else 2 - 1e-9
                out = [h for h in out if not (h[1] == 'k' and lo < h[0] < 3.5 - 1e-9)]
                out += [(p, 'k', 98, 0) for p in spots]
            # Dal gradino 2 l'accento e' il charleston che si apre (sul ride la campana).
            if rung >= 1:
                base = (k - 1) * bar_len * 2
                acc = lambda p: (base + round(p * 2)) % 3 == 0  # noqa: E731
                out = [(p, 'o' if lane == 'h' and rung >= 2 and acc(p) else lane,
                        min(127, v + 22) if acc(p) else max(30, v - 8), g)
                       if lane in ('h', 'r', 'b') and eighth(p) else (p, lane, v, g) for p, lane, v, g in out]
            # Nella seconda battuta della coppia una cassa si sposta di un ottavo (dal gradino 2).
            if rung >= 2 and k % 2 == 0:
                moves = sorted(h for h in out if h[1] == 'k' and h[0] > 0.4)
                if moves:
                    h = moves[int(r[0] * len(moves))]
                    to = h[0] + 0.5 if h[0] + 0.5 < bar_len else h[0] - 0.5
                    if not any(abs(x[0] - to) < 0.02 and x[1] in ('k', 's') for x in out):
                        out[out.index(h)] = (to, 'k', h[2], 0)
            # Cassa a gruppi di 3 sedicesimi sugli ultimi due movimenti, a frase alterna (gradino 4 in su).
            if rung >= 4 and k % 4 == 2 and self.db['grid'] == 4 and bar_len == 4:
                out = [h for h in out if not (h[1] == 'k' and h[0] >= 2)]
                out += [(2.0 + 0.75 * i, 'k', 92 if i % 2 == 0 else 80, 0) for i in range(3)]
            if rung >= 4 and k % 4 == 0 and bar_len >= 3:
                out.append((bar_len - 1 + self.off8, 'sp', 88, 0))
        elif play == 'virt':
            # Doppia cassa che cresce con la scala: crome su tutta la battuta (gradino 1), sedicesimi
            # sull'ultimo movimento delle battute pari (2) o di tutte (3), sugli ultimi due (4), ovunque (5).
            # In terzine: crome in terzina, e dal gradino 4 tutte le terzine.
            if bar_len >= 3:
                e, q = (0.5, 0.25) if self.db['grid'] == 4 else (1 / 3.0, 1 / 3.0)
                runs = {1: [(0, e)],
                        2: [(0, e)] + ([(bar_len - 1, q)] if k % 2 == 0 else []),
                        3: [(0, e), (bar_len - 1, q)],
                        4: [(0, e), (bar_len - 2, q)],
                        5: [(0, q)]}.get(rung, [])
                for lo, step in runs:
                    out = [h for h in out if not (h[1] == 'k' and h[0] >= lo - 1e-9)]
                    n = int(round((bar_len - lo) / step))
                    out += [(lo + i * step, 'k', 96 if i % 2 == 0 else 86, 0) for i in range(n)
                            if not any(abs(x[0] - (lo + i * step)) < 0.02 and x[1] == 's' for x in out)]
            # Dal gradino 4 il tempo sul ride (il charleston a sedicesimi con la doppia cassa sotto impasta).
            if rung >= 4:
                out = [(p, 'r' if lane == 'h' else lane, v, g) for p, lane, v, g in out]
            if rung >= 3 and k % 4 == 0 and bar_len >= 3:
                out.append((bar_len - 1 + self.off8, 'sp', 92, 0))
            # Charleston in sedicesimi dal gradino 2 (dove il groove lo scrive in ottavi).
            if rung >= 2 and self.db['grid'] == 4:
                hats = {round(h[0], 3) for h in out if h[1] in ('h', 'o')}
                if hats and all(abs(p * 2 - round(p * 2)) < 1e-6 for p in hats):
                    out += [(p + 0.25, 'h', 64, 0) for p in sorted(hats) if p + 0.25 < bar_len]
        elif play == 'jazz':
            # Cassa piuma: tutti i movimenti, appena sfiorati (dal gradino 1).
            if rung >= 1:
                beats = {round(h[0]) for h in out if h[1] == 'k' and quarter(h[0])}
                out += [(float(b), 'k', 34, 0) for b in range(bar_len) if b not in beats]
            # Il rullante commenta: le ghost scritte lasciano il posto a uno o due colpi sulle crome in levare
            # (dal gradino 2), e una bomba di cassa (dal 4).
            if rung >= 2:
                out = [h for h in out if not _is_ghost(h[1], h[2])]
                spots = [b + self.off8 for b in range(bar_len)
                         if not any(abs(x[0] - (b + self.off8)) < 0.02 and x[1] in ('s', 'x', 'k') for x in out)]
                for i in range(1 + (rung >= 3)):
                    if spots and r[1 + i] < 0.85:
                        at = spots.pop(int(r[3 + i] * len(spots)))
                        out.append((at, 's', 58 + int(14 * r[5]), 0))
            if rung >= 4 and r[6] < 0.5:
                spots = [b + self.off8 for b in range(bar_len)
                         if not any(abs(x[0] - (b + self.off8)) < 0.02 and x[1] in ('s', 'k') for x in out)]
                if spots:
                    out.append((spots[int(r[7] * len(spots))], 'k', 92, 0))
        return out

    def ghosts(self, bar, hits):
        """Le ghost: quelle scritte nel gradino (dal 3) restano secondo lo slider; dal gradino 4 se ne aggiungono
        sulle suddivisioni libere. Slider a 0: nessuna. Sopra il predefinito (0,5) ne arrivano di piu' anche dove
        di solito sono poche: quelle attorno al backbeat al gradino 3 e col jazzista che commenta."""
        s, who, rung = self.s, self.who, self.rung
        if not s['ghosts']:
            return [h for h in hits if not _is_ghost(h[1], h[2])]
        g = _ghost_amount(s['ghosts'])
        extra = max(0.0, g - 0.5)                  # 0 fino al predefinito, 1,5 a slider pieno
        taste = _ghost_taste(who, s['ghosts'])
        keep = min(1.0, (0.3 + 0.7 * g) * (0.6 + 0.4 * taste))
        rnd = random.Random(f"{s['seed']}:gh:{bar}")
        out = [h for h in hits if not _is_ghost(h[1], h[2]) or rnd.random() < keep]
        grid = self.db['grid']
        if rung < 3:
            return self.sparse_ghosts(bar, out, g, grid, extra)
        if rung < 4:
            return self.sparse_ghosts(bar, out, extra, grid, extra) if extra else out

        draws = random.Random(f"{s['seed']}:ghost:{bar}")
        draws = [(draws.random(), draws.random()) for _ in range(self.bar_len * grid)]
        p = g * 0.3 * taste * (rung - 3)
        taken = {round(h[0], 3) for h in out if h[1] in ('s', 'x', 'cl')}
        loud = [h[0] for h in out if h[1] in ('s', 'cl') and h[2] > 70]
        for step, (x, y) in enumerate(draws):
            pos = step / grid
            if step % grid == 0 or x >= p or round(pos, 3) in taken or any(abs(pos - t) < 0.3 for t in loud):
                continue
            out.append((pos, 's', P.DIGIT_VELOCITY['1' if y < 0.5 else '2'], 0))
        return out

    def sparse_ghosts(self, bar, hits, g, grid, extra=0.0):
        """Le ghost dei ritmi semplici (gradini 0-2, che non ne scrivono): poche, nei posti di sempre, cioe'
        l'ultima suddivisione prima del movimento che segue un backbeat (il '2' di '8..2') o, piu' di rado, la
        suddivisione subito dopo. Quante dipende dallo slider (`g`, gia' passato da _ghost_amount) e dal gusto
        del batterista: a slider 0 nessuna. Il jazzista dal gradino 2 commenta invece di fare ghost: li' se ne
        aggiungono solo con lo slider sopra il predefinito (`extra`)."""
        if self.who['play'] == 'jazz' and self.rung >= 2:
            if not extra:
                return hits
            g = extra
        rnd = random.Random(f"{self.s['seed']}:sgh:{bar}")
        p = g * _ghost_taste(self.who, self.s['ghosts']) * (0.7 + 0.15 * self.rung)
        taken = {round(h[0], 3) for h in hits if h[1] in ('s', 'x', 'cl')}
        backs = sorted(h[0] for h in hits if h[1] in ('s', 'x', 'cl') and h[2] > 70)
        out = list(hits)
        for t in backs:
            for pos, chance in ((t + (grid - 1) / grid, p), (t + 1.0 / grid, p * 0.35)):
                x, y = rnd.random(), rnd.random()
                if x >= chance or pos >= self.bar_len - 1e-6 or round(pos, 3) in taken \
                        or any(abs(pos - b) < 1.0 / grid - 1e-6 for b in backs):
                    continue
                taken.add(round(pos, 3))
                out.append((pos, 's', P.DIGIT_VELOCITY['1' if y < 0.5 else '2'], 0))
        return out

    def details(self, bar, hits):
        """Piccoli tocchi battuta per battuta, solo dai gradini che li prevedono: una cassa in piu', un
        hi-hat aperto, una cassa doppia, un flam, una rullatina. Ogni battuta ha i suoi candidati con
        estrazioni fisse (dal seed e dalla battuta): tornando allo stesso punto del pad si ritrova la stessa
        battuta. La forza non c'entra (cambia i pezzi, non le note)."""
        s, bar_len, who, rung = self.s, self.bar_len, self.who, self.rung
        if rung == 0:
            return hits
        rnd = random.Random(f"{s['seed']}:det:{bar}")
        r = [rnd.random() for _ in range(16)]
        grid = self.db['grid']
        k = self.phrase(bar)
        out = list(hits)
        lanes = {h[1] for h in out}
        offbeats = ([st / grid for st in range(bar_len * grid) if st % grid and self.on_step(st / grid)]
                    or [float(b) for b in range(1, bar_len)])
        eighths = [p for p in offbeats if abs(p * 2 - round(p * 2)) < 1e-6 and self.on_step(p, True)] \
            or [float(b) for b in range(1, bar_len)]
        taken = lambda pos, which: any(abs(h[0] - pos) < 0.02 and h[1] in which for h in out)  # noqa: E731
        loud_hit = lambda pos: any(abs(h[0] - pos) < 0.2 and h[1] in ('s', 'cl') and h[2] > 70  # noqa: E731
                                   for h in out)
        pick = lambda seq, x: seq[min(len(seq) - 1, int(x * len(seq)))]  # noqa: E731
        if rung >= 2:
            # Una cassa in piu' su una croma in levare libera.
            pos = pick(eighths, r[0])
            if r[1] < 0.12 * (rung - 1) * who['kick'] and not taken(pos, ('k',)) and not loud_hit(pos):
                out.append((pos, 'k', 84, 0))
            # Hi-hat aperto su un controtempo (dove il tempo e' sul charleston).
            pos = pick([p for p in eighths if p >= 1] or eighths, r[2])
            if 'h' in lanes and r[3] < 0.12 + 0.08 * (rung - 2) and not taken(pos, ('o',)):
                out = [h for h in out if not (abs(h[0] - pos) < 0.02 and h[1] == 'h')]
                out.append((pos, 'o', 86, 0))
        if rung >= 3:
            # Cassa doppia: un ottavo dopo una cassa sul movimento.
            off = 0.5 if grid == 4 else 2 / 3.0
            doubles = [h[0] + off for h in out if h[1] == 'k' and abs(h[0] - round(h[0])) < 0.01 and h[2] > 50
                       and h[0] + off < bar_len and self.on_step(h[0] + off)
                       and not taken(h[0] + off, ('k',)) and not loud_hit(h[0] + off)]
            if doubles and r[4] < 0.2 * who['double'] * (rung - 2):
                out.append((pick(sorted(doubles), r[5]), 'k', 82, 0))
        if rung >= 4:
            # Cassa sincopata: l'ultimo sedicesimo prima di un movimento, che lo spinge.
            if grid == 4:
                spots = [b + 0.75 for b in range(bar_len - 1) if self.on_step(b + 0.75)
                         and not taken(b + 0.75, ('k',)) and not loud_hit(b + 0.75) and not taken(b + 1.0, ('k',))]
                if spots and r[6] < 0.3 * (rung - 3) * who['synco']:
                    out.append((pick(spots, r[7]), 'k', 76, 0))
            # Flam o drag sull'ultimo backbeat (sono ghost anche loro: seguono lo slider); mai in prima battuta.
            backbeat = sorted((h for h in out if h[1] in ('s', 'cl') and h[2] > 70 and not h[3]), key=lambda h: h[0])
            if backbeat and k > 1 and s['ghosts'] and r[8] < 0.25 * (rung - 3):
                h = backbeat[-1]
                out[out.index(h)] = (h[0], h[1], h[2], 'flam' if r[9] < 0.6 else 'drag')
        if rung >= 5 and s['ghosts'] and k % 2 == 0 and grid == 4 and r[10] < 0.5 \
                and not any(abs(h[0] - (bar_len - 0.25)) < 0.02 and h[1] == 's' for h in out):
            # Rullatina sugli ultimi sedicesimi (a fine coppia di battute).
            out += [(bar_len - 0.5, 's', P.DIGIT_VELOCITY['2'], 0), (bar_len - 0.25, 's', P.DIGIT_VELOCITY['3'], 0)]
        return out

    # ── rullatine ─────────────────────────────────────────────────────
    def roll_odds(self):
        """(quante, quanto veloci) per lo slider delle rullatine e il gusto del batterista. Le quante crescono
        con la complessita' (a gradino 0 nessuna: l'essenziale resta essenziale); la velocita' e' la probabilita' di una rullatina a
        trentaduesimi invece che a sedicesimi: sotto 0,15 mai, a slider pieno quasi sempre."""
        r = self.s['rolls']
        amount, speed = self.who['rolls']
        many = r * amount * (0.22 + 0.13 * self.rung) if self.rung else 0.0
        fast = min(1.0, max(0.0, (r - 0.15) * 1.4 + (speed - 0.5) * 0.6))
        return many, fast

    def _swell(self, rnd, n, lo, hi):
        """n velocity che salgono da `lo` a `hi` con una curva ogni volta diversa (a volte sale subito, a volte
        resta giu' e si apre alla fine) e un filo di scarto su ogni colpo: mai la stessa scala due volte."""
        if n == 1:
            return [hi]
        bend = 0.6 + 1.8 * rnd.random()
        return [lo + (hi - lo) * (j / float(n - 1)) ** bend + (rnd.random() * 2 - 1) * 2.5 for j in range(n)]

    def _loosen(self, rnd, pos):
        """Le posizioni di una rullatina (senza il colpo d'arrivo) un poco fuori griglia: una spinta comune
        verso l'arrivo (chi corre, chi trattiene) piu' uno scarto per colpo, entro self.roll_loose."""
        a = self.roll_loose
        if a <= 0 or not pos:
            return pos
        rush = rnd.random() * 1.3 - 0.3
        n = len(pos)
        return [p + a * (0.6 * rush * (1 - j / float(n)) + 0.4 * (rnd.random() * 2 - 1)) for j, p in enumerate(pos)]

    def rolls(self, bar, hits):
        """Rullatine dentro il groove: una spinta di ghost rapide che porta al backbeat ('tr-TA', 'trr-TA',
        a volte con un respiro prima del TA) e, piu' rara, un doppio colpo di ghost (la sinistra da sola) su
        una suddivisione libera. Sono abbellimenti: al massimo 4 colpi, l'arrivo e' il backbeat. I colpi hanno
        l'abbellimento 'roll': passano il passo del metro (sono trentaduesimi voluti) e restano sul rullante
        anche dove la forza manda il backbeat sul cerchio. Le estrazioni sono fisse per battuta."""
        many, fast_p = self.roll_odds()
        if not many or self.bar_len < 2:
            return hits
        rnd = random.Random(f"{self.s['seed']}:roll:{bar}")
        r = [rnd.random() for _ in range(12)]
        out = list(hits)
        snare = ('s', 'x', 'cl')
        busy = lambda a, b: any(a - 1e-6 < h[0] < b - 1e-6 and h[1] in snare  # noqa: E731
                                and not _is_ghost(h[1], h[2]) for h in out)
        backs = sorted({h[0] for h in out if h[1] == 's' and h[2] > 70 and not h[3] and h[0] >= 1 - 1e-6})
        led = 0
        for i, b in enumerate(backs[:2]):
            if r[2 * i] >= many * 0.9:
                continue
            fast = r[2 * i + 1] < fast_p
            step = self.roll_fast if fast else self.roll16
            # Quanti colpi: a sedicesimi sempre 2 ('ta-ta-TA'); veloci 2, 3 o 4, piu' lunghi con lo slider alto.
            n = 2 if not fast else 2 + (r[8] < 0.25 + 0.6 * self.s['rolls']) + (r[9] < 0.5 * self.s['rolls'])
            # Il respiro: i colpi veloci si fermano un passo prima e il backbeat arriva da solo ('trr - TA').
            gap = 1 if fast and n >= 3 and rnd.random() < 0.3 else 0
            if gap and n == 4:
                n = 3                              # resta dentro il mezzo movimento
            first = b - (n + gap) * step
            if first < 0.5 - 1e-6 or busy(first, b):
                continue
            out = [h for h in out if not (h[1] == 's' and first - 1e-6 < h[0] < b - 1e-6)]
            if fast and n >= 3:                    # servono due mani: il tempo sul charleston/ride si ferma
                out = [h for h in out if not (h[1] in ('h', 'o', 'r', 'b') and first + 1e-6 < h[0] < b - 1e-6)]
            vel = self._swell(rnd, n, 27 + 7 * rnd.random(), 41 + 9 * rnd.random())
            pos = self._loosen(rnd, [first + j * step for j in range(n)])
            out += [(p, 's', int(round(v)), 'roll') for p, v in zip(pos, vel)]
            led += 1
        # Doppio colpo di ghost (solo veloce) su un 'e' o un 'a' lontano dai colpi pieni.
        if not led and r[6] < many * 0.35 and r[7] < fast_p and self.roll_fast < self.roll16:
            loud = [h[0] for h in out if h[1] in snare and h[2] > 70]
            spots = [st * self.roll16 for st in range(int(round(self.bar_len / self.roll16)))
                     if abs(st * self.roll16 * 2 - round(st * self.roll16 * 2)) > 1e-6]
            spots = [p for p in spots if p + self.roll_fast < self.bar_len
                     and all(abs(p - x) > 0.3 for x in loud) and not busy(p, p + 2 * self.roll_fast)]
            if spots:
                p = spots[int(r[10] * len(spots))]
                out = [h for h in out if not (h[1] == 's' and p - 1e-6 < h[0] < p + self.roll_fast + 1e-6)]
                a, b2 = self._loosen(rnd, [p, p + self.roll_fast])
                out += [(a, 's', int(40 + 8 * rnd.random()), 'roll'), (b2, 's', int(30 + 8 * rnd.random()), 'roll')]
        return self.shape_rolls(out, f"{self.s['seed']}:hroll:{bar}")

    def phrase_roll(self, bar, hits):
        """Rullatina di fine frase (dove non c'e' il fill), che porta nella frase dopo. Due modi:
        - a sedicesimi un crescendo sul rullante, da ghost fino a un colpo pieno della forza della battuta:
          lungo da mezzo movimento (slider basso) fino a un movimento e mezzo, mai uguale (lunghezza, curva,
          a volte un buco fra le ghost, a volte un respiro: l'ultimo sedicesimo resta vuoto prima dell'uno);
        - veloce, a trentaduesimi, solo un abbellimento: 2-4 colpi rapidi (ruff, drag, 'trrr') che finiscono
          su un colpo pieno sull'ultimo sedicesimo o sul levare del movimento, al massimo mezzo movimento in
          tutto. Le lunghe file di trentaduesimi suonano come una mitragliatrice.
        Lo slider decide quante (e piu' lunghe) e quanto spesso veloci. Il tempo su charleston/ride si ferma
        (servono due mani), la cassa resta."""
        s, bar_len = self.s, self.bar_len
        many, fast_p = self.roll_odds()
        if not many or bar_len < 2:
            return hits
        k = self.phrase(bar)
        rnd = random.Random(f"{s['seed']}:proll:{bar}")
        x, y, z = rnd.random(), rnd.random(), rnd.random()
        # Ogni 4 battute; dalla meta' dello slider anche a fine coppia, sempre di piu'.
        p = min(1.0, 2.0 * many) if k % 4 == 0 else (many * max(0.0, s['rolls'] - 0.3) if k % 2 == 0 else 0.0)
        if x >= p:
            return hits
        top = (62, 76, 90)[self.level(bar)]
        # Veloce al piu' due volte su tre: anche a slider pieno i crescendo lunghi a sedicesimi restano.
        if y < 0.65 * fast_p and self.roll_fast < self.roll16 - 1e-9:
            return self._flourish(bar, hits, rnd, top)
        step = self.roll16
        r = s['rolls']
        lengths = (0.5, 0.75) if r < 0.3 else ((0.75, 1.0, 1.25) if r < 0.75 or bar_len < 4 else (1.0, 1.25, 1.5))
        n = int(round(lengths[int(z * len(lengths))] / step))
        while n > 2 and bar_len - n * step < 1 - 1e-6:
            n -= 1
        first = bar_len - n * step
        if n < 2:
            return hits
        breath = n >= 4 and rnd.random() < 0.3       # l'ultimo sedicesimo vuoto: l'uno arriva dal silenzio
        # Un backbeat pieno dove comincia resta il primo colpo (accento, poi la rullatina riparte piano).
        accent = any(abs(h[0] - first) < 0.02 and h[1] in ('s', 'cl') and h[2] > 70 for h in hits)
        out = [h for h in hits if not (first - 1e-6 < h[0] and (h[1] in ('s', 'x') or (h[1] in ('h', 'o', 'r', 'b', 'cl')
                                                                   and h[0] > first + 1e-6)))]
        if accent:
            out.append((first, 's', top, 'roll'))
        # Una parte di ghost che salgono, poi il crescendo fino al colpo pieno: quali colpi sono ghost non
        # dipende dalla forza (il ritmo e' della complessita'), solo quanto arriva in alto.
        start = 1 if accent else 0
        last = n - 1 if breath else n
        m = last - start
        if m < 2:
            return hits
        soft = start + max(1, int(round(m * (0.35 + 0.25 * rnd.random()))))
        ghosts = self._swell(rnd, soft - start, 28 + 6 * rnd.random(), 44 + 6 * rnd.random())
        climb = self._swell(rnd, last - soft + 1, 54 + 4 * rnd.random(), top)[1:]
        vel = ghosts + climb
        vel[-1] = top
        hole = start + 1 + int(rnd.random() * (soft - start - 1)) if soft - start >= 3 and rnd.random() < 0.3 else -1
        pos = self._loosen(rnd, [first + j * step for j in range(start, last - 1)]) + [first + (last - 1) * step]
        for j, (q, v) in enumerate(zip(pos, vel), start):
            if j != hole:
                out.append((q, 's', int(round(min(v, top))), 'roll'))
        return self.shape_rolls(out, f"{s['seed']}:hproll:{bar}")

    def _flourish(self, bar, hits, rnd, top):
        """L'abbellimento veloce di fine frase: ruff/drag/'trrr' a trentaduesimi su un colpo pieno."""
        bar_len, step, s16 = self.bar_len, self.roll_fast, self.roll16
        land = bar_len - (s16 if rnd.random() < 0.6 else 2 * s16)    # l'ultimo sedicesimo o il levare
        r = self.s['rolls']
        n = 2 + (rnd.random() < 0.3 + 0.5 * r) + (rnd.random() < 0.4 * r)  # colpi rapidi prima dell'arrivo
        gap = 1 if n <= 3 and rnd.random() < 0.3 else 0                  # respiro prima dell'arrivo
        # Niente attaccato a un colpo pieno prima: il backbeat sul 4 resta da solo.
        loud = [h[0] for h in hits if h[1] in ('s', 'x', 'cl') and h[2] > 70 and h[0] < land - 1e-6]
        while n > 2 and loud and land - (n + gap) * step < max(loud) + s16 - 1e-6:
            n -= 1
        first = land - (n + gap) * step
        if first < 1 - 1e-6 or (loud and first < max(loud) + s16 - 1e-6):
            return hits
        out = [h for h in hits if not (first - 1e-6 < h[0] and (h[1] in ('s', 'x') or (h[1] in ('h', 'o', 'r', 'b', 'cl')
                                                                   and h[0] > first + 1e-6)))]
        vel = self._swell(rnd, n, 28 + 8 * rnd.random(), 41 + 8 * rnd.random())   # ghost: non dipende dalla forza
        pos = self._loosen(rnd, [first + j * step for j in range(n)])
        out += [(q, 's', int(round(v)), 'roll') for q, v in zip(pos, vel)]
        out.append((land, 's', top, 'roll'))
        return self.shape_rolls(out, f"{self.s['seed']}:hproll:{bar}")

    def orchestrate(self, bar, hits):
        """La forza decide i pezzi, non le note: chi tiene il tempo (charleston, aperto, ride, campana), il
        backbeat (cross-stick o rullante), quali piatti d'accento entrano e quanto spesso, le percussioni di
        colore. Le posizioni restano quelle del groove, piu' al massimo un piatto sull'1."""
        L, who, db = self.ld(bar), self.who, self.db
        k = self.phrase(bar)
        time = who['time'][L]
        lifted = self.ctx is not None and bar in self.ctx.lifted and L >= 2 and who['ride'] >= 0.5
        if lifted and time == 'h':
            time = 'r'
        soft = db['soft']
        xstick = L == 0 or (L == 1 and who['xstick'])
        has = {(round(h[0], 3), h[1]) for h in hits}
        out, moved = [], set()
        for p, lane, v, g in hits:
            if lane in _TIME and time != 'h':
                lane = time
            elif lane == 'o':
                if L == 0:
                    lane = 'h'                      # pp: il charleston resta chiuso
                elif time in ('r', 'b'):
                    lane = 'b' if L == 4 else 'r'   # sul ride l'apertura diventa l'accento di campana
            elif lane == 'b' and L <= 1:
                lane = 'r'
            elif lane == 's' and not _is_ghost(lane, v) and xstick and soft != 's' and not g:
                if soft == 'cl' and (round(p, 3), 'cl') in has:
                    continue                        # nella dance il backbeat piano e' solo il battito di mani
                lane = soft
                moved.add(round(p, 3))
            elif lane == 'cl' and L == 0 and soft != 'cl' and ((round(p, 3), 's') in has or (round(p, 3), 'x') in has):
                continue                            # il battito di mani raddoppiato esce nelle parti piano
            elif lane == 'tb' and L == 0:
                continue
            elif lane in _ACCENT_LANES and L == 0:
                continue
            out.append((p, lane, v, g))
        # Il colpo pieno spostato sul cross-stick si porta via la ghost che gli stava sotto (sul rullante, a forza
        # piena, i due colpi nello stesso posto erano gia' uno solo): il ritmo non cambia con la forza.
        if moved:
            out = [h for h in out if not (h[1] == 's' and round(h[0], 3) in moved)]
        # La jazzista sul ride chiude il charleston col pedale sui movimenti deboli.
        if time in ('r', 'b') and who['play'] == 'jazz' and not db['bricks']:
            feet = {round(h[0], 3) for h in out if h[1] in ('p', 'h')}
            out += [(float(b), 'p', 70, 0) for b in range(1, self.bar_len, 2) if float(b) not in feet]
        # Gli accenti a gruppi di 3 del prog, sul ride, sono campana.
        if who['play'] == 'prog' and time in ('r', 'b'):
            out = [(p, 'b' if lane == 'r' and v >= 110 else lane, v, g) for p, lane, v, g in out]
        # Il ride che tiene il tempo a ff ha la campana sui movimenti per il prog, sul 2 e sul 4 per il virtuoso.
        if L == 4 and time == 'r' and who['play'] in ('prog', 'virt'):
            on = (lambda p: abs(p - round(p)) < 1e-6) if who['play'] == 'prog' else \
                (lambda p: abs(p - round(p)) < 1e-6 and round(p) % 2 == 1)
            out = [(p, 'b' if lane == 'r' and on(p) else lane, v, g) for p, lane, v, g in out]
        # Ritornello forte (sezione che si alza) sul ride: campana sui movimenti, il ritornello rock/pop (a ff la
        # campana ce l'hanno gia' tutti). Il jazz no (lo swing sta sul corpo), il prog ha la campana sugli accenti.
        if lifted and L == 3 and time == 'r' and who['play'] not in ('jazz', 'prog'):
            on_beat = lambda p: abs(p - round(p)) < 1e-6
            out = [(p, 'b' if lane == 'r' and on_beat(p) else lane, v, g) for p, lane, v, g in out]
        # Il piatto sull'1 a inizio frase (_crash_every). A p chi ama lo splash mette quello ogni 8.
        every = _crash_every(who, L)
        if every and k > 1 and (k - 1) % every == 0 and random.Random(f"{self.s['seed']}:crash:{bar}").random() < min(1.0, 0.75 * who['crash']):
            lane = 'c2' if L == 4 and (k - 1) // every % 2 else 'c'
            out = [h for h in out if not (abs(h[0]) < 0.02 and h[1] in ('h', 'o', 'r', 'b'))] + [(0, lane, 104, 0)]
        elif L == 1 and k > 1 and (k - 1) % 8 == 0 and who['splash'] >= 0.5:
            out.append((0, 'sp', 80, 0))
        # A ff il virtuoso mette la china sull'ultimo backbeat delle battute pari.
        if L == 4 and who['play'] == 'virt' and k % 2 == 0:
            bb = [h[0] for h in out if h[1] == 's' and h[2] > 90 and abs(h[0] - round(h[0])) < 1e-6]
            if bb:
                out.append((max(bb), 'ch', 100, 0))
        return out

    def kick_follow(self, bar, hits, rng):
        """La cassa sugli attacchi del basso: aggiunti sempre se la traccia da
        seguire e' scelta a mano (e tolti quelli che non c'entrano), in automatico solo i
        piu' evidenti e non al gradino 0 (l'essenziale resta essenziale)."""
        ctx = self.ctx
        if ctx is None or not ctx.has_bass:
            return hits
        steps = ctx.bar_bass(bar)
        if len(steps) < 2:
            return hits
        explicit = isinstance(self.s['follow'], int)
        if not explicit and self.rung == 0:
            return hits
        backbeat = [h[0] for h in hits if h[1] in ('s', 'cl') and h[2] > 60]
        kicks = [h[0] for h in hits if h[1] == 'k']
        bass = [st / 4 for st in steps]
        if self.triplets:
            bass = sorted({round(b * 3) / 3.0 for b in bass})     # in terzine: sulla croma piu' vicina
        out = list(hits)
        if explicit:
            out = [h for h in out if h[1] != 'k' or h[0] == 0 or any(abs(h[0] - b) < 0.13 for b in bass)]
        for b in bass:
            if any(abs(b - x) < 0.13 for x in backbeat) or any(abs(b - k) < 0.13 for k in kicks):
                continue
            on_eighth = self.triplets or abs(b * 2 - round(b * 2)) < 1e-6
            if explicit or (on_eighth and rng.random() < (0.15 + 0.1 * self.rung) * self.who['bass']):
                out.append((b, 'k', 96 if b == int(b) else 80, 0))
        return out

    # ── fill ──────────────────────────────────────────────────────────
    def fill_plan(self, bar, transition=0.0, forced=False, clip_end=False):
        """(movimenti del fill a fine `bar`, fill, crash d'arrivo nella battuta dopo)
        oppure None. `transition` > 0 se dopo si sale, < 0 se si scende. `clip_end`: ultima battuta di una
        clip senza un'altra clip batterista attaccata, che chiude una frase (fra una fine da 4 e una da 8). Slider
        dei fill a 0: mai."""
        s, ctx, bar_len = self.s, self.ctx, self.bar_len
        if s['fill'] <= 0:
            return None
        rng = random.Random(f"{s['seed']}:fill:{bar}")
        level, after = self.level(bar), self.level(bar + 1)
        k = self.phrase(bar)
        if not forced and transition == 0 and after != level and k % 4 == 0:
            transition = 1.0 if after > level else -1.0
        F = self.F
        # Lo slider dice quanto spesso: a 0.25 un fill ogni 16 battute e quasi ogni 8, a 0.5 ogni 8 e quasi uno
        # su due a fine 4, a 0.75 ogni 4 e qualcuno corto a meta' frase, al massimo anche quelli. Ogni posto ha
        # la sua probabilita' che sale dal primo tocco (anche una clip corta sente lo slider basso), stessa
        # estrazione per ogni valore: alzando lo slider i fill che c'erano restano e se ne aggiungono altri.
        clamp = lambda x: min(1.0, max(0.0, x))  # noqa: E731
        mini = False
        if transition > 0:
            p = 1.0
        elif transition < 0:
            p = 0.6 + 0.4 * F
        elif k % 16 == 0:
            p = clamp(5 * F)
        elif k % 8 == 0:
            p = clamp(0.3 + 2.0 * F)
        elif clip_end:
            # La clip che finisce (e non continua in un'altra) chiude una frase anche a meta' di quella del brano:
            # piu' di una fine da 4, meno di una da 8 (a 0.25 sei volte su dieci, a 0.5 quasi sempre).
            p = clamp(0.25 + 1.5 * F)
        elif k % 4 == 0:
            p = 0.8 * F if F <= 0.5 else clamp(0.4 + (F - 0.5) * 2.4)
        elif k % 2 == 0:
            p, mini = clamp((F - 0.6) * 2.5), True
        else:
            p = 0.0
        tail = ctx.bar_tail(bar) if ctx else None
        if ctx is not None and transition == 0 and p < 1:
            # La melodia che respira invita al fill; quella fitta lo rende un po' piu' raro.
            if tail >= 1.5:
                p += 0.25 * F
            elif tail < 0.6:
                p *= 0.8
        if forced:
            p = 1.0
        if rng.random() >= p:
            return None
        # Piu' slider, fill piu' lunghi; chi ama i giri lunghi li allunga, chi e' essenziale no.
        length = 1 + int(F * 2.2 + rng.random() * 0.6 + self.who['fill_len'])
        if k % 8 == 0:
            length += 1
        if k % 16 == 0 and F >= 0.7:
            length = bar_len
        if transition > 0:
            length += 1
        if tail is not None and transition == 0:
            if tail >= 0.9:
                length = min(length, max(1, int(tail + 0.25)))
            elif tail < 0.6:
                length = min(length, 2)                    # melodia fino in fondo: fill corto
        if transition < 0:
            length = 1 + (rng.random() < 0.3 * F)
        if mini:
            length = 1
        length = max(1, min(bar_len, length))
        target = 3 if transition > 0 else (1 if transition < 0 else min(3, level + 1 + (k % 8 == 0)))
        fill = self.choose_fill(length, target, transition, rng)
        if fill is None:
            return None
        arrival = not fill['tags'] & {'push', 'drop'} and (
            transition > 0 or (after >= 1 and (length >= 2 or k % 8 == 0)) or (after == 2 and k % 4 == 0))
        # La lunghezza e' quella del fill scelto (non sempre quella chiesta: in 4/4 non ci sono
        # fill da 3): il groove si toglie solo dove suona il fill, altrimenti resta un buco.
        return min(bar_len, fill['beats']), fill, arrival

    def choose_fill(self, length, target, transition, rng):
        """Un fill che sta in `length` movimenti, suonato all'andatura della clip: a meta'
        velocita' e' un fill piu' corto disteso, al doppio uno piu' lungo stretto.
        Se non ce n'e' uno che ci sta, nessun fill. Slider dei fill a 0: nessuno."""
        if self.s['fill'] <= 0:
            return None
        stretch = self.stretch
        if stretch != 1:
            fit = [f['beats'] for f in self.fills if f['beats'] * stretch <= length + 1e-9]
            if not fit:
                return None
            length = max(fit)
        fill = self._choose_fill(length, target, transition, rng)
        if fill is None:
            return None
        fill = self.voice_fill(drum_db.stretch_fill(fill, stretch))
        # La chiave viene dallo stato del generatore senza consumarlo: le scelte dopo restano quelle.
        key = f"{self.s['seed']}:hands:{fill['name']}:{hash(rng.getstate()[1][:8])}"
        return dict(fill, hits=self.hand_shape(fill['hits'], key))

    def hand_shape(self, hits, key):
        """_hand_shape con la quantita' della dinamica: fill, rullate, intro e finali."""
        return _hand_shape(hits, key, self.hands)

    def shape_rolls(self, hits, key):
        """Le due mani solo sui colpi delle rullatine (il resto della battuta com'e')."""
        idx = [i for i, h in enumerate(hits) if h[3] == 'roll']
        if len(idx) < 4:
            return hits
        shaped = self.hand_shape([hits[i] for i in idx], key)
        out = list(hits)
        for i, h in zip(idx, shaped):
            out[i] = h
        return out

    def voice_fill(self, fill):
        """Il fill sul kit del batterista: l'accento sul tom basso va sul timpano (lo spazioso ci va sempre)."""
        deep = self.who['play'] == 'space'
        hits = [(p, 'tf' if lane == 't3' and (deep or v >= P.DIGIT_VELOCITY['9']) else lane, v, g)
                for p, lane, v, g in fill['hits']]
        return dict(fill, hits=hits)

    def _choose_fill(self, length, target, transition, rng):
        # Non per tutte le lunghezze ci sono fill (in 4/4 non ce ne sono da 3 movimenti):
        # si prende la lunghezza disponibile piu' vicina, meglio piu' corta.
        sizes = {f['beats'] for f in self.fills}
        if sizes and length not in sizes:
            length = min(sizes, key=lambda b: (abs(b - length) + (0.5 if b > length else 0), b))
        pool = [f for f in self.fills if f['beats'] == length]
        if transition < 0:
            soft = [f for f in pool if f['energy'] == 1 or f['contour'] == 'dim']
            pool = soft or pool
        else:
            pool = [f for f in pool if 'drop' not in f['tags'] or target == 1] or pool
        near = [f for f in pool if abs(f['energy'] - target) <= 1]
        pool = near or pool
        if not pool:
            return None
        if transition <= 0:
            pool = [f for f in pool if 'push' not in f['tags']] or pool
        pool = sorted(pool, key=lambda f: (f['density'], f['name']))
        # Semplice -> fill radi, complesso -> fill fitti, con un po' di liberta'. Il carattere sposta il
        # centro (chi e' delicato resta sui radi) e pesa le etichette (giri di tom, lineari, morbidi...).
        who = self.who
        center = min(1.0, max(0.0, self.cx + who['fill_dense'])) * (len(pool) - 1)
        width = max(2.0, len(pool) / 3.0)
        weights = [max(0.05, 1.0 - abs(i - center) / width) * _taste(who, f) for i, f in enumerate(pool)]
        return rng.choices(pool, weights)[0]

    def variation(self, bar, hits, rng):
        """Abbellimento in chiusura di frase senza fill, fra quelli preferiti dal batterista (mai al gradino 0)."""
        if self.rung == 0:
            return hits
        bar_len = self.bar_len
        kick, open_, ghosts, splash = self.who['ends']
        # La scelta non dipende dalla forza (il ritmo e' della complessita'): a pp lo splash lo toglie orchestrate.
        choice = rng.choices(('kick', 'open', 'ghosts', 'splash'), (kick, open_, ghosts, splash))[0]
        q = self.sub
        last = bar_len - q
        if choice == 'kick':
            hits.append((last, 'k', 80, 0))
        elif choice == 'open':
            hits = [h for h in hits if not (abs(h[0] - (bar_len - 2 * q)) < 0.01 and h[1] in ('h', 'o', 'r'))]
            hits.append((bar_len - 2 * q, 'o', 92, 0))
        elif choice == 'ghosts':
            if self.s['ghosts']:
                hits += [(bar_len - 3 * q, 's', P.DIGIT_VELOCITY['2'], 0), (last, 's', P.DIGIT_VELOCITY['3'], 0)]
        else:
            hits.append((bar_len - 2 * q, 'sp', 84, 0))
        return hits


_FILLS_CACHE = {}


def _fills_for(db, vocab):
    """I fill di uno stile (db) piu' quelli del vocabolario del batterista, una volta sola."""
    key = (db['style'], db['grid'], db['bar_len'], vocab)
    got = _FILLS_CACHE.get(key)
    if got is None:
        names = {f['name'] for f in db['fills']}
        extra = [f for f in drum_db.fill_pool(vocab, db['grid'], db['bar_len']) if f['name'] not in names] if vocab else []
        got = _FILLS_CACHE[key] = list(db['fills']) + extra
    return got


def _taste(who, fill):
    """Quanto piace un fill al batterista: la media delle sue preferenze per le etichette del fill
    (quelle in terzine come le dritte: 'ttoms' e' un giro di tom)."""
    tags = [drum_db.STRAIGHT_TAG.get(t, t) for t in fill['tags']]
    return sum(who['fills'].get(t, 1.0) for t in tags) / len(tags) if tags else 1.0


_LIGHT = {'h', 'o', 'r', 'b', 'p', 'sp'} | set(drum_db.PERCUSSION)


def _light(hit):
    """Piatti, percussioni e ghost: i colpi che fanno da tappeto."""
    return hit[1] in _LIGHT or (hit[1] == 's' and hit[2] < 50)


def _exclusive(hits):
    """Sullo stesso passo l'hi-hat aperto toglie il chiuso, la campana il ride."""
    opened = {round(h[0], 3) for h in hits if h[1] == 'o'}
    bells = {round(h[0], 3) for h in hits if h[1] == 'b'}
    return [h for h in hits if not ((h[1] == 'h' and round(h[0], 3) in opened)
                                    or (h[1] == 'r' and round(h[0], 3) in bells))]


def _apply_fill(hits, fill, first, last):
    """Il fill occupa [first, last) della battuta; il pedale dell'hi-hat resta.
    Un fill che comincia in ritardo (pause scritte in testa) lascia suonare il groove
    fino alla sua prima nota: tranne 'drop' e 'push', dove quel silenzio e' voluto."""
    shift = last - fill['beats']
    if fill['hits'] and not fill['tags'] & {'drop', 'push'}:
        first = max(first, shift + min(p for p, *_r in fill['hits']))
    kept = [h for h in hits if not first - 1e-9 <= h[0] < last or h[1] == 'p']
    return kept + [(shift + p, lane, v, g) for p, lane, v, g in fill['hits'] if p + shift >= first - 1e-9]


def _choose_ending(player, T, rng):
    """Il finale adatto a come finisce la musica."""
    ctx, db = player.ctx, player.db
    level = player.level(int(T // player.bar_len))
    names = {e[0]: i for i, e in enumerate(db['endings'])}
    hold = None
    if ctx is not None and ctx.final_release is not None and abs(ctx.last_onset - T) <= player.eighth / 2 + 1e-6:
        hold = round((ctx.final_release - T) / player.eighth) * player.eighth
        if len(ctx.final_hits) >= 3:
            return 'catch', hold
        if getattr(ctx, 'final_over', False):
            # Sopra l'ultimo accordo suona ancora la melodia: crash con l'accordo e lo si lascia suonare
            # (un rullo la coprirebbe, un fill dopo l'accordo non ha dove andare).
            return names['ring'], hold
        if hold >= 2 and getattr(ctx, 'final_held', True):
            # Accordo tenuto: si suona fino a quando smette (forte col rullo sui tom, piano col ride).
            # La coda di un suono che si spegne (pianoforte col pedale) non e' un accordo tenuto.
            return names['rumble' if level >= 1 else 'swell'], hold
    options = {0: ('soft', 'splash', 'fade', 'hit1', 'soft'),
               1: ('hit1', 'hit2', 'roll', 'troll', 'chacha', 'dry'),
               2: ('hit2', 'hit4', 'big', 'unison', 'stabs', 'hit2')}[level]
    if player.odd:
        # I gesti scritti a quarti (unison, big, stabs) in 7/8 diventano un 4/4 incollato sopra i gruppi della
        # battuta: restano il colpo con il suo fill (che segue i mattoncini) e i rulli corti.
        options = tuple(o for o in options if o not in ('big', 'unison', 'stabs')) + (('hit2', 'hit4') if level == 2 else ())
    return names[rng.choice(options)], hold


def _gap(player, a, b, start, end):
    """Un vuoto della musica da `a` alla ripresa `b`: (colpi, tagli del groove, silenzi).

    Corto (meno di 2 battute): la batteria continua e riempie il vuoto con un fill
    che porta alla ripresa, con il crash all'arrivo. Lungo: chiude con un piccolo
    finale dove la musica smette, tace, conta l'ultima battuta col charleston e
    riparte col crash."""
    s, bar_len, db = player.s, player.bar_len, player.db
    rng = random.Random(f"{s['seed']}:gap:{a}")
    level = player.level(int(a // bar_len))
    out, cuts, silent = [], [], []
    resume = b < end - 1e-6
    if b - a < 2 * bar_len:
        land = float(round(b)) if abs(b - round(b)) < 0.26 else b
        length = max(1, min(bar_len, int(land - a + 0.25)))
        fill = player.choose_fill(length, min(3, level + 1), 0.5, rng)
        if fill is not None and resume:
            first = land - fill['beats']
            cuts.append((max(first, start), land))
            out += [(first + p, lane, v, g) for p, lane, v, g in fill['hits'] if first + p >= start - 1e-9]
        if resume:
            out += [(land, 'c', 112 if level else 96, 0), (land, 'k', 108, 0)]
        return out, cuts, silent
    # Vuoto lungo: piccolo finale dove la musica smette.
    stop_at = math.ceil(a * 2 - 1e-6) / 2.0
    names = {e[0]: i for i, e in enumerate(db['endings'])}
    kind = rng.choice(('soft', 'splash') if level == 0 else ('hit1', 'roll', 'troll'))
    rel = player.hand_shape(drum_db.render_ending(db, names[kind], bar_len, None, player.stretch),
                            f"{s['seed']}:hgap:{a}")
    first = stop_at + min(p for p, *_r in rel)
    cuts.append((max(first, start), stop_at))
    out += [(stop_at + p, lane, v, g) for p, lane, v, g in rel if stop_at + p >= start - 1e-9]
    if not resume:
        silent.append((stop_at + 0.01, end))
        return out, cuts, silent
    count = b - bar_len
    silent.append((stop_at + 0.01, b - 1e-6))
    # Conta l'ultima battuta: charleston sui movimenti in crescendo, poi un fill di un movimento.
    fill = player.choose_fill(1, 2, 1.0, rng)
    beats = int(bar_len - (1 if fill else 0))
    for i in range(beats):
        if count + i > stop_at + 0.5:
            out.append((count + i, 'h', 54 + int(30 * i / max(1, beats)), 0))
    if fill is not None:
        out += [(b - fill['beats'] + p, lane, v, g) for p, lane, v, g in fill['hits']]
    out += [(b, 'c', 114, 0), (b, 'k', 110, 0)]
    return out, cuts, silent


class DrumShape(namedtuple('DrumShape', 'bar feel bricks scale mode')):
    """Come suona il batterista un metro (drum_meter).

    - bar: la battuta in movimenti del batterista (interi); feel: '68' per le famiglie in 6/8, o None;
    - bricks: None (materiale scritto in 3 o 4) o i mattoncini da 2, 3 e 4 movimenti della battuta;
    - scale: quarti del brano per movimento del batterista;
    - mode: 'plain' (un movimento = un quarto), 'straight' (ottavi o sedicesimi a gruppi di 2 e 3: un movimento
      = una pulsazione, il materiale suonato al doppio), 'compound' (a gruppi di 3: un movimento = tre
      pulsazioni, in terzine).
    """
    __slots__ = ()

    @property
    def bar_beats(self):
        """La battuta in quarti del brano."""
        return self.bar * self.scale

    @property
    def step(self):
        """Il passo piu' fitto dei colpi del groove in movimenti (None = la griglia dello stile): un sedicesimo."""
        return 0.25 / self.scale if self.mode == 'straight' else None

    @property
    def stretch(self):
        """Quanto piu' lenti suonano fill, intro e finali: nei metri in ottavi alla velocita' del brano."""
        return 1.0 / self.scale if self.mode == 'straight' else 1.0


def _bricks(n):
    """La battuta di `n` movimenti in mattoncini da 4, con un 2 o un 3 in fondo (5 = 3+2, 7 = 4+3, 9 = 4+3+2).
    None se e' troppo corta (un movimento solo)."""
    if n < 2:
        return None
    q, r = divmod(n, 4)
    if r == 1:
        return (4,) * (q - 1) + (3, 2)
    return (4,) * q + ((r,) if r else ())


def _from_groups(groups, merge):
    """Mattoncini dai gruppi del metro (in movimenti); `merge`: due gruppi da 2 di fila fanno un 4
    (7/8 = 2+2+3 suona 4+3). None se un gruppo non e' un mattoncino."""
    if any(g not in (2, 3, 4) for g in groups):
        return None
    out = []
    for g in groups:
        if merge and g == 2 and out and out[-1] == 2:
            out[-1] = 4
        else:
            out.append(g)
    return tuple(out)


def drum_meter(num, den=4, groups=None):
    """Come suona il batterista nel metro N/D (meter.py): una DrumShape, o None se non lo sa suonare (battute
    da una pulsazione sola). Unica funzione per il motore (drummer_clips), la generazione e la pagina
    (`drums_meter` nello stato).

    - 4/4 e 2/2 -> il materiale in 4; 3/4 -> la famiglia in 3 dello stile; 6/8 -> le famiglie in 6/8
      (sixeight, afro68), gia' battute da 3 quarti; 6/8 raggruppato 2+2+2 e' un 3/4 in ottavi.
    - N/4 e N/2 -> mattoncini da 2, 3 e 4 quarti (i gruppi scelti a mano, se lo sono; 3/2 = 4+2 quarti).
    - /8 e /16 a gruppi di 3 (9/8, 12/8, 15/8...) -> contati a tre pulsazioni per movimento, in terzine.
    - Gli altri /8 e /16 (5/8, 7/8 = 2+2+3, 11/8...) -> un movimento per pulsazione, mattoncini dai gruppi.
    """
    try:
        m = meter.normalize(num, den, groups)
    except ValueError:
        return None
    if (m.num, m.den) in ((4, 4), (2, 2)):
        return DrumShape(4, None, None, 1.0, 'plain')
    if (m.num, m.den) == (3, 4):
        return DrumShape(3, None, None, 1.0, 'plain')
    if (m.num, m.den) == (6, 8):
        return DrumShape(3, None if m.groups == (2, 2, 2) else '68', None, 1.0, 'plain')
    if m.den in (2, 4):
        per = 4 // m.den                                        # quarti per pulsazione
        bricks = _from_groups([g * per for g in m.groups], False) if m.groups else None
        bricks = bricks or _bricks(m.num * per)
        return DrumShape(sum(bricks), None, bricks, 1.0, 'plain') if bricks else None
    pulse = meter.pulse_beats(m.den)
    groups = m.effective_groups
    if len(groups) >= 2 and all(g == 3 for g in groups):
        bricks = _bricks(len(groups))
        return DrumShape(sum(bricks), None, bricks, 3 * pulse, 'compound')
    bricks = _from_groups(groups, m.groups is None) or _bricks(m.num)
    return DrumShape(sum(bricks), None, bricks, pulse, 'straight') if bricks else None


def generate(settings, start_beat, end_beat, beats_per_measure=4, bpm=120.0,
             channel=9, prev_settings=None, next_settings=None, end_fill=True, context=None, feel=None, shape=None):
    """Note di una clip batterista nell'intervallo [start_beat, end_beat).

    Le battute sono quelle del brano. `prev_settings` / `next_settings`: le
    impostazioni delle clip batterista attaccate prima e dopo (None se non ce
    ne sono o c'e' un vuoto). `end_fill=False`: la clip dopo entra in levare e
    il passaggio lo fa lei. `context`: drum_follow.SongContext della musica da
    seguire (None = suona senza ascoltare). `beats_per_measure` e `feel`: la battuta del batterista in
    quarti (3 o 4) e '68' per le famiglie in 6/8. `shape` (DrumShape di drum_meter) li sostituisce: qui tutto
    e' gia' nei movimenti del batterista (generate_in fa la conversione dai quarti del brano).
    """
    s = normalize_settings(settings)
    if shape is not None:
        bar_len, feel = shape.bar, shape.feel
    else:
        bar_len = 3 if beats_per_measure == 3 else 4
    start, end = float(start_beat), float(end_beat)
    if not end > start:
        return []
    ctx = context if s['follow'] != 'none' else None
    pl = _Player(s, bar_len, ctx, feel, shape)
    pl.set_tempo(bpm)
    who, db = pl.who, pl.db
    prev = normalize_settings(prev_settings) if prev_settings is not None else None
    nxt = normalize_settings(next_settings) if next_settings is not None else None
    first_full = int(math.ceil(start / bar_len - 1e-9))
    last_bar = int(math.ceil(end / bar_len - 1e-9)) - 1
    hits = []                                         # (beat assoluto, corsia, velocity, abbellimento)
    arrivals = set()                                  # battute che cominciano col crash
    silent = []                                       # [(da, a)]: qui la batteria tace

    # ── intro ─────────────────────────────────────────────────────────
    intro_end_bar = first_full
    if s['intro'] != 'none' and prev is None:
        bars = 0
        if ctx is not None and ctx.first_onset is not None:
            free = ctx.music_bar() - first_full
            if free >= 1 or s['intro'] == 'always':
                bars = max(1, free)
        elif s['intro'] == 'always' and last_bar - first_full >= 1:
            bars = 1
        if bars:
            intro_end_bar = first_full + bars
            rng = random.Random(f"{s['seed']}:intro")
            level = pl.level(intro_end_bar)
            steady = ('kickhat', 'groove', 'hat8', 'toms', 'bell', 'halftime', 'xstick', 'perc', 'heartbeat', 'hatq')
            choices = [i for i, (_n, lead, _f, energy) in enumerate(db['intros'])
                       if (bars <= 2 or lead in steady)
                       and (energy <= 2 if level == 0 else energy >= (2 if level == 2 else 1))]
            index = rng.choice(choices or range(len(db['intros'])))
            at = first_full * bar_len
            hits += pl.hand_shape([(at + p, lane, v, g) for p, lane, v, g in drum_db.render_intro(
                db, index, bars, bar_len, pl.stretch, bool(s['ghosts']), min(pl.rung, 2), s['fill'] > 0)],
                f"{s['seed']}:hintro")
            if level >= 1 or db['intros'][index][3] == 3:
                arrivals.add(intro_end_bar)

    # ── finale ────────────────────────────────────────────────────────
    T = None
    if s['ending'] != 'none' and nxt is None:
        if ctx is not None and ctx.last_onset is not None and start + 1 <= ctx.last_onset < end:
            # Il colpo sulla croma piu' vicina: suonata a mano l'ultima nota cade un po' prima o dopo.
            T = round(ctx.last_onset / pl.eighth) * pl.eighth
            if T >= end - 1e-6:
                T -= pl.eighth
        elif s['ending'] == 'always' and last_bar > intro_end_bar:
            T = float(last_bar * bar_len)
    ending_hits, ending_from = [], None
    if T is not None:
        rng = random.Random(f"{s['seed']}:ending")
        choice, hold = _choose_ending(pl, T, rng)
        if choice == 'catch':
            final = ctx.final_hits
            for t in final[:-1]:
                ending_hits += [(t, 's', 110, 0), (t, 'k', 110, 0)]
            ending_hits += [(final[-1], 'c', 124, 0), (final[-1], 'k', 124, 0), (final[-1], 's', 118, 0)]
            ending_from = final[0] - 0.01
        else:
            if db['endings'][choice][1] in ('rumble', 'swell') and hold is not None:
                # Il finale sull'accordo tenuto chiude col suo colpo: se la clip finisce prima,
                # il finale si accorcia per starci dentro (prima veniva tagliato a meta').
                room = math.floor((end - T - 0.01) / pl.eighth) * pl.eighth
                if room < 1:
                    names = {e[0]: i for i, e in enumerate(db['endings'])}
                    choice, hold = names['hit1' if pl.level(int(T // bar_len)) else 'soft'], None
                else:
                    hold = min(hold, room)
            rel = drum_db.render_ending(db, choice, bar_len, hold, pl.stretch, T, s['fill'] > 0)
            ending_hits = pl.hand_shape([(T + p, lane, v, g) for p, lane, v, g in rel], f"{s['seed']}:hend")
            ending_from = T + min(p for p, *_r in rel) - 1e-6
        silent.append((ending_from, float('inf')))

    # ── stacchi e colpi d'insieme ────────────────────────────────────
    stops = [st for st in (ctx.stops if ctx else ()) if start <= st[0] < end
             and st[0] >= intro_end_bar * bar_len and (ending_from is None or st[0] < ending_from)]
    gaps = [g for g in (ctx.gaps if ctx else ()) if start <= g[0] < end and g[1] > g[0]
            and g[0] >= intro_end_bar * bar_len and (ending_from is None or g[1] < ending_from)]
    accents = [h for h in (ctx.hits if ctx else ()) if start <= h[0] < end
               and h[0] >= intro_end_bar * bar_len and (ending_from is None or h[0] < ending_from)]

    # ── entrata ───────────────────────────────────────────────────────
    if first_full == intro_end_bar:
        if prev is not None:
            if _differs(prev, s) and (s['loudness'] >= prev['loudness'] - 0.05 or s['style'] != prev['style']):
                arrivals.add(first_full)
            elif not _differs(prev, s) and first_full > 0:
                # La clip prima e' la stessa sezione: si sa gia' se ha chiuso con un fill che arriva qui.
                before = _Player(prev, bar_len, ctx, feel, shape).fill_plan(first_full - 1)
                if before and before[2]:
                    arrivals.add(first_full)
        elif start > first_full * bar_len - 1e-9 - bar_len and start < first_full * bar_len - 1e-9:
            arrivals.add(first_full)                   # attacco in levare
        elif ctx is not None and ctx.first_onset is not None and ctx.first_onset < start + bar_len \
                and pl.level(first_full) >= 1:
            arrivals.add(first_full)                   # la batteria entra con (o dopo) la band

    # ── levare ────────────────────────────────────────────────────────
    pickup_bar = first_full - 1
    if start < first_full * bar_len - 1e-9 and intro_end_bar == first_full:
        rng = random.Random(f"{s['seed']}:pickup")
        span = first_full * bar_len - start
        length = max(1, min(bar_len, int(math.ceil(span - 1e-9))))
        fill = pl.choose_fill(length, 2, 1.0, rng)
        if fill is not None:
            shift = first_full * bar_len - fill['beats']
            hits += [(shift + p, lane, v, g) for p, lane, v, g in fill['hits'] if shift + p >= start - 1e-9]

    # ── battute ───────────────────────────────────────────────────────
    for bar in range(intro_end_bar, last_bar + 1):
        at = bar * bar_len
        if ending_from is not None and at >= ending_from:
            break
        rng = random.Random(f"{s['seed']}:{bar}")
        bar_hits = pl.groove(bar, rng)
        bar_hits = pl.kick_follow(bar, bar_hits, rng)
        if pl.step is not None:
            bar_hits = [h for h in bar_hits if pl.keeps(h) or h[3] == 'roll']   # niente trentaduesimi, rullatine a parte
        plan, forced_change = None, 0.0
        # Cambio di sezione nella musica: prima si avvisa, poi il fill porta dentro.
        change = ctx.changes.get(bar + 1) if ctx is not None else None
        if change is not None and any(abs(g[1] - (bar + 1) * bar_len) < bar_len for g in gaps):
            change = None                                   # dopo un vuoto ci pensa il vuoto
        soon = ctx.changes.get(bar + 2) if ctx is not None else None
        if bar == last_bar and nxt is not None and _differs(s, nxt) and end_fill:
            trend = nxt['loudness'] - s['loudness']
            trend = trend if abs(trend) >= 0.12 else 0.5        # cambio di stile: si sale
            forced_change = 1.0 if trend > 0 else -1.0
            plan = pl.fill_plan(bar, transition=forced_change, forced=True)
        elif change is not None and not (bar == last_bar and not end_fill):
            forced_change = float(change) if change else 0.5
            plan = pl.fill_plan(bar, transition=forced_change, forced=True)
        elif not (bar == last_bar and not end_fill):
            plan = pl.fill_plan(bar, clip_end=bar == last_bar and nxt is None)
        if plan is None and forced_change and s['fill'] <= 0 and forced_change > 0:
            arrivals.add(bar + 1)                           # niente fill, ma la sezione nuova arriva col crash
        if plan is None and (bar - pl.origin + 1) % 4 == 0 and rng.random() < (0.1 + 0.6 * pl.cx) * who['vary']:
            bar_hits = pl.variation(bar, bar_hits, rng)
        if plan is None and soon is not None and soon >= 0 and bar < last_bar:
            bar_hits = pl.variation(bar, bar_hits, random.Random(f"{s['seed']}:soon:{bar}"))
        if plan is None:
            bar_hits = pl.phrase_roll(bar, bar_hits)
        # La forza sceglie i pezzi (dopo le variazioni, prima del fill: il fill si suona come e' scritto).
        bar_hits = pl.orchestrate(bar, bar_hits)
        if plan is not None:
            length, fill, arrival = plan
            bar_hits = _apply_fill(bar_hits, fill, bar_len - length, bar_len)
            if arrival:
                arrivals.add(bar + 1)
        if bar in arrivals:
            level = pl.level(bar)
            crash = CRASH if (bar // 2) % 2 == 0 or level < 2 else CRASH_2
            bar_hits = [h for h in bar_hits if not (abs(h[0]) < 0.01 and h[1] in ('h', 'o', 'r', 'b', 'c'))]
            # Nelle parti piano chi ama lo splash arriva con quello, non col crash.
            lane = 'sp' if level == 0 and who['splash'] >= 0.5 else ('c2' if crash == CRASH_2 else 'c')
            bar_hits = [h for h in bar_hits if not (abs(h[0]) < 0.06 and h[1] == 'k')]   # una cassa sola sul battere
            bar_hits += [(0, lane, 118 if level else 92, 0), (0, 'k', 112, 0)]
        hits += [(at + p, lane, v, g) for p, lane, v, g in bar_hits]

    # Stacco: il colpo con la band, silenzio, e un lancio per la ripresa.
    for t, resume in stops:
        level = pl.level(int(t // bar_len))
        # Lancio verso la ripresa: un movimento, due se lo stacco e' lungo.
        launch = 2 if resume - t >= 3.5 else (1 if resume - t >= 2 else 0)
        silent.append((t - 1e-6, resume - launch - 1e-6))
        ending_hits += [(t, 'c' if level else 's', 118 if level else 104, 0), (t, 'k', 112, 0)]
        if level:
            # Il crash dello stacco si ferma con la mano quando la band tace (choke: aftertouch polifonico, che
            # la Matdrum esegue e FluidSynth ignora: li' il piatto suona come prima).
            ending_hits.append((t + min(0.5, (resume - launch - t) / 2), CHOKE + 'c', 0, 0))
        # Uno stacco lungo: il charleston col pedale tiene il tempo, piano.
        beat = math.floor(t) + 1.0
        while resume - t > bar_len and beat < resume - launch - 1e-6:
            ending_hits.append((beat, 'p', 50, 0))
            beat += 1.0
        if launch and resume < end:
            rng = random.Random(f"{s['seed']}:stop:{t}")
            fill = pl.choose_fill(launch, 2, 1.0, rng)
            if fill is not None:
                ending_hits += [(resume - fill['beats'] + p, lane, v, g) for p, lane, v, g in fill['hits']]
        if resume < end and (ending_from is None or resume < ending_from):
            ending_hits += [(resume, 'c', 116, 0), (resume, 'k', 110, 0)]
    # Vuoti: la batteria non si ferma di colpo.
    cuts = []                                      # [(da, a)]: qui il groove lascia il posto ai colpi del vuoto
    for a, b in gaps:
        g_hits, g_cuts, g_silent = _gap(pl, a, b, start, end)
        ending_hits += g_hits
        cuts += g_cuts
        silent += g_silent
    if cuts:
        hits = [h for h in hits if h[1] == 'p' or not any(x - 1e-9 <= h[0] < y - 1e-9 for x, y in cuts)]
    for t, strength in accents:
        hits = [h for h in hits if not (abs(h[0] - t) < 0.06 and h[1] in ('h', 'o', 'r', 'b', 'k'))]
        hits += [(t, 'c', int(96 + 28 * strength), 0), (t, 'k', 108, 0)]

    if silent:
        hits = [h for h in hits if not any(a <= h[0] < b for a, b in silent)]
    hits += ending_hits
    hits = _space_accents(hits, bar_len)
    hits = _one_kick(hits)
    hits = _playable_time(hits, bpm)
    # Dopo il finale, a parte il finale stesso, niente.
    return _render(hits, s, pl, start, end, bpm, channel, db)


KICK_SAME = 0.03            # movimenti: due casse piu' vicine di cosi' sono una


def _one_kick(hits):
    """Mai due casse sullo stesso colpo (groove, arrivo, stacco, finale ne scrivono una a testa): resta la piu' forte."""
    kicks = sorted((h for h in hits if h[1] == 'k'), key=lambda h: h[0])
    gone, prev = set(), None
    for h in kicks:
        if prev is not None and h[0] - prev[0] < KICK_SAME:
            weak = h if h[2] <= prev[2] else prev
            gone.add(id(weak))
            prev = prev if weak is h else h
            continue
        prev = h
    return [h for h in hits if id(h) not in gone] if gone else hits


TIME_MIN_S = 0.085          # s: una linea di hi-hat o ride piu' fitta di cosi' ha bisogno di due mani (e non resta niente
                            # per il rullante): si dirada in modo regolare, invece di bucarla a caso dopo


def _playable_time(hits, bpm):
    """Ai tempi alti il tempo (hi-hat chiuso e aperto, ride) a sedicesimi o terzine non lo tiene una mano sola: lo
    suona la meta' dei colpi, su una griglia regolare (sedicesimi -> ottavi, terzine -> due ogni tre), come farebbe
    un batterista che a 220 stacca il ride sulle crome. Il resto del groove non cambia."""
    spb = 60.0 / float(bpm)
    lanes = ('h', 'o', 'r')
    pos = sorted({round(h[0] % 1.0, 4) for h in hits if h[1] in lanes})
    if len(pos) < 2:
        return hits
    step = min(b - a for a, b in zip(pos, pos[1:] + [pos[0] + 1.0]) if b - a > 1e-6)
    if step * spb >= TIME_MIN_S:
        return hits
    while step * spb < TIME_MIN_S:
        step *= 2                                   # sedicesimi -> ottavi -> quarti; terzine -> due ogni tre -> quarti
    keep = {p for p in pos if abs(p / step - round(p / step)) < 0.02}
    return [h for h in hits if h[1] not in lanes or round(h[0] % 1.0, 4) in keep]


ACCENT_GAP = 1.5            # movimenti minimi fra due piatti d'accento (crash, splash, china)


def _space_accents(hits, bar_len):
    """Mai due piatti d'accento attaccati (china sul 4 e crash sull'1, splash e subito crash, due crash
    insieme): resta quello sul battere della battuta (l'arrivo), altrimenti il piu' forte."""
    acc = sorted((h for h in hits if h[1] in _ACCENT_LANES), key=lambda h: h[0])
    if len(acc) < 2:
        return hits
    def rank(h):
        on_one = abs(h[0] / bar_len - round(h[0] / bar_len)) * bar_len < 0.05
        return (on_one, h[1] in ('c', 'c2'), h[2])
    keep = []
    for h in acc:
        if keep and h[0] - keep[-1][0] < ACCENT_GAP:
            if rank(h) > rank(keep[-1]):
                keep[-1] = h
            continue
        keep.append(h)
    gone = {id(h) for h in acc} - {id(h) for h in keep}
    return [h for h in hits if id(h) not in gone]


def generate_in(shape, settings, start_beat, end_beat, bpm=120.0, channel=9, prev_settings=None,
                next_settings=None, end_fill=True, context=None):
    """generate() nel metro `shape` (drum_meter) con inizio, fine e note in quarti del brano e `bpm` in quarti
    al minuto. Il batterista suona nei suoi movimenti (shape.scale quarti l'uno, al tempo bpm / scale: cosi'
    l'umanizzazione in millisecondi resta giusta) e le note tornano in quarti. `context` (drum_follow) e'
    gia' nei movimenti del batterista: la musica divisa per shape.scale, battute da shape.bar."""
    k = shape.scale
    events = generate(settings, start_beat / k, end_beat / k, shape.bar, float(bpm) / k, channel,
                      prev_settings, next_settings, end_fill, context, shape.feel, shape=shape)
    if k == 1:
        return events
    end = float(end_beat)
    return [(min(round(beat * k, 6), end), data) for beat, data in events]


_ACCENTED = {'h', 'r'}       # i piatti del tempo, accentati a modo del batterista
# Forza di ogni livello del pad (pp, p, mf, f, ff), sui colpi veri (non su ghost e cassa piuma).
LEVEL_GAIN = (0.6, 0.76, 0.9, 1.02, 1.12)
# Dinamica: il centro di ogni gruppo di pezzi, attorno a cui il contrasto si stringe (0) o si allarga (1).
_PIVOT = {'k': 104, 's': 108, 'x': 100, 'cl': 100, 'h': 80, 'o': 84, 'p': 76, 'r': 82, 'b': 92,
          't1': 100, 't2': 100, 't3': 100, 'tf': 100, 'c': 110, 'c2': 110, 'ch': 108, 'sp': 100}
_SOFT_MAX = 50              # fino a qui un colpo e' un tocco (ghost, cassa piuma): resta un tocco
HUMAN_MS = 7.0              # scarto tipico (deviazione) a umanizzatore pieno, per humanize = 1
DRIFT_MS = 2.0              # quanto ogni battuta si sposta tutta insieme (avanti o dietro), a umanizzatore pieno
# Forza a mano: scarto tipico di velocity di ogni colpo (a v100) a umanizzatore pieno, per humanize = 1, su
# hi-hat e ride; gli altri pezzi un po' meno (_VEL_LANE). Al predefinito 0.5: circa +-6 sull'hi-hat.
VEL_SD = 7.0
_VEL_LANE = {'h': 1.0, 'o': 0.9, 'p': 0.8, 'r': 1.0, 'b': 0.9, 'k': 0.7, 's': 0.7, 'x': 0.6, 'cl': 0.6,
             'c': 0.6, 'c2': 0.6, 'ch': 0.6, 'sp': 0.7}
SWELL = 4.5                 # la frase che cresce e cala piano (velocity a v100), a umanizzatore pieno
HAND = 0.6                  # quanto cambia, battuta per battuta, lo stacco forte-piano della mano sui piatti


def _subdivision(frac):
    """La parte del movimento di una posizione: 0 battere, 1 'e', 2 '&', 3 'a' (in terzine: 1 e 3)."""
    if frac < 1e-6 or frac > 1 - 1e-6:
        return 0
    if abs(frac - 0.5) < 1e-6:
        return 2
    return 1 if frac < 0.5 else 3


# Velocity delle ghost: dalla cifra '1' alla '3' della partitura, qualunque sia la forza della sezione. Con la curva
# di Matdrum/FluidSynth (40 log10) stanno 16-23 dB sotto un backbeat a v100. Erano 20-33 (19-28 dB sotto): misurate
# col suono di ogni kit (2026-12-21) restavano 20-28 dB sotto il backbeat e sparivano sotto il charleston.
GHOST_VEL = (27, 40)
_NOT_GHOST = GHOST_VEL[1] + 6        # il rullante pieno piu' piano (anche a pp): mai confuso con una ghost


def ghost_velocity(velocity):
    """La velocity di una ghost (GHOST_VEL), qualunque sia la forza della sezione."""
    lo, hi = GHOST_VEL
    d1, d3 = P.DIGIT_VELOCITY['1'], _GHOST_MAX
    return int(round(lo + (min(velocity, d3) - d1) * (hi - lo) / (d3 - d1)))


CHOKE = '!'                                    # corsia '!c': ferma il piatto della corsia c (choke)


DYN_PUSH = 24               # velocity che la dinamica piena aggiunge/toglie a cassa e rullante (il ginocchio ne dimezza la parte sopra 90)
DYN_PHRASE = 6              # in piu' su tutto il primo colpo della frase (ogni 4 battute)
_METRIC = {'k': (0.8, -0.4, -0.8, -1.0), 's': (0.3, 0.15, -0.6, -0.8)}   # uno, altri battere, '&', 'e'/'a'


def _metric_push(lane, pos, frac, bar):
    """Spinta della dinamica piena su un colpo: dove cade nella battuta (e nella frase) conta."""
    out = 0.0
    if pos < 1e-3:
        out += DYN_PHRASE if bar % 4 == 0 else 0.0
    w = _METRIC.get(lane)
    if w is None:
        return out
    if pos < 1e-3:
        return out + DYN_PUSH * w[0]
    sub = _subdivision(frac)
    return out + DYN_PUSH * (w[1] if sub == 0 else (w[2] if sub == 2 else w[3]))


# ── mani e piedi: cio' che una persona puo' suonare ───────────────────
HAND_GAP = 0.070            # s: una mano non ripete un colpo prima (~14 colpi al secondo); due mani alternate = il doppio
FOOT_GAP = 0.070            # s: stesso piede (cassa) non ripete prima
_SAME_NOTE_S = 0.012        # s: due colpi sulla stessa nota piu' vicini di cosi' sono uno (flam esclusi: ~18 ms)
_SIMUL_S = 0.015            # s: colpi che per l'orecchio sono insieme
_FEET = {35, 36, 44}        # cassa e pedale dell'hi-hat
_KICKS = {35, 36}
_CRASHES = {49, 52, 55, 57}
_HATS = {42, 46}
_RIDES = {51, 53, 59}
_KIT = _KICK_SNARE | _TOMS | _CYMBALS
# Tamburello, campana, shaker, conga...: nei brani che li scrivono sono uno strato da percussionista, non le mani
# del batterista. False = contano come mani (e saltano per primi quando le mani non bastano).
PERC_IS_SEPARATE = True


def _role(lane, note, velocity):
    """Quanto un colpo conta quando non si possono suonare tutti: 0 ghost e percussioni, 1 tempo (hi-hat, ride),
    2 rullante e tom, 3 piatti d'accento. `velocity` e' quella scritta (non cambia con forza e umanizzatore)."""
    if note in _CRASHES:
        return 3
    if note in _KICK_SNARE or note in _TOMS:
        return 0 if _is_ghost(lane, velocity) else 2
    if note in _HATS or note in _RIDES:
        return 1
    return 0


def _humanly(notes, bpm, double_pedal, col, margin=0.0):
    """Toglie i colpi che due mani e due piedi non possono suonare. `notes`: [beat, nota, velocity, abbellimenti,
    beat sulla griglia, importanza]; `col` e' la colonna dei tempi da guardare (0 = quelli suonati, 4 = quelli
    sulla griglia, prima dell'umanizzatore: cosi' cio' che salta non cambia con umanizzatore e forza),
    `bpm` in movimenti al minuto, `margin` secondi in piu' sui limiti.
    - La stessa nota due volte a meno di 12 ms e' una: resta la piu' forte.
    - Mani: tre colpi di mano (tutto tranne cassa, pedale e percussioni) in meno di HAND_GAP significano
      una mano che ripete troppo in fretta o tre mani: salta il meno importante (ghost, poi hi-hat e ride,
      poi rullante e tom, i piatti d'accento per ultimi; a pari merito il piu' piano e il piu' lontano dal
      battere).
    - Piedi: la cassa a meno di FOOT_GAP dalla precedente solo col doppio pedale (il batterista che lo usa),
      e allora il pedale dell'hi-hat tace.
    - Hi-hat: aperto e chiuso insieme no; col charleston aperto il pedale non e' giu'."""
    spb = 60.0 / float(bpm)
    t = lambda n: n[col] * spb  # noqa: E731
    ns = sorted(notes, key=lambda n: (n[col], n[1], n[0]))
    last, kept = {}, []
    for n in ns:
        prev = last.get(n[1])
        if prev is not None and t(n) - t(prev) < _SAME_NOTE_S + margin:
            if n[2] > prev[2]:
                prev[2] = n[2]
            continue
        last[n[1]] = n
        kept.append(n)
    ns = kept
    dropped = set()

    def thin(lane, gap, skip):
        """Di ogni `skip`+1 colpi consecutivi a meno di `gap` salta il meno importante."""
        run = []
        for n in ns:
            if id(n) in dropped or n[1] not in lane:
                continue
            run.append(n)
            while len(run) > skip and t(run[-1]) - t(run[-1 - skip]) < gap + margin:
                worst = min(run[-1 - skip:], key=lambda m: m[5])
                dropped.add(id(worst))
                run = [m for m in run if m is not worst]

    hands = {n[1] for n in ns} - _FEET
    if PERC_IS_SEPARATE:
        hands &= _KIT
    # Il clap sopra il rullante (o il cross-stick) e' lo stesso colpo con un suono in piu': non e' una mano.
    snares = [t(n) for n in ns if n[1] in (SNARE, RIM)]
    layered = {id(n) for n in ns if n[1] == CLAP and any(abs(t(n) - x) < _SIMUL_S + margin for x in snares)}
    ns_all = ns
    ns = [n for n in ns if id(n) not in layered]
    thin(hands, HAND_GAP, 2)
    ns = ns_all
    thin(_KICKS, FOOT_GAP, 2 if double_pedal else 1)
    alive = [t(n) for n in ns if n[1] in (SNARE, RIM) and id(n) not in dropped]
    dropped |= {i for i in layered if not any(abs(t(n) - x) < _SIMUL_S + margin for n in ns if id(n) == i for x in alive)}
    ns = [n for n in ns if id(n) not in dropped]
    # Col doppio pedale usato, il piede sinistro e' sulla cassa: niente pedale dell'hi-hat vicino.
    kicks = [t(n) for n in ns if n[1] in _KICKS]
    fast = [(a, b) for a, b in zip(kicks, kicks[1:]) if b - a < FOOT_GAP + margin]
    if fast:
        ns = [n for n in ns if not (n[1] == HAT_PEDAL and any(a - t(n) < FOOT_GAP and t(n) - b < FOOT_GAP
                                                              for a, b in fast))]
    # Charleston: aperto + chiuso insieme no, aperto + pedale giu' no (resta l'aperto).
    opens = [t(n) for n in ns if n[1] == HAT_OPEN]
    if opens:
        ns = [n for n in ns if not (n[1] in (HAT_CLOSED, HAT_PEDAL)
                                    and any(abs(t(n) - o) < _SIMUL_S + margin for o in opens))]
    return ns


def _render(hits, s, pl, start, end, bpm, channel, db):
    """Swing, umanizzazione, dinamica e kit: dai colpi alle coppie di eventi."""
    who, bar_len = pl.who, pl.bar_len
    # Umanizzatore: 0 = sulla griglia e velocity esatte; 1 = un batterista largo (deviazione ~7 ms per
    # humanize 1, punte fino a ~2.3 volte, piu' ogni battuta un filo avanti o dietro). In movimenti.
    feel = s['humanizer']
    to_beats = float(bpm) / 60000.0
    sigma = HUMAN_MS * who['humanize'] * feel * to_beats
    drift = DRIFT_MS * who['humanize'] * feel * to_beats
    # Forza: scarto di ogni colpo, onda lenta della frase, mano che accenta un po' diverso ogni battuta.
    hand = feel * who['humanize']
    vel_sd, swell, hand_var = VEL_SD * hand, SWELL * hand, HAND * min(1.0, hand)
    # Dinamica: 0 = velocity quasi piatte, 0.5 = come scritte, 1 = accenti marcati.
    d = s['dynamics']
    contrast = 0.2 + 1.6 * d if d <= 0.5 else 1.0 + 0.8 * (d - 0.5)
    # Sopra meta' il batterista spinge anche cassa e rullante: l'uno su, i passaggi giu', la testa della
    # frase piu' forte. Il livello medio resta quello. A 0.5 e sotto non cambia nulla.
    push = max(0.0, 2 * d - 1)
    # La tasca del batterista (chi sta avanti, chi dietro) e lo swing suo: a umanizzatore 0 tutto sulla
    # griglia, da 0.5 in su per intero.
    pocket_amount = min(1.0, 2 * feel)
    ms = pocket_amount * to_beats
    lay = who['lay'] * ms
    pocket = {lane: who['pocket'].get(group, 0) * ms for lane, group in _POCKET.items()}
    unit = db['swing_unit']
    swing = s['swing'] if unit else 0.0
    if unit == 16:
        swing = min(1.0, swing + who['swing16'] * pocket_amount)
    elif unit == 8:
        swing = min(1.0, swing + who['swing8'] * pocket_amount)
    accents = who['hats']
    notes = []
    voices = P.VOICES
    kit = {lane: s['kit'][part_of(note)] for lane, note in voices.items()}
    # Volume del pezzo per corsia (i piatti d'accento hanno 'cymbals', piu' sotto).
    lane_volume = {lane: s['vol_perc'] for lane in voices}
    for key, lanes in VOLUME_PARTS.items():
        for lane in lanes:
            lane_volume[lane] = s[key]
    for note_lane, note in voices.items():
        if note in _ACCENT_CYMBALS:
            lane_volume[note_lane] = s['cymbals']
    backbeat = {'s', 'x', 'cl'}
    pulse = {'h', 'r', 'k'}
    rngs, gains, shifts, depths, waves = {}, {}, {}, {}, {}

    def wave(b):                                   # livello della frase a inizio battuta b (-1..1)
        w = waves.get(b)
        if w is None:
            w = waves[b] = random.Random(f"{seed}:sw:{b}").random() * 2 - 1
        return w
    seed, power = s['seed'], who['power']
    last_ok = end - 2 * _MIN_LEN
    grace_scale = float(bpm) / 120.0
    chokes = sorted((h[0], voices[h[1][len(CHOKE):]]) for h in hits
                    if h[1].startswith(CHOKE) and kit.get(h[1][len(CHOKE):]))
    hits = [h for h in hits if not h[1].startswith(CHOKE)]
    hits.sort(key=lambda h: (h[0], h[1]))
    for beat, lane, velocity, grace in hits:
        if grace == 'ghost':                       # ghost scritta in un fill o in un finale
            if not s['ghosts']:
                continue
            grace = 0
        roll = grace == 'roll'
        if roll:                                   # rullatina: colpi veri, non abbellimenti attaccati
            grace = 0
        if not kit[lane]:
            continue
        bar = int(beat // bar_len)
        rnd = rngs.get(bar)
        if rnd is None:                            # uno per battuta: le battute restano indipendenti
            gen = random.Random(f"{seed}:h:{bar}")
            rnd = rngs[bar] = gen.random
            gains[bar] = LEVEL_GAIN[pl.ld(bar)] * power
            shifts[bar] = (gen.random() * 2 - 1) * drift
            depths[bar] = 1 + (gen.random() * 2 - 1) * hand_var
        frac = beat % 1.0
        t = beat / bar_len - bar                   # dove siamo nella battuta (0..1): l'onda passa da qui
        level = swell * (wave(bar) * (1 - t) + wave(bar + 1) * t)
        if swing and roll:
            beat += _swing_warp(frac, unit, swing)
        elif swing:
            q = frac * 4
            iq = int(q + 0.5)
            if unit == 16 and abs(q - iq) < 1e-6 and iq % 2 == 1:
                beat += swing / 12.0
            elif unit == 8 and abs(frac - 0.5) < 1e-6:
                beat += swing / 6.0
        grid = beat
        if lane in backbeat:
            beat += lay
        else:
            beat += pocket.get(lane, 0.0)
        accent = 1 + (accents[_subdivision(frac)] - 1) * depths[bar] if lane in _ACCENTED else 1.0
        if start - 0.125 <= beat < start:
            beat = start                           # primo colpo appena in anticipo: sul bordo
        if beat < start - 1e-9 or beat >= last_ok:
            continue
        # Scarto dalla griglia: quasi gaussiano (somma di tre estrazioni), limitato a 2.3 deviazioni (con la
        # spinta della battuta resta entro ~20 ms per il batterista piu' largo).
        dev = (rnd() + rnd() + rnd() - 1.5) * 2.0 * sigma
        beat += max(-2.3 * sigma, min(2.3 * sigma, dev)) + shifts[bar]
        beat = last_ok if beat > last_ok else (start if beat < start else beat)
        if _is_ghost(lane, velocity):
            # Le ghost restano ghost a ogni forza e dinamica: solo un filo di variazione.
            v = ghost_velocity(velocity) + (rnd() * 2 - 1) * 3 * feel
        else:
            if velocity <= _SOFT_MAX:
                v = velocity * (0.85 + 0.15 * gains[bar])
            else:
                pivot = _PIVOT.get(lane, 80)
                # Il crescendo di una rullatina resta un crescendo: la dinamica non lo appiattisce (a 0) e
                # non lo schiaccia sulle ghost (a 1); lo stacco fra le mani cresce gia' con lei (_hand_shape).
                c = min(1.0, max(0.6, contrast)) if roll else contrast
                v = pivot + (velocity * accent - pivot) * c
                if push and not roll:              # rullatine: la loro forma la fanno le due mani
                    v += push * _metric_push(lane, beat - bar * bar_len, frac, bar)
                v = v * gains[bar]
                if frac < 1e-6 and lane in pulse:
                    v += 3
                if v > _KNEE:                      # sopra il ginocchio si comprime: gli accenti restano accenti
                    v = _KNEE + (v - _KNEE) * 0.5
            # La mano dopo il ginocchio, se no gli accenti sarebbero i colpi piu' uguali. Quasi gaussiana,
            # entro 2.3 deviazioni, in proporzione alla forza (un tocco resta un tocco).
            sd = vel_sd * _VEL_LANE.get(lane, 0.8)
            jit = max(-2.3 * sd, min(2.3 * sd, (rnd() + rnd() + rnd() - 1.5) * 2.0 * sd))
            v += (jit + level) * v / 100.0
            if lane == 's' and velocity > _SOFT_MAX:   # un colpo vero (commento, accento) resta sopra le ghost
                v = max(v, _NOT_GHOST)
        v = 127 if v > 127 else (1 if v < 1 else int(v))
        note = voices[lane]
        volume = lane_volume[lane]
        if volume != 1.0:                          # dopo il tetto a 127: abbassare si sente sempre
            v = max(1, int(v * volume + 0.5))
        gfrac = grid % 1.0
        main = [round(beat, 6), note, v, [], grid,
                (_role(lane, note, velocity), velocity, -min(gfrac, 1.0 - gfrac))]
        notes.append(main)
        if grace and s['ghosts']:                  # flam e drag sono ghost anche loro
            # Offset in movimenti a 120 bpm (grace_scale li tiene fissi in ms): flam ~18 ms, drag ~30 e ~15 ms.
            # Piu' larghi suonano come sedicesimi/trentaduesimi in piu', cioe' fuori tempo.
            for off in ((0.035,) if grace == 'flam' else (0.06, 0.03)):
                g_beat = beat - off * grace_scale
                if g_beat >= start:
                    main[3].append([round(g_beat, 6), note, max(1, min(30, int(v * 0.3)))])
    # Prima sulla griglia (esatta), poi sui tempi suonati: cio' che salta
    # non dipende dall'umanizzatore ne' dalla forza, e a umanizzatore 0 il secondo passaggio non fa nulla.
    notes = _humanly(notes, bpm, who["double"] > 0, 4)
    notes = _humanly(notes, bpm, who['double'] > 0, 0)
    flat = []
    for n in notes:
        flat.append(n[:3])
        flat += n[3]
    return _to_events(flat, end, channel, chokes)


def _swing_warp(frac, unit, swing):
    """Lo spostamento dello swing per un colpo in un punto qualsiasi del movimento (`frac`): stira i pezzi fra
    i punti che lo swing sposta, cosi' i trentaduesimi di una rullatina restano in fila con i sedicesimi
    swingati intorno. Sui punti della griglia vale quanto lo swing di _render."""
    if unit == 16:
        d, half = swing / 12.0, frac % 0.5
        x = half / 0.25
        return d * x if x <= 1 else d * (2 - x)
    if unit == 8:
        d, x = swing / 6.0, frac / 0.5
        return d * x if x <= 1 else d * (2 - x)
    return 0.0


def _to_events(notes, end, channel, chokes=()):
    """Da colpi a coppie note-on/note-off senza sovrapposizioni per pezzo, piu' i choke dei piatti (aftertouch
    polifonico dopo il colpo, solo se il piatto e' stato colpito prima e non di nuovo nel frattempo)."""
    by_note = {}
    for beat, note, velocity in sorted(notes):
        hits = by_note.setdefault(note, [])
        if hits and beat - hits[-1][0] < _SAME_HIT:
            hits[-1][1] = max(hits[-1][1], velocity)
        else:
            hits.append([beat, velocity])
    events = []
    for note, hits in by_note.items():
        for i, (beat, velocity) in enumerate(hits):
            off = min(beat + NOTE_LEN, end - _MIN_LEN)
            if i + 1 < len(hits):
                off = min(off, hits[i + 1][0] - _MIN_LEN)
            events.append((beat, 1, [0x90 | channel, note, velocity]))
            events.append((round(off, 6), 0, [0x80 | channel, note, 0]))
    for beat, note in chokes:
        before = [h[0] for h in by_note.get(note, ()) if h[0] <= beat]
        if before and beat < end - _MIN_LEN:
            events.append((round(beat, 6), 2, [0xA0 | channel, note, 100]))
    events.sort(key=lambda e: (e[0], e[1], e[2][1]))
    return [(beat, data) for beat, _order, data in events]
