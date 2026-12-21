"""Cosa ascolta il batterista: dalle note delle altre tracce, per ogni battuta,
quanta musica c'e', dove respira la melodia, dove il basso attacca, dove la
band fa uno stacco o un colpo, dove comincia e dove finisce il brano.

Funzione pura (solo libreria standard). Le note arrivano gia' accoppiate:
{canale: [(nota, velocity, inizio, fine)]} in movimenti.
"""

import bisect
import math

_TOGETHER = 0.06        # attacchi piu' vicini di cosi' sono un colpo solo
BASS_PITCH = 55         # sotto questa altezza media una traccia fa da basso


class SongContext:
    """Le caratteristiche del brano, per battuta (`bar_len` movimenti)."""

    def __init__(self, bar_len):
        self.bar_len = bar_len
        self.energy = []          # 0-1 per battuta, rispetto al brano
        self.tail = []            # movimenti di silenzio della melodia a fine battuta
        self.busy = []            # attacchi della melodia negli ultimi 2 movimenti
        self.bass = []            # passi da sedicesimo degli attacchi del basso, o ()
        self.mean_energy = 0.0
        self.first_onset = None
        self.last_onset = None    # inizio dell'ultimo colpo del brano
        self.final_release = None  # quando smette di suonare l'ultimo accordo
        self.final_size = 0       # quante note nell'ultimo colpo
        self.final_hits = []      # gli attacchi forti degli ultimi 2 movimenti
        self.final_held = True    # l'ultimo accordo e' tenuto davvero (non e' solo la coda di un suono che si spegne)
        self.final_over = False   # sopra l'ultimo accordo tenuto suona ancora qualcosa (la melodia che chiude)
        self.stops = []           # [(colpo, ripresa)]: stacchi (colpo d'insieme, poi silenzio)
        self.gaps = []            # [(da, ripresa)]: vuoti senza colpo d'insieme (la musica smette e riprende)
        self.hits = []            # [(inizio, forza 0-1)]: colpi d'insieme
        self.has_bass = False
        self.changes = {}         # {battuta: +1 sale, -1 scende, 0 cambia carattere}: inizio di una sezione nuova
        self.lifted = set()       # battute delle sezioni piu' piene della media (i "ritornelli")

    # Per battute fuori dal brano: silenzio.
    def bar_energy(self, bar):
        return self.energy[bar] if 0 <= bar < len(self.energy) else 0.0

    def bar_tail(self, bar):
        return self.tail[bar] if 0 <= bar < len(self.tail) else float(self.bar_len)

    def bar_busy(self, bar):
        return self.busy[bar] if 0 <= bar < len(self.busy) else 0

    def bar_bass(self, bar):
        return self.bass[bar] if 0 <= bar < len(self.bass) else ()

    def music_bar(self):
        """La battuta dove la musica comincia davvero (dopo un'eventuale levare)."""
        if self.first_onset is None:
            return 0
        bar = int(math.floor(self.first_onset / self.bar_len + 1e-9))
        if self.first_onset - bar * self.bar_len > self.bar_len / 2 + 1e-9:
            bar += 1                              # attacco in levare: la battuta e' la dopo
        return bar

    def signature(self, lo, hi):
        """Cio' che conta per una clip in [lo, hi): se non cambia, le note non cambiano."""
        b0 = int(math.floor(lo / self.bar_len)) - 2
        b1 = int(math.ceil(hi / self.bar_len)) + 2
        bars = tuple((round(self.bar_energy(b) * 10), round(self.bar_tail(b) * 4),
                      min(4, self.bar_busy(b)), self.bar_bass(b)) for b in range(b0, b1))
        near = lambda t: lo - 2 * self.bar_len <= t < hi + self.bar_len  # noqa: E731
        return (bars, round(self.mean_energy * 10), self.first_onset, self.last_onset,
                self.final_release, self.final_size, tuple(self.final_hits), self.final_held, self.final_over,
                tuple(s for s in self.stops if near(s[0]) or near(s[1])),
                tuple(g for g in self.gaps if near(g[0]) or near(g[1])),
                tuple(h for h in self.hits if near(h[0])), self.has_bass,
                tuple(sorted((b, d) for b, d in self.changes.items() if b0 <= b < b1 + 2)),
                tuple(b for b in range(b0, b1) if b in self.lifted))


