"""Effetti sulle clip audio, calcolati fuori linea con sox (docs/proposte/traccia-audio.md sez. 15).

Un effetto non modifica mai un file: scrive un WAV nuovo con il solo tratto della clip gia' elaborato, poi la clip
punta li'. L'originale resta, quindi Annulla riporta indietro; se non lo nomina piu' nessuno lo toglie la pulizia.

Un lavoro alla volta, a priorita' bassa, in un thread. Dipendenze iniettate (frequenza, traccia, aggancio,
processi, programmi): provato in tests/test_audio_fx.py senza sox.
"""

import os
import re
import secrets
import shutil
import subprocess
import threading

import audio_import
from audio_import import ImportRefused

BASE_TIMEOUT = 900.0        # piu' 4 secondi per ogni secondo di audio: una ripresa lunga sul Pi e' lenta
STATS_TIMEOUT = 120.0
NOISE_WINDOW = 0.5          # secondi di solo rumore per il profilo
NOISE_STEP = 0.25
NOISE_TRIES = 8
NOISE_MAX_DB = -30.0        # sopra questo RMS il tratto piu' quieto non e' "solo rumore"
PEAKS_PER_S = 100
CONTEXT_S = 0.2             # cambio di tempo: file in piu' attorno a ogni tratto (poi si ritaglia)
TWO_PASS = ('normalize', 'reverse', 'pitch', 'speed', 'reverb')

REVERB_ROOMS = {'small': (25, 1.0), 'medium': (60, 2.0), 'large': (100, 4.0)}      # grandezza, coda in secondi
COMPRESSOR = {'light': '6:-70,-70,-24,-18,0,-6',
              'voice': '6:-70,-70,-30,-18,0,-6',
              'strong': '6:-70,-70,-36,-18,0,-6'}
CHORUS = {'light': ['0.7', '0.9', '55', '0.4', '0.25', '2', '-t'],
          'wide': ['0.6', '0.9', '50', '0.4', '0.25', '2', '-t', '60', '0.32', '0.4', '2.3', '-t']}


# ══════════════════ Parte pura ══════════════════

def _num(lo, hi, default):
    return {'lo': lo, 'hi': hi, 'default': default}


def _choice(values, default):
    return {'values': values, 'default': default}


_FADE = {'seconds': _num(0.05, 30.0, 2.0), 'curve': _choice(('t', 'l', 'h'), 't')}

# nome -> parametri, etichetta dell'annulla, `guard` = sox -G (distorsione interna; mai dove si decide il livello)
EFFECTS = {
    'amplify': {'label': 'Amplifica', 'guard': False, 'params': {'db': _num(-24.0, 24.0, 3.0)}},
    'normalize': {'label': 'Normalizza', 'guard': False, 'params': {'db': _num(-12.0, 0.0, -1.0)}},
    'fade_in': {'label': 'Dissolvenza in entrata', 'guard': False, 'params': _FADE},
    'fade_out': {'label': 'Dissolvenza in uscita', 'guard': False, 'params': _FADE},
    'reverse': {'label': 'Inverti', 'guard': False, 'params': {}},
    'noise': {'label': 'Riduzione rumore', 'guard': True, 'params': {'amount': _num(0.05, 0.5, 0.21)}},
    'lowcut': {'label': 'Taglio basse', 'guard': True, 'params': {'freq': _choice((40, 80, 120), 80)}},
    'dc': {'label': 'Rimuovi offset DC', 'guard': True, 'params': {}},
    'compressor': {'label': 'Compressore', 'guard': False,
                   'params': {'preset': _choice(tuple(COMPRESSOR), 'light')}},
    'pitch': {'label': 'Cambia tonalita\'', 'guard': True, 'params': {'semitones': _num(-12.0, 12.0, 1.0)}},
    'speed': {'label': 'Cambia velocita\'', 'guard': True, 'params': {'percent': _num(50.0, 200.0, 90.0)}},
    'reverb': {'label': 'Riverbero', 'guard': True,
               'params': {'amount': _num(5.0, 90.0, 35.0), 'room': _choice(tuple(REVERB_ROOMS), 'medium'),
                          'tail': _choice((False, True), False)}},
    'chorus': {'label': 'Chorus', 'guard': False, 'params': {'preset': _choice(tuple(CHORUS), 'light')}},
}


