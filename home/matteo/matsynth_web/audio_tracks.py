"""Tracce audio del sequencer: modello, operazioni sulle clip e comando di matape (home/matteo/mateq/matape.c).

Le tracce audio (al massimo MAX_TRACKS) sono separate dalle 16 tracce MIDI, che sono legate ai canali; in Studio
e nelle richieste delle clip hanno il numero AUDIO_BASE + id. Ogni traccia ha piu' CLIP: un tratto di un file WAV
messo sulla timeline.

    {'id', 'file', 'name', 'channels', 'file_s', 'start_s', 'offset_s', 'dur_s'}

Le posizioni sono in SECONDI: l'audio non segue il BPM da solo, e cosi' due meta' di un taglio restano attaccate
anche se il tempo cambia. L'interfaccia le converte in battiti con la tempo map (tempo_map.py). Un cambio di tempo
puo' lasciarle dove sono, agganciarle alla battuta (anchor_clips) o adattarle (warp_plan / stretch_clips: sox le
rende a tratti, un file per catena). Su una traccia le clip non si
sovrappongono: quella che arriva (spostata, incollata, registrata) toglie il pezzo che copre.

Niente tocca i file: tagliare e dividere cambia solo questi numeri, quindi si annulla. I file stanno in una
cartella comune e li toglie `cleanup` quando nessun progetto, annulla o appunto li nomina piu'. Le liste di clip
e le tracce si SOSTITUISCONO, non si modificano in place (gli snapshot dell'annulla le condividono).

L'audio lo suona e lo registra matape, un client JACK che gira solo quando serve (una clip o una traccia armata).
AudioEngine lo tiene allineato al contenuto (sync) e al trasporto (prepare/play/stop); il disco lo usa matape,
Python non vede i campioni. Dipendenze iniettate: provato in tests/test_audio_tracks.py senza JACK e matape.
"""

import beat_click
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time

import eq_link
import peq_link
import mixer_link

MAX_TRACKS = 8
AUDIO_BASE = 16                 # numero di traccia di Studio = AUDIO_BASE + id
MAX_CLIPS = 64                  # per traccia (come TAPE_CLIPS in tape.h)
FILE_RE = re.compile(r'^[0-9a-f]{32}\.wav$')
MAX_NAME = 32
MAX_CLIP_NAME = 64
MAX_SECONDS = 4 * 3600
MIN_CLIP_S = 0.02
JOIN_S = 0.002                  # tolleranza di "contigui" (Unisci)
UNITY_VOLUME = 100              # 0..127 come i volumi MIDI; 100 = il file com'e'
TRACK_KEYS = ('id', 'name', 'volume', 'mute', 'solo', 'clips')
CLIP_KEYS = ('id', 'file', 'name', 'channels', 'file_s', 'start_s', 'offset_s', 'dur_s')
OPTIONAL_KEYS = ('eq', 'peq', 'sends', 'input', 'output')  # eq: {'low', 'mid', 'high'} in dB, manca se la traccia e' piatta; peq: 18 valori 0..1 (peq_link.py), se c'e' vale al posto di eq; sends: {fx_id: 0..1} verso i ritorni (mixer_link), manca se vuoto
EDITABLE = ('name', 'volume', 'mute', 'solo', 'eq', 'peq', 'sends', 'input', 'output')
FLAT_EQ = (0, 0, 0)

READY_TIMEOUT = 5.0
RETRY_AFTER = 10.0              # dopo un avvio fallito non si riprova a ogni cambio di stato
LEAD = 0.03                     # anticipo con cui si chiede di partire, a buffer pronto
ARM_TIMEOUT = 1.5               # attesa massima del buffer (0,41 s con 8 tracce non in cache sul Pi)
RECORD_TIMEOUT = 10.0           # attesa della chiusura del file registrato


# ══════════════════ Parte pura ══════════════════

def new_track(slot):
    return {'id': slot, 'name': f'Audio {slot + 1}', 'volume': UNITY_VOLUME, 'mute': False, 'solo': False,
            'clips': []}


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float('inf')


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


MAX_IO = 64                          # canali della scheda ammessi (come jack_routes.MAX_OUTPUTS)


def valid_input(v):
    """Ingresso della traccia: [n] mono oppure [n, n+1] stereo. Manca se usa quello generale (Impostazioni)."""
    return (isinstance(v, list) and 1 <= len(v) <= 2 and all(_is_int(n) and 1 <= n <= MAX_IO for n in v)
            and (len(v) == 1 or v[1] == v[0] + 1))


def valid_output(v):
    """Uscita della traccia: coppia "a,a+1" con a dispari. Manca se la traccia esce nel mix (collegamenti di matape)."""
    m = re.match(r'^(\d{1,2}),(\d{1,2})$', v) if isinstance(v, str) else None
    return bool(m) and int(m.group(1)) % 2 == 1 and int(m.group(2)) == int(m.group(1)) + 1 and int(m.group(2)) <= MAX_IO


def invalid_clip(clip):
    """Nome del primo campo non valido di una clip, o None."""
    if not isinstance(clip, dict) or set(clip) != set(CLIP_KEYS):
        return 'chiavi'
    checks = {
        'id': lambda v: _is_int(v) and 1 <= v <= 65535,
        'file': lambda v: isinstance(v, str) and bool(FILE_RE.match(v)),
        'name': lambda v: isinstance(v, str) and len(v) <= MAX_CLIP_NAME,
        'channels': lambda v: _is_int(v) and v in (1, 2),
        'file_s': lambda v: _is_num(v) and 0 < v <= MAX_SECONDS,
        'start_s': lambda v: _is_num(v) and 0 <= v <= MAX_SECONDS,
        'offset_s': lambda v: _is_num(v) and 0 <= v <= MAX_SECONDS,
        'dur_s': lambda v: _is_num(v) and 0 < v <= MAX_SECONDS,
    }
    for key in CLIP_KEYS:
        if not checks[key](clip[key]):
            return key
    if clip['offset_s'] + clip['dur_s'] > clip['file_s'] + 0.01:
        return 'dur_s'
    return None


def merge_eq(old, change):
    """EQ di una traccia dopo `change` (anche solo alcune bande) -> dict completo, o None se non valido."""
    if not isinstance(change, dict) or not change or set(change) - set(eq_link.BANDS):
        return None
    out = dict(old or dict.fromkeys(eq_link.BANDS, 0))
    for band, value in change.items():
        out[band] = eq_link.db_value(value)
        if out[band] is None:
            return None
    return out


def _valid_eq(eq):
    return isinstance(eq, dict) and set(eq) == set(eq_link.BANDS) and None not in map(eq_link.db_value, eq.values())


def _valid_peq(v):
    return isinstance(v, list) and len(v) == peq_link.NP and peq_link.clean(v) is not None


def eq_spec(t):
    """EQ della traccia per matape: 18 valori (peq) se c'e' `peq`, altrimenti (bassi, medi, alti) in dB, o None se piatta."""
    if t.get('peq'):
        return tuple(t['peq'])
    eq = t.get('eq')
    return tuple(eq[b] for b in eq_link.BANDS) if eq else None


def invalid_field(track):
    """Nome del primo campo non valido di una traccia (clip comprese), o None."""
    if not isinstance(track, dict) or set(track) - set(OPTIONAL_KEYS) != set(TRACK_KEYS):
        return 'chiavi'
    checks = {
        'id': lambda v: _is_int(v) and 0 <= v < MAX_TRACKS,
        'name': lambda v: isinstance(v, str) and 1 <= len(v) <= MAX_NAME,
        'volume': lambda v: _is_int(v) and 0 <= v <= 127,
        'mute': lambda v: isinstance(v, bool),
        'solo': lambda v: isinstance(v, bool),
        'clips': lambda v: isinstance(v, list) and len(v) <= MAX_CLIPS,
    }
    for key in TRACK_KEYS:
        if not checks[key](track[key]):
            return key
    if 'eq' in track and not _valid_eq(track['eq']):
        return 'eq'
    if 'peq' in track and not _valid_peq(track['peq']):
        return 'peq'
    if 'sends' in track and not mixer_link.valid_stored(track['sends']):
        return 'sends'
    if 'input' in track and not valid_input(track['input']):
        return 'input'
    if 'output' in track and not valid_output(track['output']):
        return 'output'
    for i, clip in enumerate(track['clips']):
        bad = invalid_clip(clip)
        if bad:
            return f'clips.{i}.{bad}'
    return None


