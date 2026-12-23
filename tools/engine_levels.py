#!/usr/bin/env python3
"""Livello dei motori a parita' di fader (CC7 100, velocity 100): registra e misura. Vedi la taratura in
mug73_link.py (TRIM_DB) per il metodo: RMS dei 50 ms piu' forti di una nota tenuta, mediana per motore.

Due comandi:
  record  (sul Pi, dalla cartella matsynth_web: usa i suoi moduli)
          python3 engine_levels.py record --out /tmp/lvl [--engines fluid,mug73,...]
          Ogni motore parte in un'istanza a parte NON collegata alle uscite (nessun suono in sala), riceve i preset
          scelti qui sotto e le stesse note; matrec registra le sue porte JACK. Alla fine il motore si chiude.
          I motori gia' accesi dall'app non si toccano: FluidSynth e Amsynth girano come copie con un altro nome.
  analyze (sul PC, serve numpy)
          python3 tools/engine_levels.py analyze /percorso/lvl [--json FILE]

Sequenza per ogni preset: C3, C4, C5 tenute 2 s (pausa 1 s), poi l'accordo C4-E4-G4 tenuto 2 s; per la batteria
cassa, rullante, charleston e crash, colpi singoli. I tempi stanno in <take>.json accanto al WAV.
"""

import argparse
import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import time

MATREC = '/home/matteo/mateq/matrec'
NOTE_SEQ = [[48], [60], [72], [60, 64, 67]]
HOLD_S, GAP_S, LEAD_S = 2.0, 1.0, 0.5
DRUM_SEQ = [[36], [38], [42], [49]]
DRUM_HOLD_S, DRUM_GAP_S = 0.3, 1.2
VEL, VOL = 100, 100
ENV = dict(os.environ, JACK_NO_AUDIO_RESERVATION='1', JACK_NO_START_SERVER='1')
NOWHERE = 'matsynth-levels:none'        # porta che non esiste: i motori che vogliono un'uscita non suonano in sala

FLUID_PROGRAMS = [0, 4, 16, 24, 33, 48, 56, 61, 73, 81, 89, 52]   # 12 GM come la taratura di Mug-73
FLUID_ARGS = ['-g', '0.9', '-a', 'jack', '-o', 'audio.jack.id=FluidMeas', '-o', 'audio.jack.autoconnect=0',
              '-o', 'midi.autoconnect=0', '-o', 'synth.dynamic-sample-loading=1', '-o', 'synth.cpu-cores=1',
              '-o', 'synth.reverb.active=yes', '-o', 'synth.reverb.level=0.8', '-o', 'synth.reverb.room-size=0.9',
              '-o', 'synth.chorus.active=yes', '-o', 'synth.chorus.level=0.3', '-o', 'synth.chorus.nr=2',
              '-o', 'synth.chorus.speed=0.4', '-o', 'synth.chorus.depth=8.0', '-r', '48000', '-z', '64']
SF2 = '/usr/share/sounds/sf2/MatSynth_Eq.sf2'


def log(*a):
    print(*a, flush=True)


# ---- JACK e processi ------------------------------------------------------------------------------------------
def jack_ports(client):
    import jack_routes
    with jack_routes.Jack() as j:
        return j.source_ports(client)