def _groups(notes):
    """Attacchi raggruppati: [(inizio, [note])] con note = (inizio, fine, nota, vel, canale)."""
    out = []
    for n in notes:
        if out and n[0] - out[-1][0] <= _TOGETHER:
            out[-1][1].append(n)
        else:
            out.append((n[0], [n]))
    return out


def _mean_pitch(notes):
    return sum(n[0] for n in notes) / len(notes) if notes else 0.0


def sustained(notes, pedal, ring=None):
    """Le note (nota, vel, inizio, fine) come suonano: una nota lasciata mentre il
    pedale del sustain e' giu' suona fino a quando il pedale si alza; con `ring`
    (altezza -> movimenti in cui il suono cala troppo, inf se tiene) un suono che si
    spegne da solo (pianoforte, chitarra) non dura piu' di cosi', dita o pedale che
    sia. `pedal` = [(giu', su)] ordinati."""
    if not pedal and ring is None:
        return notes
    downs = [d for d, _u in pedal or ()]
    out = []
    for n, v, s, e in notes:
        i = bisect.bisect_right(downs, e) - 1
        if i >= 0 and pedal[i][0] <= e < pedal[i][1]:
            e = pedal[i][1]
        if ring is not None:
            r = ring(n)
            if r is not None and not math.isinf(r):
                e = max(s + 0.05, min(e, s + r))
        out.append((n, v, s, e))
    return out