def end_of(clip):
    return clip['start_s'] + clip['dur_s']


def _round(clip):
    for key in ('file_s', 'start_s', 'offset_s', 'dur_s'):
        clip[key] = round(float(clip[key]), 6)
    return clip


def piece(clip, a, b):
    """Il tratto della clip compreso fra i secondi a e b della timeline (clip nuova, stesso id), o None."""
    lo, hi = max(a, clip['start_s']), min(b, end_of(clip))
    if hi - lo < MIN_CLIP_S:
        return None
    return _round(dict(clip, start_s=lo, offset_s=clip['offset_s'] + (lo - clip['start_s']), dur_s=hi - lo))


def ordered(clips):
    return sorted(clips, key=lambda c: (c['start_s'], c['id']))


def carve(clips, a, b, new_id):
    """Le clip senza il tratto [a, b): chi sta a cavallo si accorcia; chi lo contiene si divide in due (la seconda
    meta' prende un id da `new_id()`)."""
    out = []
    for c in clips:
        if end_of(c) <= a + 1e-6 or c['start_s'] >= b - 1e-6:
            out.append(c)
            continue
        left, right = piece(c, c['start_s'], a), piece(c, b, end_of(c))
        if left:
            out.append(left)
        if right:
            out.append(dict(right, id=new_id()) if left else right)
    return ordered(out)


def place(clips, incoming, new_id):
    """Mette le clip `incoming` togliendo quello che coprono."""
    out = list(clips)
    for c in incoming:
        out = carve(out, c['start_s'], end_of(c), new_id)
    return ordered(out + list(incoming))


def free_start(clips, wanted, dur):
    """Dove mettere un file caricato senza coprire niente: a `wanted` se c'e' posto, altrimenti dopo l'ultima clip."""
    if all(end_of(c) <= wanted + 1e-6 or c['start_s'] >= wanted + dur - 1e-6 for c in clips):
        return wanted
    return max(end_of(c) for c in clips)


def can_join(a, b):
    """b continua a (stesso file, attaccate sulla timeline e nel file)?"""
    return (a['file'] == b['file'] and abs(end_of(a) - b['start_s']) <= JOIN_S
            and abs(a['offset_s'] + a['dur_s'] - b['offset_s']) <= JOIN_S)


def end_seconds(tracks):
    """Fine dell'ultima clip (0 se non ce ne sono). Conta anche le tracce mute."""
    return max([end_of(c) for t in tracks for c in t['clips']] or [0.0])


def gain(track, any_solo=False):
    """Guadagno lineare per matape. Con un solo acceso (MIDI o audio) suona solo chi e' in solo."""
    audible = track['solo'] if any_solo else not track['mute']
    return (track['volume'] / UNITY_VOLUME) ** 2 if audible else 0.0


def desired(tracks, any_solo, directory):
    """-> {traccia: (clip, guadagno[, eq])}, clip = ((percorso, inizio, punto_nel_file, durata), ...) con file
    presente; eq = (bassi, medi, alti) in dB, solo se la traccia non e' piatta."""
    out = {}
    for t in tracks:
        clips = tuple((os.path.join(directory, c['file']), c['start_s'], c['offset_s'], c['dur_s'])
                      for c in t['clips'] if os.path.isfile(os.path.join(directory, c['file'])))
        if clips:
            eq = eq_spec(t)
            out[t['id']] = (clips, round(gain(t, any_solo), 4)) + ((eq,) if eq else ())
    return out


def chains(clips):
    """Le clip di una traccia in CATENE: clip che si continuano nel file e sulla timeline (i pezzi di un taglio).
    Al cambio di tempo una catena si rende in un file solo, cosi' i pezzi restano contigui (Unisci funziona)."""
    out = []
    for c in ordered(clips):
        if out and can_join(out[-1][-1], c):
            out[-1].append(c)
        else:
            out.append([c])
    return out


def warp_plan(chain, m0, m1):
    """Come portare una catena dalla tempo map m0 alla m1 restando sulle sue battute (inizio E fine).
    -> (inizio nuovo, durata nuova, tratti) con tratti = ((da, a, r), ...) in secondi nel file e r = BPM nuovo /
    BPM vecchio del tratto (r > 1: piu' veloce, piu' corto). Il tratto finisce dove cambia il tempo, vecchio o nuovo;
    tratti vicini con lo stesso r sono uniti."""
    s0, s1 = chain[0]['start_s'], end_of(chain[-1])
    f0 = chain[0]['offset_s']
    b0, b1 = m0.s2b(s0), m0.s2b(s1)
    bounds = [b0] + sorted(set(m0.breaks(b0, b1)) | set(m1.breaks(b0, b1))) + [b1]
    pieces = []
    for ba, bb in zip(bounds, bounds[1:]):
        fa, fb = f0 + m0.b2s(ba) - s0, f0 + m0.b2s(bb) - s0
        if fb - fa < 1e-6:
            continue
        mid = (ba + bb) / 2
        r = round(m1.bpm_at(mid) / m0.bpm_at(mid), 9)
        if pieces and pieces[-1][2] == r:
            pieces[-1] = (pieces[-1][0], fb, r)
        else:
            pieces.append((fa, fb, r))
    start = m1.b2s(b0)
    return round(start, 6), round(m1.b2s(b1) - start, 6), tuple((round(a, 6), round(b, 6), r) for a, b, r in pieces)


def render_key(chain, pieces):
    """Chiave di un file da rendere: catene uguali (stesso file, stessi tratti) si rendono una volta sola."""
    return (chain[0]['file'],) + pieces


def tempo_renders(tracks, m0, m1):
    """{chiave: (file, tratti)} dei file da rendere per passare da m0 a m1 (vuoto se basta spostare le clip)."""
    out = {}
    for t in tracks:
        for chain in chains(t['clips']):
            _start, _dur, pieces = warp_plan(chain, m0, m1)
            if any(r != 1 for _a, _b, r in pieces):
                out.setdefault(render_key(chain, pieces), (chain[0]['file'], pieces))
    return out


def stretch_clips(clips, m0, m1, rendered):
    """Le clip di una traccia sulla tempo map m1: ogni clip resta con inizio e fine sulle sue battute. Le catene
    tutte a r = 1 si spostano soltanto; le altre puntano al file reso (`rendered[chiave]` = (file, canali, secondi)),
    che comincia dove comincia la catena."""
    out = []
    for chain in chains(clips):
        start, _dur, pieces = warp_plan(chain, m0, m1)
        if all(r == 1 for _a, _b, r in pieces):
            out += [_round(dict(c, start_s=max(0.0, m1.b2s(m0.s2b(c['start_s']))))) for c in chain]
            continue
        file, channels, seconds = rendered[render_key(chain, pieces)]
        for c in chain:
            a = m1.b2s(m0.s2b(c['start_s']))
            b = m1.b2s(m0.s2b(end_of(c)))
            offset = min(max(0.0, a - start), seconds)
            out.append(_round(dict(c, file=file, channels=channels, file_s=seconds, start_s=max(0.0, a),
                                   offset_s=offset, dur_s=min(b - a, seconds - offset))))
    return ordered(out)


def anchor_clips(clips, m0, m1):
    """Le clip agganciate alla battuta: ogni clip parte sulla battuta di prima con la tempo map m1, durata e file
    uguali (l'audio non si stira). Chi finisce oltre l'inizio della successiva si accorcia; sotto MIN_CLIP_S sparisce."""
    moved = ordered([_round(dict(c, start_s=max(0.0, m1.b2s(m0.s2b(c['start_s']))))) for c in clips])
    out = []
    for i, c in enumerate(moved):
        if i + 1 < len(moved) and end_of(c) > moved[i + 1]['start_s'] + 1e-6:
            c = piece(c, c['start_s'], moved[i + 1]['start_s'])
        if c:
            out.append(c)
    return out


def take_position(start_s, frames, latency, rate, correction_ms=0):
    """Dove va la clip appena registrata. `start_s`: posizione da cui si e' suonato; i campioni arrivano in
    ritardo di `latency` fotogrammi (uscita + ingresso) piu' la correzione. -> (start_s, offset_s, dur_s) o None."""
    total = frames / rate
    at = start_s - latency / rate - correction_ms / 1000.0
    skip = max(0.0, -at)
    if total - skip < MIN_CLIP_S:
        return None
    return round(at + skip, 6), round(skip, 6), round(total - skip, 6)