def wait_ports(client, procs, timeout=45.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for p in procs:
            if p.poll() is not None:
                raise RuntimeError('%s: processo chiuso subito (codice %s)' % (client, p.returncode))
        try:
            ports = jack_ports(client)
        except Exception:
            ports = []
        if ports:
            return ports
        time.sleep(0.25)
    raise RuntimeError('%s: nessuna porta JACK in %.0f s' % (client, timeout))


def start(argv, logname, stdin=subprocess.DEVNULL):
    f = open('/tmp/levels-%s.log' % logname, 'ab')
    return subprocess.Popen(argv, stdin=stdin, stdout=f, stderr=subprocess.STDOUT, env=ENV, start_new_session=True)


def stop(procs):
    for p in reversed(procs):
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except OSError:
                pass
    for p in reversed(procs):
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait(5)


def midi_out(client, port=None, timeout=20.0):
    import mido
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for name in mido.get_output_names():
            c, _, rest = name.partition(':')
            if c == client and (port is None or rest.startswith(port + ' ')):
                return mido.open_output(name)
        time.sleep(0.25)
    raise RuntimeError('porta MIDI %s:%s non trovata' % (client, port))


class Recorder:
    def __init__(self, path, ports, max_s=120):
        left, right = (ports[0], ports[1]) if len(ports) > 1 else (ports[0], ports[0])
        self.p = subprocess.Popen([MATREC, '--out', path, '--left', left, '--right', right, '--max-seconds', str(max_s)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=ENV,
                                  text=True, bufsize=1)
        line = self._line(10)
        if not line.startswith('ready'):
            raise RuntimeError('matrec: %r' % line)
        self.p.stdin.write('go\n')
        self.t0 = time.monotonic()

    def _line(self, timeout):
        r, _, _ = select.select([self.p.stdout], [], [], timeout)
        return self.p.stdout.readline().strip() if r else ''

    def finish(self):
        self.p.stdin.write('stop\n')
        self.p.stdin.flush()
        out = self._line(15)
        self.p.wait(10)
        return out


# ---- suonare ----------------------------------------------------------------------------------------------------
def play(on, off, seq, hold, gap):
    """on(note), off(note); -> [(inizio, fine)] in secondi dal via della registrazione (vedi Recorder.t0)."""
    marks = []
    time.sleep(LEAD_S)
    for chord in seq:
        t = time.monotonic()
        for n in chord:
            on(n)
        time.sleep(hold)
        for n in chord:
            off(n)
        marks.append(t)
        time.sleep(gap)
    return marks


def take(outdir, name, ports, on, off, seq=NOTE_SEQ, hold=HOLD_S, gap=GAP_S):
    path = os.path.join(outdir, name + '.wav')
    rec = Recorder(path, ports)
    marks = play(on, off, seq, hold, gap)
    done = rec.finish()
    meta = {'name': name, 'notes': seq, 'hold': hold, 'starts': [round(m - rec.t0, 3) for m in marks], 'matrec': done}
    with open(os.path.join(outdir, name + '.json'), 'w') as f:
        json.dump(meta, f)
    log('  ', name, done)


def midi_player(port, channel=0):
    import mido
    on = lambda n: port.send(mido.Message('note_on', channel=channel, note=n, velocity=VEL))
    off = lambda n: port.send(mido.Message('note_off', channel=channel, note=n, velocity=0))
    return on, off


def cc(port, pairs, channel=0):
    import mido
    for c, v in pairs:
        port.send(mido.Message('control_change', channel=channel, control=c, value=v))
        time.sleep(0.003)


# ---- un motore alla volta -----------------------------------------------------------------------------------------
def rec_fluid(outdir):
    procs = [start(['fluidsynth'] + FLUID_ARGS + [SF2], 'fluid', stdin=subprocess.PIPE)]
    sh = procs[0].stdin

    def say(cmd):
        sh.write((cmd + '\n').encode())
        sh.flush()
    try:
        ports = wait_ports('FluidMeas', procs)
        time.sleep(2.0)
        for ch in (0, 9):
            say('cc %d 7 %d' % (ch, VOL))
            say('cc %d 91 0' % ch)
            say('cc %d 93 0' % ch)
        for prog in FLUID_PROGRAMS:
            say('prog 0 %d' % prog)
            time.sleep(1.0)              # caricamento dinamico dei campioni
            take(outdir, 'fluid_p%03d' % prog, ports, lambda n: say('noteon 0 %d %d' % (n, VEL)),
                 lambda n: say('noteoff 0 %d' % n))
        take(outdir, 'drums_gm', ports, lambda n: say('noteon 9 %d %d' % (n, VEL)), lambda n: say('noteoff 9 %d' % n),
             seq=DRUM_SEQ, hold=DRUM_HOLD_S, gap=DRUM_GAP_S)
        say('quit')
    finally:
        stop(procs)


def rec_kits(outdir):
    """Kit del canale 10 (drum_kits.KITS): uno per volta in una FluidSynth a parte, sul canale 9 come nell'app."""
    import drum_kits
    todo = [('gm0', SF2, 128, 0), ('gmjazz', SF2, 128, 32)] + \
           [(k, os.path.join(os.environ['LEVELS_KIT_DIR'], drum_kits.KITS[k]['file']) if os.environ.get('LEVELS_KIT_DIR')
            else drum_kits.kit_path(os.path.dirname(SF2), k), drum_kits.KIT_BANK, drum_kits.KIT_PROGRAM) for k in drum_kits.KITS]
    for kid, path, bank, prog in todo:
        procs = [start(['fluidsynth'] + FLUID_ARGS + [path], 'kit-' + kid, stdin=subprocess.PIPE)]
        sh = procs[0].stdin

        def say(cmd):
            sh.write((cmd + '\n').encode())
            sh.flush()
        try:
            ports = wait_ports('FluidMeas', procs)
            time.sleep(2.0)
            say('select 9 1 %d %d' % (bank, prog))
            say('cc 9 7 %d' % VOL)
            say('cc 9 91 0')
            say('cc 9 93 0')
            for n in (36, 38, 42, 49):         # carica i campioni prima di registrare (caricamento dinamico)
                say('noteon 9 %d 100' % n)
                time.sleep(1.0)
                say('noteoff 9 %d' % n)
            time.sleep(3.0)
            take(outdir, 'drums_%s' % kid, ports, lambda n: say('noteon 9 %d %d' % (n, VEL)),
                 lambda n: say('noteoff 9 %d' % n), seq=DRUM_SEQ, hold=DRUM_HOLD_S, gap=DRUM_GAP_S)
            say('quit')
        finally:
            stop(procs)


def rec_amsynth(outdir):
    import engines, amsynth_params, amsynth_bank
    argv = engines._amsynth_argv()
    argv[argv.index('-n') + 1] = 'AmsMeas'
    procs = [start(argv, 'amsynth')]
    try:
        ports = wait_ports('AmsMeas', procs)
        port = midi_out('AmsMeas', 'MIDI IN')
        on, off = midi_player(port)
        factory = amsynth_bank.read()
        presets = [('init', amsynth_params.defaults())] + \
                  [(p['id'], p['values']) for p in factory if p['id'] in ('f0', 'f3', 'f7', 'f12', 'f20')]
        for pid, values in presets:
            cc(port, amsynth_params.all_messages(values) + [(7, VOL)])
            time.sleep(0.5)
            take(outdir, 'amsynth_%s' % pid, ports, on, off)
        port.close()
    finally:
        stop(procs)


def rec_cc_engine(outdir, key, client, params, presets, extra_argv=()):
    import engines
    procs = [start([engines.BINARIES[key]] + list(extra_argv), key)]
    try:
        ports = wait_ports(client, procs)
        port = midi_out(client, client)
        on, off = midi_player(port)
        for pid in presets:
            p = params.preset(pid)
            cc(port, params.all_messages(p['values']) + [(7, VOL)])
            time.sleep(0.5)
            take(outdir, '%s_%s' % (key, pid), ports, on, off)
        port.close()
    finally:
        stop(procs)


def rec_epiano(outdir):
    import epiano_params
    rec_cc_engine(outdir, 'epiano', 'EPiano', epiano_params, [p['id'] for p in epiano_params.PRESETS])


def rec_solina(outdir):
    import solina_params
    rec_cc_engine(outdir, 'solina', 'Solina', solina_params, [p['id'] for p in solina_params.PRESETS])


def rec_mellotron(outdir):
    import mellotron_params
    rec_cc_engine(outdir, 'mellotron', 'Mellotron', mellotron_params, [p['id'] for p in mellotron_params.PRESETS])


def rec_cguitar(outdir):
    import guitar_params
    g = guitar_params.CLASSICAL
    rec_cc_engine(outdir, 'cguitar', 'Classica', g, [p['id'] for p in g.PRESETS][:4], ['--model', 'classical'])


def rec_dx7(outdir):
    import engines, dx7_params, dx7_banks, mido
    procs = [start([engines.BINARIES['dx7']], 'dx7')]
    try:
        ports = wait_ports('DX7', procs)
        port = midi_out('DX7', 'DX7')
        on, off = midi_player(port)
        banks = dx7_banks.Banks(dx7_banks.BANKS_DIR)
        cc(port, dx7_params.all_messages(dx7_params.defaults()) + [(7, VOL)])
        for idx in (10, 0, 2, 14, 20):
            port.send(mido.Message('sysex', data=dx7_banks.voice_sysex_data(banks.voice('rom1a', idx))))
            time.sleep(0.5)
            take(outdir, 'dx7_rom1a_%02d' % idx, ports, on, off)
        port.close()
    finally:
        stop(procs)


def rec_mug73(outdir):
    import engines, mug73_link, mido
    d = os.path.dirname(engines.BINARIES['mug73'])
    procs = [start([engines.BINARIES['mug73'], '--backend', 'jack', '--presets', d + '/mug73-presets.json',
                    '--user-presets', d + '/mug73-user.json'], 'mug73')]
    try:
        ports = wait_ports('Mug-73', procs)
        port = midi_out('Mug-73', 'Mug-73')
        on, off = midi_player(port)
        s = socket.create_connection((mug73_link.HOST, mug73_link.PORT), timeout=5)
        s.sendall((json.dumps({'t': 'out', 'gain': mug73_link.out_gain(0.9)}) + '\n').encode())
        s.recv(65536)
        for prog in (0, 10, 40, 80, 120):
            port.send(mido.Message('program_change', channel=0, program=prog))
            time.sleep(0.8)
            cc(port, [(7, VOL)])
            time.sleep(0.3)
            take(outdir, 'mug73_p%03d' % prog, ports, on, off)
        s.close()
        port.close()
    finally:
        stop(procs)


def rec_organ(outdir):
    import organ_link, mido
    if organ_link._pids():
        log('   organo gia\' acceso dall\'app: salto (non si tocca)')
        return
    procs = [start(['a2jmidid', '-e'], 'a2j')]
    try:
        time.sleep(2.0)
        procs.append(start([organ_link.binary(), 'midi.port=' + organ_link.MIDI_PORT_RE,
                            'jack.out.left=' + NOWHERE, 'jack.out.right=' + NOWHERE], 'organ'))
        ports = [p for p in wait_ports('setBfree', procs) if 'out' in p.lower() or 'left' in p or 'right' in p]
        time.sleep(1.5)
        port = midi_out('Midi Through', 'Midi Through Port-0')
        on, off = midi_player(port)
        cc(port, [(7, VOL)])
        for prog in (0, 1, 2, 3):
            port.send(mido.Message('program_change', channel=0, program=prog))
            time.sleep(0.8)
            cc(port, [(7, VOL)])
            take(outdir, 'organ_p%d' % prog, ports, on, off)
        port.close()
    finally:
        stop(procs)


def rec_matdrum(outdir):
    """Matdrum, kit per kit, suono Naturale (nessun effetto): da confrontare con drums_<kit> (lo stesso kit su
    FluidSynth). Istanza a parte (client MatdrumMeas) non collegata alle uscite."""
    import engines, matdrum_link, matdrum_params, mido
    for k in matdrum_link.kits():
        procs = [start([engines.BINARIES['matdrum'], '--kits', matdrum_link.KITS_DIR, '--client', 'MatdrumMeas',
                        '--program', str(k['index'])], 'matdrum-' + k['id'])]
        try:
            ports = wait_ports('MatdrumMeas', procs)
            port = midi_out('MatdrumMeas', 'MatdrumMeas')
            values = dict(matdrum_params.defaults(), kit=k['index'])
            for kind, data in matdrum_link.all_messages(values):
                port.send(mido.Message('program_change', program=data) if kind == 'program'
                          else mido.Message('sysex', data=data))
                time.sleep(0.005)
            port.send(mido.Message('control_change', control=7, value=VOL))
            time.sleep(2.0)                     # il kit nuovo arriva dal thread principale
            on, off = midi_player(port)
            take(outdir, 'matdrum_%s' % k['id'], ports, on, off, seq=DRUM_SEQ, hold=DRUM_HOLD_S, gap=DRUM_GAP_S)
            port.close()
        finally:
            stop(procs)


RECORDERS = {'fluid': rec_fluid, 'matdrum': rec_matdrum, 'kits': rec_kits, 'amsynth': rec_amsynth, 'mug73': rec_mug73, 'epiano': rec_epiano,
             'solina': rec_solina, 'mellotron': rec_mellotron, 'dx7': rec_dx7, 'cguitar': rec_cguitar, 'organ': rec_organ}
BUSY = {'mug73': 'mug73d', 'epiano': 'epianod', 'solina': 'solinad', 'mellotron': 'mellotrond', 'dx7': 'dx7d', 'cguitar': 'guitard'}


def running(comm):
    for d in os.listdir('/proc'):
        if d.isdigit():
            try:
                with open('/proc/%s/comm' % d) as f:
                    if f.read().strip() == comm:
                        return True
            except OSError:
                pass
    return False


def cmd_record(a):
    sys.path.insert(0, os.getcwd())          # i moduli di matsynth_web
    os.makedirs(a.out, exist_ok=True)
    keys = a.engines.split(',') if a.engines else list(RECORDERS)
    for k in keys:
        if k in BUSY and running(BUSY[k]):
            log(k, ': gia\' acceso dall\'app, salto (non si tocca il motore dal vivo)')
            continue
        log(k)
        t = time.monotonic()
        try:
            RECORDERS[k](a.out)
        except Exception as e:
            log('   ERRORE', k, e)
        log('   %.0f s' % (time.monotonic() - t))


# ---- analisi (PC) ---------------------------------------------------------------------------------------------------
def cmd_analyze(a):
    import numpy as np
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import fxtune
    import wave
    rows = []
    for fn in sorted(os.listdir(a.dir)):
        if not fn.endswith('.json'):
            continue
        meta = json.load(open(os.path.join(a.dir, fn)))
        with wave.open(os.path.join(a.dir, meta['name'] + '.wav')) as w:
            sr = w.getframerate()
            x = np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').astype(np.float64).reshape(-1, 2) / 32768.0
        win = int(0.05 * sr)
        p = (x ** 2).mean(axis=1)
        notes = []
        for st in meta['starts']:
            i0, i1 = int(st * sr), min(len(x), int((st + meta['hold'] + 0.5) * sr))
            seg = p[i0:i1]
            if len(seg) < win:
                continue
            c = np.convolve(seg, np.ones(win) / win, mode='valid')
            notes.append(float(10 * np.log10(max(c.max(), 1e-20))))
        try:
            lu = fxtune.lufs(x, sr)
        except TypeError:
            lu = fxtune.lufs(x)
        rows.append({'take': meta['name'], 'engine': meta['name'].split('_')[0], 'notes_db': [round(v, 1) for v in notes],
                     'median_db': round(float(np.median(notes)), 1) if notes else None, 'lufs': round(float(lu), 1),
                     'peak_db': round(float(20 * np.log10(max(np.abs(x).max(), 1e-10))), 1)})
    eng = {}
    for r in rows:
        eng.setdefault(r['engine'], []).append(r)
    summary = {}
    for e, rs in eng.items():
        allnotes = [v for r in rs for v in r['notes_db']]
        summary[e] = {'median_db': round(float(np.median(allnotes)), 1), 'lufs_median': round(float(np.median([r['lufs'] for r in rs])), 1),
                      'peak_max': max(r['peak_db'] for r in rs), 'takes': len(rs)}
    ref = summary.get('fluid', {}).get('median_db')
    for e in sorted(summary, key=lambda k: -summary[k]['median_db']):
        s = summary[e]
        d = '' if ref is None else '%+.1f' % (s['median_db'] - ref)
        print('%-8s median %6.1f dB  diff %6s  LUFS %6.1f  peak %6.1f  (%d take)' %
              (e, s['median_db'], d, s['lufs_median'], s['peak_max'], s['takes']))
    for r in rows:
        print('   %-18s %s  LUFS %5.1f peak %5.1f' % (r['take'], r['notes_db'], r['lufs'], r['peak_db']))
    if a.json:
        json.dump({'rows': rows, 'summary': summary}, open(a.json, 'w'), indent=1)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('record')
    r.add_argument('--out', required=True)
    r.add_argument('--engines', default='')
    z = sub.add_parser('analyze')
    z.add_argument('dir')
    z.add_argument('--json')
    a = ap.parse_args()
    {'record': cmd_record, 'analyze': cmd_analyze}[a.cmd](a)


if __name__ == '__main__':
    main()
