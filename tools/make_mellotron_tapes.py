#!/usr/bin/env python3
"""Converte un SoundFont di Mellotron nei nastri di mellotrond (il motore Mellotron di MatSynth).

    python3 tools/make_mellotron_tapes.py --sf2 Mellotron.sf2 [--out cartella] [--only id,...] [--no-tune]

Scrive <out>/<id>/{tape.raw,tape.idx} per i dieci nastri di TAPES (id e ordine = valore dei CC tape_a/b/c). I campioni
non vanno mai nel repo: la cartella tapes/ e' in .gitignore.

tape.raw: 16 bit con segno, little endian, mono, senza intestazione. I tasti sono in fila, ciascuno preceduto e
seguito da PAD campioni muti (l'interpolatore legge qualche campione oltre i bordi).
tape.idx: testo, una riga per voce:
    mellotron-tape 1                versione del formato
    id mk2_violins
    name 3 Violins MkII
    rate 22050
    samples 5900000                 lunghezza di tape.raw in campioni
    notes 35
    note MIDI OFFSET LUNGH CENT GUADAGNO LOOP_DA LOOP_A XFADE CORR      (una per tasto, in ordine)
OFFSET e LUNGH in campioni; CENT = correzione da sommare perche' il tasto suoni giusto; GUADAGNO moltiplica il
campione a fondo scala 1; LOOP_* sono relativi al tasto: arrivati a LOOP_A si torna a LOOP_DA. Negli ultimi XFADE
campioni prima di LOOP_A il motore dissolve verso [LOOP_DA-XFADE, LOOP_DA). CORR = somiglianza delle due parti (-1..1):
serve al motore per tenere costante il livello durante la dissolvenza.

Scelte:
- accordatura: quella del font (root, coarse/fine tune, pitchCorrection) piu' una correzione misurata: si toglie lo
  scarto mediano del nastro (velocita' della macchina di chi l'ha copiato) e solo l'eccesso oltre KEEP_CENTS dei tasti
  stonati. Le piccole differenze fra tasto e tasto restano: sono il carattere dello strumento;
- livello: i dieci nastri hanno la stessa loudness mediana (pesatura K); fra tasto e tasto si toglie solo l'eccesso
  oltre KEEP_DB rispetto ai tasti vicini;
- silenzio iniziale: tolto solo oltre SILENCE_MS;
- loop: il font non ne ha. Correlazione normalizzata fra la fine e ogni inizio possibile, meno le differenze di livello
  e di timbro ai due capi e il calo rispetto al corpo della nota, piu' un premio alla lunghezza;
- vibrato: dove la copia del nastro lo ha piu' debole dell'originale (VIBRATO) si allarga quello gia' inciso, rileggendo
  il campione a velocita' appena variabile: tempi e irregolarita' restano quelli dell'esecutore.
Richiede numpy; gira sul PC, non sul Pi.
"""

import argparse
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import make_avl_kits as K  # noqa: E402

FORMAT = 'mellotron-tape 1'
# (id, nome, preset del font): l'ordine e' quello del contratto (valore del CC)
TAPES = (
    ('mk2_violins',   '3 Violins MkII',  8),
    ('m400_strings',  'Strings M400',    6),
    ('mk2_flute',     'Flute MkII',      10),
    ('m400_choir',    'Choir M400',      5),
    ('m400_cello',    'Cello M400',      4),
    ('mk2_brass',     'Brass MkII',      9),
    ('gc3_brass',     'GC3 Brass',       0),
    ('m400_woodwind', 'Woodwind M400',   7),
    ('m300a_violins', 'Violins M300 A',  2),
    ('m300b_violin',  'Violin M300 B',   3),
)
KEYS = range(43, 78)
PAD = 64
TARGET_DB = -20.0          # loudness mediana di ogni nastro (dBFS, pesatura K)
KEEP_DB = 3.0              # differenza fra tasti vicini lasciata com'e'
KEEP_CENTS = 20.0          # stonatura del singolo tasto lasciata com'e'
SILENCE_DB, SILENCE_MS = -50.0, 5.0
XFADE_S = 0.30
VIBRATO = {'mk2_flute': 2.0}         # ampiezza rispetto al font: misurata il 2026-12-23 contro la demo Nord dello stesso nastro
VIB_HZ, VIB_MAX_CENTS = (3.5, 8.0), 25.0
LOOP_MIN_S, LOOP_MAX_S, LOOP_FROM_S = 2.0, 5.0, 0.8
G_COARSE, G_FINE, G_SCALE = 51, 52, 56
DEFAULT_OUT = os.path.join(HERE, '..', 'home', 'matteo', 'mellotron', 'tapes')


