#!/usr/bin/env python3
"""Converte un kit MatKit_*.sf2 nel formato di Matdrum (il motore batteria di MatSynth).

    python3 tools/make_matdrum_kit.py --sf2 MatKit_X.sf2 --id pearl|zeppelin|drs --out cartella
                                      [--fluidsynth PATH] [-g GAIN] [--no-verify]

Formato del kit: vedi il docstring di home/matteo/matsynth_web/drum_eq.py. Si lavora per costruzione, cosi' il
suono e i livelli sono quelli che FluidSynth suona oggi:
- ogni colpo si RENDE con il programma `fluidsynth` (48000 Hz, riverbero e chorus spenti, CC7 127, guadagno fisso
  -g): intonazione, attenuazione, modulatori, filtri, pan e stereo sono quelli veri. Un colpo per ogni strato di
  velocity (alla velocity centrale dello strato) di ogni nota del preset 128/0; coda tagliata sotto -90 dBFS o a
  una lunghezza massima per pezzo, con una breve dissolvenza finale;
- round-robin: gli alias del kit (drum_kits.KITS[id]['rr']) sono registrazioni separate: i colpi di uno strato
  della nota N sono i render di ogni chiave del suo giro a quello strato; le note che dividono il giro puntano
  agli stessi colpi (l'audio non si duplica);
- livelli (formato 2): il motore applica la curva di FluidSynth con il suo clamp,
  att_dB = max(0, A + 40 log10(127/vel) + 40 log10(127/cc7)); A e' l'attenuazione dello strato dai generatori
  (strumento + preset, locale al posto della globale, x 0,4); velcb (solo se diverso da 960) e' l'ampiezza del
  modulatore velocity->attenuazione della zona. Il PCM salvato e' il render alla velocity centrale con
  l'attenuazione tolta e normalizzato a picco 0,98; `scale` (per colpo) e' il fattore da rimoltiplicare;
- un colpo e' mono quando R e' una copia scalata di L (residuo sotto -80 dB del picco): si salva un canale e il
  pan va in gl/gr della riga `note`; altrimenti stereo interlacciato.

Con --verify (default) rimette insieme un mixer offline dal kit scritto e lo confronta con FluidSynth.
Richiede numpy; gira sul PC, non sul Pi.
"""

import argparse
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'home', 'matteo', 'matsynth_web'))

import make_avl_kits as K  # noqa: E402
import drum_eq  # noqa: E402

RATE = 48000
DEFAULT_GAIN = 1.0                       # -g di FluidSynth per i render (il default dell'app e' 1.0)
TAIL_DB = -90.0                          # sotto questa soglia la coda finisce
FADE_S = 0.010                           # dissolvenza finale
MAX_S = {drum_eq.CYMBALS: 8.0}           # lunghezza massima per pezzo (default 3 s)
MAX_DEFAULT_S = 3.0
MONO_DB = -80.0                          # R copia scalata di L: residuo massimo rispetto al picco
PAN_TOL = 0.02                           # tolleranza dei guadagni di pan fra strati della stessa nota
TARGET_PEAK = 0.98                       # picco di ogni strato nel file (fondo scala = 1)
G_ATTENUATION = K.G_ATTENUATION
G_VEL_RANGE = K.G_VEL_RANGE
ATT_SCALE = 0.4                          # FluidSynth moltiplica l'attenuazione dei generatori per 0,4
DEFAULT_VELCB = 960
A_OFFSET = 0.35                          # dB: misurato, il ginocchio del clamp di FluidSynth sta 0,35 dB sopra cB x 0,04
KIT_BANK, KIT_PROGRAM = 128, 0
TEST_MIN_RMS = 3e-4                      # RMS minimo (-70 dBFS) dei colpi confrontati nella verifica
ATTACK = 96                              # campioni d'attacco ignorati nel controllo mono/pan
BATCH_S = 240.0                          # secondi di audio per ogni chiamata a fluidsynth


class KitError(Exception):
    pass


