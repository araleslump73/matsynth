"""Esportazione audio del brano in WAV, registrata in tempo reale da JACK, e conversione dei WAV in MP3.

Il brano suona dall'inizio (senza loop; il click solo se richiesto: CLICK_MODES) mentre `matrec` (home/matteo/mateq/matrec.c, un client
JACK a parte) scrive su disco quello che esce da FluidSynth e Mug-73, passando dall'EQ quando e' in funzione.
Mute, solo e manopole registrate valgono come nell'ascolto. Entra nel file anche quello che si suona dal vivo
durante l'esportazione; le tracce su strumenti esterni no (il loro audio non passa dal Pi).

Il file si scrive come `nome.wav.part` e diventa `nome.wav` solo a esportazione riuscita. Fermare, spostare o
registrare dal trasporto annulla l'esportazione.

L'MP3 si fa su richiesta da un WAV gia' esportato, sul Pi, con `lame` a priorita' bassa (pacchetto `lame`);
il WAV resta. Esportazione e conversione si escludono: una sola operazione audio alla volta.

Dipendenze iniettate (DAW, avvio del Play, porte da registrare, processo): provato in tests/test_audio_export.py
senza JACK e senza matrec.
"""

import file_store
import os
import shutil
import subprocess
import tempfile
import threading
import time

import fx_link
import master_link
import jack_routes
import mug73_link

TAIL_SECONDS = 4.0              # code di riverbero e rilascio dopo l'ultimo evento
READY_TIMEOUT = 8.0
STOP_TIMEOUT = 30.0
STUCK_MARGIN = 30.0             # oltre la durata prevista: qualcosa non va
DISK_MARGIN = 100 * 1024 * 1024
MAX_NAME = 60
MP3_KBPS = 192
BUSY = ('recording', 'converting')
EXTENSIONS = {'.wav': 'audio/wav', '.mp3': 'audio/mpeg'}
# Click nel file: senza, sommato su entrambi i lati, oppure solo su un lato con la musica in mono sull'altro.
CLICK_MODES = ('none', 'mix', 'left', 'right')
CLICK_PORT = 'matape:click'