class TapeError(Exception):
    pass


# ── Lettura del font ─────────────────────────────────────────────────────────
def find_zone(font, program, key):
    """(campione mono float, rate, cent del font, dB del font) per un tasto. Preset e strumento si sommano, come vuole
    SF2; le zone locali prevalgono su quelle globali."""
    _h, pzones = font.preset(0, program)
    pglob, plocal = K.split_global(pzones, K.G_INSTRUMENT)
    for pz in plocal:
        if not pz.has_key(key):
            continue
        pg = {**(pglob.gens if pglob else {}), **pz.gens}
        iglob, ilocal = K.split_global(font.instruments[pz.gens[K.G_INSTRUMENT]][1], K.G_SAMPLE_ID)
        for iz in ilocal:
            if not (iz.has_key(key) and iz.has_vel(100)):
                continue
            g = {**(iglob.gens if iglob else {}), **iz.gens}
            sid = g[K.G_SAMPLE_ID]
            _n, _s, _e, _ls, _le, rate, pitch, corr, _l, _t = font.samples[sid]
            root = g.get(K.G_ROOT_KEY, -1)
            if not 0 <= root <= 127:
                root = pitch if pitch <= 127 else 60
            cents = ((key - root) * (g.get(G_SCALE, 100) + pg.get(G_SCALE, 0)) + corr
                     + 100 * (g.get(G_COARSE, 0) + pg.get(G_COARSE, 0)) + g.get(G_FINE, 0) + pg.get(G_FINE, 0))
            att = -0.04 * (g.get(K.G_ATTENUATION, 0) + pg.get(K.G_ATTENUATION, 0))    # cB x 0,4 come FluidSynth
            pcm = np.frombuffer(font.sample_data(sid), dtype='<i2')
            return pcm, rate, float(cents), att
    raise TapeError(f'preset {program}: nessuna zona per il tasto {key}')


# ── Misure ───────────────────────────────────────────────────────────────────
def lead_silence(x, rate):
    """Campioni di silenzio iniziale da togliere: 0 se sono pochi ms (l'attacco lento non e' silenzio)."""
    n = max(8, rate // 1000)
    m = len(x) // n
    if m < 2:
        return 0
    rms = np.sqrt((x[:m * n].reshape(m, n) ** 2).mean(axis=1))
    loud = np.nonzero(rms > np.median(rms) * 10 ** (SILENCE_DB / 20))[0]
    at = int(loud[0]) * n if len(loud) else 0
    return at - n if at > SILENCE_MS * rate / 1000 else 0


def k_loudness(x, rate):
    """Livello in dB con la pesatura K (BS.1770: scaffale +4 dB sugli alti e passa alto a 38 Hz), applicata in frequenza."""
    f = np.fft.rfftfreq(len(x), 1.0 / rate)
    p = np.abs(np.fft.rfft(x)) ** 2
    s = 1j * f / 1681.97
    vh, vb, q = 10 ** (3.99984 / 20), 10 ** (3.99984 / 20 * 0.49967), 0.70718
    shelf = np.abs((vh * s * s + vb / q * s + 1) / (s * s + s / q + 1)) ** 2
    r = f / 38.135
    hp = r ** 4 / ((1 - r * r) ** 2 + (r / 0.50033) ** 2)
    e = 2 * float((p * shelf * hp).sum()) / len(x) ** 2
    return 10 * math.log10(e + 1e-20)


def measure_cents(x, rate, key):
    """Scarto dell'intonazione vera dal tasto, in cent (entro +-120): pettine di armoniche sullo spettro medio."""
    seg = x[int(0.8 * rate):int(6.0 * rate)]
    if len(seg) < rate // 2:
        seg = x
    n = 1 << 18
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), n))
    f0 = 440.0 * 2 ** ((key - 69) / 12)
    c = np.arange(-130.0, 131.0)
    score = np.zeros(len(c))
    for h in range(1, 9):
        fr = f0 * h * 2 ** (c / 1200)
        if fr[-1] > 0.42 * rate:
            break
        y = np.interp(fr * n / rate, np.arange(len(spec)), spec)
        y = np.convolve(np.pad(y, 7, 'edge'), np.ones(15) / 15, 'valid')      # sezioni d'archi: picco largo
        score += y / (y.max() + 1e-12) * math.sqrt(float((y ** 2).sum()))
    inner = slice(10, -10)
    return float(c[inner][int(np.argmax(score[inner]))])