# ── Lettura del SoundFont ────────────────────────────────────────────────────
def zone_table(font, bank=KIT_BANK, program=KIT_PROGRAM):
    """({chiave: [(vmin, vmax)] strati ordinati}, {chiave: classe esclusiva}, {chiave: [(intervallo, A dB, velcb)]}).
    Zone con lo stesso intervallo (coppie L/R) sono uno strato solo. A = attenuazione della zona in dB come la applica
    FluidSynth (cB di strumento + preset, locale al posto della globale, x 0,4 / 10, piu' A_OFFSET misurato); velcb = ampiezza in cB del
    modulatore velocity->attenuazione della zona (960 = quello di default)."""
    _name, zones = font.preset(bank, program)
    pglob, local = K.split_global(zones, K.G_INSTRUMENT)
    ranges, excl, zinfo = {}, {}, {}
    for pz in local:
        _iname, izones = font.instruments[pz.gens[K.G_INSTRUMENT]]
        iglob, ilocal = K.split_global(izones, K.G_SAMPLE_ID)
        for iz in ilocal:
            plo, phi = pz.key_range()
            ilo, ihi = iz.key_range()
            pv = pz.gens.get(G_VEL_RANGE, (0, 127))
            iv = iz.gens.get(G_VEL_RANGE, (0, 127))
            vr = (max(pv[0], iv[0]), min(pv[1], iv[1]))
            if vr[0] > vr[1]:
                continue
            cb = _zone_att(iz, iglob) + _zone_att(pz, pglob)
            vcb = _velcb(iz, iglob)
            for key in range(max(plo, ilo), min(phi, ihi) + 1):
                ranges.setdefault(key, set()).add(vr)
                zinfo.setdefault(key, []).append((vr, cb * ATT_SCALE / 10.0 + A_OFFSET, vcb))
                e = iz.gens.get(K.G_EXCLUSIVE, pz.gens.get(K.G_EXCLUSIVE, 0))
                if e:
                    excl[key] = e
    out = {}
    for key, rs in ranges.items():
        rs = sorted(rs)
        out[key] = rs
    return out, excl, zinfo


def _zone_att(zone, glob):
    """Attenuazione (cB) di una zona: il generatore locale sostituisce quello della zona globale."""
    return zone.gens.get(G_ATTENUATION, glob.gens.get(G_ATTENUATION, 0) if glob is not None else 0)


def _velcb(zone, glob):
    """Ampiezza (cB) del modulatore velocity->attenuazione della zona di strumento (960 se c'e' solo il default)."""
    for z in (zone, glob):
        for m in (z.mods if z is not None else ()):
            src, dest, amount, amt_src, trans = struct.unpack('<HHhHH', m)
            if dest == G_ATTENUATION and (src & 0x7F) == 2 and not src & 0x80 and amt_src == 0 and trans == 0:
                return amount
    return DEFAULT_VELCB


def layer_params(key, vr, zinfo):
    """(A dB, velcb, spread dB) dello strato `vr` della chiave: dalle zone che lo coprono (la prima; spread = quanto
    differiscono fra loro, in dB: le zone di una coppia L/R devono essere uguali)."""
    zs = [z for z in zinfo[key] if z[0][0] <= vr[0] and vr[1] <= z[0][1]]
    a = [z[1] for z in zs]
    return zs[0][1], zs[0][2], max(a) - min(a)


def layers_of(key, table):
    """Strati di una chiave. Intervalli che si sovrappongono (zone che suonano insieme) si spezzano nei tratti
    elementari: ogni tratto e' uno strato, reso con tutte le zone che lo coprono; i buchi non sono strati."""
    rs = table[key]
    cuts = sorted({r[0] for r in rs} | {r[1] + 1 for r in rs})
    out = []
    for lo, nxt in zip(cuts, cuts[1:]):
        if any(r[0] <= lo and nxt - 1 <= r[1] for r in rs):
            if out and out[-1][1] == lo - 1 and sum(1 for r in rs if r[0] <= lo <= r[1]) == \
                    sum(1 for r in rs if r[0] <= out[-1][0] <= r[1]) and \
                    {r for r in rs if r[0] <= lo <= r[1]} == {r for r in rs if r[0] <= out[-1][0] <= r[1]}:
                out[-1] = (out[-1][0], nxt - 1)
            else:
                out.append((lo, nxt - 1))
    return out


