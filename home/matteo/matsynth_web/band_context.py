"""Cosa ascolta il batterista della band dal vivo: il SongContext (drum_follow) stimato SENZA il futuro.

Il batterista di una clip (drummer.py + drum_follow.build) vede tutto il brano: energia di ogni battuta rispetto
alla media del pezzo, dove la melodia respira (tail), il basso, i colpi d'insieme, gli stacchi, i cambi di sezione
e i ritornelli. La band (band_player.py) genera la battuta b all'inizio della b-1: di tutto questo sa solo il
passato. Qui gli stimatori, leggeri (solo libreria standard), per riempire il SongContext della battuta b:

- energia per battuta con la stessa formula di drum_follow (velocity + quanto suona, pedale compreso), normalizzata
  sul 90-esimo percentile delle battute suonate FINORA, e la media della sessione (scorrevole, al posto di un
  REF_ENERGY fisso); le battute non ancora finite (b-1, b, il resto della frase) sono previste dalle ultime finite;
- tail (silenzio della melodia a fine battuta) dalla mediana pesata di b-4, b-8 (stessa posizione nella frase) e
  b-2; busy (attacchi negli ultimi 2 movimenti) allo stesso modo (drummer.py oggi non lo legge, resta per la firma);
- colpi d'insieme e stacchi PREVISTI per ripetizione di frase: se 4 e 8 battute prima (16 se c'e') nella stessa
  posizione c'era un colpo, lo si prevede con una confidenza (pesi REP_W); i colpi passano da HIT_CONF (tutti e tre:
  un crash sbagliato si sente piu' di uno mancato), gli stacchi da STOP_CONF (-4 e -8);
- il basso della band: bar_bass(battuta, passi) lo registra chi lo pianifica; la battuta b usa il suo piano se c'e'
  gia' (basso pianificato prima della batteria) se no quello della b-1;
- cambi di sezione riconosciuti a posteriori (stessa misura di drum_follow._sections sulle battute finite: un cambio
  alla battuta c si vede quando e' finita la c+1), sezione corrente "sollevata" se la sua energia supera la media
  di LIFT; cambi PREVISTI dalla forma (un cambio 8 e 16 battute prima nella stessa posizione).

Reazione rapida (thread che suona, solo aritmetica): `stop_poll(ora)` riconosce uno stacco suonato ADESSO (accordo
di almeno 3 note, lasciato entro STOP_HOLD movimenti, poi silenzio di tastiera e pedale da STOP_WAIT) e lo dice una
volta sola; `resumed(ora)` dice se dopo lo stacco ho ripreso a suonare. Cosa ne fa la band (tagliare la batteria
a meta' battuta, crash alla ripresa) lo decide band_player.

API (tempi in QUARTI del brano, come band_player; il contesto esce nei movimenti del batterista, quarti / scale):

    lc = LiveContext(bar_len=shape.bar, scale=shape.scale)
    # thread che suona (o chi riceve le note), solo append + poche variabili:
    lc.note_on(t, nota, vel, part='keys')      # part: 'keys' (chi suona: melodia e accordi) | 'bass' (la band)
    lc.note_off(t, nota, part='keys')
    lc.pedal(t, giu)                           # sustain della tastiera
    lc.stop_poll(t) -> None | (colpo, silenzio_da)   # stacco suonato adesso (una volta per stacco)
    lc.resumed(t) -> bool                     # ripreso a suonare dopo l'ultimo stacco segnalato
    # thread band-gen:
    lc.bar_bass(battuta, passi)                # passi da sedicesimo (movimenti * 4) del basso pianificato
    lc.fill_context(ctx, battuta, now=None)    # riempie il SongContext per `battuta`; now = quarti di adesso
                                               # (predefinito: l'inizio della battuta prima, come band-gen)

fill_context legge solo le note gia' arrivate (prima di `now`): il contesto della battuta b non dipende da cio' che
si suona dopo. Costo: lineare nelle note arrivate dall'ultima chiamata, piu' poche battute; sul PC ~0,1 ms.
"""

import bisect
import math
import time
from collections import deque