def vibrato_curve(x, rate, key):
    """Vibrato inciso, in cent campione per campione: frequenza istantanea dell'armonica piu' forte, banda VIB_HZ."""
    n = len(x)
    size = 1 << int(math.ceil(math.log2(n + rate)))          # coda muta: la FFT non deve richiudersi sulla nota
    spec = np.fft.rfft(x, size)
    f = np.arange(len(spec)) * rate / size
    power, f0 = np.abs(spec) ** 2, 440.0 * 2 ** ((key - 69) / 12)
    near = [(f > f0 * h * 0.96) & (f < f0 * h * 1.04) for h in (1, 2, 3, 4)]
    band = near[int(np.argmax([power[b].sum() for b in near]))]
    mid = float((f[band] * power[band]).sum() / power[band].sum())
    width = max(18.0, 0.02 * mid)                             # deve contenere le bande laterali del vibrato
    full = np.zeros(size, complex)
    full[:len(spec)] = 2 * spec * np.exp(-0.5 * ((f - mid) / width) ** 4)
    z = np.fft.ifft(full)[:n]
    step = np.angle(z[1:] * np.conj(z[:-1])) * rate / (2 * math.pi)
    amp = np.abs(z[1:])
    ok = amp > 0.1 * np.median(amp)                           # dove l'armonica sparisce la fase non vuol dire niente
    cents = np.where(ok, 1200 * np.log2(np.maximum(step, 1.0) / mid), 0.0)
    cents = np.clip(np.append(cents[:1], cents), -100, 100)
    cents -= np.median(cents)
    pad = min(rate // 2, n - 1)
    y = np.pad(cents, pad, 'reflect')
    q = np.fft.rfftfreq(len(y), 1.0 / rate)
    lo, hi = VIB_HZ
    gate = np.clip((q - lo + 0.5) / 0.5, 0, 1) * np.clip((hi + 1.0 - q) / 1.0, 0, 1)
    vib = np.fft.irfft(np.fft.rfft(y) * gate, len(y))[pad:pad + n]
    edge = min(int(0.12 * rate), n // 4)                      # attacco e coda restano com'erano
    ramp = np.ones(n)
    ramp[:edge] = np.linspace(0, 1, edge)
    ramp[n - edge:] = np.linspace(1, 0, edge)
    return np.clip(vib, -VIB_MAX_CENTS, VIB_MAX_CENTS) * ramp


def widen_vibrato(x, rate, key, amount):
    """Il campione col vibrato inciso largo `amount` volte (1 = uguale); stessa lunghezza."""
    n = len(x)
    speed = 2.0 ** ((amount - 1.0) * vibrato_curve(x, rate, key) / 1200.0)
    pos = np.concatenate(([0.0], np.cumsum(speed)[:-1]))
    pos = np.clip(pos, 0, n - 1)
    base = np.floor(pos).astype(int)
    frac = pos - base
    half = 16
    src = np.pad(x, half)
    out, win = np.zeros(n), np.i0(8.0)
    for k in range(-half + 1, half + 1):                      # sinc di 32 punti con finestra di Kaiser
        d = frac - k
        out += src[base + k + half] * np.sinc(d) * np.i0(8.0 * np.sqrt(np.maximum(0, 1 - (d / half) ** 2))) / win
    return out


def _bands(x, rate):
    p = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1.0 / rate)
    edges = [60, 200, 400, 800, 1600, 3200, 6400, rate / 2]
    b = np.array([p[(f >= a) & (f < z)].sum() for a, z in zip(edges, edges[1:])]) + 1e-12
    return 10 * np.log10(b), b / b.sum()


def find_loop(x, rate):
    """(da, a, xfade, corr) del loop migliore, in campioni."""
    n = len(x)
    xf = min(int(XFADE_S * rate), n // 12)
    lo_len, hi_len = min(int(LOOP_MIN_S * rate), n // 3), int(LOOP_MAX_S * rate)
    first = min(int(LOOP_FROM_S * rate), n // 8) + xf
    win = max(1, int(0.4 * rate))
    cum = np.concatenate(([0.0], np.cumsum(x ** 2)))

    def level(at, w=win):                                    # dB della finestra che finisce in `at`
        a = max(0, at - w)
        return 10 * math.log10((cum[at] - cum[a]) / max(1, at - a) + 1e-14)

    med = np.median([level(t) for t in range(first, n, win // 2)])
    body = level(min(n, int(3.5 * rate)), min(n, int(3.0 * rate)))     # livello della nota fra 0,5 e 3,5 s
    guard = max(PAD, int(0.12 * rate))
    ends = [t for t in range(first + lo_len, n - guard, max(1, int(0.12 * rate))) if level(t) > med - 3.5]
    if not ends:
        ends = [n - guard]
    best = None
    for e in ends:
        s_hi = e - lo_len
        s_lo = max(first, e - hi_len)
        if s_hi <= s_lo:
            continue
        tail = x[e - xf:e]
        et = math.sqrt(float((tail ** 2).sum()) + 1e-12)
        zone = x[s_lo - xf:s_hi]                             # inizi possibili: s in [s_lo, s_hi]
        size = 1 << int(math.ceil(math.log2(len(zone) + xf)))
        cc = np.fft.irfft(np.fft.rfft(zone, size) * np.conj(np.fft.rfft(tail, size)), size)[:s_hi - s_lo + 1]
        ez = np.sqrt(cum[s_lo:s_hi + 1] - cum[s_lo - xf:s_hi - xf + 1] + 1e-12)
        corr = cc / (ez * et)
        dlev = np.abs(20 * np.log10(ez / et))
        size_n = e - np.arange(s_lo, s_hi + 1)
        mean = 10 * np.log10((cum[e] - cum[s_lo:s_hi + 1]) / size_n + 1e-14)
        weak = np.maximum(0.0, body - mean)                  # nastri che calano: il loop non deve cadere nella coda
        score = corr - 0.05 * dlev + 0.04 * size_n / rate - 0.06 * weak
        be, we = _bands(x[max(0, e - win):e + min(guard, win) // 2], rate)
        for _try in range(6):                                # i sei massimi piu' alti e distanti, pesati col timbro
            i = int(np.argmax(score))
            if not np.isfinite(score[i]):
                break
            s = s_lo + i
            bs, ws = _bands(x[max(0, s - win):s + min(guard, win) // 2], rate)
            dt = float((np.abs(bs - be) * (we + ws) / 2).sum())
            total = float(score[i]) - 0.04 * dt
            if best is None or total > best[0]:
                best = (total, s, e, float(corr[i]))
            score[max(0, i - rate // 20):i + rate // 20] = -np.inf
    if best is None:
        raise TapeError('campione troppo corto per un loop')
    return best[1], best[2], xf, best[3]


# ── Costruzione ──────────────────────────────────────────────────────────────
def tune_offsets(dev):
    """Cent da sommare per tasto, dato lo scarto misurato: via la mediana, poi solo l'eccesso oltre KEEP_CENTS."""
    dev = np.asarray(dev, float)
    med = float(np.median(dev))
    rest = dev - med
    return -med - (rest - np.clip(rest, -KEEP_CENTS, KEEP_CENTS))


def level_gains(loud):
    """dB per tasto: mediana del nastro a TARGET_DB, via solo l'eccesso oltre KEEP_DB dai tasti vicini."""
    loud = np.asarray(loud, float)
    med = float(np.median(loud))
    near = np.array([np.median(loud[max(0, i - 4):i + 5]) for i in range(len(loud))])
    rest = loud - near
    return TARGET_DB - med - (rest - np.clip(rest, -KEEP_DB, KEEP_DB))


def build_tape(font, tid, name, program, out, keys=KEYS, tune=True, vibrato=1.0):
    """Scrive un nastro; -> elenco di misure per il resoconto."""
    notes, rate = [], None
    for key in keys:
        pcm, r, cents, att = find_zone(font, program, key)
        if rate is None:
            rate = r
        if r != rate:
            raise TapeError(f'{tid}: frequenze diverse fra i tasti ({rate} e {r})')
        cut = lead_silence(pcm / 32768.0, rate)
        pcm = pcm[cut:]
        x = pcm / 32768.0
        if vibrato != 1.0:
            x = widen_vibrato(x, rate, key, vibrato)
            pcm = np.clip(np.rint(x * 32768.0), -32768, 32767).astype('<i2')
        body = x[int(0.3 * rate):int(6.0 * rate)] if len(x) > rate else x
        dev = measure_cents(x * 1.0, rate, key) + cents if abs(cents) < 100 else 0.0
        notes.append({'key': key, 'pcm': pcm, 'cut': cut, 'font_cents': cents, 'dev': dev,
                      'loud': k_loudness(body, rate) + att, 'att': att, 'loop': find_loop(x, rate)})
    corr = tune_offsets([n['dev'] for n in notes]) if tune else np.zeros(len(notes))
    gain = level_gains([n['loud'] for n in notes])
    os.makedirs(os.path.join(out, tid), exist_ok=True)
    rows, at = [], 0
    raw = os.path.join(out, tid, 'tape.raw')
    with open(raw + '.tmp', 'wb') as f:
        for n, c, g in zip(notes, corr, gain):
            f.write(bytes(2 * PAD))
            f.write(n['pcm'].astype('<i2').tobytes())
            at += PAD
            n['cents'], n['gain_db'] = n['font_cents'] + float(c), float(g) + n['att']
            s, e, xf, cc = n['loop']
            rows.append('note %d %d %d %.1f %.5f %d %d %d %.3f' % (
                n['key'], at, len(n['pcm']), n['cents'], 10 ** (n['gain_db'] / 20), s, e, xf, cc))
            at += len(n['pcm'])
        f.write(bytes(2 * PAD))
        at += PAD
    os.replace(raw + '.tmp', raw)
    idx = os.path.join(out, tid, 'tape.idx')
    with open(idx + '.tmp', 'w', encoding='ascii') as f:
        f.write('\n'.join([FORMAT, 'id ' + tid, 'name ' + name, 'rate %d' % rate, 'samples %d' % at,
                           'notes %d' % len(rows)] + rows) + '\n')
    os.replace(idx + '.tmp', idx)
    return notes


def read_idx(path):
    """tape.idx -> dict (per i test e gli strumenti di misura)."""
    with open(path, encoding='ascii') as f:
        lines = f.read().split('\n')
    if lines[0] != FORMAT:
        raise TapeError('formato non riconosciuto: ' + lines[0])
    out = {'notes': []}
    for ln in lines[1:]:
        k, _, v = ln.partition(' ')
        if k == 'note':
            p = v.split()
            out['notes'].append(dict(zip(('key', 'offset', 'length', 'cents', 'gain', 'loop_start', 'loop_end',
                                          'xfade', 'corr'),
                                         [int(p[0]), int(p[1]), int(p[2]), float(p[3]), float(p[4]),
                                          int(p[5]), int(p[6]), int(p[7]), float(p[8])])))
        elif k in ('rate', 'samples'):
            out[k] = int(v)
        elif k in ('id', 'name'):
            out[k] = v
    return out


def report(tid, notes, rate=22050):
    dev = np.array([n['dev'] for n in notes])
    loud = np.array([n['loud'] for n in notes])
    corr = np.array([n['loop'][3] for n in notes])
    length = np.array([(n['loop'][1] - n['loop'][0]) / rate for n in notes])
    med = float(np.median(dev))
    print('%-14s intonazione %+5.1f cent (mediana), livello %.1f dB, loop %.1f-%.1f s, somiglianza %.2f (min %.2f), '
          'silenzio tolto in %d tasti' % (tid, med, np.median(loud), length.min(), length.max(), np.median(corr),
                                          corr.min(), sum(1 for n in notes if n['cut'])))
    bad = ['%d %+.0f' % (n['key'], n['dev'] - med) for n in notes if abs(n['dev'] - med) > KEEP_CENTS]
    if bad:
        print('               tasti stonati oltre %d cent: %s' % (KEEP_CENTS, ', '.join(bad)))


def main(argv=None):
    ap = argparse.ArgumentParser(description='SoundFont di Mellotron -> nastri di mellotrond')
    ap.add_argument('--sf2', required=True)
    ap.add_argument('--out', default=DEFAULT_OUT)
    ap.add_argument('--only', help='solo questi id, separati da virgola')
    ap.add_argument('--no-tune', action='store_true', help='lascia l\'intonazione originale di ogni tasto')
    a = ap.parse_args(argv)
    only = set(a.only.split(',')) if a.only else None
    if only and only - {t[0] for t in TAPES}:
        ap.error('id sconosciuti: ' + ', '.join(sorted(only - {t[0] for t in TAPES})))
    try:
        font = K.SoundFont(a.sf2)
        for tid, name, program in TAPES:
            if only is None or tid in only:
                report(tid, build_tape(font, tid, name, program, a.out, tune=not a.no_tune,
                                       vibrato=VIBRATO.get(tid, 1.0)))
    except (OSError, K.Sf2Error, TapeError) as e:
        print('errore: %s' % e, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
