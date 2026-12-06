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
DYNAMICS_DEFAULT = 0.5
HUMANIZER_DEFAULT = 0.5
GHOSTS_DEFAULT = 0.5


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
_SAME_HIT = 0.02            # due colpi sullo stesso pezzo piu' vicini di cosi' sono uno

# Personalita': le stesse regole, pesate in modo diverso.
#   humanize  scarto dalla griglia (ms)            ghost  gusto per le ghost notes
#   dynamics  variazione casuale della velocity    fill   voglia di fill
#   ride      voglia di ride nelle parti forti     power  forza dei colpi
#   lay       rullante in ritardo (+) o anticipo (-) in ms
DRUMMERS = {
    'marco': {'humanize': 3, 'ghost': 0.35, 'dynamics': 5, 'fill': 0.8, 'ride': 0.3, 'power': 1.0, 'lay': 0},
    'sara': {'humanize': 5, 'ghost': 0.5, 'dynamics': 8, 'fill': 1.3, 'ride': 0.65, 'power': 1.08, 'lay': -2},
    'luca': {'humanize': 7, 'ghost': 1.0, 'dynamics': 10, 'fill': 1.0, 'ride': 0.2, 'power': 0.97, 'lay': 9},
    'anna': {'humanize': 6, 'ghost': 0.7, 'dynamics': 9, 'fill': 0.6, 'ride': 0.8, 'power': 0.86, 'lay': 4},
}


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
        'complexity': _unit(settings.get('complexity'), 0.5),
        'loudness': _unit(settings.get('loudness'), 0.6),
        'fill': _unit(settings.get('fill'), 0.5),
        'swing': _unit(settings.get('swing'), P.STYLES[style]['swing']),
        'cymbals': _unit(settings.get('cymbals'), CYMBALS_DEFAULT),
        'dynamics': _unit(settings.get('dynamics'), DYNAMICS_DEFAULT),
        'humanizer': _unit(settings.get('humanizer'), HUMANIZER_DEFAULT),
        'ghosts': _unit(settings.get('ghosts'), GHOSTS_DEFAULT),
        'intro': intro if intro in INTROS else 'auto',
        'ending': ending if ending in ENDINGS else 'auto',
        'follow': follow,
        'pace': pace if pace in PACES else 'normal',
        'kit': {part: bool(kit.get(part, True)) for part in KIT_PARTS},
        'seed': seed,
    }


def _differs(a, b):
    """Due sezioni sono diverse abbastanza da meritare un passaggio?"""
    return (a['style'] != b['style'] or a['pace'] != b['pace'] or abs(a['loudness'] - b['loudness']) >= 0.12
            or abs(a['complexity'] - b['complexity']) >= 0.2)


