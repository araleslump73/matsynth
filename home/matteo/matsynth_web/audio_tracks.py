"""Tracce audio del sequencer: modello, operazioni sul DAW e comando di matape (home/matteo/mateq/matape.c).

Le tracce audio sono separate dalle 16 tracce MIDI (che sono legate ai canali): al massimo MAX_TRACKS, ognuna con
un file WAV gia' convertito (audio_import.py) in una cartella comune. I file non si modificano mai e non si
cancellano togliendo una traccia (Annulla e "scarta le modifiche" li rivogliono): li toglie `cleanup` quando
nessun progetto e nessun annulla li nomina piu'.

Una traccia comincia a `start_beat` (sulla griglia, quindi segue il tempo) piu' `offset_ms` di spostamento fine.
L'audio in se' non segue il BPM.

L'audio lo suona matape, un client JACK che gira solo quando almeno una traccia ha un file. AudioEngine lo tiene
allineato al contenuto (sync) e al trasporto (prepare/play/stop); il disco lo legge matape, Python non vede i
campioni. Dipendenze iniettate: provato in tests/test_audio_tracks.py senza JACK e senza matape.
"""

import os
import re
import subprocess
import tempfile
import threading
import time

MAX_TRACKS = 8
FILE_RE = re.compile(r'^[0-9a-f]{32}\.wav$')
MAX_NAME = 32
MAX_SOURCE_NAME = 64
MAX_OFFSET_MS = 60000
MAX_START_BEAT = 100000
MAX_SECONDS = 4 * 3600
UNITY_VOLUME = 100              # 0..127 come i volumi MIDI; 100 = il file com'e'
KEYS = ('id', 'name', 'file', 'source', 'channels', 'seconds', 'start_beat', 'offset_ms', 'volume', 'mute', 'bpm')
EDITABLE = ('name', 'volume', 'mute', 'start_beat', 'offset_ms')

READY_TIMEOUT = 5.0
RETRY_AFTER = 10.0              # dopo un avvio fallito non si riprova a ogni cambio di stato
LEAD = 0.03                     # anticipo con cui si chiede di partire, a buffer pronto
ARM_TIMEOUT = 1.5               # attesa massima del buffer (0,41 s con 8 tracce non in cache sul Pi)


# ══════════════════ Parte pura ══════════════════

def new_track(slot):
    return {'id': slot, 'name': f'Audio {slot + 1}', 'file': None, 'source': '', 'channels': 2, 'seconds': 0.0,
            'start_beat': 0.0, 'offset_ms': 0, 'volume': UNITY_VOLUME, 'mute': False, 'bpm': None}


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float('inf')


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def invalid_field(track):
    """Nome del primo campo non valido di una traccia (completa), o None."""
    if not isinstance(track, dict) or set(track) != set(KEYS):
        return 'chiavi'
    checks = {
        'id': lambda v: _is_int(v) and 0 <= v < MAX_TRACKS,
        'name': lambda v: isinstance(v, str) and 1 <= len(v) <= MAX_NAME,
        'file': lambda v: v is None or (isinstance(v, str) and bool(FILE_RE.match(v))),
        'source': lambda v: isinstance(v, str) and len(v) <= MAX_SOURCE_NAME,
        'channels': lambda v: _is_int(v) and v in (1, 2),
        'seconds': lambda v: _is_num(v) and 0 <= v <= MAX_SECONDS,
        'start_beat': lambda v: _is_num(v) and 0 <= v <= MAX_START_BEAT,
        'offset_ms': lambda v: _is_int(v) and -MAX_OFFSET_MS <= v <= MAX_OFFSET_MS,
        'volume': lambda v: _is_int(v) and 0 <= v <= 127,
        'mute': lambda v: isinstance(v, bool),
        'bpm': lambda v: v is None or (_is_num(v) and 30 <= v <= 300),
    }
    for key in KEYS:
        if not checks[key](track[key]):
            return key
    return None


def start_seconds(track, beat_duration):
    return track['start_beat'] * beat_duration + track['offset_ms'] / 1000.0


def end_seconds(tracks, beat_duration):
    """Fine dell'ultimo file sulla timeline (0 se non ce ne sono). Conta anche le tracce mute."""
    return max([start_seconds(t, beat_duration) + t['seconds'] for t in tracks if t['file']] or [0.0])


def gain(track, any_solo=False):
    """Guadagno lineare per matape. Un solo su una traccia MIDI zittisce anche l'audio."""
    if track['mute'] or any_solo:
        return 0.0
    return (track['volume'] / UNITY_VOLUME) ** 2


def desired(tracks, beat_duration, any_solo, directory):
    """-> {traccia: (percorso, inizio_in_secondi, guadagno)} delle tracce il cui file c'e' davvero."""
    out = {}
    for t in tracks:
        if not t['file']:
            continue
        path = os.path.join(directory, t['file'])
        if os.path.isfile(path):
            out[t['id']] = (path, round(start_seconds(t, beat_duration), 6), round(gain(t, any_solo), 4))
    return out