class ExportError(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details or {}


# ══════════════════ Parte pura ══════════════════

def tap_ports(jack, fx=None):
    """Porte JACK da registrare -> (sinistra, destra). Una sorgente che entra in un effetto (insert) si prende
    all'uscita dell'ultimo effetto della sua catena; chi alimenta un send aggiunge anche l'uscita del riverbero; le
    altre sorgenti si prendono direttamente (anche se stanno su un'altra coppia di uscite); una sorgente scollegata
    dalla matrice (muta) non si registra. `fx`: istanze degli effetti. Col Master acceso (sue porte collegate alle
    uscite) si prende la sua uscita, che contiene gia' cio' che va su 1-2 (volume e limitatore compresi): le sorgenti e
    gli effetti che entrano nel Master non si prendono di nuovo."""
    fx = fx or []
    by = {i['id']: i for i in fx}
    by_port = {}                                   # porta d'ingresso (insert o send di una sorgente) -> istanza
    for i in fx:
        if not i['on']:
            continue
        for side in (0, 1):
            by_port[fx_link.in_port(i, side)] = i
            for src in SOURCE_KEYS_ALL:
                by_port[fx_link.send_port(i['id'], src, side)] = i

    def end_of(inst):
        while True:
            kind, v = fx_link.resolve_out(fx, inst)
            if kind == 'pair':
                return inst
            inst = by[v]

    m_on = any(jack_routes.playback_index(n) for n in jack.connections(master_link.OUT_PORTS[0]))
    left, right, taps = [], [], []
    pairs = [jack.source_ports(client) for _key, (_label, client) in jack_routes.SOURCES.items()]
    if hasattr(jack, 'track_ports'):               # tracce audio con uscita diretta (effetti solo loro)
        pairs += [jack.track_ports(t) for t in range(fx_link.MAX_TRACKS)]
    for ports in pairs:
        if not ports:
            continue
        conns = [jack.connections(p) for p in ports]
        entered = {by_port[n]['id'] for side in conns for n in side if n in by_port}
        for id_ in sorted(entered):
            end = end_of(by[id_])['id']
            if end not in taps:
                taps.append(end)
        if m_on and any(n in master_link.IN_PORTS for side in conns for n in side):
            continue                               # gia' nell'uscita del Master
        for port, conn, side in zip(ports, conns, (left, right)):
            if any(jack_routes.playback_index(n) for n in conn):
                side.append(port)
    for id_ in taps:
        if m_on and not any(jack_routes.playback_index(n) for n in jack.connections(fx_link.out_port(id_, 0))):
            continue                               # esce dentro il Master
        left.append(fx_link.out_port(id_, 0))
        right.append(fx_link.out_port(id_, 1))
    if m_on:
        left.append(master_link.OUT_PORTS[0])
        right.append(master_link.OUT_PORTS[1])
    return left, right


SOURCE_KEYS_ALL = tuple(jack_routes.SOURCES)


def jack_capture(jack_factory=None, fx=None):
    """-> (sinistra, destra, frequenza) dal grafo JACK in funzione. `fx`: istanze degli effetti (o una funzione che
    le restituisce)."""
    try:
        with (jack_factory or jack_routes.Jack)() as j:
            left, right = tap_ports(j, fx() if callable(fx) else fx)
            rate = j.rate()
    except jack_routes.JackUnavailable:
        raise ExportError('AUDIO_UNAVAILABLE', "L'esportazione audio richiede JACK (Impostazioni > Audio e hardware).")
    if not left and not right:
        raise ExportError('AUDIO_UNAVAILABLE', 'Nessun synth collegato alle uscite: non c\'e\' niente da registrare.')
    return left, right, rate


def click_layout(mode, left, right):
    """-> (porte a sinistra, porte a destra, guadagni) con il click come richiesto. Il lato della musica in mono
    somma sinistra e destra: a meta' volume per non saturare."""
    if mode == 'mix':
        return left + [CLICK_PORT], right + [CLICK_PORT], (1.0, 1.0)
    if mode in ('left', 'right'):
        mono = list(dict.fromkeys(left + right))
        if mode == 'left':
            return [CLICK_PORT], mono, (1.0, 0.5)
        return mono, [CLICK_PORT], (0.5, 1.0)
    return left, right, (1.0, 1.0)


def safe_name(name, now=None):
    clean = ''.join(c for c in str(name or '') if c.isalnum() or c in ' -_').strip().replace(' ', '_')[:MAX_NAME]
    return clean or f'session_{int(now if now is not None else time.time())}'


def free_filename(directory, base, ext='.wav'):
    """base.wav, base_2.wav, ...: mai sopra un file esistente."""
    name, n = f'{base}{ext}', 2
    while os.path.exists(os.path.join(directory, name)):
        name, n = f'{base}_{n}{ext}', n + 1
    return name


def mime_of(filename):
    """Tipo MIME di un file esportato, o None se non e' un formato nostro."""
    return EXTENSIONS.get(os.path.splitext(filename)[1].lower())


def parse_done(output):
    """Riga "done frames=.. rate=.. dropped=.. clipped=.. peak=.. limit=.." di matrec -> dict, o None."""
    for line in (output or '').splitlines():
        if line.startswith('done '):
            try:
                kv = dict(part.split('=', 1) for part in line.split()[1:])
                return {'frames': int(kv['frames']), 'rate': int(kv['rate']), 'dropped': int(kv['dropped']),
                        'clipped': int(kv['clipped']), 'peak': float(kv['peak']), 'limit': kv['limit'] == '1'}
            except (KeyError, ValueError):
                return None
    return None


# Motori che girano sul Pi e escono su JACK: FluidSynth (internal) piu' questi strumenti (alias = chiave sorgente).
LOCAL_ALIASES = frozenset(k for k in jack_routes.SOURCES if k not in ('fluidsynth', 'matape'))


def split_tracks(has_data, parts):
    """Tracce con dati -> (registrabili: FluidSynth e strumenti sul Pi, esterne: il loro audio non passa dal Pi)."""
    inside, outside = [], []
    for ch in range(16):
        if not has_data.get(ch):
            continue
        dest = parts[ch]['destination']
        if dest['kind'] == 'internal' or (dest['kind'] == 'external'
                                          and dest.get('device_alias') in LOCAL_ALIASES):
            inside.append(ch)
        elif dest['kind'] == 'external':
            outside.append(ch)
    return inside, outside


# ══════════════════ Esportazione ══════════════════

class AudioExporter:
    """Una operazione alla volta. `directory`, `binary` (matrec) ed `encoder` (lame, o None se manca) sono
    funzioni, lette a ogni uso;
    `start_play()` -> (body, http) come il Play del trasporto; `capture()` -> (sinistra, destra, frequenza);
    `emit(stato)` avvisa le pagine."""

    def __init__(self, daw, directory, binary, start_play, capture=jack_capture, emit=None,
                 spawn=subprocess.Popen, tail=TAIL_SECONDS, poll=0.1, encoder=lambda: shutil.which('lame')):
        self.daw = daw
        self._directory, self._binary, self._encoder = directory, binary, encoder
        self._start_play, self._capture, self._emit_fn = start_play, capture, emit
        self._spawn, self.tail, self.poll = spawn, tail, poll
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._job = 0
        self._status = self._blank('idle')
        self.thread = None

    def _blank(self, state, kind='export'):
        return {'state': state, 'kind': kind, 'job': self._job, 'filename': None, 'elapsed': 0.0, 'duration': 0.0,
                'warnings': [], 'error': None}

    def status(self):
        with self._lock:
            return dict(self._status, warnings=list(self._status['warnings']))

    def _set(self, **changes):
        with self._lock:
            self._status.update(changes)
        if self._emit_fn:
            try:
                self._emit_fn(self.status())
            except Exception as e:          # una pagina che non riceve non ferma la registrazione
                print(f'[audio_export] avviso non inviato: {e}')

    def busy(self):
        return self.status()['state'] in BUSY

    def cancel(self):
        """Annulla l'esportazione o la conversione in corso. -> False se non ce n'e' una."""
        if not self.busy():
            return False
        self._cancel.set()
        return True

    # ── Avvio ──

    def start(self, name, click='none'):
        """Prepara e avvia (la registrazione prosegue in un thread). Rifiuti: ExportError."""
        if click not in CLICK_MODES:
            raise ExportError('BAD_REQUEST', f'click: {", ".join(CLICK_MODES)}', {'field': 'click'})
        return self._begin('recording', 'export', lambda: self._launch(name, click), self._run)

    def _begin(self, state, kind, launch, run):
        """Prenota l'unica operazione, la avvia con `launch()` e la segue in un thread con `run(*launch())`."""
        with self._lock:
            if self._status['state'] in BUSY:
                raise ExportError('OPERATION_IN_PROGRESS', "C'e' gia' un'operazione audio in corso.")
            previous = self._status
            self._job += 1
            self._status = self._blank(state, kind)
            self._cancel.clear()
        try:
            job = launch()
        except Exception:
            with self._lock:
                self._status = previous
            raise
        self.thread = threading.Thread(target=run, args=job, daemon=True)
        self.thread.start()
        return self.status()

    def _check_transport(self, message):
        if self.daw.is_playing or self.daw.is_recording or self.daw.is_counting_in:
            raise ExportError('TRANSPORT_ACTIVE', message)

    @staticmethod
    def _check_space(directory, need):
        if shutil.disk_usage(directory).free < need:
            raise ExportError('DISK_FULL', f'Spazio insufficiente: servono circa {need // (1024 * 1024)} MB liberi.')

    def _launch(self, name, click='none'):
        daw = self.daw
        binary, directory = self._binary(), self._directory()
        if not os.path.isfile(binary):
            raise ExportError('AUDIO_UNAVAILABLE', 'Registratore audio (matrec) non installato sul Pi.')
        self._check_transport('Ferma Play/Record prima di esportare.')
        inside, outside = split_tracks(daw.has_data, daw.router.get_parts())
        if not inside and not daw.audio_active():
            raise ExportError('NOTHING_TO_PLAY', 'Nessuna traccia con dati suona con FluidSynth o con uno strumento del Pi.')
        left, right, rate = self._capture()

        proc, part, position = None, None, daw.timeline_position
        daw.begin_export(click != 'none')
        try:
            gains = (1.0, 1.0)
            if click != 'none':
                engine = daw.audio_engine
                if engine is None or not engine.click_ready():
                    raise ExportError('AUDIO_UNAVAILABLE', 'Il click nel file richiede JACK e matape aggiornato.')
                left, right, gains = click_layout(click, left, right)
            end = daw.song_end_seconds()
            if end is None:
                raise ExportError('NOTHING_TO_PLAY', 'Nessuna traccia da riprodurre.')
            duration = end + self.tail
            os.makedirs(directory, exist_ok=True)
            self._remove_partials(directory)
            self._check_space(directory, int((duration + STUCK_MARGIN) * rate * 4) + DISK_MARGIN)
            filename = free_filename(directory, safe_name(name))
            part = os.path.join(directory, filename + '.part')
            proc = self._start_recorder(binary, part, left, right, int(duration + STUCK_MARGIN * 2), gains)
            daw.set_position(0)
            proc.stdin.write('go\n')
            proc.stdin.flush()
            body, _http = self._start_play()
            if not body.get('ok'):
                e = body.get('error') or {}
                raise ExportError(e.get('code', 'INTERNAL'), e.get('message', 'Play non avviato.'), e.get('details'))
            warnings = list(body.get('warnings') or [])
            if outside:
                warnings.append({'code': 'AUDIO_EXTERNAL_TRACKS',
                                 'message': 'Le tracce su strumenti esterni non sono nel file.',
                                 'details': {'tracks': outside}})
            self._set(filename=filename, duration=round(duration, 1), warnings=warnings)
            return proc, daw.playback_thread, part, os.path.join(directory, filename), end, position
        except BaseException:
            self._discard(proc, part)
            self._restore(position)
            raise

    def _start_recorder(self, binary, part, left, right, max_seconds, gains=(1.0, 1.0)):
        cmd = [binary, '--out', part, '--max-seconds', str(max_seconds)]
        if gains != (1.0, 1.0):
            cmd += ['--gain-left', str(gains[0]), '--gain-right', str(gains[1])]
        for flag, ports in (('--left', left), ('--right', right)):
            for p in ports:
                cmd += [flag, p]
        log = os.path.join(tempfile.gettempdir(), 'matrec.log')
        try:
            with open(log, 'w', encoding='utf-8') as err:
                proc = self._spawn(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True)
        except OSError as e:
            raise ExportError('AUDIO_UNAVAILABLE', f'Registratore audio non avviato: {e}')
        timer = threading.Timer(READY_TIMEOUT, proc.kill)
        timer.start()
        try:
            line = proc.stdout.readline()
        finally:
            timer.cancel()
        if not line.startswith('ready'):
            self._discard(proc, part)
            raise ExportError('AUDIO_UNAVAILABLE', f'Registratore audio non partito (vedi {log}).')
        return proc

    # ── Registrazione ──

    def _run(self, proc, playback, part, final, end, position):
        daw = self.daw
        try:
            outcome = self._follow(proc, playback, end)
            if outcome is None:
                outcome = self._record_tail(proc, end)
            if outcome is None:
                self._finish(proc, part, final)
            else:
                state, error = outcome
                self._discard(proc, part)
                self._set(state=state, error=error)
        except Exception as e:
            print(f'[audio_export] errore: {e}')
            self._discard(proc, part)
            self._set(state='error', error={'code': 'INTERNAL', 'message': str(e)})
        finally:
            self._restore(position)

    @staticmethod
    def _failed(message):
        return 'error', {'code': 'AUDIO_FAILED', 'message': message}

    def _follow(self, proc, playback, end):
        """Aspetta la fine del brano. -> None se e' arrivato in fondo, altrimenti (stato, errore)."""
        daw = self.daw
        started, shown = time.monotonic(), 0.0
        while playback.is_alive():
            if self._cancel.is_set():
                daw.stop_all()
                return 'cancelled', None
            if daw.is_recording:
                return 'cancelled', None
            if proc.poll() is not None:
                daw.stop_all()
                return self._failed('Il registratore audio si e\' fermato.')
            now = time.monotonic()
            if now - started > end + STUCK_MARGIN:
                daw.stop_all()
                return self._failed('La riproduzione non e\' finita nel tempo previsto.')
            if now - shown >= 1.0:
                shown = now
                self._set(elapsed=round(min(daw.timeline_position, end), 1))
            playback.join(self.poll)
        # Stop, salto o riavvio dal trasporto: il brano non e' intero.
        if self._cancel.is_set() or daw.stop_event.is_set() or daw.is_recording or daw.playback_thread is not playback:
            return 'cancelled', None
        if daw.timeline_position < end - 0.05:
            return self._failed('La riproduzione si e\' interrotta prima della fine.')
        return None

    def _record_tail(self, proc, end):
        """Le code dopo l'ultimo evento. Un nuovo Play chiude subito il file (il brano e' gia' intero)."""
        daw = self.daw
        daw.end_export()
        daw._emit_state_change()                    # la fine naturale del Play da sola non avvisa le pagine
        self._set(elapsed=round(end, 1))
        deadline = time.monotonic() + self.tail
        while time.monotonic() < deadline and not (daw.is_playing or daw.is_recording):
            if self._cancel.is_set():
                return 'cancelled', None
            if proc.poll() is not None:
                return self._failed('Il registratore audio si e\' fermato.')
            time.sleep(min(self.poll, max(0.0, deadline - time.monotonic())))
        return None

    def _finish(self, proc, part, final):
        try:
            out, _err = proc.communicate('stop\n', timeout=STOP_TIMEOUT)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            out = ''
        done = parse_done(out)
        if proc.poll() != 0 or not done or done['limit']:
            self._discard(proc, part)
            self._set(state='error', error=self._failed('Scrittura del file audio non riuscita.')[1])
            return
        os.replace(part, final)
        warnings = self.status()['warnings']
        if done['dropped']:
            warnings.append({'code': 'AUDIO_DROPPED', 'message': 'Disco troppo lento: nel file ci sono dei buchi.',
                             'details': {'seconds': round(done['dropped'] / done['rate'], 2)}})
        if done['clipped']:
            warnings.append({'code': 'AUDIO_CLIPPED', 'message': 'Il volume ha superato il massimo: il file distorce.',
                             'details': {'samples': done['clipped']}})
        if done['peak'] == 0:
            warnings.append({'code': 'AUDIO_SILENT', 'message': 'Il file e\' muto.', 'details': {}})
        self._set(state='done', warnings=warnings, elapsed=self.status()['duration'])

    def _discard(self, proc, part):
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired) as e:
                print(f'[audio_export] matrec non terminato: {e}')
        if part and os.path.exists(part):
            try:
                os.remove(part)
            except OSError as e:
                print(f'[audio_export] file parziale non rimosso: {e}')

    def _restore(self, position):
        daw = self.daw
        daw.end_export()
        if not (daw.is_playing or daw.is_recording):
            daw.set_position(position)

    # ── MP3 ──

    def convert(self, filename):
        """Crea l'MP3 di un WAV esportato (prosegue in un thread). Rifiuti: ExportError."""
        return self._begin('converting', 'convert', lambda: self._launch_mp3(filename), self._run_mp3)

    def _launch_mp3(self, filename):
        source = self.path_of(filename)
        if not source or mime_of(source) != 'audio/wav':
            raise ExportError('NOT_FOUND', 'File WAV non trovato.')
        lame = self._encoder()
        if not lame:
            raise ExportError('AUDIO_UNAVAILABLE', 'Per l\'MP3 serve il pacchetto lame sul Pi (sudo apt install lame).')
        # la codifica occupa un core del Pi: mai insieme a Play o Record
        self._check_transport('Ferma Play/Record prima di convertire in MP3.')
        directory, size = os.path.dirname(source), os.path.getsize(source)
        self._check_space(directory, size // 5 + DISK_MARGIN)
        self._remove_partials(directory)
        target = free_filename(directory, os.path.splitext(os.path.basename(source))[0], '.mp3')
        part = os.path.join(directory, target + '.part')
        nice = shutil.which('nice')
        cmd = ([nice, '-n', '19'] if nice else []) + [lame, '--silent', '-b', str(MP3_KBPS), source, part]
        log = os.path.join(tempfile.gettempdir(), 'lame.log')
        try:
            with open(log, 'w', encoding='utf-8') as err:
                proc = self._spawn(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
        except OSError as e:
            raise ExportError('AUDIO_UNAVAILABLE', f'lame non avviato: {e}')
        self._set(filename=target)
        # un WAV a 48 kHz stereo sono 192000 byte al secondo; largo margine per il Pi Zero 2 W
        limit = 120 + 3 * size / 192000
        return proc, part, os.path.join(directory, target), limit

    def _run_mp3(self, proc, part, final, limit):
        try:
            deadline = time.monotonic() + limit
            while proc.poll() is None and not self._cancel.is_set() and time.monotonic() < deadline:
                time.sleep(self.poll)
            if self._cancel.is_set():
                self._discard(proc, part)
                self._set(state='cancelled')
            elif proc.poll() != 0 or not os.path.isfile(part) or not os.path.getsize(part):
                self._discard(proc, part)
                self._set(state='error', error=self._failed('Conversione in MP3 non riuscita.')[1])
            else:
                os.replace(part, final)
                self._set(state='done')
        except Exception as e:
            print(f'[audio_export] errore MP3: {e}')
            self._discard(proc, part)
            self._set(state='error', error={'code': 'INTERNAL', 'message': str(e)})

    # ── File esportati ──

    @staticmethod
    def _remove_partials(directory):
        for fn in os.listdir(directory):
            if fn.endswith(('.wav.part', '.mp3.part')):
                try:
                    os.remove(os.path.join(directory, fn))
                except OSError:
                    pass

    def files(self):
        """File esportati, anche nelle sottocartelle (pannello File): `filename` e' il percorso relativo."""
        return file_store.list_tree(self._directory(), tuple(EXTENSIONS))['items']

    def path_of(self, filename):
        """Percorso di un file esportato, o None (solo .wav e .mp3 sotto la cartella, sottocartelle comprese)."""
        path = file_store.abs_path(self._directory(), str(filename))
        return path if path and mime_of(path) and os.path.isfile(path) else None