def _level_of(loudness):
    return 0 if loudness < 0.36 else (1 if loudness < 0.7 else 2)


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
        # Passo piu' fitto per i colpi del groove (None = la griglia dello stile): negli ottavi un movimento
        # e' una croma, e i sedicesimi del materiale diventerebbero trentaduesimi. Piatti, ghost e percussioni
        # restano sulle pulsazioni (gli ottavi): l'hi-hat a sedicesimi in 7/8 sarebbe una mitragliatrice.
        # Cassa e rullante fuori dalle pulsazioni (sedicesimi) solo con un groove complesso.
        self.step = shape.step if shape is not None else None
        self.light_step = max(1.0, self.step) if self.step is not None else None
        if self.step is not None and s['complexity'] < 0.6:
            self.step = self.light_step
        # La suddivisione degli abbellimenti di fine frase: un sedicesimo del brano, una croma in terzine.
        compound = shape is not None and shape.mode == 'compound'
        self.triplets = compound
        self.sub = 1 / 3.0 if compound else max(0.25, shape.step if shape is not None and shape.step else 0.25)
        # Al doppio restano i colpi leggeri sulla griglia dello stile o sulle crome (in terzine solo la griglia).
        self.dense = (self.db['grid'],) if compound else (self.db['grid'], 2)
        self.who = DRUMMERS[s['drummer']]
        self.origin = ctx.music_bar() if ctx else 0
        # Lo slider conta piu' del carattere: chi ha poca voglia di fill ne fa meno, ma lo slider si sente sempre.
        self.F = min(1.0, s['fill'] * (0.5 + 0.5 * self.who['fill']))
        self._loud = {}
        # Quanto piu' lenti suonano fill, intro e finali: l'andatura del groove, vista dal tempo.
        self.stretch = {'half': 2.0, 'double': 0.5}.get(s['pace'], 1.0) * (shape.stretch if shape is not None else 1)

    def on_step(self, pos, light=False):
        """La posizione cade sul passo del metro (sempre, senza passo); `light` per piatti, ghost e percussioni."""
        step = self.light_step if light else self.step
        return step is None or abs(pos / step - round(pos / step)) < 1e-6

    def keeps(self, hit):
        """Il colpo del groove sta sul passo del metro."""
        return self.on_step(hit[0], _light(hit))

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

    def level(self, bar):
        return _level_of(self.loudness(bar))

    # ── groove ────────────────────────────────────────────────────────
    def groove(self, bar, rng):
        """Colpi di una battuta di groove: [(pos, corsia, velocity, abbellimento)]."""
        s, who, level = self.s, self.who, self.level(bar)
        grooves = self.db['levels'][level]
        n = len(grooves)
        pick = random.Random(f"{s['seed']}:groove:{level}").random()
        index = min(n - 1, max(0, int(s['complexity'] * n + (pick - 0.5) * 0.7)))
        groove = grooves[index]
        cx = s['complexity']
        hits = []
        for pos, lane, vel, orn in self.pattern(groove, bar):
            if orn:
                # Anche a zero qualche ghost resta: quelle scritte nel groove e un po' di ornamenti.
                chance = (0.15 + 0.85 * s['ghosts']) * (1.0 + who['ghost']) if lane == 's' else cx * 0.9
                if rng.random() >= chance:
                    continue
            hits.append((pos, lane, vel, 0))
        # Ghost notes in piu' sulle suddivisioni libere, quante ne chiede lo slider (0 = nessuna), meno nelle
        # parti forti. Estrazioni proprie e tutte fatte: alzare lo slider aggiunge ghost senza
        # spostare ne' le altre ne' le scelte del resto della battuta.
        grid = self.db['grid']
        draws = random.Random(f"{s['seed']}:ghost:{bar}")
        draws = [(draws.random(), draws.random()) for _ in range(self.bar_len * grid)]
        p = s['ghosts'] * 0.78 * who['ghost'] * (0.5 if level == 2 else 1.0)
        taken = {round(h[0], 3) for h in hits if h[1] in ('s', 'x', 'cl')}
        loud = [h[0] for h in hits if h[1] in ('s', 'cl') and h[2] > 70]
        for step, (x, y) in enumerate(draws):
            pos = step / grid
            if step % grid == 0 or x >= p or round(pos, 3) in taken or any(abs(pos - t) < 0.3 for t in loud):
                continue
            hits.append((pos, 's', P.DIGIT_VELOCITY['1' if y < 0.25 else ('2' if y < 0.8 else '3')], 0))
        # Nelle parti forti chi ama il ride lascia l'hi-hat; nelle sezioni piu' piene del
        # brano (i ritornelli) anche chi lo ama meno.
        lifted = self.ctx is not None and bar in self.ctx.lifted and level >= 1
        if (level == 2 and who['ride'] > 0.55) or (lifted and who['ride'] >= 0.3):
            hits = [(p, 'r' if lane == 'h' else lane, v, g) for p, lane, v, g in hits]
        hits = self.details(bar, hits)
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

    def details(self, bar, hits):
        """Piccoli tocchi che seguono gli slider passo per passo: una cassa in piu' o
        in meno, una ghost, un hi-hat aperto, un piatto, una rullatina. Ogni battuta ha
        i suoi candidati, ognuno con una soglia fissa (dal seed e dalla battuta): un
        tocco c'e' se lo slider supera la sua soglia. Cosi' ogni piccolo spostamento
        aggiunge o toglie qualcosa, e tornando indietro si ritrova la stessa battuta."""
        s, bar_len = self.s, self.bar_len
        cx, loud = s['complexity'], self.loudness(bar)
        rnd = random.Random(f"{s['seed']}:det:{bar}")
        grid = self.db['grid']
        k = bar - self.origin + 1
        out = list(hits)
        lanes = {h[1] for h in out}
        keep = 'r' if 'r' in lanes and 'h' not in lanes else ('h' if 'h' in lanes else None)
        # I controtempi; senza suddivisioni sul passo del metro (7/16: un movimento = un sedicesimo)
        # i movimenti deboli.
        offbeats = ([st / grid for st in range(bar_len * grid) if st % grid and self.on_step(st / grid)]
                    or [float(b) for b in range(1, bar_len)])
        light_offbeats = [p for p in offbeats if self.on_step(p, True)] or [float(b) for b in range(1, bar_len)]
        taken = lambda pos, which: any(abs(h[0] - pos) < 0.02 and h[1] in which for h in out)  # noqa: E731
        loud_hit = lambda pos: any(abs(h[0] - pos) < 0.2 and h[1] in ('s', 'cl') and h[2] > 70  # noqa: E731
                                   for h in out)

        # Tutte le estrazioni subito e sempre nello stesso ordine: una soglia superata
        # non deve spostare le scelte degli altri tocchi.
        r = [rnd.random() for _ in range(24)]
        pick = lambda seq, x: seq[min(len(seq) - 1, int(x * len(seq)))]  # noqa: E731
        span = lambda x, lo, hi: lo + x * (hi - lo)  # noqa: E731

        # ── complessita' ─────────────────────────────────────────────
        # Cassa in piu' su un controtempo libero (non attaccata al rullante).
        pos = pick(offbeats, r[0])
        if cx > span(r[1], 0.03, 0.95) and not taken(pos, ('k',)) and not loud_hit(pos):
            out.append((pos, 'k', 84, 0))
        # Cassa in meno: con poca complessita' le casse in controtempo spariscono.
        extra = sorted((h for h in out if h[1] == 'k' and h[0] % 1 > 0.01), key=lambda h: h[0])
        if extra and cx < span(r[3], 0.0, 0.45):
            out.remove(pick(extra, r[2]))
        # Ghost sul rullante.
        pos = pick(light_offbeats, r[4])
        if s['ghosts'] > span(r[5], 0.08, 1.0) and not taken(pos, ('s', 'x', 'cl')) and not loud_hit(pos):
            out.append((pos, 's', 38, 0))
        # Rullante del backbeat con l'abbellimento (flam o drag).
        backbeat = sorted((h for h in out if h[1] in ('s', 'cl') and h[2] > 70 and not h[3]), key=lambda h: h[0])
        if backbeat and cx > span(r[6], 0.25, 1.0):
            h = backbeat[-1]
            out[out.index(h)] = (h[0], h[1], h[2], 'flam' if r[7] < 0.6 else 'drag')
        # Hi-hat aperto su un controtempo.
        pos = pick([p for p in light_offbeats if p >= 1] or light_offbeats, r[8])
        if keep == 'h' and cx > span(r[9], 0.12, 1.0) and not taken(pos, ('o',)):
            out = [h for h in out if not (abs(h[0] - pos) < 0.02 and h[1] == 'h')]
            out.append((pos, 'o', 86, 0))
        # Rullatina sugli ultimi sedicesimi (a fine coppia di battute).
        if k % 2 == 0 and grid == 4 and cx > span(r[10], 0.18, 1.0) and not taken(bar_len - 0.25, ('s',)):
            out += [(bar_len - 0.5, 's', 44, 0), (bar_len - 0.25, 's', 58, 0)]

        # ── forza ────────────────────────────────────────────────────
        # Piatto sull'1 a inizio frase (e, piu' forte, a inizio coppia di battute).
        if ((k - 1) % 4 == 0 and loud > span(r[11], 0.08, 0.9)) or                 ((k - 1) % 2 == 0 and loud > span(r[12], 0.5, 1.1)):
            if not taken(0, ('c', 'c2')):
                out = [h for h in out if not (abs(h[0]) < 0.02 and h[1] in ('h', 'o', 'r'))]
                out.append((0, 'c', 100, 0))
        # Piano piano l'hi-hat si sfoltisce: un controtempo alla volta sparisce.
        thin = sorted((h for h in out if h[1] in ('h', 'r') and h[0] % 1 > 0.01), key=lambda h: h[0])
        for a, b in ((r[13], r[14]), (r[15], r[16])):
            if thin and loud < span(b, 0.0, 0.5):
                gone = pick(thin, a)
                thin.remove(gone)
                out.remove(gone)
        # Splash o campana del ride ogni tanto.
        pos = pick(light_offbeats, r[17])
        if loud > span(r[18], 0.15, 1.05):
            out.append((pos, 'sp' if keep != 'r' else 'b', 80, 0))
        # Cassa a terra in piu' sui movimenti quando si spinge (in 3 il valzer resta valzer).
        bricks = self.db['bricks']
        if bricks:
            # Nei mattoncini da 4, sul secondo o terzo movimento.
            spots = [at + d for at, b in zip(drum_db.brick_starts(bricks), bricks) if b == 4 for d in (1.0, 2.0)]
            pos = pick(spots, r[19]) if spots else None
        else:
            pos = float(1 + min(bar_len - 2, int(r[19] * (bar_len - 1)))) if bar_len == 4 else None
        if pos is not None and loud > span(r[20], 0.3, 1.0) and not taken(pos, ('k',)):
            out.append((pos, 'k', 92, 0))
        return out

    def kick_follow(self, bar, hits, rng):
        """La cassa sugli attacchi del basso: aggiunti sempre se la traccia da
        seguire e' scelta a mano (e tolti quelli che non c'entrano), solo i
        piu' evidenti in automatico."""
        ctx = self.ctx
        if ctx is None or not ctx.has_bass:
            return hits
        steps = ctx.bar_bass(bar)
        if len(steps) < 2:
            return hits
        explicit = isinstance(self.s['follow'], int)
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
            if explicit or (on_eighth and rng.random() < 0.35 + 0.4 * self.s['complexity']):
                out.append((b, 'k', 96 if b == int(b) else 80, 0))
        return out

    # ── fill ──────────────────────────────────────────────────────────
    def fill_plan(self, bar, transition=0.0, forced=False):
        """(movimenti del fill a fine `bar`, fill, crash d'arrivo nella battuta dopo)
        oppure None. `transition` > 0 se dopo si sale, < 0 se si scende."""
        s, ctx, bar_len = self.s, self.ctx, self.bar_len
        rng = random.Random(f"{s['seed']}:fill:{bar}")
        level, after = self.level(bar), self.level(bar + 1)
        k = bar - self.origin + 1
        if not forced and transition == 0 and after != level and k % 4 == 0:
            transition = 1.0 if after > level else -1.0
        F = self.F
        # Lo slider dice quanto spesso: 0 = solo nei passaggi fra sezioni; a meta' un fill ogni 8
        # battute e qualcuno a fine frase da 4; al massimo un fill a ogni frase e fill corti (un
        # movimento) anche a meta' frase. Stessa estrazione per ogni valore: alzando lo slider i
        # fill che c'erano restano e se ne aggiungono altri.
        mini = False
        if transition > 0:
            p = 0.55 + 0.45 * F
        elif transition < 0:
            p = 0.35 + 0.4 * F
        elif k % 16 == 0:
            p = 0.15 + 1.1 * F
        elif k % 8 == 0:
            p = 1.4 * F
        elif k % 4 == 0:
            p = 1.5 * (F - 0.2)
        elif k % 2 == 0:
            p, mini = 1.6 * (F - 0.55), True
        else:
            p = 0.0
        tail = ctx.bar_tail(bar) if ctx else None
        if ctx is not None and transition == 0:
            # La melodia che respira invita al fill; quella fitta lo accorcia (piu' sotto) e
            # lo rende un po' piu' raro, ma non lo cancella.
            if tail >= 1.5:
                p += 0.25 * F + (0.1 if k % 4 == 0 else 0.0)
            elif tail < 0.6:
                p *= 0.75
            if ctx.bar_busy(bar) >= 4:
                p *= 0.8
        if forced:
            p = 1.0
        if F <= 0.02 and not forced:
            p = 0.0
        if rng.random() >= p:
            return None
        length = 1 + int(F * (bar_len - 1) * 0.75 + rng.random() * 0.8)
        if k % 8 == 0:
            length += 1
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
        Se non ce n'e' uno che ci sta, nessun fill."""
        stretch = self.stretch
        if stretch != 1:
            fit = [f['beats'] for f in self.db['fills'] if f['beats'] * stretch <= length + 1e-9]
            if not fit:
                return None
            length = max(fit)
        fill = self._choose_fill(length, target, transition, rng)
        return None if fill is None else drum_db.stretch_fill(fill, stretch)

    def _choose_fill(self, length, target, transition, rng):
        # Non per tutte le lunghezze ci sono fill (in 4/4 non ce ne sono da 3 movimenti):
        # si prende la lunghezza disponibile piu' vicina, meglio piu' corta.
        sizes = {f['beats'] for f in self.db['fills']}
        if sizes and length not in sizes:
            length = min(sizes, key=lambda b: (abs(b - length) + (0.5 if b > length else 0), b))
        pool = [f for f in self.db['fills'] if f['beats'] == length]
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
        # Semplice -> fill radi, complesso -> fill fitti, con un po' di liberta'.
        center = self.s['complexity'] * (len(pool) - 1)
        width = max(2.0, len(pool) / 3.0)
        weights = [max(0.05, 1.0 - abs(i - center) / width) for i in range(len(pool))]
        return rng.choices(pool, weights)[0]

    def variation(self, bar, hits, rng):
        """Abbellimento in chiusura di frase senza fill."""
        bar_len = self.bar_len
        choice = rng.choice(('kick', 'open', 'ghosts', 'kick', 'splash' if self.level(bar) else 'ghosts'))
        q = self.sub
        last = bar_len - q
        if choice == 'kick':
            hits.append((last, 'k', 80, 0))
        elif choice == 'open':
            hits = [h for h in hits if not (abs(h[0] - (bar_len - 2 * q)) < 0.01 and h[1] in ('h', 'o', 'r'))]
            hits.append((bar_len - 2 * q, 'o', 92, 0))
        elif choice == 'ghosts':
            hits += [(bar_len - 3 * q, 's', 34, 0), (last, 's', 48, 0)]
        else:
            hits.append((bar_len - 2 * q, 'sp', 84, 0))
        return hits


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
    if ctx is not None and ctx.final_release is not None and abs(ctx.last_onset - T) < 1e-6:
        hold = ctx.final_release - T
        if len(ctx.final_hits) >= 3:
            return 'catch', hold
        if hold >= 2 and getattr(ctx, 'final_held', True):
            # Accordo tenuto: si suona fino a quando smette (forte col rullo sui tom, piano col ride).
            # La coda di un suono che si spegne (pianoforte col pedale) non e' un accordo tenuto.
            return names['rumble' if level >= 1 else 'swell'], hold
    options = {0: ('soft', 'splash', 'fade', 'hit1', 'soft'),
               1: ('hit1', 'hit2', 'roll', 'troll', 'chacha', 'dry'),
               2: ('hit2', 'hit4', 'big', 'unison', 'stabs', 'hit2')}[level]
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
    rel = drum_db.render_ending(db, names[kind], bar_len, None, player.stretch)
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
            hits += [(at + p, lane, v, g) for p, lane, v, g in drum_db.render_intro(db, index, bars, bar_len, pl.stretch)]
            if level >= 1 or db['intros'][index][3] == 3:
                arrivals.add(intro_end_bar)

    # ── finale ────────────────────────────────────────────────────────
    T = None
    if s['ending'] != 'none' and nxt is None:
        if ctx is not None and ctx.last_onset is not None and start + 1 <= ctx.last_onset < end:
            T = ctx.last_onset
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
                room = math.floor((end - T - 0.01) * 4) / 4
                if room < 1:
                    names = {e[0]: i for i, e in enumerate(db['endings'])}
                    choice, hold = names['hit1' if pl.level(int(T // bar_len)) else 'soft'], None
                else:
                    hold = min(hold, room)
            rel = drum_db.render_ending(db, choice, bar_len, hold, pl.stretch)
            ending_hits = [(T + p, lane, v, g) for p, lane, v, g in rel]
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
            bar_hits = [h for h in bar_hits if pl.keeps(h)]          # negli ottavi niente trentaduesimi
        plan = None
        # Cambio di sezione nella musica: prima si avvisa, poi il fill porta dentro.
        change = ctx.changes.get(bar + 1) if ctx is not None else None
        if change is not None and any(abs(g[1] - (bar + 1) * bar_len) < bar_len for g in gaps):
            change = None                                   # dopo un vuoto ci pensa il vuoto
        soon = ctx.changes.get(bar + 2) if ctx is not None else None
        if bar == last_bar and nxt is not None and _differs(s, nxt) and end_fill:
            trend = nxt['loudness'] - s['loudness']
            trend = trend if abs(trend) >= 0.12 else 0.5        # cambio di stile: si sale
            plan = pl.fill_plan(bar, transition=1.0 if trend > 0 else -1.0, forced=True)
        elif change is not None and not (bar == last_bar and not end_fill):
            plan = pl.fill_plan(bar, transition=float(change) if change else 0.5, forced=True)
        elif not (bar == last_bar and not end_fill):
            plan = pl.fill_plan(bar)
        if plan is not None:
            length, fill, arrival = plan
            bar_hits = _apply_fill(bar_hits, fill, bar_len - length, bar_len)
            if arrival:
                arrivals.add(bar + 1)
        elif (bar - pl.origin + 1) % 4 == 0 and rng.random() < 0.25 + 0.55 * s['complexity']:
            bar_hits = pl.variation(bar, bar_hits, rng)
        if plan is None and soon is not None and soon >= 0 and bar < last_bar:
            bar_hits = pl.variation(bar, bar_hits, random.Random(f"{s['seed']}:soon:{bar}"))
        if bar in arrivals:
            level = pl.level(bar)
            crash = CRASH if (bar // 2) % 2 == 0 or level < 2 else CRASH_2
            bar_hits = [h for h in bar_hits if not (abs(h[0]) < 0.01 and h[1] in ('h', 'o', 'r', 'b', 'c'))]
            bar_hits += [(0, 'c2' if crash == CRASH_2 else 'c', 118 if level else 92, 0), (0, 'k', 112, 0)]
        hits += [(at + p, lane, v, g) for p, lane, v, g in bar_hits]

    # Stacco: il colpo con la band, silenzio, e un lancio per la ripresa.
    for t, resume in stops:
        level = pl.level(int(t // bar_len))
        # Lancio verso la ripresa: un movimento, due se lo stacco e' lungo.
        launch = 2 if resume - t >= 3.5 else (1 if resume - t >= 2 else 0)
        silent.append((t - 1e-6, resume - launch - 1e-6))
        ending_hits += [(t, 'c' if level else 's', 118 if level else 104, 0), (t, 'k', 112, 0)]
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
        hits = [h for h in hits if not (abs(h[0] - t) < 0.06 and h[1] in ('h', 'o', 'r', 'b'))]
        hits += [(t, 'c', int(96 + 28 * strength), 0), (t, 'k', 108, 0)]

    if silent:
        hits = [h for h in hits if not any(a <= h[0] < b for a, b in silent)]
    hits += ending_hits
    # Dopo il finale, a parte il finale stesso, niente.
    return _render(hits, s, pl, start, end, bpm, channel, db)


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


def _render(hits, s, pl, start, end, bpm, channel, db):
    """Swing, umanizzazione, dinamica e kit: dai colpi alle coppie di eventi."""
    who, bar_len = pl.who, pl.bar_len
    # Umanizzatore: 0 = velocity esatte e tempo quasi preciso, 0.5 = il carattere del batterista
    # un po' piu' vivo, 1 = molto libero. Sposta solo l'ampiezza: le estrazioni restano le stesse.
    feel = s['humanizer']
    max_jitter = who['humanize'] * min(1.5, 2 * feel if feel < 0.5 else 0.5 + feel) / 1000.0 * float(bpm) / 60.0
    spread = who['dynamics'] / 100.0 * 3.0 * feel
    lay = who['lay'] / 1000.0 * float(bpm) / 60.0
    unit = db['swing_unit']
    swing = s['swing'] if unit else 0.0
    notes = []
    voices = P.VOICES
    kit = {lane: s['kit'][part_of(note)] for lane, note in voices.items()}
    backbeat = {'s', 'x', 'cl'}
    pulse = {'h', 'r', 'k'}
    rngs, gains = {}, {}
    seed, power = s['seed'], who['power']
    last_ok = end - 2 * _MIN_LEN
    grace_scale = float(bpm) / 120.0
    hits.sort(key=lambda h: (h[0], h[1]))
    for beat, lane, velocity, grace in hits:
        if not kit[lane]:
            continue
        bar = int(beat // bar_len)
        rnd = rngs.get(bar)
        if rnd is None:                            # uno per battuta: le battute restano indipendenti
            rnd = rngs[bar] = random.Random(f"{seed}:h:{bar}").random
            loud = pl.loudness(bar)
            # La dinamica (0-1) e' quanto il gain segue la forza: a 0 e' fisso, a 1 sale di 0.6 su tutta la corsa.
            # La forza di base (0.6) suona uguale a ogni dinamica; le ghost seguono meno.
            span = 0.6 * s['dynamics']
            gains[bar] = ((0.95 + span * (loud - 0.6)) * power, 1.03 + 0.55 * span * (loud - 0.6))
        frac = beat % 1.0
        if swing:
            q = frac * 4
            iq = int(q + 0.5)
            if unit == 16 and abs(q - iq) < 1e-6 and iq % 2 == 1:
                beat += swing / 12.0
            elif unit == 8 and abs(frac - 0.5) < 1e-6:
                beat += swing / 6.0
        if lane in backbeat:
            beat += lay
        if start - 0.125 <= beat < start:
            beat = start                           # primo colpo appena in anticipo: sul bordo
        if beat < start - 1e-9 or beat >= last_ok:
            continue
        beat += (rnd() * 2 - 1) * max_jitter
        beat = last_ok if beat > last_ok else (start if beat < start else beat)
        # Le ghost restano ghost anche nelle parti forti.
        v = velocity * gains[bar][0 if velocity >= 50 else 1] * (1 + (rnd() * 2 - 1) * spread)
        if frac < 1e-6 and lane in pulse:
            v += 3
        if v > _KNEE:                              # sopra il ginocchio si comprime: gli accenti restano accenti
            v = _KNEE + (v - _KNEE) * 0.5
        v = 127 if v > 127 else (1 if v < 1 else int(v))
        note = voices[lane]
        if note in _ACCENT_CYMBALS:                # dopo il tetto a 127: abbassare si sente sempre
            v = max(1, int(v * s['cymbals'] + 0.5))
        notes.append([round(beat, 6), note, v])
        if grace:
            for off in ((0.045,) if grace == 'flam' else (0.1, 0.055)):
                g_beat = beat - off * grace_scale
                if g_beat >= start:
                    notes.append([round(g_beat, 6), note, max(1, int(v * 0.42))])
    return _to_events(notes, end, channel)


def _to_events(notes, end, channel):
    """Da colpi a coppie note-on/note-off senza sovrapposizioni per pezzo."""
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
    events.sort(key=lambda e: (e[0], e[1], e[2][1]))
    return [(beat, data) for beat, _order, data in events]