def cleanup(directory, referenced):
    """Cancella i WAV che nessuno nomina piu' (`referenced`: nomi di file). -> nomi cancellati."""
    removed = []
    if not os.path.isdir(directory):
        return removed
    for name in os.listdir(directory):
        if FILE_RE.match(name) and name not in referenced:
            try:
                os.remove(os.path.join(directory, name))
                removed.append(name)
            except OSError as e:
                print(f'[audio_tracks] file non rimosso {name}: {e}')
    return removed


# ══════════════════ Motore (matape) ══════════════════

class AudioEngine:
    """Il processo matape, tenuto allineato a quello che il DAW vuole suonare.

    `binary` e' una funzione; `on_start()` e' chiamata quando matape e' pronto (collega le sue uscite). Tutti i
    metodi si possono chiamare da piu' thread e non sollevano: un guasto dell'audio non deve fermare il MIDI.
    Mentre suona si mandano solo i volumi: caricare o spostare fermerebbe la riproduzione, quindi il resto si
    applica al primo `sync` a trasporto fermo."""

    def __init__(self, binary, spawn=subprocess.Popen, on_start=None, clock=time.monotonic):
        self._binary, self._spawn, self._on_start, self._clock = binary, spawn, on_start, clock
        self._lock = threading.RLock()
        self._ack = threading.Condition()           # le conferme "armed" di matape
        self._proc = None
        self._failed_at = None
        self.error = None
        self.underruns = 0
        self.playing = False
        self._forget()

    def _forget(self):
        self._files, self._gains, self._loop, self._armed = {}, {}, (0.0, 0.0), None
        with self._ack:
            self._arms_sent = self._arms_done = 0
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
        self.playing = False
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
        threading.Thread(target=self._read, args=(proc,), daemon=True).start()
        if self._on_start:
            try:
                self._on_start()
            except Exception as e:
                print(f'[audio_tracks] uscite di matape non collegate: {e}')
        return True

    def _read(self, proc):
        """Svuota lo standard output di matape (se si riempisse, matape si fermerebbe)."""
        try:
            for line in proc.stdout:
                parts = line.split()
                if parts and parts[0] == 'armed':
                    with self._ack:
                        if proc is self._proc:
                            self._arms_done += 1            # matape risponde in ordine: la n-esima e' dell'n-esimo
                            self._ack.notify_all()
                elif len(parts) >= 4 and parts[0] == 'stat':
                    self.underruns = int(parts[3])
                elif parts and parts[0] == 'error':
                    self.error = line.strip()
                    print(f'[audio_tracks] {self.error}')
        except (OSError, ValueError):
            pass

    def _kill(self):
        proc, self._proc = self._proc, None
        self.playing = False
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

    def sync(self, wanted, position, loop=None):
        """`wanted` come da `desired()`. Senza tracce matape si chiude (la sua memoria torna libera)."""
        with self._lock:
            if not wanted:
                if self._proc is not None:
                    self.close()
                self.error, self._failed_at = None, None
                return
            if not self._start():
                return
            if not self.playing:
                for slot in sorted(set(self._files) - set(wanted)):
                    if self._send(f'clear {slot}'):
                        del self._files[slot]
                        self._armed = None
                for slot, (path, start, _g) in sorted(wanted.items()):
                    have = self._files.get(slot)
                    if have == (path, start):
                        continue
                    line = f'move {slot} {start:.6f}' if have and have[0] == path else f'load {slot} {start:.6f} {path}'
                    if not self._send(line):
                        return
                    self._files[slot] = (path, start)
                    self._armed = None
            for slot, (_path, _start, g) in sorted(wanted.items()):
                if self._gains.get(slot) != g and self._send(f'gain {slot} {g:.4f}'):
                    self._gains[slot] = g
            if not self.playing and self.alive():
                self._set_loop(loop)
                self._arm(position)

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
        with self._lock:
            if self.playing and self.alive():
                self._send('stop')
            self.playing = False


# ══════════════════ Operazioni sul DAW ══════════════════

