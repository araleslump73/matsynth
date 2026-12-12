"""Confronto spettrale fra la chitarra classica di guitard e chitarre campionate (SoundFont), nota per nota.

    python3 tools/guitar_compare.py --guitar-test BINARIO --ref NOME=FILE.sf2:PROGRAMMA [--ref ...] --out CARTELLA
        [--cc 82=64 ...] [--tag prima]

Gira solo sul PC (numpy, scipy, matplotlib, programma fluidsynth). BINARIO e' guitard compilato con -DGUITAR_OFFLINE
(modalita' `note`). I riferimenti sono note registrate dentro i SoundFont (es. Nylon 24 di MatSynth_Eq.sf2): si rendono
con FluidSynth senza riverbero ne' chorus, con i CC neutri.

Misure per nota (attacco allineato, volume normalizzato):
  - decadimento delle parziali 1-6 (dB/s, retta sui dB della STFT fra 0,1 s e 2 s o 40 dB sotto l'inizio);
  - centroide spettrale a 0,05 / 0,5 / 1 / 2 s;
  - spettro dei primi 30 ms a terzi d'ottava (il tocco);
  - spettro medio del primo secondo a terzi d'ottava 80 Hz - 1 kHz (la cassa), relativo al livello totale;
  - inarmonicita' B (fn = n f0 sqrt(1 + B n^2));
  - livello RMS dei primi 300 ms.
Uscita: tabella di testo (stdout e report_<tag>.txt) con gli scarti dal riferimento medio e pass/fail sugli obiettivi,
piu' i PNG sovrapposti.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import wave

import numpy as np

SR = 48000
NOTES = (40, 45, 50, 55, 59, 64, 76)      # E2 A2 D3 G3 B3 E4 E5
VELS = (40, 80, 120)
HOLD_S = 3.0
NPART = 6
TIMES = (0.05, 0.5, 1.0, 2.0)
THIRDS = 1000.0 * 2.0 ** (np.arange(-11, 14) / 3.0)     # ~80 Hz .. ~20 kHz
BODY_BANDS = THIRDS[(THIRDS >= 78) & (THIRDS <= 1020)]
ATT_BANDS = THIRDS[(THIRDS >= 150) & (THIRDS <= 13000)]

# obiettivi del piano (sezione 5b)
TARGET_CENTROID = 0.20      # scarto relativo massimo
TARGET_DECAY = 0.30
TARGET_BODY_DB = 4.0


def midi_note_file(path, program, note, vel, hold):
    import mido
    mid = mido.MidiFile(ticks_per_beat=480)
    tr = mido.MidiTrack()
    mid.tracks.append(tr)
    tr.append(mido.MetaMessage('set_tempo', tempo=500000))
    tr.append(mido.Message('program_change', program=program, channel=0, time=0))
    for c, v in ((7, 100), (10, 64), (11, 127), (91, 0), (93, 0)):
        tr.append(mido.Message('control_change', control=c, value=v, channel=0, time=0))
    tr.append(mido.Message('note_on', note=note, velocity=vel, channel=0, time=240))
    tr.append(mido.Message('note_off', note=note, velocity=0, channel=0, time=int(hold * 960)))
    tr.append(mido.Message('control_change', control=123, value=0, channel=0, time=480))
    mid.save(path)


def read_wav(path):
    with wave.open(path, 'rb') as w:
        ch, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise SystemExit(f'{path}: atteso PCM 16 bit')
    x = np.frombuffer(raw, dtype='<i2').astype(np.float64) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if rate != SR:
        from scipy.signal import resample_poly
        x = resample_poly(x, SR, rate)
    return x


def render_ref(name, sf2, program, note, vel, work):
    mid = os.path.join(work, f'r_{name}_{program}_{note}_{vel}.mid')
    wav = mid[:-4] + '.wav'
    if not os.path.exists(wav):
        midi_note_file(mid, program, note, vel, HOLD_S)
        subprocess.run(['fluidsynth', '-ni', '-q', '-R', '0', '-C', '0', '-g', '0.5', '-r', str(SR),
                        '-o', 'synth.verbose=0', '-T', 'wav', '-F', wav, sf2, mid],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return read_wav(wav)


def render_ours(binary, note, vel, ccs, work, tag):
    wav = os.path.join(work, f'o_{tag}_{note}_{vel}.wav')
    subprocess.run([binary, 'note', 'classical', wav, str(note), str(vel), str(HOLD_S)] + list(ccs),
                   check=True, stdout=subprocess.DEVNULL)
    return read_wav(wav)


def align(x):
    peak = np.max(np.abs(x)) + 1e-12
    on = int(np.argmax(np.abs(x) > 0.05 * peak))
    on = max(0, on - int(0.002 * SR))
    return x[on:on + int((HOLD_S + 0.3) * SR)]


def stft_db(x, n=4096, hop=480):
    from scipy.signal import stft
    f, t, z = stft(x, fs=SR, window='hann', nperseg=n, noverlap=n - hop, boundary=None, padded=False)
    return f, t, 20 * np.log10(np.abs(z) + 1e-9)


def partial_freqs(f, S, f0, count):
    """Frequenze vere delle parziali (picco vicino a n*f0 nel primo quarto di secondo)."""
    spec = S[:, :max(1, S.shape[1] // 8)].mean(axis=1)
    out = []
    for n in range(1, count + 1):
        lo, hi = n * f0 * 0.97, n * f0 * 1.05
        sel = (f >= lo) & (f <= hi)
        if not sel.any():
            out.append(None)
            continue
        idx = np.flatnonzero(sel)
        out.append(f[idx[np.argmax(spec[idx])]])
    return out


def analyse(x, note):
    x = align(x)
    rms = np.sqrt(np.mean(x[:int(0.3 * SR)] ** 2)) + 1e-12
    x = x / rms * 0.1
    f0 = 440.0 * 2 ** ((note - 69) / 12.0)
    f, t, S = stft_db(x)
    pf = partial_freqs(f, S, f0, 10)
    # decadimento delle parziali
    decay = []
    for n in range(NPART):
        fr = pf[n]
        if fr is None or fr > SR / 2 - 500:
            decay.append(np.nan)
            continue
        k = int(np.argmin(np.abs(f - fr)))
        track = S[max(0, k - 1):k + 2].max(axis=0)
        sel = (t >= 0.1) & (t <= min(2.0, HOLD_S - 0.1))
        if sel.sum() < 4:
            decay.append(np.nan)
            continue
        tt, yy = t[sel], track[sel]
        keep = yy > yy[0] - 40
        if keep.sum() < 4:
            decay.append(np.nan)
            continue
        slope = np.polyfit(tt[keep], yy[keep], 1)[0]
        decay.append(-slope)
    # centroide nel tempo (fino a 10 kHz)
    mag = 10 ** (S / 20)
    fm = f <= 10000
    cen = []
    for tm in TIMES:
        j = int(np.argmin(np.abs(t - tm)))
        m = mag[fm, j]
        cen.append(float((f[fm] * m).sum() / (m.sum() + 1e-12)))
    # attacco: primi 30 ms a terzi d'ottava, relativi al totale
    a = x[:int(0.03 * SR)] * np.hanning(int(0.03 * SR))
    A = np.abs(np.fft.rfft(a, 8192)) ** 2
    fa = np.fft.rfftfreq(8192, 1 / SR)
    att = thirds(fa, A, ATT_BANDS)
    # cassa: spettro medio del primo secondo, 80 Hz - 1 kHz
    seg = x[:SR]
    from scipy.signal import welch
    fw, P = welch(seg, fs=SR, nperseg=8192)
    body = thirds(fw, P, BODY_BANDS)
    # inarmonicita'
    B = np.nan
    pts = [(n + 1, fr) for n, fr in enumerate(pf) if fr is not None]
    if len(pts) >= 5:
        nn = np.array([p[0] for p in pts], float)
        ff = np.array([p[1] for p in pts], float)
        y = (ff / (nn * f0)) ** 2 - 1
        B = float(np.clip(np.polyfit(nn ** 2, y, 1)[0], -1e-3, 1e-2))
    return {'decay': decay, 'centroid': cen, 'attack': att, 'body': body, 'B': B, 'rms_db': 20 * np.log10(rms)}


def thirds(f, P, centers):
    tot = P.sum() + 1e-20
    out = []
    for c in centers:
        sel = (f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))
        out.append(10 * np.log10(P[sel].sum() / tot + 1e-12))
    return out


def summarize(results):
    """media sulle note e velocity -> vettori."""
    def avg(key):
        arr = np.array([r[key] for r in results], float)
        return np.nanmean(arr, axis=0)
    return {k: avg(k) for k in ('decay', 'centroid', 'attack', 'body')} | {
        'B': float(np.nanmean([r['B'] for r in results])),
        'centroid_by_note': {}, }


def per_note(results_by_note):
    return {n: summarize(rs) for n, rs in results_by_note.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--guitar-test', required=True)
    ap.add_argument('--ref', action='append', required=True, help='NOME=FILE.sf2:PROGRAMMA')
    ap.add_argument('--out', required=True)
    ap.add_argument('--cc', action='append', default=[], help='CC=valore passato a guitar_test (es. 82=64)')
    ap.add_argument('--tag', default='ours')
    ap.add_argument('--notes', default=','.join(map(str, NOTES)), help='note MIDI, o "cromatiche" (E2..E5)')
    ap.add_argument('--vels', default=','.join(map(str, VELS)))
    a = ap.parse_args()
    notes = list(range(40, 77)) if a.notes == 'cromatiche' else [int(n) for n in a.notes.split(',')]
    vels = [int(v) for v in a.vels.split(',')]
    os.makedirs(a.out, exist_ok=True)
    work = os.path.join(a.out, 'render')
    os.makedirs(work, exist_ok=True)

    sets = {}
    for spec in a.ref:
        name, rest = spec.split('=', 1)
        sf2, prog = rest.rsplit(':', 1)
        sets[name] = {n: [analyse(render_ref(name, sf2, int(prog), n, v, work), n) for v in vels] for n in notes}
    sets[a.tag] = {n: [analyse(render_ours(a.guitar_test, n, v, a.cc, work, a.tag), n) for v in vels] for n in notes}

    names = list(sets)
    refs = names[:-1]
    S = {name: per_note(sets[name]) for name in names}

    lines = []
    ok_all = True

    def p(s=''):
        lines.append(s)

    p(f'Confronto: {a.tag} contro {", ".join(refs)}   (CC: {" ".join(a.cc) or "preset 0"})')
    p()
    p('Decadimento delle parziali 1-6 (dB/s), media sulle velocity')
    for n in notes:
        row = f'  nota {n:3d}  '
        for name in names:
            row += f'{name[:10]:>10}: ' + ' '.join(f'{v:5.1f}' for v in S[name][n]['decay']) + '   '
        p(row)
    p()
    p('Centroide spettrale (Hz) a ' + ' / '.join(f'{t:g} s' for t in TIMES))
    for n in notes:
        row = f'  nota {n:3d}  '
        for name in names:
            row += f'{name[:10]:>10}: ' + ' '.join(f'{v:6.0f}' for v in S[name][n]['centroid']) + '   '
        p(row)
    p()
    # scarti dal riferimento medio
    p('Scarti dal riferimento medio (obiettivi: centroide ±20%, decadimento parziali 1-6 ±30%, cassa ±4 dB)')
    cen_err, dec_err, body_err = [], [], []
    for n in notes:
        ref_c = np.nanmean([S[r][n]['centroid'] for r in refs], axis=0)
        ref_d = np.nanmean([S[r][n]['decay'] for r in refs], axis=0)
        our = S[a.tag][n]
        ce = (np.array(our['centroid']) - ref_c) / ref_c
        de = (np.array(our['decay']) - ref_d) / np.maximum(np.abs(ref_d), 1.0)
        cen_err.append(ce)
        dec_err.append(de)
        p(f'  nota {n:3d}  centroide ' + ' '.join(f'{e*100:+5.0f}%' for e in ce)
          + '   decadimento ' + ' '.join(f'{e*100:+5.0f}%' for e in de))
    ref_body = np.nanmean([np.nanmean([S[r][n]['body'] for n in notes], axis=0) for r in refs], axis=0)
    our_body = np.nanmean([S[a.tag][n]['body'] for n in notes], axis=0)
    # la cassa conta come forma: si toglie lo scarto medio
    bdiff = our_body - ref_body
    bdiff = bdiff - np.nanmean(bdiff)
    body_err = np.nanmax(np.abs(bdiff))
    p('  cassa (1/3 ott., forma)  ' + ' '.join(f'{c:.0f}:{d:+.1f}' for c, d in zip(BODY_BANDS, bdiff)))
    cen_err = np.abs(np.array(cen_err))
    dec_err = np.abs(np.array(dec_err))
    cen_ok = np.nanmean(cen_err) <= TARGET_CENTROID
    dec_ok = np.nanmean(dec_err) <= TARGET_DECAY
    body_ok = body_err <= TARGET_BODY_DB
    if len(refs) >= 2:   # quanto si scostano fra loro due chitarre vere: il limite sensato degli obiettivi
        r0, r1 = refs[0], refs[1]
        rc = np.nanmean([np.abs((np.array(S[r1][n]['centroid']) - S[r0][n]['centroid']) / np.array(S[r0][n]['centroid'])) for n in notes])
        rd = np.nanmean([np.abs((np.array(S[r1][n]['decay']) - S[r0][n]['decay']) / np.maximum(np.abs(S[r0][n]['decay']), 1.0)) for n in notes])
        p()
        b0 = np.nanmean([S[r0][n]['body'] for n in notes], axis=0)
        b1 = np.nanmean([S[r1][n]['body'] for n in notes], axis=0)
        bd = (b1 - b0) - np.nanmean(b1 - b0)
        p(f'Fra i riferimenti ({r1} contro {r0}): centroide {rc*100:.0f}%, decadimento {rd*100:.0f}%, '
          f'cassa {np.nanmax(np.abs(bd)):.1f} dB')
    p()
    p(f'RISULTATO  centroide: scarto medio {np.nanmean(cen_err)*100:.0f}% -> {"OK" if cen_ok else "NO"}')
    p(f'           decadimento: scarto medio {np.nanmean(dec_err)*100:.0f}% -> {"OK" if dec_ok else "NO"}')
    p(f'           cassa: scarto massimo {body_err:.1f} dB -> {"OK" if body_ok else "NO"}')
    for name in names:
        p(f'           inarmonicita B {name}: {np.nanmean([S[name][n]["B"] for n in notes]):.2e}')
    ok_all = cen_ok and dec_ok and body_ok
    text = '\n'.join(lines)
    print(text)
    with open(os.path.join(a.out, f'report_{a.tag}.txt'), 'w') as fh:
        fh.write(text + '\n')
    with open(os.path.join(a.out, f'data_{a.tag}.json'), 'w') as fh:
        json.dump({name: {str(n): {k: (np.asarray(v).tolist() if k != 'centroid_by_note' else None)
                                   for k, v in S[name][n].items()} for n in notes} for name in names}, fh)
    plots(S, names, notes, a.out, a.tag)
    return 0 if ok_all else 1


def plots(S, names, notes, out, tag):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(2, 2, figsize=(13, 9))
    styles = {}
    for i, name in enumerate(names):
        styles[name] = dict(lw=2.4 if name == tag else 1.4, ls='-' if name == tag else '--', label=name)
    # centroide medio nel tempo
    for name in names:
        c = np.nanmean([S[name][n]['centroid'] for n in notes], axis=0)
        ax[0, 0].plot(TIMES, c, marker='o', **styles[name])
    ax[0, 0].set_title('Centroide spettrale (media sulle note)')
    ax[0, 0].set_xlabel('s'); ax[0, 0].set_ylabel('Hz'); ax[0, 0].legend()
    # decadimento delle parziali
    for name in names:
        d = np.nanmean([S[name][n]['decay'] for n in notes], axis=0)
        ax[0, 1].plot(range(1, NPART + 1), d, marker='o', **styles[name])
    ax[0, 1].set_title('Decadimento delle parziali (media sulle note)')
    ax[0, 1].set_xlabel('parziale'); ax[0, 1].set_ylabel('dB/s'); ax[0, 1].legend()
    # attacco
    for name in names:
        at = np.nanmean([S[name][n]['attack'] for n in notes], axis=0)
        ax[1, 0].semilogx(ATT_BANDS, at, marker='.', **styles[name])
    ax[1, 0].set_title('Attacco: primi 30 ms (terzi d\'ottava, relativo)')
    ax[1, 0].set_xlabel('Hz'); ax[1, 0].set_ylabel('dB'); ax[1, 0].legend()
    # cassa
    for name in names:
        b = np.nanmean([S[name][n]['body'] for n in notes], axis=0)
        ax[1, 1].semilogx(BODY_BANDS, b - np.nanmean(b), marker='.', **styles[name])
    ax[1, 1].set_title('Cassa: spettro del primo secondo 80 Hz-1 kHz (forma)')
    ax[1, 1].set_xlabel('Hz'); ax[1, 1].set_ylabel('dB'); ax[1, 1].legend()
    fig.tight_layout()
    fig.savefig(os.path.join(out, f'confronto_{tag}.png'), dpi=90)
    plt.close(fig)


if __name__ == '__main__':
    sys.exit(main())