TOGETHER = 0.06          # movimenti: attacchi piu' vicini sono un colpo solo (drum_follow._TOGETHER)
REP_W = {4: 0.5, 8: 0.35, 16: 0.15}   # quanto conta un colpo 4, 8, 16 battute prima nella stessa posizione
REP_TOL = 0.13           # movimenti: tolleranza della "stessa posizione"
HIT_CONF = 1.0           # colpo d'insieme previsto da qui (4, 8 e 16 battute prima). Sul pezzo del 12-22
                         # (improvvisato) col solo -4: 8 presi e 35 falsi; con -4 e -8: 2 e 6; con tutti: 0 e 0
STOP_CONF = 0.85         # stacco previsto da qui (4 e 8 battute prima)
CHANGE_CONF = 0.85       # cambio di sezione previsto dalla forma da qui (8 e 16 battute prima)
TAIL_W = ((4, 0.45), (8, 0.3), (2, 0.25))   # riferimenti per tail/busy: (battute prima, peso)
PRED_W = (0.6, 0.4)      # energia di una battuta non finita: ultime due finite
PRIOR_MEAN = 0.6         # media della sessione prima di avere battute (il vecchio REF_ENERGY)
MIN_BARS = 2             # battute finite prima di fidarsi della media misurata
LIFT = 0.1               # sezione sollevata: sopra la media di tanto (drum_follow)
CHANGE_MIN = 0.45        # punteggio minimo di un cambio di sezione (drum_follow)
HISTORY = 40             # battute tenute in memoria (16 di ripetizione + finestre)
STOP_HOLD = 1.6          # movimenti: lo stacco e' un colpo lasciato entro cosi' (drum_follow)
STOP_WAIT = 0.5          # movimenti di silenzio dopo cui lo stacco suonato adesso e' sicuro abbastanza
IN_MAX = 50000            # eventi in coda al massimo (se fill_context non viene chiamata: band 'own', listen 0)
STOP_MAX_GAP = 2         # battute: oltre, non e' uno stacco ma la musica che smette (vuoto)


class _Bar:
    __slots__ = ('vel', 'count', 'cover', 'last_lead', 'busy', 'groups', 'parts', 'pitch', 'raw', 'done')

    def __init__(self):
        self.vel = 0.0            # somma velocity / 127 (tutte le parti)
        self.count = 0
        self.cover = 0.0          # battute di suono (somma su tutte le note)
        self.last_lead = None     # ultimo attacco della melodia (movimenti assoluti)
        self.busy = 0
        self.groups = []          # [(inizio, note, somma velocity, parti)]
        self.parts = set()
        self.pitch = 0.0
        self.raw = 0.0
        self.done = False