def build(channel_notes, bar_len, guide=None, pedal=None, ring=None):
    """SongContext dalle note dei canali; `guide` = un canale solo da seguire
    (None = tutti); `pedal` = {canale: [(giu', su)]} del sustain; `ring` =
    {canale: altezza -> movimenti di tenuta del suono (inf = tiene)}, per i
    canali di cui si conosce il suono. None se non c'e' musica."""
    chans = [guide] if guide is not None else sorted(channel_notes)
    chans = [ch for ch in chans if channel_notes.get(ch)]
    if not chans:
        return None
    ring = ring or {}
    keys = channel_notes
    if pedal or ring:
        channel_notes = {ch: sustained(channel_notes[ch], (pedal or {}).get(ch), ring.get(ch)) for ch in chans}
    notes = sorted((s, max(e, s + 0.05), p, v, ch) for ch in chans for p, v, s, e in channel_notes[ch])
    ctx = SongContext(bar_len)
    end = max(n[1] for n in notes)
    n_bars = int(math.ceil(end / bar_len)) + 1

    # Melodia: la traccia piu' acuta. Basso: la piu' grave, se e' grave davvero.
    pitch = {ch: _mean_pitch(channel_notes[ch]) for ch in chans}
    lead = max(chans, key=lambda ch: (pitch[ch], -ch))
    bass = min(chans, key=lambda ch: (pitch[ch], ch))
    if pitch[bass] >= BASS_PITCH or (bass == lead and guide is None and len(chans) > 1):
        bass = None
    ctx.has_bass = bass is not None

    vel_sum = [0.0] * n_bars
    vel_count = [0] * n_bars
    cover = [0.0] * n_bars
    last_lead = [None] * n_bars
    busy = [0] * n_bars
    bass_steps = [set() for _ in range(n_bars)]
    for s, e, p, v, ch in notes:
        bar = int(s // bar_len)
        vel_sum[bar] += v / 127.0
        vel_count[bar] += 1
        b = bar
        while b < n_bars and b * bar_len < e:                 # quanto suona in ogni battuta
            lo, hi = max(s, b * bar_len), min(e, (b + 1) * bar_len)
            cover[b] += max(0.0, hi - lo) / bar_len
            b += 1
        if ch == lead:
            last_lead[bar] = s if last_lead[bar] is None else max(last_lead[bar], s)
            if s >= (bar + 1) * bar_len - 2:
                busy[bar] += 1
        if ch == bass:
            step = int(round((s - bar * bar_len) * 4))
            if step < bar_len * 4:
                bass_steps[bar].add(step)

    chans_in = [set() for _ in range(n_bars)]
    pitch_sum = [0.0] * n_bars
    for s, e, p, v, ch in notes:
        bar = int(s // bar_len)
        pitch_sum[bar] += p
        b = bar
        while b < n_bars and b * bar_len < e:
            chans_in[b].add(ch)
            b += 1

    raw = [vel_sum[b] + 0.5 * min(cover[b], 6.0) for b in range(n_bars)]
    playing = sorted(x for x in raw if x > 0)
    ref = playing[int(0.9 * (len(playing) - 1))] if playing else 1.0
    ctx.energy = [min(1.0, x / ref) if ref > 0 else 0.0 for x in raw]
    active = [x for x in ctx.energy if x > 0]
    ctx.mean_energy = sum(active) / len(active) if active else 0.0
    ctx.tail = [float(bar_len) if last is None else round((b + 1) * bar_len - last, 3)
                for b, last in enumerate(last_lead)]
    ctx.busy = busy
    ctx.bass = [tuple(sorted(x)) for x in bass_steps]

    groups = _groups(notes)
    ctx.first_onset = round(groups[0][0], 4)
    _sections(ctx, n_bars, vel_count, chans_in, pitch_sum)
    # Il colpo finale: l'ultimo attacco, ma non una nota sola suonata sopra l'ultimo accordo ancora
    # tenuto (una melodia che chiude sull'accordo): li' il finale e' l'accordo, non la nota di coda.
    def key_end(n):
        ch, p, s = n[4], n[2], n[0]
        return max((e for p2, _v, s2, e in keys[ch] if p2 == p and abs(s2 - s) <= 1e-6), default=n[1])
    final_i = len(groups) - 1
    if len(groups[final_i][1]) == 1:
        chord_i = next((i for i in range(final_i - 1, -1, -1) if len(groups[i][1]) >= 2), None)
        if chord_i is not None:
            held_to = max(key_end(n) for n in groups[chord_i][1])
            tail = groups[chord_i + 1:]
            if all(len(g) == 1 for _t, g in tail) and groups[final_i][0] < held_to - _TOGETHER:
                final_i = chord_i
    final_t, final = groups[final_i]
    ctx.final_over = final_i < len(groups) - 1
    ctx.last_onset = round(final_t, 4)
    ctx.final_size = len(final)
    # L'ultimo accordo: quanto suona e se e' tenuto davvero. Un suono che si spegne da
    # solo (pianoforte) da' solo una coda; di uno sconosciuto (synth esterno) contano
    # le dita: il pedale da solo e' una coda.
    key_ends = {}
    for ch in {n[4] for n in final}:
        for p, _v, s, e in keys[ch]:
            if abs(s - final_t) <= 4 * _TOGETHER:
                key_ends[(ch, p, round(s, 6))] = e
    release, held = [], False
    for s, e, p, _v, ch in final:
        r = ring[ch](p) if ch in ring else None
        if r is None:                                   # suono sconosciuto: contano le dita
            key_end = max(s + 0.05, key_ends.get((ch, p, round(s, 6)), e))
            release.append(key_end)
            held = held or key_end - s >= 2
        else:
            release.append(e)
            held = held or math.isinf(r)
    ctx.final_release = round(max(release), 4)
    ctx.final_held = held

    merged = []                       # dove suona qualcosa: intervalli senza buchi
    for s, e, *_rest in notes:
        if merged and s <= merged[-1][1] + 0.02:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])

    # Colpi finali: almeno tre attacchi staccati (con silenzio in mezzo) negli
    # ultimi 2 movimenti, l'ultimo compreso. Una band che suona fino in fondo no.
    stabs = [m for m in merged if final_t - 2.0 - 1e-6 <= m[0] <= final_t + 1e-6]
    if len(stabs) >= 3 and all(e - s <= 1.0 for s, e in stabs[:-1]):
        ctx.final_hits = [round(s, 4) for s, _e in stabs]

    # Stacchi: la band attacca insieme, poi silenzio per almeno un movimento.
    # Vuoti: la musica smette (anche una nota tenuta, finche' suona, e' musica)
    # e riprende; il batterista non si ferma di colpo (drummer.py).
    starts = [t for t, _g in groups]
    by_start = dict(groups)
    for (s0, e0), (s1, _e1) in zip(merged, merged[1:]):
        gap = s1 - e0
        if gap < 0.9:
            continue
        i = bisect.bisect_right(starts, e0) - 1
        if i < 0:
            continue
        t = starts[i]
        group = by_start[t]
        chord = len(group) >= 3 or len({n[4] for n in group}) >= 2
        if e0 - t <= 1.6 and chord and t > ctx.first_onset and gap <= 2 * bar_len:
            ctx.stops.append((round(t, 4), round(s1, 4)))
        else:
            ctx.gaps.append((round(e0, 4), round(s1, 4)))

    # Colpi d'insieme: tanti strumenti insieme, piu' forte del resto della battuta.
    stop_times = {s[0] for s in ctx.stops}
    for t, group in groups[1:-1]:
        chans_in = {n[4] for n in group}
        if len(group) < 3 and len(chans_in) < 2:
            continue
        vel = sum(n[3] for n in group) / len(group)
        bar = int(t // bar_len)
        mean = 127 * vel_sum[bar] / vel_count[bar] if vel_count[bar] else 127
        if vel >= max(96, mean + 14) and round(t, 4) not in stop_times:
            ctx.hits.append((round(t, 4), round(min(1.0, vel / 127.0), 2)))
    return ctx


def _sections(ctx, n_bars, count, chans_in, pitch_sum):
    """Cambi di sezione: dove le 2 battute dopo sono diverse dalle 2 prima per
    energia, quantita' di note, strumenti che suonano e registro. Si tengono i
    punti piu' netti (a distanza di almeno 4 battute), preferendo l'inizio delle
    frasi da 4. Ogni sezione piu' piena della media e' "sollevata"."""
    origin = ctx.music_bar()
    E = ctx.energy

    def window(lo, hi):
        bars = [b for b in range(lo, hi) if 0 <= b < n_bars]
        if not bars or any(E[b] <= 0.05 for b in bars):
            return None
        notes = sum(count[b] for b in bars)
        chans = set().union(*(chans_in[b] for b in bars))
        pitch = sum(pitch_sum[b] for b in bars) / notes if notes else 0.0
        return sum(E[b] for b in bars) / len(bars), notes / len(bars), chans, pitch

    scores = {}
    for b in range(origin + 2, n_bars - 1):
        before, after = window(b - 2, b), window(b, b + 2)
        if before is None or after is None:
            continue
        d_energy = after[0] - before[0]
        d_dens = abs(math.log((after[1] + 1) / (before[1] + 1)))
        union = before[2] | after[2]
        d_chans = len(before[2] ^ after[2]) / len(union) if union else 0.0
        d_pitch = min(1.0, abs(after[3] - before[3]) / 12.0)
        score = 1.5 * abs(d_energy) + 0.5 * d_dens + d_chans + 0.5 * d_pitch
        if (b - origin) % 4 == 0:
            score += 0.1
        scores[b] = (score, 1 if d_energy > 0.08 else (-1 if d_energy < -0.08 else 0))
    for b in sorted(scores, key=lambda x: (-scores[x][0], x)):
        if scores[b][0] < 0.45:
            break
        if all(abs(b - c) >= 4 for c in ctx.changes):
            ctx.changes[b] = scores[b][1]

    # Sezioni piu' piene della media: ritornelli e simili.
    bounds = [origin] + sorted(ctx.changes) + [n_bars]
    if len(bounds) > 2:
        for lo, hi in zip(bounds, bounds[1:]):
            active = [E[b] for b in range(lo, hi) if E[b] > 0]
            if active and sum(active) / len(active) >= ctx.mean_energy + 0.1:
                ctx.lifted.update(range(lo, hi))