def check_params(effect, params):
    """Parametri completi e validi (quelli assenti prendono il predefinito). Solleva ImportRefused."""
    if not isinstance(effect, str) or effect not in EFFECTS:
        raise ImportRefused('BAD_REQUEST', 'Effetto sconosciuto', {'field': 'effect'})
    spec = EFFECTS[effect]['params']
    params = {} if params is None else params
    if not isinstance(params, dict) or set(params) - set(spec):
        raise ImportRefused('BAD_REQUEST', 'Parametri non validi', {'field': 'params'})
    out = {}
    for name, rule in spec.items():
        value = params.get(name, rule['default'])
        if 'values' in rule:
            good = any(type(value) is type(v) and value == v for v in rule['values'])
        else:
            good = isinstance(value, (int, float)) and not isinstance(value, bool) and rule['lo'] <= value <= rule['hi']
        if not good:
            raise ImportRefused('BAD_REQUEST', f'Valore non valido: {name}', {'field': name})
        out[name] = value
    return out


def changes_length(effect, params):
    return effect == 'speed' or (effect == 'reverb' and params['tail'])


def output_seconds(effect, params, dur):
    """Durata attesa del file scritto (per lo spazio su disco)."""
    if effect == 'speed':
        return dur * 100.0 / params['percent']
    if effect == 'reverb' and params['tail']:
        return dur + REVERB_ROOMS[params['room']][1]
    return dur


def piece_args(a, b, r, frames, file_s):
    """Effetti sox per il tratto [a, b) del file (secondi) reso a un tempo `r` volte piu' veloce, lungo ESATTAMENTE
    `frames` campioni (i tratti di una catena, concatenati, fanno la durata giusta senza errori che si sommano).
    r = 1: il tratto si copia com'e'. Altrimenti si prende CONTEXT_S di file in piu' prima e dopo e si ritaglia
    dopo `tempo`: alle giunture fra tratti non ci sono i bordi dell'algoritmo."""
    if r == 1:
        return ['trim', f'{a:.6f}', f'{frames}s']
    pre, post = min(CONTEXT_S, a), min(CONTEXT_S, max(0.0, file_s - b))
    return ['trim', f'{a - pre:.6f}', f'{b - a + pre + post:.6f}', 'tempo', f'{r:.6f}', 'pad', '0', '0.1',
            'trim', f'{pre / r:.6f}', f'{frames}s']


def piece_frames(pieces, rate):
    """Campioni di ogni tratto reso: arrotondati sulla fine cumulata, cosi' il totale e' quello giusto."""
    out, done, cum = [], 0.0, 0
    for a, b, r in pieces:
        done += (b - a) / r
        n = int(round(done * rate)) - cum
        cum += n
        out.append(n)
    return out


def effect_args(effect, params, dur, profile=None):
    """Gli effetti sox da mettere dopo il `trim` della clip. `dur`: secondi della clip."""
    p = params
    if effect == 'amplify':
        return ['gain', f"{p['db']:.1f}"]
    if effect == 'normalize':
        return ['gain', '-n', f"{p['db']:.1f}"]
    if effect == 'fade_in':
        return ['fade', p['curve'], f"{min(p['seconds'], dur):.6f}"]
    if effect == 'fade_out':
        return ['fade', p['curve'], '0', f'{dur:.6f}', f"{min(p['seconds'], dur):.6f}"]
    if effect == 'reverse':
        return ['reverse']
    if effect == 'noise':
        # noisered perde le ultime decine di millisecondi: si allunga prima e si ritaglia dopo
        return ['pad', '0', '0.1', 'noisered', profile, f"{p['amount']:.2f}", 'trim', '0', f'{dur:.6f}']
    if effect == 'lowcut':
        return ['highpass', str(p['freq'])]
    if effect == 'dc':
        return ['highpass', '10']
    if effect == 'compressor':
        # attacco breve e 10 ms di anticipo: senza, i primi colpi dopo un silenzio distorcono
        return ['compand', '0.005,0.25', COMPRESSOR[p['preset']], '0', '-90', '0.01']
    if effect == 'pitch':
        return ['pitch', str(int(round(p['semitones'] * 100)))]
    if effect == 'speed':
        return ['tempo', f"{p['percent'] / 100.0:.4f}"]
    if effect == 'reverb':
        scale, tail = REVERB_ROOMS[p['room']]
        pad = ['pad', '0', f'{tail:.1f}'] if p['tail'] else []
        return pad + ['reverb', f"{p['amount']:.0f}", '50', str(scale)]
    return ['chorus'] + CHORUS[p['preset']]