def cleanup(directory, referenced, min_age=0.0, now=None):
    """Cancella i WAV (e i loro picchi) che nessuno nomina piu' e che hanno almeno `min_age` secondi: una ripresa
    non ancora salvata, dopo un riavvio o un guasto, non la nomina nessuno ma non va persa. -> nomi cancellati."""
    now = time.time() if now is None else now
    removed = []
    if not os.path.isdir(directory):
        return removed
    for name in os.listdir(directory):
        if FILE_RE.match(name) and name not in referenced:
            try:
                if min_age and now - os.path.getmtime(os.path.join(directory, name)) < min_age:
                    continue
                os.remove(os.path.join(directory, name))
                removed.append(name)
                if os.path.exists(os.path.join(directory, name + '.peaks')):
                    os.remove(os.path.join(directory, name + '.peaks'))
            except OSError as e:
                print(f'[audio_tracks] file non rimosso {name}: {e}')
    return removed


# ══════════════════ Motore (matape) ══════════════════

class AudioEngine:
    """Il processo matape, tenuto allineato a quello che il DAW vuole suonare e registrare.

    `binary` e' una funzione; `on_start()` e' chiamata quando matape e' pronto (collega uscite e ingresso). I metodi
    si possono chiamare da piu' thread e non sollevano: un guasto dell'audio non deve fermare il MIDI. Mentre suona
    si mandano solo volumi ed EQ: cambiare le clip fermerebbe la riproduzione, il resto si applica a trasporto fermo."""

    click_wanted = False                            # il click deve uscire da matape: resta acceso
    click_cfg = (1.0, 0)                            # (volume, suono)
    has_click = False                               # il matape installato ha l'uscita "click"
    # Send per traccia verso i ritorni di matfx (mixer_link): quanti bus ausiliari servono e il livello di ogni
    # (traccia, bus), post-fader. Li imposta app.py; sopravvivono a un riavvio di matape (sync li rimanda).
    aux_wanted = 0
    sends_wanted = None                             # {(traccia, bus): 0..1}
    on_aux = None                                   # chiamata (senza argomenti) quando i bus di matape sono registrati
    # Uscite dirette: tracce (bit i = traccia i) che escono dalle porte matape:t<i>_L/R invece che nel mix, per passare
    # da effetti solo loro (fx_link.separate_tracks). Le imposta app.py.
    direct_wanted = 0
    on_direct = None                                # chiamata quando le porte dirette sono registrate

    def __init__(self, binary, spawn=subprocess.Popen, on_start=None, clock=time.monotonic):
        self._binary, self._spawn, self._on_start, self._clock = binary, spawn, on_start, clock
        self._lock = threading.RLock()
        self._ack = threading.Condition()           # le conferme di matape ("armed", "recorded")
        self._proc = None
        self._failed_at = None
        self.error = None
        self.underruns = 0
        self.level = 0.0                            # picco dell'ingresso (0..1) mentre una traccia e' armata
        self.on_level = None
        self.playing = False
        self.recording = None                       # percorso del file in registrazione
        self._forget()

    def _forget(self):
        self._clips, self._gains, self._loop, self._armed = {}, {}, (0.0, 0.0), None
        self._eqs = {}
        self._aux_sent = 0                          # matape parte senza bus ausiliari
        self._aux_acked = 0
        self._direct_sent = 0                       # matape parte senza uscite dirette
        self._direct_acked = 0
        self._sends_sent = {}
        self._monitor = False
        self._click_sent = (1.0, 0)                 # matape parte cosi'
        with self._ack:
            self._arms_sent = self._arms_done = 0
            self._recorded = None
            self._ack.notify_all()

    # ── processo ──

    def alive(self):
        return self._proc is not None and self._proc.poll() is None

    def _send(self, line):
        try:
            self._proc.stdin.write(line + '\n')
            self._proc.stdin.flush()
            return True
        except (OSError, ValueError, AttributeError) as e:
            self.error = f'matape non risponde: {e}'
            self._kill()
            return False

    def _start(self):
        if self.alive():
            return True
        if self._failed_at is not None and self._clock() - self._failed_at < RETRY_AFTER:
            return False
        self._forget()
        self.playing, self.recording = False, None
        binary = self._binary()
        log = os.path.join(tempfile.gettempdir(), 'matape.log')
        try:
            if not os.path.isfile(binary):
                raise OSError('lettore delle tracce audio (matape) non installato')
            with open(log, 'w', encoding='utf-8') as err:
                proc = self._spawn([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True,
                                   bufsize=1)
            timer = threading.Timer(READY_TIMEOUT, proc.kill)
            timer.start()
            try:
                line = proc.stdout.readline()
            finally:
                timer.cancel()
            if not line.startswith('ready'):
                proc.kill()
                raise OSError(f'matape non partito (JACK spento? vedi {log})')
        except OSError as e:
            self.error = str(e)
            self._failed_at = self._clock()
            print(f'[audio_tracks] {e}')
            return False
        self._proc, self._failed_at, self.error = proc, None, None
        self.has_click = 'click' in line.split()[3:]
        threading.Thread(target=self._read, args=(proc,), daemon=True).start()
        if self._on_start:
            try:
                self._on_start()
            except Exception as e:
                print(f'[audio_tracks] matape non collegato: {e}')
        return True

    def _read(self, proc):
        """Legge lo standard output di matape (se si riempisse, matape si fermerebbe)."""
        try:
            for line in proc.stdout:
                parts = line.split()
                if not parts or proc is not self._proc:
                    continue
                if parts[0] == 'armed':
                    with self._ack:
                        self._arms_done += 1            # matape risponde in ordine: la n-esima e' dell'n-esimo
                        self._ack.notify_all()
                elif parts[0] == 'recorded' and len(parts) >= 6:
                    with self._ack:
                        self._recorded = {'frames': int(parts[1]), 'latency': int(parts[2]), 'rate': int(parts[3]),
                                          'peak': float(parts[4]), 'dropped': int(parts[5])}
                        self._ack.notify_all()
                elif parts[0] == 'aux' and len(parts) >= 2:
                    with self._ack:
                        self._aux_acked = int(parts[1])
                        self._ack.notify_all()
                elif parts[0] == 'direct' and len(parts) >= 2:
                    with self._ack:
                        self._direct_acked = int(parts[1])
                        self._ack.notify_all()
                elif parts[0] == 'level' and len(parts) >= 2:
                    self.level = float(parts[1])
                    if self.on_level:
                        try:
                            self.on_level(self.level)
                        except Exception as e:
                            print(f'[audio_tracks] livello non inviato: {e}')
                elif parts[0] == 'stat' and len(parts) >= 4:
                    self.underruns = int(parts[3])
                elif parts[0] == 'error':
                    self.error = line.strip()
                    print(f'[audio_tracks] {self.error}')
        except (OSError, ValueError):
            pass
        with self._ack:
            self._ack.notify_all()

    def _kill(self):
        proc, self._proc = self._proc, None
        self.playing, self.recording = False, None
        self._forget()
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired) as e:
                print(f'[audio_tracks] matape non terminato: {e}')

    def close(self):
        with self._lock:
            if self.alive():
                try:
                    self._proc.communicate('quit\n', timeout=2)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    pass
            self._kill()

    # ── click (anche a riproduzione ferma: il preconteggio) ──

    def _sync_click(self):
        if self.has_click and self.click_cfg != self._click_sent:
            if self._send(f'clickgain {self.click_cfg[0]:.3f}') and self._send(f'clicksound {self.click_cfg[1]}'):
                self._click_sent = self.click_cfg

    def click_ready(self):
        return self.has_click and self.alive()

    def click(self, at, accent):
        """Un click all'istante `at` (time.monotonic). -> False se matape non puo' suonarlo."""
        with self._lock:
            return self.click_ready() and self._send(f'click {at:.6f} {accent}')

    def click_clear(self):
        with self._lock:
            if self.click_ready():
                self._send('clickclear')

    # ── contenuto e trasporto ──

    def _set_loop(self, loop):
        loop = (round(loop[0], 6), round(loop[1], 6)) if loop else (0.0, 0.0)
        if loop != self._loop and self._send(f'loop {loop[0]:.6f} {loop[1]:.6f}'):
            self._loop, self._armed = loop, None

    def _arm(self, position):
        position = round(max(0.0, position), 6)
        if position != self._armed and self._send(f'arm {position:.6f}'):
            self._armed = position
            with self._ack:
                self._arms_sent += 1

    def sync(self, wanted, position, loop=None, monitor=False):
        """`wanted` come da `desired()`; `monitor`: una traccia e' armata (matape deve girare e misurare
        l'ingresso). Come `monitor_of()` -> (traccia, guadagno, eq, canali) matape fa anche SENTIRE l'ingresso,
        con volume, EQ e send di quella traccia (e quindi con i suoi effetti). Senza niente da fare matape si chiude
        (la sua memoria torna libera)."""
        with self._lock:
            if not wanted and not monitor and not self.recording and not self.click_wanted:
                if self._proc is not None:
                    self.close()
                self.error, self._failed_at = None, None
                return
            if not self._start():
                return
            self._sync_click()
            mon = (monitor[0], monitor[3]) if isinstance(monitor, tuple) else bool(monitor)
            line = f'monitor 1 {mon[0]} {mon[1]}' if isinstance(mon, tuple) else f'monitor {int(mon)}'
            if mon != self._monitor and self._send(line):
                self._monitor = mon
                if not mon:
                    self.level = 0.0
            if not self.playing:
                for slot in sorted(set(self._clips) - set(wanted)):
                    if self._send(f'clear {slot}'):
                        del self._clips[slot]
                        self._armed = None
                for slot, (clips, *_) in sorted(wanted.items()):
                    if self._clips.get(slot) == clips:
                        continue
                    if not self._send(f'clear {slot}'):
                        return
                    for path, start, offset, dur in clips:
                        if not self._send(f'clip {slot} {start:.6f} {offset:.6f} {dur:.6f} {path}'):
                            return
                    self._clips[slot] = clips
                    self._armed = None
            levels = {slot: (g, rest[0] if rest else FLAT_EQ) for slot, (_clips, g, *rest) in wanted.items()}
            if isinstance(monitor, tuple):                  # la traccia armata, anche senza clip
                levels[monitor[0]] = (monitor[1], monitor[2] or FLAT_EQ)
            for slot, (g, eq) in sorted(levels.items()):
                if self._gains.get(slot) != g and self._send(f'gain {slot} {g:.4f}'):
                    self._gains[slot] = g
                # (matape parte con volume 1 ed EQ piatto)
                line = peq_link.command(slot, eq) if len(eq) == peq_link.NP else f'eq {slot} {eq[0]} {eq[1]} {eq[2]}'
                if self._eqs.get(slot, FLAT_EQ) != eq and self._send(line):
                    self._eqs[slot] = eq
            self._sync_sends()
            if not self.playing and self.alive():
                self._set_loop(loop)
                self._arm(position)

    # ── send per traccia verso i ritorni (bus ausiliari di matape) ──

    def _sync_sends(self):
        """Sotto il lock, matape vivo: porta bus e livelli a quelli voluti. I bus prima (`aux n` registra le porte
        e risponde `aux n`), poi i livelli dei soli bus che ci sono. Dopo un cambio di bus avvisa `on_aux` (fuori dal
        lock, in un thread): i collegamenti JACK verso matfx vanno rifatti."""
        if not self.alive():
            return
        if self.direct_wanted != self._direct_sent:
            mask = self.direct_wanted
            if not self._send(f'direct {mask}'):
                return
            self._direct_sent = mask
            hook = self.on_direct
            if hook is not None and mask:
                threading.Thread(target=self._after_direct, args=(hook, mask), daemon=True).start()
        wanted = self.aux_wanted
        if wanted != self._aux_sent:
            if not self._send(f'aux {wanted}'):
                return
            self._aux_sent = wanted
            self._sends_sent = {k: v for k, v in self._sends_sent.items() if k[1] < wanted}    # i bus tolti spariscono
            hook = self.on_aux
            if hook is not None and wanted:
                threading.Thread(target=self._after_aux, args=(hook, wanted), daemon=True).start()
        want = {k: v for k, v in (self.sends_wanted or {}).items() if k[1] < self._aux_sent}
        for key in sorted(set(self._sends_sent) | set(want)):
            lv = round(want.get(key, 0.0), 4)
            if self._sends_sent.get(key, 0.0) != lv:
                if not self._send(f'send {key[0]} {key[1]} {lv:.4f}'):
                    return
                if lv:
                    self._sends_sent[key] = lv
                else:
                    self._sends_sent.pop(key, None)

    def _after_aux(self, hook, n):
        """Aspetta (poco) la conferma `aux n` e avvisa: le porte matape:aux<k> esistono."""
        with self._ack:
            self._ack.wait_for(lambda: self._aux_acked == n or not self.alive(), 2.0)
        try:
            hook()
        except Exception as e:
            print(f'[audio_tracks] bus aux non collegati: {e}')

    def _after_direct(self, hook, mask):
        """Aspetta (poco) la conferma `direct m` e avvisa: le porte matape:t<i> esistono."""
        with self._ack:
            self._ack.wait_for(lambda: self._direct_acked == mask or not self.alive(), 2.0)
        try:
            hook()
        except Exception as e:
            print(f'[audio_tracks] uscite dirette non collegate: {e}')

    def set_direct(self, mask):
        """Tracce con uscita propria (maschera di bit); matape le registra subito se gira (altrimenti alla partenza)."""
        mask = int(mask) & 0xFF
        with self._lock:
            if mask == self.direct_wanted:
                return False
            self.direct_wanted = mask
            self._sync_sends()
            return True

    def set_sends(self, aux, levels):
        """Bus voluti e livelli {(traccia, bus): 0..1}; li manda subito se matape gira (altrimenti alla partenza).
        Durante un trascinamento cambiano solo i livelli: un comando `send` per ogni valore nuovo."""
        with self._lock:
            self.aux_wanted, self.sends_wanted = int(aux), dict(levels)
            self._sync_sends()

    def prepare(self, position, loop=None):
        """Prima di suonare da `position`: aspetta che matape abbia il buffer pronto (conferma "armed", anche di
        una richiesta partita poco prima). -> secondi di anticipo con cui chiedere di partire."""
        with self._lock:
            if not self.alive():
                return 0.0
            self._set_loop(loop)
            self._arm(position)
            proc = self._proc
        with self._ack:
            wanted = self._arms_sent
            if not self._ack.wait_for(lambda: self._arms_done >= wanted or self._proc is not proc, ARM_TIMEOUT):
                print('[audio_tracks] buffer non pronto in tempo: l\'inizio dell\'audio puo\' mancare')
        return LEAD

    def record(self, path, channels):
        """Il prossimo play registra l'ingresso in `path` (canali 1 o 2). -> True se matape c'e'."""
        with self._lock:
            if not self._start():
                return False
            with self._ack:
                self._recorded = None
            if not self._send(f'rec {channels} {path}'):
                return False
            self.recording, self.playing, self._armed = path, False, None      # matape si ferma e va ripreparato
            return True

    def play(self, anchor, position, loop=None):
        """All'istante `anchor` (time.monotonic) suona `position` (secondi sulla timeline)."""
        with self._lock:
            if not self.alive():
                return
            if self.playing:
                self._send('stop')
            self._set_loop(loop)
            if self._send(f'play {anchor:.6f} {max(0.0, position):.6f}'):
                self.playing, self._armed = True, None

    def stop(self):
        """Ferma. Se si stava registrando aspetta il file chiuso -> {'frames', 'latency', 'rate', 'peak',
        'dropped'}, altrimenti None."""
        with self._lock:
            recording, self.recording = self.recording, None
            if (self.playing or recording) and self.alive():
                self._send('stop')
            self.playing = False
            proc = self._proc
        if not recording:
            return None
        with self._ack:
            self._ack.wait_for(lambda: self._recorded is not None or self._proc is not proc or proc.poll() is not None,
                               RECORD_TIMEOUT)
            result, self._recorded = self._recorded, None
        return result