class LiveContext:
    """Stime dal vivo per il SongContext della band (vedi il docstring del modulo)."""

    def __init__(self, bar_len=4, scale=1.0, lead='keys'):
        self.bar_len = bar_len
        self.scale = float(scale)
        self.lead = lead
        # (t movimenti, genere, nota, vel, parte) dal thread che suona; il tetto (~ un'ora fitta) se nessuno svuota
        self._in = deque(maxlen=IN_MAX)
        # ── thread che suona: lo stacco di adesso ──
        self._k_on = set()               # note della tastiera tenute (dita)
        self._k_ped = False
        self._k_sus = set()              # lasciate col pedale giu'
        self._g_t = None                 # colpo in corso: inizio, note
        self._g_n = 0
        self._first = None
        self._quiet = None               # da quando tastiera e pedale tacciono
        self._stop_g = None              # colpo dello stacco gia' segnalato
        self._stop_at = None
        # ── band-gen ──
        self._bars = {}
        self._held = {}                  # (parte, nota) -> (inizio, vel)
        self._sus = []                   # [(parte, nota), inizio] lasciate col pedale giu' (come drum_follow.sustained:
                                         # una ribattuta non taglia la vecchia, suonano tutte fino al pedale su)
        self._ped = False
        self._sounding = 0               # note che suonano (dita o pedale), tutte le parti
        self._quiet_from = None          # fine dell'ultimo suono (tutte le parti), se tutto tace
        self._grp = None                 # [inizio, note, somma vel, parti] del colpo in corso
        self._last_grp = None            # ultimo colpo chiuso (per gli stacchi)
        self._n_grp = 0
        self._done = -1                  # ultima battuta finita
        self._raws = []                  # energie grezze delle battute suonate finite, ordinate
        self._first_onset = None
        self._stops = []                 # [(colpo, ripresa)] riconosciuti
        self._gaps = []
        self._hits = []                  # [(inizio, forza)] riconosciuti
        self._scores = {}                # battuta -> (punteggio, direzione) del cambio di sezione
        self._changes = {}               # battuta -> direzione, riconosciuti
        self._bass = {}                  # battuta -> passi del basso pianificato
        self._refv = 0.0                 # 90-esimo percentile delle energie grezze (la scala)
        self._meanv = PRIOR_MEAN         # stime aggiornate a ogni battuta finita
        self._predv = PRIOR_MEAN
        self._liftv = False
        self.cost = deque(maxlen=2000)   # secondi per fill_context (misura)

    # ── thread che suona: solo append e poche variabili ─────────────────────
    def note_on(self, t, note, vel, part='keys'):
        m = t / self.scale
        self._in.append((m, 1, note, vel, part))
        if part != 'keys':
            return
        if self._g_t is None or m - self._g_t > TOGETHER:
            self._g_t, self._g_n = m, 1
        else:
            self._g_n += 1
        if self._first is None:
            self._first = m
        self._k_sus.discard(note)
        self._k_on.add(note)
        self._quiet = None

    def note_off(self, t, note, part='keys'):
        m = t / self.scale
        self._in.append((m, 0, note, 0, part))
        if part != 'keys':
            return
        if note in self._k_on:
            self._k_on.discard(note)
            if self._k_ped:
                self._k_sus.add(note)
        if not self._k_on and not self._k_sus:
            self._quiet = m

    def pedal(self, t, down):
        m = t / self.scale
        self._in.append((m, 2, 0, 1 if down else 0, 'keys'))
        self._k_ped = bool(down)
        if not down:
            self._k_sus.clear()
            if not self._k_on:
                self._quiet = m

    def stop_poll(self, t):
        """Uno stacco suonato adesso: (colpo, silenzio da) in movimenti, una volta per stacco; se no None."""
        q = self._quiet
        if q is None or self._g_t is None or self._g_t == self._stop_g or self._g_n < 3:
            return None
        m = t / self.scale
        if m - q < STOP_WAIT or q - self._g_t > STOP_HOLD or self._g_t <= self._first + 1e-9:
            return None
        self._stop_g, self._stop_at = self._g_t, q
        return self._g_t, q

    def resumed(self, t):
        """Dopo l'ultimo stacco segnalato ho ripreso a suonare (la band rientra)."""
        return self._stop_g is not None and self._g_t is not None and self._g_t > self._stop_at

    # ── band-gen ──────────────────────────────────────────────────────────
    def bar_bass(self, bar, steps):
        """Il basso pianificato dalla band per `bar`: passi da sedicesimo nella battuta del batterista."""
        self._bass[bar] = tuple(sorted(steps))
        if len(self._bass) > HISTORY:
            for b in sorted(self._bass)[:len(self._bass) - HISTORY]:
                del self._bass[b]

    def _bar(self, b):
        st = self._bars.get(b)
        if st is None:
            st = self._bars[b] = _Bar()
        return st

    def _add_cover(self, s, e):
        """Il suono da s a e nelle battute non ancora finite."""
        L = self.bar_len
        b = max(int(s // L), self._done + 1)
        while b * L < e:
            lo, hi = max(s, b * L), min(e, (b + 1) * L)
            if hi > lo:
                self._bar(b).cover += (hi - lo) / L
            b += 1

    def _release(self, key, s, e):
        self._add_cover(s, e)
        self._sounding -= 1
        if self._sounding <= 0:
            self._sounding = 0
            self._quiet_from = e

    def _close_group(self):
        g = self._grp
        if g is None:
            return
        self._grp = None
        self._n_grp += 1
        self._last_grp = g
        if self._n_grp > 1:                         # il primo colpo del brano non e' un colpo d'insieme
            st = self._bars.get(int(g[0] // self.bar_len))
            if st is not None and not st.done:
                st.groups.append((g[0], g[1], g[2], len(g[3])))

    def _onset(self, m, note, vel, part):
        L = self.bar_len
        b = int(m // L)
        st = self._bar(b)
        st.vel += vel / 127.0
        st.count += 1
        st.pitch += note
        st.parts.add(part)
        if part == self.lead:
            st.last_lead = m if st.last_lead is None else max(st.last_lead, m)
            if m >= (b + 1) * L - 2:
                st.busy += 1
        if self._first_onset is None:
            self._first_onset = m
        # stacco o vuoto: tutto taceva e si riprende
        if self._sounding == 0 and self._quiet_from is not None:
            e0, gap = self._quiet_from, m - self._quiet_from
            g = self._last_grp if self._grp is None else None
            if gap >= 0.9 and g is not None:
                chord = g[1] >= 3 or len(g[3]) >= 2
                if e0 - g[0] <= STOP_HOLD and chord and g[0] > self._first_onset and gap <= STOP_MAX_GAP * L:
                    self._stops.append((round(g[0], 4), round(m, 4)))
                else:
                    self._gaps.append((round(e0, 4), round(m, 4)))
            self._quiet_from = None
        g = self._grp
        if g is not None and m - g[0] <= TOGETHER:
            g[1] += 1
            g[2] += vel
            g[3].add(part)
        else:
            self._close_group()
            self._grp = [m, 1, vel, {part}]

    def _finish(self, b):
        """La battuta b e' finita: suono ancora acceso, energia grezza, colpi d'insieme, cambio di sezione."""
        L = self.bar_len
        st = self._bar(b)
        lo, hi = b * L, (b + 1) * L
        for (part, _n), (s, _v) in list(self._held.items()) + [(k, (s, 0)) for k, s in self._sus]:
            a = max(s, lo)
            if hi > a:
                st.cover += (hi - a) / L
                st.parts.add(part)
        if self._grp is not None and int(self._grp[0] // L) == b and hi - self._grp[0] > TOGETHER:
            self._close_group()
        st.raw = st.vel + 0.5 * min(st.cover, 6.0)
        st.done = True
        self._done = b
        if st.raw > 0:
            bisect.insort(self._raws, st.raw)
            r = self._raws
            self._refv = r[int(0.9 * (len(r) - 1))]
        mean = 127 * st.vel / st.count if st.count else 127
        for t, n, vs, parts in st.groups:
            if n < 3 and parts < 2:
                continue
            v = vs / n
            if v >= max(96, mean + 14):
                self._hits.append((round(t, 4), round(min(1.0, v / 127.0), 2)))
        self._section_score(b - 1)
        # le stime che valgono fino alla prossima battuta finita: calcolate una volta qui, non a ogni richiesta
        self._meanv = self._calc_mean()
        self._predv = self._calc_predict()
        self._liftv = self._calc_lifted()
        for old in [k for k in self._bars if k < b - HISTORY]:
            del self._bars[old]
        cut = (b - HISTORY) * L
        for name in ('_hits', '_stops', '_gaps'):
            lst = getattr(self, name)
            if lst and lst[0][0] < cut:
                setattr(self, name, [x for x in lst if x[0] >= cut])

    def _advance(self, upto):
        """Finisce le battute che terminano entro `upto` (movimenti)."""
        L = self.bar_len
        while (self._done + 2) * L <= upto + 1e-9:
            self._finish(self._done + 1)

    def _drain(self, now):
        q = self._in
        while q and q[0][0] <= now + 1e-9:
            m, kind, note, vel, part = q.popleft()
            self._advance(m)
            key = (part, note)
            if kind == 1:
                if key in self._held:
                    s, _v = self._held.pop(key)
                    self._release(key, s, m)
                self._onset(m, note, vel, part)
                self._held[key] = (m, vel)
                self._sounding += 1
                self._quiet_from = None
            elif kind == 0:
                got = self._held.pop(key, None)
                if got is None:
                    continue
                if self._ped and part == 'keys':
                    self._sus.append((key, got[0]))
                else:
                    self._release(key, got[0], max(m, got[0] + 0.05))
            else:
                self._ped = bool(vel)
                if not vel:
                    for k, s in self._sus:
                        self._release(k, s, max(m, s + 0.05))
                    self._sus.clear()
        self._advance(now)

    # ── stime ─────────────────────────────────────────────────────────────
    def energy_of(self, b):
        """Energia 0-1 di una battuta finita (None se non e' finita o e' troppo vecchia)."""
        st = self._bars.get(b)
        if st is None or not st.done:
            return None
        ref = self._refv
        return min(1.0, st.raw / ref) if ref > 0 else 0.0

    def mean_energy(self):
        """Energia media delle battute suonate finora (con la scala di adesso)."""
        return self._meanv

    def _calc_mean(self):
        if len(self._raws) < MIN_BARS:
            return PRIOR_MEAN
        ref = self._refv
        return sum(min(1.0, x / ref) for x in self._raws) / len(self._raws)

    def _calc_predict(self):
        """Energia prevista per le battute non ancora finite: le ultime due finite (le suonate)."""
        vals = []
        b = self._done
        while b >= 0 and b > self._done - 6 and len(vals) < len(PRED_W):
            e = self.energy_of(b)
            if e is not None and e > 0.05:
                vals.append(e)
            b -= 1
        if not vals:
            return self._meanv
        w = PRED_W[:len(vals)]
        return sum(v * x for v, x in zip(vals, w)) / sum(w)

    def _weighted(self, bar, get, default):
        """Mediana pesata di get(battuta) sui riferimenti TAIL_W finiti."""
        got = []
        for back, w in TAIL_W:
            st = self._bars.get(bar - back)
            if st is not None and st.done and bar - back >= self._origin():
                got.append((get(bar - back, st), w))
        if not got:
            return default
        got.sort()
        half, acc = sum(w for _v, w in got) / 2.0, 0.0
        for v, w in got:
            acc += w
            if acc >= half - 1e-9:
                return v
        return got[-1][0]

    def tail_of(self, bar):
        L = self.bar_len

        def tail(b, st):
            return float(L) if st.last_lead is None else round((b + 1) * L - st.last_lead, 3)
        return self._weighted(bar, tail, float(L))

    def busy_of(self, bar):
        return self._weighted(bar, lambda b, st: st.busy, 0)

    def _origin(self):
        f = self._first_onset
        if f is None:
            return 0
        b = int(math.floor(f / self.bar_len + 1e-9))
        return b + 1 if f - b * self.bar_len > self.bar_len / 2 + 1e-9 else b

    def _repeat(self, events, bar, conf):
        """Gli eventi [(t, ...)] previsti in `bar` perche' c'erano 4/8/16 battute prima nella stessa posizione:
        [(t previsto, evento del riferimento piu' vicino, confidenza)]; la confidenza somma REP_W dei riferimenti."""
        L = self.bar_len
        lo = bar * L
        cands = []                                   # [offset, {indietro}, evento del piu' vicino]
        for back in sorted(REP_W):
            a = lo - back * L
            for ev in events:
                if a <= ev[0] < a + L:
                    off = ev[0] - a
                    c = next((c for c in cands if abs(c[0] - off) <= REP_TOL), None)
                    if c is None:
                        cands.append([off, {back}, ev])
                    else:
                        c[1].add(back)
        out = []
        for off, backs, ev in sorted(cands, key=lambda c: c[0]):
            w = round(sum(REP_W[k] for k in backs), 2)
            if w >= conf - 1e-9:
                out.append((lo + off, ev, w))
        return out

    def predicted_hits(self, bar):
        return [(round(t, 4), ev[1], c) for t, ev, c in self._repeat(self._hits, bar, HIT_CONF)]

    def predicted_stops(self, bar):
        return [(round(t, 4), round(t + ev[1] - ev[0], 4), c) for t, ev, c in self._repeat(self._stops, bar,
                                                                                            STOP_CONF)]

    def _window(self, lo, hi):
        bars = [self._bars.get(b) for b in range(lo, hi)]
        if any(st is None or not st.done for st in bars):
            return None
        es = [self.energy_of(b) for b in range(lo, hi)]
        if any(e <= 0.05 for e in es):
            return None
        notes = sum(st.count for st in bars)
        parts = set().union(*(st.parts for st in bars))
        pitch = sum(st.pitch for st in bars) / notes if notes else 0.0
        return sum(es) / len(es), notes / len(bars), parts, pitch

    def _section_score(self, c):
        """Il cambio alla battuta c (finite c e c+1), come drum_follow._sections ma solo col passato."""
        origin = self._origin()
        if c < origin + 2:
            return
        before, after = self._window(c - 2, c), self._window(c, c + 2)
        if before is None or after is None:
            return
        d_energy = after[0] - before[0]
        d_dens = abs(math.log((after[1] + 1) / (before[1] + 1)))
        union = before[2] | after[2]
        d_parts = len(before[2] ^ after[2]) / len(union) if union else 0.0
        d_pitch = min(1.0, abs(after[3] - before[3]) / 12.0)
        score = 1.5 * abs(d_energy) + 0.5 * d_dens + d_parts + 0.5 * d_pitch
        if (c - origin) % 4 == 0:
            score += 0.1
        dirn = 1 if d_energy > 0.08 else (-1 if d_energy < -0.08 else 0)
        self._scores[c] = (score, dirn)
        if score < CHANGE_MIN:
            return
        near = [k for k in self._changes if abs(k - c) < 4]
        if near and all(self._scores.get(k, (0,))[0] >= score for k in near):
            return
        for k in near:
            del self._changes[k]
        self._changes[c] = dirn
        for k in [k for k in self._changes if k < c - HISTORY]:
            del self._changes[k]
        for k in [k for k in self._scores if k < c - HISTORY]:
            del self._scores[k]

    def shift(self):
        """Quanto la musica di adesso (energia prevista) sta sopra (+) o sotto (-) la media della sessione: per le
        sezioni automatiche al posto di band_player._live_shift, nella stessa scala del batterista."""
        return self._predv - self._meanv

    def section_lifted(self):
        """La sezione in corso (dall'ultimo cambio riconosciuto) e' piu' piena della media."""
        return self._liftv

    def _calc_lifted(self):
        if not self._changes:
            return False
        start = max(self._changes)
        es = [e for e in (self.energy_of(b) for b in range(start, self._done + 1)) if e is not None and e > 0]
        return bool(es) and sum(es) / len(es) >= self._meanv + LIFT

    def predicted_changes(self, bar):
        """{battuta: direzione} per bar+1 e bar+2: cambi riconosciuti 8 e 16 battute prima nella stessa posizione."""
        out = {}
        for k in (bar + 1, bar + 2):
            w = sum(REP_W[back] for back in (8, 16) if k - back in self._changes) / (REP_W[8] + REP_W[16])
            if w >= CHANGE_CONF - 1e-9:
                out[k] = self._changes[k - 8]
        return out

    # ── il contesto ───────────────────────────────────────────────────────
    def fill_context(self, ctx, bar, now=None):
        """Riempie `ctx` (drum_follow.SongContext) per la battuta `bar`, con le note arrivate prima di `now`
        (quarti; predefinito l'inizio di bar-1). I cambi di sezione gia' messi dalla band restano (setdefault)."""
        t0 = time.perf_counter()
        L = self.bar_len
        m_now = (bar - 1) * L if now is None else now / self.scale
        self._drain(m_now)
        ref = self._refv
        done = self._done
        pred = self._predv
        bars = self._bars

        def bar_energy(b):
            if b <= done:
                st = bars.get(b)
                if st is not None and st.done:
                    return min(1.0, st.raw / ref) if ref > 0 else 0.0
            return pred
        ctx.bar_energy = bar_energy
        ctx.mean_energy = self.mean_energy()
        if ctx.first_onset is None or self._first_onset is not None:
            ctx.first_onset = 0.0 if self._first_onset is None else round(self._first_onset, 4)
        tail, busy = self.tail_of(bar), self.busy_of(bar)
        ctx.bar_tail = lambda b: tail if b == bar else self.tail_of(b)     # noqa: E731
        ctx.bar_busy = lambda b: busy if b == bar else self.busy_of(b)     # noqa: E731
        steps = self._bass.get(bar, self._bass.get(bar - 1, ()))
        ctx.has_bass = bool(self._bass)
        ctx.bar_bass = lambda b: steps if b == bar else self._bass.get(b, ())   # noqa: E731
        ctx.hits = [(t, f) for t, f, _c in self.predicted_hits(bar)]
        ctx.stops = [(t, r) for t, r, _c in self.predicted_stops(bar)]
        for k, d in self.predicted_changes(bar).items():
            ctx.changes.setdefault(k, d)
        if self.section_lifted():
            ctx.lifted = set(ctx.lifted) | {bar - 1, bar, bar + 1}
        self.cost.append(time.perf_counter() - t0)
        return ctx