def center(vr):
    return max(1, (vr[0] + vr[1] + 1) // 2)


def info_of(sf2_path):
    """{INAM, ICMT, ...} del chunk INFO."""
    with open(sf2_path, 'rb') as f:
        lists = K._riff_lists(f.read())
    sub = K._subchunks(lists.get(b'INFO', b''))
    return {k.decode('latin1'): v.split(b'\0')[0].decode('utf-8', 'replace') for k, v in sub.items()
            if k in (b'INAM', b'ICMT', b'ICOP', b'IENG', b'ISFT')}


# ── Render con fluidsynth ────────────────────────────────────────────────────
def _vlq(n):
    return K._vlq(n)


def render_midi(events, path, ppq=480):
    """MIDI a 120 bpm sul canale 10 (960 tick al secondo). events: [(tick, bytes)] (messaggi gia' completi)."""
    ev = bytearray(b'\x00\xff\x51\x03' + (500000).to_bytes(3, 'big'))
    ev += b'\x00\xc9\x00'
    last = 0
    for tick, msg in sorted(events, key=lambda e: e[0]):
        ev += _vlq(tick - last) + msg
        last = tick
    ev += b'\x00\xff\x2f\x00'
    with open(path, 'wb') as f:
        f.write(b'MThd' + struct.pack('>IHHH', 6, 0, 1, ppq) + b'MTrk' + struct.pack('>I', len(ev)) + bytes(ev))


def read_wav_float(path):
    """Ndarray (n, canali) float32 di un WAV a 32 bit float (fluidsynth -O float)."""
    with open(path, 'rb') as f:
        data = f.read()
    at, fmt, pcm = 12, None, None
    while at + 8 <= len(data):
        cid, size = data[at:at + 4], struct.unpack_from('<I', data, at + 4)[0]
        if cid == b'fmt ':
            fmt = struct.unpack_from('<HHIIHH', data, at + 8)
        elif cid == b'data':
            pcm = data[at + 8:at + 8 + size]
        at += 8 + size + (size & 1)
    if fmt is None or pcm is None or fmt[0] not in (3, 0xFFFE) or fmt[5] != 32:
        raise KitError('WAV inatteso: serve float a 32 bit')
    return np.frombuffer(pcm, dtype='<f4').reshape(-1, fmt[1]).copy()


def run_fluidsynth(sf2, mid, wav, fluidsynth, gain):
    r = subprocess.run([fluidsynth, '-ni', '-q', '-R', '0', '-C', '0', '-g', str(gain), '-r', str(RATE),
                        '-O', 'float', '-T', 'wav', '-F', wav, sf2, mid],
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0 or not os.path.exists(wav):
        raise KitError('fluidsynth ha fallito: ' + r.stderr[-300:])
    return read_wav_float(wav)


def render_notes(sf2, jobs, workdir, fluidsynth='fluidsynth', gain=DEFAULT_GAIN, log=None):
    """Rende ogni job (chiave, velocity, cc7, secondi) in una fetta propria: [ndarray (n, 2) float32] dall'attacco.
    La nota resta premuta fino a fine fetta, poi All Sound Off. Le fette partono ognuna al proprio tick."""
    out = [None] * len(jobs)
    batch, t_batch = [], 0.0
    batches = []
    for i, j in enumerate(jobs):
        slot = j[3] + 0.3
        if batch and t_batch + slot > BATCH_S:
            batches.append(batch)
            batch, t_batch = [], 0.0
        batch.append(i)
        t_batch += slot
    if batch:
        batches.append(batch)
    for n, idxs in enumerate(batches):
        events, starts, tick = [], {}, 960
        for i in idxs:
            key, vel, cc7, secs = jobs[i]
            events.append((tick, b'\xb9\x07' + bytes([cc7])))
            events.append((tick + 1, bytes([0x99, key, vel])))
            starts[i] = tick + 1
            tick += int((secs + 0.3) * 960)
            events.append((tick - 144, b'\xb9\x78\x00'))    # 0,15 s prima della fetta dopo: la chiusura finisce prima
        mid = os.path.join(workdir, f'r{n}.mid')
        wav = os.path.join(workdir, f'r{n}.wav')
        render_midi(events, mid)
        audio = run_fluidsynth(sf2, mid, wav, fluidsynth, gain)
        if audio.shape[1] != 2:
            raise KitError('render non stereo')
        for i in idxs:
            a = int(starts[i] / 960.0 * RATE)
            out[i] = audio[a:a + int(jobs[i][3] * RATE)]
        os.remove(wav)
        if log:
            log(f'  render {n + 1}/{len(batches)}: {len(idxs)} colpi')
    return out


def trim_hit(x, max_frames):
    """Toglie il silenzio digitale iniziale e la coda sotto TAIL_DB, dissolvenza finale. x (n, 2) float."""
    peak = np.abs(x).max(axis=1)
    nz = np.nonzero(peak > 1e-8)[0]
    if len(nz) == 0:
        return None
    x = x[nz[0]:][:max_frames]
    peak = np.abs(x).max(axis=1)
    loud = np.nonzero(peak > 10 ** (TAIL_DB / 20))[0]
    if len(loud) == 0:
        return None
    cut = loud[-1] == len(x) - 1                          # il render finisce ancora forte: tagliato a mano
    x = x[:loud[-1] + 1].astype(np.float64)
    nf = min(len(x) // 4, int(FADE_S * RATE))            # dissolvenza solo se il colpo e' tagliato da noi
    if cut and nf > 1:
        x[-nf:] *= np.linspace(1.0, 0.0, nf)[:, None]
    return x



# ── Modello di livello di FluidSynth ─────────────────────────────────────────
def att_db(a_db, vel, cc7=127, velcb=DEFAULT_VELCB):
    """Attenuazione (dB, mai negativa) con cui FluidSynth suona uno strato: A + curva velocity + curva CC7."""
    v = (velcb / DEFAULT_VELCB) * 40.0 * math.log10(127.0 / vel)
    c = 40.0 * math.log10(127.0 / max(cc7, 1))
    return max(0.0, a_db + v + c)


def hit_gain(a_db, vel, cc7=127, velcb=DEFAULT_VELCB):
    """Guadagno lineare dello strato (senza `scale` del colpo e senza pan) a quella velocity e CC7."""
    return 10 ** (-att_db(a_db, vel, cc7, velcb) / 20.0)


def _rms(x, secs=1.0):
    """RMS (tutti i canali) sulla finestra fissa `secs` dall'attacco: oltre la fine del colpo e' silenzio."""
    n = int(secs * RATE)
    x = np.asarray(x[:n], dtype=np.float64)
    return math.sqrt(float((x * x).sum()) / (n * x.shape[1])) if len(x) else 0.0



# ── Pan e mono ───────────────────────────────────────────────────────────────
def pan_of(x):
    """(gl, gr) con max = 1 che meglio spiegano x (n, 2) come m * (gl, gr); None se silenzioso."""
    x = x[ATTACK:] if len(x) > 2 * ATTACK else x          # il blocco d'attacco di FluidSynth non conta
    el, er = float((x[:, 0] ** 2).sum()), float((x[:, 1] ** 2).sum())
    if el <= 0 and er <= 0:
        return None
    if el >= er:
        return (1.0, float((x[:, 0] * x[:, 1]).sum()) / el)
    return (float((x[:, 0] * x[:, 1]).sum()) / er, 1.0)


def mono_of(x, gl, gr):
    """Canale unico m = (gl L + gr R) / (gl^2 + gr^2) e se x e' copia scalata (residuo sotto MONO_DB)."""
    m = (gl * x[:, 0] + gr * x[:, 1]) / (gl * gl + gr * gr)
    # I primi ATTACK campioni (il blocco d'attacco di FluidSynth, 1-2 ms) non contano nel controllo.
    res = max(float(np.abs(x[ATTACK:, 0] - gl * m[ATTACK:]).max(initial=0)),
              float(np.abs(x[ATTACK:, 1] - gr * m[ATTACK:]).max(initial=0)))
    peak = float(np.abs(x).max())
    return m, res <= peak * 10 ** (MONO_DB / 20)


# ── Costruzione del kit ──────────────────────────────────────────────────────
def build(sf2, kit_id, workdir, fluidsynth='fluidsynth', gain=DEFAULT_GAIN, log=print):
    """Rende e impagina il kit: dict con note, strati (A, velcb), colpi (PCM float normalizzati) e scale."""
    import drum_kits
    font = K.SoundFont(sf2)
    table, excl, zinfo = zone_table(font)
    pools = drum_kits.KITS.get(kit_id, {}).get('rr') or {}
    notes = sorted(k for k in table if k >= 27)
    for a in {a for p in pools.values() for a in p}:
        if a not in table:
            raise KitError(f'alias {a} del giro senza zone nel preset')

    plan = {}                                      # (giro, strato) -> indice di gruppo
    groups = []                                    # [(giro, strato, pezzo)]
    note_layers, params = {}, {}
    spread, custom = 0.0, set()
    for n in notes:
        pool = tuple(pools.get(n, (n,)))
        note_layers[n] = layers_of(n, table)
        for vr in note_layers[n]:
            src = pool[0] if n in pools and any(z[0][0] <= vr[0] and vr[1] <= z[0][1] for z in zinfo[pool[0]]) else n
            a, vcb, sp = layer_params(src, vr, zinfo)           # A della chiave i cui colpi suonano
            params[(n, vr)] = (a, vcb)
            spread = max(spread, sp)
            if vcb != DEFAULT_VELCB:
                custom.add(n)
            if (pool, vr) not in plan:
                plan[(pool, vr)] = len(groups)
                groups.append((pool, vr, drum_eq.piece_of(n)))
    jobs, job_of = [], {}
    for gi, (pool, vr, piece) in enumerate(groups):
        secs = MAX_S.get(piece, MAX_DEFAULT_S)
        for key in pool:
            job_of[(gi, key)] = len(jobs)
            jobs.append((key, center(vr), 127, secs))
    log(f'{len(notes)} note, {len(groups)} gruppi di colpi, {len(jobs)} render')
    raw = render_notes(sf2, jobs, workdir, fluidsynth, gain, log)

    # A e velcb di un gruppo: quelli della prima nota che lo usa (note dello stesso giro hanno gli stessi strati).
    gparams = {}
    for n in notes:
        pool = tuple(pools.get(n, (n,)))
        for vr in note_layers[n]:
            gparams.setdefault(plan[(pool, vr)], params[(n, vr)])
    mism = 0                                       # chiavi del giro con A diverso da quello della nota (|diff| > 0,3 dB)
    for gi, (pool, vr, piece) in enumerate(groups):
        for key in pool:
            if key in zinfo and any(vr[0] >= z[0][0] and vr[1] <= z[0][1] for z in zinfo[key]):
                if abs(layer_params(key, vr, zinfo)[0] - gparams[gi][0]) > 0.3:
                    mism += 1

    hits = {}                                      # gi -> [ndarray (n,2) float64] in unita' del PCM "senza attenuazione"
    for gi, (pool, vr, piece) in enumerate(groups):
        mf = int(MAX_S.get(piece, MAX_DEFAULT_S) * RATE)
        a, vcb = gparams[gi]
        undo = 10 ** (att_db(a, center(vr), 127, vcb) / 20.0)
        hs = []
        for key in pool:
            h = trim_hit(raw[job_of[(gi, key)]], mf)
            if h is None or len(h) < 2:
                raise KitError(f'colpo muto: chiave {key} velocity {center(vr)}')
            hs.append(h * undo)
        hits[gi] = hs

    by_pool = {}
    for gi, (pool, vr, piece) in enumerate(groups):
        by_pool.setdefault(pool, []).append(gi)
    pan = {}                                       # pool -> (gl, gr) o None (stereo)
    for pool, gis in by_pool.items():
        allh = [h for gi in gis for h in hits[gi]]
        loud = max(allh, key=lambda h: float((h ** 2).sum()))
        gl, gr = pan_of(loud)
        pan[pool] = (gl, gr) if all(mono_of(h, gl, gr)[1] for h in allh) else None

    stored, scale = {}, {}                         # ogni colpo a TARGET_PEAK; scale = fattore da rimoltiplicare
    for gi, (pool, vr, piece) in enumerate(groups):
        p = pan[pool]
        outs, scs = [], []
        for h in hits[gi]:
            pk = float(np.abs(h).max())
            h = h * (TARGET_PEAK / pk)
            scs.append(pk / TARGET_PEAK)
            outs.append(mono_of(h, *p)[0][:, None] if p else h)
        stored[gi], scale[gi] = outs, scs
    return dict(font=font, kit_id=kit_id, table=table, excl=excl, notes=notes, note_layers=note_layers,
                pools=pools, groups=groups, plan=plan, stored=stored, scale=scale, pan=pan, params=params,
                gain=gain, custom=sorted(custom), spread=spread, mismatch=mism)


def write_kit(b, sf2, out, name, log=print):
    """Scrive samples.raw, kit.idx (matdrum 2) e kit.json in `out`. Ritorna le statistiche."""
    os.makedirs(out, exist_ok=True)
    offsets = {}                                   # (gi, i) -> (offset, length, canali)
    pos, clipped, chunks = 0, 0, []
    for gi in sorted(b['stored']):
        for i, h in enumerate(b['stored'][gi]):
            ch = h.shape[1]
            q = np.rint(h * 32768.0)
            clipped += int((np.abs(q) > 32767).sum())
            q = np.clip(q, -32768, 32767).astype('<i2')
            offsets[(gi, i)] = (pos, len(q), ch)
            chunks.append((pos, q.reshape(-1)))
            pos += len(q) * ch
            pos = -(-pos // drum_eq.ALIGN) * drum_eq.ALIGN
    with open(os.path.join(out, 'samples.raw'), 'wb') as f:
        at = 0
        for p, q in chunks:
            f.write(b'\0\0' * (p - at))
            f.write(q.tobytes())
            at = p + len(q)
        f.write(b'\0\0' * (pos - at))
    lines = ['matdrum 2', f'name {b["kit_id"]}', f'rate {RATE}']
    jnotes, mono_hits, stereo_hits, n_hits, n_layers = {}, 0, 0, 0, 0
    for n in b['notes']:
        pool = tuple(b['pools'].get(n, (n,)))
        pan = b['pan'][pool]
        gl, gr = pan if pan else (1.0, 1.0)
        piece = drum_eq.piece_of(n)
        ex = b['excl'].get(n, 0)
        lines.append('note %d %d %.9g %.9g %d' % (n, piece, gl, gr, ex))
        jl = []
        for vr in b['note_layers'][n]:
            a, vcb = b['params'][(n, vr)]
            lines.append('layer %d %d %d %.6g' % (n, vr[0], vr[1], a) + ('' if vcb == DEFAULT_VELCB else ' %d' % vcb))
            n_layers += 1
            jl.append(dict(vmin=vr[0], vmax=vr[1], a_db=a, velcb=vcb, hits=[]))
        for li, vr in enumerate(b['note_layers'][n]):
            gi = b['plan'][(pool, vr)]
            for i in range(len(b['stored'][gi])):
                off, ln, ch = offsets[(gi, i)]
                sc = b['scale'][gi][i]
                lines.append('hit %d %d %d %d %d %.9g' % (n, li, off, ln, ch, sc))
                jl[li]['hits'].append(dict(offset=off, length=ln, channels=ch, scale=sc))
                n_hits += 1
                if ch == 1:
                    mono_hits += 1
                else:
                    stereo_hits += 1
        jnotes[str(n)] = dict(piece=piece, piece_name=drum_eq.PIECES[piece], gl=gl, gr=gr, excl=ex, layers=jl)
    with open(os.path.join(out, 'kit.idx'), 'w') as f:
        f.write('\n'.join(lines) + '\n')
    mb = pos * 2 / 1048576.0
    info = info_of(sf2)
    kit = dict(format='matdrum 2', id=b['kit_id'], name=name, rate=RATE, notes=jnotes,
               license=info.get('ICMT', ''), origin=info.get('INAM', ''), source_sf2=os.path.basename(sf2),
               fluidsynth_gain=b['gain'], samples_mb=round(mb, 2), tail_db=TAIL_DB, align=drum_eq.ALIGN,
               custom_velocity_mod_notes=b['custom'])
    with open(os.path.join(out, 'kit.json'), 'w') as f:
        json.dump(kit, f, ensure_ascii=False, indent=1)
    return dict(mb=mb, notes=len(b['notes']), layers=n_layers, hits=n_hits, mono=mono_hits, stereo=stereo_hits,
                clipped=clipped, custom=len(b['custom']), spread=b['spread'], mismatch=b['mismatch'])


# ── Verifica: mixer offline contro FluidSynth ────────────────────────────────
def load_kit(out):
    """Rilegge kit.idx e samples.raw come il daemon: {'notes': {n: dict(gl, gr, layers=[...])}, 'pcm'}."""
    kit = dict(notes={})
    with open(os.path.join(out, 'kit.idx')) as f:
        for line in f:
            w = line.split()
            if not w:
                continue
            if w[0] == 'note':
                kit['notes'][int(w[1])] = dict(gl=float(w[3]), gr=float(w[4]), layers=[])
            elif w[0] == 'layer':
                kit['notes'][int(w[1])]['layers'].append(
                    dict(vmin=int(w[2]), vmax=int(w[3]), a=float(w[4]),
                         velcb=int(w[5]) if len(w) > 5 else DEFAULT_VELCB, hits=[]))
            elif w[0] == 'hit':
                kit['notes'][int(w[1])]['layers'][int(w[2])]['hits'].append(
                    (int(w[3]), int(w[4]), int(w[5]), float(w[6])))
    kit['pcm'] = np.fromfile(os.path.join(out, 'samples.raw'), dtype='<i2')
    return kit


def play_hit(kit, note, vel, cc7=127, hit=0):
    """Colpo (n, 2) float come lo suona il daemon, senza interpolazione:
    campione x scale x 10^(-max(0, A + V(vel) + C(cc7)) / 20) x gl/gr."""
    no = kit['notes'][note]
    for ly in no['layers']:
        if ly['vmin'] <= vel <= ly['vmax']:
            break
    else:
        return None
    off, ln, ch, sc = ly['hits'][hit]
    x = kit['pcm'][off:off + ln * ch].astype(np.float64) / 32768.0
    g = sc * hit_gain(ly['a'], max(vel, 1), cc7, ly['velcb'])
    if ch == 1:
        return np.stack([x * g * no['gl'], x * g * no['gr']], axis=1)
    return x.reshape(-1, 2) * g


def _db(a, b):
    return 20 * math.log10(max(a, 1e-12) / max(b, 1e-12))


def verify(sf2, out, workdir, fluidsynth, gain, log=print):
    """Confronto per colpo (nota x velocity x CC7) e su un pattern di 2 battute. Ritorna dict di risultati."""
    kit = load_kit(out)
    tests = []
    for n, no in sorted(kit['notes'].items()):
        for ly in no['layers']:
            c = center((ly['vmin'], ly['vmax']))
            for v in sorted({c, max(ly['vmin'], 1), ly['vmax']}):
                tests.append((n, v, 127))
        lay = no['layers']
        c = center((lay[-1]['vmin'], lay[-1]['vmax']))
        for cc in (100, 64, 20):                       # CC7 sul primo strato forte e sul penultimo
            tests.append((n, c, cc))
            tests.append((n, 127 if lay[-1]['vmax'] == 127 else lay[-1]['vmax'], cc))
    tests = sorted(set(tests))
    ref = render_notes(sf2, [(n, v, cc, 1.5) for n, v, cc in tests], workdir, fluidsynth, gain)
    rows = []
    for (n, v, cc), r in zip(tests, ref):
        mine = play_hit(kit, n, v, cc)
        rr, mm = _rms(r, 1.5), _rms(mine, 1.5)
        if rr > TEST_MIN_RMS:                            # sotto -70 dBFS la coda tagliata a -90 pesa troppo
            rows.append((_db(mm, rr), n, v, cc))
    res = dict(n_tests=len(rows), skipped=len(tests) - len(rows),
               worst=sorted(rows, key=lambda r: -abs(r[0]))[:6],
               max_abs=max(abs(r[0]) for r in rows),
               over_03=sum(1 for r in rows if abs(r[0]) > 0.3),
               max_cc=max((abs(r[0]) for r in rows if r[3] != 127), default=0.0),
               max_vel=max((abs(r[0]) for r in rows if r[3] == 127), default=0.0))
    pattern = []
    have = set(kit['notes'])
    for bar in range(2):
        for s in range(16):
            t = (bar * 16 + s) * 120                 # tick (480 ppq = 960/s, 16mo = 120 tick)
            if s % 4 == 0:
                pattern.append((t, 36, 110))
            if s % 8 == 4:
                pattern.append((t, 38, 105))
            if s % 2 == 0:
                pattern.append((t, 42, 70 + 20 * (s % 4 == 0)))
            if s == 14 and bar == 1:
                pattern.append((t, 45, 100))
            if s == 0 and bar == 0:
                pattern.append((t, 49, 100))
    pattern = [p for p in pattern if p[1] in have]
    ev = [(960, b'\xb9\x07\x7f')] + [(960 + t, bytes([0x99, n, v])) for t, n, v in pattern]
    ev.append((960 + 5 * 960, b'\xb9\x78\x00'))
    mid, wav = os.path.join(workdir, 'pat.mid'), os.path.join(workdir, 'pat.wav')
    render_midi(ev, mid)
    fs = run_fluidsynth(sf2, mid, wav, fluidsynth, gain)
    total = 6 * RATE
    mix = np.zeros((total, 2))
    t0 = int(1.0 * RATE)
    for t, n, v in pattern:                          # FluidSynth parte al blocco di 64 campioni dopo l'evento (+1)
        f = (t0 + t * RATE // 960) // 64 * 64 + 64 + 1
        h = play_hit(kit, n, v)
        e = min(total, f + len(h))
        mix[f:e] += h[:e - f]
    ref = np.pad(fs[:total].astype(np.float64), ((0, max(0, total - len(fs))), (0, 0)))
    resid = float(np.sqrt(((mix - ref) ** 2).mean())) / max(float(np.sqrt((ref ** 2).mean())), 1e-12)
    w = RATE // 8
    wd = [_db(_rms(mix[a:a + w], 1), _rms(ref[a:a + w], 1)) for a in range(t0, total - w, w)
          if _rms(ref[a:a + w], 1) > 1e-5]
    res['pattern_null_db'] = 20 * math.log10(max(resid, 1e-12))
    res['pattern_total_db'] = _db(float(np.sqrt((mix ** 2).mean())), float(np.sqrt((ref ** 2).mean())))
    res['pattern_window_worst_db'] = max(wd, key=abs) if wd else 0.0
    return res


# ── Principale ───────────────────────────────────────────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--sf2', required=True)
    ap.add_argument('--id', required=True, choices=('pearl', 'zeppelin', 'drs'))
    ap.add_argument('--out', required=True)
    ap.add_argument('--fluidsynth', default='fluidsynth')
    ap.add_argument('-g', '--gain', type=float, default=DEFAULT_GAIN)
    ap.add_argument('--no-verify', action='store_true')
    a = ap.parse_args(argv)
    if not shutil.which(a.fluidsynth):
        ap.error('serve fluidsynth')
    import drum_kits
    name = drum_kits.KITS[a.id]['name']
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        b = build(a.sf2, a.id, tmp, a.fluidsynth, a.gain)
        st = write_kit(b, a.sf2, a.out, name)
        print(f'{name}: {st["mb"]:.1f} MB, {st["notes"]} note, {st["layers"]} strati, {st["hits"]} colpi '
              f'({st["mono"]} mono, {st["stereo"]} stereo), {st["clipped"]} campioni saturati, '
              f'{time.time() - t0:.0f} s')
        print(f'  note con modulatore velocity non standard: {st["custom"]}; scarto A fra zone dello stesso strato '
              f'{st["spread"]:.2f} dB; chiavi del giro con A diverso: {st["mismatch"]}')
        if not a.no_verify:
            r = verify(a.sf2, a.out, tmp, a.fluidsynth, a.gain)
            print(f'verifica: {r["n_tests"]} colpi (nota x velocity x CC7; {r["skipped"]} sotto -70 dBFS saltati), '
                  f'scarto RMS max {r["max_abs"]:.2f} dB (velocity: {r["max_vel"]:.2f}, CC7: {r["max_cc"]:.2f}), '
                  f'{r["over_03"]} oltre 0,3 dB')
            for d, n, v, cc in r['worst']:
                print(f'  nota {n} vel {v} CC7 {cc}: {d:+.2f} dB')
            print('  pattern 2 battute: residuo %.1f dB, totale %+.2f dB, finestra peggiore %+.2f dB'
                  % (r['pattern_null_db'], r['pattern_total_db'], r['pattern_window_worst_db']))
    # Dopo la verifica (che vuole la curva del SoundFont): la curva del rullante tarata per le ghost.
    import kit_snare_curve
    n = kit_snare_curve.apply_default(a.out, a.id)
    if n is not None:
        print(f'curva del rullante per le ghost: velcb {kit_snare_curve.SNARE_VELCB[a.id]} ({n} strati)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