def quiet_candidates(peaks, offset_s, dur_s, window=NOISE_WINDOW, step=NOISE_STEP, limit=NOISE_TRIES):
    """Inizi (secondi nel file) dei tratti piu' quieti secondo i picchi, senza sovrapposizioni, dal piu' quieto.
    I picchi sono grossolani (un passo = circa -48 dBFS): scelgono solo chi misurare davvero con sox."""
    scored, at = [], offset_s
    while at + window <= offset_s + dur_s + 1e-6:
        a = int(round(at * PEAKS_PER_S))
        chunk = peaks[a:a + int(window * PEAKS_PER_S)]
        if chunk:
            scored.append((max(chunk), sum(chunk), round(at, 6)))
        at += step
    out = []
    for _max, _sum, start in sorted(scored):
        if all(abs(start - other) >= window for other in out):
            out.append(start)
            if len(out) == limit:
                break
    return out


def parse_stats(text, label):
    """Valore (dB) di una riga di `sox ... stats`, la colonna complessiva; None se manca o e' silenzio digitale."""
    m = re.search(r'^' + re.escape(label) + r'\s+(-?\d+(?:\.\d+)?|-inf)', text, re.M)
    return None if not m or m.group(1) == '-inf' else float(m.group(1))


# ══════════════════ Lavoro ══════════════════