# ══════════════════ Operazioni sul DAW ══════════════════

class AudioTracksMixin:
    """Le tracce audio dentro MultiTrackDAW: usa il suo lock di editing, l'annulla, gli id delle clip, gli appunti
    e il trasporto. app.py imposta `audio_engine` (AudioEngine), `audio_dir`, `audio_input` (-> canali di ingresso
    scelti, 0 = nessuno), `audio_latency_ms` (-> correzione) e `audio_peaks` (calcola i picchi di un file).
    Posizioni e intervalli delle richieste sono in BATTITI: qui si convertono in secondi."""

    audio_engine = None
    audio_dir = None
    audio_input = staticmethod(lambda: 0)
    audio_input_list = staticmethod(lambda: [])     # ingresso generale come lista di canali ([] = nessuno)
    audio_link_input = None                          # funzione(canali): collega l'ingresso della scheda a matape
    audio_latency_ms = staticmethod(lambda: 0)
    audio_peaks = None
    audio_armed = None              # id della traccia audio armata (una alla volta), o None
    audio_notice = None             # ultimo avviso per le pagine: {'n': contatore, 'code', 'message'}
    _audio_take = None              # registrazione in corso: {'track', 'file', 'start_s', 'channels'}
    _audio_clipboard = ((), 0.0)    # (clip con start_s relativo, durata in secondi)

    def _audio_find(self, track_id):
        return next((t for t in self.audio_tracks if t['id'] == track_id), None)

    def _audio_replace(self, track_id, new):
        """Sostituisce (new=None: toglie) senza modificare in place: gli snapshot dell'annulla restano validi."""
        out = [t for t in self.audio_tracks if t['id'] != track_id]
        if new is not None:
            out.append(new)
        self.audio_tracks = sorted(out, key=lambda t: t['id'])

    def _audio_busy(self):
        if self.is_playing or self.is_recording or self.is_counting_in:
            return self._nope('TRANSPORT_ACTIVE', 'Ferma Play/Record prima di cambiare le tracce audio',
                              {'is_playing': self.is_playing, 'is_recording': self.is_recording})
        return False

    def _audio_missing(self, track_id):
        return self._nope('NOT_FOUND', 'Traccia audio inesistente', {'kind': 'audio_track', 'id': track_id})

    # ── tracce ──

    def audio_add_track(self, name=None, expected_revision=None):
        """-> {'id': n, 'channel': AUDIO_BASE + n} o None (last_error)."""
        self.last_error = None
        with self._edit():
            if self._audio_busy() is None or not self.check_revision(expected_revision):
                return None
            used = {t['id'] for t in self.audio_tracks}
            free = [i for i in range(MAX_TRACKS) if i not in used]
            if not free:
                return self._nope('TRACK_LIMIT', f'Ci sono gia\' {MAX_TRACKS} tracce audio: il massimo',
                                  {'max': MAX_TRACKS})
            track = new_track(free[0])
            if isinstance(name, str) and name.strip():
                track['name'] = name.strip()[:MAX_NAME]
            self._push_undo(label='Aggiungi traccia audio')
            self._audio_replace(track['id'], track)
            self._emit_state_change()
        return {'id': track['id'], 'channel': AUDIO_BASE + track['id']}

    def audio_remove_track(self, track_id, expected_revision=None):
        self.last_error = None
        before = self._audible_snapshot()
        with self._edit():
            if self._audio_busy() is None or not self.check_revision(expected_revision):
                return None
            if not self._audio_find(track_id):
                return self._audio_missing(track_id)
            self._push_undo(label='Togli traccia audio')
            self._audio_replace(track_id, None)
            if self.audio_armed == track_id:
                self.audio_armed = None
            self._update_audible()
            self._emit_state_change()
        self._release_silenced(before)
        return True

    def audio_update_track(self, track_id, changes):
        """Nome, volume, muto, solo ed EQ: anche mentre suona, non annullabili (come il muto MIDI). -> traccia o None."""
        self.last_error = None
        if not isinstance(changes, dict) or not changes or set(changes) - set(EDITABLE):
            return self._nope('BAD_REQUEST', f'Campi ammessi: {", ".join(EDITABLE)}', {'field': ''})
        if 'input' in changes and (self.is_recording or self.is_counting_in):
            return self._nope('RECORDING_ACTIVE', "Non si cambia l'ingresso durante la registrazione.")
        before = self._audible_snapshot()
        with self._edit():
            old = self._audio_find(track_id)
            if not old:
                return self._audio_missing(track_id)
            new = dict(old, **changes)
            if 'eq' in changes:
                eq = merge_eq(old.get('eq'), changes['eq'])
                if eq is None:
                    return self._nope('BAD_REQUEST', 'Valore non valido: eq', {'field': 'eq'})
                if any(eq.values()):
                    new['eq'] = eq
                else:
                    del new['eq']                          # piatta: come una traccia senza EQ
            if 'eq' in changes and 'peq' not in changes:
                new.pop('peq', None)                       # i vecchi tre potenziometri tornano a comandare (peq vince su eq)
            if 'peq' in changes:
                if changes['peq'] is None:
                    new.pop('peq', None)                   # torna al vecchio eq a 3 bande
                else:
                    peq = peq_link.clean(changes['peq']) if isinstance(changes['peq'], list) else None
                    if peq is None:
                        return self._nope('BAD_REQUEST', 'Valore non valido: peq', {'field': 'peq'})
                    new['peq'] = peq
            if 'sends' in changes:
                sends, bad_sends = mixer_link.check_sends(changes['sends'])
                if bad_sends:
                    return self._nope('BAD_REQUEST', bad_sends, {'field': 'sends'})
                if sends:
                    new['sends'] = sends
                else:
                    new.pop('sends', None)              # vuoto: come una traccia senza send
            for key in ('input', 'output'):
                if key in changes and changes[key] in (None, [], ''):
                    new.pop(key, None)                  # vuoto: ingresso generale / uscita nel mix
            if isinstance(new['name'], str):
                new['name'] = new['name'].strip()[:MAX_NAME]
            bad = invalid_field(new)
            if bad:
                return self._nope('BAD_REQUEST', f'Valore non valido: {bad}', {'field': bad})
            if new != old:
                self.revision += 1
                self._content_changed()
                self._audio_replace(track_id, new)
                self._update_audible()               # un solo audio zittisce anche il MIDI
                self._emit_state_change()
                if 'input' in changes and track_id == self.audio_armed:
                    if self.input_of(track_id):
                        self._audio_link_input()
                    else:
                        self.audio_armed = None          # niente ingresso, ne' suo ne' generale
        self._release_silenced(before)
        return dict(new)

    def input_of(self, track_id):
        """Canali d'ingresso con cui registra la traccia: il suo, o quello generale. [] = nessuno."""
        t = self._audio_find(track_id)
        if t and 'input' in t:
            return list(t['input'])
        general = list(self.audio_input_list())
        return general or list(range(1, self.audio_input() + 1))    # solo il numero: canali 1.. (come i test)

    def _audio_link_input(self):
        """Porta sull'ingresso della traccia armata i collegamenti JACK (in un thread: JACK puo' farsi attendere)."""
        hook = self.audio_link_input
        if hook is None or self.audio_armed is None:
            return
        channels = self.input_of(self.audio_armed)
        threading.Thread(target=hook, args=(channels,), daemon=True).start()

    def audio_arm(self, track_id, armed=True):
        """Arma (una traccia audio alla volta). Armare richiede un ingresso scelto."""
        self.last_error = None
        if self.is_recording or self.is_counting_in:
            return self._nope('RECORDING_ACTIVE', 'Ferma il Record prima di armare un\'altra traccia')
        if not self._audio_find(track_id):
            return self._audio_missing(track_id)
        if armed and not self.input_of(track_id):
            return self._nope('AUDIO_UNAVAILABLE', 'Scegli prima l\'ingresso di registrazione (della traccia o in Impostazioni > Audio).')
        if armed:
            self.audio_armed = track_id
            self._audio_link_input()
        elif self.audio_armed == track_id:
            self.audio_armed = None
        self._emit_state_change()
        return True

    # ── clip: a trasporto fermo, un livello di annulla ciascuna ──

    def _audio_edit_track(self, track_id, expected_revision):
        """Sotto _edit(): la traccia su cui agire, o None (trasporto, revisione, traccia mancante)."""
        if self._audio_busy() is None or not self.check_revision(expected_revision):
            return None
        return self._audio_find(track_id) or self._audio_missing(track_id)

    def _audio_clip(self, track, clip_id):
        clip = next((c for c in track['clips'] if c['id'] == clip_id), None)
        return clip or self._nope('NOT_FOUND', 'Clip inesistente', {'kind': 'clip', 'id': clip_id})

    def _beats_to_s(self, beat, field='beat'):
        if not _is_num(beat) or beat < 0 or self.tempo.b2s(beat) > MAX_SECONDS:
            return self._nope('BAD_REQUEST', f'{field}: battito non valido', {'field': field})
        return round(self.tempo.b2s(beat), 6)

    def _audio_range(self, start_beat, end_beat):
        a = self._beats_to_s(start_beat, 'start_beat')
        b = None if a is None else self._beats_to_s(end_beat, 'end_beat')
        if b is None:
            return None
        if b <= a:
            return self._nope('BAD_REQUEST', 'Intervallo vuoto', {'field': 'end_beat'})
        return a, b

    def _audio_commit(self, changes, label):
        """Sotto _edit(): applica {traccia: nuove clip} come una sola operazione annullabile. -> False se troppe."""
        if any(len(clips) > MAX_CLIPS for clips in changes.values()):
            self._nope('TRACK_LIMIT', f'Una traccia audio tiene al massimo {MAX_CLIPS} clip', {'max': MAX_CLIPS})
            return False
        self._push_undo(label=label)
        for track_id, clips in changes.items():
            self._audio_replace(track_id, dict(self._audio_find(track_id), clips=ordered(clips)))
        self._emit_state_change()
        return True

    def audio_add_clip(self, track_id, file, name, channels, file_s, beat=0.0):
        """Una clip nuova da un file caricato: non copre niente (si accoda se il posto e' occupato). Ammessa anche
        durante il Play: matape la carica quando si ferma. -> {'new_clip_id'} o None."""
        self.last_error = None
        with self._edit():
            if self.is_recording:
                return self._nope('RECORDING_ACTIVE', 'Ferma il Record prima di caricare un file')
            track = self._audio_find(track_id)
            if not track:
                return self._audio_missing(track_id)
            start = self._beats_to_s(beat)
            if start is None:
                return None
            self.audio_forget_files()                        # il file e' appena arrivato
            clip = {'id': 1, 'file': file, 'name': str(name)[:MAX_CLIP_NAME], 'channels': channels,
                    'file_s': file_s, 'start_s': 0.0, 'offset_s': 0.0, 'dur_s': file_s}
            bad = invalid_clip(clip)
            if bad:
                return self._nope('BAD_REQUEST', f'Valore non valido: {bad}', {'field': bad})
            clip = _round(dict(clip, id=self._alloc_clip_id(), start_s=free_start(track['clips'], start, file_s)))
            if not self._audio_commit({track_id: track['clips'] + [clip]}, 'Carica audio'):
                return None
        return {'new_clip_id': clip['id']}

    def audio_clip_copies(self, track_id, clip_ids):
        """Copie delle clip chieste, in ordine di timeline, o None se la traccia o una clip non ci sono."""
        with self._edit_lock:
            track = self._audio_find(track_id)
            clips = [dict(c) for c in (track['clips'] if track else []) if c['id'] in clip_ids]
            return clips if clips and len(clips) == len(set(clip_ids)) else None

    def audio_apply_fx(self, track_id, results, label):
        """Le clip passano ai file elaborati (audio_fx.py), tutte in un solo livello di annulla. `results`: (clip di
        partenza, file, canali, secondi del file, cambia la durata). Ammessa durante il Play, come il caricamento:
        matape carica il file nuovo quando si ferma. -> {'changed': n} o None."""
        self.last_error = None
        with self._edit():
            if self.is_recording or self.is_counting_in:
                return self._nope('RECORDING_ACTIVE', 'C\'e\' un Record in corso: effetto non applicato, riprova')
            track = self._audio_find(track_id)
            if not track:
                return self._audio_missing(track_id)
            now = {c['id']: c for c in track['clips']}
            if any(now.get(result[0]['id']) != result[0] for result in results):
                return self._nope('REVISION_CONFLICT', 'La clip e\' cambiata durante il calcolo: effetto non applicato')
            done, longer = {}, None
            for before, file, channels, seconds, resized in results:
                file_s = round(min(float(seconds), MAX_SECONDS), 6)
                new = _round(dict(before, file=file, channels=channels, file_s=file_s, offset_s=0.0,
                                  dur_s=file_s if resized else min(before['dur_s'], file_s)))
                bad = invalid_clip(new)
                if bad:
                    return self._nope('BAD_REQUEST', f'Valore non valido: {bad}', {'field': bad})
                done[new['id']] = new
                longer = new if resized else longer
            clips = [done.get(c['id'], c) for c in track['clips']]
            if longer:                                   # una sola: copre quello che ora si trova sotto
                clips = place([c for c in clips if c['id'] != longer['id']], [longer], self._alloc_clip_id)
            self.audio_forget_files()
            if not self._audio_commit({track_id: clips}, label):
                return None
        return {'changed': len(done)}

    def audio_clips_by_track(self):
        """{traccia: clip} cosi' come sono: al cambio di tempo si confrontano prima e dopo il calcolo."""
        with self._edit_lock:
            return {t['id']: t['clips'] for t in self.audio_tracks}

    def audio_tempo_anchored(self, old_map, new_map):
        """Le tracce audio con le clip agganciate alla battuta (anchor_clips), per un cambio di tempo immediato."""
        return [dict(t, clips=anchor_clips(t['clips'], old_map, new_map)) for t in self.audio_tracks]

    def audio_apply_tempo_map(self, old_map, new_map, track_on, before, rendered):
        """A calcolo finito: tempo map nuova e clip adattate insieme, in un solo livello di annulla (che riporta
        anche la map). `before`: le clip all'inizio del calcolo (audio_clips_by_track); `rendered`: {chiave:
        (file reso, canali, secondi)} per ogni chiave di tempo_renders. -> {'bpm', 'tempo', 'changed'} o None."""
        self.last_error = None
        with self._edit():
            if self.is_playing or self.is_recording or self.is_counting_in:
                return self._nope('TRANSPORT_ACTIVE', 'Play o Record partito durante il calcolo: tempo non cambiato,'
                                  ' riprova a trasporto fermo')
            if self.tempo != old_map or {t['id']: t['clips'] for t in self.audio_tracks} != before:
                return self._nope('REVISION_CONFLICT', 'Il brano e\' cambiato durante il calcolo: tempo non cambiato')
            new_tracks, changed = [], 0
            for t in self.audio_tracks:
                clips = stretch_clips(t['clips'], old_map, new_map, rendered)
                for c in clips:
                    bad = invalid_clip(c)
                    if bad:
                        return self._nope('BAD_REQUEST', f'Valore non valido: {bad}', {'field': bad})
                changed += len(clips)
                new_tracks.append(dict(t, clips=clips))
            self._push_undo(transport=True, label='Cambia tempo')
            self.tempo = new_map
            self.tempo_track = bool(track_on)
            self.audio_tracks = new_tracks
            self.audio_forget_files()
            self._emit_state_change()
        print(f'[DAW] Tempo cambiato ({len(new_map)} gradini, BPM {self.bpm}), audio adattato ({changed} clip)')
        return {'bpm': self.bpm, 'tempo': self.tempo_points(), 'changed': changed}

    def audio_move_clip(self, track_id, clip_id, target_beat, target_track=None, expected_revision=None):
        self.last_error = None
        with self._edit():
            track = self._audio_edit_track(track_id, expected_revision)
            clip = track and self._audio_clip(track, clip_id)
            start = None if not clip else self._beats_to_s(target_beat, 'target_start_beat')
            if start is None:
                return None
            dest_id = track_id if target_track is None else target_track
            dest = self._audio_find(dest_id) or self._audio_missing(dest_id)
            if not dest:
                return None
            moved = _round(dict(clip, start_s=start))
            if dest_id == track_id and moved == clip:
                return {'moved': 0}
            rest = [c for c in track['clips'] if c['id'] != clip_id]
            if dest_id == track_id:
                changes = {track_id: place(rest, [moved], self._alloc_clip_id)}
            else:
                changes = {track_id: rest, dest_id: place(dest['clips'], [moved], self._alloc_clip_id)}
            if not self._audio_commit(changes, 'Sposta clip'):
                return None
        return {'moved': 1}

    def audio_resize_clip(self, track_id, clip_id, end_beat=None, start_beat=None, expected_revision=None):
        """Un bordo alla volta. Non si va oltre l'inizio o la fine del file."""
        self.last_error = None
        with self._edit():
            track = self._audio_edit_track(track_id, expected_revision)
            clip = track and self._audio_clip(track, clip_id)
            if not clip:
                return None
            if end_beat is not None:
                end = self._beats_to_s(end_beat, 'new_end_beat')
                if end is None:
                    return None
                longest = clip['file_s'] - clip['offset_s']
                new = _round(dict(clip, dur_s=min(longest, max(MIN_CLIP_S, end - clip['start_s']))))
            else:
                start = self._beats_to_s(start_beat, 'new_start_beat')
                if start is None:
                    return None
                delta = start - clip['start_s']
                delta = min(max(delta, -clip['offset_s'], -clip['start_s']), clip['dur_s'] - MIN_CLIP_S)
                new = _round(dict(clip, start_s=clip['start_s'] + delta, offset_s=clip['offset_s'] + delta,
                                  dur_s=clip['dur_s'] - delta))
            if new == clip:
                return {'resized': 0}
            rest = [c for c in track['clips'] if c['id'] != clip_id]
            if not self._audio_commit({track_id: place(rest, [new], self._alloc_clip_id)}, 'Ridimensiona clip'):
                return None
        return {'resized': 1}

    def audio_split_clip(self, track_id, clip_id, split_beat, expected_revision=None):
        self.last_error = None
        with self._edit():
            track = self._audio_edit_track(track_id, expected_revision)
            clip = track and self._audio_clip(track, clip_id)
            at = None if not clip else self._beats_to_s(split_beat, 'split_beat')
            if at is None:
                return None
            left, right = piece(clip, clip['start_s'], at), piece(clip, at, end_of(clip))
            if not left or not right:
                return self._nope('BAD_REQUEST', 'Il punto di taglio deve stare dentro la clip', {'field': 'split_beat'})
            right['id'] = self._alloc_clip_id()
            rest = [c for c in track['clips'] if c['id'] != clip_id]
            if not self._audio_commit({track_id: rest + [left, right]}, 'Dividi clip'):
                return None
        return {'new_clip_id': right['id']}

    def audio_merge_clips(self, track_id, clip_ids, expected_revision=None):
        """Riunisce pezzi contigui dello stesso file."""
        self.last_error = None
        with self._edit():
            track = self._audio_edit_track(track_id, expected_revision)
            if not track:
                return None
            ids = set(clip_ids or [])
            picked = ordered([c for c in track['clips'] if c['id'] in ids])
            if len(picked) < 2 or len(picked) != len(ids):
                return self._nope('BAD_REQUEST', 'Servono almeno due clip della traccia', {'field': 'clip_ids'})
            if not all(can_join(a, b) for a, b in zip(picked, picked[1:])):
                return self._nope('BAD_REQUEST', 'Si uniscono solo pezzi contigui dello stesso file',
                                  {'field': 'clip_ids'})
            first, last = picked[0], picked[-1]
            joined = _round(dict(first, dur_s=min(last['offset_s'] + last['dur_s'], first['file_s']) - first['offset_s']))
            rest = [c for c in track['clips'] if c['id'] not in ids]
            if not self._audio_commit({track_id: rest + [joined]}, 'Unisci clip'):
                return None
        return {'new_clip_id': joined['id']}

    def audio_delete_clip(self, track_id, clip_id, expected_revision=None):
        self.last_error = None
        with self._edit():
            track = self._audio_edit_track(track_id, expected_revision)
            if not track or not self._audio_clip(track, clip_id):
                return None
            self._audio_commit({track_id: [c for c in track['clips'] if c['id'] != clip_id]}, 'Elimina clip')
        return {'deleted': 1}

    def audio_duplicate_clip(self, track_id, clip_id, expected_revision=None):
        """La copia va subito dopo l'originale."""
        self.last_error = None
        with self._edit():
            track = self._audio_edit_track(track_id, expected_revision)
            clip = track and self._audio_clip(track, clip_id)
            if not clip:
                return None
            copy = _round(dict(clip, id=self._alloc_clip_id(), start_s=end_of(clip)))
            if not self._audio_commit({track_id: place(track['clips'], [copy], self._alloc_clip_id)}, 'Duplica clip'):
                return None
        return {'new_clip_id': copy['id']}

    def audio_clear_range(self, track_id, start_beat, end_beat, expected_revision=None):
        self.last_error = None
        with self._edit():
            track = self._audio_edit_track(track_id, expected_revision)
            span = track and self._audio_range(start_beat, end_beat)
            if not span:
                return None
            clips = carve(track['clips'], span[0], span[1], self._alloc_clip_id)
            if clips != track['clips']:
                self._audio_commit({track_id: clips}, 'Cancella intervallo')
        return {'cleared': 1}

    def audio_clear_track(self, track_id, expected_revision=None):
        self.last_error = None
        with self._edit():
            track = self._audio_edit_track(track_id, expected_revision)
            if not track:
                return None
            if track['clips']:
                self._audio_commit({track_id: []}, 'Svuota traccia')
        return {'cleared': 1}

    # ── appunti (gli stessi del MIDI: uno solo, marcato audio) ──

    def _audio_clipboard_from(self, track, clip_id, start_beat, end_beat):
        """-> (clip con start_s relativo, durata, meta, tratto (a, b)) o None."""
        if clip_id is not None:
            clip = self._audio_clip(track, clip_id)
            if not clip:
                return None
            a, b, picked, name = clip['start_s'], end_of(clip), [clip], clip['name']
        else:
            span = self._audio_range(start_beat, end_beat)
            if not span:
                return None
            a, b = span
            picked, name = [p for p in (piece(c, a, b) for c in track['clips']) if p], ''
            if not picked:
                return self._nope('BAD_REQUEST', 'Nell\'intervallo non c\'e\' audio', {'field': 'start_beat'})
        meta = {'kind': 'clip' if clip_id is not None else 'range', 'length_beats': self.tempo.s2b(b) - self.tempo.s2b(a),
                'source_track': AUDIO_BASE + track['id'], 'source_clip_id': clip_id, 'name': name,
                'sustain_release': False, 'audio': True}
        return tuple(_round(dict(c, start_s=c['start_s'] - a)) for c in picked), b - a, meta, (a, b)

    def _audio_to_clipboard(self, clips, length, meta):
        self._clipboard, self._clipboard_meta = [], meta
        self._audio_clipboard = (clips, length)

    def audio_copy(self, track_id, clip_id=None, start_beat=None, end_beat=None):
        """Consentita anche in Play/Record: non modifica il progetto."""
        self.last_error = None
        with self._edit_lock:
            track = self._audio_find(track_id)
            if not track:
                return self._audio_missing(track_id)
            got = self._audio_clipboard_from(track, clip_id, start_beat, end_beat)
            if got is None:
                return None
            self._audio_to_clipboard(*got[:3])
        self._emit_state_change()
        return {'copied': len(got[0]), 'clipboard': self.clipboard_info()}

    def audio_cut(self, track_id, clip_id=None, start_beat=None, end_beat=None, expected_revision=None):
        self.last_error = None
        with self._edit():
            track = self._audio_edit_track(track_id, expected_revision)
            got = track and self._audio_clipboard_from(track, clip_id, start_beat, end_beat)
            if not got:
                return None
            clips, length, meta, (a, b) = got
            if clip_id is not None:
                rest = [c for c in track['clips'] if c['id'] != clip_id]
            else:
                rest = carve(track['clips'], a, b, self._alloc_clip_id)
            self._audio_to_clipboard(clips, length, meta)
            if not self._audio_commit({track_id: rest}, 'Taglia'):
                return None
        return {'copied': len(clips), 'clipboard': self.clipboard_info()}

    def audio_paste(self, track_id, beat, expected_revision=None):
        self.last_error = None
        with self._edit():
            track = self._audio_edit_track(track_id, expected_revision)
            if not track:
                return None
            meta = getattr(self, '_clipboard_meta', None)
            if not meta or not meta.get('audio'):
                return self._nope('EMPTY_CLIPBOARD', 'Negli appunti non c\'e\' audio: copia o taglia una clip audio')
            at = self._beats_to_s(beat)
            if at is None:
                return None
            clips, length = self._audio_clipboard
            if at + length > MAX_SECONDS:
                return self._nope('BAD_REQUEST', 'Oltre la fine della timeline', {'field': 'beat'})
            incoming = [_round(dict(c, id=self._alloc_clip_id(), start_s=at + c['start_s'])) for c in clips]
            if not self._audio_commit({track_id: place(track['clips'], incoming, self._alloc_clip_id)}, 'Incolla'):
                return None
        return {'pasted': len(incoming), 'new_clip_id': incoming[0]['id']}

    # ── trasporto e registrazione ──

    def audio_has_clips(self):
        return any(t['clips'] for t in self.audio_tracks)

    def audio_active(self):
        """C'e' qualcosa che matape sta per suonare o registrare."""
        engine = self.audio_engine
        return bool(engine and engine.alive() and (self.audio_has_clips() or engine.recording))

    def audio_end_seconds(self):
        return end_seconds(self.audio_tracks)

    def audio_loop(self):
        """Il loop in vigore in secondi, o None. Registrando audio il loop non c'e'."""
        if not self._loop_active() or self._audio_take is not None:
            return None
        return self.tempo.b2s(self.loop_start), self.tempo.b2s(self.loop_end)

    def audio_start_position(self, position):
        loop = self.audio_loop()
        return loop[0] if loop and position >= loop[1] else position

    def _audio_sync(self):
        """Dopo un cambio di stato: matape segue clip, volumi, loop, ingresso armato e posizione di partenza."""
        engine = self.audio_engine
        if engine is None:
            return
        try:
            engine.click_wanted = self._click_wanted()
            engine.click_cfg = (round(float(self.click_cfg['volume']), 3), beat_click.SOUNDS.index(self.click_cfg['sound']))
            wanted = desired(self.audio_tracks, self._any_solo, self.audio_dir)
            engine.sync(wanted, self.audio_start_position(self.timeline_position), self.audio_loop(),
                        monitor=self._audio_monitor())
        except Exception as e:                       # l'audio non deve mai fermare il resto
            print(f'[audio_tracks] allineamento non riuscito: {e}')

    def _audio_prepare(self, position):
        """-> istante (time.monotonic) a cui far partire MIDI e audio da `position`, o None senza audio."""
        if not self.audio_active():
            return None
        self._audio_sync()
        lead = self.audio_engine.prepare(self.audio_start_position(position), self.audio_loop())
        return time.monotonic() + lead

    def _audio_monitor(self):
        """Traccia armata -> (traccia, guadagno, eq, canali d'ingresso) per matape: l'ingresso si sente subito, con
        volume, mute/solo, EQ e send della traccia. None se nessuna traccia e' armata."""
        t = self._audio_find(self.audio_armed) if self.audio_armed is not None else None
        if t is None:
            return None
        return (t['id'], round(gain(t, self._any_solo), 4), eq_spec(t),
                2 if len(self.input_of(t['id'])) == 2 else 1)

    def audio_record_ready(self):
        """C'e' una traccia audio armata?"""
        return self.audio_armed is not None and self._audio_find(self.audio_armed) is not None

    def _audio_begin_take(self, position):
        """Prima di un Record con una traccia audio armata. -> None se va bene, altrimenti il motivo."""
        engine = self.audio_engine
        channels = len(self.input_of(self.audio_armed))
        if engine is None or not channels:
            return 'Scegli l\'ingresso di registrazione (della traccia o in Impostazioni > Audio).'
        self._audio_link_input()
        os.makedirs(self.audio_dir, exist_ok=True)
        name = secrets.token_hex(16) + '.wav'
        self._audio_take = {'track': self.audio_armed, 'file': name, 'start_s': position, 'channels': channels}
        self._audio_sync()
        if not engine.record(os.path.join(self.audio_dir, name), channels):
            self._audio_take = None
            return engine.error or 'Registratore audio non disponibile.'
        return None

    def _audio_stop(self):
        """Ferma la riproduzione dell'audio. Una ripresa in corso la chiude solo lo Stop del Record
        (`_audio_finish_take`): qui non si tocca."""
        if self.audio_engine is not None and self._audio_take is None:
            self.audio_engine.stop()

    def _audio_finish_take(self):
        """Stop del Record: ferma matape e chiude il file. -> (ripresa, risultato) da passare a
        `_audio_keep_take`, o None se non si stava registrando audio."""
        take = self._audio_take
        if take is None or self.audio_engine is None:
            return None
        result = self.audio_engine.stop()
        self._audio_take = None
        return take, result

    def _audio_abort_take(self):
        """Il Record non e' partito: via il file appena aperto."""
        done = self._audio_finish_take()
        if done:
            path = os.path.join(self.audio_dir, done[0]['file'])
            if os.path.exists(path):
                os.remove(path)

    def audio_warn(self, code, message):
        self.audio_notice = {'n': (self.audio_notice or {}).get('n', 0) + 1, 'code': code, 'message': message}
        print(f'[audio_tracks] {message}')

    def _audio_exists(self, name):
        """Il file c'e'? Si chiede alla SD una volta sola per file: lo stato si legge anche sotto il lock di
        editing, dove non si deve fare I/O."""
        known = self.__dict__.setdefault('_audio_files_known', {})
        key = os.path.join(self.audio_dir or '', name)
        if key not in known:
            known[key] = os.path.isfile(key)
        return known[key]

    def audio_forget_files(self):
        self.__dict__.pop('_audio_files_known', None)

    def _audio_keep_take(self, take, result, push_undo=True):
        """La ripresa diventa una clip, sopra quello che c'era. `push_undo` falso: l'annulla del take MIDI,
        registrato insieme, riporta indietro anche l'audio."""
        path = os.path.join(self.audio_dir, take['file'])
        where = None
        if result and result['frames']:
            where = take_position(take['start_s'], result['frames'], result['latency'], result['rate'],
                                  self.audio_latency_ms())
        track = self._audio_find(take['track'])
        if where is None or not track or not os.path.isfile(path):
            if os.path.exists(path):
                os.remove(path)
            self.audio_warn('AUDIO_TAKE_LOST', 'La ripresa audio e\' vuota: non e\' stata tenuta.')
            self._emit_state_change()
            return
        if result.get('peak') == 0:
            self.audio_warn('AUDIO_SILENT', 'La ripresa e\' muta: controlla l\'ingresso scelto (e riavvia se appena cambiato).')
        elif result.get('dropped'):
            self.audio_warn('AUDIO_DROPPED', 'SD troppo lenta: nella ripresa ci sono dei buchi.')
        start_s, offset_s, dur_s = where
        self.audio_forget_files()
        with self._edit():
            clip = _round({'id': self._alloc_clip_id(), 'file': take['file'], 'name': 'Ripresa',
                           'channels': take['channels'], 'file_s': result['frames'] / result['rate'],
                           'start_s': start_s, 'offset_s': offset_s, 'dur_s': dur_s})
            clips = place(track['clips'], [clip], self._alloc_clip_id)[-MAX_CLIPS:]
            if push_undo:
                self._push_undo(label='Registrazione audio')
            else:
                self.revision += 1
                self._content_changed()
            self._audio_replace(take['track'], dict(track, clips=clips))
            self._emit_state_change()
        if self.audio_peaks:
            self.audio_peaks(path)

    # ── stato ──

    def audio_clips_beats(self):
        """Le clip come le disegna Studio: {AUDIO_BASE + traccia: [{id, start_beat, end_beat, name, ...}]}."""
        s2b = self.tempo.s2b
        return {AUDIO_BASE + t['id']: [{'id': c['id'], 'name': c['name'], 'audio': True,
                                        'start_beat': round(s2b(c['start_s']), 6),
                                        'end_beat': round(s2b(end_of(c)), 6)} for c in t['clips']]
                for t in self.audio_tracks}

    def audio_state(self):
        engine = self.audio_engine
        tracks = [dict(t, clips=[dict(c, missing=not self._audio_exists(c['file'])) for c in t['clips']])
                  for t in self.audio_tracks]
        return {'tracks': tracks, 'max': MAX_TRACKS, 'base': AUDIO_BASE, 'armed': self.audio_armed,
                'input': self.audio_input(), 'error': engine.error if engine else None, 'notice': self.audio_notice,
                'underruns': engine.underruns if engine else 0}

    def audio_referenced_files(self):
        """File nominati dalla sessione, dalla storia dell'annulla, dagli appunti e dalla ripresa in corso."""
        with self._edit_lock:
            lists = [self.audio_tracks] + [s.get('audio', []) for s in self._undo_stack + self._redo_stack]
            files = {c['file'] for tracks in lists for t in tracks for c in t['clips']}
            files |= {c['file'] for c in self._audio_clipboard[0]}
            if self._audio_take:
                files.add(self._audio_take['file'])
            return files