class AudioTracksMixin:
    """Le tracce audio dentro MultiTrackDAW: usa il suo lock di editing, l'annulla e il trasporto.
    `audio_engine` (AudioEngine) e `audio_dir` li imposta app.py; senza motore le tracce si modificano soltanto."""

    audio_engine = None
    audio_dir = None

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

    def audio_add_track(self, name=None, expected_revision=None):
        """-> {'id': n} o None (last_error)."""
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
        return {'id': track['id']}

    def audio_remove_track(self, track_id, expected_revision=None):
        self.last_error = None
        with self._edit():
            if self._audio_busy() is None or not self.check_revision(expected_revision):
                return None
            if not self._audio_find(track_id):
                return self._audio_missing(track_id)
            self._push_undo(label='Togli traccia audio')
            self._audio_replace(track_id, None)
            self._emit_state_change()
        return True

    def audio_update_track(self, track_id, changes):
        """Cambia campi di EDITABLE. Volume, muto e nome anche mentre suona (non annullabili, come il muto MIDI);
        la posizione solo a trasporto fermo, e si annulla. -> traccia, o None."""
        self.last_error = None
        if not isinstance(changes, dict) or not changes or set(changes) - set(EDITABLE):
            return self._nope('BAD_REQUEST', f'Campi ammessi: {", ".join(EDITABLE)}', {'field': ''})
        with self._edit():
            old = self._audio_find(track_id)
            if not old:
                return self._audio_missing(track_id)
            new = dict(old, **changes)
            if isinstance(new['name'], str):
                new['name'] = new['name'].strip()[:MAX_NAME]
            bad = invalid_field(new)
            if bad:
                return self._nope('BAD_REQUEST', f'Valore non valido: {bad}', {'field': bad})
            moved = (new['start_beat'], new['offset_ms']) != (old['start_beat'], old['offset_ms'])
            if moved and self._audio_busy() is None:
                return None
            if new == old:
                return dict(old)
            if moved:
                self._push_undo(label='Sposta audio')
            else:
                self.revision += 1
                self._content_changed()
            self._audio_replace(track_id, new)
            self._emit_state_change()
        return dict(new)

    def audio_set_file(self, track_id, file=None, source='', channels=2, seconds=0.0):
        """Mette (o toglie, file=None) il file di una traccia. Annullabile. Ammesso anche durante il Play: matape
        lo carica quando si ferma. -> traccia, o None."""
        self.last_error = None
        with self._edit():
            if self.is_recording:
                return self._nope('RECORDING_ACTIVE', 'Ferma il Record prima di cambiare i file audio')
            old = self._audio_find(track_id)
            if not old:
                return self._audio_missing(track_id)
            new = dict(old, file=file, source=str(source)[:MAX_SOURCE_NAME] if file else '',
                       channels=channels if file else 2, seconds=round(float(seconds), 4) if file else 0.0,
                       bpm=self.bpm if file else None)
            bad = invalid_field(new)
            if bad:
                return self._nope('BAD_REQUEST', f'Valore non valido: {bad}', {'field': bad})
            self._push_undo(label='Carica audio' if file else 'Togli audio')
            self._audio_replace(track_id, new)
            self._emit_state_change()
        return dict(new)

    # ── trasporto ──

    def audio_active(self):
        """C'e' qualcosa che matape puo' suonare adesso."""
        engine = self.audio_engine
        return bool(engine and engine.alive() and any(t['file'] for t in self.audio_tracks))

    def audio_end_seconds(self):
        return end_seconds(self.audio_tracks, self.beat_duration)

    def audio_loop(self):
        """Il loop in vigore in secondi, o None."""
        if not self._loop_active():
            return None
        return self.loop_start * self.beat_duration, self.loop_end * self.beat_duration

    def audio_start_position(self, position):
        loop = self.audio_loop()
        return loop[0] if loop and position >= loop[1] else position

    def _audio_sync(self):
        """Dopo un cambio di stato: matape segue file, posizioni, volumi, loop e posizione di partenza."""
        engine = self.audio_engine
        if engine is None:
            return
        try:
            wanted = desired(self.audio_tracks, self.beat_duration, self._any_solo, self.audio_dir)
            engine.sync(wanted, self.audio_start_position(self.timeline_position), self.audio_loop())
        except Exception as e:                       # l'audio non deve mai fermare il resto
            print(f'[audio_tracks] allineamento non riuscito: {e}')

    def _audio_prepare(self, position):
        """-> istante (time.monotonic) a cui far partire MIDI e audio da `position`, o None senza audio."""
        if not self.audio_active():
            return None
        self._audio_sync()
        lead = self.audio_engine.prepare(self.audio_start_position(position), self.audio_loop())
        return time.monotonic() + lead

    def _audio_stop(self):
        if self.audio_engine is not None:
            self.audio_engine.stop()

    def audio_state(self):
        """Per get_state: tracce (con `missing` se il file non c'e') e stato del motore."""
        directory = self.audio_dir or ''
        engine = self.audio_engine
        tracks = [dict(t, missing=bool(t['file']) and not os.path.isfile(os.path.join(directory, t['file'])),
                       start_seconds=round(start_seconds(t, self.beat_duration), 4)) for t in self.audio_tracks]
        return {'tracks': tracks, 'max': MAX_TRACKS, 'error': engine.error if engine else None,
                'underruns': engine.underruns if engine else 0}

    def audio_referenced_files(self):
        """File nominati dalla sessione e dalla storia dell'annulla (per `cleanup`)."""
        with self._edit_lock:
            lists = [self.audio_tracks] + [s.get('audio', []) for s in self._undo_stack + self._redo_stack]
            return {t['file'] for tracks in lists for t in tracks if t['file']}