class AudioFx:
    """`directory()` -> cartella dei file audio; `rate()` -> frequenza di JACK; `clips(traccia, id)` -> copie delle
    clip nell'ordine della timeline (solleva ImportRefused); `apply(traccia, risultati, etichetta)` -> None oppure
    (codice, messaggio); `emit(stato)` avvisa le pagine. Un risultato: (clip di partenza, file, canali, secondi,
    cambia la durata)."""

    def __init__(self, directory, rate, clips, apply, emit=None, spawn=subprocess.Popen, which=shutil.which,
                 poll=0.1, peaks=None, apply_tempo=None):
        self._directory, self._rate, self._clips, self._apply = directory, rate, clips, apply
        self._apply_tempo = apply_tempo
        self._emit_fn, self._peaks = emit, peaks
        self._spawn, self._which, self.poll = spawn, which, poll
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._status = {'state': 'idle', 'track': None, 'effect': None, 'done_n': 0, 'total_n': 0, 'error': None,
                        'bpm': None}
        self.thread = None

    def status(self):
        with self._lock:
            return dict(self._status)

    def busy(self):
        return self.status()['state'] == 'working'

    def cancel(self):
        if not self.busy():
            return False
        self._cancel.set()
        return True

    def _set(self, **changes):
        with self._lock:
            self._status.update(changes)
        if self._emit_fn:
            try:
                self._emit_fn(self.status())
            except Exception as e:
                print(f'[audio_fx] avviso non inviato: {e}')

    def _sox(self):
        sox = self._which('sox')
        if not sox:
            raise ImportRefused('AUDIO_UNAVAILABLE', 'Per gli effetti serve sox sul Pi (sudo apt install sox).')
        return sox

    def _run_sox(self, args, timeout, cancel):
        """-> quello che sox ha scritto su stderr (le statistiche)."""
        log = os.path.join(self._directory(), f'.fx_{secrets.token_hex(8)}.log')
        try:
            audio_import.run_tool(self._spawn, self._which, [self._sox(), '-V1'] + args, self._directory(), log,
                                  cancel, timeout, self.poll)
            with open(log, encoding='utf-8', errors='replace') as f:
                return f.read()
        finally:
            audio_import._remove(log)

    def _stats(self, path, start, dur, cancel):
        return self._run_sox([path, '-n', 'trim', f'{start:.6f}', f'{dur:.6f}', 'stats'], STATS_TIMEOUT, cancel)

    def _source(self, clip):
        path = os.path.join(self._directory(), clip['file'])
        if not os.path.isfile(path):
            raise ImportRefused('NOT_FOUND', f"Il file della clip \"{clip['name']}\" non c'e'.",
                                {'kind': 'audio_file'})
        return path

    def _noise_start(self, clip, cancel):
        """Secondi nel file del tratto di solo rumore piu' quieto della clip."""
        path = self._source(clip)
        if not os.path.isfile(path + '.peaks') and self._peaks:
            self._peaks(path)
        try:
            with open(path + '.peaks', 'rb') as f:
                peaks = f.read()
        except OSError:
            raise ImportRefused('AUDIO_FAILED', 'Forma d\'onda non disponibile: non trovo il rumore.')
        best = None
        if clip['dur_s'] >= 2 * NOISE_WINDOW:
            for start in quiet_candidates(peaks, clip['offset_s'], clip['dur_s']):
                db = parse_stats(self._stats(path, start, NOISE_WINDOW, cancel), 'RMS lev dB')
                if db is not None and (best is None or db < best[0]):
                    best = (db, start)
        if best is None or best[0] > NOISE_MAX_DB:
            raise ImportRefused('VALIDATION_FAILED',
                                f"In \"{clip['name']}\" non c'e' un tratto di solo rumore (serve mezzo secondo "
                                'senza suono).', {'reason': 'no_noise'})
        return best[1]

    def info(self, track_id, clip_id, effect):
        """Quello che il pannello mostra prima di applicare: margine per Amplifica, rumore trovato per la riduzione."""
        if effect not in ('amplify', 'noise'):
            raise ImportRefused('BAD_REQUEST', 'Effetto sconosciuto', {'field': 'effect'})
        clip = self._clips(track_id, [clip_id])[0]
        cancel = threading.Event()
        if effect == 'amplify':
            peak = parse_stats(self._stats(self._source(clip), clip['offset_s'], clip['dur_s'], cancel), 'Pk lev dB')
            # arrotondato verso il basso: il valore mostrato non deve far distorcere
            return {'peak_db': peak, 'max_gain_db': None if peak is None else int(-peak * 10 + 1e-6) / 10.0}
        try:
            return {'noise_at': round(self._noise_start(clip, cancel) - clip['offset_s'], 2)}
        except ImportRefused as e:
            if e.details.get('reason') != 'no_noise':
                raise
            return {'noise_at': None}

    def start(self, track_id, clip_ids, effect, params=None):
        params = check_params(effect, params)
        with self._lock:
            if self._status['state'] == 'working':
                raise ImportRefused('OPERATION_IN_PROGRESS', "C'e' gia' un effetto in calcolo.")
            previous = dict(self._status)
            self._status = {'state': 'working', 'track': track_id, 'effect': effect, 'done_n': 0,
                            'total_n': len(clip_ids), 'error': None, 'bpm': None}
            self._cancel.clear()
        try:
            clips = self._clips(track_id, clip_ids)
            if changes_length(effect, params) and len(clips) > 1:
                raise ImportRefused('VALIDATION_FAILED',
                                    'Questo effetto cambia la durata: si applica a una clip per volta.')
            self._sox()
            rate = self._rate()
            for clip in clips:
                self._source(clip)
        except BaseException:
            with self._lock:
                self._status = previous
            raise
        self._set(total_n=len(clips))
        started = self.status()
        self.thread = threading.Thread(target=self._run, args=(track_id, clips, effect, params, rate), daemon=True)
        self.thread.start()
        return started

    # ── cambio di tempo: tutte le clip di tutte le tracce ──

    def start_tempo(self, old_map, new_map, track_on, before, renders):
        """Adatta l'audio alla tempo map nuova. `before`: {traccia: clip} ora; `renders`: {chiave: (file, tratti)}
        da audio_tracks.tempo_renders. A calcolo finito `apply_tempo(old_map, new_map, track_on, before,
        {chiave: (file, canali, secondi)})` cambia map e clip insieme, oppure risponde (codice, messaggio)."""
        if not renders:
            raise ImportRefused('BAD_REQUEST', 'Nessuna clip audio da adattare.')
        total = sum(len(pieces) for _file, pieces in renders.values())
        with self._lock:
            if self._status['state'] == 'working':
                raise ImportRefused('OPERATION_IN_PROGRESS', "C'e' gia' un calcolo audio in corso.")
            previous = dict(self._status)
            self._status = {'state': 'working', 'track': None, 'effect': 'tempo', 'done_n': 0,
                            'total_n': total, 'error': None, 'bpm': new_map.bpm, 'map': not new_map.is_constant()}
            self._cancel.clear()
        try:
            self._sox()
            rate = self._rate()
            names = {c['file']: c['name'] for clips in before.values() for c in clips}
            for file, _pieces in renders.values():
                self._source({'file': file, 'name': names.get(file, file)})
        except BaseException:
            with self._lock:
                self._status = previous
            raise
        self._set()
        started = self.status()
        self.thread = threading.Thread(target=self._run_tempo,
                                       args=(old_map, new_map, track_on, before, renders, rate), daemon=True)
        self.thread.start()
        return started

    def _render_tempo(self, file, pieces, rate, made):
        """Un file nuovo per una catena: ogni tratto a parte (piece_args), poi concatenati. -> (nome, canali, s)."""
        directory = self._directory()
        source = self._source({'file': file, 'name': file})
        info = audio_import.wav_info(source)
        file_s = info['frames'] / info['rate'] if info and info.get('rate') else float('inf')
        token = secrets.token_hex(16)
        output = os.path.join(directory, f'.fx_{token}.wav')
        final = os.path.join(directory, f'{token}.wav')
        frames = piece_frames(pieces, rate)
        dur, out_s = pieces[-1][1] - pieces[0][0], sum(frames) / rate
        need = int(out_s * rate * 4) * (2 if len(pieces) > 1 else 1) + int(max(dur, out_s) * rate * 8)
        if shutil.disk_usage(directory).free < need + audio_import.DISK_MARGIN:
            raise ImportRefused('DISK_FULL', f'Spazio insufficiente: servono circa {need // (1024 * 1024)} MB liberi.')
        parts = [output] if len(pieces) == 1 else [os.path.join(directory, f'.fx_{token}_{i}.wav')
                                                    for i in range(len(pieces))]
        try:
            for part, (a, b, r), n in zip(parts, pieces, frames):
                if self._cancel.is_set():
                    raise ImportRefused('CANCELLED', 'Calcolo annullato.')
                self._run_sox(['-G', source, '-b', '16', '-e', 'signed-integer', '-r', str(rate), part]
                              + piece_args(a, b, r, n, file_s),
                              BASE_TIMEOUT + 4 * max(b - a, n / rate), self._cancel)
                with self._lock:
                    self._status['done_n'] += 1
                self._set()
            if len(parts) > 1:
                self._run_sox(parts + [output], BASE_TIMEOUT + 4 * out_s, self._cancel)
            info = audio_import.wav_info(output)
            if not audio_import.playable(info, rate) or not info['frames']:
                raise ImportRefused('AUDIO_FAILED', 'Il file adattato non e\' leggibile.')
            os.replace(output, final)
            made.append(final)
            if self._peaks:
                self._peaks(final)
            return os.path.basename(final), info['channels'], info['frames'] / rate
        finally:
            for path in set(parts) | {output}:
                audio_import._remove(path)

    def _run_tempo(self, old_map, new_map, track_on, before, renders, rate):
        made, rendered = [], {}
        try:
            for key, (file, pieces) in renders.items():
                if self._cancel.is_set():
                    raise ImportRefused('CANCELLED', 'Calcolo annullato.')
                rendered[key] = self._render_tempo(file, pieces, rate, made)
            if self._cancel.is_set():
                raise ImportRefused('CANCELLED', 'Calcolo annullato.')
            refused = self._apply_tempo(old_map, new_map, track_on, before, rendered)
            if refused:
                raise ImportRefused(*refused)
            self._set(state='done')
        except ImportRefused as e:
            cancelled = e.code == 'CANCELLED'
            self._discard(made)
            self._set(state='cancelled' if cancelled else 'error',
                      error=None if cancelled else {'code': e.code, 'message': e.message})
        except Exception as e:
            print(f'[audio_fx] errore: {e}')
            self._discard(made)
            self._set(state='error', error={'code': 'INTERNAL', 'message': str(e)})

    def _render(self, clip, effect, params, rate, made):
        """Scrive il file nuovo di una clip -> (nome, canali, secondi). `made`: ci va il percorso finale."""
        directory = self._directory()
        source = self._source(clip)
        token = secrets.token_hex(16)
        output = os.path.join(directory, f'.fx_{token}.wav')
        profile = os.path.join(directory, f'.fx_{token}.prof')
        final = os.path.join(directory, f'{token}.wav')
        dur = clip['dur_s']
        trim = ['trim', f"{clip['offset_s']:.6f}", f'{dur:.6f}']
        need = int(output_seconds(effect, params, dur) * rate * 4)
        if effect in TWO_PASS:                  # sox tiene un file di appoggio a 32 bit (misurato: 8 byte a campione)
            need += int(max(dur, output_seconds(effect, params, dur)) * rate * 8)
        if shutil.disk_usage(directory).free < need + audio_import.DISK_MARGIN:
            raise ImportRefused('DISK_FULL', f'Spazio insufficiente: servono circa {need // (1024 * 1024)} MB liberi.')
        try:
            if effect == 'noise':
                start = self._noise_start(clip, self._cancel)
                self._run_sox([source, '-n', 'trim', f'{start:.6f}', f'{NOISE_WINDOW:.6f}', 'noiseprof', profile],
                              STATS_TIMEOUT, self._cancel)
            guard = ['-G'] if EFFECTS[effect]['guard'] else []
            self._run_sox(guard + [source, '-b', '16', '-e', 'signed-integer', '-r', str(rate), output] + trim
                          + effect_args(effect, params, dur, profile), BASE_TIMEOUT + 4 * dur, self._cancel)
            info = audio_import.wav_info(output)
            if not audio_import.playable(info, rate) or not info['frames']:
                raise ImportRefused('AUDIO_FAILED', 'Il file elaborato non e\' leggibile.')
            os.replace(output, final)
            made.append(final)
            if self._peaks:
                self._peaks(final)
            return os.path.basename(final), info['channels'], info['frames'] / rate
        finally:
            audio_import._remove(output)
            audio_import._remove(profile)

    def _run(self, track_id, clips, effect, params, rate):
        made, results = [], []
        try:
            for n, clip in enumerate(clips):
                if self._cancel.is_set():
                    raise ImportRefused('CANCELLED', 'Calcolo annullato.')
                name, channels, seconds = self._render(clip, effect, params, rate, made)
                results.append((clip, name, channels, seconds, changes_length(effect, params)))
                self._set(done_n=n + 1)
            if self._cancel.is_set():
                raise ImportRefused('CANCELLED', 'Calcolo annullato.')
            refused = self._apply(track_id, results, 'Effetto: ' + EFFECTS[effect]['label'])
            if refused:
                raise ImportRefused(*refused)
            self._set(state='done')
        except ImportRefused as e:
            cancelled = e.code == 'CANCELLED'
            self._discard(made)
            self._set(state='cancelled' if cancelled else 'error',
                      error=None if cancelled else {'code': e.code, 'message': e.message})
        except Exception as e:
            print(f'[audio_fx] errore: {e}')
            self._discard(made)
            self._set(state='error', error={'code': 'INTERNAL', 'message': str(e)})

    def _discard(self, made):
        """Prima di avvisare le pagine: i file di un lavoro non riuscito non servono a nessuno."""
        for path in made:
            audio_import._remove(path)
            audio_import._remove(path + '.peaks')
